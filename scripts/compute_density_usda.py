"""Fill per-state density_g_ml in ingredient YAML files from USDA household measures.

USDA lists household measures for each food: "1 cup = 158 g" for cooked white
rice (SR Legacy), "1 cup = 180 g" for lentils cooked from dried (FNDDS). A
volume measure divided by its gram weight is the food's density in the state
USDA weighed it in.

The state comes from the source mapping: a cooking method (boiled, roasted, …)
fills states.cooked, raw or dry fills states.raw. A mapping with no cooking
method falls back on the USDA description ("…, cooked", "…, raw"); a row whose
state cannot be told is skipped. The API uses the density of the state the
user measured in, so a cooked density never fills a raw state.

SR Legacy cooked rows are mostly left unlinked, since ingredient profiles are
raw; such a row is credited to the ingredient its raw row is linked to.

Existing values are never overwritten unless --overwrite is passed. A missing
states.cooked entry is created unless the ingredient is not eaten cooked or is
sold ready to eat (typical_state processed).

Usage:
    python scripts/compute_density_usda.py [--dry-run] [--overwrite] [--state raw|cooked]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import statistics
import urllib.request
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
FDC = "https://fdc.nal.usda.gov/fdc-datasets/"


@dataclass(frozen=True)
class Source:
    mapping_dir: str
    url: str
    cache_name: str
    json_key: str


SOURCES = (
    Source("usda_sr", FDC + "FoodData_Central_sr_legacy_food_json_2018-04.zip",
           "usda_sr_legacy_2018.zip", "SRLegacyFoods"),
    Source("usda", FDC + "FoodData_Central_survey_food_json_2024-10-31.zip",
           "usda_fndds_2024.zip", "SurveyFoods"),
)


@dataclass(frozen=True)
class Food:
    description: str
    # (number of units, measure text, gram weight)
    portions: tuple[tuple[float, str, float], ...]


# Household volume measures, matched at the start of the measure text.
# "oz" alone is a weight and is deliberately absent.
_VOLUME_ML: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"^cups?\b", re.I), 236.588),
    (re.compile(r"^fl\.?\s*oz\b", re.I), 29.574),
    (re.compile(r"^(tbsp|tablespoons?)\b", re.I), 14.787),
    (re.compile(r"^(tsp|teaspoons?)\b", re.I), 4.929),
    (re.compile(r"^(pints?|pt)\b", re.I), 473.176),
    (re.compile(r"^(quarts?|qt)\b", re.I), 946.353),
    (re.compile(r"^(ml|milliliters?)\b", re.I), 1.0),
    (re.compile(r"^(liters?|litres?)\b", re.I), 1000.0),
]
# FNDDS writes the amount into the text: "1 cup", "1/2 cup, cooked".
_FNDDS_AMOUNT = re.compile(r"^\s*(\d+)(?:\s*/\s*(\d+))?\s+(.*)$")
# A measure of the food in another state than the row ("1 oz dry, yield after
# cooking" on a cooked row), or of a drink poured over ice.
_OTHER_STATE_MEASURE = {
    "cooked": re.compile(r"\b(dry|uncooked|raw|yield|ice)\b", re.I),
    "raw": re.compile(r"\b(cooked|prepared|yield|ice)\b", re.I),
}

# Rows weighed for another product than the ingredient they are linked to.
_OTHER_PRODUCT = re.compile(r"\b(baby|toddler|infant)|\bas ingredient\b|\brestaurant\b", re.I)

# Plausible bounds for a food measured by volume; outside them the measure is
# a data error (e.g. a "cup" of whole pieces weighed with refuse).
_MIN_DENSITY = 0.05
_MAX_DENSITY = 2.0

_RAW_METHODS = {"raw", "dry"}
_COOKED_METHODS = {"cooked", "boiled", "steamed", "roasted", "grilled", "fried"}
_COOKED_WORDS = re.compile(
    r"\b(cooked|boiled|steamed|roasted|baked|grilled|broiled|braised|stewed|"
    r"fried|simmered|microwaved|poached|blanched)\b",
    re.I,
)
_RAW_WORDS = re.compile(r"\b(raw|dry|dried|uncooked)\b", re.I)
# A dried form of the food (freeze-dried shallots, dried seaweed): far lighter
# per cup than the fresh food, so it only counts when no fresh row exists.
_DRIED_WORDS = re.compile(r"\b(dried|freeze-dried|dehydrated)\b", re.I)
# Comma-separated parts of a USDA description that say how the food was
# handled, not what it is: dropped to pair a cooked row with its raw row.
_HANDLING_PARTS = re.compile(
    r"^(raw|dry|dried|uncooked|drained|mature seeds|enriched|unenriched|"
    r"with(out)? (added )?salt|.*\b(cooked|boiled|steamed|roasted|baked|"
    r"grilled|broiled|braised|stewed|fried|simmered|microwaved|poached)\b.*)$",
    re.I,
)


def _download(source: Source, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / source.cache_name
    if not path.exists():
        log.info("Downloading %s ...", source.url)
        urllib.request.urlretrieve(source.url, path)
    return path


def _portions(raw: dict, source: Source) -> tuple[float, str, float] | None:
    grams = raw.get("gramWeight")
    if not grams:
        return None
    if source.mapping_dir == "usda_sr":
        return (raw.get("amount") or 1.0, (raw.get("modifier") or "").strip(), grams)
    match = _FNDDS_AMOUNT.match(raw.get("portionDescription") or "")
    if not match:
        return None
    amount = int(match[1]) / int(match[2] or 1)
    return (amount, match[3].strip(), grams)


def load_foods(source: Source, cache_dir: Path) -> dict[str, Food]:
    with zipfile.ZipFile(_download(source, cache_dir)) as zf:
        json_name = next(n for n in zf.namelist() if n.endswith(".json"))
        with zf.open(json_name) as fh:
            foods = json.load(fh)[source.json_key]
    return {
        str(f["fdcId"]): Food(
            f.get("description", ""),
            tuple(p for p in (_portions(r, source) for r in f.get("foodPortions", [])) if p),
        )
        for f in foods
    }


def _volume_ml(measure: str) -> float | None:
    for pattern, ml in _VOLUME_ML:
        if pattern.search(measure):
            return ml
    return None


def density_from_portions(
    portions: tuple[tuple[float, str, float], ...], state: str
) -> float | None:
    """Median density over volume measures; plain measures ("cup") win over
    qualified ones ("cup, chopped") because they are how people measure."""
    plain: list[float] = []
    qualified: list[float] = []
    for amount, measure, grams in portions:
        ml = _volume_ml(measure)
        if not ml or not amount or _OTHER_STATE_MEASURE[state].search(measure):
            continue
        density = grams / (amount * ml)
        if not _MIN_DENSITY <= density <= _MAX_DENSITY:
            continue
        is_plain = "," not in measure and "(" not in measure and len(measure.split()) <= 2
        (plain if is_plain else qualified).append(density)
    values = plain or qualified
    return round(statistics.median(values), 2) if values else None


def state_of(cooking_method: str | None, description: str) -> str | None:
    """Return 'raw', 'cooked' or None (unknown) for one USDA row."""
    if cooking_method in _RAW_METHODS:
        return "raw"
    if cooking_method in _COOKED_METHODS:
        return "cooked"
    if _COOKED_WORDS.search(description):
        return "cooked"
    if _RAW_WORDS.search(description):
        return "raw"
    return None


def is_dried(cooking_method: str | None, description: str) -> bool:
    """True for a raw-state row that describes a dried form of the food."""
    return cooking_method == "dry" or bool(_DRIED_WORDS.search(description))


def pick_densities(fresh: list[float], dried: list[float]) -> list[float]:
    """The raw density comes from fresh rows, from dried ones only without
    them: the same order as the raw profile (raw, then dry)."""
    return fresh or dried


def pair_key(description: str) -> frozenset[str]:
    """What a USDA row is, without how it was handled: "Rice, white, raw,
    enriched" and "Rice, white, enriched, cooked" share {rice, white}."""
    parts = (p.strip().lower() for p in description.split(","))
    return frozenset(p for p in parts if p and not _HANDLING_PARTS.match(p))


