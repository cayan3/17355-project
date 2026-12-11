"""Lint the offer conditions: requirements that are vacuous, dead, dangling,
unsatisfiable, aliased, or exposed to the PathTrue/PathFalse zero trap.

    lua oracle/dump_data.lua > evidence/game_data.json
    .venv/bin/python formulas/lint.py [ScriptsDir]

Writes evidence/lint.json and evidence/lint.md. Findings come from the dumped
data (formulas/merge.py's merge, formulas/eligibility.py's translation); the
game scripts are read to cite the line each finding rests on. Every finding
was checked by hand against the cited line; HAND_CHECKED records the note for
each, and anything without a note is marked unverified. The state found for
each satisfiable offer is replayed through the game's own functions
(oracle/eligibility_oracle.lua); the exit status is non-zero if the game
rejects any of them.
"""

import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eligibility as E  # noqa: E402
from merge import from_json, merge_store, offered_god_boons, seq, truthy  # noqa: E402
from trait_rules import evaluate as rule_evaluate  # noqa: E402
from trait_rules import to_formula as rule_formula  # noqa: E402

DEFAULT_SCRIPTS = (
    Path.home()
    / "Library/Application Support/Steam/steamapps/common/Hades II/Hades II.app"
    / "Contents/Resources/Content/Scripts"
)
ROOT = Path(__file__).resolve().parent.parent
TRAIT_DICT = ("CurrentRun", "Hero", "TraitDictionary")
MAX_TRAIT_VARS = 18


# --- data ------------------------------------------------------------------------

def rule_lists(rule):
    """(label, list) for every name list in a TraitRequirements rule."""
    out = []
    if rule.get("OneOf") is not None:
        out.append(("OneOf", list(rule["OneOf"])))
    if rule.get("TwoOf") is not None:
        out.append(("TwoOf", list(rule["TwoOf"])))
    for i, s in enumerate(rule.get("OneFromEachSet") or []):
        out.append((f"OneFromEachSet[{i + 1}]", list(s)))
    return out


def loot_sources(loot_lists):
    src = defaultdict(list)
    for loot, lists in loot_lists.items():
        for field, names in lists.items():
            for n in names:
                src[n].append(f"{loot}.{field}")
    return src


# --- checks --------------------------------------------------------------------------

def check_vacuous(traits, offered, gates):
    """Gates and clauses that can never fail."""
    out = []
    for gate, flag in (("Legacy", "IsLegacyTrait"), ("Elemental", "IsElementalTrait")):
        f = E.requirements(gates[gate])
        clauses = f[1] if f[0] == "and" else [f]
        if all(g == ("true",) for g in clauses):
            boons = sorted(b for b in offered if truthy(traits[b].get(flag)))
            out.append({"subject": f"{gate}GameStateRequirements", "boons": boons,
                        "detail": f"every clause is empty, so the {flag} gate passes for all "
                                  f"{len(boons)} boons that carry it"})
    for b in offered:
        for i, c in enumerate(seq(traits[b].get("GameStateRequirements"))):
            if E.clause(c) == ("true",):
                out.append({"subject": b, "boons": [b],
                            "detail": f"GameStateRequirements[{i + 1}] has no recognised key"})
    return out


def check_dead_kinds(all_rules):
    """Rule kinds the checker supports that no shipped rule uses."""
    used = Counter(k for r in all_rules.values() for k, v in r.items() if v is not None)
    return [{"subject": k, "detail": f"used by 0 of {len(all_rules)} rules "
                                     f"(OneOf {used['OneOf']}, OneFromEachSet {used['OneFromEachSet']})"}
            for k in ("OneOf", "TwoOf", "OneFromEachSet") if used[k] == 0]


