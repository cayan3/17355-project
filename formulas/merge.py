"""Re-implement the game's load-time inheritance merge and check it.

The game resolves InheritFrom in RunData.lua (ProcessDataInheritance ~1363,
DeepInheritData ~1390). This module does the same thing on the raw entries
from evidence/game_data.json and compares the result, field by field, with
the game's own merge from the same file. It also writes the counts that
depend on the merge (evidence/counts.json).

    .venv/bin/python formulas/merge.py [evidence/game_data.json]

Lua tables are modelled as dicts: integer keys for the array part, string
keys otherwise. In the JSON dump a table is a list when its keys are exactly
1..n, and otherwise an object whose numeric keys are written "#n".
"""

import copy
import json
import sys
from pathlib import Path

INHERITANCE_IGNORES = ["DebugOnly"]  # RunData.lua `inheritanceIgnores`
UPGRADE_LISTS = ["WeaponUpgrades", "Traits", "PriorityUpgrades"]


# --- Lua table model ---------------------------------------------------------

def from_json(v):
    if isinstance(v, list):
        return {i + 1: from_json(x) for i, x in enumerate(v)}
    if isinstance(v, dict):
        return {(int(k[1:]) if k.startswith("#") else k): from_json(x) for k, x in v.items()}
    return v


def is_table(v):
    return isinstance(v, dict)


def ipairs(t):
    i = 1
    while i in t:
        yield t[i]
        i += 1


def seq(t):
    """A Lua list as a Python list (empty if the field is absent)."""
    return list(ipairs(t)) if is_table(t) else []


def truthy(v):
    return v is not None and v is not False


# --- the merge ---------------------------------------------------------------

def concat_ipairs(base, add):
    n = 0
    while n + 1 in base:
        n += 1
    for v in ipairs(add):
        n += 1
        base[n] = v


def deep_inherit(data, parent):
    for key, parent_value in list(parent.items()):
        value = data.get(key)
        nil_values = data.get("NilValues")
        if is_table(nil_values) and truthy(nil_values.get(key)):
            data.pop(key, None)
        elif value == "nil":
            data.pop(key, None)
            # the game keeps a record that "nil" was asked for, so later
            # parents cannot fill the key back in
            if not is_table(data.get("NilValues")):
                data["NilValues"] = {}
            data["NilValues"][key] = True
        elif value is None:
            data[key] = copy.deepcopy(parent_value) if is_table(parent_value) else parent_value
        elif is_table(parent_value) and truthy(parent_value.get("DeepInheritance")):
            deep_inherit(value, parent_value)
        elif is_table(value) and (truthy(value.get("Append")) or truthy(value.get("Prepend"))):
            parent_table = copy.deepcopy(parent_value) if is_table(parent_value) else {}
            if truthy(value.get("Append")):
                concat_ipairs(parent_table, value)
                data[key] = parent_table
            else:
                concat_ipairs(value, parent_table)


def process_inheritance(data, store):
    """ProcessDataInheritance: parents in listed order, each resolved first.

    Like the game, a parent is re-processed every time a child reaches it.
    """
    inherit_from = data.get("InheritFrom")
    if inherit_from is None:
        return []
    missing = []
    saved = {k: data.get(k) for k in INHERITANCE_IGNORES}
    for parent_name in ipairs(inherit_from):
        parent = store.get(parent_name)
        if parent is None:
            missing.append(parent_name)
            continue
        missing += process_inheritance(parent, store)
        deep_inherit(data, parent)
    for k, v in saved.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    return missing


def merge_store(raw_store):
    store = copy.deepcopy(raw_store)
    missing = []
    for name in sorted(store):
        store[name]["Name"] = name
        missing += process_inheritance(store[name], store)
    return store, sorted(set(missing))


# --- comparison --------------------------------------------------------------

def leaves(v, path=()):
    if is_table(v):
        if not v:
            yield path, "{}"
        for k in sorted(v, key=lambda k: (isinstance(k, str), str(k))):
            yield from leaves(v[k], path + (k,))
    else:
        yield path, v


def is_stub_artifact(d):
    """A load-time engine placeholder that the game's DeepCopyTable copied.

    Outside the game, engine constants such as Color.* are no-op proxies. The
    game's merge deep-copies them into plain empty tables; the dump keeps the
    uncopied ones as "$proxy". Neither value exists in the real game.
    """
    return d["mine"] == "$proxy" and d["game"] == "{}"


