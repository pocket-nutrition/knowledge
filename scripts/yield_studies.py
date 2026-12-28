"""One yield per (ingredient, cooking method): the mean of its studies.

Every file of cooking_relationships/ is one study of a pair: `<id>__<method>.yaml`, and
`<id>__<method>__<anything>.yaml` for the other studies of the same pair. No source is the
reference. The yield the platform uses is computed by pocket-nutrition-community when it loads
the catalogue (`_aggregate_relationships` in app/loader.py); this module follows the same rules
so that scripts and reports show the value that will be served:

- a file with `ignored: <reason>` is left out (e.g. the food was cooked with added fat);
- a file without `yield_factor` (the `*_pair` ones) only holds nutrient retentions: the cooking
  model of pocket-nutrition-ingest computes the weight change from the table rows;
- several files of one source (USDA sub-cuts) are one study, their mean;
- measured weight changes are used alone when there is one, the others only when nothing was
  measured.

    python scripts/yield_studies.py            # pairs with several studies and their yield
"""
from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path
from statistics import mean

import yaml

log = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parent.parent

MEASURED_SOURCES = frozenset({
    "fsanz_npc", "usda_ah102", "usda_yield", "usda_yield_mp_r2", "livsmedelsverket_yield",
})

Pair = tuple[str, str]  # (raw_id, cooking_method)


def load_studies(repo_root: Path = REPO_ROOT) -> dict[Pair, list[dict]]:
    """Every relationship file, grouped by pair. Each study carries its file name as `_file`."""
    studies: dict[Pair, list[dict]] = defaultdict(list)
    for path in sorted((repo_root / "cooking_relationships").glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("raw_id") and data.get("cooking_method"):
            studies[(data["raw_id"], data["cooking_method"])].append({**data, "_file": path.name})
    return dict(studies)


def used_studies(entries: list[dict]) -> dict[str, list[dict]]:
    """The studies that make the yield, by source: the measured ones, else all that hold a yield."""
    by_source: dict[str, list[dict]] = defaultdict(list)
    for entry in entries:
        if not entry.get("ignored") and entry.get("yield_factor") is not None:
            by_source[entry.get("source") or ""].append(entry)
    measured = {source: es for source, es in by_source.items() if source in MEASURED_SOURCES}
    return measured or dict(by_source)


def aggregate_yield(entries: list[dict]) -> float | None:
    """The yield of a pair, or None when no study counts."""
    used = used_studies(entries)
    if not used:
        return None
    return round(mean(mean(e["yield_factor"] for e in es) for es in used.values()), 4)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    several = {pair: entries for pair, entries in load_studies().items() if len(entries) > 1}
    for (raw_id, method), entries in sorted(several.items()):
        used = used_studies(entries)
        parts = [
            f"{e.get('source')} {e.get('yield_factor', '-')}"
            + ("" if e.get("source") in used and not e.get("ignored") else " (not used)")
            for e in entries
        ]
        log.info("%s %s: %s <- %s", raw_id, method, aggregate_yield(entries), "; ".join(parts))
    log.info("%d pairs with several studies", len(several))


if __name__ == "__main__":
    main()
