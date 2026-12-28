"""Average our retention factors with the Finnish and Norwegian ones.

Fineli (Finland) and Matvaretabellen (Norway) publish, in the EFSA EU Food Composition Database
2026, the retention factor they apply to each ingredient of their recipes: the share of a
nutrient left after boiling, frying or grilling that food. Both datasets are CC BY 4.0; the
snapshot is `pocket-nutrition-data/snapshots/efsa_fcdb_2026/` (its README lists the terms).

No table is the reference. Each one is a study, and a relationship gets the mean of the studies
that describe it:
- the USDA table of scripts/generate_retention_factors.py, by food group and method, where a
  nutrient it does not list is kept in full (1.0);
- Fineli and Matvaretabellen, each through the FoodEx2 code of the ingredient: the median of the
  factors the dataset publishes for foods with that code and that cooking method.

Rules:
- a dataset counts for a nutrient with at least MIN_FACTORS published factors;
- a dataset whose factors for a food and method are all 1 is not a study of it: for these
  datasets that means "no factor applied", not a measured absence of loss;
- a relationship no Nordic dataset describes keeps the USDA table alone and is not touched;
- variant relationships are skipped: scripts/generate_variant_yields.py copies the parent's;
- a nutrient kept in full (mean at or above FULL_RETENTION) is not written.

The script is idempotent: the USDA side is read from the table, never from the file.

Usage:
    python scripts/import_efsa_retention.py [--snapshot-dir DIR] [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import logging
from collections import defaultdict
from pathlib import Path
from statistics import mean, median
from typing import Iterator

import yaml

from generate_retention_factors import _USDA_RETENTION

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = REPO_ROOT.parent / "pocket-nutrition-data" / "snapshots" / "efsa_fcdb_2026"
DATASETS = ("fineli", "matvaretabellen")
FULL_RETENTION = 0.995   # a factor at or above this is "kept in full"
MIN_FACTORS = 3          # published factors a dataset needs before its median counts

# Preparation method as published → our cooking method. "Boiling and undraining" keeps the
# cooking water (soups, porridge), so it says nothing about a drained food and is left out.
METHODS: dict[str, str] = {
    "Boiling": "boiled",
    "Boiling and draining": "boiled",
    "Frying": "fried",
    "Broiling/grilling": "grilled",
}

# EFSA parameter code → nutrient key of nutrient_retention. Energy, water and macronutrients
# are left out: the yield factor already accounts for them.
NUTRIENTS: dict[str, str] = {
    "RF-00000067-CHE": "sodium_mg",
    "RF-00000053-CHE": "potassium_mg",
    "RF-00000007-CHE": "calcium_mg",
    "RF-00000060-CHE": "magnesium_mg",
    "RF-00000031-CHE": "phosphorus_mg",
    "RF-00000164-CHE": "iron_mg",
    "RF-00000205-CHE": "zinc_mg",
    "RF-00000423-NTR": "vitamin_a_ug",
    "RF-00000427-NTR": "vitamin_d_ug",
    "RF-00000426-NTR": "vitamin_c_mg",
    "RF-00000425-NTR": "vitamin_b6_mg",
    "RF-00000424-NTR": "vitamin_b12_ug",
    "RF-00000349-NTR": "niacin_mg",
}

Study = dict[str, float]                      # nutrient → retention factor of one dataset
Studies = dict[tuple[str, str], list[Study]]  # (FoodEx2 code, cooking method) → one per dataset


def read_table(directory: Path, table: str) -> Iterator[dict[str, str]]:
    with gzip.open(directory / f"{table}.csv.gz", "rt", encoding="utf-8", newline="") as fh:
        yield from csv.DictReader(fh)


def load_studies(snapshot: Path) -> Studies:
    """The Nordic studies of each (FoodEx2 code, cooking method), one per dataset."""
    foodex2 = {(r["dataset"], r["food_code"]): r["foodex2_code"]
               for r in read_table(snapshot, "foods") if r["dataset"] in DATASETS}
    nutrient = {(r["dataset"], r["component_code"]): NUTRIENTS[r["efsa_param_code"]]
                for r in read_table(snapshot, "components") if r["efsa_param_code"] in NUTRIENTS}
    published: dict[tuple[str, str, str], dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in read_table(snapshot, "retention_factors"):
        code = foodex2.get((row["dataset"], row["food_code"]))
        method = METHODS.get(row["preparation_method"])
        key = nutrient.get((row["dataset"], row["component_code"]))
        if code and method and key and row["retention_factor"]:
            published[(row["dataset"], code, method)][key].append(float(row["retention_factor"]))
    studies: Studies = defaultdict(list)
    for (_dataset, code, method), by_nutrient in sorted(published.items()):
        study = {key: median(values) for key, values in by_nutrient.items() if len(values) >= MIN_FACTORS}
        if any(value < FULL_RETENTION for value in study.values()):
            studies[(code, method)].append(study)
    return dict(studies)


def mean_retention(usda: Study | None, nordic: list[Study]) -> Study:
    """Mean of the studies per nutrient; nutrients kept in full are left out."""
    retention: Study = {}
    for key in sorted(set(NUTRIENTS.values())):
        values = [study[key] for study in nordic if key in study]
        if usda is not None:
            values.append(usda.get(key, 1.0))
        if not values:
            continue
        kept = round(mean(values), 2)
        if kept < FULL_RETENTION:
            retention[key] = kept
    return retention


def load_ingredients() -> dict[str, dict]:
    ingredients = {}
    for path in (REPO_ROOT / "ingredients").glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("id"):
            ingredients[data["id"]] = data
    return ingredients


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--dry-run", action="store_true", help="log without writing")
    args = parser.parse_args()

    studies = load_studies(args.snapshot_dir)
    ingredients = load_ingredients()
    described = written = 0
    for path in sorted((REPO_ROOT / "cooking_relationships").glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("source") == "variant":
            continue
        ingredient = ingredients.get(data.get("raw_id")) or {}
        method = data.get("cooking_method")
        nordic = studies.get((ingredient.get("foodex2", ""), method))
        if not nordic:
            continue
        described += 1
        usda = _USDA_RETENTION.get((ingredient.get("food_group"), method))
        retention = mean_retention(usda, nordic)
        if retention == (data.get("nutrient_retention") or {}):
            continue
        log.info("%s %s (%d studies): %s", "DRY" if args.dry_run else "SET", path.stem,
                 len(nordic) + (usda is not None), retention)
        written += 1
        if not args.dry_run:
            updated = {**{k: v for k, v in data.items() if k != "nutrient_retention"},
                       **({"nutrient_retention": retention} if retention else {})}
            path.write_text(
                yaml.dump(updated, allow_unicode=True, default_flow_style=False, sort_keys=True),
                encoding="utf-8",
            )
    log.info("%d relationships described by a Nordic dataset, %d %s",
             described, written, "would change" if args.dry_run else "changed")


if __name__ == "__main__":
    main()
