"""A G-form engine as C that does many clocks in one call, against its RTL: the same items, in the same order, on every channel.

    python checks/csw/gruns.py [rd-32 rd-32u wr-64 ..] [--seed N] [--stall N] [--room N ..] [--mutants]

Both sides are made from the same source (`model/gform/`): the C by `GformProgram.cluster_runs` of zuspec-be-sw, the RTL by
Verilator. This C has no clock, so only items are compared, as in `pform.py`: those of each channel, also of the ones
inside the engine (in C those at output pins as they leave), and that both took all their input. The pins stall at random. The
program does what a user of the C would: once `eng_run` returns 0, it calls it again only after something moved at a pin.

`--room`: items in the channels of the beats, one or several numbers; 0 is the size in the RTL, which is also that of the
other channels. `--mutants` plants bugs in the C side, one at a time; each must be caught in at least one configuration with one of the rooms.

The clock-exact C of the same source is compared in `gform.py`. The engines and their input are those of `pform.py`.
Output: `rundir/csw/gruns/`."""
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import gform
from pform import DUMP, FILL, LOGS, ROOT, Design, arguments, build_rtl, compare, config, items, parse, report, run_c, run_rtl
from zuspec.be.sw.proc import GformProgram
from zuspec.be.sw.proc.types import c_ident

OUT = ROOT / "rundir/csw/gruns"

# Bugs planted on the C side, as in `pform.py`.
MUTANTS = {
    # in the model: those of `gform.py`, but one that only changes the clock in which something happens
    **{m: x for m, x in gform.MUTANTS.items() if x[1].endswith(".sv") and m != "a-clock-late"},
    # Not planted, as the items would be right without them: `!(guard of another action)` before an action that is repeated
    # (the actions of the engines that share state exclude each other, or may as well come one after the other; the tests of zuspec-be-sw have a
    # design where it matters), and the old value of a register whose writers and readers exclude each other.
    # Of "sleeps-at-once" the items of rd stay right: there something at another channel wakes the module soon enough.
    # In the generated C: old values, the guards, the counts, news and sleep, the state
    **{f"new-{e}-{x}": (e, "C", rf"(?s)\n        const \w+ o_{x} = s->{x};{near}(.*?)    \}} while \(fired",
                        rf"\n#define o_{x} s->{x}\n{near}\g<1>\n#undef o_{x}\n    }} while (fired")
       for e, x, near in (("rd", "run", "\n        const uint8_t o_bub = s->bub;"), ("wr", "left", ""), ("wr", "run", ""), ("wr", "bon", ""))},
    **{f"{e}-{x}-not-asked": (e, "C", rf"(/\* {x} alone \*/\s*while \(left && \()", r"\g<1>1 || ")
       for e, x in (("rd", "issue_cmd"), ("rd", "issue_ar"), ("rd", "finish"), ("rd", "bubble"), ("rd", "beat"),
                    ("wr", "issue_aw"), ("wr", "beat"), ("wr", "drop"), ("wr", "finish"), ("wr", "retire"))},
    "alone-new-in_left": ("wr", "C", r"(?s)\n            const \w+ o_in_left = s->in_left;(.*?)            left--;",
                          r"\n#define o_in_left s->in_left\n\g<1>\n#undef o_in_left\n            left--;"),
    "one-item-more": (None, "C", r"(n_(r|axis) = \w+_items\(c_\w+\));", r"\g<1> + 1;"),
    "one-place-more": (None, "C", r"(n_(axis|w) = \w+_places\(c_\w+\));", r"\g<1> + 1;"),
    "pops-one-less": (None, "C", r"_popped\(c_(r|axis), k_\w+\)", r"_popped(c_\g<1>, k_\g<1> - (k_\g<1> > 1))"),
    "pushes-one-less": (None, "C", r"_pushed\(c_(axis|w), k_\w+\)", r"_pushed(c_\g<1>, k_\g<1> - (k_\g<1> > 1))"),
    "pushes-from-the-start": (None, "C", r"i_(axis|w) = c_\w+->put", r"i_\g<1> = 0"),
    "count-in-alone": (None, "C", r"(?s)(/\* beat alone \*/.*?)k_(r|axis)\+\+;", r"\g<1>k_\g<2> += 1 + (k_\g<2> == 4);"),
    "no-news-of-items": (None, "C", r"(?s)(_x2_pushed\([^\n]*) if \(k\) c->news \|= 1;", r"\g<1>"),
    "no-news-of-places": (None, "C", r"(?s)(_x2_popped\([^\n]*) if \(k\) c->news \|= 2;", r"\g<1>"),
    "sleeps-at-once": ("wr", "C", r"(?s)(static int eng_e_run\(.*?)\} while \(fired && left && --left\);", r"\g<1>} while (0); fired = 0;"),
    "state-forgotten": (None, "C", r"\*sp = s0;", ""),
    "address-width": gform.MUTANTS["address-width"],
}

