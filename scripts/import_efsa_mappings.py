"""Link foods of seven national composition tables to our ingredients.

The EFSA EU Food Composition Database 2026 gives every food of the national tables a FoodEx2
code. The snapshot kept in `pocket-nutrition-data/snapshots/efsa_fcdb_2026/` holds the tables
whose provider allows reuse; this script writes `source_mappings/<source>/<food code>.yaml` for
the Dutch (nevo), Norwegian (matvaretabellen), Swedish (livsmedelsverket), Danish (frida),
Finnish (fineli), Icelandic (isgem) and Italian (crea) foods that describe one of our
ingredients as it is before cooking. Ciqual has its own mappings already.

A food must be a plain food (not a recipe, a branded product or a supplement) whose English name
has no word of another form (boiled, dried, canned, "with"…): FoodEx2 codes in this export carry
no process facet. It is then linked by one of two rules; the others get no file.

Rule 1, by code (match_method `foodex2`):
- exactly one ingredient that is not a variant carries its FoodEx2 code;
- its English name holds every word of one of the ingredient's English names.

Rule 2, by name (match_method `name_en_exact`), for the foods rule 1 leaves:
- its English name, without "raw", "fresh" and the like, is exactly one English name of exactly
  one ingredient that is not a variant.

Both rules then check the energy, so a new row cannot pull a profile away from what the sources
agree on:
- the ingredient has a raw profile: the food is within 20 % (or 10 kcal) of it;
- it has none (rule 2 only): foods of at least two countries name it and agree within 20 % of
  their median; those give the ingredient its first profile.
Frida publishes no energy: it is estimated from protein, carbohydrate, fat, alcohol and fibre for
this check only.

An ingredient without a FoodEx2 code takes the code of the foods rule 2 links to it when they all
share one and no other ingredient carries it.

Files of a previous run are rewritten; a mapping edited by hand (any other match_method) is
never touched.

Usage:
    python scripts/import_efsa_mappings.py --reference-kcal ref.csv [--snapshot-dir DIR] [--dry-run]

`ref.csv` has the columns `ingredient,energy_kcal`: the raw profiles currently served
(product_search documents of type `ingredient`).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import logging
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterator

import yaml

from food_names import aliases, name

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = REPO_ROOT.parent / "pocket-nutrition-data" / "snapshots" / "efsa_fcdb_2026"
SOURCES = ("nevo", "matvaretabellen", "livsmedelsverket", "frida", "fineli", "isgem", "crea")
BY_CODE = "foodex2"
BY_NAME = "name_en_exact"
OWN_METHODS = frozenset({BY_CODE, BY_NAME})
MIN_AGREEING_SOURCES = 2
CONFIDENCE = 0.8
ENERGY_TOLERANCE = 0.2
ENERGY_TOLERANCE_KCAL = 10.0
EDIBLE_PORTION = "Edible portion"
PER_100_G = {"Kilocalories/100 gram", "Gram/100 gram"}
# Component code → kcal per gram, to estimate the energy a dataset does not publish.
ENERGY_FACTORS = {"PROT": 4.0, "CHO": 4.0, "FAT": 9.0, "ALC": 7.0, "FIBT": 2.0}

OTHER_FORM = re.compile(
    r"\b(boiled|cooked|fried|roast(ed)?|grilled|baked|steamed|stewed|braised|poached|simmered"
    r"|microwaved|bbq|barbecued|oven|canned|tinned|in brine|in oil|in syrup|in tomato|dried"
    r"|dehydrated|powder(ed)?|smoked|salted|cured|pickled|marinated|breaded|battered|coated"
    r"|concentrate|w/|with|and|mix|blanched|prepared|ready|instant|sweetened|juice|puree|purée"
    r"|jam|sauce|soup|stuffed|filled|flavou?red|fortified|enriched|infant|baby|deep[- ]frozen"
    r"|preserved|candied|glazed|toasted|puffed|drained|heated|pre-?cooked|seasoned|added|steaming|boiling|frying|roasting|grilling|baking|stewing)\b",
    re.I,
)
# Words that say nothing about which food it is.
STOP_WORDS = frozenset(
    "raw fresh whole average av unspecified all types type kind of the or without skin peeled "
    "unpeeled lean fat meat frozen product nfs".split()
)


def read_table(directory: Path, table: str) -> Iterator[dict[str, str]]:
    with gzip.open(directory / f"{table}.csv.gz", "rt", encoding="utf-8", newline="") as fh:
        yield from csv.DictReader(fh)


# The shorter list for rule 2: there, "whole wheat tortilla" and "wheat tortilla" must stay apart.
EXACT_STOP_WORDS = frozenset("raw fresh average av unspecified all types type kind of the or nfs".split())


def words(text: str, stop_words: frozenset[str] = STOP_WORDS) -> set[str]:
    """Significant words of a name, lower-cased and without a plural "s"."""
    tokens = re.findall(r"[a-zà-ÿ]+", text.lower().replace("_", " "))
    return {t[:-1] if len(t) > 3 and t.endswith("s") else t for t in tokens} - stop_words


def ingredient_names(ingredient: dict, stop_words: frozenset[str] = STOP_WORDS) -> list[set[str]]:
    """The word set of each English name of the ingredient (id, name, aliases)."""
    names = [ingredient["id"], name(ingredient, "en"), *aliases(ingredient, "en")]
    return [w for w in (words(n, stop_words) for n in names) if w]


def ingredients_by_exact_name(ingredients: dict[str, dict]) -> dict[frozenset[str], set[str]]:
    """Word set of an English name → the non-variant ingredients that have it."""
    by_name: dict[frozenset[str], set[str]] = defaultdict(set)
    for ingredient_id, ingredient in ingredients.items():
        if ingredient.get("variant_of"):
            continue
        for word_set in ingredient_names(ingredient, EXACT_STOP_WORDS):
            by_name[frozenset(word_set)].add(ingredient_id)
    return by_name


def names_match(food_name: str, names: list[set[str]]) -> bool:
    """True when the food's name holds every word of one of the ingredient's names."""
    food_words = words(food_name)
    return any(name <= food_words for name in names)


def energy_within_tolerance(kcal: float, reference: float) -> bool:
    return abs(kcal - reference) <= max(ENERGY_TOLERANCE * reference, ENERGY_TOLERANCE_KCAL)


def load_energies(snapshot: Path) -> dict[tuple[str, str], float]:
    """(source, food code) → kcal per 100 g: published, else estimated from the macronutrients."""
    published: dict[tuple[str, str], float] = {}
    estimated: dict[tuple[str, str], float] = defaultdict(float)
    has_protein: set[tuple[str, str]] = set()
    for row in read_table(snapshot, "values"):
        if (row["dataset"] not in SOURCES or row["matrix_unit"] != EDIBLE_PORTION
                or row["unit"] not in PER_100_G or row["value"] == ""):
            continue
        key, code, value = (row["dataset"], row["food_code"]), row["component_code"], float(row["value"])
        if code == "ENERC":
            published[key] = value
        elif code in ENERGY_FACTORS:
            estimated[key] += ENERGY_FACTORS[code] * value
            if code == "PROT":
                has_protein.add(key)
    return {**{k: v for k, v in estimated.items() if k in has_protein}, **published}


def load_ingredients() -> dict[str, dict]:
    ingredients = {}
    for path in (REPO_ROOT / "ingredients").glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        ingredients[data["id"]] = data
    return ingredients


def targets_by_code(ingredients: dict[str, dict]) -> dict[str, str]:
    """FoodEx2 code → the one ingredient that carries it (variants give way to their base)."""
    by_code: dict[str, list[str]] = defaultdict(list)
    for ingredient in ingredients.values():
        if ingredient.get("foodex2"):
            by_code[ingredient["foodex2"]].append(ingredient["id"])
    targets = {}
    for code, ids in by_code.items():
        bases = [i for i in ids if not ingredients[i].get("variant_of")] or ids
        if len(bases) == 1:
            targets[code] = bases[0]
    return targets


NEEDS_AGREEMENT = "ingredient has no profile yet"
# Foods whose English name means another food in their country.
FALSE_FRIENDS = frozenset({
    ("frida", "56"), ("livsmedelsverket", "362"),  # Scandinavian "squash" is zucchini
    ("nevo", "252"),  # "biscuit": ours mixes French dry biscuits and American quick breads
    ("livsmedelsverket", "4516"),  # "Potato biled w/ salt": boiled, with a typo the form words miss
})


def candidate(food: dict[str, str], by_code: dict[str, str], names: dict[str, list[set[str]]],
              by_exact_name: dict[frozenset[str], set[str]]) -> tuple[str | None, str]:
    """(ingredient, rule) the food's code or name points to, or (None, why not). Energy is checked after."""
    if food["food_type"] != "Aggregated Food":
        return None, "not a plain food"
    if (food["dataset"], food["food_code"]) in FALSE_FRIENDS:
        return None, "false friend"
    if OTHER_FORM.search(food["name_en"]):
        return None, "another form"
    target = by_code.get(food["foodex2_code"])
    if target is not None and names_match(food["name_en"], names[target]):
        return target, BY_CODE
    same_name = by_exact_name.get(frozenset(words(food["name_en"], EXACT_STOP_WORDS)), set())
    if len(same_name) == 1:
        return next(iter(same_name)), BY_NAME
    return None, "no single ingredient for its code or its name" if target is None else "name does not match"


