"""Import cooking yields from the FSANZ Nutrition Panel Calculator weight change factors.

Reads "NPC 2026 - Weight change factors.xlsx" (Food Standards Australia New Zealand, downloadable
files of the Nutrition Panel Calculator) and writes cooking_relationships/<id>__<method>.yaml with
source `fsanz_npc`. Terms of use: material generated from the NPC may be reproduced, communicated
and adapted for personal or commercial use. © Commonwealth of Australia and Food Standards
Australia New Zealand.

A factor is a weight change in percent (-25 → yield 0.75), measured on the ready-to-cook food
without cooking water or fat. Only the rows listed in ROWS are used: single foods, or groups whose
label names the foods. Generic groups ("root vegetables other than sweet potato", "unspecified
muscle meat"), dishes, baked goods, polenta (+557 %, above our 5.0 bound) and recipes "from raw ingredients" are left out. Deep-fried,
microwaved, reheated and earth-oven rows have no method of ours. Existing yields are never
overwritten.

    python scripts/import_fsanz_npc_yields.py "NPC 2026 - Weight change factors.xlsx" [--dry-run]
"""
from __future__ import annotations

import argparse
import logging
import re
from pathlib import Path

import openpyxl
import yaml

log = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parent.parent
REL_DIR = REPO_ROOT / "cooking_relationships"
SHEET = "Final weight change factors"
CONFIDENCE = 0.8

# FSANZ preparation words → our cooking methods. Stewed goes to steamed, as for BLS "gedünstet".
METHOD_WORDS = (
    ("boiled", re.compile(r"\b(boiled|simmered|poached|pressure cooked)\b", re.I)),
    ("steamed", re.compile(r"\b(steamed|stewed)\b", re.I)),
    ("grilled", re.compile(r"\b(grilled|barbecued)\b", re.I)),
    ("roasted", re.compile(r"\b(roasted|baked)\b", re.I)),
    ("fried", re.compile(r"\b(pan[- ]fried|stir fried|shallow fried|fried)\b", re.I)),
)
DEEP_FRIED = re.compile(r"deep[- ]fried", re.I)

