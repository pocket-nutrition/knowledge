"""Read and write the `names` block of an ingredient or a recipe.

names:
  en: {name: apple, plural: apples, aliases: [...], unit_label: apple}
  fr: {name: pomme, ...}

One entry per two-letter language code. A new language needs no change here nor in the schema.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def _entry(data: dict[str, Any], lang: str) -> dict[str, Any]:
    return (data.get("names") or {}).get(lang) or {}


def name(data: dict[str, Any], lang: str) -> str:
    """The name of the food in this language, or "" when it has none."""
    return _entry(data, lang).get("name") or ""


def aliases(data: dict[str, Any], lang: str) -> list[str]:
    return list(_entry(data, lang).get("aliases") or [])


def with_name_field(data: dict[str, Any], lang: str, field: str, value: Any) -> dict[str, Any]:
    """A copy of the food where names.<lang>.<field> is `value`."""
    names = data.get("names") or {}
    return {**data, "names": {**names, lang: {**(names.get(lang) or {}), field: value}}}


def searchable_labels(data: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """(language, text) for every name, plural and alias: what the search index holds."""
    for lang, entry in (data.get("names") or {}).items():
        for text in (entry.get("name"), entry.get("plural"), *(entry.get("aliases") or [])):
            if text:
                yield lang, str(text)
