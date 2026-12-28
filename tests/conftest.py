import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


class Repo:
    """A small knowledge repository on disk."""

    def __init__(self, root: Path):
        self.root = root
        for folder in ("ingredients", "source_mappings", "cooking_relationships", "recipes", "review"):
            (root / folder).mkdir()

    def ingredient(self, ingredient_id: str, group: str = "cereal", **fields) -> None:
        data = {"id": ingredient_id, "names": {"en": {"name": ingredient_id.replace("_", " ")}},
                "food_group": group, "states": {"raw": {}}, **fields}
        self._write(f"ingredients/{ingredient_id}.yaml", data)

    def link(self, source: str, source_id: str, ingredient_id: str | None, **fields) -> None:
        data = {"source": source, "source_id": source_id, "canonical_ingredient_id": ingredient_id, **fields}
        self._write(f"source_mappings/{source}/{source_id}.yaml", data)

    def read(self, relative: str) -> dict:
        return yaml.safe_load((self.root / relative).read_text(encoding="utf-8"))

    def _write(self, relative: str, data: dict) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def review(ingredient_id: str, verdict: str = "same_food", **fields) -> dict:
    return {"ingredient": ingredient_id, "verdict": verdict, "reader": "test-reader", "reason": "test", **fields}
