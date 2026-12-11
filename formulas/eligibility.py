"""Eligibility formulas for every offered god boon; checked against the game.

For each boon, we write two formulas from the merged data (formulas/merge.py):

  Eligible(b)  what IsTraitEligible (RunLogic.lua ~99-131) decides: not banned,
               not previously picked when BlockOfferIfPreviouslyPicked, the
               elemental and legacy gates, and the boon's own
               GameStateRequirements, read with IsGameStateEligible's meaning
               (RequirementsLogic.lua ~9-680).
  Prereq(b)    the TraitRequirements rule (formulas/trait_rules.py).

GetEligibleUpgrades (UpgradeChoiceLogic.lua ~899-935) offers a listed boon only
if the hero doesn't already hold it and IsTraitEligible passes; the rule is
checked separately on the same path, so the offer condition is
Offer(b) = not Has(b) and Eligible(b) and Prereq(b).

    .venv/bin/python formulas/eligibility.py states   # write generated states
    lua oracle/eligibility_oracle.lua evidence/eligibility_states.lua > evidence/eligibility_results.json
    .venv/bin/python formulas/eligibility.py compare  # formulas vs the game
"""

import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from merge import from_json, ipairs, is_table, merge_store, offered_god_boons, seq, truthy  # noqa: E402
from trait_rules import evaluate as rule_evaluate  # noqa: E402
from trait_rules import render as render_rule  # noqa: E402
from trait_rules import to_formula as rule_formula  # noqa: E402

TRAIT_DICT = ("CurrentRun", "Hero", "TraitDictionary")
N_STATES = 1500
SEED = int(os.environ.get("ELIG_SEED", "17355"))  # formulas/robustness.py varies it


class Unsupported(Exception):
    pass


# --- translation ---------------------------------------------------------------

def clause(r):
    """One requirement table, in the order IsGameStateEligible tests its keys."""
    if not r:
        return ("true",)  # no recognised key: the interpreter lets it pass
    if r.get("FunctionName") is not None:
        return ("opaque", r["FunctionName"])
    if r.get("PathFalse") is not None:
        return ("pathfalse", tuple(seq(r["PathFalse"])))
    if r.get("PathTrue") is not None:
        return ("pathtrue", tuple(seq(r["PathTrue"])))
    if r.get("Path") is not None:
        path = tuple(seq(r["Path"]))
        for k in ("PathFromSource", "PathFromArgs", "UseLength", "Modulo", "CountOf", "ValuePath"):
            if k in r:
                raise Unsupported(f"{k} on {path}")
        if r.get("HasNone") is not None:
            return ("hasnone", path, tuple(seq(r["HasNone"])))
        if r.get("IsNone") is not None:
            return ("isnone", path, tuple(seq(r["IsNone"])))
        if r.get("Comparison") is not None:
            return ("cmp", path, r["Comparison"], r.get("Value"))
        raise Unsupported(f"Path clause with keys {sorted(map(str, r))}")
    raise Unsupported(f"clause with keys {sorted(map(str, r))}")


def requirements(reqs):
    if not is_table(reqs) or not reqs:
        return ("true",)
    extra = [k for k in reqs if not isinstance(k, int)]
    if extra:
        raise Unsupported(f"requirement-level keys {extra}")
    return ("and", [clause(r) for r in ipairs(reqs)])


def eligible(name, trait, gates):
    if trait.get("MaxAmount") is not None:
        raise Unsupported("MaxAmount")
    parts = [("not", ("banned", name))]
    if truthy(trait.get("BlockOfferIfPreviouslyPicked")):
        parts.append(("not", ("picked", name)))
    if truthy(trait.get("IsLegacyTrait")):
        parts.append(requirements(gates["Legacy"]))
    if truthy(trait.get("IsElementalTrait")):
        parts.append(requirements(gates["Elemental"]))
    if trait.get("GameStateRequirements") is not None:
        parts.append(requirements(trait["GameStateRequirements"]))
    return ("and", parts)


def has_opaque(f):
    if f[0] == "opaque":
        return True
    if f[0] in ("and", "or"):
        return any(has_opaque(g) for g in f[1])
    if f[0] == "not":
        return has_opaque(f[1])
    return False


# --- evaluation (Lua semantics on a nested-dict state) -----------------------

def lua_eq(a, b):
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    if num(a) and num(b):
        return a == b
    return type(a) is type(b) and a == b


def walk(state, path):
    """Path / PathFalse walk: stop at the first nil."""
    v = state
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
        if v is None:
            return None
    return v


