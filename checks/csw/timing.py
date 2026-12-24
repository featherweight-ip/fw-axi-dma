"""How far the time of the accelerator (`model/accel/copy_channel.sv`) is from the detailed copy channel.

    python checks/csw/timing.py [copy-32 copy4m2-32 ..] [--pick gform,0=accel] [--seed 1 2] [--stall 0] [--sizes FROM TO]

With --pick, a mix: the detailed channels in it are compared too (`total` only), with themselves in the run where all are detailed.
Runs both as `system.py --pick accel,memory=object` does, with the same jobs, and compares the clocks of `done`. The time of a job is the
time since the `done` before it on the same channel (jobs wait in line, so nearly all start then; the detailed channel starts a job
a little earlier, so its jobs overlap and one that follows a long one can look too short). By size of the job, over all accelerators: clocks per
job in both, the error of the sum, and the mean error of a job without its sign. `total` is the last `done` of each channel. Only measures:
no limit that fails.

With --side c, fast C with a time in clocks (`timed` of sim_mem.h) instead, against the detailed channels in Verilator, whose clocks are also those of the
cycle-exact C (`system.py` compares them). `--pick gform`: our detailed channels in fast C. All its jobs, contents and memories are compared too.

`--side both` runs an accelerator in Verilator and in C: both follow the same rules, so here there is a limit (`LIMIT`) and the program fails if they are further apart.
`--mutants` with it plants bugs in the time of the C (`sim_mem.h`); each must go over the limit in one of the configurations. With --sizes all jobs have between so many bytes, as for `speed.py`."""
import argparse
from concurrent.futures import ThreadPoolExecutor

import gruns
import pform
import system
from pform import config, items, split
from syscopy import JOB

# Percent: the last `done` of a channel; the mean difference of a job, without its sign. The second only with one channel: with several, two that ask for a port
# at about the same time may be served in either order (`mem_if` defines none), and every job after that is shifted.
LIMIT = 2.0, 5.0
MUTANTS = {
    "word-faster": (r"SIM_WORD = 2", "SIM_WORD = 1"),
    "latency-short": (r"\*over \+= SIM_LATENCY;", "*over += SIM_LATENCY / 2;"),
    "no-lead": (r"rd_at \+ SIM_WORD \* \(reads > SIM_LEAD \? SIM_LEAD : reads\)", "rd_at"),
    "write-port-shared-with-read": (r"\[\(dst \+ done\) >> SIM_PORT_AW\]\[1\]", "[(dst + done) >> SIM_PORT_AW][0]"),
    "one-ram-for-all": (r"\[\(dst \+ done\) >> SIM_PORT_AW\]\[1\]", "[0][1]"),
    "ports-never-taken": (r"\*wr = wr_at \+[^;]*;", "(void)wr_at;"),
    "whole-job-as-a-slice": (r"uint64_t n = 16 \* o->word;", "uint64_t n = size;"),
}
BUCKETS = (0, 1, 64, 256, 1024, 4096, 16384, 1 << 20)


def clocks(d, ch):
    t = [int(x) for x in (d / f"done{ch}.clk").read_text().split()]
    return t, [b - a for a, b in zip(t, t[1:])]


def rows(name, seed, choice, side="rtl"):
    """(channel, job, clocks since the last `done` in the detailed one, in the accelerator) without the first job of each channel."""
    root = gruns.OUT / f"{name}-s{seed}"
    for ch, version in enumerate(system.picked(name, choice)):
        if version != "accel" and side == "rtl":
            continue
        jobs = [split(v, JOB) for v in items(root / f"rtl/job{ch}.rtl")]
        real, fast = (clocks(root / sub / "", ch)[1] for sub in ("rtl", folder(choice, side)))
        assert len(jobs) == len(real) + 1 == len(fast) + 1, f"{name}: channel {ch}: {len(jobs)} jobs, {len(real) + 1} and {len(fast) + 1} done"
        yield from ((ch, *x) for x in zip(jobs[1:], real, fast))


class TimedDesign(gruns.RunDesign):
    timed = True


def folder(choice, side):
    return f"pick-{choice}" + ("-timed" if side == "c" else "")


def run_c(name, a, seed, rtl, mutant=None):
    """Fast C with a time: its complaints and differences from the RTL, and what is wrong with the contents."""
    x = gruns.prepare(name, system.options(a, seed), folder(a.pick, "c") + (f"-{mutant}" if mutant else ""))
    kind = TimedDesign
    if mutant:
        header = x / "sim_mem.h"
        header.write_text(pform.once(*MUTANTS[mutant], (pform.ROOT / "checks/csw/sim_mem.h").read_text(), mutant))
        kind = type("Planted", (TimedDesign,), {"object_header": header})
    design = kind(name, room={b: a.room for b in system.roomy(name)}, versions=system.picked(name, a.pick))
    why = design.wrong_choice + pform.run_c(x, design, [], seed, a.stall)
    if "accel" in design.versions:
        design = system.in_form(name, "pick", a.pick)
    eng = config(name)[0]
    return why + system.difference(design, rtl, x, eng.get("mixed", ()), eng.get("channels", 2))[0] + system.wrong_in(x, name, "c")


