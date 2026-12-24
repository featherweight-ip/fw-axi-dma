"""How fast an engine runs: Verilator at full optimization against the C, on the same input, without stalls.

    python checks/csw/speed.py [rd-32 rd-64 wr-32 wr-64 ..] [--buf N] [--copies N] [--only NAME ..]

Programs: `orig` (verilog-axi's engine with our pins), `rtl-p` and `rtl-g` (our two forms), all three Verilated with -O3, no
trace, no assertions (our sources need `--timing`: the tasks of `rv_if` wait for the clock); `c-p` and `c-g`, the generated C with -O3;
`c-pr` and `c-gr`, the same two in runs, whose pins copy whole spans;
`c-gpr`, the P-form in runs in the program of `c-gr`, without rt-core. All of them read their input from arrays and
write their output to arrays, both filled or read outside the timed part, and are driven by the simplest loop there is.
What that costs alone is measured too, in the same program: `bench`, for Verilator the same loop around an empty model with
the same pins, for C one copy of all items in and out.

Inputs: `long`, that of `pform.py`, where nearly all beats belong to one transfer of 590 KB; `short`, the same mix
without it (up to about 700 bytes, some to the end of a 4 KB page). A beat is an item of the busiest input (R or AXIS).

The speed of a small simulator varies up to 2x between identical copies of its file (cache placement), so several copies
run, one at a time; each repeats the input for a while and gives its fastest pass. Shown: the best copy, and the worst in
brackets. The output items of the last pass must be the same in all programs, and `c-g` must need the clocks of `rtl-g`.
One exception: from the original write engine only the number of items must agree. It ignores a partial `tkeep` in the middle
of a frame and reports another length for some short frames; how many items differ is shown.

Two engines on one memory (`sys-32` and so on, see `system.py`): only `rtl-g`, `c-g`, `c-gr` and `c-gpr`. The memory is inside, so a beat is one
that leaves at AXIS of either engine. In `long` each engine has a transfer of 590 KB. `--parts` shows for `c-gr` and `c-gpr` how the time is divided
among the modules, by the clock counter of the processor read around each call (x86; this adds some ns per call).

Copy systems (`copy-32` to `copy8m4-64u`, see `syscopy.py`): the same programs as for two engines, and `orig`, the system with the engines of verilog-axi in the
place of ours; `rtl-a` and `c-a`, an accelerator in each channel, on the shared memory object, in Verilator and in C (`--pick accel,memory=object` of `system.py`).
The object in Verilator has the bandwidth of our engines with `--buf 1` (`WORD` in `mem_if.sv`), so with `--buf 2` `rtl-a` needs more clocks than `rtl-g`. A beat is one of a copy: read, moved
and written. All jobs are inside the memories; in `long` they have between a half and all of the part of the memory that a channel writes
(16 KB with two channels), in `short` up to 700 bytes. The statuses and the memories are checked against the jobs.

Only with `--only` (copy systems): `c-gro`, `c-gr` with the memories on the shared object; `c-grt` and `c-at`, that and `c-a` with the time in clocks (`timed` of sim_mem.h).
Their clocks are those of that time; the difference in ns/beat is what the time costs.

`--pause N` (copy systems): a channel gets its next job N clocks after the `done` of the one before, and its first after N clocks and 7 more for each
channel before it, much as in `bench/sizing/top.sv`. So one job of a channel is under way at a time. Verilator simulates all clocks of the pause.
The C in runs has no clocks: when nothing moves any more, its driver goes to the end of the next pause. Its jobs take no time there, so they
never overlap those of other channels, unless the pause ends of two channels are the same. `c-g` goes there too, but counts the clocks, and must have those of `rtl-g`.
`--inputs blocks`: 4 KB blocks, aligned, each channel from memory k to k + 1, as in `bench/sizing`.

Output: `rundir/csw/speed/`. Verilated programs are kept until their sources change."""
import argparse
import hashlib
import random
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pform
import pick
import system
import zuspec.be.sw
import zuspec.rt.core as rt
from zuspec.be.sw.proc.types import c_ident
from gform import GDesign
from gruns import RunDesign
from pform import CONFIGS, DUMP, FILL, ROOT, Design, config, defines, items, sources

OUT = ROOT / "rundir/csw/speed"
PROGRAMS = ("orig", "rtl-p", "rtl-g", "c-p", "c-g", "c-pr", "c-gr", "c-gpr", "rtl-a", "c-a")   # c-pr, c-gr: c-p and c-g in runs, with room for --room items in the channels of the beats
OBJECT = {"c-gro": ("gform", 0), "c-grt": ("gform", 1), "c-a": ("accel", 0), "c-at": ("accel", 1)}     # on the shared object: the channels, and if `now` is in clocks
INPUTS = {"long": {}, "short": dict(n=2000, big=False)}
NO_ZERO = {"wr": dict(zero=0)}      # the original write engine runs away on a transfer of length 0

# Both languages: arrays of items in the program's own type T_<k>, and the passes. The includer defines `from_<k>`, `to_<k>`
# (from and to u128), `learn` (one pass that ends when nothing moves), `pass` and `bench`; these return the clocks.
ACCEL = "accel,memory=object"
SHARE = ["-idirafter", str(Path(zuspec.be.sw.__file__).parent / "share/include")]

