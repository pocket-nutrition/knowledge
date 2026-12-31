"""Validate all YAML files in pocket-nutrition-knowledge against their JSON schemas.

Usage:
    python scripts/validate.py [--repo-root PATH]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

import jsonschema
import yaml

from generate_variant_yields import sync, variant_errors

sys.path.insert(0, str(Path(__file__).parent))
from dried_states import mixed_state_errors  # noqa: E402
from ingredient_links import ingredient_link_errors, load_ingredients, mapped_ingredients, searchable_ingredients  # noqa: E402
from link_reviews import link_errors, update_waiting_list  # noqa: E402
from food_names import searchable_labels  # noqa: E402
from french_apostrophes import find as find_straight_apostrophes  # noqa: E402


SCHEMA_MAP: dict[str, str] = {
    "ingredients": "ingredient.schema.json",
    "source_mappings": "source_mapping.schema.json",
    "cooking_relationships": "cooking_relationship.schema.json",
    "recipes": "recipe.schema.json",
}

# A source_mapping whose label matches any of these tokens describes a
# *cooked* nutritional row and must carry a non-`raw` `cooking_method` so the
# community UI can group references on the canonical ingredient correctly.
_COOKED_LABEL_RE = re.compile(
    r"\b(cuit|cuite|cuits|cuites|cooked|boiled|grilled|roasted|"
    r"fried|steamed|braised|sauté|saute|baked)\b",
    re.IGNORECASE,
)


def _load_schema(schemas_dir: Path, schema_file: str) -> dict:
    with open(schemas_dir / schema_file) as f:
        return json.load(f)


def _unquoted_languages(data: dict) -> list[str]:
    """YAML reads the Norwegian code `no` as false, which the schema cannot see: ask for quotes."""
    names = data.get("names") if isinstance(data, dict) else None
    return [
        f"names: language code {code!r} is not text, write it between quotes ('no':)"
        for code in (names if isinstance(names, dict) else {})
        if not isinstance(code, str)
    ]


def validate_repo(repo_root: Path) -> list[str]:
    schemas_dir = repo_root / "schemas"
    errors: list[str] = []

    for folder, schema_file in SCHEMA_MAP.items():
        schema = _load_schema(schemas_dir, schema_file)
        validator = jsonschema.Draft7Validator(schema)

        for yaml_path in sorted((repo_root / folder).rglob("*.yaml")):
            with open(yaml_path) as f:
                try:
                    data = yaml.safe_load(f)
                except yaml.YAMLError as exc:
                    errors.append(f"{yaml_path}: YAML parse error: {exc}")
                    continue

            for err in validator.iter_errors(data):
                errors.append(f"{yaml_path}: {err.message} (path: {list(err.path)})")
            errors.extend(f"{yaml_path}: {message}" for message in _unquoted_languages(data))

    errors.extend(_validate_recipe_references(repo_root))
    errors.extend(_validate_mapping_targets(repo_root))
    errors.extend(mixed_state_errors(repo_root))
    errors.extend(variant_errors(repo_root))
    errors.extend(f"cooking_relationships: variant yields out of step ({change}): "
                  "run scripts/generate_variant_yields.py" for change in sync(repo_root, write=False))
    errors.extend(find_straight_apostrophes(repo_root))
    errors.extend(_validate_swelling_portions(repo_root))
    mapped = mapped_ingredients(repo_root)
    errors.extend(ingredient_link_errors(repo_root, mapped))
    errors.extend(link_errors(repo_root))
    searchable = searchable_ingredients(repo_root, mapped)
    errors.extend(_validate_unique_labels(repo_root, searchable))
    errors.extend(_validate_ml_density(repo_root, searchable))
    return errors


# A food whose wet-cooking yield reaches this factor (dried pulses, rice, pasta)
# gains weight when cooked, so its cooked portion cannot weigh less than its raw one.
_SWELLING_YIELD = 1.5
_WET_METHODS = ("boiled", "cooked", "steamed")


def _validate_swelling_portions(repo_root: Path) -> list[str]:
    """Catch a dry serving size stored as the cooked portion."""
    yields: dict[str, list[float]] = {}
    for path in (repo_root / "cooking_relationships").glob("*.yaml"):
        data = yaml.safe_load(path.read_text()) or {}
        if data.get("cooking_method") in _WET_METHODS and data.get("yield_factor"):
            yields.setdefault(data["raw_id"], []).append(data["yield_factor"])

    errors: list[str] = []
    for ingredient_id, data in load_ingredients(repo_root).items():
        path = repo_root / "ingredients" / f"{ingredient_id}.yaml"
        states = data.get("states") or {}
        raw_g = (states.get("raw") or {}).get("portion_g")
        cooked_g = (states.get("cooked") or {}).get("portion_g")
        if raw_g is None or cooked_g is None:
            continue
        if max(yields.get(ingredient_id) or yields.get(data.get("extends"), [0])) >= _SWELLING_YIELD and cooked_g < raw_g:
            errors.append(
                f"{path}: cooked portion {cooked_g} g is lighter than the raw portion "
                f"{raw_g} g, but this food swells when cooked"
            )
    return errors


# The states whose density the API uses for a volume measured raw. It never borrows the cooked one.
_UNCOOKED_STATES = ("raw", "processed")


def _validate_ml_density(repo_root: Path, searchable: set[str]) -> list[str]:
    """A searchable food shown in ml needs a density, or the API answers its volume as unavailable."""
    ingredients = load_ingredients(repo_root)
    errors: list[str] = []
    for ingredient_id in sorted(searchable & ingredients.keys()):
        data = ingredients[ingredient_id]
        parent = ingredients.get(data.get("extends"), {})
        if data.get("unavailable") or data.get("display_unit", parent.get("display_unit")) != "ml":
            continue
        states = data.get("states") or {}
        if any((states.get(state) or {}).get("density_g_ml") for state in _UNCOOKED_STATES):
            continue
        errors.append(
            f"{repo_root / 'ingredients' / ingredient_id}.yaml: shown in ml, but it has no density_g_ml "
            "in its raw or processed state: a volume of it would be unavailable"
        )
    return errors


_MAPPING_TARGET = re.compile(r"(?m)^canonical_ingredient_id: *['\"]?([^'\"\s#]+)")
# Not ingredients: an excluded row, and an unlinked one.
_MAPPING_NON_TARGETS = frozenset({"_composite", "null", "~"})


def _validate_mapping_targets(repo_root: Path) -> list[str]:
    """Every source mapping must point to an existing ingredient YAML."""
    known = {path.stem for path in (repo_root / "ingredients").glob("*.yaml")}
    errors: list[str] = []
    for path in sorted((repo_root / "source_mappings").rglob("*.yaml")):
        match = _MAPPING_TARGET.search(path.read_text())
        if not match or match.group(1) in _MAPPING_NON_TARGETS or match.group(1) in known:
            continue
        errors.append(
            f"{path}: maps to unknown ingredient '{match.group(1)}' "
            f"(no ingredients/{match.group(1)}.yaml)"
        )
    return errors


_LABEL_SEPARATORS = re.compile(r"[^a-z0-9]+")


def _label_key(text: str) -> str:
    """A name as the search index compares it: lower case, no accent, punctuation as spaces."""
    folded = text.lower().replace("œ", "oe").replace("æ", "ae")
    folded = unicodedata.normalize("NFKD", folded).encode("ascii", "ignore").decode("ascii")
    return _LABEL_SEPARATORS.sub(" ", folded).strip()


def _validate_unique_labels(repo_root: Path, searchable: set[str]) -> list[str]:
    """In one language, a name, plural or alias belongs to one searchable ingredient.

    The API takes the first ingredient whose label equals the typed name. When two carry it,
    the winner is arbitrary and changes each time the index is rebuilt.
    """
    owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    for path in sorted((repo_root / "ingredients").glob("*.yaml")):
        if path.stem not in searchable:
            continue
        data = yaml.safe_load(path.read_text()) or {}
        for lang, label in searchable_labels(data):
            owners[(lang, _label_key(label))].add(path.stem)
    return [
        f"ingredients: '{label}' ({lang}) names {len(ids)} ingredients: {', '.join(sorted(ids))}"
        for (lang, label), ids in sorted(owners.items(), key=str)
        if len(ids) > 1 and label
    ]


def _validate_recipe_references(repo_root: Path) -> list[str]:
    """Every recipe component must reference an existing ingredient YAML."""
    errors: list[str] = []
    ingredients_dir = repo_root / "ingredients"

    for yaml_path in sorted((repo_root / "recipes").rglob("*.yaml")):
        try:
            with open(yaml_path) as f:
                data = yaml.safe_load(f)
        except yaml.YAMLError:
            continue  # already reported as a schema/parse error
        if not isinstance(data, dict):
            continue
        for component in data.get("components") or []:
            ingredient_id = (component or {}).get("ingredient_id")
            if ingredient_id and not (ingredients_dir / f"{ingredient_id}.yaml").exists():
                errors.append(
                    f"{yaml_path}: component references unknown ingredient "
                    f"'{ingredient_id}' (no ingredients/{ingredient_id}.yaml)"
                )

    return errors


def find_warnings(repo_root: Path) -> list[str]:
    """Non-fatal checks reported separately from hard schema errors."""
    warnings: list[str] = []

    mappings_dir = repo_root / "source_mappings"
    for yaml_path in sorted(mappings_dir.rglob("*.yaml")):
        try:
            with open(yaml_path) as f:
                data = yaml.safe_load(f)
        except yaml.YAMLError:
            continue
        if not isinstance(data, dict):
            continue
        label = data.get("label") or ""
        if not _COOKED_LABEL_RE.search(label):
            continue
        cooking_method = data.get("cooking_method", "raw")
        if cooking_method == "raw":
            warnings.append(
                f"{yaml_path}: label looks cooked ({label!r}) but "
                f"cooking_method is 'raw'"
            )

    return warnings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).parent.parent)
    parser.add_argument(
        "--warn-cooked",
        action="store_true",
        help="Report cooked-looking source mappings without an explicit cooking_method.",
    )
    parser.add_argument(
        "--update-waiting-list",
        action="store_true",
        help="First take the links that got a verdict off review/unreviewed_links.tsv.",
    )
    args = parser.parse_args()

    if args.update_waiting_list:
        print(f"{update_waiting_list(args.repo_root)} links taken off the waiting list.")

    errors = validate_repo(args.repo_root)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        print(f"\n{len(errors)} validation error(s) found.", file=sys.stderr)
        sys.exit(1)

    if args.warn_cooked:
        warnings = find_warnings(args.repo_root)
        for w in warnings:
            print(f"WARN: {w}", file=sys.stderr)
        if warnings:
            print(
                f"\n{len(warnings)} cooked-label warning(s) — re-tag with "
                f"cooking_method.",
                file=sys.stderr,
            )

    yaml_count = sum(
        len(list((args.repo_root / folder).rglob("*.yaml")))
        for folder in SCHEMA_MAP
    )
    print(f"OK — {yaml_count} files validated successfully.")


if __name__ == "__main__":
    main()