Mapping = tuple[str, str, "str | None"]  # (fdc_id, ingredient_id, cooking_method)


def load_mappings(repo_root: Path, source: Source) -> list[Mapping]:
    rows = []
    for path in sorted((repo_root / "source_mappings" / source.mapping_dir).glob("*.yaml")):
        data = yaml.safe_load(path.read_text()) or {}
        ingredient_id = data.get("canonical_ingredient_id")
        if ingredient_id:
            rows.append((str(data.get("source_id", path.stem)), ingredient_id,
                         data.get("cooking_method")))
    return rows


def unlinked_cooked_rows(foods: dict[str, Food], mappings: list[Mapping]) -> list[Mapping]:
    """Credit each unlinked cooked row to the ingredient its raw row is
    linked to, when that ingredient is unambiguous."""
    linked = {fdc_id for fdc_id, _, _ in mappings}
    raw_owner: dict[frozenset[str], set[str]] = defaultdict(set)
    for fdc_id, ingredient_id, method in mappings:
        food = foods.get(fdc_id)
        if food and state_of(method, food.description) == "raw":
            raw_owner[pair_key(food.description)].add(ingredient_id)
    rows = []
    for fdc_id, food in foods.items():
        if fdc_id in linked or state_of(None, food.description) != "cooked":
            continue
        owners = raw_owner.get(pair_key(food.description), set())
        if len(owners) == 1:
            rows.append((fdc_id, next(iter(owners)), "cooked"))
    return rows


