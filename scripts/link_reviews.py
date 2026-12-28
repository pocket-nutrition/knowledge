"""Verdicts on the links between food table rows and ingredients.

A link says "this row describes this ingredient". Each one carries, under `review` in its mapping
file, the verdict of a reader who compared the two:

- `same_food`, `variety`: the row gives the values of the ingredient;
- `prepared_form`: the same food dried, cooked, canned...: accepted when `cooking_method` says so;
- `added_fat`: cooked with fat: accepted when `ignored` keeps the row out of the calculations;
- `other_food`: the row must be unlinked or moved;
- `doubt`: the reader cannot tell, the link still waits for a verdict.

The verdict names the ingredient it was given for: moving the row to another one voids it.
Links older than this rule wait in `review/unreviewed_links.tsv`, which can only shrink.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

import yaml

LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

VERDICTS = ("same_food", "variety", "prepared_form", "added_fat", "other_food", "doubt")
UNREVIEWED_FILE = Path("review") / "unreviewed_links.tsv"

# FNDDS survey foods are recipes computed from other tables ("cooked, fat added"), not measured rows.
REMOVED_SOURCE = "usda"
# Values typed by hand from a publication: there is no table row to compare.
UNREVIEWED_SOURCES = frozenset({"reference"})
_NOT_AN_INGREDIENT = (None, "_composite")

LinkKey = tuple[str, str]

_DRIED = re.compile(
    r"\b(dried|dehydrated|powder(ed)?|séché(e|s|es)?|déshydraté(e|s|es)?|lyophilisé(e|s|es)?|en poudre)\b",
    re.IGNORECASE,
)
# Groups whose plain name means the fresh food. Pulses and cereals are dry when raw.
_FRESH_GROUPS = frozenset({"vegetable", "fruit", "spice_herb", "meat", "fish", "shellfish", "egg", "dairy"})
_ANIMAL_GROUPS = frozenset({"meat", "fish", "shellfish", "dairy", "egg", "processed_meat"})
_PLANT_GROUPS = frozenset({"vegetable", "fruit", "cereal", "legume", "nut_seed", "spice_herb", "seaweed"})

# How each table names its groups. Mixed groups (sauces, dishes, drinks) are left out on purpose.
_ANIMAL_ROWS = re.compile(
    r"viandes|poissons crus|^(Poultry|Pork|Beef|Dairy and Egg|Finfish and Shellfish|Lamb, Veal|Sausages)"
)
_PLANT_ROWS = re.compile(
    r"^(fruits|légumes|légumineuses)|^(Vegetables|Fruits|Legumes|Cereal Grains|Nut and Seed|Spices)"
)
_LETTER_ROWS = {
    "bls": (frozenset("TUVW"), frozenset("CFGHK")),
    "mccance": (frozenset("JM"), frozenset("ADFGH")),
}


def load_yaml(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), LOADER) or {}


def is_linked(mapping: dict) -> bool:
    return mapping.get("canonical_ingredient_id") not in _NOT_AN_INGREDIENT


def needs_verdict(mapping: dict) -> bool:
    return is_linked(mapping) and mapping["source"] not in UNREVIEWED_SOURCES


def iter_mappings(repo_root: Path) -> Iterator[tuple[Path, dict]]:
    for path in sorted((repo_root / "source_mappings").rglob("*.yaml")):
        yield path, load_yaml(path)


def link_key(mapping: dict) -> LinkKey:
    return mapping["source"], str(mapping["source_id"])


def _row_kind(mapping: dict) -> str | None:
    """`animal` or `plant` when the group given by the source table says so."""
    meta = mapping.get("meta") or {}
    group = meta.get("group") or meta.get("category") or meta.get("food_group") or ""
    letters = _LETTER_ROWS.get(mapping.get("source"))
    if letters:
        animal, plant = letters
        return "animal" if group[:1] in animal else "plant" if group[:1] in plant else None
    text = f"{meta.get('subgroup', '')} {group}".strip()
    if _ANIMAL_ROWS.search(text):
        return "animal"
    return "plant" if _PLANT_ROWS.search(group) else None


def alarms(mapping: dict, ingredient: dict) -> list[str]:
    """What looks wrong enough for the link to be read twice, by the stronger reader."""
    found = []
    group = ingredient.get("food_group")
    name = ((ingredient.get("names") or {}).get("en") or {}).get("name", "")
    counted_as_fresh = mapping.get("cooking_method", "raw") == "raw" and not mapping.get("ignored")
    if counted_as_fresh and group in _FRESH_GROUPS and _DRIED.search(mapping.get("label") or "") \
            and not _DRIED.search(name):
        found.append("dried row counted as fresh")
    kind = _row_kind(mapping)
    if kind == "animal" and group in _PLANT_GROUPS:
        found.append("animal row on a plant ingredient")
    if kind == "plant" and group in _ANIMAL_GROUPS:
        found.append("plant row on an animal ingredient")
    return found


def review_problem(mapping: dict, ingredient: dict | None = None) -> str | None:
    """Why the link has no valid verdict, or None when it has one."""
    review = mapping.get("review")
    if not review:
        return "no verdict"
    target, verdict = mapping.get("canonical_ingredient_id"), review.get("verdict")
    if review.get("ingredient") != target:
        return f"its verdict was given for {review.get('ingredient')}"
    if verdict in ("other_food", "doubt"):
        return f"verdict {verdict} does not allow a link"
    if verdict == "prepared_form" and not mapping.get("ignored") and mapping.get("cooking_method", "raw") == "raw":
        return "verdict prepared_form needs a cooking_method other than raw, or `ignored`"
    if verdict == "added_fat" and not mapping.get("ignored"):
        return "verdict added_fat needs `ignored`"
    raised = alarms(mapping, ingredient) if ingredient else []
    if raised and not review.get("rechecked_by"):
        return f"needs a second reading ({', '.join(raised)})"
    return None


def read_unreviewed(repo_root: Path) -> dict[LinkKey, str]:
    path = repo_root / UNREVIEWED_FILE
    if not path.exists():
        return {}
    links = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row, ingredient_id = line.split("\t")
        source, source_id = row.split("/", 1)
        links[(source, source_id)] = ingredient_id
    return links


def write_unreviewed(repo_root: Path, links: dict[LinkKey, str]) -> None:
    lines = [f"{source}/{source_id}\t{target}\n" for (source, source_id), target in sorted(links.items())]
    (repo_root / UNREVIEWED_FILE).write_text("".join(lines), encoding="utf-8")


def update_waiting_list(repo_root: Path) -> int:
    """Take off the list the links that got a verdict, moved or were unlinked. Returns how many."""
    waiting = read_unreviewed(repo_root)
    linked = {link_key(m): m for _, m in iter_mappings(repo_root) if is_linked(m)}
    left = {
        key: target for key, target in waiting.items()
        if key in linked and linked[key]["canonical_ingredient_id"] == target
        and review_problem(linked[key], load_yaml(repo_root / "ingredients" / f"{target}.yaml"))
    }
    if len(left) < len(waiting):
        write_unreviewed(repo_root, left)
    return len(waiting) - len(left)


def link_errors(repo_root: Path) -> list[str]:
    """Links of a removed source, links without a valid verdict, and a stale waiting list."""
    waiting = read_unreviewed(repo_root)
    still_waiting: set[LinkKey] = set()
    errors = []

    @lru_cache(maxsize=None)
    def ingredient(ingredient_id: str) -> dict:
        path = repo_root / "ingredients" / f"{ingredient_id}.yaml"
        return load_yaml(path) if path.exists() else {}

    for path, mapping in iter_mappings(repo_root):
        if not is_linked(mapping):
            continue
        where = path.relative_to(repo_root)
        if mapping["source"] == REMOVED_SOURCE:
            errors.append(f"{where}: an FNDDS row cannot be linked, its values are computed recipes")
            continue
        if not needs_verdict(mapping):
            continue
        key, target = link_key(mapping), mapping["canonical_ingredient_id"]
        problem = review_problem(mapping, ingredient(target))
        if problem is None:
            continue
        if waiting.get(key) == target:
            still_waiting.add(key)
        else:
            errors.append(f"{where}: link to {target}: {problem} (see `review` in README.md)")
    errors.extend(
        f"{UNREVIEWED_FILE}: {source}/{source_id} no longer waits for a verdict, run validate.py --update-waiting-list"
        for source, source_id in sorted(waiting.keys() - still_waiting)
    )
    return errors
