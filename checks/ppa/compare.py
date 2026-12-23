"""One table of hand-written and Zuspec-lowered engines: area, shortest period and cycles, all made here with one flow.

  python checks/ppa/compare.py [design ...] [--dw 32|64] [--unal] [--aw 32] [--side rd|wr] [--bench | --place [--clock <ns> ...]] [-j 2] [-v]
      all of them, nothing kept: 4 min and lowering

Designs: orig (verilog-axi), orig4, orig8 (the same with every FIFO cut
to 4 or 8 entries, from 32; with 2 it loses data), a2gr (the hand RTL of fw-hdl-gpform, read from
FW_HAND), gform (our source, given to yosys directly), both (gform with the rules carry_select and buffer), and lower:<variant>
for each variant of lower.py, such as lower:safe or lower:safe-17a.

Area and period: run.measure, synthesis only, median and range of its `fast` recipes. Cycles: latency.sv and latency_wr.sv, one
engine alone, no stalls. --bench adds the whole DMA in bench/run.py (3 seeds with pauses; +awaitw and +rout=1 for hangs): cycles
summed over the normal runs, and how many runs have the original's trace.
--unal: engines built for unaligned transfers; without it, for aligned ones only.
--side measures one engine only, in half the time: for a lowering option that touches only that one.
--place prints area and period after placement instead (place.py: 5 recipes at 2 utilizations, about 1 min per engine), and compares every
design with the first one run by run; a change counts only if all runs agree on its sign.
--clock 3.0 (with --place, one or more): the area at that clock. Every netlist gets the same target, the small and slow recipe `own`
too (12 runs); the areas, and the comparison with the first design, are of the runs that meet the clock.
A measurement is kept in rundir/ppa/compare/ and reused while its sources and this flow are the same."""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import statistics
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import lower
import place
import run

HAND = Path(os.environ.get("FW_HAND", "/packets/featherweight-hdl/fw-hdl-gpform/explore/axi/logs/t1/A2gr_4_1/c02"))
OUT = run.OUT / "compare"
ALL = ("orig", "orig4", "orig8", "a2gr", "gform", "both", "lower:gform", "lower:pform", "lower:lead", "lower:safe")


