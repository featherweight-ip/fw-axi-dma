"""How much faster the C of a copy system is than a system made only of verilog-axi: its DMAs and its crossbar, unmodified.

    python checks/csw/pure.py [copy8m4-32 copy8m4-64u ..] [--turns N] [--only c-gpr orig ..]

`orig` of `speed.py` has the engines of verilog-axi between OUR arbiters, routers and memories. Here the reference is the simulator of
`bench/sizing`, which has none of our modules. Its jobs are 4 KB blocks, each channel from one memory to the next, aligned.
So the jobs of the two sides differ, and a beat is the unit: one word read, moved and written. The programs run one at a time and take turns,
because the speed of a busy host changes. Shown: ns per beat, best / median, and the ratio of the medians.

It builds nothing. First, for 8 channels, 4 memories and 32 bits (N M DW and 0, no pause between blocks):
    bash bench/sizing/run.sh rtl "8 4 32 0"
    python checks/csw/speed.py copy8m4-32 --buf 2 --copies 1 --only orig c-gpr

`--pause 5000`: every channel waits so many clocks between its jobs, on both sides. The last number of `run.sh` and `--pause` of `speed.py` must be the same.
`--inputs blocks`: the jobs of `bench/sizing` in our system too; build the input with `speed.py --inputs blocks`."""
import argparse
import re
import shutil
import subprocess
from statistics import median

import speed
from pform import ROOT, config


def newest(what, found):
    found = sorted(found, key=lambda p: p.stat().st_mtime)
    if not found:
        raise SystemExit(f"{what} is not built, see the top of this file")
    return found[-1]


def pure(exe, dw, clocks=100000):
    """(ns per beat, beats per clock) of the best of three rounds."""
    copy = exe.with_name("turn")
    shutil.copy(exe, copy)
    out = subprocess.run([copy, str(clocks)], capture_output=True, text=True, check=True).stdout
    copy.unlink()
    rounds = [(float(mbs), float(per)) for mbs, per in re.findall(r"([\d.]+) MB/s +([\d.]+) bytes/cycle", out)]
    return dw // 8 * 1000 / max(rounds)[0], rounds[-1][1] / (dw // 8)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("configs", nargs="*", default=["copy8m4-32", "copy8m4-64u"])
    ap.add_argument("--turns", type=int, default=4)
    ap.add_argument("--only", nargs="+", default=["c-gpr"], metavar="NAME", help="programs of speed.py")
    ap.add_argument("--pause", type=int, default=0, metavar="N", help="clocks between the jobs of a channel")
    ap.add_argument("--inputs", nargs="+", default=["long", "short"], choices=["long", "short", "blocks"])
    a = ap.parse_args()
    for c in a.configs:
        eng, dw, _ = config(c)
        channels, mems = re.match(r"copy(\d*)(?:m(\d+))?-", c).groups()
        size = f"{channels or 1}_{mems or 1}_{dw}_{a.pause}"
        ref = newest(f"bench/sizing {size}", (ROOT / "rundir/sizing" / f"rtl_{size}").glob("Vtop"))
        exes = {}
        for k in a.only:
            build = re.compile(re.escape(f"{c}-{k}" + (f"-pause{a.pause}" if a.pause else "")) + "(-[0-9a-f]{12})?")     # not the ones with other pauses or `-parts`
            exes[k] = newest(f"{c} {k}", [x for x in speed.OUT.glob(f"{c}-{k}*/m") if build.fullmatch(x.parent.name)])
        beats, times = {}, {}
        for inp in a.inputs:
            d = speed.OUT / f"{c}-in-{inp}"
            beats[inp] = eng["count"]({p.stem: [int(v, 16) for v in p.read_text().split()] for p in d.glob("job*.in")}, dw)
        for _ in range(a.turns):
            ns, per_clock = pure(ref, dw, 400000 if a.pause else 100000)        # many pauses, so that a block more or less does not count
            times.setdefault("verilog-axi", []).append(ns)
            for inp in beats:
                for k in a.only:
                    best = speed.measure(c, exes[k], k, speed.OUT / f"{c}-in-{inp}", 1, 150)[0]
                    times.setdefault(f"{k} {inp}", []).append(best / beats[inp])
        base = median(times["verilog-axi"])
        print(f"{c}: verilog-axi moves {per_clock:.2f} beats per clock{f', pauses of {a.pause} clocks' if a.pause else ''}")
        for k, v in times.items():
            print(f"  {k:14}{min(v):8.1f} / {median(v):7.1f} ns/beat" + (f"{base / median(v):7.1f} times" if k[0] == "c" else ""), flush=True)


if __name__ == "__main__":
    main()
