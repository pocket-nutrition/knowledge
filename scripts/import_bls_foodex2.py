"""Set the EFSA FoodEx2 base term of ingredients linked to BLS 4.0 foods.

The Max Rubner-Institut assigned a FoodEx2 code by hand to every BLS 4.0 food (Sandfuchs &
Zitzmann 2026, doi 10.5281/zenodo.25248857, CC BY 4.0). An ingredient takes the base term of the
BLS foods it is linked to, without facets: `A003D` (rice) for both white rice raw `A003D` and
boiled `A003D#F28.A07GL`, since the cooked state lives in the cooking relationships.

An ingredient whose BLS foods disagree on the base term is left out and listed for review. An
existing foodex2 value is never overwritten unless --overwrite is passed.

Usage:
    python scripts/import_bls_foodex2.py [--dry-run] [--overwrite]
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import re
import urllib.request
from collections import defaultdict
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
SSSOM_URL = "https://zenodo.org/api/records/25248857/files/FoodEx2_BLSv4.0_SSSOM_v1.0.csv/content"
CACHE_NAME = "FoodEx2_BLSv4.0_SSSOM_v1.0.csv"


def load_base_terms(cache_dir: Path) -> dict[str, str]:
    """BLS code → FoodEx2 base term."""
    path = cache_dir / CACHE_NAME
    if not path.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        log.info("Downloading %s ...", SSSOM_URL)
        urllib.request.urlretrieve(SSSOM_URL, path)
    text = path.read_text(encoding="utf-8-sig")
    rows = csv.DictReader(io.StringIO(text), delimiter=";")
    return {r["subject_id"].strip(): r["object_id"].strip().split("#", 1)[0]
            for r in rows if r.get("subject_id") and r.get("object_id")}


def ingredient_base_terms(repo_root: Path, base_terms: dict[str, str]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    for path in (repo_root / "source_mappings" / "bls").glob("*.yaml"):
        data = yaml.safe_load(path.read_text()) or {}
        ingredient_id = data.get("canonical_ingredient_id")
        term = base_terms.get(str(data.get("source_id", path.stem)))
        if ingredient_id and not ingredient_id.startswith("_") and term:
            found[ingredient_id].add(term)
    return found


def set_foodex2(path: Path, term: str, overwrite: bool, dry_run: bool) -> bool:
    text = path.read_text()
    current = re.search(r"(?m)^foodex2: (\S+)$", text)
    if current and (current.group(1) == term or not overwrite):
        return False
    if current:
        text = text[:current.start()] + f"foodex2: {term}" + text[current.end():]
    else:
        text = re.sub(r"(?m)^(food_group: .*)$", rf"\1\nfoodex2: {term}", text, count=1)
    if not dry_run:
        path.write_text(text)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")) / "pocket-nutrition",
    )
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    found = ingredient_base_terms(args.repo_root, load_base_terms(args.cache_dir))
    written = 0
    for ingredient_id, terms in sorted(found.items()):
        if len(terms) > 1:
            log.warning("REVIEW %s: BLS foods disagree (%s)", ingredient_id, ", ".join(sorted(terms)))
            continue
        path = args.repo_root / "ingredients" / f"{ingredient_id}.yaml"
        if path.exists() and set_foodex2(path, terms.pop(), args.overwrite, args.dry_run):
            written += 1
    log.info("Done — %d ingredients %s", written, "would change" if args.dry_run else "updated")


if __name__ == "__main__":
    main()