COMMON = """
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
typedef unsigned __int128 u128;
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e9 + t.tv_nsec; }
static long get_items(const char *name, u128 **v) {
    char s[200]; long n = 0, cap = 1024;
    snprintf(s, sizeof(s), "%s.in", name);
    FILE *f = fopen(s, "r"); if (!f) { perror(s); exit(2); }
    *v = (u128 *)malloc(cap * sizeof(u128));
    while (fgets(s, sizeof(s), f)) {
        u128 x = 0; for (char *p = s; *p > ' '; p++) x = x << 4 | (u128)(*p <= '9' ? *p - '0' : *p - 'a' + 10);
        if (n == cap) *v = (u128 *)realloc(*v, (cap *= 2) * sizeof(u128));
        (*v)[n++] = x; }
    fclose(f); return n; }
static FILE *out_file(const char *name, const char *ext) {
    char s[200]; snprintf(s, sizeof(s), "%s.%s", name, ext);
    FILE *f = fopen(s, "w"); if (!f) { perror(s); exit(2); } return f; }
static void put_hex(FILE *f, u128 v) { fprintf(f, "%llx%016llx\\n", (unsigned long long)(v >> 64), (unsigned long long)v); }
static void die(const char *s) { fprintf(stderr, "%s\\n", s); exit(1); }
"""
CHANNEL = """static T_{k} *v_{k}; static long i_{k}, n_{k}, max_{k};   /* items, those done in this pass, those there are, room */
"""
MAIN = """
int main(int argc, char **argv) {{
    if (argc != 3) return 2;
    double budget = atof(argv[2]) * 1e6, best = 1e30, bare = 1e30, t0, t1, end; long clocks, total = 0;
{load}
    begin();
    learn();
{learned}
    end = now() + budget;
    for (int r = 0; r < 3 || now() < end; r++) {{
        t0 = now(); clocks = pass(total); t1 = now();
        if (t1 - t0 < best) best = t1 - t0;
{same}
    }}
{dump}
    end = now() + budget / 4;
    for (int r = 0; r < 3 || now() < end; r++) {{ t0 = now(); bench(total); t1 = now(); if (t1 - t0 < bare) bare = t1 - t0; }}
{end}    printf("%.0f %.0f %ld\\n", best, bare, clocks);
    return 0; }}
"""


def main_text(design, memories=(), end=""):
    """`main` and the declarations before it. ``memories``: (name, array in C) of each to dump; ``end``: what `main` does last. The items of the output channels are counted in `learn`."""
    chans, load, learned, same, dump = design.channels, [], [], [], []
    extra = 1 << 20 if getattr(design, "memories", ()) else 1000        # what a memory inside gives is no input item
    for k, c in enumerate(chans):
        if c.producer.is_pins:
            load.append(f'    {{ u128 *x; n_{k} = get_items("{c.name}", &x); v_{k} = (T_{k} *)malloc(n_{k} * sizeof(T_{k}) + 64);\n'
                        f"      for (long i = 0; i < n_{k}; i++) from_{k}(&v_{k}[i], x[i]);\n      free(x); max_{k} = n_{k}; total += n_{k}; }}")
            learned.append(f'    if (i_{k} != n_{k}) die("input left: {c.name}");')
        elif c.consumer.is_pins:
            learned.append(f"    n_{k} = i_{k};")
            dump.append(f'    {{ FILE *f = out_file("{c.name}", argv[1]); for (long i = 0; i < n_{k}; i++) put_hex(f, to_{k}(&v_{k}[i])); fclose(f); }}')
        if c.producer.is_pins or c.consumer.is_pins:
            same.append(f'        if (i_{k} != n_{k}) die("another number of items: {c.name}");')
    dump += [f'    {{ char s[200]; snprintf(s, sizeof(s), "{m}.%s", argv[1]); DUMP({x}, s); }}' for m, x in memories]
    # room for outputs: never more than a few items per input item (checked in the learning pass)
    for k, c in enumerate(chans):
        if c.consumer.is_pins:
            load.append(f"    max_{k} = 2 * total + {extra}; v_{k} = (T_{k} *)calloc(max_{k}, sizeof(T_{k}));")
    learned.append("    total = " + " + ".join(f"n_{k}" for k, c in enumerate(chans) if c.producer.is_pins or c.consumer.is_pins) + ";")
    return MAIN.format(load="\n".join(load), learned="\n".join(learned), same="\n".join(same), dump="\n".join(dump), end=end)


# ---- Verilator

RTL_LOOP = """
template <class T> static void from(T *w, u128 v) {{ if constexpr (std::is_integral_v<T>) *w = (T)v;
    else for (size_t i = 0; i < sizeof(T) / 4; i++) (*w)[i] = (uint32_t)(v >> 32 * i); }}
template <class T> static u128 to(const T *w) {{ if constexpr (std::is_integral_v<T>) return *w;
    else {{ u128 v = 0; for (int i = sizeof(T) / 4 - 1; i >= 0; i--) v = v << 32 | (*w)[i]; return v; }} }}
{conv}
/* The same pins with nothing behind them: every input is taken, every output is there until its items are out. */
struct Empty {{
    CData clk, rst; {pins}
    __attribute__((noinline)) void eval() {{ asm volatile("" ::: "memory"); if (!clk) {{ {empty} }} }}
}};
static V{top} *dut; static Empty empty;
template <bool LEARN, class D> static long loop(D &d, long left) {{
    long n = 0, idle = 0;
{first}
    for (;;) {{
        d.clk = 0; d.eval();
        int moved = 0;
{move}
        d.clk = 1; d.eval(); n++;
{next}{wake}
        if (LEARN) {{ idle = moved ? 0 : idle + 1; if (idle == {quiet}) break; }}
        else {{ left -= moved; if (!left) break; if (n > 100000000) die("the model hangs"); }}
    }}
    return n; }}
static void begin() {{
    dut = new V{top}; auto &d = *dut;
{ready}
    d.rst = 1; for (int i = 0; i < 10; i++) {{ d.clk = i & 1; d.eval(); }}
    d.rst = 0; }}
static void learn() {{ loop<true>(*dut, 0); }}
static long pass(long total) {{ return loop<false>(*dut, total); }}
static void bench(long total) {{ loop<false>(empty, total); }}
"""