MAIN = """
static eng_t t;
{files}
int main(int argc, char **argv) {{
    if (argc != 3) return 2;
    srand((unsigned)atoi(argv[1])); stall = atoi(argv[2]);
    eng_init(&t);
{setup}
    long idle = 0;
    for (int busy = 1;;) {{
        int moved = 0, waits = 0;
{pins}
        if (!busy && !moved && !waits) break;
        idle = moved ? 0 : idle + 1;
        if (idle > 100000) {{ puts("the C does not come to rest"); return 1; }}
        if (busy || moved) busy = eng_run(&t);
    }}
{finish}
    return 0; }}
"""
FEED = """        {{ static int left, end; while (!end && {c}_places(&t.c_{n})) {{
            u128 v;
            if (pause(&left)) {{ waits = 1; break; }}
            if (!get_hex(in_{n}, &v)) {{ end = 1; break; }}
            *{c}_place(&t.c_{n}, 0) = {unpack};
            on_push(&t.c_{n}, {c}_place(&t.c_{n}, 0));
            {c}_pushed(&t.c_{n}, 1); moved = 1; }} }}"""
DRAIN = """        {{ static int left; while ({c}_items(&t.c_{n})) {{
            if (pause(&left)) {{ waits = 1; break; }}
            see(&t.c_{n}, {c}_item(&t.c_{n}, 0), 1);
            {c}_popped(&t.c_{n}, 1); moved = 1; }} }}"""


class RunDesign(Design):
    form = "gform"

    def __init__(self, name, *args, **more):
        self.memories = config(name)[0].get("memories", ())     # "<instance>.<array>"
        super().__init__(name, *args, **more)

    def generate(self, types, comps):
        self.prog = GformProgram(types)
        size = {ch.name: max(ch.capacity, self.room.get(ch.name, 0)) for ch in self.channels}
        self.ctype = {ch.name: self.prog.run_channel(ch.item_type, size[ch.name]) for ch in self.channels}
        self.prog.cluster_runs("eng", comps, self.channels, size)

    def c_text(self):
        setup, pins, finish, files = self.log_setup("t.c_"), [], [], []
        for ch in self.channels:
            c, n = self.ctype[ch.name], c_ident(ch.name)
            if ch.producer.is_pins:
                files.append(f"static FILE *in_{n};")
                setup.append(f'    in_{n} = file("{ch.name}", "in", "r");')
                pins.append(FEED.format(n=n, c=c.c_name, unpack=self.item(self.prog.types.unpack, c, "v")))
                finish.append(f'    if (fgetc(in_{n}) != EOF) printf("unread {ch.name}\\n");')
            if ch.consumer.is_pins:
                pins.append(DRAIN.format(n=n, c=c.c_name))
            finish.append(f'    if ({c.c_name}_items(&t.c_{n})) printf("left {ch.name} %u\\n", {c.c_name}_items(&t.c_{n}));')
        setup += [f'    FILL(t.m_{m}, "{m}.in");' for m in self.memories]
        finish += [f'    DUMP(t.m_{m}, "{m}.c");' for m in self.memories]
        return ("static void on_push(const void *c, const void *item);\n#define ZSP_ON_PUSH on_push\n"
                "#include <stdio.h>\n#include <stdlib.h>\n"
                "#define ZSP_GFORM_CHECK(c, t) do { if (!(c)) { puts(t); exit(1); } } while (0)\n" + self.prog.text()
                + LOGS.format(channels="", count=len(self.channels), packs=self.packs())
                + FILL + DUMP + MAIN.format(files="\n".join(files), setup="\n".join(setup), pins="\n".join(pins), finish="\n".join(finish)))