def check_dangling(all_rules, traits, offered, trait_names, loot_lists):
    """Names a rule or condition refers to: undefined, or defined but not an offered god boon."""
    names, src = set(trait_names), loot_sources(loot_lists)
    undefined, elsewhere = [], defaultdict(set)
    for rn, rule in sorted(all_rules.items()):
        for label, lst in rule_lists(rule):
            for n in lst:
                if n not in names:
                    undefined.append({"subject": rn, "name": n, "detail": f"{label} names an undefined trait"})
                elif n not in offered:
                    elsewhere[n].add(f"rule {rn}")
    for b in offered:
        for c in seq(traits[b].get("GameStateRequirements")):
            for n in condition_trait_refs(c):
                if n not in names:
                    undefined.append({"subject": b, "name": n, "detail": "condition names an undefined trait"})
                elif n not in offered:
                    elsewhere[n].add(f"condition of {b}")
    not_offered = [{"subject": n, "used_by": sorted(v), "loot_tables": sorted(src.get(n, []))}
                   for n, v in sorted(elsewhere.items())]
    return undefined, not_offered


def condition_trait_refs(c):
    path = tuple(seq(c.get("Path") or c.get("PathTrue") or c.get("PathFalse") or {}))
    if path[:3] != TRAIT_DICT:
        return []
    if c.get("HasNone") is not None:
        return list(seq(c["HasNone"]))
    return [path[3]] if len(path) > 3 else []


def check_duplicates(all_rules):
    out = []
    for rn, rule in sorted(all_rules.items()):
        for label, lst in rule_lists(rule):
            for n, k in Counter(lst).items():
                if k > 1:
                    out.append({"subject": rn, "detail": f"{label} lists {n} {k} times"})
    return out


def check_self_reference(all_rules):
    """A rule whose lists name the trait the rule belongs to."""
    out = []
    for rn, rule in sorted(all_rules.items()):
        for label, lst in rule_lists(rule):
            if rn in lst:
                out.append({"subject": rn, "detail": f"{label} names {rn} itself; held traits are never "
                                                     "offered again, so that entry can never help"})
    return out


def check_label_mismatch(all_rules):
    """Rules the boon-info screen labels "TwoOf" while the checker reads OneFromEachSet.

    RunData.lua labels a OneFromEachSet rule "TwoOf" when it has exactly three
    sets of equal length.
    """
    out = []
    for rn, rule in sorted(all_rules.items()):
        sets = rule.get("OneFromEachSet")
        if rule.get("OneOf") is None and rule.get("TwoOf") is None and sets is not None \
                and len(sets) == 3 and len(sets[0]) == len(sets[1]) == len(sets[2]):
            out.append({"subject": rn, "detail": f"labelled TwoOf; checked as one from each of 3 sets "
                                                 f"of {len(sets[0])}"})
    return out


def check_aliased(list_ids):
    """Lists that are one Lua table shared by several rules."""
    users = defaultdict(list)
    for rn, ids in sorted(list_ids.items()):
        for k in ("OneOf", "TwoOf"):
            if k in ids:
                users[ids[k]].append(f"{rn}.{k}")
        for i, s in enumerate(ids.get("Sets", [])):
            users[s].append(f"{rn}.OneFromEachSet[{i + 1}]")
    shared = [u for u in users.values() if len(u) > 1]
    shared.sort(key=lambda u: (-len(u), u))
    one_of = sorted({u.split(".")[0] for grp in shared for u in grp if u.endswith(".OneOf")})
    return shared, one_of


# --- satisfiability --------------------------------------------------------------------

def strip_opaque(f):
    tag = f[0]
    if tag == "opaque":
        return ("true",)
    if tag in ("and", "or"):
        return (tag, [strip_opaque(g) for g in f[1]])
    if tag == "not":
        return ("not", strip_opaque(f[1]))
    return f


def path_candidates(atom):
    tag = atom[0]
    if tag in ("pathtrue", "pathfalse"):
        return [None, False, True, 0, 1]
    if tag == "isnone":
        return [None, "$other"] + list(atom[2])
    if tag == "cmp":
        return [None, atom[3] - 1, atom[3], atom[3] + 1]
    if tag == "hasnone":
        return [None, {}] + [{k: True} for k in atom[2]]
    raise ValueError(tag)


def put(state, path, value):
    v = state
    for k in path[:-1]:
        nxt = v.setdefault(k, {})
        if not isinstance(nxt, dict):
            return False
        v = nxt
    last = path[-1]
    if isinstance(value, dict) and isinstance(v.get(last), dict):
        v[last].update(value)
    elif last in v and isinstance(v[last], dict) != isinstance(value, dict):
        return False
    else:
        v[last] = value
    return True