# ---- pauses: `lim` jobs of a channel may go in, `seen` are done, the next one may go in at clock `due`

def pairs(design):
    """The jobs of each channel and their `done`, as numbers of channels: {k of job<n>: k of done<n>}."""
    num = {c.name: k for k, c in enumerate(design.channels)}
    return {k: num["done" + n[3:]] for n, k in num.items() if re.fullmatch(r"job\d+", n)}


def limit(k, jobs):
    return f"lim_{k}" if k in jobs else f"n_{k}"


def pause_state(jobs):
    return "".join(f"static long lim_{k}, seen_{k}, due_{k};\n" for k in jobs)


def pause_first(jobs, pause):
    return [f"    lim_{k} = seen_{k} = 0; due_{k} = {pause + 7 * i};" for i, k in enumerate(jobs)]


def pause_wake(jobs, pause, clock, then=""):
    """After each clock: a pause begins with each `done`, and at its end one more job may go in."""
    return [f"        if (i_{d} != seen_{k}) {{ seen_{k} = i_{d}; due_{k} = {clock} + {pause}; }}\n"
            f"        if (lim_{k} == seen_{k} && lim_{k} < n_{k} && {clock} >= due_{k}) {{ lim_{k}++; {then}}}" for k, d in jobs.items()]


def pause_skip(jobs, clock):
    """When nothing moves: go on to the end of the pause that ends first."""
    ends = "\n".join(f"            if (lim_{k} == seen_{k} && lim_{k} < n_{k} && due_{k} < next) next = due_{k};" for k in jobs)
    return f"        if (!more && !moved) {{\n            long next = 1L << 62;\n{ends}\n            if (next < 1L << 62 && next > {clock}) {clock} = next; }}"


def original(eng, unal):
    """verilog-axi's engine and the wrapper that gives it our pins."""
    side, top = eng["top"][:2], eng["top"]
    core = (ROOT / f"packages/verilog-axi/rtl/axi_dma_{side}.v").read_text().replace("`default_nettype none", "").replace("`resetall", "")
    if unal:
        core, n = re.subn(r"(parameter ENABLE_UNALIGNED = )0", r"\g<1>1", core)
        assert n == 1, n
    pkg = next(f for f in sources(eng, "gform") if f.name.endswith("_types_pkg.sv"))
    return {pkg.name: pkg.read_text(), f"axi_dma_{side}.v": core, f"{top}.sv": (ROOT / f"checks/ppa/orig/{top}.sv").read_text()}


def accelerated(name, design):
    """A copy system with an accelerator in each channel, and the shared memory object beside it: ({file name: text}, the files as arguments for Verilator)."""
    eng, dw, _ = config(name)
    versions = system.picked(name, ACCEL)
    shared = [ROOT / "model/mem_if.sv", *(f for f in sources(eng, "gform") if pick.is_shared(f))]
    libs = pick.copies({"accel": sources(eng, "accel")})
    libs["object"] = pick.copies({"object": [pick.OBJECT]}, shared=True)["object"]
    ports, pins = ["input logic clk", "input logic rst"], [".clk(clk)", ".rst(rst)"]
    for c in design.channels:
        if c.producer.is_pins or c.consumer.is_pins:
            way, back, p = ("input", "output", c.producer.pins) if c.producer.is_pins else ("output", "input", c.consumer.pins)
            ports += [f"{way} logic {p['valid']}", f"{back} logic {p['ready']}", f"{way} logic [{design.width(c) - 1}:0] {p['data']}"]
            pins += [f".{x}({x})" for x in p.values()]
    tb = (f"module tb (\n  {(','  + chr(10) + '  ').join(ports)}\n);\n{pform.object_memory(eng, dw, versions, 'rtl-a')}"
          f"  final dump();\n  {eng['top']} dut ({', '.join(pins)});\nendmodule\n")
    src = {**{f.name: f.read_text() for f in shared}, "tb.sv": tb, "pick.sv": pick.config(versions),
           **{f"{lib}/{n}": t for lib, texts in libs.items() for n, t in texts.items()}}
    here = Path()
    return src, ["main.cpp", *pick.arguments(here, [here / f.name for f in shared], libs)]