def energy_verdict(kcal: float | None, reference: float | None) -> str:
    if reference is None:
        return NEEDS_AGREEMENT
    if kcal is None:
        return "no energy"
    return "ok" if energy_within_tolerance(kcal, reference) else "energy differs"


def agreeing(foods: list[tuple[str, float]]) -> float | None:
    """Median energy of (source, kcal) foods when enough countries stand within tolerance of it."""
    if len({source for source, _ in foods}) < MIN_AGREEING_SOURCES:
        return None
    median = statistics.median(kcal for _, kcal in foods)
    close = {source for source, kcal in foods if energy_within_tolerance(kcal, median)}
    return median if len(close) >= MIN_AGREEING_SOURCES else None


def mapping_text(food: dict[str, str], target: str, method: str) -> str:
    record = {
        "source": food["dataset"],
        "source_id": food["food_code"],
        "label": food["name_en"][:256],
        "meta": {"foodex2": food["foodex2_code"], "name_original": food["name_original"]},
        "canonical_ingredient_id": target,
        "confidence": CONFIDENCE,
        "match_method": method,
    }
    if not food["name_original"]:
        del record["meta"]["name_original"]
    return yaml.dump(record, allow_unicode=True, default_flow_style=False, sort_keys=False, width=1000)


def is_ours(path: Path) -> bool:
    """True when the file is absent or was written by this script (never a hand-made or reviewed mapping)."""
    if not path.exists():
        return True
    mapping = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return mapping.get("match_method") in OWN_METHODS and "review" not in mapping


