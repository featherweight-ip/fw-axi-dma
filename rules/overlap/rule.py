"""Let action $b start before the action that sets $f is done: drop $f from its guard."""
from check import Cond
from stream import prove_overlap, setter, Refuse

TITLE = "two steps that ran one after the other run together"
EFFECT = {"waits": "$b and what follows it no longer come after the action that sets $f", "buffers": "same"}
ASSUMES = ["the environment's items do not depend on timing, or on the order between channels",
           "the file obeyed the channel rules (never pops an empty channel) before the rewrite",
           "progress is not proved: run the hang check on the rewritten engine"]


def conditions(s):
    try:
        act, owes = setter(s.design.text, s.bind["f"])
        yield Cond("one action sets $f", True, f"{act}, which loads {', '.join(owes) or 'nothing'}")
    except Refuse as e:
        yield Cond("one action sets $f", False, str(e))


def prove(s):
    return prove_overlap(s.design, s.design.text, s.design.rewritten(s.match, s.after, s.bind), s.bind["f"])
