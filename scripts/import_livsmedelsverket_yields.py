"""Import cooking yields from the Swedish recipes of the EFSA EU Food Composition Database 2026.

Livsmedelsverket (Sweden, CC BY 4.0) publishes its cooked foods as recipes: the raw food, what
is added, and the weight yield factor of each ingredient (cooked weight / raw weight). The
snapshot is `pocket-nutrition-data/snapshots/efsa_fcdb_2026/` (its README lists the terms).

A recipe is a study of `<ingredient> <method>` when one raw food makes at least MAIN_SHARE of
it and that food is linked to an ingredient (source_mappings/livsmedelsverket/, raw rows only).
- Only salt or water added: the study counts. File `<id>__<method>.yaml`, or
  `<id>__<method>__livsmedelsverket.yaml` beside another study of the pair.
- Anything else added (fat, mostly): the study is recorded with `ignored`, because the cooked
  weight includes what was added and the platform must not add that transformation itself.
  File `<id>__<method>__livsmedelsverket_added.yaml`, written only for a pair that
  has another study.
Several recipes of one pair are one study, their mean. See yield_studies.py for how the
studies of a pair become its yield.

    python scripts/import_livsmedelsverket_yields.py [--snapshot-dir DIR] [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import logging
import re
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Iterator

import yaml

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
REL_DIR = REPO_ROOT / "cooking_relationships"
MAPPINGS_DIR = REPO_ROOT / "source_mappings" / "livsmedelsverket"
DEFAULT_SNAPSHOT = REPO_ROOT.parent / "pocket-nutrition-data" / "snapshots" / "efsa_fcdb_2026"
DATASET = "livsmedelsverket"
SOURCE = "livsmedelsverket_yield"
CONFIDENCE = 0.8
MAIN_SHARE = 90.0   # g per 100 g of recipe the cooked food must make
MIN_YIELD, MAX_YIELD = 0.1, 5.0
NO_FACTOR = 1.0     # the dataset's "no factor applied", not a measured absence of change

# Recipe name → our cooking method, first match wins. Deep-frying is left out: the oil is part
# of the method, so its weight change is never the food's alone.
METHODS: tuple[tuple[str, str], ...] = (
    (r"deep[- ]fried", ""),
    (r"\b(pan-fried|stir-fried|fried)\b", "fried"),
    (r"\bboiled\b", "boiled"),
    (r"\bsteamed\b", "steamed"),
    (r"\bgrilled\b", "grilled"),
    (r"\b(roasted|oven[- ]baked|baked|oven)\b", "roasted"),
)
NEUTRAL = re.compile(r"\b(salt|water)\b", re.IGNORECASE)


def read_table(directory: Path, table: str) -> Iterator[dict[str, str]]:
    with gzip.open(directory / f"{table}.csv.gz", "rt", encoding="utf-8", newline="") as fh:
        yield from csv.DictReader(fh)


def cooking_method(recipe_name: str) -> str | None:
    for pattern, method in METHODS:
        if re.search(pattern, recipe_name, re.IGNORECASE):
            return method or None
    return None


def raw_ingredient_of() -> dict[str, str]:
    """Swedish food code → our ingredient, for rows linked as raw."""
    linked = {}
    for path in MAPPINGS_DIR.glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        target = data.get("canonical_ingredient_id")
        if target and target != "_composite" and data.get("cooking_method") in (None, "raw"):
            linked[str(data["source_id"])] = target
    return linked


def collect(snapshot: Path) -> dict[tuple[str, str, bool], list[tuple[float, str]]]:
    """(ingredient, method, something added) → [(yield, recipe description)]."""
    names = {r["food_code"]: r["name_en"] for r in read_table(snapshot, "foods") if r["dataset"] == DATASET}
    recipes: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in read_table(snapshot, "recipe_ingredients"):
        if row["dataset"] == DATASET and row["amount"]:
            recipes[row["recipe_id"]].append(row)
    linked = raw_ingredient_of()
    studies: dict[tuple[str, str, bool], list[tuple[float, str]]] = defaultdict(list)
    for recipe_id, rows in recipes.items():
        name = names.get(recipe_id, "")
        method = cooking_method(name)
        main = max(rows, key=lambda r: float(r["amount"]))
        ingredient = linked.get(main["ingredient_food_code"])
        if not method or not ingredient or float(main["amount"]) < MAIN_SHARE or not main["weight_yield_factor"]:
            continue
        factor = float(main["weight_yield_factor"])
        if not MIN_YIELD <= factor <= MAX_YIELD or factor == NO_FACTOR:
            continue
        added = [names.get(r["ingredient_food_code"]) or f"food {r['ingredient_food_code']}"
                 for r in rows if r is not main]
        extra = sorted(a for a in added if not NEUTRAL.search(a))
        described = f'"{name}" ({recipe_id})' + (f", with {', '.join(extra)}" if extra else "")
        studies[(ingredient, method, bool(extra))].append((factor, described))
    return studies


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--dry-run", action="store_true", help="log without writing")
    args = parser.parse_args()

    written = 0
    for (ingredient, method, added), recipes in sorted(collect(args.snapshot_dir).items()):
        plain = REL_DIR / f"{ingredient}__{method}.yaml"
        current = (yaml.safe_load(plain.read_text(encoding="utf-8")) or {}) if plain.exists() else None
        if added:
            if current is None:
                continue  # an ignored study alone describes nothing
            path = REL_DIR / f"{ingredient}__{method}__livsmedelsverket_added.yaml"
        elif current is None or current.get("source") == SOURCE:
            path = plain
        else:
            path = REL_DIR / f"{ingredient}__{method}__livsmedelsverket.yaml"
        data = {
            "confidence": CONFIDENCE,
            "cooking_method": method,
            "raw_id": ingredient,
            "source": SOURCE,
            "yield_factor": round(mean(factor for factor, _ in recipes), 4),
            "notes": "Livsmedelsverket weight yield factor, recipe " + "; ".join(d for _, d in recipes),
        }
        if added:
            data["ignored"] = "cooked with an added ingredient: the cooked weight includes it"
        text = yaml.dump(data, allow_unicode=True, sort_keys=True, width=1000)
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        log.info("%s %s: %s%s", "DRY" if args.dry_run else "SET", path.stem, data["yield_factor"],
                 " (ignored)" if added else "")
        written += 1
        if not args.dry_run:
            path.write_text(text, encoding="utf-8")
    log.info("%d study files %s", written, "would be written" if args.dry_run else "written")


if __name__ == "__main__":
    main()
