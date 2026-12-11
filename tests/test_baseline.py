import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "formulas"))

from baseline import score  # noqa: E402
from eligibility import build, evaluate  # noqa: E402

# A duo-style boon whose only requirement comes from its parent.
DATA = {
    "raw": {
        "TraitData": {
            "SynergyTrait": {"IsDuoBoon": True, "GameStateRequirements": [
                {"Path": ["CurrentRun", "CurrentRoom", "ChosenRewardType"], "IsNone": ["Devotion"]}]},
            "DuoBoon": {"InheritFrom": ["SynergyTrait"]},
            "PlainBoon": {},
        },
        "LootData": {"ZeusUpgrade": {"GodLoot": True, "Traits": ["DuoBoon", "PlainBoon"]}},
    },
    "gate_requirements": {"Elemental": [], "Legacy": [[]]},
    "trait_requirements": {},
}


def state(reward=None):
    room = {"ChosenRewardType": reward} if reward else {}
    return {"CurrentRun": {"Hero": {"TraitDictionary": {}}, "CurrentRoom": room,
                           "BannedTraits": {}, "PickedTraits": {}}, "GameState": {}}


def test_dump_misses_an_inherited_requirement():
    merged, dump = build(DATA), build(DATA, merged=False)
    devotion = state("Devotion")
    assert dump["DuoBoon"]["eligible"] != merged["DuoBoon"]["eligible"]
    assert dump["PlainBoon"]["eligible"] == merged["PlainBoon"]["eligible"]
    assert not evaluate(merged["DuoBoon"]["eligible"], devotion)
    assert evaluate(dump["DuoBoon"]["eligible"], devotion)  # a false offer


def test_score_counts_false_offers_and_false_blocks():
    formulas = build(DATA, merged=False)
    states = [state("Devotion"), state("Boon")]
    # the game blocks DuoBoon in the Devotion room and allows it elsewhere
    verdicts = {"DuoBoon": "01", "PlainBoon": "11"}
    per_boon = score(formulas, states, verdicts, ["DuoBoon", "PlainBoon"])
    assert per_boon["DuoBoon"] == {"checks": 2, "disagree": 1, "false_offer": 1, "false_block": 0}
    assert per_boon["PlainBoon"]["disagree"] == 0


def test_score_refuses_game_errors_instead_of_counting_them():
    formulas = build(DATA)
    with pytest.raises(ValueError):
        score(formulas, [state()], {"DuoBoon": "E", "PlainBoon": "1"}, ["DuoBoon"])
