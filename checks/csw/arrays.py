"""The arbiters and the router with arrays of channels (`model/system/ar_arb.sv`, `aw_arb.sv`, `r_route.sv`) alone, with N channels: C against RTL,
and synthesis.

    python checks/csw/arrays.py [2 3 8 ..] [--seed N] [--stall N ..] [--mutants] [--synth]

The blocks stand side by side in a small top that this file writes, with every channel at pins; the router is there twice, for R and for B.
Each N is run
- in every clock, as in `gform.py`. What leaves in the first pass is also compared with the input: each channel's requests in their order with its
  number, the W beats of each burst together and in the order of the AWs, each answer at the channel it names.
- in runs, as in `gruns.py`: the items of each channel, not the order in which the arbiters mix them.
  With `--stall 0` every input of the RTL always has a request, so there they must take turns exactly.
`--mutants` (with 8 channels) plants bugs in both sides, which only the comparison with the input can show, and in the C in runs.
`--synth` reads the same top with yosys: no driver conflicts, no latches, and with N = 2 the cells and flops beside those of the blocks written by
hand for two (`ar_arb2.sv`, `r_route2.sv`). Output: `rundir/csw/arrays/`."""
import argparse
import random
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import gform
import gruns
import pform
import system
from pform import AW, ENGINES, ROOT, items, run_c, run_rtl

OUT = ROOT / "rundir/csw/arrays"
CHW, DW = 3, 32
FILES = ["rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv", "system/ar_arb.sv", "system/aw_arb.sv",
         "system/r_route.sv"]
MUTANTS = {
    **system.ARRAYS,
    "arbiter-turn": ("ar_arb.sv", r"idx_t'\(N - 1\) \? '0", "idx_t'(N - 2) ? '0"),
    "arbiter-order": ("ar_arb.sv", r"last <= idx_t'\(k\);", ""),
    "arbiter-last-input": ("ar_arb.sv", r"`TAKE\(7\)", ""),
    "router-last-output": ("r_route.sv", r"`GIVE\(7\)", ""),
    "write-id": ("aw_arb.sv", r"CHW'\(FIRST \+ k\), aw", "CHW'(FIRST + (k == 1 && aw[k % N].item.len == 3 ? 0 : k)), aw"),
    "write-turn": ("aw_arb.sv", r"idx_t'\(N - 1\) \? '0", "idx_t'(N - 2) ? '0"),
    "write-order": ("aw_arb.sv", r"last <= idx_t'\(k\);", "last <= idx_t'(k) ^ idx_t'(aw[k % N].item.len == 3);"),
    "write-early-end": ("aw_arb.sv", r"if \(w\[k % N\]\.item\.last\) run", "if (w[k % N].item.last || w[k % N].item.data[6:0] == 5) run"),
    "write-no-end": ("aw_arb.sv", r"if \(w\[k % N\]\.item\.last\) run", "if (w[k % N].item.last && w[k % N].item.data[6:0] != 5) run"),
    "write-mixed": ("aw_arb.sv", r"o_w\.load\(w\[k % N\]\.item\)", "o_w.load(w[0].has ? w[0].item : w[k % N].item)"),
}
TURN = {"arbiter-order"}        # any order is right for the items of one channel: only the clocks show it, with the bug in the C alone


def top(n, hand=False):
    """The top with ``n`` channels; ``hand``: with the blocks for two."""
    pins, body = [], []
    for name, t, out in [*((f"ar[{k}]", "rd_ar_t", 0) for k in range(n)), ("mem_ar", "sys_ar_t", 1), ("mem_r", "sys_r_t", 0),
                         *((f"r[{k}]", "rd_r_t", 1) for k in range(n)),
                         *((f"aw[{k}]", "wr_aw_t", 0) for k in range(n)), *((f"w[{k}]", "wr_w_t", 0) for k in range(n)),
                         ("mem_aw", "sys_aw_t", 1), ("mem_w", "wr_w_t", 1), ("mem_b", "sys_b_t", 0), *((f"b[{k}]", "wr_b_t", 1) for k in range(n))]:
        p, (there, back) = re.sub(r"\W", "", name), ("output", "input") if out else ("input", "output")
        pins += [f"{there} logic {p}_valid", f"{back} logic {p}_ready", f"{there} {t} {p}_data"]
        body.append(f"assign {p}_valid = {name}.valid; assign {p}_data = {name}.data; assign {name}.ready = {p}_ready;" if out else
                    f"assign {name}.valid = {p}_valid; assign {name}.data = {p}_data; assign {p}_ready = {name}.ready;")
    a, r = ("ar_arb2", "r_route2") if hand else (f"ar_arb #(.N({n}))", f"r_route #(.N({n}))")
    i, o, b = (", ".join(f".{x}{k}({c}[{k}])" for k in range(2)) if hand else f".{x}({c})" for x, c in (("i", "ar"), ("o", "r"), ("o", "b")))
    chans = [f"rv_if #(.T({t}), .{'GET' if out else 'PUT'}_TASK(0)) {c}{size} (clk, rst);" for c, t, out, size in (
        ("ar", "rd_ar_t", 0, f"[{n}]"), ("mem_ar", "sys_ar_t", 1, ""), ("mem_r", "sys_r_t", 0, ""), ("r", "rd_r_t", 1, f"[{n}]"),
        ("aw", "wr_aw_t", 0, f"[{n}]"), ("w", "wr_w_t", 0, f"[{n}]"), ("mem_aw", "sys_aw_t", 1, ""), ("mem_w", "wr_w_t", 1, ""),
        ("mem_b", "sys_b_t", 0, ""), ("b", "wr_b_t", 1, f"[{n}]"))]
    return "\n    ".join([f"module arrays{n}\n    import rd_eng_top_types_pkg::*;\n    import wr_eng_top_types_pkg::*;\n    import sys_types_pkg::*;\n(\n"
                          "    input logic clk, input logic rst,", ",\n    ".join(pins) + "\n);", *chans, *body,
                          f"{a} arb (.clk(clk), .rst(rst), {i}, .o(mem_ar));", f"{r} route (.clk(clk), .rst(rst), .i(mem_r), {o});",
                          f"aw_arb #(.N({n})) warb (.clk(clk), .rst(rst), .aw(aw), .w(w), .o_aw(mem_aw), .o_w(mem_w));",
                          f"{r} answer (.clk(clk), .rst(rst), .i(mem_b), {b});"]) + "\nendmodule\n"