def evaluate(f, state):
    tag = f[0]
    if tag == "true":
        return True
    if tag == "and":
        return all(evaluate(g, state) for g in f[1])
    if tag == "or":
        return any(evaluate(g, state) for g in f[1])
    if tag == "not":
        return not evaluate(f[1], state)
    if tag == "banned":
        return truthy(state["CurrentRun"].get("BannedTraits", {}).get(f[1]))
    if tag == "picked":
        return truthy(state["CurrentRun"].get("PickedTraits", {}).get(f[1]))
    if tag == "pathtrue":
        # every step must be truthy and non-zero (RequirementsLogic.lua ~170)
        v = state
        for k in f[1]:
            v = v.get(k) if isinstance(v, dict) else None
            if not truthy(v) or lua_eq(v, 0):
                return False
        return True
    if tag == "pathfalse":
        # passes when the value is nil or false; 0 is truthy in Lua, so it fails
        return not truthy(walk(state, f[1]))
    if tag == "hasnone":
        v = walk(state, f[1])
        return v is None or not any(truthy(v.get(k)) for k in f[2])
    if tag == "isnone":
        v = walk(state, f[1])
        return not any(lua_eq(v, x) for x in f[2])
    if tag == "cmp":
        _, path, op, value = f
        v = walk(state, path)
        if v is None:
            v = 0
        return {"==": v == value, "=": v == value, "~=": v != value, "!=": v != value,
                ">=": v >= value, ">": v > value, "<=": v <= value, "<": v < value}[op]
    raise ValueError(f"cannot evaluate {tag!r}")


# --- rendering -----------------------------------------------------------------

def path_str(path):
    if tuple(path[:3]) == TRAIT_DICT and len(path) == 4:
        return f"Has({path[3]})"
    return ".".join(map(str, path))


def render(f):
    tag = f[0]
    if tag == "true":
        return "true"
    if tag in ("and", "or"):
        parts = [render(g) for g in f[1] if g != ("true",)]
        if not parts:
            return "true"
        if len(parts) == 1:
            return parts[0]
        return "(" + (" & " if tag == "and" else " | ").join(parts) + ")"
    if tag == "not":
        return "~" + render(f[1])
    if tag in ("banned", "picked"):
        return f"{tag.capitalize()}({f[1]})"
    if tag == "pathtrue":
        return f"PathTrue({path_str(f[1])})"
    if tag == "pathfalse":
        return f"PathFalse({path_str(f[1])})"
    if tag == "hasnone":
        if tuple(f[1]) == TRAIT_DICT:
            return "(" + " & ".join(f"~Has({t})" for t in f[2]) + ")"
        return f"{path_str(f[1])} has none of {{{', '.join(f[2])}}}"
    if tag == "isnone":
        return f"{path_str(f[1])} not in {{{', '.join(map(str, f[2]))}}}"
    if tag == "cmp":
        return f"{path_str(f[1])} {f[2]} {f[3]}"
    if tag == "opaque":
        return f"Opaque({f[1]})"
    raise ValueError(tag)


# --- build everything ------------------------------------------------------------

def build(data, merged=True):
    """Formulas for every offered boon; merged=False reads entries as a dump would."""
    if merged:
        traits, _ = merge_store(from_json(data["raw"]["TraitData"]))
    else:
        traits = from_json(data["raw"]["TraitData"])
    loot, _ = merge_store(from_json(data["raw"]["LootData"]))
    gates = {k: from_json(v) for k, v in data["gate_requirements"].items()}
    boons = offered_god_boons(loot)
    out = {}
    for b in boons:
        rule = data["trait_requirements"].get(b)
        out[b] = {
            "eligible": eligible(b, traits[b], gates),
            "prereq": rule_formula(rule) if rule else None,
        }
    return out


# --- generated states ------------------------------------------------------------

def atoms(f, acc):
    tag = f[0]
    if tag in ("and", "or"):
        for g in f[1]:
            atoms(g, acc)
    elif tag == "not":
        atoms(f[1], acc)
    elif tag in ("pathtrue", "pathfalse", "hasnone", "isnone", "cmp"):
        acc.append(f)


def set_path(state, path, value):
    v = state
    for k in path[:-1]:
        nxt = v.get(k)
        if nxt is None:
            nxt = v[k] = {}
        if not isinstance(nxt, dict):
            return
        v = nxt
    if not isinstance(v.get(path[-1]), dict):
        v[path[-1]] = value


def gen_states(formulas, n, seed):
    rng = random.Random(seed)
    boons = sorted(formulas)
    found = []
    for b in boons:
        atoms(formulas[b]["eligible"], found)
    rule_traits = sorted({t for b in boons if formulas[b]["prereq"]
                          for t in rule_vars(formulas[b]["prereq"])})
    states = []
    for _ in range(n):
        held = {b for b in boons if rng.random() < 0.05} | {t for t in rule_traits if rng.random() < 0.15}
        run = {"Hero": {"TraitDictionary": {}, "Traits": {}}, "CurrentRoom": {},
               "BannedTraits": {b: True for b in boons if rng.random() < 0.05},
               "PickedTraits": {b: True for b in boons if rng.random() < 0.10}}
        state = {"CurrentRun": run, "GameState": {}}
        for a in found:
            tag, path = a[0], a[1]
            if tuple(path[:3]) == TRAIT_DICT:
                if tag == "hasnone":
                    held |= {t for t in a[2] if rng.random() < 0.2}
                elif len(path) == 4 and rng.random() < 0.5:
                    held.add(path[3])
                continue
            if tag in ("pathtrue", "pathfalse"):
                value = rng.choice([True, False, None, 0, 1])
            elif tag == "isnone":
                # a listed value, an unlisted one ("Boon", weighted x2) or nil
                value = rng.choice(list(a[2]) + ["Boon", "Boon", None])
            elif tag == "cmp":
                value = rng.choice([a[3] - 1, a[3], a[3] + 1, None])
            elif tag == "hasnone":
                for k in a[2]:
                    if rng.random() < 0.2:
                        set_path(state, path + (k,), True)
                continue
            if value is not None:
                set_path(state, path, value)
        for t in held:
            run["Hero"]["TraitDictionary"][t] = [{"Name": t}]
        states.append(state)
    return states