def satisfiable(boon, eligible_f, prereq_f):
    """Search for a state where Offer(boon) holds. Returns the witness or None.

    Opaque atoms are treated as able to be true. Trait atoms are searched by
    increasing set size; every other path atom over its boundary values.
    """
    f = strip_opaque(eligible_f)
    found = []
    E.atoms(f, found)
    trait_vars = set()
    paths = {}
    for a in found:
        if tuple(a[1][:3]) == TRAIT_DICT:
            if a[0] == "hasnone":
                trait_vars |= set(a[2])
            elif len(a[1]) > 3:
                trait_vars.add(a[1][3])
        else:
            paths.setdefault(tuple(a[1]), set()).update(map(_freeze, path_candidates(a)))
    if prereq_f is not None:
        trait_vars |= E.rule_vars(prereq_f)
    trait_vars.discard(boon)
    trait_vars = sorted(trait_vars)
    if len(trait_vars) > MAX_TRAIT_VARS:
        raise ValueError(f"{boon}: {len(trait_vars)} trait atoms")
    path_keys = sorted(paths, key=len)
    for combo in itertools.product(*[sorted(paths[p], key=repr) for p in path_keys]):
        base = {"CurrentRun": {"Hero": {"TraitDictionary": {}}, "BannedTraits": {}, "PickedTraits": {}},
                "GameState": {}}
        if not all(put(base, p, _thaw(v)) for p, v in zip(path_keys, combo) if v is not None):
            continue
        for size in range(len(trait_vars) + 1):
            for held in itertools.combinations(trait_vars, size):
                base["CurrentRun"]["Hero"]["TraitDictionary"] = {t: [{"Name": t}] for t in held}
                if E.evaluate(f, base) and (prereq_f is None or rule_evaluate(prereq_f, set(held))):
                    return {"held": list(held), "paths": {".".join(p): _thaw(v) for p, v in zip(path_keys, combo)}}
    return None


def _freeze(v):
    return ("$dict", tuple(sorted(v.items()))) if isinstance(v, dict) else v


def _thaw(v):
    return dict(v[1]) if isinstance(v, tuple) and v and v[0] == "$dict" else v


def check_satisfiable(formulas):
    unsat, opaque_assumed, witnesses = [], [], {}
    for b, fs in sorted(formulas.items()):
        w = satisfiable(b, fs["eligible"], fs["prereq"])
        if E.has_opaque(fs["eligible"]):
            opaque_assumed.append(b)
        if w is None:
            alone = satisfiable(b, ("and", []), fs["prereq"]) is not None
            reason = ("the game-state part contradicts the prerequisite" if alone
                      else "the prerequisite cannot be met without the boon itself")
            unsat.append({"subject": b, "detail": reason})
        else:
            witnesses[b] = w
    return unsat, opaque_assumed, witnesses


def check_unmeetable_groups(all_rules, offered, unsat_boons, trait_names):
    """A rule group (OneOf list or one set) whose every name is undefined or never offerable."""
    names, dead = set(trait_names), set(unsat_boons)
    out = []
    for rn, rule in sorted(all_rules.items()):
        if rn not in offered:
            continue
        for label, lst in rule_lists(rule):
            if lst and all(n not in names or n in dead for n in lst):
                out.append({"subject": rn, "detail": f"{label}: no name in it can ever be held"})
    return out


# --- zero trap -------------------------------------------------------------------------

def check_zero_trap(traits, offered, gates):
    uses = defaultdict(lambda: {"PathTrue": [], "PathFalse": []})
    sources = [(b, seq(traits[b].get("GameStateRequirements"))) for b in offered]
    sources += [(f"{g}GameStateRequirements (gate)", seq(gates[g])) for g in gates]
    for who, clauses in sources:
        for c in clauses:
            for k in ("PathTrue", "PathFalse"):
                if c.get(k) is not None:
                    uses[".".join(seq(c[k]))][k].append(who)
    rows = [{"path": p, **v, "both": bool(v["PathTrue"] and v["PathFalse"])} for p, v in sorted(uses.items())]
    return rows


# --- citing game lines -----------------------------------------------------------------