def write_density(path: Path, state: str, density: float, overwrite: bool, dry_run: bool) -> bool:
    data = yaml.safe_load(path.read_text())
    if state == "cooked" and (
        data.get("can_eat_cooked") is False or data.get("typical_state") == "processed"
    ):
        return False
    states = data.setdefault("states", {})
    entry = states.get(state) or {}
    if entry.get("density_g_ml") is not None and not overwrite:
        return False
    states[state] = {**entry, "density_g_ml": density}
    if not dry_run:
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--state", choices=["raw", "cooked"], help="Only fill this state")
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")) / "pocket-nutrition",
    )
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    # (ingredient_id, state, dried) -> densities of every USDA row in that state
    found: dict[tuple[str, str, bool], list[float]] = defaultdict(list)
    for source in SOURCES:
        foods = load_foods(source, args.cache_dir)
        mappings = load_mappings(args.repo_root, source)
        for fdc_id, ingredient_id, method in mappings + unlinked_cooked_rows(foods, mappings):
            food = foods.get(fdc_id)
            if food is None or _OTHER_PRODUCT.search(food.description):
                continue
            state = state_of(method, food.description)
            if state is None or (args.state and state != args.state):
                continue
            density = density_from_portions(food.portions, state)
            if density is not None:
                dried = state == "raw" and is_dried(method, food.description)
                found[(ingredient_id, state, dried)].append(density)

    updated = 0
    keys = sorted({(ingredient_id, state) for ingredient_id, state, _ in found})
    for ingredient_id, state in keys:
        candidates = pick_densities(found.get((ingredient_id, state, False), []),
                                    found.get((ingredient_id, state, True), []))
        path = args.repo_root / "ingredients" / f"{ingredient_id}.yaml"
        if not path.exists():
            continue
        density = round(statistics.median(candidates), 2)
        if write_density(path, state, density, args.overwrite, args.dry_run):
            log.info("%s %s.%s = %.2f g/ml (%d USDA rows)",
                     "DRY" if args.dry_run else "SET", ingredient_id, state, density,
                     len(candidates))
            updated += 1
    log.info("Done — %d densities written", updated)


if __name__ == "__main__":
    main()