def prepare(name, a, sub):
    """An empty folder with the input files."""
    eng, dw, unal = config(name)
    x = OUT / f"{name}-s{a.seed}" / sub
    shutil.rmtree(x, ignore_errors=True)
    x.mkdir(parents=True)
    stim = eng["stimulus"](random.Random(a.seed), dw, unal)
    if getattr(a, "inside", False):
        stim = eng["inside"](stim)
    for n, v in stim.items():
        (x / f"{n}.in").write_text("".join(f"{i:x}\n" for i in v))
    return x


def rooms(name, a):
    """For each ``--room``: {channel of beats: room}. The engine's entry names the channels that carry beats, or its P-form tells."""
    beats = config(name)[0].get("beats") or Design(name).beats
    return {n: {b: n for b in beats} for n in a.room}


def check(name, a):
    t0 = time.time()
    base, sizes = prepare(name, a, "rtl"), rooms(name, a)
    plain = RunDesign(name, room={})
    bad = [f"RTL: {x}" for x in run_rtl(base, build_rtl(name, plain), a.seed, a.stall)]
    rtl = {c.name: items(base / f"{c.name}.rtl") for c in plain.channels}
    for n, room in sizes.items():
        x, design = prepare(name, a, f"room{n}"), RunDesign(name, room=room)
        why = run_c(x, design, [], a.seed, a.stall)
        diff, count = compare(design, rtl, x)
        bad += [f"room {n}: {y}" for y in why + diff]
    return bad, count, {}, time.time() - t0


def plant(m, a):
    """Tries a planted bug on one configuration and room after the other until it is caught: [(where, what was seen)]. Runs after ``check``."""
    (engine, *edit), tried = MUTANTS[m], []
    for name in a.configs:
        if engine not in (None, name.split("-")[0]):
            continue
        base = OUT / f"{name}-s{a.seed}/rtl"
        for n, room in rooms(name, a).items():
            x, design = prepare(name, a, m), RunDesign(name, edit, room=room)
            rtl = {c.name: items(base / f"{c.name}.rtl") for c in design.channels}
            why = run_c(x, design, [], a.seed, a.stall, edit)
            tried.append((f"{name} room {n}", (why + compare(design, rtl, x)[0] or [None])[0]))
            if tried[-1][1]:
                shutil.rmtree(x)
                return tried
    return tried


def main():
    ap = arguments(__doc__)
    ap.add_argument("--room", type=int, nargs="+", default=[0, 64], help="items in the channels of the beats; 0: as in the RTL")
    a = parse(ap)
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.j) as ex:
        failed = report([(c, ex.submit(check, c, a)) for c in a.configs])
        planted = [(m, ex.submit(plant, m, a)) for m in (MUTANTS if a.mutants else ())]
        for m, f in planted:
            tried = f.result()
            if tried:
                where, why = tried[-1]
                failed |= not why
                print(f"planted {m}: " + (f"caught in {where}: {why.strip()[:150]}" if why else f"NOT CAUGHT in {len(tried)}"))
    return failed


if __name__ == "__main__":
    sys.exit(main())
