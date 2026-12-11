import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "formulas"))

from merge import diff_entries, from_json, is_stub_artifact, merge_store, offered_god_boons  # noqa: E402


def merged(store):
    return merge_store(from_json(store))


def test_child_inherits_missing_keys_and_wins_conflicts():
    out, _ = merged({"Base": {"A": 1, "B": 2}, "Child": {"InheritFrom": ["Base"], "B": 3}})
    assert out["Child"]["A"] == 1 and out["Child"]["B"] == 3


def test_earlier_parent_wins_and_grandparents_resolve_first():
    out, _ = merged({
        "Root": {"X": "root"},
        "P1": {"InheritFrom": ["Root"]},
        "P2": {"X": "p2", "Y": "p2"},
        "Child": {"InheritFrom": ["P1", "P2"]},
    })
    assert out["Child"]["X"] == "root"  # via P1, listed first
    assert out["Child"]["Y"] == "p2"


def test_nil_sentinel_erases_and_blocks_later_parents():
    out, _ = merged({
        "P1": {"Req": [{"PathTrue": ["A"]}]},
        "P2": {"Req": [{"PathTrue": ["B"]}]},
        "Child": {"InheritFrom": ["P1", "P2"], "Req": "nil"},
    })
    assert "Req" not in out["Child"]
    assert out["Child"]["NilValues"] == {"Req": True}


def test_append_puts_parent_first_and_prepend_puts_child_first():
    out, _ = merged({
        "Base": {"L": ["p"]},
        "App": {"InheritFrom": ["Base"], "L": {"#1": "c", "Append": True}},
        "Pre": {"InheritFrom": ["Base"], "L": {"#1": "c", "Prepend": True}},
    })
    assert [out["App"]["L"][i] for i in (1, 2)] == ["p", "c"]
    assert [out["Pre"]["L"][i] for i in (1, 2)] == ["c", "p"]


def test_debug_only_is_not_inherited():
    out, _ = merged({"Base": {"DebugOnly": True, "A": 1}, "Child": {"InheritFrom": ["Base"]}})
    assert "DebugOnly" not in out["Child"] and out["Child"]["A"] == 1


def test_missing_parent_is_reported():
    out, missing = merged({"Child": {"InheritFrom": ["Nowhere"], "A": 1}})
    assert missing == ["Nowhere"] and out["Child"]["A"] == 1


def test_offered_god_boons_skips_debug_and_empty_tables_and_dedupes():
    loot = from_json({
        "BaseLoot": {"GodLoot": True},
        "ZeusUpgrade": {"GodLoot": True, "WeaponUpgrades": ["ZeusWeaponBoon"], "Traits": ["Duo"]},
        "HeraUpgrade": {"GodLoot": True, "Traits": ["Duo"], "PriorityUpgrades": ["HeraWeaponBoon"]},
        "DebugUpgrade": {"GodLoot": True, "DebugOnly": True, "Traits": ["Secret"]},
        "Chaos": {"Traits": ["ChaosBlessing"]},
    })
    assert offered_god_boons(loot) == ["Duo", "HeraWeaponBoon", "ZeusWeaponBoon"]


def test_diff_finds_changed_and_missing_fields():
    fields, diffs = diff_entries({"A": 1, "B": {1: "x"}}, {"A": 2, "B": {1: "x"}, "C": True})
    assert fields == 3
    assert [d["field"] for d in diffs] == ["A", "C"]


def test_only_copied_engine_placeholders_count_as_stub_artifacts():
    assert is_stub_artifact({"mine": "$proxy", "game": "{}"})
    assert not is_stub_artifact({"mine": "$proxy", "game": 3})
