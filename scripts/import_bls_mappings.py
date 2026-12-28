"""Create and autolink source_mappings/bls/ from the BLS 4.0 data file.

BLS (Bundeslebensmittelschlüssel 4.0, Max Rubner-Institut, CC BY 4.0) codes are a letter for the
main food group plus six characters. For most groups the sixth character is the preparation:

    0 as sold / raw   2 steamed, poached   3 boiled   4 braised without fat   5 stewed
    6 oven            7 grilled            8 pan      9 deep-fried

Groups X and Y are composite dishes and are skipped. In M, N, P, R (dairy, drinks, sauces) the
sixth character means something else, so those entries keep no cooking method.

Linking, never overwriting a canonical_ingredient_id that is already set:
  1. The raw entry of a code family (same first five characters) is matched by name with the
     exact / comma-inversion rules of autolink_mappings_precise.py, after the BLS preparation
     wording ("fried without fat (pan)", "deep-frozen", …) is removed.
  2. Its cooked siblings inherit that link: they are the same food, prepared.
  3. A family without a raw entry is matched entry by entry, the same way.

Usage:
    python scripts/import_bls_mappings.py PATH/TO/BLS_4_0_Daten_2025_DE.xlsx [--dry-run]
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import logging
import re
from pathlib import Path

import openpyxl
import yaml

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "source_mappings" / "bls"

METHOD_BY_POSITION_6 = {
    "0": "raw", "1": "raw", "2": "steamed", "3": "boiled", "4": "boiled", "5": "steamed",
    "6": "roasted", "7": "grilled", "8": "fried", "9": "fried",
}
COMPOSITE_GROUPS = frozenset("XY")
OTHER_MEANING_GROUPS = frozenset("MNPR")

# BLS preparation wording, removed before name matching. Order matters: longest first.
_PREPARATION = re.compile(
    r"\b(deep-frozen|deep-fried|fried without fat \((pan|oven)\)|fried without fat|"
    r"braised without fat|baked \(oven\)|boiled|steamed|stewed|poached|grilled|baked|fried|"
    r"braised|roasted|raw|drained|without skin|with skin)\b",
    re.IGNORECASE,
)


def _load_precise():
    spec = importlib.util.spec_from_file_location(
        "autolink_precise", REPO_ROOT / "scripts" / "autolink_mappings_precise.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cooking_method(code: str) -> str | None:
    if code[0] in OTHER_MEANING_GROUPS or len(code) < 6:
        return None
    return METHOD_BY_POSITION_6.get(code[5])


def base_label(name_en: str) -> str:
    """'Turkey breast, without skin, fried without fat (oven)' -> 'Turkey breast'."""
    text = _PREPARATION.sub(" ", name_en)
    parts = [p.strip() for p in text.split(",")]
    return ", ".join(p for p in parts if p)


def read_foods(xlsx: Path) -> list[dict]:
    sheet = openpyxl.load_workbook(xlsx, read_only=True).active
    rows = sheet.iter_rows(values_only=True)
    next(rows)
    foods = []
    for code, name_de, name_en, *_ in rows:
        if not code or str(code)[0] in COMPOSITE_GROUPS:
            continue
        foods.append({"code": str(code).strip(), "de": str(name_de).strip(),
                      "en": str(name_en or "").strip()})
    return foods


def link(foods: list[dict], match) -> dict[str, tuple[str, float, str]]:
    """BLS code -> (ingredient id, confidence, how)."""
    families = collections.defaultdict(list)
    for f in foods:
        families[f["code"][:5]].append(f)
    links: dict[str, tuple[str, float, str]] = {}
    for members in families.values():
        raws = [f for f in members if cooking_method(f["code"]) == "raw"
                and re.search(r"\braw\b", f["en"], re.IGNORECASE)]
        if raws:
            target, confidence = match(base_label(raws[0]["en"]))
            if target:
                for f in members:
                    # A sibling whose base name differs (another cut, another product) is matched on
                    # its own instead of inheriting.
                    if base_label(f["en"]).lower() == base_label(raws[0]["en"]).lower():
                        links[f["code"]] = (target, confidence, "family")
        for f in members:
            if f["code"] in links:
                continue
            target, confidence = match(base_label(f["en"]))
            if target:
                links[f["code"]] = (target, confidence, "name")
    return links


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("xlsx", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    precise = _load_precise()
    index = precise._build_index(REPO_ROOT)
    lookup: dict[str, str] = {}
    for ingredient_id, names in index.items():
        for n in names:
            lookup.setdefault(n, ingredient_id)

    foods = read_foods(args.xlsx)
    links = link(foods, lambda label: precise._match(label, lookup))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    written = kept = 0
    for f in foods:
        path = OUT_DIR / f"{f['code']}.yaml"
        existing = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
        mapping = {
            "source": "bls",
            "source_id": f["code"],
            "label": f["en"] or f["de"],
            "meta": {"group": f["code"][0], "name_de": f["de"]},
            "canonical_ingredient_id": None,
            "confidence": 0.0,
            "match_method": "auto_precise",
        }
        method = cooking_method(f["code"])
        if method:
            mapping["cooking_method"] = method
        if existing.get("canonical_ingredient_id"):
            for key in ("canonical_ingredient_id", "confidence", "match_method", "cooking_method",
                        "notes", "ignored", "review"):
                if key in existing:
                    mapping[key] = existing[key]
            kept += 1
        elif existing.get("review"):
            mapping["review"] = existing["review"]  # judged and left unlinked on purpose
        elif f["code"] in links:
            target, confidence, _ = links[f["code"]]
            mapping["canonical_ingredient_id"] = target
            mapping["confidence"] = confidence
        if not args.dry_run:
            path.write_text(yaml.dump(mapping, allow_unicode=True, sort_keys=False), encoding="utf-8")
        written += 1

    linked = sum(1 for f in foods if f["code"] in links)
    log.info("BLS single foods: %d, linked now: %d, kept existing links: %d, files %s: %d",
             len(foods), linked, kept, "checked" if args.dry_run else "written", written)


if __name__ == "__main__":
    main()
