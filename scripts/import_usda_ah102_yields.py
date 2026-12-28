"""Import cooking yields from USDA Agriculture Handbook No. 102 (1975), table 1.

Matthews & Garrison, "Food Yields Summarized by Different Stages of Preparation", USDA Agricultural
Research Service. A US government work: public domain. The handbook is a scanned PDF, so the rows
were read by OCR and every row kept in data/usda_ah102_yields.csv was checked by hand against the
page image (item number and page are in the file).

Only pure cooking yields are kept: column 4, cooked weight as a percent of the ready-to-cook raw
weight, where column 6 lists cooking losses alone (net losses, drippings, volatiles, net change) or
the water taken up by dry legumes.
Rows that mix bone, skin or parings with the cooking loss, rows marked * (limited data), reheated,
canned or processed foods, dishes, baked goods and deep-fat frying are left out. Braised goes to
boiled and stewed to steamed, as for the other sources; pan broiled (dry skillet) goes to fried.
Existing yields are never overwritten.

    python scripts/import_usda_ah102_yields.py [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import logging
from pathlib import Path

import yaml

log = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parent.parent
REL_DIR = REPO_ROOT / "cooking_relationships"
DATA = REPO_ROOT / "data" / "usda_ah102_yields.csv"
CONFIDENCE = 0.8
METHODS = frozenset({"boiled", "steamed", "grilled", "roasted", "fried"})


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    known = {p.stem for p in (REPO_ROOT / "ingredients").glob("*.yaml")}
    written = existing = 0
    seen: set[Path] = set()
    with DATA.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            factor = round(int(row["yield_pct"]) / 100, 3)
            for ingredient in row["ingredients"].split():
                if ingredient not in known:
                    raise SystemExit(f"unknown ingredient {ingredient} (item {row['item']})")
                for method in row["methods"].split():
                    if method not in METHODS:
                        raise SystemExit(f"unknown method {method} (item {row['item']})")
                    path = REL_DIR / f"{ingredient}__{method}.yaml"
                    if path in seen:
                        raise SystemExit(f"{path.name} listed twice (item {row['item']})")
                    seen.add(path)
                    if path.exists():
                        existing += 1
                        continue
                    data = {
                        "confidence": CONFIDENCE,
                        "cooking_method": method,
                        "raw_id": ingredient,
                        "source": "usda_ah102",
                        "yield_factor": factor,
                        "notes": (f"USDA Agriculture Handbook 102 (1975), item {row['item']}: {row['food']}, "
                                  f"{row['description']}, {row['preparation'].lower()}, yield {row['yield_pct']} %"),
                    }
                    if not args.dry_run:
                        path.write_text(yaml.dump(data, allow_unicode=True, sort_keys=True), encoding="utf-8")
                    written += 1
    log.info("%s %d yields, %d already present", "would write" if args.dry_run else "wrote",
             written, existing)


if __name__ == "__main__":
    main()