def diff_entries(mine, game):
    a, b = dict(leaves(mine)), dict(leaves(game))
    diffs = []
    for path in sorted(set(a) | set(b), key=lambda p: [str(x) for x in p]):
        if a.get(path, "<absent>") != b.get(path, "<absent>"):
            diffs.append({"field": ".".join(map(str, path)),
                          "mine": a.get(path, "<absent>"), "game": b.get(path, "<absent>")})
    return len(set(a) | set(b)), diffs


# --- definitions and counts --------------------------------------------------

def god_loot_tables(loot):
    """God loot tables that actually list upgrades (BaseLoot is abstract)."""
    return sorted(n for n, e in loot.items()
                  if e.get("GodLoot") is True and not truthy(e.get("DebugOnly"))
                  and any(seq(e.get(f)) for f in UPGRADE_LISTS))


def offered_god_boons(loot):
    """Every trait in the WeaponUpgrades, Traits or PriorityUpgrades list of a god loot table."""
    return sorted({t for g in god_loot_tables(loot) for f in UPGRADE_LISTS for t in seq(loot[g].get(f))})


GATES = ["IsDuoBoon", "IsElementalTrait", "IsLegacyTrait", "BlockOfferIfPreviouslyPicked"]


def counts(raw_traits, merged_traits, loot, rules):
    offered = offered_god_boons(loot)
    has_gsr_raw = [b for b in offered if b in raw_traits and "GameStateRequirements" in raw_traits[b]]
    has_gsr = [b for b in offered if "GameStateRequirements" in merged_traits.get(b, {})]
    out = {
        "god_loot_tables": god_loot_tables(loot),
        "offered_god_boons": len(offered),
        "missing_trait_data": [b for b in offered if b not in merged_traits],
        "with_trait_requirement_rule": sum(b in rules for b in offered),
        "with_game_state_requirements": {"raw_dump": len(has_gsr_raw), "after_merge": len(has_gsr),
                                         "only_after_merge": len(set(has_gsr) - set(has_gsr_raw))},
        "gates": {},
    }
    for g in GATES:
        raw_n = sum(truthy(raw_traits.get(b, {}).get(g)) for b in offered)
        merged_n = sum(truthy(merged_traits.get(b, {}).get(g)) for b in offered)
        out["gates"][g] = {"raw_dump": raw_n, "after_merge": merged_n}
    return out


def main(argv):
    path = Path(argv[1] if len(argv) > 1 else "evidence/game_data.json")
    data = json.loads(path.read_text())
    raw = {k: from_json(v) for k, v in data["raw"].items()}
    game = {k: from_json(v) for k, v in data["game_merged"].items()}

    report = {"stores": {}}
    merged = {}
    for store_name in ("TraitData", "LootData"):
        merged[store_name], missing = merge_store(raw[store_name])
        report["stores"][store_name] = {"missing_parents": missing}
    offered = offered_god_boons(merged["LootData"])
    scopes = {"TraitData": offered, "LootData": god_loot_tables(merged["LootData"])}
    total_fields = 0
    real, stub = [], []
    for store_name, names in scopes.items():
        fields = 0
        for n in names:
            f, d = diff_entries(merged[store_name].get(n), game[store_name].get(n))
            fields += f
            for x in d:
                (stub if is_stub_artifact(x) else real).append({"store": store_name, "entry": n, **x})
        report["stores"][store_name].update({"entries": len(names), "fields": fields})
        total_fields += fields
    report.update({"total_fields": total_fields, "differences": real, "stub_artifacts": stub})

    rules = data["trait_requirements"]
    c = counts(raw["TraitData"], merged["TraitData"], merged["LootData"], rules)
    c["trait_entries"] = data["trait_entries"]
    c["trait_requirement_rules"] = data["trait_requirement_rules"]

    Path("evidence/merge_report.json").write_text(json.dumps(report, indent=1, default=str))
    Path("evidence/counts.json").write_text(json.dumps(c, indent=1))
    print(f"merge: {total_fields} fields over {len(offered)} offered boons + "
          f"{len(scopes['LootData'])} god loot tables: {len(real)} differences, "
          f"{len(stub)} stub artifacts")
    for d in real[:10]:
        print(f"  DIFF {d['store']}.{d['entry']}.{d['field']}: mine={d['mine']!r} game={d['game']!r}")
    print(json.dumps(c, indent=1))
    return 1 if real else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