def apart(name, seed, choice, mutant=None):
    """How far the accelerators in C are from those in Verilator: percent of the last `done` (worst channel), and of a job (mean, without its sign)."""
    root = gruns.OUT / f"{name}-s{seed}"
    c = root / (folder(choice, "c") + (f"-{mutant}" if mutant else ""))
    both = [(clocks(root / folder(choice, "rtl"), ch), clocks(c, ch)) for ch, v in enumerate(system.picked(name, choice)) if v == "accel"]
    if any(len(r[0]) != len(f[0]) or not r[1] for r, f in both):
        return 100.0, 100.0
    jobs = [(x, y) for r, f in both for x, y in zip(r[1], f[1])]
    return max(abs(100 * f[0][-1] / r[0][-1] - 100) for r, f in both), 100 * sum(abs(x - y) for x, y in jobs) / sum(x for x, _ in jobs)


def too_far(far, name):
    return far[0] > LIMIT[0] or config(name)[0].get("channels", 1) == 1 and far[1] > LIMIT[1]


def plant(m, a):
    for name in a.configs:
        _, rtl = system.rtl_items(name, a, a.seed[0], False)
        run_c(name, a, a.seed[0], rtl, m)
        far = apart(name, a.seed[0], a.pick, m)
        if too_far(far, name):
            return f"caught in {name}: {far[0]:.1f} % at the end, {far[1]:.1f} % a job"
    return "NOT CAUGHT"


def run(name, a, seed):
    choice = a.pick
    bad, rtl = system.rtl_items(name, a, seed, True)
    if a.side == "c":
        return bad + run_c(name, a, seed, rtl)
    diff, wrong, _ = system.in_pform(name, a, seed, f"pick-{choice}", rtl)
    if a.side == "both":
        wrong = wrong + run_c(name, a, seed, rtl)
        far = apart(name, seed, a.pick)
        print(f"{name} seed {seed}: C and Verilator: {far[0]:.1f} % apart at the end, {far[1]:.1f} % a job")
        wrong += [f"more than {LIMIT} % apart"] * too_far(far, name)
    return bad + diff + wrong


def table(name, seed, choice, side="rtl"):
    versions = system.picked(name, choice)
    root, all_ = gruns.OUT / f"{name}-s{seed}", list(rows(name, seed, choice, side))
    last = [[clocks(root / sub, ch)[0][-1] for ch in range(len(versions))] for sub in ("rtl", folder(choice, side))]
    print(f"{name} seed {seed}: total, each channel: " + ", ".join(f"{v} {f}/{r} {100 * f / r - 100:+.0f} %" for v, r, f in zip(versions, *last)))
    for lo, hi in zip(BUCKETS, BUCKETS[1:]):
        here = [(r, f) for _, job, r, f in all_ if lo <= job[2] < hi]
        if here:
            real, fast = map(sum, zip(*here))
            print(f"  {lo:6}..{hi - 1:<7} {len(here):4} jobs: {real / len(here):8.1f} detailed, {fast / len(here):8.1f} fast, sum {100 * fast / real - 100:+4.0f} %, "
                  f"a job {100 * sum(abs(f - r) for r, f in here) / real:3.0f} %")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("configs", nargs="*", default=["copy-32", "copy-64u"])
    ap.add_argument("--pick", default="accel", help="versions of the channels; memory=object is added")
    ap.add_argument("--seed", type=int, nargs="+", default=[1])
    ap.add_argument("--stall", type=int, default=0)
    ap.add_argument("--side", choices=["rtl", "c", "both"], default="rtl")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--room", type=int, default=0, help="with --side c: items in the inner channels; 0: as in the RTL, the best for the time")
    ap.add_argument("--sizes", type=int, nargs=2)
    ap.add_argument("-j", type=int, default=2)
    a = ap.parse_args()
    a.buf, a.form, a.pick = 1, "pick", a.pick + ",memory=object"
    plain = system.options      # only jobs inside the memories: a burst outside takes no time in the object
    system.options = lambda *x: argparse.Namespace(**{**vars(plain(*x)), "inside": True, **({"sizes": a.sizes} if a.sizes else {})})
    for d in (gruns.OUT, pform.OUT):
        d.mkdir(parents=True, exist_ok=True)
    failed = False
    with ThreadPoolExecutor(a.j) as ex:
        list(ex.map(lambda c: [pform.build_rtl(c, system.in_form(c, form, a.pick)) for form in ("gform", "pick")[:1 if a.side == "c" else 2]], a.configs))
        runs = [(c, s, ex.submit(run, c, a, s)) for c in a.configs for s in a.seed]
        for c, s, f in runs:
            for line in f.result():
                print(f"{c} seed {s}: {line}")
                failed = True
            table(c, s, a.pick, "c" if a.side == "c" else "rtl")
        for m, f in [(m, ex.submit(plant, m, a)) for m in (MUTANTS if a.mutants and a.side == "both" else ())]:
            print(f"planted {m}: {f.result()}")
            failed |= f.result().startswith("NOT")
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
