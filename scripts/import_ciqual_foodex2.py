"""Set the EFSA FoodEx2 base term of ingredients linked to Ciqual foods.

The EFSA EU Food Composition Database 2026 codes every food of its 16 national tables in FoodEx2,
the ANSES Ciqual 2025 table included. EFSA offers it only as a dashboard export ("Food" table,
https://www.efsa.europa.eu/en/microstrategy/food-composition-data-2026, Export tab), so the file
is passed by path. Source: EFSA EU Food Composition Database 2026, ANSES Ciqual 2025 dataset;
re-use authorised with EFSA acknowledged as the source (EFSA legal notice), Ciqual under the
Licence Ouverte.

Like scripts/import_bls_foodex2.py, an ingredient takes the base term without facets, and one
whose Ciqual foods disagree is listed for review. An existing value (from BLS) is kept unless
--overwrite is passed; disagreements with it are logged.

Usage:
    python scripts/import_ciqual_foodex2.py --food-table "<export>.xlsx" [--dry-run] [--overwrite]
"""
from __future__ import annotations

import argparse
import csv
import logging
import re
from collections import defaultdict
from pathlib import Path

import yaml

from import_bls_foodex2 import set_foodex2

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
CIQUAL_DATASET = re.compile(r"^Anses\b.*CIQUAL", re.I)
CODE_COLUMN = "Original food code"
FOODEX2_COLUMN = "FoodEx2 code"
DATASET_COLUMN = "Dataset name"


def _rows(path: Path):
    """Rows of the export as dicts; the xlsx export has two blank lines above its header."""
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            yield from csv.DictReader(f)
        return
    import openpyxl  # only needed for the xlsx export

    sheet = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    header = None
    for values in sheet.iter_rows(values_only=True):
        if header is None:
            if DATASET_COLUMN in values:
                header = values
            continue
        yield dict(zip(header, values))


def load_base_terms(path: Path) -> dict[str, str]:
    """Ciqual food code → FoodEx2 base term."""
    terms = {}
    for row in _rows(path):
        if not CIQUAL_DATASET.search(str(row.get(DATASET_COLUMN) or "")):
            continue
        code, foodex2 = row.get(CODE_COLUMN), row.get(FOODEX2_COLUMN)
        if code is not None and foodex2:
            terms[str(code).strip()] = str(foodex2).strip().split("#", 1)[0]
    return terms


def ingredient_base_terms(repo_root: Path, base_terms: dict[str, str]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    for path in (repo_root / "source_mappings" / "ciqual").glob("*.yaml"):
        data = yaml.safe_load(path.read_text()) or {}
        ingredient_id = data.get("canonical_ingredient_id")
        term = base_terms.get(str(data.get("source_id", path.stem)))
        if ingredient_id and not ingredient_id.startswith("_") and term:
            found[ingredient_id].add(term)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--food-table", type=Path, required=True,
                        help="EFSA EU FCDB 'Food' table export (.xlsx or .csv)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    base_terms = load_base_terms(args.food_table)
    log.info("%d Ciqual foods with a FoodEx2 code", len(base_terms))
    found = ingredient_base_terms(args.repo_root, base_terms)
    written = 0
    for ingredient_id, terms in sorted(found.items()):
        if len(terms) > 1:
            log.warning("REVIEW %s: Ciqual foods disagree (%s)", ingredient_id, ", ".join(sorted(terms)))
            continue
        path = args.repo_root / "ingredients" / f"{ingredient_id}.yaml"
        if not path.exists():
            continue
        term = terms.pop()
        current = re.search(r"(?m)^foodex2: (\S+)$", path.read_text())
        if current and current.group(1) != term:
            log.warning("DIFFERS %s: has %s, Ciqual says %s", ingredient_id, current.group(1), term)
        if set_foodex2(path, term, args.overwrite, args.dry_run):
            written += 1
    log.info("Done — %d ingredients %s", written, "would change" if args.dry_run else "updated")


if __name__ == "__main__":
    main()