class Lines:
    def __init__(self, scripts):
        self.scripts = Path(scripts)
        self.cache = {}

    def _text(self, name):
        if name not in self.cache:
            p = self.scripts / name
            self.cache[name] = p.read_text(encoding="utf-8-sig", errors="replace").splitlines() if p.exists() else []
        return self.cache[name]

    def find(self, name, pattern, after=None):
        rx = re.compile(pattern)
        start = 0
        if after:
            start = self.find(name, after) or 0
        for i, line in enumerate(self._text(name)[start:], start + 1):
            if rx.search(line):
                return i
        return None

    def trait_def(self, trait):
        """Where a trait entry is defined (not where a rule names it)."""
        if not self.scripts.exists():
            return None
        pattern = rf"^\s*{re.escape(trait)}\s*=\s*(\{{\s*)?$"
        for f in sorted(p.name for p in self.scripts.glob("TraitData_*.lua")):
            n = self.find(f, pattern)
            if n:
                return f"{f}:{n}"
        n = self.find("TraitData.lua", pattern)
        rules_at = self.find("TraitData.lua", r"^\s*TraitRequirements\s*=")
        if n and (rules_at is None or n < rules_at):
            return f"TraitData.lua:{n}"
        return None

    def rule_def(self, rule):
        n = self.find("TraitData.lua", rf"^\s*{re.escape(rule)}\s*=", after=r"^\s*TraitRequirements\s*=")
        return f"TraitData.lua:{n}" if n else None


# --- hand verification notes -----------------------------------------------------------
# One note per finding, written after reading the cited line. Keys: (check, subject).

HAND_CHECKED = {
    ("vacuous", "LegacyGameStateRequirements"):
        "TraitData.lua: the gate holds one table whose only clause (PathTrue on "
        "GameState.TextLinesRecord.PoseidonLegacyBoonIntro01) is commented out. The 8 boons get "
        "IsLegacyTrait only through InheritFrom LegacyTrait (TraitData.lua ~892). IsTraitEligible "
        "still calls IsGameStateEligible on it (RunLogic.lua ~110), and an empty clause falls "
        "through every branch of the clause loop (RequirementsLogic.lua ~118-680).",
    ("dead_kind", "TwoOf"):
        "RunLogic.lua: HasTraitRequirements has a TwoOf branch; no TraitRequirements entry in "
        "TraitData.lua sets TwoOf, and RunData.lua's load-time additions only create OneOf.",
    ("self_reference", "ChaosLastStandBlessing"):
        "TraitData.lua: the rule's OneOf is LootData.TrialUpgrade.PermanentTraits (the Chaos "
        "blessing list, read at load time), which includes ChaosLastStandBlessing itself. "
        "GetEligibleUpgrades drops traits the hero already holds (UpgradeChoiceLogic.lua ~925), "
        "so that entry never helps; the other blessings in the list still can.",
    ("label_mismatch", "*"):
        "RunData.lua: inside `elseif linkedData.OneFromEachSet`, Type is overwritten with "
        "\"TwoOf\" when TableLength is 3 and the three sets have equal length; HasTraitRequirements "
        "(RunLogic.lua ~79) still requires one trait from each set. The tag is written to "
        "ScreenData.BoonInfo.TraitRequirementsDictionary, which nothing reads: outside "
        "BoonInfoData.lua (where it is declared) and RunData.lua, no file under Content mentions "
        "the name, and neither does the game executable. The boon-info screen "
        "(BoonInfoLogic.lua ~314-322) and the pin logic (UpgradeChoiceLogic.lua ~1586-1610) read "
        "the rule from TraitRequirements and branch on its real kind, so players see the three "
        "sets.",
    ("referenced_not_offered", "*"):
        "All 37 cited lines re-read: each is the trait's entry definition (`Name = {`) in a "
        "TraitData_*.lua file, so every name is a real trait, not a typo or a stale name. "
        "Five were also read in context: the cited definitions (TraitData_Hermes.lua LuckyBoon, TraitData_Dionysus.lua "
        "CastLobBoon, TraitData_Chaos.lua ChaosLastStandBlessing, TraitData_Hades.lua "
        "HadesCastProjectileBoon, TraitData_Aspect.lua SuitHexAspect). All come from sources outside "
        "the 9 god loot tables: Hermes's loot table, Chaos blessings (LootData.TrialUpgrade), and "
        "Artemis, Hades, Dionysus and weapon-aspect traits.",
    ("aliased", "*"):
        "TraitData.lua: lists are written once as shared tables (LinkedTraitData) and reused by "
        "name in several rules. RunData.lua ~1161-1163 table.inserts into an existing rule's OneOf "
        "in place when it adds spell-talent prerequisites, so an insert into a shared OneOf would "
        "reach every rule that shares it. Latent today: none of the rules with a shared OneOf is "
        "named in SpellData.lua.",
    ("zero_trap", "*"):
        "RequirementsLogic.lua: PathTrue fails on `not value or value == 0`; PathFalse fails on "
        "`if value then`, so a stored 0 fails both.",
}


