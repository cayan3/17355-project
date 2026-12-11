"""Baseline: eligibility formulas built from a plain dump of the data files.

A dump reads each boon entry as written, without the inheritance merge. Its
formulas use the same translation and the same interpreter semantics as the
analysis, so any difference comes from the merge alone. Both are scored on
the same generated states against the same verdicts from the game's own
IsTraitEligible (evidence/eligibility_results.json).

    .venv/bin/python formulas/baseline.py

Prerequisite rules are left out: TraitRequirements is a literal table, so a
dump and the analysis read it the same way.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eligibility import N_STATES, SEED, build, evaluate, gen_states, has_opaque, render  # noqa: E402


def score(formulas, states, verdicts, boons):
    """Per-boon agreement of each boon's Eligible formula with the game's verdicts."""
    out = {}
    for b in boons:
        f = formulas[b]["eligible"]
        row = {"checks": 0, "disagree": 0, "false_offer": 0, "false_block": 0}
        for i, state in enumerate(states):
            game = verdicts[b][i]
            if game not in "01":
                raise ValueError(f"game errored on {b} in state {i}")
            ours = evaluate(f, state)
            row["checks"] += 1
            if ours != (game == "1"):
                row["disagree"] += 1
                row["false_offer" if ours else "false_block"] += 1
        out[b] = row
    return out


def totals(per_boon):
    t = {k: sum(r[k] for r in per_boon.values()) for k in ("checks", "disagree", "false_offer", "false_block")}
    t["boons_with_disagreements"] = sum(1 for r in per_boon.values() if r["disagree"])
    t["boons"] = len(per_boon)
    return t


def main(argv):
    data = json.loads(Path("evidence/game_data.json").read_text())
    results = json.loads(Path("evidence/eligibility_results.json").read_text())
    analysis = build(data)
    dump = build(data, merged=False)
    states = gen_states(analysis, N_STATES, SEED)  # the states the oracle ran on
    boons = sorted(b for b in analysis
                   if not has_opaque(analysis[b]["eligible"]) and not has_opaque(dump[b]["eligible"]))

    per = {"analysis": score(analysis, states, results["eligible"], boons),
           "dump": score(dump, states, results["eligible"], boons)}
    summary = {name: totals(p) for name, p in per.items()}
    summary["differing_formulas"] = sum(
        render(analysis[b]["eligible"]) != render(dump[b]["eligible"]) for b in boons)
    summary["worst_dump_boons"] = [
        {"boon": b, **per["dump"][b], "dump": render(dump[b]["eligible"]),
         "analysis": render(analysis[b]["eligible"])}
        for b in sorted(boons, key=lambda b: -per["dump"][b]["disagree"])[:5]]
    Path("evidence/baseline_summary.json").write_text(json.dumps(summary, indent=1))

    for name in ("analysis", "dump"):
        t = summary[name]
        print(f"{name:8}: {t['disagree']:>6} of {t['checks']} checks wrong "
              f"({100 * t['disagree'] / t['checks']:.1f}%), {t['boons_with_disagreements']} of "
              f"{t['boons']} boons; false offers {t['false_offer']}, false blocks {t['false_block']}")
    print(f"formulas that differ: {summary['differing_formulas']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
