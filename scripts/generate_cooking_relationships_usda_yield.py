"""Generate cooking_relationships from USDA Table of Cooking Yields for Meat & Poultry.

Reads from the usda_cooking_yields PostgreSQL table (populated by pocket-nutrition-data's
UsdaCookingYieldsLoader) and writes YAML files into cooking_relationships/.

Source: USDA_CookingYields_MeatPoultry02.xlsx — direct weight-loss measurements
        from controlled USDA cooking studies (Release 2, 2014).
        More accurate than energy-ratio estimates used in *_pair scripts.

Requires:
    DATABASE_URL env var pointing to the Pocket Nutrition PostgreSQL database.
    The usda_cooking_yields table must be populated first:
        python pocket-nutrition-data/main.py --loader usda_cooking_yields

Usage:
    DATABASE_URL=postgresql://... python scripts/generate_cooking_relationships_usda_yield.py [--dry-run]
    python scripts/generate_cooking_relationships_usda_yield.py --dry-run --report-unmapped
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import unicodedata
from pathlib import Path

import yaml
from sqlalchemy import create_engine, text

from food_names import name

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
COOKING_REL_DIR = REPO_ROOT / "cooking_relationships"

DEFAULT_DATABASE_URL = "postgresql://pocket_nutrition:pocket_nutrition@postgresql:5432/pocket_nutrition"

_COOKING_TERMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(grilled?|grilling|broiled?|broiling|barbecued?|pan.broiled?)\b", re.I), "grilled"),
    (re.compile(r"\b(roasted?|roasting|baked?|baking|oven|dry.heat)\b", re.I), "roasted"),
    (re.compile(r"\b(steamed?|steaming|moist.heat)\b", re.I), "steamed"),
    (re.compile(r"\b(boiled?|boiling|poached?|poaching|simmered?|stewed?|braised?)\b", re.I), "boiled"),
    (re.compile(r"\b(fried?|frying|deep.fried?|pan.fried?|pan.browned?|stir.fried?|sauteed?|sauted?)\b", re.I), "fried"),
    (re.compile(r"\b(cooked?|cooking|microwaved?|casseroled?)\b", re.I), "cooked"),
]

_ALL_COOKING = re.compile(
    r"\b(grilled?|grilling|broiled?|broiling|barbecued?|pan.broiled?|"
    r"roasted?|roasting|baked?|baking|oven|dry.heat|"
    r"steamed?|steaming|moist.heat|"
    r"boiled?|boiling|poached?|poaching|simmered?|stewed?|braised?|"
    r"fried?|frying|deep.fried?|pan.fried?|pan.browned?|stir.fried?|sauteed?|sauted?|"
    r"cooked?|cooking|microwaved?|casseroled?|pressure.cooked?)\b",
    re.I,
)

# Noise phrases specific to USDA food descriptions that hurt ingredient matching.
_USDA_NOISE = re.compile(
    r"\b(broiler.fryers?|broilers?\s+or\s+fryers?|meat\s+and\s+skin|meat\s+only|"
    r"separable\s+lean\s+and\s+fat|all\s+grades|all\s+classes|"
    r"including\s+skin|enhanced|boneless|unspecified|full)\b"
    r"|\btrimmed\s+to\s+[\d/\"' ]+(?:fat)?\b"
    r"|\([^)]*\)",
    re.I,
)

_EN_STOPWORDS = frozenset(
    "a an the of in on at to for with and or by from as is are was were be been "
    "being have has had do does did not no nor so yet both either neither each "
    "few more most other some such up out into than then when where who which "
    "this that these those only well done medium rare".split()
)

_SOFT_MIN_TOKEN_LEN = 2
_SOFT_MIN_OVERLAP = 2


def _normalise(name: str) -> str:
    name = name.lower()
    name = unicodedata.normalize("NFD", name)
    return "".join(c for c in name if unicodedata.category(c) != "Mn")


def _clean_usda_description(desc: str) -> str:
    """Strip USDA-specific noise to improve ingredient matching.

    USDA descriptions follow the pattern:
      "Animal, cut/part, fat details, preparation, all grades"
    We keep only the first 3 comma-separated parts (where the meaningful
    cut info lives) and remove known noise phrases.
    """
    parts = [p.strip() for p in desc.split(",")]
    cleaned = " ".join(parts[:3])
    cleaned = _USDA_NOISE.sub(" ", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _significant_tokens(normalised: str) -> frozenset[str]:
    cleaned = _ALL_COOKING.sub("", normalised)
    tokens = re.findall(r"[a-z]+", cleaned)
    return frozenset(
        t for t in tokens
        if len(t) >= 3 and t not in _EN_STOPWORDS
    )


def _cooking_method(text_: str) -> str | None:
    for pattern, method in _COOKING_TERMS:
        if pattern.search(text_):
            return method
    return None


def _build_ingredient_en_index(repo_root: Path) -> dict[str, tuple[str, frozenset[str]]]:
    result: dict[str, tuple[str, frozenset[str]]] = {}
    for path in (repo_root / "ingredients").glob("*.yaml"):
        with open(path) as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            continue
        name_en = name(data, "en")
        if not name_en:
            continue
        ingredient_id = data.get("id") or path.stem
        norm = _normalise(name_en)
        result[ingredient_id] = (norm, _significant_tokens(norm))
    return result


def _soft_match_ingredient(
    norm: str,
    index: dict[str, tuple[str, frozenset[str]]],
) -> tuple[str, int] | tuple[None, int]:
    tokens = _significant_tokens(norm)
    if len(tokens) < _SOFT_MIN_TOKEN_LEN:
        return None, 0
    best_id: str | None = None
    best_overlap = 0
    for ingredient_id, (_, ing_tokens) in index.items():
        overlap = len(tokens & ing_tokens)
        if overlap >= _SOFT_MIN_OVERLAP and overlap > best_overlap:
            best_overlap = overlap
            best_id = ingredient_id
    return best_id, best_overlap


def _fetch_rows(database_url: str) -> list[tuple[str, str, float]]:
    engine = create_engine(database_url, pool_pre_ping=True)
    with engine.connect() as conn:
        result = conn.execute(text(
            "SELECT food_description, cooking_description, cooking_yield_pct "
            "FROM usda_cooking_yields "
            "WHERE cooking_yield_pct BETWEEN 5 AND 200 "
            "ORDER BY food_description, cooking_description"
        ))
        return list(result.fetchall())


def _variant_slug(food_desc: str) -> str:
    """Derive a short unique slug from the original USDA food description."""
    slug = re.sub(r"[^a-z0-9]+", "_", food_desc.lower()).strip("_")
    return slug[:64]


def _remove_old_non_variant_usda_files(output_dir: Path, dry_run: bool) -> int:
    """Delete legacy {raw_id}__{method}.yaml files written by this script (source: usda_yield_mp_r2).

    These are superseded by the new {raw_id}__{method}__{variant}.yaml naming.
    """
    removed = 0
    for path in output_dir.glob("*.yaml"):
        parts = path.stem.split("__")
        if len(parts) != 2:
            continue
        try:
            data = yaml.safe_load(path.read_text())
        except yaml.YAMLError:
            continue
        if isinstance(data, dict) and data.get("source") == "usda_yield_mp_r2":
            if dry_run:
                print(f"[dry-run/remove-legacy] {path.name}")
            else:
                path.unlink()
                log.debug("Removed legacy file %s", path.name)
            removed += 1
    return removed


def _generate(
    dry_run: bool,
    output_dir: Path,
    database_url: str,
    report_unmapped: bool,
    overwrite: bool,
) -> None:
    rows = _fetch_rows(database_url)
    log.info("Fetched %d rows from usda_cooking_yields", len(rows))

    ingredient_index = _build_ingredient_en_index(REPO_ROOT)
    log.info("Built ingredient EN index: %d entries", len(ingredient_index))

    output_dir.mkdir(parents=True, exist_ok=True)

    removed = _remove_old_non_variant_usda_files(output_dir, dry_run)
    if removed:
        log.info("Removed %d legacy (non-variant) usda_yield_mp_r2 files", removed)

    written = skipped_exists = skipped_no_mapping = skipped_no_method = skipped_bad_yield = 0
    written_this_run: set[str] = set()

    for food_desc, cook_desc, yield_pct in rows:
        yield_factor = round(yield_pct / 100.0, 4)
        if not (0.1 <= yield_factor <= 5.0):
            skipped_bad_yield += 1
            continue

        method = _cooking_method(cook_desc) or _cooking_method(food_desc)
        if not method:
            skipped_no_method += 1
            continue

        food_clean = _clean_usda_description(food_desc)
        food_norm = _normalise(food_clean)
        canonical_id, overlap = _soft_match_ingredient(food_norm, ingredient_index)
        if not canonical_id:
            skipped_no_mapping += 1
            if report_unmapped:
                print(f"[unmapped] food={food_desc!r} cleaned={food_clean!r} cook={cook_desc!r} yield={yield_pct}")
            continue

        confidence = 0.90 if overlap >= 3 else 0.75

        # One file per USDA measurement; variant slug preserves the original description.
        # Community aggregates variants by (raw_id, method) before writing to Redis.
        variant = _variant_slug(food_desc)
        filename = f"{canonical_id}__{method}__{variant}.yaml"
        # Deduplicate slug collisions within the same run.
        counter = 1
        while filename in written_this_run:
            filename = f"{canonical_id}__{method}__{variant}_{counter}.yaml"
            counter += 1
        out_path = output_dir / filename

        already_exists = out_path.exists()
        if already_exists and not overwrite:
            skipped_exists += 1
            continue

        data = {
            "confidence": confidence,
            "cooking_method": method,
            "notes": f"USDA Cooking Yields for Meat and Poultry, Release 2 (2014) — {food_desc} / {cook_desc}",
            "raw_id": canonical_id,
            "source": "usda_yield_mp_r2",
            "yield_factor": yield_factor,
        }

        action = "overwrite" if already_exists else "write"
        if dry_run:
            print(
                f"[dry-run/{action}] {filename}: yield_factor={yield_factor} "
                f"confidence={confidence} (food={food_desc!r} → method={method})"
            )
        else:
            with open(out_path, "w") as f:
                yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=True)
            log.debug("%s %s", action, filename)

        written_this_run.add(filename)
        written += 1

    log.info(
        "Done — written=%d, skipped(exists)=%d, skipped(no_mapping)=%d, "
        "skipped(no_method)=%d, skipped(bad_yield)=%d",
        written, skipped_exists, skipped_no_mapping, skipped_no_method, skipped_bad_yield,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(
        description="Generate cooking_relationships from USDA Cooking Yields table (meat & poultry)"
    )
    parser.add_argument("--dry-run", action="store_true", help="Print without writing files")
    parser.add_argument("--output-dir", type=Path, default=COOKING_REL_DIR)
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        help="PostgreSQL DSN (default: DATABASE_URL env var)",
    )
    parser.add_argument(
        "--report-unmapped",
        action="store_true",
        help="Print rows that could not be matched to a canonical ingredient",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing YAML files (replaces other sources with usda_yield_mp_r2 data)",
    )
    args = parser.parse_args()

    _generate(
        dry_run=args.dry_run,
        output_dir=args.output_dir,
        database_url=args.database_url,
        report_unmapped=args.report_unmapped,
        overwrite=args.overwrite,
    )


if __name__ == "__main__":
    main()
