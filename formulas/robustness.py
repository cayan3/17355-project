"""Repeat the eligibility check and the baseline on several sets of states.

Each seed gets its own 1,500 generated states; the game's oracle runs on
them and both the analysis and the dump baseline are scored. Runs happen in
a temporary directory so evidence/ keeps the default-seed results.

    .venv/bin/python formulas/robustness.py [seed ...]

Needs evidence/game_data.json (lua oracle/dump_data.lua). Writes
evidence/seed_robustness.json. Exits non-zero if the analysis disagrees with
the game for any seed.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SEEDS = [17355, 1, 2, 3, 4]


def run_seed(seed, game_data, scripts=None):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "evidence").mkdir()
        shutil.copy(game_data, tmp / "evidence/game_data.json")
        env = {**os.environ, "ELIG_SEED": str(seed)}
        py = sys.executable

        def run(*cmd, stdout=subprocess.DEVNULL):
            subprocess.run(cmd, cwd=tmp, env=env, stdout=stdout, stderr=subprocess.DEVNULL)

        run(py, str(ROOT / "formulas/eligibility.py"), "states")
        oracle = ["lua", str(ROOT / "oracle/eligibility_oracle.lua"), "evidence/eligibility_states.lua"]
        with open(tmp / "evidence/eligibility_results.json", "w") as out:
            run(*(oracle + ([str(scripts)] if scripts else [])), stdout=out)
        run(py, str(ROOT / "formulas/eligibility.py"), "compare")
        run(py, str(ROOT / "formulas/baseline.py"))
        elig = json.loads((tmp / "evidence/eligibility_summary.json").read_text())
        base = json.loads((tmp / "evidence/baseline_summary.json").read_text())
    return {
        "seed": seed,
        "states": elig["states"],
        "checks": elig["checks"],
        "disagreements": elig["disagreements"],
        "formulas_seen_both_outcomes": elig["formulas_seen_both_outcomes"],
        "formulas_checked": elig["formulas_checked"],
        "mutant_pathfalse_disagreements": elig["mutant_pathfalse_as_not_pathtrue_disagreements"],
        "dump_boons_wrong": base["dump"]["boons_with_disagreements"],
        "dump_checks_wrong": base["dump"]["disagree"],
        "dump_checks": base["dump"]["checks"],
        "dump_false_blocks": base["dump"]["false_block"],
    }


def main(argv):
    seeds = [int(a) for a in argv[1:]] or DEFAULT_SEEDS
    game_data = Path("evidence/game_data.json").resolve()
    rows = [run_seed(s, game_data) for s in seeds]
    Path("evidence/seed_robustness.json").write_text(json.dumps(rows, indent=1))
    for r in rows:
        print(f"seed {r['seed']:>5}: {r['checks']} checks, {r['disagreements']} disagreements, "
              f"{r['formulas_seen_both_outcomes']}/{r['formulas_checked']} formulas seen both ways, "
              f"mutant {r['mutant_pathfalse_disagreements']}; dump wrong on {r['dump_boons_wrong']} boons "
              f"({100 * r['dump_checks_wrong'] / r['dump_checks']:.1f}% of checks)")
    return 1 if any(r["disagreements"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