def assign_code(ingredient_id: str, code: str) -> None:
    """Write `foodex2: <code>` in the ingredient file, after its food group."""
    path = REPO_ROOT / "ingredients" / f"{ingredient_id}.yaml"
    text = path.read_text(encoding="utf-8")
    updated, count = re.subn(r"(?m)^(food_group: .*\n)", rf"\g<1>foodex2: {code}\n", text, count=1)
    if count != 1:
        raise ValueError(f"{path}: no food_group line to put the FoodEx2 code after")
    path.write_text(updated, encoding="utf-8")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reference-kcal", type=Path, required=True)
    parser.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--dry-run", action="store_true", help="log without writing")
    args = parser.parse_args()

    with args.reference_kcal.open(newline="", encoding="utf-8") as fh:
        reference = {row["ingredient"]: float(row["energy_kcal"]) for row in csv.DictReader(fh)}
    ingredients = load_ingredients()
    by_code = targets_by_code(ingredients)
    names = {i: ingredient_names(d) for i, d in ingredients.items()}
    by_exact_name = ingredients_by_exact_name(ingredients)
    energies = load_energies(args.snapshot_dir)

    foods: dict[tuple[str, str], dict[str, str]] = {}
    for food in read_table(args.snapshot_dir, "foods"):
        if food["dataset"] in SOURCES:
            foods.setdefault((food["dataset"], food["food_code"]), food)  # the export repeats a few foods

    # key → (ingredient, rule) for the foods that pass, key → reason for the others
    linked: dict[tuple[str, str], tuple[str, str]] = {}
    refused: dict[tuple[str, str], str] = {}
    waiting: dict[str, list[tuple[str, str]]] = defaultdict(list)  # ingredient without a profile → its foods
    for key, food in foods.items():
        target, rule = candidate(food, by_code, names, by_exact_name)
        if target is None:
            refused[key] = rule
            continue
        result = energy_verdict(energies.get(key), reference.get(target))
        if result == "ok":
            linked[key] = (target, rule)
        elif result == NEEDS_AGREEMENT and rule == BY_NAME and energies.get(key) is not None:
            waiting[target].append(key)
        else:
            refused[key] = result
    for target, keys in waiting.items():
        median = agreeing([(key[0], energies[key]) for key in keys])
        for key in keys:
            if median is not None and energy_within_tolerance(energies[key], median):
                linked[key] = (target, BY_NAME)
            else:
                refused[key] = NEEDS_AGREEMENT if median is None else "energy differs"

    verdicts: Counter[tuple[str, str]] = Counter()
    for key, food in foods.items():
        path = REPO_ROOT / "source_mappings" / key[0] / f"{key[1]}.yaml"
        if not is_ours(path):
            verdicts[(key[0], "kept (edited by hand)")] += 1
            continue
        if key not in linked:
            verdicts[(key[0], refused[key])] += 1
            if path.exists() and not args.dry_run:
                path.unlink()  # a food that no longer passes the guards loses its mapping
            continue
        target, rule = linked[key]
        verdicts[(key[0], f"ok, {rule}")] += 1
        log.debug("%s/%s %s → %s (%s)", *key, food["name_en"], target, rule)
        if not args.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(mapping_text(food, target, rule), encoding="utf-8")

    # An ingredient without a code takes the one its name-linked foods share, if nobody else has it.
    codes_of: dict[str, set[str]] = defaultdict(set)
    for key, (target, rule) in linked.items():
        if rule == BY_NAME and not ingredients[target].get("foodex2"):
            codes_of[target].add(foods[key]["foodex2_code"])
    taken = {d["foodex2"] for d in ingredients.values() if d.get("foodex2")}
    wanted = Counter(next(iter(codes)) for codes in codes_of.values() if len(codes) == 1)
    assigned = 0
    for target, codes in sorted(codes_of.items()):
        code = next(iter(codes))
        if len(codes) != 1 or not code or code in taken or wanted[code] > 1:
            continue
        assigned += 1
        log.debug("%s takes FoodEx2 code %s", target, code)
        if not args.dry_run:
            assign_code(target, code)

    for (source, result), count in sorted(verdicts.items()):
        log.info("%-18s %-45s %5d", source, result, count)
    verb = "would be" if args.dry_run else ""
    log.info("%d mappings %s written, %d ingredients %s given a FoodEx2 code",
             sum(c for (_s, r), c in verdicts.items() if r.startswith("ok")), verb, assigned, verb)


if __name__ == "__main__":
    main()