def rtl_main(eng, design, pause=0):
    jobs = pairs(design) if pause else {}
    top, conv, pins, empty, first, move, nxt, ready, offer, chan = eng["top"], [], [], [], [], [], [], [], [], ""
    for k, c in enumerate(design.channels):
        if not (c.producer.is_pins or c.consumer.is_pins):
            continue
        p = (c.producer if c.producer.is_pins else c.consumer).pins
        v, r, x = p["valid"], p["ready"], p["data"]
        chan += f"typedef std::remove_reference_t<decltype(V{top}::{x})> T_{k};\n" + CHANNEL.format(k=k)
        pins.append(f"CData {v}, {r}; T_{k} {x};")
        conv.append(f"static void from_{k}(T_{k} *w, u128 v) {{ from(w, v); }}\nstatic u128 to_{k}(const T_{k} *w) {{ return to(w); }}")
        first.append(f"    i_{k} = 0;")
        if c.producer.is_pins:
            empty.append(f"{r} = 1;")
            first.append(f"    d.{v} = 0;" if k in jobs else f"    d.{v} = n_{k} > 0; if (n_{k}) d.{x} = v_{k}[0];")
            move.append(f"        bool x_{k} = d.{v} & d.{r}; moved += x_{k};")
            nxt.append(f"        if (x_{k}) {{ if (++i_{k} < {limit(k, jobs)}) d.{x} = v_{k}[i_{k}]; else d.{v} = 0; }}")
            if k in jobs:
                offer.append(f"        if (!d.{v} && i_{k} < lim_{k}) {{ d.{x} = v_{k}[i_{k}]; d.{v} = 1; }}")
        else:
            job = next((j for j, done in jobs.items() if done == k), None)
            empty.append(f"{v} = i_{k} < {f'n_{k}' if job is None else f'i_{job}'};")
            ready.append(f"    d.{r} = 1;")
            move.append(f'        if (d.{v}) {{ if (LEARN && i_{k} >= max_{k}) die("too many items"); v_{k}[i_{k}++] = d.{x}; moved++; }}')
    first += pause_first(jobs, pause)
    wake = "".join("\n" + x for x in [*pause_wake(jobs, pause, "n"), *offer])
    return (f'#include <type_traits>\n#include "V{top}.h"\ndouble sc_time_stamp() {{ return 0; }}\n' + COMMON + chan + pause_state(jobs)
            + RTL_LOOP.format(top=top, wake=wake, quiet=40000 + pause, **{n: "\n".join(t) for n, t in dict(conv=conv, first=first, move=move, next=nxt, ready=ready).items()},
                              pins=" ".join(pins), empty=" ".join(empty))
            + main_text(design, end="    dut->final();\n" if eng.get("memories") else ""))