def bench():
    """bench/run.py, which has the same module name as run.py here."""
    spec = importlib.util.spec_from_file_location("bench_run", run.ROOT / "bench/run.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def orig(name, side, base, unal=False):
    """The original engine with our pins as one file; its module is renamed, because the bench's shell has the same name."""
    core = (run.PKG / f"verilog-axi/rtl/axi_dma_{side}.v").read_text()
    if depth := name[4:]:
        core, n = re.subn(r"(FIFO_ADDR_WIDTH = )5;", rf"\g<1>{int(depth).bit_length() - 1};", core)
        assert n == {"rd": 1, "wr": 2}[side], n
    if unal:
        core, n = re.subn(r"(parameter ENABLE_UNALIGNED = )0", r"\g<1>1", core)
        assert n == 1, n
    mod = f"axi_dma_{side}"
    text = core.replace(f"module {mod} ", f"module {mod}_core ") + "\n" + \
        (run.ORIG / f"{side}_eng_top.sv").read_text().replace(f"    {mod} #(", f"    {mod}_core #(")
    assert text.count(f"{mod}_core #") == 2
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{side}_eng_top.sv"
    text = text.replace("`resetall", "").replace("`default_nettype none", "")
    f.write_text(text)
    return [f]


def sources(ex, names, aw, dw, base, sides=("rd", "wr"), unal=False):
    """{(design, side): files that replace the G-form's}."""
    res, low = {}, {}
    if "both" in names:
        made = run.make(ex, ["rd_both", "wr_both"], [f"AW={aw}", f"DW={dw}", *["UNAL"] * unal], base)
        res = {("both", s): made[f"{s}_both"][1] for s in ("rd", "wr")}
    with ProcessPoolExecutor(2) as px:
        for n in names:
            for s in sides:
                if n.startswith("lower:"):
                    low[n, s] = px.submit(lower.attempt, (n[6:], s, dw, aw, unal))
                elif n in ("orig", "orig2", "orig4", "orig8"):
                    res[n, s] = orig(n, s, base, unal)
                elif n == "a2gr":    # one text for all widths: it takes them from the types package, ours here
                    d = HAND / f"p.{'eng' if s == 'rd' else 'wr'}{'-u' * unal}-emit"
                    res[n, s] = [d / f"{m}.sv" for m in run.MODS[s]]
                elif n == "gform":
                    res[n, s] = []
        for k, f in low.items():
            _, fs, line = f.result()
            if not fs:
                raise SystemExit(line)
            res[k] = fs
    return res


def key(what, *parts):
    more = {"cycles": ("latency.sv", "latency_wr.sv"), "place": ("place.tcl",)}.get(what, ())
    here = [Path(__file__).parent / f for f in ("run.py", *more)]
    return hashlib.sha256("\0".join([repr(parts[1:]), *(f"{f.name}\0{f.read_text()}" for f in [*here, *parts[0]])]).encode()).hexdigest()


def kept(what, job, f, *opts):
    """The result of f(job), from the last call if nothing it depends on has changed. opts: what else it depends on."""
    name, side, swap, top, defs, base = job
    c, k = base / name / f"{'_'.join(map(str, (what, *opts)))}.json", key(what, run.files(side, swap), top, defs, *opts)
    if c.exists() and (old := json.loads(c.read_text()))["key"] == k:
        return old["result"]
    r = f(job)
    c.parent.mkdir(parents=True, exist_ok=True)
    c.write_text(json.dumps({"key": k, "result": r}))
    return r


def flops(job):
    """Flops of the netlist of recipe fast 6."""
    return len(re.findall(r"^  sky130_fd_sc_hd__e?df\w+ ", (job[-1] / job[0] / "3.v").read_text(), re.M))


def placed(ex, jobs, syn, sides, names, verbose):
    """Print the engines after placement, and every design against the first."""
    med = lambda res, i: statistics.median(r[i] for r in res.values())  # noqa: E731
    for s in sides:
        print(f"\n{s + ', placed':34}{'area um2':>22}{'period ns':>20}{'clock tree':>12}{'worst hold':>12}")
        ref = None
        for n in names:
            before = syn[n, s].result()
            res = kept("place", jobs[n, s],
                       lambda j: {f"{r} {u}%": f.result() for (r, u), f in place.sweep(ex, j, before, 1.0).items()})  # noqa: B023
            ar, per = ([r[i] for r in res.values()] for i in ("area", "period"))
            print(f"{n:34}{med(res, 'area'):8.0f} ({min(ar):.0f}-{max(ar):.0f})"
                  f"{med(res, 'period'):8.2f} ({min(per):.2f}-{max(per):.2f})"
                  f"{med(res, 'latency'):12.2f}{min(r['hold'] for r in res.values()):12.2f}", flush=True)
            for x, r in res.items() if verbose else ():
                print(f"    {x:14}{r['area']:8.0f}{r['period']:7.2f}")
            if ref:
                print(f"    against {names[0]}: area {run.verdict(ref, res, 'area', 0)}; "
                      f"period {run.verdict(ref, res, 'period', 2)}", flush=True)
            ref = ref or res


def clocked(ex, jobs, syn, sides, names, clocks, verbose):
    """Print the area of the engines at each clock, and every design against the first."""
    for s in sides:
        for c in clocks:
            print(f"\n{f'{s}, placed for {c:g} ns':34}{'runs that meet it':>18}{'worst slack':>13}{'smallest um2':>14}{'median um2':>12}")
            ref = None
            for n in names:
                before = syn[n, s].result()
                res = kept("place", jobs[n, s],
                           lambda j: {f"{r} {u}%": f.result() for (r, u), f in place.sweep(ex, j, before, 1.0, c).items()}, c)  # noqa: B023
                met = {x: r for x, r in res.items() if r["slack"] >= 0}
                ar = [r["area"] for r in met.values()]
                print(f"{n:34}{f'{len(met)} of {len(res)}':>18}{min(r['slack'] for r in res.values()):13.2f}"
                      + (f"{min(ar):14.0f}{statistics.median(ar):12.0f}" if ar else f"{'-':>14}{'-':>12}"), flush=True)
                for x, r in res.items() if verbose else ():
                    print(f"    {x:14}{r['area']:8.0f}{r['slack']:7.2f}")
                if ref is not None and (both := ref.keys() & met.keys()):
                    print(f"    against {names[0]}: area {run.verdict({x: ref[x] for x in both}, met, 'area', 0)}, {len(both)} pairs")
                ref = met if ref is None else ref


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("design", nargs="*", default=ALL, metavar="design", help=", ".join(ALL))
    p.add_argument("--aw", type=int, default=32)
    p.add_argument("--dw", type=int, default=32, choices=(32, 64))
    p.add_argument("--unal", action="store_true")
    p.add_argument("--side", choices=("rd", "wr"))
    p.add_argument("--bench", action="store_true")
    p.add_argument("--place", action="store_true")
    p.add_argument("--clock", type=float, nargs="+", metavar="NS", help="with --place: area at this clock period")
    p.add_argument("-j", dest="jobs", type=int, default=2, help="runs at once; 1 to measure rd and wr in two calls side by side")
    p.add_argument("-v", action="store_true", help="also every recipe, with its worst path")
    a = p.parse_args()
    if a.side and a.bench:
        p.error("--bench needs both engines")
    if a.place and a.bench:
        p.error("--place and --bench are separate tables")
    if a.clock and not a.place:
        p.error("--clock needs --place")
    sides = (a.side,) if a.side else ("rd", "wr")
    cfg = f"{a.dw}{'u' * a.unal}"
    defs, base = [f"AW={a.aw}", f"DW={a.dw}", *["UNAL"] * a.unal], OUT / f"a{a.aw}d{cfg}"
    base.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        src = sources(ex, a.design, a.aw, a.dw, base, sides, a.unal)
        jobs = {k: (f"{k[1]}_{k[0].replace(':', '_')}", k[1], src[k], f"{k[1]}_eng_top", defs, base) for s in sides for n in a.design
                for k in [(n, s)]}
        syn = {k: ex.submit(kept, "measure", j, run.measure) for k, j in jobs.items()}
        if a.clock:
            return clocked(ex, jobs, syn, sides, a.design, a.clock, a.v)
        if a.place:
            return placed(ex, jobs, syn, sides, a.design, a.v)
        lat = {k: ex.submit(kept, "cycles", j, run.cycles) for k, j in jobs.items()}
        if a.bench:
            b = bench()
            runs = {n: ex.submit(b.one, "gform", f"dw{cfg}", [1, 2, 3], strict=True, aw=a.aw,
                                 swap=[*src[n, "rd"], *src[n, "wr"]]) for n in a.design}
            ref = b.one("orig", f"dw{cfg}", [1, 2, 3], strict=True, aw=a.aw)
        print(f"AW={a.aw} DW={a.dw}{', unaligned' * a.unal}, synthesis only, no placement. Median (range) of {len(run.KS)} fast recipes")
        for s in sides:
            heads = [" ".join(x[:-1]) for x in lat[a.design[0], s].result()]
            print(f"\n{s:16}{'area um2':>23}{'flops':>7}{'period ns':>20}" + "".join(f"{h:>17}" for h in heads))
            for n in a.design:
                r = syn[n, s].result()
                col = [[r[x][i] for x in run.RECIPES if x != "own"] for i in (0, 1)]
                print(f"{n:16}{statistics.median(col[0]):8.0f} ({min(col[0]):.0f}-{max(col[0]):.0f}){flops(jobs[n, s]):7}"
                      f"{statistics.median(col[1]):8.2f} ({min(col[1]):.2f}-{max(col[1]):.2f})"
                      + "".join(f"{x[-1]:>17}" for x in lat[n, s].result()))
                for x, (ar, per, path) in r.items() if a.v else ():
                    print(f"    {x:9}{ar:8.0f}{per:7.2f}  {path}")
        if a.bench:
            total = lambda rows: sum(r[5] for r in rows if r[3] == b.NORMAL)  # noqa: E731
            print(f"\nwhole DMA in the bench; the original as it is: {total(ref)} cycles")
            for n, f in runs.items():
                rows = f.result()
                ok = [r[4] and r[7].read_bytes() == o[7].read_bytes() for r, o in zip(rows, ref)]
                bad = sorted({f"{r[3]} {r[6]}" for r, k in zip(rows, ok) if not k})
                print(f"{n:16}{total(rows):8} cycles {total(rows) / total(ref):5.2f}  {sum(ok)}/{len(ok)} equal  {'; '.join(bad)[:150]}")


if __name__ == "__main__":
    main()
