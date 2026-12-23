"""Let action $b start before the action that sets $f is done: drop $f from its guard."""
import dataclasses as dc

from check import Cond
from skeleton import Unsupported, kind
from stream import Refuse, prove_overlap, setter, uses

TITLE = "two steps that ran one after the other run together"
EFFECT = {"waits": "$b and what follows it no longer come after the action that sets $f", "buffers": "same"}
ASSUMES = ["the environment's items do not depend on timing, or on the order between channels",
           "the file obeyed the channel rules (never pops an empty channel) before the rewrite",
           "the proof does not cover progress: the hang line does, and that is a search, not a proof"]


def opposed(g, h):
    """One guard has `x` and the other `!x`, so the two actions are never enabled together."""
    pos, neg = ([shape(t) for t in x if not is_not(t)] for x in (g, h)), ([shape(t.operand) for t in x if is_not(t)] for x in (h, g))
    return any(set(p) & set(n) for p, n in zip(pos, neg))


def shape(x):
    """An expression without where it stands in the file: the same term in two guards has the same shape."""
    if isinstance(x, (list, tuple)):
        return tuple(map(shape, x))
    if dc.is_dataclass(x):
        return kind(x), *(shape(getattr(x, f.name)) for f in dc.fields(x)
                          if f.name not in ("loc", "doc", "doc_trailing", "provenance", "annotations", "anchor"))
    return repr(x)


def is_not(t):
    return kind(t) == "ExprUnary" and t.op.name == "Not"


def conditions(s):
    """Reasons in words, read from the rewritten file. They do not replace the proof, which does not use them."""
    f, text = s.bind["f"], s.design.rewritten(s.match, s.after, s.bind)
    try:
        act, owes = setter(s.design.text, f)
        yield Cond("one action sets $f", True, f"{act}, which loads {', '.join(owes) or 'nothing'}")
    except Refuse as e:
        yield Cond("one action sets $f", False, str(e))
        return
    try:
        use = uses(s.design, text)
    except (Unsupported, SystemExit) as e:
        yield Cond("the actions can be read from the source", None, str(e))
        return
    a = use[act]
    waits = lambda u: any(kind(t) == "ExprRefLocal" and t.name == f for t in u.guard)
    clears = [n for n, u in use.items() if n != act and f in u.writes]
    # later work: what can run while A is still to be done. Not what waits for $f, or for anything else A's guard denies
    later = {n: u for n, u in use.items() if n != act and not opposed(u.guard, a.guard)}

    def cond(text, bad, good=""):
        return Cond(text, not bad, "; ".join(bad) or good)
    yield cond(f"whatever clears $f waits for {act}", [f"{n} clears {f}, but its guard does not have {f}" for n in clears
                                                       if not waits(use[n])], ", ".join(clears))
    yield cond(f"{act} writes no register but $f", [f"{act} also writes {r}" for r in sorted(a.writes - {f})])
    yield cond(f"{act} and the later work share no register but $f",
               [f"{n} writes {r}, which {act} uses" for n, u in later.items() for r in sorted(u.writes & a.names - {f})],
               "later: " + ", ".join(later))
    yield cond("every load tests its channel's room",
               [f"{n} loads {c} without testing {c}.room" for n, u in use.items() for c in u.blind])


def prove(s):
    return prove_overlap(s.design, s.design.text, s.design.rewritten(s.match, s.after, s.bind), s.bind["f"])
