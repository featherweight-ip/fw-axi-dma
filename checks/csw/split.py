"""The blocks that send the requests of one channel to one of several memories (`model/system/rd_split.sv`, `wr_split.sv`) alone, with 2 and 4
memories: C against RTL, and synthesis.

    python checks/csw/split.py [2 4] [--seed N] [--stall N ..] [--mutants] [--synth]

Both blocks stand side by side in a small top that this file writes. The memories are stand-ins (`echo.sv`): each answers a burst after a delay from
a pin, 0 to 60 clocks, and in its answer names itself and the address, so an answer that overtakes another shows. A tenth of the addresses are in no memory.
Each number of memories is run in every clock, as in `gform.py`, and in runs, as in `gruns.py`; what leaves is also compared with the input, which
says all of it: so in runs both sides are compared with that.
`--mutants` (with 4 memories) plants bugs in both sides, which only the comparison with the input can show, and in the C in runs.
`--synth` reads the top with yosys: no driver conflicts, no latches. Output: `rundir/csw/split/`."""
import argparse
import random
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import gform
import gruns
import pform
from pform import AW, ENGINES, ROOT, items, run_c, run_rtl

OUT = ROOT / "rundir/csw/split"
MEM_AW, DW = 16, 32
FILES = ["rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/rd_split.sv", "system/wr_split.sv", str(ROOT / "checks/csw/echo.sv")]
WAITS = r"\(at == idx_t'\(k\) \|\| none\) && "
MUTANTS = {
    "read-no-wait": ("rd_split.sv", WAITS, ""),
    "read-one-early": ("rd_split.sv", r"none = sent == got", "none = cnt_t'(sent - got) <= cnt_t'(1)"),
    "read-count": ("rd_split.sv", r"\+ cnt_t'\(q\.len\) \+ cnt_t'\(1\)", "+ cnt_t'(q.len)"),
    "read-no-limit": ("rd_split.sv", r"free = .*?;", "free = 1'b1;"),
    "read-place": ("rd_split.sv", r"< M \? idx_t'\(q\.addr >> MEM_AW\)", "< M - 1 ? idx_t'(q.addr >> MEM_AW)"),
    "read-outside": ("rd_split.sv", r"\(q\.addr >> MEM_AW\) < M \?", "1'b1 ?"),
    "read-last-memory": ("rd_split.sv", r"`MEMORY\(3\)", ""),
    "write-no-wait": ("wr_split.sv", WAITS, ""),
    "write-wait-beats": ("wr_split.sv", r"none = sent == got", "none = sent == ended"),
    "write-early-beats": ("wr_split.sv", r"w\.has && due", "w.has"),
    "write-place": ("wr_split.sv", r"< M \? idx_t'\(q\.addr >> MEM_AW\)", "< M - 1 ? idx_t'(q.addr >> MEM_AW)"),
    "write-outside": ("wr_split.sv", r"\(q\.addr >> MEM_AW\) < M \?", "1'b1 ?"),
    "write-last-memory": ("wr_split.sv", r"`MEMORY\(3\)", ""),
}


def top(m):
    """The top with ``m`` memories."""
    pins, body, chans = [], [], []
    outer = [("ar", "rd_ar_t", 0), ("r", "rd_r_t", 1), ("aw", "wr_aw_t", 0), ("w", "wr_w_t", 0), ("b", "wr_b_t", 1),
             *((f"{p}{k}", "logic [7:0]", 0) for p in ("rpace", "wpace") for k in range(m)), *((f"log{k}", "log_t", 1) for k in range(m))]
    for name, t, out in outer:
        there, back = ("output", "input") if out else ("input", "output")
        pins += [f"{there} {t} {name}_data", f"{there} logic {name}_valid", f"{back} logic {name}_ready"]
        body.append(f"assign {name}_valid = {name}.valid; assign {name}_data = {name}.data; assign {name}.ready = {name}_ready;" if out else
                    f"assign {name}.valid = {name}_valid; assign {name}.data = {name}_data; assign {name}_ready = {name}.ready;")
        chans.append(f"rv_if #(.T({t}), .{'GET' if out else 'PUT'}_TASK(0)) {name} (clk, rst);")
    chans += [f"rv_if #(.T({t})) m_{c}{k} (clk, rst);" for k in range(m) for c, t in (("ar", "rd_ar_t"), ("r", "rd_r_t"), ("aw", "wr_aw_t"), ("w", "wr_w_t"), ("b", "wr_b_t"))]
    rd = "".join(f", .o_ar{k}(m_ar{k}), .i_r{k}(m_r{k})" for k in range(m))
    wr = "".join(f", .o_aw{k}(m_aw{k}), .o_w{k}(m_w{k}), .i_b{k}(m_b{k})" for k in range(m))
    echo = [f"echo_rd #(.PLACE({k})) rmem{k} (.clk(clk), .rst(rst), .ar(m_ar{k}), .pace(rpace{k}), .r(m_r{k}));\n"
            f"    echo_wr #(.PLACE({k})) wmem{k} (.clk(clk), .rst(rst), .aw(m_aw{k}), .w(m_w{k}), .pace(wpace{k}), .b(m_b{k}), .log(log{k}));" for k in range(m)]
    return "\n    ".join([f"module split{m}\n    import rd_eng_top_types_pkg::*;\n    import wr_eng_top_types_pkg::*;\n    import echo_pkg::*;\n(\n"
                          "    input logic clk, input logic rst,", ",\n    ".join(pins) + "\n);", *chans, *body,
                          f"rd_split rd (.clk(clk), .rst(rst), .ar(ar), .r(r){rd});", f"wr_split wr (.clk(clk), .rst(rst), .aw(aw), .w(w), .b(b){wr});",
                          *echo]) + "\nendmodule\n"


