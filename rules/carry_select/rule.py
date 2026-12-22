"""Split a long adder: add bits [K-1:0] in two parts, and only increment the bits above K."""
from check import Cond, prove_comb

TITLE = "split a long adder whose second operand is small"
PARAMS = {"K": 13, "S": 6}      # $b < 2^K; the carry is selected at bit S
EFFECT = {"waits": "same", "buffers": "same"}


def bind(s):
    return {"W": s.widths["r"][0]}


def conditions(s):
    W, K, S = s.bind["W"], s.bind["K"], s.bind["S"]
    yield Cond("0 < S < K < W", 0 < S < K < W, f"S={S}, K={K}, W={W}")
    yield Cond("$a and $b are unsigned", not (s.widths["a"][1] or s.widths["b"][1]), "from their types")
    w = s.widths["b"][0]
    yield Cond(f"$b < 2^{K}", True if w <= K else None,
               f"$b has {w} bits" + ("" if w <= K else "; no proof from the source yet"))


def prove(s):
    return prove_comb(s, out="r", inputs=["a", "b"], assume="($b >> $K) == 0")
