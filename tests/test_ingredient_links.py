from conftest import review

from ingredient_links import ingredient_link_errors, searchable_ingredients


def errors(repo):
    return ingredient_link_errors(repo.root)


def test_a_food_may_extend_another_of_its_group(repo):
    repo.ingredient("pasta")
    repo.ingredient("spaghetti", extends="pasta")
    assert errors(repo) == []


def test_unknown_self_and_other_group_parents_are_refused(repo):
    repo.ingredient("beef", group="meat")
    repo.ingredient("a", extends="nothing")
    repo.ingredient("b", extends="b")
    repo.ingredient("c", extends="beef")
    assert [("unknown" in e, "itself" in e, "food group" in e) for e in errors(repo)] == [
        (True, False, False), (False, True, False), (False, False, True)]


def test_extends_keeps_one_level(repo):
    repo.ingredient("pasta")
    repo.ingredient("long_pasta", extends="pasta")
    repo.ingredient("spaghetti", extends="long_pasta")
    repo.ingredient("rice")
    repo.ingredient("red_rice", variant_of="rice")
    repo.ingredient("camargue_rice", extends="red_rice")
    assert len(errors(repo)) == 2 and all("one level" in e for e in errors(repo))


def test_a_variant_cannot_be_based_on_an_extender(repo):
    repo.ingredient("pasta")
    repo.ingredient("spaghetti", extends="pasta")
    repo.ingredient("spelt_spaghetti", variant_of="spaghetti")
    assert ["one level" in e for e in errors(repo)] == [True]


def test_extends_and_variant_of_exclude_each_other(repo):
    repo.ingredient("pasta")
    repo.ingredient("spaghetti", extends="pasta", variant_of="pasta")
    assert ["both" in e for e in errors(repo)] == [True]


def test_made_from_and_part_of_need_a_known_other_ingredient(repo):
    repo.ingredient("banana", group="fruit")
    repo.ingredient("dried_banana", group="fruit", made_from={"ingredient": "banana", "process": "dried"})
    repo.ingredient("banana_peel", group="other", part_of="banana")
    assert errors(repo) == []
    repo.ingredient("x", made_from={"ingredient": "nothing", "process": "dried"})
    repo.ingredient("y", part_of="y")
    assert len(errors(repo)) == 2


def test_unavailable_food_has_no_row_and_no_parent(repo):
    repo.ingredient("limeade")
    repo.ingredient("lost", unavailable="no table describes it")
    assert errors(repo) == []
    repo.ingredient("extender", extends="limeade", unavailable="why")
    repo.link("ciqual", "1", "lost", review=review("lost"))
    assert len(errors(repo)) == 2


def test_search_holds_linked_extending_and_unavailable_foods(repo):
    repo.ingredient("pasta")
    repo.ingredient("spaghetti", extends="pasta")
    repo.ingredient("lost", unavailable="no table describes it")
    repo.ingredient("draft")
    repo.ingredient("only_reference")
    repo.link("ciqual", "1", "pasta")
    repo.link("reference", "1", "only_reference")
    assert searchable_ingredients(repo.root) == {"pasta", "spaghetti", "lost"}
