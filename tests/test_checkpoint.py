import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "formulas"))
sys.path.insert(0, str(ROOT / "parse"))

from trait_rules import evaluate, render, to_formula  # noqa: E402
import parse_all  # noqa: E402
import compare  # noqa: E402

SCRIPTS = parse_all.DEFAULT_SCRIPTS


# --- formulas -------------------------------------------------------------

def test_one_of_needs_any_listed_trait():
    f = to_formula({"OneOf": ["A", "B"]})
    assert render(f) == "(A | B)"
    assert evaluate(f, {"B"}) and not evaluate(f, set())


def test_one_from_each_set_needs_every_set():
    f = to_formula({"OneFromEachSet": [["A", "B"], ["C"]]})
    assert evaluate(f, {"B", "C"})
    assert not evaluate(f, {"A", "B"})


def test_two_of_needs_two():
    f = to_formula({"TwoOf": ["A", "B", "C"]})
    assert not evaluate(f, {"A"}) and evaluate(f, {"A", "C"})


def test_empty_lists_keep_the_games_meaning():
    # an empty OneOf can never be met; an empty OneFromEachSet always is
    assert not evaluate(to_formula({"OneOf": []}), {"A"})
    assert evaluate(to_formula({"OneFromEachSet": []}), set())


def test_unknown_node_is_an_error():
    with pytest.raises(ValueError):
        evaluate(("xor", []), set())


# --- parse harness --------------------------------------------------------

def test_parse_harness_reports_ok_and_errors(tmp_path):
    (tmp_path / "GoodLogic.lua").write_text("goto a\n::a::\nfor i = 1, 2 do i = i + 1 end\n")
    (tmp_path / "BadLogic.lua").write_text("function f(\n local = 1\nend\n")
    out = tmp_path / "out.json"
    parse_all.main(["--scripts", str(tmp_path), "--glob", "*Logic.lua", "--out", str(out)])
    status = {r["file"]: r["status"] for r in json.loads(out.read_text())["results"]}
    assert status == {"GoodLogic.lua": "ok", "BadLogic.lua": "error"}


# --- oracle against the installed game (local only) ------------------------

needs_game = pytest.mark.skipif(
    not (SCRIPTS / "RunLogic.lua").exists() or shutil.which("lua") is None,
    reason="needs a Hades II install and a Lua interpreter",
)


@needs_game
def test_formulas_match_the_games_own_check():
    proc = subprocess.run(
        ["lua", str(ROOT / "oracle/run_oracle.lua"), str(SCRIPTS)],
        capture_output=True, text=True, check=True,
    )
    results = json.loads(proc.stdout)
    assert results["functions"]["HasTraitRequirements"] == "@RunLogic.lua"
    assert results["errors"] == [] and results["unresolved_rules"] == []
    assert len(results["rules"]) == 79  # 78 shipped + 1 synthetic TwoOf
    _, disagreements = compare.compare(results)
    assert disagreements == []


@needs_game
def test_merge_and_eligibility_pipeline_matches_the_game(tmp_path):
    """dump -> my merge vs the game's -> formulas vs IsTraitEligible / HasTraitRequirements."""
    (tmp_path / "evidence").mkdir()
    py = sys.executable

    def run(*cmd, stdout=None):
        return subprocess.run(cmd, cwd=tmp_path, stdout=stdout, capture_output=stdout is None,
                              text=True, check=True)

    with open(tmp_path / "evidence/game_data.json", "w") as out:
        run("lua", str(ROOT / "oracle/dump_data.lua"), str(SCRIPTS), stdout=out)
    run(py, str(ROOT / "formulas/merge.py"))
    counts = json.loads((tmp_path / "evidence/counts.json").read_text())
    assert counts["offered_god_boons"] == 163 and counts["trait_requirement_rules"] == 78
    assert counts["with_game_state_requirements"] == {"raw_dump": 22, "after_merge": 54, "only_after_merge": 32}
    report = json.loads((tmp_path / "evidence/merge_report.json").read_text())
    assert report["differences"] == [] and report["total_fields"] > 40000

    run(py, str(ROOT / "formulas/eligibility.py"), "states")
    with open(tmp_path / "evidence/eligibility_results.json", "w") as out:
        run("lua", str(ROOT / "oracle/eligibility_oracle.lua"), "evidence/eligibility_states.lua",
            str(SCRIPTS), stdout=out)
    run(py, str(ROOT / "formulas/eligibility.py"), "compare")
    summary = json.loads((tmp_path / "evidence/eligibility_summary.json").read_text())
    assert summary["disagreements"] == 0
    assert summary["formulas_seen_both_outcomes"] == summary["formulas_checked"] == 233
    assert summary["mutant_pathfalse_as_not_pathtrue_disagreements"] > 0

    run(py, str(ROOT / "formulas/baseline.py"))
    baseline = json.loads((tmp_path / "evidence/baseline_summary.json").read_text())
    assert baseline["analysis"]["disagree"] == 0
    assert baseline["dump"]["boons_with_disagreements"] == 41
    assert baseline["dump"]["false_block"] == 0  # a dump only ever misses requirements


@needs_game
def test_results_hold_on_other_seeds(tmp_path):
    (tmp_path / "evidence").mkdir()
    with open(tmp_path / "evidence/game_data.json", "w") as out:
        subprocess.run(["lua", str(ROOT / "oracle/dump_data.lua"), str(SCRIPTS)],
                       stdout=out, check=True, text=True)
    subprocess.run([sys.executable, str(ROOT / "formulas/robustness.py"), "5", "6"],
                   cwd=tmp_path, check=True, capture_output=True, text=True)
    rows = json.loads((tmp_path / "evidence/seed_robustness.json").read_text())
    assert [r["seed"] for r in rows] == [5, 6]
    for r in rows:
        assert r["disagreements"] == 0 and r["dump_boons_wrong"] == 41 and r["dump_false_blocks"] == 0
