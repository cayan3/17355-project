import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "formulas"))

import eligibility  # noqa: E402
import lint  # noqa: E402
from merge import from_json  # noqa: E402
from trait_rules import to_formula  # noqa: E402

GATES = from_json({"Legacy": [[]], "Elemental": [{"PathTrue": ["GameState", "Elemental"]}]})


def eligible(name, trait):
    return eligibility.eligible(name, from_json(trait), GATES)


# --- vacuous gates ----------------------------------------------------------------

def test_empty_gate_is_vacuous_for_the_boons_that_carry_it():
    traits = from_json({"Old": {"IsLegacyTrait": True}, "New": {}})
    found = lint.check_vacuous(traits, ["New", "Old"], GATES)
    assert [(f["subject"], f["boons"]) for f in found] == [("LegacyGameStateRequirements", ["Old"])]


def test_gate_with_a_real_clause_is_not_vacuous():
    traits = from_json({"E": {"IsElementalTrait": True}})
    assert not any(f["subject"].startswith("Elemental") for f in lint.check_vacuous(traits, ["E"], GATES))


def test_empty_clause_in_a_boons_own_requirements_is_flagged():
    traits = from_json({"B": {"GameStateRequirements": [{"PathTrue": ["X"]}, []]}})
    found = [f for f in lint.check_vacuous(traits, ["B"], GATES) if f["subject"] == "B"]
    assert found and "[2]" in found[0]["detail"]


# --- rule kinds, duplicates, self-reference, labels --------------------------------

def test_unused_rule_kind_is_reported_and_used_ones_are_not():
    rules = {"A": {"OneOf": ["x"]}, "B": {"OneFromEachSet": [["x"], ["y"]]}}
    assert [f["subject"] for f in lint.check_dead_kinds(rules)] == ["TwoOf"]
    rules["C"] = {"TwoOf": ["x", "y"]}
    assert lint.check_dead_kinds(rules) == []


def test_duplicates_within_one_list_only():
    rules = {"A": {"OneOf": ["x", "x"]}, "B": {"OneFromEachSet": [["x"], ["x"]]}}
    assert [f["subject"] for f in lint.check_duplicates(rules)] == ["A"]


def test_self_reference():
    rules = {"A": {"OneOf": ["A", "b"]}, "B": {"OneOf": ["A"]}}
    assert [f["subject"] for f in lint.check_self_reference(rules)] == ["A"]


def test_two_of_label_needs_exactly_three_equal_sets():
    rules = {
        "Equal3": {"OneFromEachSet": [["a", "b"], ["c", "d"], ["e", "f"]]},
        "Unequal3": {"OneFromEachSet": [["a"], ["c", "d"], ["e", "f"]]},
        "Equal2": {"OneFromEachSet": [["a", "b"], ["c", "d"]]},
    }
    assert [f["subject"] for f in lint.check_label_mismatch(rules)] == ["Equal3"]


# --- references -----------------------------------------------------------------------

def test_dangling_and_elsewhere_references():
    rules = {"Boon": {"OneOf": ["Ghost", "HermesThing", "Other"]}}
    traits = from_json({"Boon": {"GameStateRequirements": [
        {"Path": ["CurrentRun", "Hero", "TraitDictionary"], "HasNone": ["Phantom"]}]}, "Other": {}})
    undefined, elsewhere = lint.check_dangling(
        rules, traits, {"Boon", "Other"}, ["Boon", "HermesThing", "Other"],
        {"HermesUpgrade": {"Traits": ["HermesThing"]}})
    assert sorted(u["name"] for u in undefined) == ["Ghost", "Phantom"]
    assert [(e["subject"], e["loot_tables"]) for e in elsewhere] == [("HermesThing", ["HermesUpgrade.Traits"])]


def test_unmeetable_group_only_when_every_name_is_dead():
    rules = {"B": {"OneFromEachSet": [["Undefined"], ["Defined", "Undefined"]]}}
    found = lint.check_unmeetable_groups(rules, {"B"}, [], ["Defined"])
    assert [f["detail"].split(":")[0] for f in found] == ["OneFromEachSet[1]"]


# --- aliasing --------------------------------------------------------------------------

def test_shared_list_tables_are_grouped():
    ids = {"A": {"OneOf": "L1"}, "B": {"OneOf": "L1"}, "C": {"OneFromEachSet": "L2", "Sets": ["L1", "L3"]}}
    shared, one_of = lint.check_aliased(ids)
    assert shared == [["A.OneOf", "B.OneOf", "C.OneFromEachSet[1]"]]
    assert one_of == ["A", "B"]
    assert lint.check_aliased({"A": {"OneOf": "L1"}}) == ([], [])


# --- satisfiability --------------------------------------------------------------------

def test_satisfiable_finds_a_witness_at_a_boundary():
    f = eligible("B", {"GameStateRequirements": [
        {"Path": ["CurrentRun", "Hero", "Elements", "Fire"], "Comparison": ">=", "Value": 2}]})
    w = lint.satisfiable("B", f, to_formula({"OneOf": ["X"]}))
    assert w["held"] == ["X"] and w["paths"]["CurrentRun.Hero.Elements.Fire"] in (2, 3)