# (food description as written by FSANZ, preparation as written) → our ingredient ids.
ROWS: dict[tuple[str, str], tuple[str, ...]] = {
    ("Rice, grain", "Boiled, Stewed, Pressure cooker stewed, Microwave stewed"):
        ("rice_white", "brown_rice", "basmati_rice", "jasmine_rice"),
    ("Millet", "Boiled, Stewed, Pressure cooker stewed, Microwave stewed"): ("millet",),
    ("Spelt", "Boiled, Stewed, Pressure cooker stewed, Microwave stewed"): ("spelt",),
    ("Other grains including barley, buckwheat, oat flakes, amaranth, quinoa and wheat",
     "Boiled, Stewed, Pressure cooker stewed, Microwave stewed"):
        ("barley", "buckwheat", "buckwheat_groats", "amaranth", "quinoa"),
    ("Dried pasta, white or wholewheat, including spaghetti, macaroni, fusilli, tagliatelle, penne, "
     "shells, twists, spirals, etc.", "Boiled"):
        ("pasta", "spaghetti", "macaroni", "penne_rigate", "tagliatelle"),
    ("Noodles, including Asian style, egg noodles etc.", "Boiled"):
        ("noodle", "egg_noodle", "rice_noodle", "glass_noodle"),
    ("Smoked fish", "Baked, Grilled"): ("smoked_fish",),
    ("Smoked fish", "Microwaved, Poached, Steamed"): ("smoked_fish",),
    ("Prawn, king, garlic, homemade", "Poached"): ("shrimp",),
    ("Squid or calamari", "Poached"): ("squid",),
    ("Bananas", "Baked"): ("banana",),
    ("Eggs, chicken", "Fried, Boiled, Scrambled"): ("egg",),
    ("Beef", "Boiled"): ("beef",),
    ("Beef", "Grilled"): ("beef",),
    ("Beef", "Roasted"): ("beef",),
    ("Beef, steak, medium", "Pan-fried"): ("beef_steak_raw", "beef_sirloin", "rump_steak", "beef_fillet"),
    ("Beef, mince, patty", "Pan-fried, Baked"): ("ground_beef",),
    ("Beef, unspecified level of doneness", "Stewed"): ("beef",),
    ("Veal, escalope, chop", "Grilled, Pan-fried"): ("veal", "veal_cutlet", "veal_chop", "veal_steak"),
    ("Lamb", "Boiled"): ("lamb",),
    ("Lamb", "Grilled"): ("lamb", "lamb_chop"),
    ("Lamb", "Stewed"): ("lamb",),
    ("Lamb or mutton", "Fried"): ("lamb", "mutton", "lamb_chop"),
    ("Lamb or mutton", "Roasted, Baked"): ("lamb", "mutton", "leg_of_lamb", "lamb_rack", "lamb_shoulder"),
    ("Pork", "Stewed, Boiled"): ("pork",),
    ("Pork, steak", "Pan-fried"): ("pork_steak", "pork_chop"),
    ("Pork, mince, patty", "Pan-fried, Grilled, Baked"): ("ground_pork",),
    ("Goat", "Roasted, Baked"): ("goat_meat",),
    ("Rabbit, whole", "Roasted"): ("rabbit",),
    ("Chicken", "Grilled"): ("chicken", "chicken_breast", "chicken_thigh"),
    ("Chicken", "Roasted, Baked"): ("chicken", "whole_chicken", "chicken_breast", "chicken_thigh"),
    ("Chicken", "Stewed, Steam baked"): ("chicken", "chicken_breast", "chicken_thigh"),
    ("Turkey breast or escalope", "Pan-fried"): ("turkey_breast",),
    ("Turkey, whole, leg", "Baked, Roasted"): ("turkey", "turkey_leg"),
    ("Ostrich, fillet, sirloin or leg", "Pan-fried, Baked"): ("ostrich",),
    ("Kidney, pork", "Pan-fried"): ("pork_kidney",),
    ("Liver, beef, pork or chicken", "Pan-fried"): ("beef_liver", "pork_liver", "chicken_liver"),
    ("Tongue, veal", "Boiled"): ("veal_tongue",),
    ("Sausage", "Boiled"): ("sausage",),
    ("Sausage", "Grilled, Pan-fried"): ("sausage",),
    ("Frankfurts and saveloys", "Boiled"): ("hot_dog",),
    ("Bacon", "Baked"): ("bacon",),
    ("Bacon", "Grilled"): ("bacon",),
    ("Bacon", "Pan-fried"): ("bacon",),
    ("Bacon, mild cure", "Boiled"): ("bacon",),
    ("Potatoes, with or without peel", "Boiled, Steamed"): ("potato",),
    ("Brussels sprouts", "Boiled"): ("brussels_sprout",),
    ("Brussels sprouts", "Steamed"): ("brussels_sprout",),
    ("Cabbage and bok choy", "Stir fried"): ("white_cabbage", "bok_choy"),
    ("Sweet potato", "Boiled"): ("sweet_potato",),
    ("Sweet potato", "Fried, Baked"): ("sweet_potato",),
    ("Sweet potato", "Steamed"): ("sweet_potato",),
    ("Leafy vegetables including spinach etc.",
     "Boiled, Steamed, Pressure cooked, Microwaved, Stewed"): ("spinach",),
    ("Stalk vegetables including asparagus, celery, rhubarb, dill etc.",
     "Boiled, Steamed, Pressure cooked, Microwaved, Stewed"): ("asparagus", "celery", "rhubarb"),
    ("Stalk vegetables including celery", "Stir fried"): ("celery",),
    ("Tomato", "Boiled, Grilled"): ("tomato",),
    ("Tomato", "Stewed"): ("tomato",),
    ("Zucchini, squash and choko", "Boiled, Stewed"): ("zucchini", "squash", "chayote"),
    ("Eggplant", "Grilled"): ("eggplant",),
    ("Pumpkin", "Baked"): ("pumpkin",),
    ("Pumpkin", "Boiled"): ("pumpkin",),
    ("Cassava", "Boiled"): ("cassava",),
    ("Corn on cob", "Boiled"): ("corn_on_the_cob",),
    ("Corn, kernels", "Boiled, Steamed"): ("sweet_corn",),
    ("Onion (cooked transparent), leek and garlic", "Boiled, Baked, Pan Fried, Stewed"):
        ("onion", "leek", "garlic", "shallot"),
    ("Mushrooms, fresh, frozen or canned", "Boiled, Pan-fried, Grilled"):
        ("mushroom", "button_mushroom", "chestnut_mushroom"),
    ("Taro", "Boiled"): ("taro",),
    ("Green beans and broad beans, fresh, frozen and canned", "Boiled, Steamed, Microwaved, Heated"):
        ("green_bean", "broad_bean"),
    ("Mung bean sprout, horse gram sprouts and other sprouts", "Pressure cooker stewed, Microwave stewed"):
        ("bean_sprout",),
    ("Chickpea, common beans, split peas, whole lentils etc. dried", "Boiled, Microwave stewed, Stewed"):
        ("chickpea", "kidney_bean", "white_bean", "split_pea", "yellow_split_pea", "lentil", "green_lentil"),
    ("Peas and edible-podded peas, fresh, frozen and  canned", "Boiled, Steamed, Microwaved, Heated"):
        ("green_peas",),
    ("Tofu", "Pan-fried"): ("tofu",),
}


