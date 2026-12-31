"""One uncooked state per food.

ingest reads the values of a food before cooking from its `raw` rows, and from its `dry` rows only
when it has no `raw` one. A food that is only sold dried and has both loses the values of its `dry` rows.

A `dry` row next to `raw` ones is right when it describes another form of the food (dried basil on
basil): its verdict is `prepared_form`, and it must stay out of the values of the fresh food.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from link_reviews import iter_mappings, needs_verdict


def mixed_state_errors(repo_root: Path) -> list[str]:
    """Foods with used raw rows and a used dry row that is not marked as another form of the food."""
    with_raw_rows: set[str] = set()
    dry_rows: dict[str, list[str]] = defaultdict(list)
    for _, mapping in iter_mappings(repo_root):
        if not needs_verdict(mapping) or mapping.get("ignored"):
            continue
        ingredient_id = mapping["canonical_ingredient_id"]
        state = mapping.get("cooking_method", "raw")
        if state == "raw":
            with_raw_rows.add(ingredient_id)
        elif state == "dry" and (mapping.get("review") or {}).get("verdict") != "prepared_form":
            dry_rows[ingredient_id].append(f"{mapping['source']}/{mapping['source_id']}")
    return [
        f"source_mappings: {ingredient_id} has raw rows, which hide its dry rows {', '.join(rows)}: give them "
        "one state, or the verdict prepared_form if they describe another form of the food"
        for ingredient_id, rows in sorted(dry_rows.items())
        if ingredient_id in with_raw_rows
    ]
