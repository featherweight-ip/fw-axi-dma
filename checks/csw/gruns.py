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
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import gform
import pick
from pform import DUMP, FILL, LOGS, ROOT, Design, arguments, build_rtl, compare, config, items, once, parse, report, run_c, run_rtl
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
    if (argc != {args}) return 2;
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
        if (busy || moved) {{ {tick}busy = eng_run(&t);{tock} }}{rest}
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


# With the shared memory object: its bytes, also as words like the arrays of `ram`; and (`LOOK`) for each accelerator the sum of the destination at each `done`,
# as `SEEN` of pform.py has it.
OBJECT = """static union {{ uint8_t bytes[{size}]; uint{dw}_t w[{mems}][{words}]; }} ram;
static sim_mem_t shared;"""
LOOK = """
static struct {{ const void *job, *done; u128 (*pack)(const void *); u128 *jobs; long n_jobs, n_done; FILE *f; }} fast[{channels}];
static void look(const void *c, const void *item) {{
    for (int k = 0; k < {channels}; k++) {{
        if (fast[k].job && fast[k].job == c) {{
            fast[k].jobs = realloc(fast[k].jobs, (fast[k].n_jobs + 1) * sizeof(u128));
            fast[k].jobs[fast[k].n_jobs++] = fast[k].pack(item); }}
        if (fast[k].done && fast[k].done == c) {{
            if (fast[k].n_done == fast[k].n_jobs) {{ puts("a `done` without a job"); exit(1); }}
            const u128 j = fast[k].jobs[fast[k].n_done++];
            const uint32_t at = (uint32_t)(j >> 28) & ~{low}u, len = (uint32_t)(j >> 8) & 0xfffff;
            uint32_t sum = 0;
            for (uint32_t i = 0; i < len; i++) sum = sum * 31 + (at + i < sizeof(ram) ? ram.bytes[at + i] : 0);
            fprintf(fast[k].f, "%x\\n", sum); }} }} }}"""
# A processor that touches one word, as `PROCESSOR` of pform.py: the program's third argument is that of `+touch=`, or empty. The clocks in it count
# only with `timed`; without it, time in this C only orders things. The access comes between two calls of `eng_run`: after the one that took the N-th job, so its claims are there and its
# copy is not over; or after the one that gave the N-th `done`.
PROCESSOR = """static struct {{ int on, on_done, ch, n, write, who, begun; unsigned at, clocks; uint64_t due, state; }} cpu;
static long taken(int ch) {{
{taken}
    return -1; }}
static void processor(void) {{
    if (!cpu.on || (cpu.on_done ? fast[cpu.ch].n_done : taken(cpu.ch)) < cpu.n) return;
    if (!cpu.begun) {{ cpu.begun = 1; cpu.due = shared.now + (shared.timed ? cpu.clocks : 0); }}
    if (!sim_mem_until(&shared, &cpu.state, cpu.due)) return;
    cpu.on = 0;
    uint64_t v = 0;
    memcpy(&v, ram.bytes + cpu.at, shared.word);
    if (cpu.write) sim_mem_write(&shared, cpu.who, cpu.at, v, ~(uint64_t)0);
    else sim_mem_read(&shared, cpu.who, cpu.at);
    puts("touched"); }}"""
CPU_SETUP = """    if (argv[3][0]) {{
        cpu.on = 1; cpu.who = zsp_mem_enter(&shared.m, "the processor");
        if (sscanf(argv[3], "%d,%d,%d,%u,%d,%x", &cpu.on_done, &cpu.ch, &cpu.n, &cpu.clocks, &cpu.write, &cpu.at) != 6 || cpu.ch < 0 || cpu.ch >= {channels}
            || !fast[cpu.ch].job || cpu.at > sizeof(ram) - shared.word) {{ puts("touch: no such access, or not at the job of an accelerator"); return 2; }}
    }}"""
# With a time in clocks (`timed` of sim_mem.h). Nothing moves any more once no item entered a channel or left through a pin in two calls: then it is the next clock
# in which something is due. A burst that waits in a memory is asked again and again, so `TURNS` limits how often in one call: it says that there is more to do. `CLOCK` writes down when each `done` leaves.
REST = """
        static long seen; static int quiet;
        quiet = moved || pushes != seen ? 0 : quiet + 1; seen = pushes;
        if (quiet < 2) busy = 1;
        else if (sim_mem_next(&shared)) {{ busy = 1; quiet = 0; }}"""
TURNS = 256
CLOCK = """fprintf(clk_{n}, "%llu\\n", (unsigned long long)shared.now); """
METHODS = {"now": "sim_mem_now", "claim": "sim_mem_claim", "release_": "sim_mem_release", "copy": "sim_mem_copy", "read": "sim_mem_read",
           "write": "sim_mem_write", "turn": "sim_mem_turn", "until_": "sim_mem_until", "move": "sim_mem_move"}


