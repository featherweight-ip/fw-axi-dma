"""Split a long adder: add bits [K-1:0] in two parts, and only increment the bits above K."""
from check import PROVED, FAILED, Cond, prove_at, prove_comb

TITLE = "split a long adder whose second operand is small"
PARAMS = {"K": 13, "S": 6}      # $b < 2^K; the carry is selected at bit S
EFFECT = {"waits": "same", "buffers": "same"}
SMALL = "($b >> $K) == 0"       # asked of the design, then assumed by the proof: one text for both


def bind(s):
    return {"W": s.widths["r"][0]}


def conditions(s):
    W, K, S = s.bind["W"], s.bind["K"], s.bind["S"]
    yield Cond("0 < S < K < W", 0 < S < K < W, f"S={S}, K={K}, W={W}")
    yield Cond("$a and $b are unsigned", not (s.widths["a"][1] or s.widths["b"][1]), "from their types")
    w = s.widths["b"][0]
    if w <= K:
        yield Cond(f"$b < 2^{K}", True, f"$b has {w} bits")
    else:
        p = prove_at(s, SMALL)
        yield Cond(f"$b < 2^{K}", {PROVED: True, FAILED: False}.get(p.status), f"{p.what}: {p.status}, {p.detail}")


def prove(s):
    return prove_comb(s, out="r", inputs=["a", "b"], assume=SMALL)
