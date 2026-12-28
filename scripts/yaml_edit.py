"""Change top-level fields of a YAML file and leave its other lines as they are.

Dumping a whole file again reorders and requotes it, and hides a one-field change in the diff.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml


def _block(field: str, value: object) -> str:
    return yaml.dump({field: value}, allow_unicode=True, default_flow_style=False, sort_keys=False, width=1000)


def with_fields(text: str, fields: dict[str, object]) -> str:
    """The YAML text with these top-level fields set; a field set to `...` is removed."""
    for field, value in fields.items():
        # A field spans its own line and the indented (or "- ") lines that follow, blank lines between them included.
        pattern = re.compile(rf"(?m)^{re.escape(field)}:.*\n?(?:(?:[ ]+|- ).*\n?|\n+(?=[ ]))*")
        block = "" if value is ... else _block(field, value)
        text, count = pattern.subn(lambda _: block, text, count=1)
        if not count and block:
            text = (text if not text or text.endswith("\n") else f"{text}\n") + block
    return text


def set_fields(path: Path, fields: dict[str, object]) -> None:
    updated = with_fields(path.read_text(encoding="utf-8"), fields)
    path.write_text(updated, encoding="utf-8")
