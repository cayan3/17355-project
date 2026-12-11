import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "formulas"))

from eligibility import (  # noqa: E402
    Unsupported, clause, eligible, evaluate, gen_states, has_opaque, pathfalse_as_not_pathtrue, render,
    requirements,
)
from merge import from_json  # noqa: E402

GATES = from_json({
    "Elemental": [{"PathTrue": ["GameState", "Elemental"]}],
    "Legacy": [[]],
})


def state(run=None, game=None):
    base = {"Hero": {"TraitDictionary": {}}, "BannedTraits": {}, "PickedTraits": {}}
    base.update(run or {})
    return {"CurrentRun": base, "GameState": game or {}}


def test_path_true_treats_zero_as_false_but_path_false_treats_zero_as_true():
    t = clause(from_json({"PathTrue": ["GameState", "X"]}))
    f = clause(from_json({"PathFalse": ["GameState", "X"]}))
    zero = state(game={"X": 0})
    assert not evaluate(t, zero) and not evaluate(f, zero)  # neither passes on 0
    assert evaluate(f, state(game={})) and not evaluate(t, state(game={}))
    assert evaluate(t, state(game={"X": 1})) and not evaluate(f, state(game={"X": 1}))


def test_mutant_reading_path_false_as_not_path_true_differs_on_zero():
    f = clause(from_json({"PathFalse": ["GameState", "X"]}))
    assert evaluate(pathfalse_as_not_pathtrue(f), state(game={"X": 0})) != evaluate(f, state(game={"X": 0}))


def test_is_none_and_comparison_on_missing_paths():
    is_none = clause(from_json({"Path": ["CurrentRun", "CurrentRoom", "ChosenRewardType"], "IsNone": ["Devotion"]}))
    assert evaluate(is_none, state())  # nil is none of the listed values
    assert not evaluate(is_none, state({"CurrentRoom": {"ChosenRewardType": "Devotion"}}))
    cmp = clause(from_json({"Path": ["CurrentRun", "Hero", "Elements", "Fire"], "Comparison": ">=", "Value": 2}))
    assert not evaluate(cmp, state())  # missing counts as 0
    assert evaluate(cmp, state({"Hero": {"TraitDictionary": {}, "Elements": {"Fire": 2}}}))


def test_has_none_over_held_traits():
    f = clause(from_json({"Path": ["CurrentRun", "Hero", "TraitDictionary"], "HasNone": ["A", "B"]}))
    assert evaluate(f, state())
    assert not evaluate(f, state({"Hero": {"TraitDictionary": {"B": [{"Name": "B"}]}}}))
    assert render(f) == "(~Has(A) & ~Has(B))"


def test_empty_clause_passes_so_the_legacy_gate_is_vacuous():
    f = eligible("Old", from_json({"IsLegacyTrait": True}), GATES)
    assert evaluate(f, state())


def test_eligible_combines_ban_pick_gate_and_own_requirements():
    trait = from_json({"IsElementalTrait": True, "BlockOfferIfPreviouslyPicked": True,
                       "GameStateRequirements": [{"PathTrue": ["GameState", "Own"]}]})
    f = eligible("B", trait, GATES)
    ok = state(game={"Elemental": True, "Own": True})
    assert evaluate(f, ok)
    assert not evaluate(f, state({"BannedTraits": {"B": True}}, {"Elemental": True, "Own": True}))
    assert not evaluate(f, state({"PickedTraits": {"B": True}}, {"Elemental": True, "Own": True}))
    assert not evaluate(f, state(game={"Own": True}))


def test_picked_only_matters_with_the_block_flag():
    f = eligible("B", from_json({}), GATES)
    assert evaluate(f, state({"PickedTraits": {"B": True}}))


def test_function_calls_are_opaque():
    f = requirements(from_json([{"FunctionName": "SomeCheck", "FunctionArgs": {}}]))
    assert has_opaque(f)


@pytest.mark.parametrize("bad", [
    {"Path": ["CurrentRun", "X"], "CountOf": ["A"], "Comparison": ">=", "Value": 1},
    {"Path": ["CurrentRun", "X"], "HasAll": ["A"]},
    {"SomethingNew": True},
])
def test_unmodelled_clauses_are_refused_not_guessed(bad):
    with pytest.raises(Unsupported):
        clause(from_json(bad))


def test_requirement_level_keys_and_max_amount_are_refused():
    with pytest.raises(Unsupported):
        requirements(from_json({"NamedRequirements": ["X"]}))
    with pytest.raises(Unsupported):
        eligible("B", from_json({"MaxAmount": 1}), GATES)


def test_generated_states_depend_only_on_the_seed():
    formulas = {"B": {"eligible": clause(from_json({"PathTrue": ["GameState", "X"]})), "prereq": None}}
    assert gen_states(formulas, 20, 7) == gen_states(formulas, 20, 7)
    assert gen_states(formulas, 20, 7) != gen_states(formulas, 20, 8)
