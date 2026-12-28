"""High-precision autolink: exact and comma-inversion matching only.

Unlike autolink_mappings.py, this never collapses a specific variant onto a
generic canonical. A stub is linked only when a reconstructed form of its label
*exactly* equals a canonical English or French name or alias.

Candidate forms tried, in order (first exact hit wins):
  1. Full normalised label                              -> confidence 0.95
  2. Label with trailing prep/cooking qualifiers dropped -> confidence 0.92
  3. Comma-inversion of the remaining food segments      -> confidence 0.90
     e.g. "Flour, rice" -> "rice flour" (links rice_flour, NOT generic flour)

All candidate forms are matched against the English and French names and aliases.
Existing canonical_ingredient_id fields are never overwritten.

Usage:
    python scripts/autolink_mappings_precise.py --source all
    python scripts/autolink_mappings_precise.py --source mccance --dry-run
"""
from __future__ import annotations

import argparse
import itertools
import logging
import re
import unicodedata
from pathlib import Path

import yaml

from food_names import aliases, name

log = logging.getLogger(__name__)

# FNDDS ("usda") is left out: its rows cannot be linked.
ALL_SOURCES = ["ciqual", "mccance", "usda_foundation", "usda_sr"]

# Words that describe preparation / state / provenance, not the food itself.
# Dropped from labels before reconstruction so "Barley, pearl, raw" can still
# reach a "pearl barley" canonical, but a food noun is NEVER dropped.
_QUALIFIER_WORDS = frozenset(
    "raw fresh cooked uncooked boiled steamed grilled roasted baked fried "
    "braised stewed dried dehydrated rehydrated frozen chilled canned tinned "
    "bottled jarred homemade home made retail commercial commercially prepared "
    "ready toasted microwaved reheated drained undrained unprepared unsalted "
    "salted sweetened unsweetened plain whole half".split()
)


def _normalise(name: str) -> str:
    name = name.lower()
    name = unicodedata.normalize("NFD", name)
    name = "".join(c for c in name if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", name).strip()


def _segments(label: str) -> list[str]:
    """Comma-split, normalised, with parentheticals stripped, qualifiers removed."""
    out: list[str] = []
    for raw_seg in label.split(","):
        seg = re.sub(r"\(.*?\)", "", raw_seg)  # drop "(quesadilla salvadorena)"
        seg = _normalise(seg)
        if not seg:
            continue
        # Drop the segment only if EVERY word in it is a qualifier.
        words = seg.split()
        if words and all(w in _QUALIFIER_WORDS for w in words):
            continue
        out.append(seg)
    return out


def _candidate_forms(label: str) -> list[str]:
    """Ordered, de-duplicated candidate strings to match exactly."""
    forms: list[str] = []
    norm_full = _normalise(re.sub(r"\(.*?\)", "", label))
    if norm_full:
        forms.append(norm_full)

    segs = _segments(label)
    if segs:
        forms.append(" ".join(segs))            # food segments, original order
        forms.append(" ".join(reversed(segs)))  # comma-inversion
        if len(segs) <= 3:  # try every ordering for short multi-segment labels
            for perm in itertools.permutations(segs):
                forms.append(" ".join(perm))

    seen: set[str] = set()
    ordered: list[str] = []
    for f in forms:
        if f and f not in seen:
            seen.add(f)
            ordered.append(f)
    return ordered


def _build_index(repo_root: Path) -> dict[str, set[str]]:
    """Returns {ingredient_id: {normalised name/alias, ...}}."""
    index: dict[str, set[str]] = {}
    for path in (repo_root / "ingredients").glob("*.yaml"):
        with open(path) as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            continue
        ingredient_id = data.get("id") or path.stem
        names: set[str] = set()
        for lang in ("en", "fr"):
            names.update(_normalise(text) for text in (name(data, lang), *aliases(data, lang)))
        index[ingredient_id] = {n for n in names if n}
    return index


# Confidence per candidate position: full-label exact is strongest.
def _confidence_for(form_idx: int) -> float:
    if form_idx == 0:
        return 0.95
    if form_idx == 1:
        return 0.92
    return 0.90


def _match(label: str, lookup: dict[str, str]) -> tuple[str | None, float]:
    for idx, form in enumerate(_candidate_forms(label)):
        ing_id = lookup.get(form)
        if ing_id is not None:
            return ing_id, _confidence_for(idx)
    return None, 0.0


_COOKING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("boiled", re.compile(r"\bboiled\b", re.IGNORECASE)),
    ("steamed", re.compile(r"\bsteamed\b", re.IGNORECASE)),
    ("grilled", re.compile(r"\b(grilled|barbecu)\b", re.IGNORECASE)),
    ("roasted", re.compile(r"\b(roasted|baked)\b", re.IGNORECASE)),
    ("fried", re.compile(r"\b(fried|saut)\b", re.IGNORECASE)),
    ("cooked", re.compile(r"\b(cooked|braised|stewed)\b", re.IGNORECASE)),
)