# Checks whose note covers the whole section rather than one finding.
GROUP_NOTES = ("aliased", "zero_trap", "label_mismatch", "referenced_not_offered")


def note(check, subject):
    return HAND_CHECKED.get((check, subject)) or HAND_CHECKED.get((check, "*"))


# --- report ------------------------------------------------------------------------------

def run(data, scripts):
    lint = data["lint"]
    traits, _ = merge_store(from_json(data["raw"]["TraitData"]))
    loot, _ = merge_store(from_json(data["raw"]["LootData"]))
    gates = {k: from_json(v) for k, v in data["gate_requirements"].items()}
    offered = offered_god_boons(loot)
    offered_set = set(offered)
    all_rules = lint["all_trait_requirements"]
    formulas = {b: {"eligible": E.eligible(b, traits[b], gates),
                    "prereq": rule_formula(all_rules[b]) if b in all_rules else None} for b in offered}
    lines = Lines(scripts)

    vacuous = check_vacuous(traits, offered, gates)
    dead = check_dead_kinds(all_rules)
    undefined, not_offered = check_dangling(all_rules, traits, offered_set, lint["trait_names"], lint["loot_lists"])
    dups = check_duplicates(all_rules)
    shared, shared_one_of = check_aliased(lint["list_ids"])
    unsat, opaque_assumed, witnesses = check_satisfiable(formulas)
    unmeetable = check_unmeetable_groups(all_rules, offered_set, [u["subject"] for u in unsat], lint["trait_names"])
    zero = check_zero_trap(traits, offered, gates)
    selfref = check_self_reference(all_rules)
    labels = check_label_mismatch(all_rules)
    label_line = lines.find("RunData.lua", r'Type = "TwoOf"', after=r"elseif linkedData\.OneFromEachSet then")

    legacy_line = lines.find("TraitData.lua", r"^\s*LegacyGameStateRequirements\s*=")
    two_of_line = lines.find("RunLogic.lua", r"dependencyTable\.TwoOf\s*~=\s*nil")
    insert_line = lines.find("RunData.lua", r"table\.insert\(TraitRequirements\[talentName\]\.OneOf")
    pt_line = lines.find("RequirementsLogic.lua", r"\(not valueToCheck\) or valueToCheck == 0")
    pf_line = lines.find("RequirementsLogic.lua", r"^\s*if valueToCheck then\s*$")
    for v in vacuous:
        if v["subject"] == "LegacyGameStateRequirements":
            v["cite"] = f"TraitData.lua:{legacy_line}"
    for v in dead:
        v["cite"] = f"RunLogic.lua:{two_of_line}"
    for v in not_offered:
        v["defined_at"] = lines.trait_def(v["subject"])
    for v in selfref + labels:
        v["cite"] = lines.rule_def(v["subject"])

    checks = {
        "vacuous": {"title": "Vacuous gates and clauses", "findings": vacuous},
        "dead_kind": {"title": "Rule kinds no shipped rule uses", "findings": dead},
        "undefined": {"title": "References to undefined traits", "findings": undefined},
        "duplicates": {"title": "Duplicate names within one list", "findings": dups},
        "self_reference": {"title": "Rules that list their own trait", "findings": selfref},
        "label_mismatch": {"title": "Rules tagged TwoOf at load time but checked as OneFromEachSet "
                                    "(the tag is never read)", "findings": labels,
                           "cite": f"RunData.lua:{label_line}"},
        "unsatisfiable": {"title": "Offer conditions that can never hold", "findings": unsat,
                          "opaque_assumed_true": opaque_assumed,
                          "witnesses": {b: {**w, "rule": formulas[b]["prereq"] is not None}
                                        for b, w in sorted(witnesses.items())}},
        "unmeetable_groups": {"title": "Prerequisite groups no obtainable trait can meet", "findings": unmeetable},
        "aliased": {"title": "Prerequisite lists shared between rules (one Lua table)", "findings": shared,
                    "rules_with_shared_OneOf": shared_one_of,
                    "cite": f"RunData.lua:{insert_line}"},
        "zero_trap": {"title": "PathTrue / PathFalse uses (0 fails both)", "findings": zero,
                      "cite": f"RequirementsLogic.lua:{pt_line} (PathTrue), :{pf_line} (PathFalse)"},
        "referenced_not_offered": {"title": "Referenced traits that are not offered god boons (informational)",
                                   "findings": not_offered},
    }
    for key, c in checks.items():
        c["hand_check"] = note(key, "*") if key in GROUP_NOTES else None
        for f in c["findings"]:
            if isinstance(f, dict) and "subject" in f:
                f["hand_check"] = note(key, f["subject"])
    meta = {"offered_boons": len(offered), "rules": len(all_rules),
            "rules_for_offered": sum(b in all_rules for b in offered),
            "satisfiable_offers": len(witnesses)}
    return {"meta": meta, "checks": checks}


