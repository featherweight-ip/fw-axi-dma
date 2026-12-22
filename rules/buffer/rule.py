"""Give channel $chan buffers of BUF items: one on each side that has a buffer, none on a side that is pins."""
import re

from check import Cond
from fifo import channel, prove_fifo

TITLE = "a channel holds more items, or fewer"
PARAMS = {"BUF": 2}
EFFECT = {"waits": "same", "buffers": "$chan holds BUF items for each side that has a buffer"}
ASSUMES = ["no item depends on timing: a module's items are the same whenever its channels are ready",
           "no module loads or pops while in reset, or twice in one cycle",
           "progress of the engine is not proved: run the hang check on the rewritten engine, above all with fewer items"]


def bind(s):
    p = re.sub(r"\s*,?\s*\.BUF\s*\((?:[^()]|\([^()]*\))*\)", "", s.bind["p"]).strip().removeprefix(",").strip()
    return {"params": p + (", " if p else "") + f".BUF({s.params['BUF']})"}


def conditions(s):
    n, ch = s.params["BUF"], channel(s.design, s.bind["chan"])
    yield Cond("BUF is a power of two, 1 or more", isinstance(n, int) and n > 0 and n & (n - 1) == 0,
               f"{n}; the G-form cannot use a channel without a buffer, and the counters wrap at a power of two")
    yield Cond("$chan is a channel of the engine's top", None if ch is None else True)
    if ch is not None:
        yield Cond("the size changes", ch.buf != n, f"{ch.buf} -> {n}")


def prove(s):
    return prove_fifo(s)
