"""Typed links between ingredients.

- `extends: <id>`: the same food in another shape or variety. It takes every value it does not store
  from its parent: raw profile, cooking, eating modes, portion. Never the name nor the density.
- `variant_of: <id>`: another food that cooks the same. It inherits cooking only
  (see generate_variant_yields.py).
- `made_from: {ingredient, process}` and `part_of: <id>`: what the food comes from. Nothing is inherited.
- `unavailable: <reason>`: no food table describes it. It stays in the search index without values, so
  that typing its name answers "unavailable" and not the values of another food.

ingest resolves `extends`; this module only checks the links.
"""
from __future__ import annotations

from pathlib import Path

from link_reviews import UNREVIEWED_SOURCES, is_linked, iter_mappings, load_yaml


def load_ingredients(repo_root: Path) -> dict[str, dict]:
    return {p.stem: load_yaml(p) for p in sorted((repo_root / "ingredients").glob("*.yaml"))}


def mapped_ingredients(repo_root: Path) -> set[str]:
    """Ingredients a food table row gives values to. An `ignored` row gives none, ingest never reads it."""
    return {
        mapping["canonical_ingredient_id"]
        for _, mapping in iter_mappings(repo_root)
        if is_linked(mapping) and not mapping.get("ignored") and mapping["source"] not in UNREVIEWED_SOURCES
    }


def searchable_ingredients(repo_root: Path, mapped: set[str] | None = None) -> set[str]:
    """Every ingredient the search index holds."""
    declared = {
        ingredient_id
        for ingredient_id, data in load_ingredients(repo_root).items()
        if data.get("extends") or data.get("unavailable")
    }
    return declared | (mapped_ingredients(repo_root) if mapped is None else mapped)


def _parent_problem(ingredient_id: str, data: dict, ingredients: dict[str, dict]) -> str | None:
    parent_id = data["extends"]
    parent = ingredients.get(parent_id)
    if parent is None:
        return "unknown ingredient"
    if parent_id == ingredient_id:
        return "an ingredient cannot extend itself"
    if parent.get("food_group") != data.get("food_group"):
        return f"food group {data.get('food_group')} differs from {parent.get('food_group')}"
    grandparent = parent.get("extends") or parent.get("variant_of")
    if grandparent:
        return f"the parent itself depends on {grandparent} (one level only)"
    if data.get("variant_of"):
        return "an ingredient cannot have both extends and variant_of"
    return None


def ingredient_link_errors(repo_root: Path, mapped: set[str] | None = None) -> list[str]:
    return errors_among(load_ingredients(repo_root), mapped_ingredients(repo_root) if mapped is None else mapped)


def errors_among(ingredients: dict[str, dict], mapped: set[str]) -> list[str]:
    errors = []
    for ingredient_id, data in ingredients.items():
        where = f"ingredients/{ingredient_id}.yaml"
        if data.get("extends"):
            problem = _parent_problem(ingredient_id, data, ingredients)
            if problem:
                errors.append(f"{where}: extends {data['extends']}: {problem}")
        base = ingredients.get(data.get("variant_of") or "")
        if base and base.get("extends"):
            errors.append(f"{where}: variant_of {data['variant_of']}: the base itself extends "
                          f"{base['extends']} (one level only)")
        origins = {"made_from": (data.get("made_from") or {}).get("ingredient"), "part_of": data.get("part_of")}
        for field, origin in origins.items():
            if origin and (origin == ingredient_id or origin not in ingredients):
                errors.append(f"{where}: {field} {origin}: must be another known ingredient")
        if data.get("unavailable") and (data.get("extends") or ingredient_id in mapped):
            errors.append(f"{where}: unavailable, but it has a source row or a parent: remove one of them")
    return errors
