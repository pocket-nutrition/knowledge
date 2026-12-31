"""A food the apps show in ml answers a volume only with a density in the state they measure it in."""
import pytest
from conftest import review

from validate import _validate_ml_density
from ingredient_links import searchable_ingredients


def errors(repo):
    return _validate_ml_density(repo.root, searchable_ingredients(repo.root))


def linked(repo, ingredient_id, **fields):
    repo.ingredient(ingredient_id, **fields)
    repo.link("ciqual", ingredient_id, ingredient_id, review=review(ingredient_id))


@pytest.mark.parametrize("states", [
    {"raw": {"portion_g": 100.0}},
    {"raw": {"density_g_ml": None}},
    {"cooked": {"density_g_ml": 1.0}},
])
def test_a_searchable_food_in_ml_needs_a_raw_or_processed_density(repo, states):
    linked(repo, "soup", display_unit="ml", states=states)
    assert ["ingredients/soup.yaml" in e and "density_g_ml" in e for e in errors(repo)] == [True]


@pytest.mark.parametrize("state", ["raw", "processed"])
def test_a_raw_or_processed_density_is_enough(repo, state):
    linked(repo, "soup", display_unit="ml", states={state: {"density_g_ml": 1.04}})
    assert errors(repo) == []


def test_a_food_that_extends_another_needs_its_own_density(repo):
    linked(repo, "soup", display_unit="ml", states={"raw": {"density_g_ml": 1.04}})
    repo.ingredient("leek_soup", extends="soup")  # shown in ml like its parent
    assert ["ingredients/leek_soup.yaml" in e for e in errors(repo)] == [True]


def test_foods_in_grams_unavailable_or_not_searchable_need_none(repo):
    linked(repo, "rice", display_unit="g")
    linked(repo, "bread")
    repo.ingredient("gravy", display_unit="ml", unavailable="no table describes it")
    repo.ingredient("draft", display_unit="ml")
    assert errors(repo) == []
