"""French text in the catalogue uses the typographic apostrophe ’, never the straight one '.

The apps and the site already write French with ’, and catalogue names are shown next to that
text. Search does not depend on it: the API and the search index fold every apostrophe to the same one,
so a query typed with either still finds the food.

Usage:
    python scripts/french_apostrophes.py          list the French values that hold a straight apostrophe
    python scripts/french_apostrophes.py --fix    rewrite them in place with ’

validate.py runs the same check and fails CI on any hit.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

FOLDERS = ("ingredients", "recipes", "cooking_relationships", "source_mappings")
STRAIGHT = "'"
TYPOGRAPHIC = "\u2019"

# A YAML key line ("  fr:", "    name: …") at some indent.
_KEY_LINE = re.compile(r"^(\s*)([A-Za-z0-9_]+):(.*)$")
# A list item ("- melon d'hiver") at some indent.
_ITEM_LINE = re.compile(r"^(\s*)- ")


def is_french_key(key: str) -> bool:
    """`fr` itself (names.fr), or any key with a `_fr` part."""
    return re.search(r"(^|_)fr(_|$)", key) is not None


def french_lines(text: str) -> list[int]:
    """Indexes of the lines whose value belongs to a French key: the key line itself and its list items.

    Works on the text rather than on parsed YAML so a fix keeps the file byte for byte apart from the
    apostrophes. The catalogue's French values are plain or double-quoted scalars: a single-quoted
    scalar would need its doubled '' handled, so such a line is never reported or rewritten here.
    """
    hits: list[int] = []
    # The innermost key whose block we are in: (indent, is_french).
    stack: list[tuple[int, bool]] = []
    for i, line in enumerate(text.splitlines()):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        item = _ITEM_LINE.match(line)
        key = _KEY_LINE.match(line) if not item else None
        if key:
            while stack and stack[-1][0] >= indent:
                stack.pop()
            # names.fr.name and names.fr.aliases are French because `fr` above them is.
            french = is_french_key(key.group(2)) or (bool(stack) and stack[-1][1])
            stack.append((indent, french))
            if french and key.group(3).strip():
                hits.append(i)
        elif item:
            while stack and stack[-1][0] > indent:
                stack.pop()
            if stack and stack[-1][1]:
                hits.append(i)
    return hits


def _is_single_quoted(line: str) -> bool:
    value = line.split(":", 1)[1].strip() if _KEY_LINE.match(line) else line.lstrip()[2:].strip()
    return value.startswith("'")


def straight_apostrophes(text: str) -> list[tuple[int, str]]:
    """(line number, line) for every French value line that holds a straight apostrophe."""
    lines = text.splitlines()
    return [
        (i + 1, lines[i])
        for i in french_lines(text)
        if STRAIGHT in lines[i] and not _is_single_quoted(lines[i])
    ]


def fix(text: str) -> str:
    lines = text.split("\n")
    for number, _ in straight_apostrophes(text):
        lines[number - 1] = lines[number - 1].replace(STRAIGHT, TYPOGRAPHIC)
    return "\n".join(lines)


def find(repo_root: Path) -> list[str]:
    """One message per French value with a straight apostrophe, for validate.py."""
    found: list[str] = []
    for folder in FOLDERS:
        for path in sorted((repo_root / folder).rglob("*.yaml")):
            for number, line in straight_apostrophes(path.read_text(encoding="utf-8")):
                found.append(
                    f"{path}:{number}: French text uses a straight apostrophe, write ’ "
                    f"(python scripts/french_apostrophes.py --fix): {line.strip()}"
                )
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).parent.parent)
    parser.add_argument("--fix", action="store_true", help="Rewrite the values in place.")
    args = parser.parse_args()

    if not args.fix:
        found = find(args.repo_root)
        for message in found:
            print(message)
        sys.exit(1 if found else 0)

    changed = 0
    for folder in FOLDERS:
        for path in sorted((args.repo_root / folder).rglob("*.yaml")):
            text = path.read_text(encoding="utf-8")
            fixed = fix(text)
            if fixed != text:
                path.write_text(fixed, encoding="utf-8")
                changed += 1
    print(f"{changed} file(s) rewritten.")


if __name__ == "__main__":
    main()