def to_markdown(report):
    m, c = report["meta"], report["checks"]
    out = ["# Lint of boon-offer conditions", "",
           f"Scope: {m['offered_boons']} offered god boons; {m['rules']} TraitRequirements rules "
           f"({m['rules_for_offered']} belong to offered boons). Generated by `formulas/lint.py`.",
           "Each finding cites the game line it rests on and says whether it was checked by hand.", ""]

    def status(f):
        return f"verified: {f['hand_check']}" if f.get("hand_check") else "unverified (no hand note)"

    def section(key):
        s = c[key]
        out.append(f"## {s['title']} ({len(s['findings'])})")
        out.append("")
        return s

    s = section("vacuous")
    for f in s["findings"]:
        boons = ", ".join(f["boons"])
        out += [f"- **{f['subject']}** ({f.get('cite', 'n/a')}): {f['detail']}: {boons}.", f"  - {status(f)}"]
    if not s["findings"]:
        out.append("- none")
    out.append("")
    s = section("dead_kind")
    for f in s["findings"]:
        out += [f"- **{f['subject']}** ({f['cite']}): {f['detail']}.", f"  - {status(f)}"]
    out.append("")
    for key in ("self_reference", "label_mismatch"):
        s = section(key)
        if s.get("cite"):
            out.append(f"Cite: {s['cite']}.")
            out.append("")
        for f in s["findings"]:
            cite = f" ({f['cite']})" if f.get("cite") else ""
            out += [f"- **{f['subject']}**{cite}: {f['detail']}", f"  - {status(f)}"]
        if not s["findings"]:
            out.append("- none found (checked)")
        out.append("")
    for key in ("undefined", "duplicates", "unmeetable_groups"):
        s = section(key)
        for f in s["findings"]:
            out.append(f"- **{f['subject']}**: {f['detail']}" + (f" ({f['name']})" if "name" in f else ""))
        if not s["findings"]:
            out.append("- none found (checked)")
        out.append("")
    s = section("unsatisfiable")
    for f in s["findings"]:
        out.append(f"- **{f['subject']}**: {f['detail']}")
    if not s["findings"]:
        out.append(f"- none: a satisfying state exists for all {m['satisfiable_offers']} offered boons "
                   "(search over each formula's own atoms at boundary values).")
    r = s.get("game_replay")
    if r:
        out.append(f"- each witness state was replayed through the game's own `IsTraitEligible` and "
                   f"`HasTraitRequirements`: {r['confirmed']} of {r['replayed']} confirmed offerable"
                   + (f"; refuted: {', '.join(r['refuted'])}" if r["refuted"] else "")
                   + f" ({len(r['skipped_opaque'])} opaque boons not replayable).")
    if s["opaque_assumed_true"]:
        out.append(f"- assumes the opaque function-call atoms can be true for: {', '.join(s['opaque_assumed_true'])}")
    out.append("")
    s = section("aliased")
    out.append(f"Cite: {s['cite']}. {s['hand_check']}")
    out.append("")
    for grp in s["findings"]:
        out.append(f"- {len(grp)} uses: " + ", ".join(grp))
    out.append("")
    out.append(f"Rules whose `OneOf` is a shared table ({len(s['rules_with_shared_OneOf'])}): "
               + ", ".join(s["rules_with_shared_OneOf"]))
    out.append("")
    s = section("zero_trap")
    out.append(f"Cite: {s['cite']}. {s['hand_check']}")
    out.append("")
    out.append("| path | PathTrue used by | PathFalse used by |")
    out.append("|---|---|---|")
    for r in s["findings"]:
        out.append(f"| `{r['path']}` | {', '.join(r['PathTrue']) or '-'} | {', '.join(r['PathFalse']) or '-'} |")
    out.append("")
    s = section("referenced_not_offered")
    out.append(f"Verified: {s['hand_check']}")
    out.append("")
    out.append("| trait | defined at | listed in loot table | referenced by |")
    out.append("|---|---|---|---|")
    for f in s["findings"]:
        out.append(f"| {f['subject']} | {f['defined_at'] or 'not located'} | "
                   f"{', '.join(f['loot_tables']) or '-'} | {', '.join(f['used_by'])} |")
    out.append("")
    return "\n".join(out)


