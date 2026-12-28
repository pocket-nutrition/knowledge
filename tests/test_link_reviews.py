import pytest
from conftest import review

import link_reviews
from link_reviews import alarms, link_errors, review_problem, write_unreviewed


def mapping(**fields):
    return {"source": "ciqual", "source_id": "1", "canonical_ingredient_id": "rice", **fields}


@pytest.mark.parametrize("verdict", ["same_food", "variety"])
def test_row_of_the_same_food_is_accepted(verdict):
    assert review_problem(mapping(review=review("rice", verdict))) is None


def test_link_without_verdict_is_refused():
    assert "no verdict" in review_problem(mapping())


def test_verdict_given_for_another_ingredient_no_longer_counts():
    assert "was given for pasta" in review_problem(mapping(review=review("pasta")))


@pytest.mark.parametrize("verdict", ["other_food", "doubt"])
def test_verdicts_that_never_allow_a_link(verdict):
    assert verdict in review_problem(mapping(review=review("rice", verdict)))


def test_prepared_form_needs_its_state_or_to_be_ignored():
    prepared = review("rice", "prepared_form")
    assert review_problem(mapping(review=prepared)) is not None
    assert review_problem(mapping(review=prepared, cooking_method="raw")) is not None
    assert review_problem(mapping(review=prepared, cooking_method="dry")) is None
    assert review_problem(mapping(review=prepared, ignored="powder")) is None


def test_added_fat_is_accepted_only_when_ignored():
    fat = review("rice", "added_fat")
    assert review_problem(mapping(review=fat, cooking_method="fried")) is not None
    assert review_problem(mapping(review=fat, cooking_method="fried", ignored="oil added")) is None


CHERVIL = {"id": "chervil", "names": {"en": {"name": "chervil"}}, "food_group": "spice_herb"}


def test_dried_label_counted_as_fresh_raises_an_alarm():
    row = mapping(label="Chervil, dried")
    assert alarms(row, CHERVIL) == ["dried row counted as fresh"]
    assert alarms({**row, "cooking_method": "dry"}, CHERVIL) == []


def test_dried_label_on_a_dried_ingredient_is_normal():
    dried = {"names": {"en": {"name": "dried cherry"}}, "food_group": "fruit"}
    assert alarms(mapping(label="Cherries, tart, dried"), dried) == []


def test_fish_row_on_a_fruit_raises_an_alarm():
    fruit = {"names": {"en": {"name": "pomegranate"}}, "food_group": "fruit"}
    row = mapping(label="Grenadier, cru", meta={"group": "viandes, oeufs, poissons"})
    assert alarms(row, fruit) == ["animal row on a plant ingredient"]
    meat = {"names": {"en": {"name": "beef"}}, "food_group": "meat"}
    assert alarms(mapping(label="Carrot", source="bls", meta={"group": "G"}), meat) == ["plant row on an animal ingredient"]


def test_alarmed_link_needs_a_second_reading():
    row = mapping(label="Chervil, dried", canonical_ingredient_id="chervil", review=review("chervil"))
    assert "second reading" in review_problem(row, CHERVIL)
    assert review_problem({**row, "review": review("chervil", rechecked_by="strong")}, CHERVIL) is None


def test_existing_links_wait_in_the_list_and_new_ones_are_refused(repo):
    repo.ingredient("rice")
    repo.link("ciqual", "1", "rice")
    write_unreviewed(repo.root, {("ciqual", "1"): "rice"})
    assert link_errors(repo.root) == []
    repo.link("ciqual", "2", "rice")
    assert len(link_errors(repo.root)) == 1


def test_link_moved_to_another_ingredient_leaves_the_waiting_list(repo):
    repo.ingredient("rice")
    repo.ingredient("pasta")
    write_unreviewed(repo.root, {("ciqual", "1"): "rice"})
    repo.link("ciqual", "1", "pasta")
    assert any("ciqual/1" in e and "no verdict" in e for e in link_errors(repo.root))


def test_waiting_list_only_holds_links_that_still_wait(repo):
    repo.ingredient("rice")
    repo.link("ciqual", "1", "rice", review=review("rice"))
    write_unreviewed(repo.root, {("ciqual", "1"): "rice", ("ciqual", "9"): "rice"})
    assert len([e for e in link_errors(repo.root) if "unreviewed_links" in e]) == 2


def test_fndds_rows_cannot_be_linked(repo):
    repo.ingredient("rice")
    repo.link("usda", "1", "rice", review=review("rice"))
    repo.link("usda", "2", None)
    repo.link("usda", "3", "_composite")
    assert [("usda/1" in e, "FNDDS" in e) for e in link_errors(repo.root)] == [(True, True)]


def test_reference_rows_need_no_verdict(repo):
    repo.ingredient("rice")
    repo.link("reference", "r1", "rice")
    assert link_errors(repo.root) == []


def test_the_waiting_list_drops_the_links_reviewed_by_hand(repo):
    repo.ingredient("apple", "fruit")
    repo.link("ciqual", "1", "apple", review=review("apple"))
    repo.link("ciqual", "2", "apple")
    repo.link("ciqual", "3", None)
    link_reviews.write_unreviewed(repo.root, {("ciqual", n): "apple" for n in "123"})

    assert link_reviews.update_waiting_list(repo.root) == 2

    assert link_reviews.read_unreviewed(repo.root) == {("ciqual", "2"): "apple"}
    assert link_reviews.link_errors(repo.root) == []