def engine(n):
    """Makes `pform.ENGINES` know the top with ``n`` channels; returns the name of its configuration."""
    f = OUT / f"arrays{n}.sv"
    f.write_text(top(n))

    def stimulus(rng, dw, unal, count=400):
        x = {f"ar[{k}]": [rng.getrandbits(AW + 8) for _ in range(count)] for k in range(n)}
        beats = []
        while len(beats) < count * n:       # bursts, and single beats
            ch = rng.randrange(n)
            beats += [ch << dw + 2 | rng.getrandbits(dw + 2) for _ in range(rng.choice((1, 1, 2, 8)))]
        x["mem_r"] = beats
        for k in range(n):
            lens = [rng.choice((0, 0, 1, 3, 7, rng.randrange(16))) for _ in range(count // 4)]
            x[f"aw[{k}]"] = [rng.getrandbits(AW) << 8 | v for v in lens]
            x[f"w[{k}]"] = [rng.getrandbits(dw + dw // 8) << 1 | (b == v) for v in lens for b in range(v + 1)]
        x["mem_b"] = [rng.getrandbits(CHW + 2) % (n << 2) for _ in range(count)]
        return x

    ENGINES[f"arr{n}"] = dict(top=f"arrays{n}", stimulus=stimulus, beats=["mem_r", "mem_w", *(f"{c}[{k}]" for c in "rw" for k in range(n))], files=[*FILES, str(f)])
    return f"arr{n}-{DW}"


def contents(d, n, ext, turns):
    """What is wrong with the items that left, by the input in folder ``d``."""
    read, write, w, bad = items(d / f"mem_ar.{ext}"), items(d / f"mem_aw.{ext}"), items(d / f"mem_w.{ext}"), []
    burst = {k: [] for k in range(1 << CHW)}        # the W beats that left, by the channel of the AW they belong to
    for v in write:
        burst[v >> AW + 8] += w[:(v & 255) + 1]
        w = w[(v & 255) + 1:]
    if w:
        bad.append(f"{len(w)} W beats without an AW")
    of = lambda k, x, bits: [v & (1 << bits) - 1 for v in x if v >> bits == k]
    for k in range(n):
        for what, want, have in ((f"requests of {k}", items(d / f"ar[{k}].in"), of(k, read, AW + 8)),
                                 (f"beats of {k}", of(k, items(d / "mem_r.in"), DW + 2), items(d / f"r[{k}].{ext}")),
                                 (f"AWs of {k}", items(d / f"aw[{k}].in"), of(k, write, AW + 8)), (f"W beats of {k}", items(d / f"w[{k}].in"), burst[k]),
                                 (f"answers of {k}", of(k, items(d / "mem_b.in"), 2), items(d / f"b[{k}].{ext}"))):
            if want != have or not want:
                bad.append(f"{what}: {len(have)} of {len(want)}, or not the same")
    for what, got in (("request", read), ("AW", write)):
        if turns and (i := next((i for i, v in enumerate(got) if v >> AW + 8 != i % n), None)) is not None:
            bad.append(f"turns: {what} {i} is of channel {got[i] >> AW + 8}, not {i % n}")
    return bad


def clocks(n, a, stall, edit=None, sub="same"):
    name, o = f"arr{n}-{DW}", argparse.Namespace(buf=1, seed=a.seed)
    x, design = gform.prepare(name, o, f"{sub}-{stall}"), gform.GDesign(name, edit, RV_BUF=1)
    bad, count = gform.run(x, gform.build_rtl(name, design, 1, None if sub in TURN else edit), design, a.seed, stall, edit)
    return bad or contents(x, n, "out", False), count


def runs(n, a, stall, edit=None, sub="same"):
    name, o, bad = f"arr{n}-{DW}", argparse.Namespace(buf=1, seed=a.seed), []
    design = gruns.RunDesign(name, room={})
    base = gruns.prepare(name, o, f"rtl-{sub}-{stall}")
    bad = [f"RTL: {b}" for b in run_rtl(base, pform.build_rtl(name, design), a.seed, stall)]
    rtl = {c.name: items(base / f"{c.name}.rtl") for c in design.channels}
    bad += [f"RTL: {b}" for b in contents(base, n, "rtl", not stall)]
    for room in (0, 64):
        x = gruns.prepare(name, o, f"room{room}-{sub}-{stall}")
        design = gruns.RunDesign(name, edit, room={b: room for b in ENGINES[f"arr{n}"]["beats"]})
        why = run_c(x, design, [], a.seed, stall, edit)
        bad += [f"room {room}: {b}" for b in why + system.difference(design, rtl, x, ["mem_w"])[0] + contents(x, n, "c", False)]
        if edit and bad:
            break           # caught: the other room would only show it again
    return bad, {c: len(v) for c, v in rtl.items()}


def synth(n, hand=False):
    """(cells, flip-flop bits) of the top after synthesis; stops if yosys finds a conflict or a latch."""
    d = OUT / f"synth{n}{'-hand' if hand else ''}"
    d.mkdir(exist_ok=True)
    (d / "top.sv").write_text(top(n, hand))
    fs = [ROOT / "model" / f for f in [*FILES, *(["system/ar_arb2.sv", "system/r_route2.sv"] if hand else [])]]
    (d / "run.ys").write_text(f"read_slang -DRV_IF_NO_ASSERT -DSYNTHESIS -DDW={DW} -DAW={AW} {' '.join(map(str, fs))} {d}/top.sv --top arrays{n}\n"
                              f"hierarchy -check -top arrays{n}\nproc\nflatten\ncheck -assert\nselect -assert-none t:$dlatch t:$adlatch\n"
                              f"synth -flatten -top arrays{n}\ncheck -assert\ntee -o {d}/stat stat\n")
    r = subprocess.run(["yosys", "-Q", d / "run.ys"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (d / "log").write_text(r.stdout)
    if r.returncode:
        raise SystemExit(f"yosys: {d}/log\n" + "\n".join(r.stdout.splitlines()[-6:]))
    stat = (d / "stat").read_text()
    return int(re.search(r"(\d+)\s+(?:\S+\s+)?cells", stat)[1]), sum(int(x) for x in re.findall(r"(\d+)\s+\$_\w*DFF\w*_", stat))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("n", type=int, nargs="*", default=[2, 3, 8])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--stall", type=int, nargs="+", default=[30, 0], help="how often a pin stalls, in percent")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--synth", action="store_true")
    a = ap.parse_args()
    for d in (OUT, gform.OUT, gruns.OUT, pform.OUT):
        d.mkdir(parents=True, exist_ok=True)
    failed = False
    with ThreadPoolExecutor(2) as ex:
        names = [engine(n) for n in a.n]
        # each build once, before the runs that share it
        list(ex.map(lambda x: gform.build_rtl(x, gform.GDesign(x, RV_BUF=1), 1), names))
        list(ex.map(lambda x: pform.build_rtl(x, gruns.RunDesign(x, room={})), names))
        jobs = [(f"{n} channels, {f.__name__}, stall {s}", ex.submit(f, n, a, s)) for n in a.n for f in (clocks, runs) for s in a.stall]
        for what, f in jobs:
            bad, count = f.result()
            failed |= bool(bad)
            print(f"{what}: " + ("; ".join(bad[:3]) or f"same, {count.get('mem_ar', '?')} requests, {count.get('mem_r', '?')} beats; "
                                  f"{count.get('mem_aw', '?')} AWs, {count.get('mem_w', '?')} beats"))
        if a.mutants and 8 in a.n:
            n = 8           # the last input and output are among the bugs
            jobs = [(m, f, ex.submit(f, n, a, 0, edit, m)) for m, edit in MUTANTS.items() for f in (clocks, runs) if f is clocks or m not in TURN]
            for m, f, r in jobs:
                bad = r.result()[0]
                # in both sides: the clocks are the same, so the input must show it
                ok = bool(bad) and (f is runs or (": RTL " in bad[0]) == (m in TURN))
                failed |= not ok
                print(f"planted {m}, {f.__name__}: " + (f"caught: {bad[0].strip()[:110]}" if ok else f"NOT CAUGHT {bad[:1]}"))
        if a.synth:
            jobs = [(f"{n} channels{', by hand' if h else ''}", ex.submit(synth, n, h)) for n, h in [*((n, False) for n in a.n), *([(2, True)] if 2 in a.n else [])]]
            for what, f in jobs:
                print("synthesis, %s: %d cells, %d of them flip-flops" % (what, *f.result()))
    return failed


if __name__ == "__main__":
    sys.exit(main())