# --- witness replay ---------------------------------------------------------------------

def witness_state(w):
    """A satisfiability witness as a full state, in the shape eligibility.gen_states uses."""
    current_run = {"Hero": {"TraitDictionary": {t: [{"Name": t}] for t in w["held"]}, "Traits": {}},
                   "CurrentRoom": {}, "BannedTraits": {}, "PickedTraits": {}}
    state = {"CurrentRun": current_run, "GameState": {}}
    for p, v in w["paths"].items():
        if v is not None:
            put(state, tuple(p.split(".")), v)
    return state


def replay_witnesses(report, scripts, oracle=ROOT / "oracle/eligibility_oracle.lua"):
    """Run each witness through the game's IsTraitEligible and HasTraitRequirements.

    The search only proposes states; this asks the game whether each boon is really
    eligible there. Boons with opaque atoms are skipped: the game cannot evaluate those
    outside the engine either.
    """
    u = report["checks"]["unsatisfiable"]
    opaque = set(u["opaque_assumed_true"])
    boons = [b for b in u["witnesses"] if b not in opaque]
    rules = [b for b in boons if u["witnesses"][b]["rule"]]
    states = [witness_state(u["witnesses"][b]) for b in boons]
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "witness_states.lua"
        f.write_text("return { boons = " + E.to_lua(boons) + ", rules = " + E.to_lua(rules)
                     + ", states = {" + ",\n".join(E.to_lua(s) for s in states) + "} }\n")
        out = subprocess.run(["lua", str(oracle), str(f), str(scripts)], capture_output=True,
                             text=True, check=True).stdout
    res = json.loads(out)
    refuted = []
    for i, b in enumerate(boons):
        # GetEligibleUpgrades adds the held check (UpgradeChoiceLogic.lua ~925); the game's
        # IsTraitEligible and HasTraitRequirements cover the rest.
        ok = (b not in u["witnesses"][b]["held"] and res["eligible"][b][i] == "1"
              and (b not in rules or res["prereq"][b][i] == "1"))
        if not ok:
            refuted.append(b)
    u["game_replay"] = {"replayed": len(boons), "confirmed": len(boons) - len(refuted),
                        "refuted": refuted, "skipped_opaque": sorted(opaque)}
    return u["game_replay"]


def main(argv):
    scripts = Path(argv[1]) if len(argv) > 1 else Path(os.environ.get("HADES_SCRIPTS", DEFAULT_SCRIPTS))
    data = json.loads(Path("evidence/game_data.json").read_text())
    report = run(data, scripts)
    replay = replay_witnesses(report, scripts)
    print(f"witnesses confirmed by the game: {replay['confirmed']}/{replay['replayed']}")
    Path("evidence/lint.json").write_text(json.dumps(report, indent=1, default=str))
    Path("evidence/lint.md").write_text(to_markdown(report))
    for key, c in report["checks"].items():
        print(f"{key:24} {len(c['findings'])}")
    return 1 if replay["refuted"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