def rule_vars(f):
    """Trait names a prerequisite formula mentions."""
    if f[0] == "var":
        return {f[1]}
    if f[0] == "atleast":
        return set().union(*(rule_vars(g) for g in f[2]))
    return set().union(*(rule_vars(g) for g in f[1]))


def to_lua(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)  # a JSON string literal is a valid Lua string here
    if isinstance(v, list):
        return "{" + ",".join(to_lua(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ",".join(f"[{to_lua(k)}]={to_lua(x)}" for k, x in v.items()) + "}"
    raise TypeError(type(v))


# --- compare -----------------------------------------------------------------------

def compare(formulas, states, results, mutate=None):
    checked, disagreements, coverage = 0, [], {}
    for b, fs in sorted(formulas.items()):
        for kind, oracle in (("eligible", results["eligible"]), ("prereq", results["prereq"])):
            f = fs[kind]
            if f is None or b not in oracle:
                continue
            if kind == "eligible" and has_opaque(f):
                continue
            if mutate:
                f = mutate(f)
            verdicts = oracle[b]
            seen = set()
            for i, state in enumerate(states):
                game = verdicts[i]
                if game == "E":
                    disagreements.append({"boon": b, "kind": kind, "state": i, "game": "error"})
                    continue
                held = set(state["CurrentRun"]["Hero"]["TraitDictionary"])
                ours = evaluate(f, state) if kind == "eligible" else rule_evaluate(f, held)
                seen.add(ours)
                checked += 1
                if ours != (game == "1"):
                    disagreements.append({"boon": b, "kind": kind, "state": i,
                                          "game": game == "1", "formula": ours})
            coverage[f"{kind}:{b}"] = sorted(seen)
    return checked, disagreements, coverage


def pathfalse_as_not_pathtrue(f):
    """Deliberately wrong translation (mutation check): PathFalse read as not PathTrue."""
    tag = f[0]
    if tag == "pathfalse":
        return ("not", ("pathtrue", f[1]))
    if tag in ("and", "or"):
        return (tag, [pathfalse_as_not_pathtrue(g) for g in f[1]])
    if tag == "not":
        return ("not", pathfalse_as_not_pathtrue(f[1]))
    return f


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "compare"
    data = json.loads(Path("evidence/game_data.json").read_text())
    formulas = build(data)
    n, seed = N_STATES, SEED
    if cmd == "states":
        states = gen_states(formulas, n, seed)
        boons = sorted(formulas)
        Path("evidence/eligibility_states.lua").write_text(
            "-- generated by formulas/eligibility.py; seed " + str(seed) + "\n"
            "return { boons = " + to_lua(boons) + ",\n"
            "  rules = " + to_lua([b for b in boons if formulas[b]["prereq"]]) + ",\n"
            "  states = {\n" + ",\n".join(to_lua(s) for s in states) + "\n} }\n")
        lines = []
        for b, fs in sorted(formulas.items()):
            line = f"{b} := {render(fs['eligible'])}"
            if fs["prereq"]:
                line += f"  [prereq: {render_rule(fs['prereq'])}]"
            lines.append(line)
        Path("evidence/eligibility_formulas.txt").write_text("\n".join(lines) + "\n")
        print(f"{len(states)} states for {len(boons)} boons written")
        return 0
    states = gen_states(formulas, n, seed)
    results = json.loads(Path("evidence/eligibility_results.json").read_text())
    checked, dis, cov = compare(formulas, states, results)
    opaque = sorted(b for b, fs in formulas.items() if has_opaque(fs["eligible"]))
    both = sum(1 for v in cov.values() if v == [False, True])
    m_checked, m_dis, _ = compare(formulas, states, results, mutate=pathfalse_as_not_pathtrue)
    summary = {
        "boons": len(formulas), "eligible_checked_boons": len(formulas) - len(opaque),
        "prereq_checked_boons": sum(1 for fs in formulas.values() if fs["prereq"]),
        "opaque_boons": opaque, "states": len(states), "checks": checked,
        "disagreements": len(dis), "formulas_seen_both_outcomes": both, "formulas_checked": len(cov),
        "game_errors": results.get("errors", [])[:5],
        "mutant_pathfalse_as_not_pathtrue_disagreements": len(m_dis),
    }
    Path("evidence/eligibility_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    for d in dis[:10]:
        print("  DISAGREE", d)
    return 1 if dis else 0



if __name__ == "__main__":
    sys.exit(main(sys.argv))
