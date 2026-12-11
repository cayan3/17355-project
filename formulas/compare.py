"""Check each rule's formula against the game's own verdicts from the oracle.

    lua oracle/run_oracle.lua > evidence/oracle_results.json
    .venv/bin/python formulas/compare.py evidence/oracle_results.json

Writes evidence/formulas.txt (one formula per rule) and prints a summary.
Exits non-zero if any formula disagrees with the game.
"""

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trait_rules import evaluate, render, to_formula  # noqa: E402


def compare(results):
    formulas = {name: to_formula(rule) for name, rule in results["rules"].items()}
    disagreements = []
    for case in results["cases"]:
        ours = evaluate(formulas[case["trait"]], set(case["held"]))
        if ours != case["game"]:
            disagreements.append({**case, "formula": ours})
    return formulas, disagreements


def main(argv):
    path = Path(argv[1] if len(argv) > 1 else "evidence/oracle_results.json")
    results = json.loads(path.read_text())
    formulas, disagreements = compare(results)

    kinds = Counter()
    for rule in results["rules"].values():
        for kind, value in rule.items():
            if value is not None:
                kinds[kind] += 1

    out = Path("evidence/formulas.txt")
    out.write_text("".join(f"{name} := {render(f)}\n" for name, f in sorted(formulas.items())))

    print(f"rules: {len(formulas)}  kinds used: {dict(kinds)}")
    print(f"states checked: {len(results['cases'])}  disagreements: {len(disagreements)}")
    for d in disagreements[:10]:
        print("  DISAGREE", d)
    return 1 if disagreements else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