def test_prerequisite_forbidden_by_the_boons_own_condition_is_unsatisfiable():
    f = eligible("B", {"GameStateRequirements": [
        {"Path": ["CurrentRun", "Hero", "TraitDictionary"], "HasNone": ["X"]}]})
    assert lint.satisfiable("B", f, to_formula({"OneOf": ["X"]})) is None


def test_requiring_the_boon_itself_is_unsatisfiable():
    assert lint.satisfiable("B", eligible("B", {}), to_formula({"OneOf": ["B"]})) is None


def test_path_true_and_path_false_on_one_path_conflict():
    f = eligible("B", {"GameStateRequirements": [{"PathTrue": ["GameState", "X"]},
                                                 {"PathFalse": ["GameState", "X"]}]})
    assert lint.satisfiable("B", f, None) is None


# --- zero trap -------------------------------------------------------------------------

def test_zero_trap_lists_uses_and_flags_paths_used_both_ways():
    traits = from_json({"A": {"GameStateRequirements": [{"PathTrue": ["G", "X"]}]},
                        "B": {"GameStateRequirements": [{"PathFalse": ["G", "X"]}, {"PathFalse": ["G", "Y"]}]}})
    rows = {r["path"]: r for r in lint.check_zero_trap(traits, ["A", "B"], from_json({"Legacy": [[]]}))}
    assert rows["G.X"]["both"] and rows["G.X"]["PathTrue"] == ["A"]
    assert not rows["G.Y"]["both"]


# --- citing lines ----------------------------------------------------------------------

def test_trait_definition_is_found_in_the_per_god_file_not_the_rule_table(tmp_path):
    (tmp_path / "TraitData.lua").write_text("TraitRequirements =\n{\n\tLucky =\n\t{\n\t},\n}\n")
    (tmp_path / "TraitData_Hermes.lua").write_text("X = {\n\tLucky =\n\t{\n")
    lines = lint.Lines(tmp_path)
    assert lines.trait_def("Lucky") == "TraitData_Hermes.lua:2"
    assert lines.rule_def("Lucky") == "TraitData.lua:3"
    assert lint.Lines(tmp_path / "missing").trait_def("Lucky") is None


def test_witness_state_holds_the_traits_and_sets_the_paths():
    w = {"held": ["X"], "paths": {"GameState.Flags.Seen": True, "CurrentRun.CurrentRoom.ChosenRewardType": None}}
    st = lint.witness_state(w)
    assert st["CurrentRun"]["Hero"]["TraitDictionary"] == {"X": [{"Name": "X"}]}
    assert st["GameState"] == {"Flags": {"Seen": True}}
    assert st["CurrentRun"]["CurrentRoom"] == {}  # None means the path stays absent


# --- against the installed game --------------------------------------------------------

SCRIPTS = lint.DEFAULT_SCRIPTS


@pytest.mark.skipif(not (SCRIPTS / "RunLogic.lua").exists() or shutil.which("lua") is None,
                    reason="needs a Hades II install and a Lua interpreter")
def test_lint_on_the_game(tmp_path):
    (tmp_path / "evidence").mkdir()
    with open(tmp_path / "evidence/game_data.json", "w") as out:
        subprocess.run(["lua", str(ROOT / "oracle/dump_data.lua"), str(SCRIPTS)], stdout=out, check=True)
    subprocess.run([sys.executable, str(ROOT / "formulas/lint.py"), str(SCRIPTS)], cwd=tmp_path,
                   check=True, capture_output=True)
    checks = json.loads((tmp_path / "evidence/lint.json").read_text())["checks"]
    counts = {k: len(v["findings"]) for k, v in checks.items()}
    assert counts["undefined"] == 0 and counts["unsatisfiable"] == 0
    assert [f["subject"] for f in checks["dead_kind"]["findings"]] == ["TwoOf"]
    legacy = checks["vacuous"]["findings"][0]
    assert legacy["subject"] == "LegacyGameStateRequirements" and len(legacy["boons"]) == 8
    assert [f["subject"] for f in checks["label_mismatch"]["findings"]] == ["InstantRootKill", "WeaponUpgradeBoon"]
    assert [f["subject"] for f in checks["self_reference"]["findings"]] == ["ChaosLastStandBlessing"]
    assert all(f.get("hand_check") for k in ("vacuous", "dead_kind", "self_reference", "label_mismatch")
               for f in checks[k]["findings"])
    replay = checks["unsatisfiable"]["game_replay"]
    assert replay["confirmed"] == replay["replayed"] == 160 and replay["refuted"] == []

    # The replay can fail: ban the boon, or drop the traits its rule needs, and the
    # game's own functions must refuse it.
    b, w = next((b, w) for b, w in checks["unsatisfiable"]["witnesses"].items()
                if w["rule"] and w["held"] and b not in replay["skipped_opaque"])
    banned = {**w, "paths": {**w["paths"], f"CurrentRun.BannedTraits.{b}": True}}
    unmet = {**w, "held": []}
    for broken in (banned, unmet):
        report = {"checks": {"unsatisfiable": {"opaque_assumed_true": [], "witnesses": {b: broken}}}}
        assert lint.replay_witnesses(report, SCRIPTS)["refuted"] == [b]
