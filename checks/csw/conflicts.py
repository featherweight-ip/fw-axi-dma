"""Planted conflicts in a whole copy system: each must be reported, with both parties and their bytes, and what looks like one but is none must not.

    python checks/csw/conflicts.py [all] [mix] [detailed] [--side rtl|c|timed] [--mutants]

Two copy channels on one memory (`copy2-32`), in Verilator and in the generated C. `all`: both are accelerators; `mix`: channel 0 is one and channel 1 is our detailed channel;
the memory is the shared object (`model/mem_if.sv`). A scene is a few jobs, for some with one word that the processor reads or writes at a chosen time.
A scene without a conflict must also end with the right memory and statuses.
`detailed`: the scenes of one channel that need no processor, with the detailed channel and without the object: those said to be fine must give the right
memory, and that said to be a conflict a wrong one. So the rules are those of the hardware. In Verilator only.
The C runs twice. Without a time (`c`) it only orders things: the processor's word comes while its job is under way, or after its `done`; the clocks in the scene
do not count (`PROCESSOR` in gruns.py), and two parties conflict only if they overlap in the order in which the C does things (`C_JOBS`).
With a time (`timed`, see sim_mem.h) the clocks count, and the scenes and planted bugs are all those of Verilator.
`--mutants` plants bugs in the accelerator's claims; a scene must fail for each. Output: `rundir/csw/conflicts/`."""
import argparse
import random
import re
import shutil
from concurrent.futures import ThreadPoolExecutor

import gruns
import pform
import system
from pform import config, pack
from syscopy import HALF, JOB, MEM

NAME, OUT = "copy2-32", pform.ROOT / "rundir/csw/conflicts"
CHOICES = {"all": "accel,memory=object", "mix": "gform,0=accel,memory=object", "detailed": "gform"}
P = HALF // 2                   # the destinations of channel 1 begin here, and a detailed channel 1 holds them all the time
S = P // 2                      # sources: not in the upper half, where the testbench holds all bytes shared
ONE = (S + 0x100, 0x200, 0x100)       # source, destination, bytes
TWO = (S + 0x400, 0x600, 0x100)
FAR = (S + 0x800, P + 0x800, 0x100)
READ, WRITE = 0, 1
ROOM = 64                       # of the channels with beats, in the C
SIDES = {"rtl": "Verilator", "c": "C", "timed": "C with a time"}


def job(n, clocks, kind, addr, ch=0):
    return (0, ch, n, clocks, kind, addr)


def done(n, clocks, kind, addr, ch=0):
    return (1, ch, n, clocks, kind, addr)


def span(base, size):
    return rf"{base:08x}\.\.{base + size - 1:08x}"


def holds(what, base, size, mode):
    """`what` hits this claim of the accelerator in channel 0."""
    return rf"{what}, but \S*ch0\S* holds {span(base, size)} {mode}"


def cpu(kind, addr):
    return f"the processor {'writes' if kind else 'reads'} {span(addr, 4)}"