def build_rtl(name, kind, design, buf, pause=0):
    eng, dw, unal = config(name)
    alone, files = kind == "orig" and not eng.get("beats"), None
    if kind == "rtl-a":
        src, files = accelerated(name, design)
    elif alone:
        src = original(eng, unal)
    else:
        src = {f.name: f.read_text() for f in sources(eng, {"orig": "orig", "rtl-p": "pform", "rtl-g": "gform"}[kind])}
        for m in eng.get("memories", ()):
            f = eng["top"] + ".sv"
            src[f] = src[f].replace("endmodule", f'    initial $readmemh("{m}.in", {m});\n    final $writememh("{m}.{kind}", {m});\nendmodule')
    src["main.cpp"] = rtl_main(eng, design, pause)
    # the options of bench/sizing/run.sh
    cmd = ["verilator", "--cc", "--exe", "--build", "-j", "1", "-O3", "--x-assign", "fast", "--x-initial", "fast", "--no-assert", "--no-timing" if alone else "--timing",
           "-Wno-fatal", "-Wno-lint", "-Wno-style", "-Wno-MULTIDRIVEN", "-CFLAGS", "-O3", "-MAKEFLAGS", "OPT_FAST=-O3",
           *(["--prefix", "V" + eng["top"]] if files else ["--top-module", eng["top"]]), *(f"-D{k}={v}" for k, v in {**defines(eng, dw, unal), "RV_BUF": buf}.items()), "--Mdir", "obj", "-o", "../m", *(files or src)]
    ver = subprocess.run(["verilator", "--version"], capture_output=True, text=True, check=True).stdout
    d = OUT / f"{name}-{kind}-{f'pause{pause}-' if pause else ''}{hashlib.sha256(repr((ver, cmd, src)).encode()).hexdigest()[:12]}"
    if not (d / "ok").exists():
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        for f, t in src.items():
            (d / f).parent.mkdir(exist_ok=True)
            (d / f).write_text(t)
        r = subprocess.run(cmd, cwd=d, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (d / "build.log").write_text(r.stdout)
        if r.returncode:
            raise SystemExit(f"Verilator: {d}/build.log\n" + "\n".join(r.stdout.splitlines()[-8:]))
        (d / "ok").touch()
    return d / "m"


# ---- C

C_BENCH = """
static void bench(long total) {{ (void)total;
{bare}
}}
"""
# One clock per turn; the engine is left out where it says that it has nothing to do.
G_LOOP = """
static eng_t t;
static int more = 1;
static void begin(void) {{ eng_init(&t); eng_reset(&t);{fill} }}
static inline __attribute__((always_inline)) long loop(const int LEARN, long left) {{
    long n = 0, idle = 0;
{first}
    for (;;) {{
        int moved = 0;
{pins}
        if (more) more = eng_edge(&t);
        n++;{wake}
        if (LEARN) {{ idle = moved ? 0 : idle + 1; if (idle == {quiet}) break; }}
        else {{ left -= moved; if (!left) break; if (n > 100000000) die("the model hangs"); }}
    }}
    return n; }}
static void learn(void) {{ loop(1, 0); }}
static long pass(long total) {{ return loop(0, total); }}
"""
# Many clocks per turn: all that fits goes in, each module runs, all that came goes out.
GR_LOOP = """{object}
static eng_t t;
static void begin(void) {{ eng_init(&t);{fill} }}
static inline __attribute__((always_inline)) long loop(const int LEARN) {{
    (void)LEARN;{clock}
{first}
    for (int more = 1, moved = 1; more || moved; ) {{
        moved = 0;
{pins}
        {tick}more = eng_run(&t);
{drains}{wake}{rest}
    }}{passed}
    return {clocks}; }}
static void learn(void) {{ loop(1); }}
static long pass(long total) {{ (void)total; return loop(0); }}
"""
# As `REST` of gruns.py: the next clock in which something is due, once nothing moved in two calls.
GR_REST = """
        static long seen; static int quiet;
        quiet = moved || pushes != seen ? 0 : quiet + 1; seen = pushes;
        if (quiet < 2) more = 1;
        else if (sim_mem_next(&shared)) { more = 1; quiet = 0; }"""
PUSHES = "static long pushes;\n#define ZSP_ON_PUSH(c, item) (pushes++)\n"
# `s`: items side by side in the ring
GR_FEED = """        for (uint32_t s; i_{k} < {n} && (s = {c}_places({x})); ) {{
            uint32_t e = sizeof(({x})->q) / sizeof(T_{k}), w = ({x})->put & (e - 1);
            if (s > e - w) s = e - w;
            if (s > {n} - i_{k}) s = {n} - i_{k};
            memcpy(&({x})->q[w], &v_{k}[i_{k}], s * sizeof(T_{k})); i_{k} += s; {c}_pushed({x}, s); moved = 1; }}"""
GR_DRAIN = """        for (uint32_t s; (s = {c}_items({x})); ) {{
            uint32_t e = sizeof(({x})->q) / sizeof(T_{k}), w = ({x})->get & (e - 1);
            if (s > e - w) s = e - w;
            if (LEARN && i_{k} + s > max_{k}) die("too many items");
            memcpy(&v_{k}[i_{k}], &({x})->q[w], s * sizeof(T_{k})); i_{k} += s; {c}_popped({x}, s); moved = 1; }}"""
P_FEED = """static zsp_frame_t *feed_{k}(zsp_timebase_t *tb, zsp_thread_t *th, int idx, va_list *a) {{ (void)a;
    if (!idx) return start(th, feed_{k});
    while (ch_{k}.n < {cap}) {{
        if (i_{k} == n_{k}) return zsp_timebase_return(th, 0);
        ch_{k}.q[ch_{k}.w] = v_{k}[i_{k}++]; {c}_push(tb, &ch_{k}); }}
    ch_{k}.putter = th; th->flags |= ZSP_THREAD_FLAGS_BLOCKED; return th->leaf; }}
"""
P_DRAIN = """static zsp_frame_t *drain_{k}(zsp_timebase_t *tb, zsp_thread_t *th, int idx, va_list *a) {{ (void)a;
    if (!idx) return start(th, drain_{k});
    while (ch_{k}.n) {{
        if (learning && i_{k} >= max_{k}) die("too many items");
        v_{k}[i_{k}++] = ch_{k}.q[ch_{k}.r]; {c}_pop(tb, &ch_{k}); }}
    ch_{k}.getter = th; th->flags |= ZSP_THREAD_FLAGS_BLOCKED; return th->leaf; }}
"""
# The same in runs, as a memory would do it that moves a burst at a time.
PR_FEED = """static zsp_frame_t *feed_{k}(zsp_timebase_t *tb, zsp_thread_t *th, int idx, va_list *a) {{ (void)a;
    if (!idx) return start(th, feed_{k});
    for (uint32_t s; (s = {c}_places(&ch_{k})); ) {{
        if (i_{k} == n_{k}) return zsp_timebase_return(th, 0);
        if (s > n_{k} - i_{k}) s = n_{k} - i_{k};
        memcpy(&ch_{k}.q[ch_{k}.w], &v_{k}[i_{k}], s * sizeof(T_{k})); i_{k} += s; {c}_pushed(tb, &ch_{k}, s); }}
    ch_{k}.putter = th; th->flags |= ZSP_THREAD_FLAGS_BLOCKED; return th->leaf; }}
"""
PR_DRAIN = """static zsp_frame_t *drain_{k}(zsp_timebase_t *tb, zsp_thread_t *th, int idx, va_list *a) {{ (void)a;
    if (!idx) return start(th, drain_{k});
    for (uint32_t s; (s = {c}_items(&ch_{k})); ) {{
        if (learning && i_{k} + s > max_{k}) die("too many items");
        memcpy(&v_{k}[i_{k}], &ch_{k}.q[ch_{k}.r], s * sizeof(T_{k})); i_{k} += s; {c}_popped(tb, &ch_{k}, s); }}
    ch_{k}.getter = th; th->flags |= ZSP_THREAD_FLAGS_BLOCKED; return th->leaf; }}
"""
P_LOOP = """
static void begin(void) {{ zsp_alloc_malloc_init(&al); zsp_timebase_init(&tb, &al, ZSP_TIME_NS);
{threads} }}
static long pass(long total) {{ (void)total;
{first}
    while (zsp_timebase_run(&tb)) ;
    return 0; }}
static void learn(void) {{ learning = 1; pass(0); learning = 0; }}
"""


def c_main(kind, design, pause=0):
    """The generated C with its driver."""
    jobs = pairs(design) if pause else {}
    types, chan, bare, body = design.prog.types, "", [], ""
    ends = [(k, c, design.ctype[c.name]) for k, c in enumerate(design.channels) if c.producer.is_pins or c.consumer.is_pins]
    for k, ch, c in ends:
        s = c.item.struct
        chan += (f"typedef {types.store(c.item)} T_{k};\n" + CHANNEL.format(k=k)
                 + (f"static void from_{k}(T_{k} *w, u128 v) {{ *w = {types.unpack(c.item, 'v') if s else 'v'}; }}\n" if ch.producer.is_pins
                    else f"static u128 to_{k}(const T_{k} *w) {{ return {types.pack(c.item, '(*w)') if s else '*w'}; }}\n"))
        bare.append(f"    for (long i = 0; i < n_{k}; i++) {{ static T_{k} x; " + (f"x = v_{k}[i];" if ch.producer.is_pins else f"v_{k}[i] = x;")
                    + ' asm volatile("" :: "m"(x) : "memory"); }')
    first = [f"    i_{k} = 0;" for k, _, _ in ends]
    first += pause_first(jobs, pause)
    chan += pause_state(jobs)
    in_object = getattr(design, "in_object", False)
    memories = [(m, f"ram.w[{i}]" if in_object else f"t.m_{m}") for i, m in enumerate(getattr(design, "memories", ()))]
    fill, shared = "".join(f' FILL({x}, "{m}.in");' for m, x in memories), ""
    if in_object:
        shared, setup = design.object_setup(look=False)
        shared, fill = "\n" + shared, "\n" + "\n".join(setup) + "\n   " + fill
    in_clocks = in_object and design.timed
    if kind == "c-g":
        pins = []
        for k, ch, c in ends:
            x, f = f"&t.c_{c_ident(ch.name)}", c.c_name
            pins.append(f"        if (i_{k} < {limit(k, jobs)} && {f}_room({x})) {{ {f}_load({x}, v_{k}[i_{k}++]); more = 1; moved++; }}" if ch.producer.is_pins else
                        f'        if ({f}_has({x})) {{ if (LEARN && i_{k} >= max_{k}) die("too many items"); v_{k}[i_{k}++] = *{f}_item({x}); '
                        f"{f}_pop({x}); more = 1; moved++; }}")
        body = G_LOOP.format(fill=fill, first="\n".join(first), pins="\n".join(pins), quiet=40000 + pause,
                             wake="".join("\n" + x for x in [pause_skip(jobs, "n"), *pause_wake(jobs, pause, "n")]) if jobs else "")
    elif kind in ("c-gr", "c-gpr", *OBJECT):
        feeds, drains = ([text.format(k=k, c=c.c_name, x=f"&t.c_{c_ident(ch.name)}", n=limit(k, jobs)) for k, ch, c in ends if ch.producer.is_pins == way]
                         for text, way in ((GR_FEED, True), (GR_DRAIN, False)))
        body = GR_LOOP.format(object=shared, tick="shared.now++; " if in_object and not in_clocks else "", rest=GR_REST if in_clocks else "",
                              clocks="(long)(shared.now - begun)" if in_clocks else "0", fill=fill, first="\n".join(first), pins="\n".join(feeds), drains="\n".join(drains),
                              clock="\n    long clock = 0;" if jobs else "\n    const uint64_t begun = shared.now;" if in_clocks else "",
                              wake="".join("\n" + x for x in [pause_skip(jobs, "clock"), *pause_wake(jobs, pause, "clock", "moved = 1; ")]) if jobs else "",
                              passed="".join(f'\n    if (clock < {pause} * n_{k}) die("a pause was left out");' for k in jobs))
    else:
        num, threads = {c.name: k for k, c in enumerate(design.channels)}, []
        body = ('#include "zsp_alloc.h"\nstatic zsp_alloc_t al; static zsp_timebase_t tb; static int learning;\n'
                "static zsp_frame_t *start(zsp_thread_t *th, zsp_task_func f) { zsp_frame_t *r = zsp_timebase_alloc_frame(th, 8, f); r->idx = 1; return r; }\n"
                + "".join(f"static {design.ctype[n].c_name} ch_{k};\n" for n, k in num.items()))
        for k, ch, c in ends:
            feed, drain = (PR_FEED, PR_DRAIN) if kind == "c-pr" else (P_FEED, P_DRAIN)
            body += (feed if ch.producer.is_pins else drain).format(k=k, c=c.c_name, cap=c.capacity)
            (first if ch.producer.is_pins else threads).append(
                f"    zsp_timebase_thread_create(&tb, {'feed' if ch.producer.is_pins else 'drain'}_{k}, 0);")
        for inst, ports in design.ports.items():
            threads.append(f"    static eng_{inst}_ports_t p_{inst}; " + " ".join(f"p_{inst}.{p} = &ch_{num[n]};" for p, n in ports.items())
                           + f" zsp_timebase_thread_create(&tb, eng_{inst}, 0, &p_{inst});")
        body += P_LOOP.format(threads="\n".join(threads), first="\n".join(first))
    return (PUSHES + design.few_turns(design.prog.text()) if in_clocks else design.prog.text()) + COMMON + FILL + DUMP + chan + body + C_BENCH.format(bare="\n".join(bare)) + main_text(design, memories)


def timed(text):
    """The C in runs that counts the ticks and the calls of each module, and shows them at the end on stderr."""
    parts = re.findall(r"t->awake_(\w+) = \(uint8_t\)eng_\w+_run\(", text)
    for k, m in enumerate(parts):
        text = re.sub(rf"(t->awake_{m} = \(uint8_t\)eng_{m}_run\(.*?\);)", rf"{{ uint64_t t0 = __rdtsc(); \1 ticks[{k}] += __rdtsc() - t0; calls[{k}]++; }}", text, count=1)
    show = "".join(f'    fprintf(stderr, "{m} %llu %llu\\n", (unsigned long long)ticks[{k}], (unsigned long long)calls[{k}]);\n' for k, m in enumerate(parts))
    head, tail = text.rsplit("    return 0; }", 1)
    return f"#include <stdint.h>\n#include <x86intrin.h>\nstatic uint64_t ticks[{len(parts)}], calls[{len(parts)}];\n{head}{show}    return 0; }}{tail}"


def show_parts(exe, d, kind):
    """How the time is divided among the modules, by the program of `timed`."""
    r = subprocess.run([exe, "parts", "300"], cwd=d, capture_output=True, text=True, timeout=120, check=True)
    rows = [(m, int(t), int(n)) for m, t, n in (x.split() for x in r.stderr.splitlines())]
    total = sum(t for _, t, _ in rows)
    print(f"    parts of {kind}: " + ", ".join(f"{m} {t / total:.1%} ({t / n:.0f} ticks/call)" for m, t, n in rows))


def build_c(name, kind, design, parts=False, pause=0):
    d = OUT / f"{name}-{kind}{f'-pause{pause}' if pause else ''}{'-parts' if parts else ''}"
    d.mkdir(parents=True, exist_ok=True)
    text = c_main(kind, design, pause)
    (d / "m.c").write_text(timed(text) if parts else text)
    run = SHARE if kind in ("c-g", "c-gr", "c-gpr", *OBJECT) else ["-I", rt.include_dir(), *map(str, rt.source_files())]
    r = subprocess.run(["gcc", "-O3", "-Wall", "-Wno-unused-function", "m.c", *run, "-o", "m", "-lm"], cwd=d, capture_output=True, text=True)
    (d / "build.log").write_text(r.stderr)
    if r.returncode:
        raise SystemExit(f"gcc: {d}/build.log\n{r.stderr[:1500]}")
    return d / "m"


# ---- measuring

def build(job):
    name, kind, designs, buf, pause = job
    return build_c(name, kind, designs[kind], pause=pause) if kind[0] == "c" else build_rtl(name, kind, designs["c-g"], buf, pause)


def wrong_versions(name, said):
    """What the simulator says about the versions of the channels and the memories, if it is not `ACCEL`."""
    eng, versions = config(name)[0], system.picked(name, ACCEL)
    said = [x.replace(" TOP.tb.", " tb.") for x in said]        # the name that the model has in C++
    return pick.wrong(said, versions, pick.copies({"accel": sources(eng, "accel")}), memories=[m.split(".")[0] for m in eng["memories"]])[0]


def measure(name, exe, kind, d, copies, ms):
    """The passes of several copies of a program: (best ns, worst ns, ns of the bench alone, clocks)."""
    res = []
    for i in range(copies):
        x = exe.with_name(f"copy{i}")
        shutil.copy(exe, x)
        r = subprocess.run([x, kind, str(ms)], cwd=d, capture_output=True, text=True, timeout=120)
        x.unlink()
        if r.returncode:
            raise SystemExit(f"{exe}, in {d}: stops with {r.returncode}: {r.stderr[:300]}")
        *said, last = r.stdout.splitlines()
        said = [v for v in said if not v.startswith("- ")]
        versions = [v for v in said if v.startswith("version ")]
        wrong = [v for v in said if v not in versions]
        if kind == "rtl-a":
            wrong += wrong_versions(name, versions)
        if wrong:
            raise SystemExit(f"{exe}, in {d}: {wrong[0]}")
        res.append([float(v) for v in last.split()])
    return min(r[0] for r in res), max(r[0] for r in res), min(r[1] for r in res), int(res[0][2])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("configs", nargs="*", default=["rd-32", "rd-64", "wr-32", "wr-64"])
    ap.add_argument("--only", nargs="+", choices=(*PROGRAMS, *(k for k in OBJECT if k not in PROGRAMS)), default=PROGRAMS)
    ap.add_argument("--buf", type=int, default=1, help="items in each buffer (RV_BUF); the G-form needs 2 for a beat in every clock")
    ap.add_argument("--room", type=int, default=64, help="items in the channels of the beats (systems with several memories: in all inner channels), for c-pr, c-gr and c-gpr")
    ap.add_argument("--copies", type=int, default=6)
    ap.add_argument("--ms", type=int, default=60, help="how long each copy repeats the input")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--parts", action="store_true", help="also show how the time of c-gr and c-gpr is divided among the modules")
    ap.add_argument("--inputs", nargs="+", default=list(INPUTS), choices=[*INPUTS, "blocks"], help="blocks: copy systems only")
    ap.add_argument("--pause", type=int, default=0, metavar="N", help="clocks between the done of a job and the next job of the channel (copy systems)")
    a = ap.parse_args()
    known = [*CONFIGS, *system.CONFIGS, *system.COPY, *system.MANY]
    if set(a.configs) - {*known}:
        ap.error(f"configurations: {' '.join(known)}")
    if (a.pause or "blocks" in a.inputs) and {*a.configs} - {*system.COPY, *system.MANY}:
        ap.error("--pause and --inputs blocks need a copy system")
    if a.pause and {*a.only} & {k for k, (_, timed) in OBJECT.items() if timed}:
        ap.error("--pause: not for the programs with a time")
    if a.pause < 0:
        ap.error("--pause is a number of clocks")
    designs = {}
    for c in a.configs:
        if config(c)[0].get("beats"):
            room = {b: a.room for b in system.roomy(c)}
            designs[c] = {"c-g": GDesign(c, RV_BUF=a.buf), "c-gr": RunDesign(c, room=room, RV_BUF=a.buf), "c-gpr": system.PRunDesign(c, room=room, RV_BUF=a.buf)}
            for k in {*a.only} & {*OBJECT} if c in (*system.COPY, *system.MANY) else ():
                version, in_clocks = OBJECT[k]
                designs[c][k] = x = type("OnObject", (RunDesign,), {"timed": bool(in_clocks)})(c, room=room, versions=system.picked(c, f"{version},memory=object"), RV_BUF=a.buf)
                if x.wrong_choice:
                    raise SystemExit(f"{c}: {x.wrong_choice[0]}")
            continue
        p = Design(c, RV_BUF=a.buf)
        designs[c] = {"c-p": p, "c-g": GDesign(c, RV_BUF=a.buf), "c-pr": Design(c, room=a.room, RV_BUF=a.buf),
                      **{k: f(c, room={b: a.room for b in p.beats}, RV_BUF=a.buf) for k, f in (("c-gr", RunDesign), ("c-gpr", system.PRunDesign))}}
    with ThreadPoolExecutor(2) as ex:
        copy = {*system.COPY, *system.MANY}
        only = {c: [k for k in a.only if k in designs[c] or k == "rtl-g" or "c-p" in designs[c] and k != "rtl-a" and k not in OBJECT or c in copy and k in ("orig", "rtl-a")] for c in a.configs}
        jobs = [(c, k) for c in a.configs for k in only[c]]
        exes = dict(zip(jobs, ex.map(lambda j: build((*j, designs[j[0]], a.buf, a.pause)), jobs)))
        timers = {(c, k): build_c(c, k, designs[c][k], True, a.pause) for c in a.configs for k in ("c-gr", "c-gpr") if k in only[c]} if a.parts else {}
    failed = False
    for c in a.configs:
        eng, dw, unal = config(c)
        for inp in a.inputs:
            how = eng.get("speed", INPUTS)[inp]
            d = OUT / f"{c}-in-{inp}"
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir()
            stim = eng["stimulus"](random.Random(a.seed), dw, unal, **how, **NO_ZERO.get(c[:2], {}))
            for n, v in stim.items():
                (d / f"{n}.in").write_text("".join(f"{i:x}\n" for i in v))
            beats = eng["count"](stim, dw) if "count" in eng else max(map(len, stim.values()))
            print(f"\n{c}, {inp}: {sum(len(v) for n, v in stim.items() if n.startswith(('desc', 'job')))} transfers, {beats} beats{f', each job {a.pause} clocks after the one before' if a.pause else ''}\n{'':8}{'ns/beat':>16}{'bench':>7}{'net':>7}{'ns/clock':>10}{'clocks/beat':>13}")
            outs, clocks = {}, {}
            for k in only[c]:
                best, worst, bare, clocks[k] = measure(c, exes[c, k], k, d, a.copies, a.ms)
                n = clocks[k]
                print(f"{k:8}{best / beats:8.2f} ({worst / beats:5.1f}){bare / beats:7.2f}{(best - bare) / beats:7.2f}"
                      + (f"{best / n:10.2f}{n / beats:13.3f}" if n else ""), flush=True)
                outs[k] = {ch.name: items(d / f"{ch.name}.{k}") for ch in next(iter(designs[c].values())).channels if ch.consumer.is_pins}
            ref = next((k for k in only[c] if k != "orig"), "orig")
            for x, k in timers:
                if x == c:
                    show_parts(timers[x, k], d, k)
            for k in only[c]:
                if "contents" in eng:
                    for b in eng["contents"](d, dw, unal, k):
                        print(f"    WRONG: {k}: {b}")
                        failed = True
                for n, v in outs[k].items():
                    if k == "orig" and c[:2] == "wr" and len(v) == len(outs[ref][n]) and v:
                        diff = sum(x != y for x, y in zip(v, outs[ref][n]))
                        print(f"    orig: {n}: {len(v)} items as in {ref}, {diff} of them with other contents" if diff else "", end="\n" if diff else "")
                        continue
                    if v != outs[ref][n] or not v:
                        i = next((i for i, (x, y) in enumerate(zip(v, outs[ref][n])) if x != y), min(len(v), len(outs[ref][n])))
                        print(f"    DIFFERENT: {n}: {k} has {len(v)} items, {ref} {len(outs[ref][n])}; first difference at item {i}")
                        failed = True
            waits = a.pause * max(len(v) for n, v in stim.items() if n.startswith(("desc", "job")))
            for k, n in clocks.items():
                if n and n < waits:
                    print(f"    WRONG: {k}: {n} clocks, but the pauses of one channel alone are {waits}")
                    failed = True
            if {"c-g", "rtl-g"} <= set(clocks) and clocks["c-g"] != clocks["rtl-g"]:
                print(f"    DIFFERENT: c-g needs {clocks['c-g']} clocks, rtl-g {clocks['rtl-g']}")
                failed = True
    return failed


if __name__ == "__main__":
    sys.exit(main())