class RunDesign(Design):
    form = "gform"
    has_object = True
    object_header = ROOT / "checks/csw/sim_mem.h"
    timed = False           # with the shared memory object: `now` is in clocks (`timing.py`)
    processor = False       # with the shared memory object: a processor that touches one word (`conflicts.py`)

    def __init__(self, name, *args, **more):
        self.memories = config(name)[0].get("memories", ())     # "<instance>.<array>"
        super().__init__(name, *args, **more)

    def generate(self, types, comps):
        self.prog = GformProgram(types)
        size = {ch.name: max(ch.capacity, self.room.get(ch.name, 0)) for ch in self.channels}
        self.ctype = {ch.name: self.prog.run_channel(ch.item_type, size[ch.name]) for ch in self.channels}
        self.in_object = bool(self.versions) and self.versions.memory == "object"
        if self.in_object:
            self.prog.objects.bind("mem_if", "sim_mem_t", header=str(self.object_header), functions=METHODS)
        self.prog.cluster_runs("eng", comps, self.channels, size)

    def at_rest(self, name):
        """How many items channel ``name`` holds when all jobs are done. `free` of an accelerator: `take_job` takes nothing from it for its first
        `shared.ROOM` jobs, and each job puts one item there."""
        k = re.fullmatch(r"ch(\d+)\.free", name)
        if not (k and self.versions and self.versions[int(k[1])] == "accel"):
            return "0"
        room = re.search(r"parameter int ROOM\s*= (\d+)", pick.MEM_IF.read_text())[1]
        return f"(fast[{k[1]}].n_jobs < {room} ? fast[{k[1]}].n_jobs : {room})"

    def object_setup(self, look=True):
        """The shared memory object, as `object_text` of pform.py sets it up: (its C, what `main` does first). ``look``: with the sums of `LOOK`."""
        eng, dw, unal = config(self.name)
        n, mems = len(self.versions), len(self.memories)
        out = [f"    zsp_mem_init(&shared.m, ram.bytes, sizeof(ram)); shared.word = {dw // 8}; shared.timed = {int(self.timed)}; shared.next = UINT64_MAX;"]
        out += [f"    {p} = &shared;" for p in self.prog.objects.pointers.values()]
        out += [f'    zsp_mem_set_name(&shared.m, {k}, "channel {k}");' for k in range(n)] + [f'    zsp_mem_set_name(&shared.m, {n}, "the owner of the sources");']
        for path, member in self.prog.inputs["eng"].items():
            inst, _, port = path.rpartition(".")
            if port != "who":
                raise SystemExit(f"{path}: an input that this bench does not know")
            out.append(f'    t.{member} = zsp_mem_enter(&shared.m, "tb.dut.{inst.rpartition(".")[0]}");')
        out += [f"    sim_mem_claim(&shared, {who}, {base}, {size}, {int(mode == 'EXCLUSIVE')});" for who, base, size, mode in eng["claims"]
                if self.versions[who:who + 1] != ["accel"]]
        out += [f'    fast[{k}].job = &t.c_job{k}; fast[{k}].done = &t.c_done{k}; fast[{k}].pack = pack_job{k}; fast[{k}].f = file("seen{k}", "c", "w");'
                for k, v in enumerate(self.versions) if v == "accel" and look]
        text = (OBJECT + LOOK * look).format(size=mems << 16, dw=dw, mems=mems, words=(1 << 16) * 8 // dw, channels=n, low=0 if unal else dw // 8 - 1)
        if self.processor:
            text += "\n" + PROCESSOR.format(taken="\n".join(f"    if (ch == {k}) return fast[{k}].n_jobs - (long){self.ctype[f'job{k}'].c_name}_items(&t.c_job{k});"
                                                           for k, v in enumerate(self.versions) if v == "accel"))
            out.append(CPU_SETUP.format(channels=n))
        return text, out

    def few_turns(self, text):
        for m in self.memories:
            text = once(rf"(static int eng_{c_ident(m.rpartition('.')[0])}_run\([^;]*;\s*uint32_t left = )65536u;", rf"\g<1>{TURNS}u;", text, m)
        return text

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
                clock = self.timed and n.startswith("done")
                pins.append(DRAIN.format(n=n, c=c.c_name).replace("see(", CLOCK.format(n=n) + "see(" if clock else "see("))
                if clock:
                    files.append(f"static FILE *clk_{n};")
                    setup.append(f'    clk_{n} = file("{ch.name}", "clk", "w");')
            finish.append(f'    if ({c.c_name}_items(&t.c_{n}) != {self.at_rest(ch.name)}) printf("left {ch.name} %u\\n", {c.c_name}_items(&t.c_{n}));')
        place, logs = (lambda i, m: f"t.m_{m}"), LOGS
        if self.in_object:
            place = lambda i, m: f"ram.w[{i}]"
            text, more = self.object_setup()
            files.append(text)
            setup += more
            logs = "static void look(const void *c, const void *item);\n" + once(r"see\(c, item, 0\); \}\}", "see(c, item, 0); look(c, item); }}", LOGS, "LOGS")
        rest = ""
        if self.timed:
            logs = once(r"    static long pushes;\n", "", once(r"static void on_push\(", "static long pushes;\nstatic void on_push(", logs, "LOGS"), "LOGS")
            rest = REST.format()
        setup += [f'    FILL({place(i, m)}, "{m}.in");' for i, m in enumerate(self.memories)]
        finish += [f'    DUMP({place(i, m)}, "{m}.c");' for i, m in enumerate(self.memories)]
        return ("static void on_push(const void *c, const void *item);\n#define ZSP_ON_PUSH on_push\n"
                "#include <stdio.h>\n#include <stdlib.h>\n"
                "#define ZSP_GFORM_CHECK(c, t) do { if (!(c)) { puts(t); exit(1); } } while (0)\n" + (self.few_turns(self.prog.text()) if self.timed else self.prog.text())
                + logs.format(channels="", count=len(self.channels), packs=self.packs())
                + FILL + DUMP + MAIN.format(args=4 if self.processor else 3, rest=rest, tick="shared.now++; " if self.in_object and not self.timed else "", tock=" processor();" if self.processor else "", files="\n".join(files), setup="\n".join(setup), pins="\n".join(pins), finish="\n".join(finish)))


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
