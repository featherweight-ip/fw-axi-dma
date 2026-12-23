"""Shortest period and area of an engine after placement, clock tree, timing repair and global routing (sky130hd, tt, 25C, 1.8V).

  python checks/ppa/place.py [rd] [wr] [rd_cs ...] [--aw 32] [--dw 32] [--tight 1.0] [-v] [--detail]

Designs: rd, wr as they are; _cs with carry_select, _data2 with two entries on the data channels, _both with both;
rd_orig, wr_orig: the original engines (verilog-axi), whose deep buffers become flops here. If the plain
engine is in the list, the others are compared with it run by run; a change counts only if all runs agree on its sign.

run.py makes the netlists, one per `fast` recipe; place.tcl places each at two core utilizations. Recipe and utilization have
no meaning for the design, so the spread over these 10 runs is the noise: compare two designs run by run, not by one number.
The period is the target minus the worst slack, at a target of --tight times the period before placement. Ports count as flops
on the same clock tree. Wires are the global router's estimate; --detail routes one run fully (3 minutes) and prints the period from
extracted wires beside it, with the number of rule violations. No power, corners or signal integrity."""
import argparse
import os
import re
import statistics
import subprocess
from concurrent.futures import ThreadPoolExecutor

import run

TOOL = run.PKG / "openroad-bin/bin/openroad"
UTILS = (35, 55)


def place(net, top, target, util, out, detail=False):
    """{latency, slack, hold, area, util, period} of one netlist."""
    env = dict(os.environ, PDK=str(run.PKG / "openroad-pdk-sky130/sky130hd"), NET=str(net), TOP=top, PERIOD=f"{target:.3f}",
               UTIL=str(util), OUT=str(out), DETAIL=str(int(detail)))
    r = subprocess.run([TOOL, "-no_splash", "-exit", "-threads", "1", run.ROOT / "checks/ppa/place.tcl"], env=env, cwd=run.ROOT,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log = out.with_suffix(".log")
    log.write_text(r.stdout)
    res = {k: float(v) for k, v in re.findall(r"^RESULT (\w+) (\S+)$", r.stdout, re.M)}
    if r.returncode or "util" not in res:
        raise SystemExit(f"openroad failed, see {log}\n" + "\n".join(r.stdout.splitlines()[-4:]))
    return res | {"period": target - res["slack"]}


def sweep(ex, job, syn, tight, clock=None):
    """{(recipe, util): future of place()} of a job of run.measure, whose result is syn. With a clock (ns), that is the target of every
    netlist, and the slow and small recipe `own` takes part."""
    name, *_, top, _, base = job
    d = base / name / (f"clock{clock}" if clock else f"tight{tight}")
    d.mkdir(exist_ok=True)
    return {(r, u): ex.submit(place, base / name / f"{i}.v", top, clock or tight * syn[r][1], u, d / f"{i}_{u}")
            for i, r in enumerate(run.RECIPES) if clock or r != "own" for u in UTILS}


def detail(ex, job, syn, tight):
    name, *_, top, _, base = job
    return ex.submit(place, base / name / "3.v", top, tight * syn["fast 6"][1], 45, base / name / "detail", True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("design", nargs="*", default=["rd", "wr"], metavar="design", help=", ".join(run.DESIGNS))
    p.add_argument("--aw", type=int, default=32)
    p.add_argument("--dw", type=int, default=32)
    p.add_argument("--tight", type=float, default=1.0)
    p.add_argument("--detail", action="store_true")
    p.add_argument("-v", action="store_true")
    a = p.parse_args()
    if bad := [n for n in a.design if n not in run.DESIGNS]:
        p.error(f"no such design: {', '.join(bad)}")
    defs, base = [f"AW={a.aw}", f"DW={a.dw}"], run.OUT / f"place_a{a.aw}d{a.dw}"
    base.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(2) as ex:
        jobs = {n: (n, s, f, f"{s}_eng_top", defs, base) for n, (s, f) in run.make(ex, a.design, defs, base).items()}
        syns = dict(zip(jobs, ex.map(run.measure, jobs.values())))
        todo = {n: (detail if a.detail else sweep)(ex, j, syns[n], a.tight) for n, j in jobs.items()}
        placed = {}
        for n, fs in todo.items():
            syn = syns[n]
            if a.detail:
                r, drc = fs.result(), (base / n / "detail.drc").read_text().count("violation type")
                print(f"{n}: period {r['period'] + r['slack'] - r['estimated']:.3f} ns estimated, {r['period']:.3f} extracted; "
                      f"{drc} rule violations")
                continue
            res = placed[n] = {k: f.result() for k, f in fs.items()}
            med = {k: statistics.median(r[k] for r in res.values()) for k in ("period", "area", "latency")}
            ps = [r["period"] for r in res.values()]
            fast = [syn[r] for r in run.RECIPES if r != "own"]
            print(f"{n}: period {med['period']:.2f} ns ({min(ps):.2f} .. {max(ps):.2f}), before placement "
                  f"{statistics.median(x[1] for x in fast):.2f}; area {med['area']:.0f} um2, before {statistics.median(x[0] for x in fast):.0f}; "
                  f"clock tree {med['latency']:.2f} ns; worst hold slack {min(r['hold'] for r in res.values()):.2f}", flush=True)
            for r in run.RECIPES if a.v else ():
                if r != "own":
                    print(f"  {r:8} before {syn[r][1]:.2f}  placed " + "  ".join(
                        f"{u}%: {res[r, u]['period']:.2f} ns {res[r, u]['area']:.0f}" for u in UTILS))
        for n, res in placed.items():
            if n != n[:2] and n[:2] in placed:
                was = placed[n[:2]]
                print(f"{n} against {n[:2]}, smallest .. largest change over {len(res)} pairs: "
                      f"period ns {run.verdict(was, res, 'period', 2)}; area um2 {run.verdict(was, res, 'area', 0)}")


if __name__ == "__main__":
    main()