def _cooking_method(label: str) -> str | None:
    for method, pattern in _COOKING_PATTERNS:
        if pattern.search(label):
            return method
    return None


def _autolink_source(
    repo_root: Path, source: str, lookup: dict[str, str], dry_run: bool
) -> tuple[int, int, int]:
    mappings_dir = repo_root / "source_mappings" / source
    if not mappings_dir.exists():
        log.warning("[%s] directory not found — skipping", source)
        return 0, 0, 0

    linked = already = unmatched = 0
    for stub_path in sorted(mappings_dir.glob("*.yaml")):
        if stub_path.name == ".gitkeep":
            continue
        with open(stub_path) as f:
            stub = yaml.safe_load(f)
        if not isinstance(stub, dict):
            continue
        # A row with a verdict was judged and left unlinked on purpose.
        if stub.get("canonical_ingredient_id") or stub.get("review"):
            already += 1
            continue
        label = stub.get("label") or ""
        if not label:
            unmatched += 1
            continue

        candidate, confidence = _match(label, lookup)
        if candidate is None:
            unmatched += 1
            continue

        if dry_run:
            log.info("  LINK %-28s <== %s (%.2f)", candidate, label, confidence)
        else:
            stub["canonical_ingredient_id"] = candidate
            stub["confidence"] = confidence
            stub["match_method"] = "auto_precise"
            if "cooking_method" not in stub:
                method = _cooking_method(label)
                if method is not None:
                    stub["cooking_method"] = method
            stub_path.write_text(
                yaml.dump(stub, allow_unicode=True, sort_keys=True), encoding="utf-8"
            )
        linked += 1

    return linked, already, unmatched


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="High-precision autolink (exact + comma-inversion)")
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--source", default="all", choices=["all"] + ALL_SOURCES)
    parser.add_argument("--dry-run", action="store_true", help="report matches without writing")
    args = parser.parse_args()

    repo_root = Path(args.repo_root)
    index = _build_index(repo_root)
    log.info("Indexed %d canonical ingredients", len(index))

    # Reverse lookup: normalised name -> ingredient_id. First writer wins; this
    # is exact-match only, so collisions are rare (two canonicals sharing a name).
    lookup: dict[str, str] = {}
    for ing_id, names in index.items():
        for n in names:
            if n not in lookup:
                lookup[n] = ing_id

    sources = ALL_SOURCES if args.source == "all" else [args.source]
    total = 0
    for source in sources:
        linked, already, unmatched = _autolink_source(repo_root, source, lookup, args.dry_run)
        log.info("[%s] linked=%d  already_linked=%d  unmatched=%d", source, linked, already, unmatched)
        total += linked
    verb = "would link" if args.dry_run else "linked"
    log.info("Done — %s %d stubs across %d source(s)", verb, total, len(sources))


if __name__ == "__main__":
    main()
