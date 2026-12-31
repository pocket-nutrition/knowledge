import pytest
from conftest import review

from dried_states import mixed_state_errors


def test_food_with_raw_rows_and_a_dry_row_of_the_same_food_is_refused(repo):
    repo.ingredient("oat_bran")
    repo.link("usda_sr", "1", "oat_bran", review=review("oat_bran"))
    repo.link("ciqual", "2", "oat_bran", cooking_method="dry", review=review("oat_bran"))

    errors = mixed_state_errors(repo.root)

    assert len(errors) == 1
    assert "oat_bran" in errors[0] and "ciqual/2" in errors[0]


def test_variety_filed_dry_next_to_raw_rows_is_refused(repo):
    repo.ingredient("rye_flour")
    repo.link("nevo", "1", "rye_flour", cooking_method="raw", review=review("rye_flour"))
    repo.link("ciqual", "2", "rye_flour", cooking_method="dry", review=review("rye_flour", "variety"))

    assert len(mixed_state_errors(repo.root)) == 1


def test_dried_form_of_a_fresh_food_is_accepted(repo):
    repo.ingredient("basil", "spice_herb")
    repo.link("ciqual", "1", "basil", review=review("basil"))
    repo.link("ciqual", "2", "basil", cooking_method="dry", review=review("basil", "prepared_form"))

    assert mixed_state_errors(repo.root) == []


@pytest.mark.parametrize("state", ["raw", "dry"])
def test_food_with_a_single_uncooked_state_is_accepted(repo, state):
    repo.ingredient("prune", "fruit")
    repo.link("ciqual", "1", "prune", cooking_method=state, review=review("prune"))
    repo.link("nevo", "2", "prune", cooking_method=state, review=review("prune"))
    repo.link("nevo", "3", "prune", cooking_method="boiled", review=review("prune"))

    assert mixed_state_errors(repo.root) == []


@pytest.mark.parametrize("ignored_state", ["raw", "dry"])
def test_ignored_row_does_not_count(repo, ignored_state):
    used_state = "dry" if ignored_state == "raw" else "raw"
    repo.ingredient("millet")
    repo.link("ciqual", "1", "millet", cooking_method=used_state, review=review("millet"))
    repo.link("nevo", "2", "millet", cooking_method=ignored_state, ignored="wrong values", review=review("millet"))

    assert mixed_state_errors(repo.root) == []


def test_unlinked_and_composite_rows_do_not_count(repo):
    repo.link("ciqual", "1", None)
    repo.link("ciqual", "2", None, cooking_method="dry")
    repo.link("ciqual", "3", "_composite")
    repo.link("ciqual", "4", "_composite", cooking_method="dry")

    assert mixed_state_errors(repo.root) == []
