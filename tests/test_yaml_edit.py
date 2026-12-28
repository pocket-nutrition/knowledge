import yaml

from yaml_edit import with_fields

TEXT = """canonical_ingredient_id: rice
label: 'Rice: raw'
meta:
  group: A
  subgroup: B
source_id: '1'
"""


def test_only_the_named_field_changes():
    assert with_fields(TEXT, {"canonical_ingredient_id": "pasta"}) == TEXT.replace("_id: rice", "_id: pasta")


def test_blocks_are_added_replaced_and_removed_whole():
    review = {"ingredient": "rice", "verdict": "same_food"}
    added = with_fields(TEXT, {"review": review})
    assert added.startswith(TEXT) and yaml.safe_load(added)["review"] == review
    assert with_fields(added, {"review": ...}) == TEXT
    assert yaml.safe_load(with_fields(TEXT, {"meta": {"group": "C"}}))["meta"] == {"group": "C"}


def test_null_is_a_value():
    assert yaml.safe_load(with_fields(TEXT, {"canonical_ingredient_id": None}))["canonical_ingredient_id"] is None


def test_a_value_with_a_blank_line_is_replaced_whole():
    text = with_fields("a: 1\n", {"note": "first\n\nsecond"})

    assert with_fields(text, {"note": "x"}) == "a: 1\nnote: x\n"