def read_factors(xlsx: Path) -> dict[tuple[str, str], float]:
    sheet = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)[SHEET]
    factors = {}
    for row in sheet.iter_rows(values_only=True):
        name, prep, pct = row[0], row[2], row[3]
        if isinstance(name, str) and isinstance(prep, str) and isinstance(pct, (int, float)):
            factors[(" ".join(name.split()), " ".join(prep.split()))] = float(pct)
    return factors


def methods_of(preparation: str) -> list[str]:
    if DEEP_FRIED.search(preparation):
        preparation = DEEP_FRIED.sub("", preparation)
    return [method for method, pattern in METHOD_WORDS if pattern.search(preparation)]


def study_path(ingredient: str, method: str) -> Path:
    """The file of this source for a pair: the plain one, or `__fsanz_npc` beside another study.

    Every file of a pair is one study and the platform takes their mean (yield_studies.py), so
    a pair another source already describes gets a second file instead of being skipped.
    """
    plain = REL_DIR / f"{ingredient}__{method}.yaml"
    if not plain.exists():
        return plain
    current = yaml.safe_load(plain.read_text(encoding="utf-8")) or {}
    return plain if current.get("source") == "fsanz_npc" else REL_DIR / f"{ingredient}__{method}__fsanz_npc.yaml"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("xlsx", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    factors = read_factors(args.xlsx)
    known = {p.stem for p in (REPO_ROOT / "ingredients").glob("*.yaml")}
    written = existing = 0
    seen: set[Path] = set()
    for (name, prep), ids in ROWS.items():
        key = (" ".join(name.split()), " ".join(prep.split()))
        if key not in factors:
            raise SystemExit(f"row not found in {args.xlsx.name}: {key}")
        factor = round(1 + factors[key] / 100, 3)
        for ingredient in ids:
            if ingredient not in known:
                raise SystemExit(f"unknown ingredient {ingredient}")
            for method in methods_of(prep):
                path = study_path(ingredient, method)
                if path in seen:
                    continue
                seen.add(path)
                if path.exists():
                    existing += 1
                    continue
                data = {
                    "confidence": CONFIDENCE,
                    "cooking_method": method,
                    "raw_id": ingredient,
                    "source": "fsanz_npc",
                    "yield_factor": factor,
                    "notes": f"FSANZ NPC 2026 weight change factor {factors[key]:+g} % for \"{name}\" ({prep})",
                }
                if not args.dry_run:
                    path.write_text(yaml.dump(data, allow_unicode=True, sort_keys=True), encoding="utf-8")
                written += 1
    log.info("%s %d yields, %d already present", "would write" if args.dry_run else "wrote",
             written, existing)


if __name__ == "__main__":
    main()