def place(addr, m):
    return addr >> MEM_AW if addr >> MEM_AW < m else 0


def engine(m):
    """Makes `pform.ENGINES` know the top with ``m`` memories."""
    f = OUT / f"split{m}.sv"
    f.write_text(top(m))

    def stimulus(rng, dw, unal, count=500):
        def addresses():
            at, out = 0, []
            while len(out) < count:         # some requests in a row to the same memory
                at = rng.randrange(m) if rng.random() < .9 else rng.choice((m, m + 1, 2 * m, 1 << AW - MEM_AW - 1, (1 << AW - MEM_AW) - 1))
                out += [at << MEM_AW | rng.getrandbits(MEM_AW) for _ in range(rng.choice((1, 1, 2, 5)))]
            return out[:count]
        x, long = {}, 0
        x["ar"] = []
        for i, a in enumerate(addresses()):
            long = 8 if i % 100 == 50 else max(long - 1, 0)         # a few longest bursts in a row to one memory: the limit
            x["ar"].append((1 << MEM_AW | a % (1 << MEM_AW)) << 8 | 255 if long else a << 8 | rng.choice((0, 0, 1, 3, 15)))
        lens = [rng.choice((0, 0, 1, 3, 15)) for _ in range(count)]
        x["aw"] = [a << 8 | v for a, v in zip(addresses(), lens)]
        x["w"] = [rng.getrandbits(dw + dw // 8) << 1 | (b == v) for v in lens for b in range(v + 1)]
        for p, c in (("rpace", "ar"), ("wpace", "aw")):
            for k in range(m):              # one for each burst that comes there
                x[f"{p}{k}"] = [rng.choice((0, 0, 0, 3, 10, 60)) for v in x[c] if place(v >> 8, m) == k]
        return x

    ENGINES[f"split{m}"] = dict(top=f"split{m}", defines={f"MEM{m}": 1}, stimulus=stimulus, beats=["r", "w", *(f"log{k}" for k in range(m))],
                                files=[*FILES, str(f)])
    return f"split{m}-{DW}"


def contents(d, m, ext):
    """What is wrong with the items that left, by the input in folder ``d``."""
    x = {c: items(d / f"{c}.in") for c in ("ar", "aw", "w")}
    data = [(place(v >> 8, m) << 28 | (v >> 8) + i & (1 << 28) - 1) << 2 | ((v >> 8) + i >> 2 & 3) for v in x["ar"] for i in range((v & 255) + 1)]
    want, w = {"r": data, "b": [v >> 10 & 3 for v in x["aw"]], **{f"log{k}": [] for k in range(m)}}, iter(x["w"])
    for v in x["aw"]:
        want[f"log{place(v >> 8, m)}"] += [v << DW + DW // 8 + 1 | next(w) for _ in range((v & 255) + 1)]
    bad = []
    for c, y in want.items():
        have = items(d / f"{c}.{ext}")
        if y != have or not y:
            i = next((i for i, (p, q) in enumerate(zip(y, have)) if p != q), min(len(y), len(have)))
            bad.append(f"{c}: {len(have)} of {len(y)} items, not as asked from item {i} on")
    return bad


def clocks(m, a, stall, edit=None, sub="same"):
    name, o = f"split{m}-{DW}", argparse.Namespace(buf=1, seed=a.seed)
    x, design = gform.prepare(name, o, f"{sub}-{stall}"), gform.GDesign(name, edit, RV_BUF=1)
    bad, count = gform.run(x, gform.build_rtl(name, design, 1, edit), design, a.seed, stall, edit)
    return bad or contents(x, m, "out"), count


def runs(m, a, stall, edit=None, sub="same"):
    name, o = f"split{m}-{DW}", argparse.Namespace(buf=1, seed=a.seed)
    design = gruns.RunDesign(name, room={})
    base = gruns.prepare(name, o, f"rtl-{sub}-{stall}")
    bad = [f"RTL: {b}" for b in run_rtl(base, pform.build_rtl(name, design), a.seed, stall)]
    rtl = {c.name: items(base / f"{c.name}.rtl") for c in design.channels}
    bad += [f"RTL: {b}" for b in contents(base, m, "rtl")]
    for room in (0, 64):
        x = gruns.prepare(name, o, f"room{room}-{sub}-{stall}")
        design = gruns.RunDesign(name, edit, room={b: room for b in ENGINES[f"split{m}"]["beats"]})
        why = run_c(x, design, [], a.seed, stall, edit)
        bad += [f"room {room}: {b}" for b in why + contents(x, m, "c")]
        if edit and bad:
            break           # caught: the other room would only show it again
    return bad, {c: len(v) for c, v in rtl.items()}


def synth(m):
    """(cells, flip-flop bits) of the top, stand-ins included; stops if yosys finds a conflict or a latch."""
    d = OUT / f"synth{m}"
    d.mkdir(exist_ok=True)
    fs = [ROOT / "model" / f for f in ENGINES[f"split{m}"]["files"]]
    (d / "run.ys").write_text(f"read_slang -DRV_IF_NO_ASSERT -DSYNTHESIS -DMEM{m} -DDW={DW} -DAW={AW} {' '.join(map(str, fs))} --top split{m}\n"
                              f"hierarchy -check -top split{m}\nproc\nflatten\ncheck -assert\nselect -assert-none t:$dlatch t:$adlatch\n"
                              f"synth -flatten -top split{m}\ncheck -assert\ntee -o {d}/stat stat\n")
    r = subprocess.run(["yosys", "-Q", d / "run.ys"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (d / "log").write_text(r.stdout)
    if r.returncode:
        raise SystemExit(f"yosys: {d}/log\n" + "\n".join(r.stdout.splitlines()[-6:]))
    stat = (d / "stat").read_text()
    return int(re.search(r"(\d+)\s+(?:\S+\s+)?cells", stat)[1]), sum(int(x) for x in re.findall(r"(\d+)\s+\$_\w*DFF\w*_", stat))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("m", type=int, nargs="*", default=[2, 4])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--stall", type=int, nargs="+", default=[30, 0], help="how often a pin stalls, in percent")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--synth", action="store_true")
    a = ap.parse_args()
    for d in (OUT, gform.OUT, gruns.OUT, pform.OUT):
        d.mkdir(parents=True, exist_ok=True)
    failed = False
    with ThreadPoolExecutor(2) as ex:
        names = [engine(m) for m in a.m]
        # each build once, before the runs that share it
        list(ex.map(lambda x: gform.build_rtl(x, gform.GDesign(x, RV_BUF=1), 1), names))
        list(ex.map(lambda x: pform.build_rtl(x, gruns.RunDesign(x, room={})), names))
        jobs = [(f"{m} memories, {f.__name__}, stall {s}", ex.submit(f, m, a, s)) for m in a.m for f in (clocks, runs) for s in a.stall]
        for what, f in jobs:
            bad, count = f.result()
            failed |= bool(bad)
            print(f"{what}: " + ("; ".join(bad[:3]) or f"same, {count.get('ar', '?')} requests, {count.get('r', '?')} beats; {count.get('aw', '?')} AWs, {count.get('w', '?')} beats"))
        if a.mutants and 4 in a.m:
            jobs = [(n, f, ex.submit(f, 4, a, 0, edit, n)) for n, edit in MUTANTS.items() for f in (clocks, runs)]
            for n, f, r in jobs:
                bad = r.result()[0]
                failed |= not bad
                print(f"planted {n}, {f.__name__}: " + (f"caught: {bad[0].strip()[:110]}" if bad else "NOT CAUGHT"))
        if a.synth:
            for m, f in [(m, ex.submit(synth, m)) for m in a.m]:
                print("synthesis, %d memories: %d cells, %d of them flip-flops" % (m, *f.result()))
    return failed


if __name__ == "__main__":
    sys.exit(main())