# name: (jobs of channel 0, jobs of channel 1, what the processor does or None, the reports that must come (none: no conflict))
# A tuple of reports: all of them come. A dict: by `all` and `mix`.
SCENES = {
    "write into a source in use": ([ONE], [FAR], job(1, 20, WRITE, S + 0x1fc), (holds(cpu(1, S + 0x1fc), S + 0x100, 0x100, "shared"),)),
    "write into a destination in use": ([ONE], [FAR], job(1, 20, WRITE, 0x200), (holds(cpu(1, 0x200), 0x200, 0x100, "exclusive"),)),
    "read of a destination in use": ([ONE], [FAR], job(1, 20, READ, 0x2fc), (holds(cpu(0, 0x2fc), 0x200, 0x100, "exclusive"),)),
    "read just before the end": ([ONE], [FAR], job(1, 160, READ, 0x200), (holds(cpu(0, 0x200), 0x200, 0x100, "exclusive"),)),
    "read when only the last writes are missing": ([ONE], [], job(1, 170, READ, 0x200), (holds(cpu(0, 0x200), 0x200, 0x100, "exclusive"),)),   # alone: done after about 190
    "write into the source of the next job": ([ONE, TWO], [FAR], job(2, 20, WRITE, S + 0x400), (holds(cpu(1, S + 0x400), S + 0x400, 0x100, "shared"),)),
    "read of the destination of the next job": ([ONE, TWO], [FAR], job(2, 20, READ, 0x600), (holds(cpu(0, 0x600), 0x600, 0x100, "exclusive"),)),
    "write into the source of two channels": ([ONE], [(ONE[0], *FAR[1:])], job(1, 20, WRITE, S + 0x100), {
        "all": (holds(cpu(1, S + 0x100), S + 0x100, 0x100, "shared"), rf"{cpu(1, S + 0x100)}, but \S*ch1\S* holds {span(S + 0x100, 0x100)} shared"),
        "mix": (holds(cpu(1, S + 0x100), S + 0x100, 0x100, "shared"),)}),     # a detailed channel claims nothing
    "write into a source that has an owner": ([(HALF, *ONE[1:])], [FAR], job(1, 20, WRITE, HALF), (
        holds(cpu(1, HALF), HALF, 0x100, "shared"), rf"{cpu(1, HALF)}, but the owner of the sources holds {span(HALF, HALF)} shared")),
    "two channels write to the same bytes": ([(S + 0x100, 0x200, 0x400)], [(S + 0x800, 0x280, 0x100)], None, {
        "all": (rf"\S*ch(0\S* claims {span(0x200, 0x400)} exclusive, but \S*ch1\S* holds {span(0x280, 0x100)}|1\S* claims {span(0x280, 0x100)} exclusive, but \S*ch0\S* holds {span(0x200, 0x400)}) exclusive",),
        "mix": (holds(f"channel 1 writes {span(0x280, 4)}", 0x200, 0x400, "exclusive"),)}),
    "a channel reads what another one writes": ([(S + 0x100, 0x200, 0x400)], [(0x280, P, 0x100)], None, {
        "all": (rf"\S*ch(0\S* claims {span(0x200, 0x400)} exclusive, but \S*ch1\S* holds {span(0x280, 0x100)} shared|1\S* claims {span(0x280, 0x100)} shared, but \S*ch0\S* holds {span(0x200, 0x400)} exclusive)",),
        "mix": (holds(f"channel 1 reads {span(0x280, 4)}", 0x200, 0x400, "exclusive"),)}),
    "the next job reads what this one writes": ([(*ONE[:2], 0x20), (0x200, 0x600, 0x20)], [], None, (holds(rf"\S*ch0\S* claims {span(0x200, 0x20)} shared", 0x200, 0x20, "exclusive"),)),
    "a copy onto itself": ([(0x200, 0x280, 0x100)], [], None, (holds(rf"\S*ch0\S* claims {span(0x200, 0x100)} shared", 0x280, 0x100, "exclusive"),)),
    "write beside a source": ([ONE], [FAR], job(1, 20, WRITE, S + 0x200), ()),
    "write before a destination": ([ONE], [FAR], job(1, 20, WRITE, 0x1fc), ()),
    "read of a source in use": ([ONE], [FAR], job(1, 20, READ, S + 0x100), ()),
    "read of the destination after done": ([ONE, TWO], [FAR], done(1, 0, READ, 0x200), ()),
    "write into the destination after done": ([ONE, TWO], [FAR], done(1, 0, WRITE, 0x2fc), ()),
    "write into the source after done": ([ONE, TWO], [FAR], done(1, 0, WRITE, S + 0x100), ()),
    "read of the next destination after its done": ([ONE, TWO], [FAR], done(2, 0, READ, 0x600), ()),
    "two channels read the same source": ([ONE], [(ONE[0], *FAR[1:])], None, ()),
    "the next job writes to the same bytes": ([ONE, (S + 0x400, 0x280, 0x100)], [], None, ()),
    "the next job writes where this one reads": ([(0x200, 0x1000, 0x100), (S + 0x400, 0x200, 0x100)], [], None, ()),
}
SCENES["a channel writes to the part of another"] = ([(S + 0x100, P + 0x100, 0x100)], [], None, {
    "all": (), "mix": (rf"\S*ch0\S* claims {span(P + 0x100, 0x100)} exclusive, but channel 1 holds {span(P, P)} exclusive",)})
# In the C without a time an accelerator's copy is over one call of `eng_run` after it began, whatever its length, and a detailed channel takes several calls. So with one job
# the accelerator is done before channel 1 writes, and in that order there is no conflict. With this many equal jobs it still holds the bytes.
C_JOBS = {("mix", "two channels write to the same bytes"): 4}
CLAIM = r"            shared\.claim\([^\n]*\n"
# The destination is not claimed while this line waits.
RECLAIM = ("            shared.release_(32'(e.who), e.dst, 33'(e.len));\n\\1"
           "            shared.claim(32'(e.who), e.dst, 33'(e.len), mem_pkg::EXCLUSIVE);\n")
MUTANTS = {     # all in accel/
    "claim-late": ("take_job.sv", rf"(        if \(e\.len != 0\) begin [^\n]*\n{CLAIM}{CLAIM}        end\n)(        if \([^\n]*shared\.ROOM\)[^\n]*\n        else [^\n]*\n)",
                   lambda m: m[2].replace("shared.ROOM", "1") + m[1]),
    "release-early": ("time_job.sv", r"(            shared\.move\([^\n]*\n)", RECLAIM),
    "release-at-the-end": ("do_job.sv", r"(            shared\.until_\(e\.over\);\n)", RECLAIM),
    "no-release": ("do_job.sv", r"            shared\.release_\([^\n]*e\.dst[^\n]*\n", ""),
    "source-first": ("take_job.sv", rf"({CLAIM})({CLAIM})", r"\2\1"),
}
NOT_IN_C = {"release-early"}    # without a time: there `move` never waits, so nobody can see that the claim is gone for a moment


