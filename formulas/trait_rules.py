"""Turn a TraitRequirements rule into a boolean formula over held traits.

The game's check accepts a rule if any of its parts holds: OneOf (at least one
listed trait), TwoOf (at least two), OneFromEachSet (one trait from every set).
Empty lists keep the game's meaning: an empty OneOf is false and an empty
OneFromEachSet is true, which is what Or([]) and And([]) give.

Formulas are tuples: ("var", name), ("or", [..]), ("and", [..]),
("atleast", k, [..]).
"""


def to_formula(rule):
    parts = []
    if rule.get("OneOf") is not None:
        parts.append(("or", [("var", t) for t in rule["OneOf"]]))
    if rule.get("TwoOf") is not None:
        parts.append(("atleast", 2, [("var", t) for t in rule["TwoOf"]]))
    if rule.get("OneFromEachSet") is not None:
        parts.append(("and", [("or", [("var", t) for t in s]) for s in rule["OneFromEachSet"]]))
    return ("or", parts)


def evaluate(f, held):
    tag = f[0]
    if tag == "var":
        return f[1] in held
    if tag == "or":
        return any(evaluate(g, held) for g in f[1])
    if tag == "and":
        return all(evaluate(g, held) for g in f[1])
    if tag == "atleast":
        return sum(evaluate(g, held) for g in f[2]) >= f[1]
    raise ValueError(f"unknown formula node {tag!r}")


def render(f):
    tag = f[0]
    if tag == "var":
        return f[1]
    if tag == "atleast":
        return f"atleast{f[1]}(" + ", ".join(render(g) for g in f[2]) + ")"
    if not f[1]:
        return "false" if tag == "or" else "true"
    if len(f[1]) == 1:
        return render(f[1][0])
    op = " | " if tag == "or" else " & "
    return "(" + op.join(render(g) for g in f[1]) + ")"
