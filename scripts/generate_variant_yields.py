"""Give each variant ingredient the cooking yields of its base ingredient.

An ingredient may name a base with `variant_of: <id>`: the same food handled another way (another
pasta shape, rice variety, close fish species). A variant inherits its base's cooking behaviour only,
the yield factor and the nutrient retention of each cooking method, and nothing else: nutrition,
density and portions stay its own. A transformed food (dried banana, smoked salmon) is not a variant.

Rules, also checked by validate.py through `variant_errors`:
- the base exists, is not the variant itself and is in the same food group;
- one level only: a base has no `variant_of` of its own;
- a yield of the variant's own (any source but `variant`) always wins and is never touched;
- a base without a stored yield gives its retentions only: ingest gives the variant the yield it
  computes for the base;
- files with `source: variant` belong to this script: they are rewritten from the base, and removed
  when the base no longer has that method or the ingredient is no longer a variant.

    python scripts/generate_variant_yields.py [--check]
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

import yaml

from yield_studies import aggregate_yield, load_studies, used_studies

log = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE = "variant"
CONFIDENCE_FACTOR = 0.9


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _ingredients(repo_root: Path) -> dict[str, dict]:
    return {p.stem: _load(p) for p in (repo_root / "ingredients").glob("*.yaml")}


def variant_errors(repo_root: Path) -> list[str]:
    """Broken `variant_of` links: unknown base, self, other food group, chained."""
    ingredients = _ingredients(repo_root)
    errors = []
    for ingredient_id, data in sorted(ingredients.items()):
        base_id = data.get("variant_of")
        if not base_id:
            continue
        where = f"ingredients/{ingredient_id}.yaml: variant_of {base_id}"
        base = ingredients.get(base_id)
        if base is None:
            errors.append(f"{where}: unknown ingredient")
        elif base_id == ingredient_id:
            errors.append(f"{where}: an ingredient cannot be its own variant")
        elif base.get("food_group") != data.get("food_group"):
            errors.append(f"{where}: food group {data.get('food_group')} differs from {base.get('food_group')}")
        elif base.get("variant_of"):
            errors.append(f"{where}: the base is itself a variant of {base['variant_of']} (one level only)")
    return errors


def _expected(repo_root: Path) -> dict[Path, dict]:
    """Every variant file as it should be: one per method of the base, with the yield of the base's
    studies when there is one (see yield_studies.py) and the retention of its most confident study."""
    rel_dir = repo_root / "cooking_relationships"
    by_base: dict[str, dict[str, list[dict]]] = {}
    for (raw_id, method), entries in load_studies(repo_root).items():
        by_base.setdefault(raw_id, {})[method] = entries
    expected = {}
    for ingredient_id, data in sorted(_ingredients(repo_root).items()):
        base_id = data.get("variant_of")
        if not base_id:
            continue
        for method, entries in sorted(by_base.get(base_id, {}).items()):
            kept = sorted((e for e in entries if not e.get("ignored")),
                          key=lambda e: e.get("confidence") or 0.0, reverse=True)
            retention = next((e["nutrient_retention"] for e in kept if e.get("nutrient_retention")), None)
            yield_factor = aggregate_yield(entries)
            if yield_factor is None and not retention:
                continue
            # Without a yield, the variant gets the one ingest computes for its base.
            used = [e for es in used_studies(entries).values() for e in es] or kept
            sources = ", ".join(sorted({str(e.get("source")) for e in used}))
            best = max(float(e.get("confidence", 0.8)) for e in used)
            content = {
                "confidence": round(best * CONFIDENCE_FACTOR, 3),
                "cooking_method": method,
                "raw_id": ingredient_id,
                "source": SOURCE,
                "notes": f"Inherited from {base_id} ({sources}): variant_of in ingredients/{ingredient_id}.yaml",
            }
            if yield_factor is not None:
                content["yield_factor"] = yield_factor
            if retention:
                content["nutrient_retention"] = retention
            expected[rel_dir / f"{ingredient_id}__{method}.yaml"] = content
    return expected


def _dump(data: dict) -> str:
    return yaml.dump(data, allow_unicode=True, sort_keys=True)


def sync(repo_root: Path, write: bool) -> list[str]:
    """Bring variant files in line with their bases. Returns the changes (made, or needed when not writing)."""
    expected = _expected(repo_root)
    changes = []
    for path, content in expected.items():
        if path.exists():
            current = _load(path)
            if current.get("source") != SOURCE:
                continue  # the variant's own yield wins
            if _dump(current) == _dump(content):
                continue
            changes.append(f"update {path.name}")
        else:
            changes.append(f"add {path.name}")
        if write:
            path.write_text(_dump(content), encoding="utf-8")
    for path in sorted((repo_root / "cooking_relationships").glob("*.yaml")):
        if path not in expected and _load(path).get("source") == SOURCE:
            changes.append(f"remove {path.name}")
            if write:
                path.unlink()
    return changes


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report files out of step, exit 1 if any")
    args = parser.parse_args()

    errors = variant_errors(REPO_ROOT)
    if errors:
        raise SystemExit("\n".join(errors))
    changes = sync(REPO_ROOT, write=not args.check)
    for change in changes:
        log.info(change)
    if args.check and changes:
        raise SystemExit(f"{len(changes)} variant yield files out of step: run scripts/generate_variant_yields.py")
    log.info("%d variant yield files %s", len(changes), "out of step" if args.check else "changed")


if __name__ == "__main__":
    main()