def scene(n, choice, prog, root, side):
    """What is wrong with a scene, or None. ``prog``: the simulator, or else the C program."""
    name, (one, two, touch, want) = list(SCENES.items())[n]
    want = want[choice] if isinstance(want, dict) else want
    if side == "c":
        one = one * C_JOBS.get((choice, name), 1)
    eng, dw, unal = config(NAME)
    d = root / f"{n:02}"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    rng = random.Random(1)
    (d / "mem.mem.in").write_text("".join(f"{rng.getrandbits(dw):x}\n" for _ in range(MEM * 8 // dw)))
    for ch, jobs in enumerate((one, two)):
        (d / f"job{ch}.in").write_text("".join(f"{pack(*zip((*j, tag + 1), JOB)):x}\n" for tag, j in enumerate(jobs)))
    access = f"{','.join(map(str, touch[:5]))},{touch[5]:x}" if touch else ""
    if side != "rtl":
        said = "\n".join(pform.start_c(d, prog, 1, 0, [access])).splitlines()
    else:
        said = pform.run_rtl(d, prog, 1, 0, [f"+touch={access}"] if touch else [])
    ext = "rtl" if side == "rtl" else "c"
    said = [x for x in said if not x.startswith("version ")]
    (d / "said").write_text("\n".join(said) + "\n")
    lines = [x for x in said if "CONFLICT" in x]
    if choice == "detailed":
        wrong = eng["contents"](d, dw, unal, ext)
        return (None if bool(wrong) == bool(want) and not said else f"contents {wrong or 'right'} {said[:1]}")
    if side != "rtl":       # with more jobs the same line comes for each
        lines = list(dict.fromkeys(x[x.index("CONFLICT"):] for x in lines))
    if want:
        missing = [w for w in want if not any(re.search(f"CONFLICT: {w}$", x) for x in lines)]
        return f"not reported as expected: {lines or 'no conflict'}" if missing or len(lines) != len(want) else None
    if touch and "touched" not in said:
        return f"the processor did nothing: {said[:1]}"
    said = [x for x in said if x != "touched"]
    return "; ".join(said + eng["contents"](d, dw, unal, ext))[:300] or None


class Processed(gruns.RunDesign):
    processor = True


class Timed(Processed):
    timed = True


def program(choice, edit, root, side):
    """The C of the system, with a processor."""
    design = (Timed if side == "timed" else Processed)(NAME, edit, room={b: ROOM for b in system.roomy(NAME)}, versions=system.picked(NAME, CHOICES[choice]))
    if design.wrong_choice:
        raise SystemExit(f"{choice}: {design.wrong_choice}")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    return pform.build_c(root, design, [], edit)


def run(choice, side, mutant=None):
    file, *text = MUTANTS[mutant] if mutant else (None,)
    edit = (f"accel/{file}", *text) if mutant else None
    root = OUT / ("" if side == "rtl" else side) / (mutant or choice)
    prog = program(choice, edit, root, side) if side != "rtl" else pform.build_rtl(NAME, system.in_form(NAME, "pick", CHOICES[choice]), edit)
    todo = [n for n, (one, two, touch, _) in enumerate(SCENES.values()) if choice != "detailed" or not touch and not two]
    if choice == "detailed":
        todo = [n for n in todo if "part of another" not in list(SCENES)[n] and "itself" not in list(SCENES)[n]]
    return [(list(SCENES)[n], scene(n, choice, prog, root, side)) for n in todo]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("choices", nargs="*", default=list(CHOICES), help=" ".join(CHOICES))
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--side", choices=list(SIDES), help="only this one")
    ap.add_argument("-j", type=int, default=2)
    a = ap.parse_args()
    pform.OUT.mkdir(parents=True, exist_ok=True)
    failed = False
    with ThreadPoolExecutor(a.j) as ex:
        sides = [a.side] if a.side else list(SIDES)
        runs = [(f"{SIDES[s]}, {c}", ex.submit(run, c, s)) for s in sides for c in a.choices if s == "rtl" or c != "detailed"]
        planted = [(f"{m} in {SIDES[s]}", ex.submit(run, "all", s, m)) for s in sides for m in (MUTANTS if a.mutants else ()) if s != "c" or m not in NOT_IN_C]
        for c, f in runs:
            bad = [(n, why) for n, why in f.result() if why]
            print(f"{c}: {len(f.result())} scenes, " + ("pass" if not bad else f"{len(bad)} FAIL"))
            for n, why in bad:
                print(f"  {n}: {why}")
            failed |= bool(bad)
        for m, f in planted:
            bad = [(n, why) for n, why in f.result() if why]
            print(f"planted {m}: " + (f"caught in {len(bad)}, first \"{bad[0][0]}\": {bad[0][1][:110]}" if bad else "NOT CAUGHT"))
            failed |= not bad
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
