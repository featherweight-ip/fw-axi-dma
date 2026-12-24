"""How far the time of the accelerator (`model/accel/copy_channel.sv`) is from the detailed copy channel.

    python checks/csw/timing.py [copy-32 copy4m2-32 ..] [--pick gform,0=accel] [--seed 1 2] [--stall 0] [--sizes FROM TO]

With --pick, a mix: the detailed channels in it are compared too (`total` only), with themselves in the run where all are detailed.
Runs both as `system.py --pick accel,memory=object` does, with the same jobs, and compares the clocks of `done`. The time of a job is the
time since the `done` before it on the same channel (jobs wait in line, so nearly all start then; the detailed channel starts a job
a little earlier, so its jobs overlap and one that follows a long one can look too short). By size of the job, over all accelerators: clocks per
job in both, the error of the sum, and the mean error of a job without its sign. `total` is the last `done` of each channel. Only measures:
no limit that fails. With --sizes all jobs have between so many bytes, as for `speed.py`."""
import argparse
from concurrent.futures import ThreadPoolExecutor

import gruns
import pform
import system
from pform import config, items, split
from syscopy import JOB

BUCKETS = (0, 1, 64, 256, 1024, 4096, 16384, 1 << 20)


def clocks(d, ch):
    t = [int(x) for x in (d / f"done{ch}.clk").read_text().split()]
    return t, [b - a for a, b in zip(t, t[1:])]


def rows(name, seed, choice):
    """(channel, job, clocks since the last `done` in the detailed one, in the accelerator) without the first job of each channel."""
    root = gruns.OUT / f"{name}-s{seed}"
    for ch, version in enumerate(system.picked(name, choice)):
        if version != "accel":
            continue
        jobs = [split(v, JOB) for v in items(root / f"rtl/job{ch}.rtl")]
        real, fast = (clocks(root / sub / "", ch)[1] for sub in ("rtl", f"pick-{choice}"))
        assert len(jobs) == len(real) + 1 == len(fast) + 1, f"{name}: channel {ch}: {len(jobs)} jobs, {len(real) + 1} and {len(fast) + 1} done"
        yield from ((ch, *x) for x in zip(jobs[1:], real, fast))


def run(name, a, seed):
    choice = a.pick
    bad, rtl = system.rtl_items(name, a, seed, True)
    diff, wrong, _ = system.in_pform(name, a, seed, f"pick-{choice}", rtl)
    return bad + diff + wrong


def table(name, seed, choice):
    versions = system.picked(name, choice)
    root, all_ = gruns.OUT / f"{name}-s{seed}", list(rows(name, seed, choice))
    last = [[clocks(root / sub, ch)[0][-1] for ch in range(len(versions))] for sub in ("rtl", f"pick-{choice}")]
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
    ap.add_argument("--sizes", type=int, nargs=2)
    ap.add_argument("-j", type=int, default=2)
    a = ap.parse_args()
    a.buf, a.form, a.pick = 1, "pick", a.pick + ",memory=object"
    if a.sizes:
        plain = system.options
        system.options = lambda *x: argparse.Namespace(**vars(plain(*x)), sizes=a.sizes)
    for d in (gruns.OUT, pform.OUT):
        d.mkdir(parents=True, exist_ok=True)
    failed = False
    with ThreadPoolExecutor(a.j) as ex:
        list(ex.map(lambda c: [pform.build_rtl(c, system.in_form(c, form, a.pick)) for form in ("gform", "pick")], a.configs))
        runs = [(c, s, ex.submit(run, c, a, s)) for c in a.configs for s in a.seed]
        for c, s, f in runs:
            for line in f.result():
                print(f"{c} seed {s}: {line}")
                failed = True
            table(c, s, a.pick)
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
