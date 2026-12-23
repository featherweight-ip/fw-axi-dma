"""A G-form engine as C against its RTL: every channel shows the same in every clock.

    python checks/csw/gform.py [rd-32 rd-32u wr-64 ..] [--seed N] [--stall N] [--buf N] [--mutants]

Both sides are made from the same source (`model/gform/`): the C by zuspec-fe-sv and zuspec-be-sw, the RTL by Verilator.
They are linked into one program, which gives both the same pins and compares them before every clock edge, up to the
first difference. Compared, for each channel, also those inside the engine: `room`, `has` and the item at the modules;
`valid`, `ready` and the data between the two buffers, or at the pins. The program does what a user of the C would: it
leaves out the clocks in which the C says it has nothing to do. Where there is no item the RTL shows random data
(`RV_IF_POISON`), so an engine that depends on one is seen.

First all input goes through, with stalls whose rate changes per pin, from never to nearly always; both must take
all of it. Then the same input starts again, with resets in the middle. `--mutants` plants bugs in the C side, one at a time;
each must be caught in at least one of the configurations,
which are tried in turn.

An engine with memories inside names them in its entry (`memories`): both sides are filled from the same file, which is part
of the input. What leaves at the pins in the first pass is written to `<channel>.out`, for checks of the contents.

The engines, their input and the front end are those of `pform.py`. `system.py` uses this for more than one engine. Output: `rundir/csw/gform/`."""
import hashlib
import random
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from pform import AW, DUMP, FILL, ROOT, Design, arguments, config, defines, items, once, parse, report, sources
from zuspec.be.sw.proc import GformProgram
from zuspec.be.sw.proc.types import c_ident

OUT = ROOT / "rundir/csw/gform"

# Bugs planted on the C side, as in `pform.py`.
MUTANTS = {
    # in the model
    "4k-boundary": ("rd", "rd_addr.sv", r"if \(to_4k < b\)", "if (to_4k + 1 < b)"),
    "ar-address": ("rd", "rd_addr.sv", r"addr <= addr \+ AW'\(b\);", "addr <= addr + AW'(b) + (left == b + 5);"),
    "command-again": ("rd", "rd_addr.sv", r"cmd_done <= 1'b0;\s*desc\.pop", "desc.pop"),
    "sticky-error": ("rd", "rd_data.sv", r"rresp    <= 2'b00;", ""),
    "bubble-save": ("rd", "rd_data.sv", r"save <= r\.item\.data; ", ""),
    "status-room": ("rd", "rd_data.sv", r"\(out_left != 0 \|\| sts\.room\) && ", ""),
    "a-clock-late": ("rd", "rd_data.sv", r"if \(run && !bub && axis\.room", "if (run && !bub && !(out_left == 3 && !sts.room) && axis.room"),
    "wr-4k-boundary": ("wr", "wr_eng.sv", r"if \(to_4k < b\)", "if (to_4k + 1 < b)"),
    "strobe-first": ("wr", "wr_eng.sv", r"fmask <= '1; ", ""),
    "strobe-save": ("wr", "wr_eng.sv", r"ksave <= k; ", ""),
    "early-tlast": ("wr", "wr_eng.sv", r"fin <= f;", "fin <= en;"),
    "entry-id": ("wr", "wr_eng.sv", r"need_in \? x\.id : e_id", "e_id"),
    "entry-room": ("wr", "wr_eng.sv", r"\(out_left != 0 \|\| ent\.room\) && ", ""),
    "no-item": ("wr", "wr_eng.sv", r"k = need_in \? x\.keep : '0;", "k = x.keep;"),
    "wr-sticky-error": ("wr", "wr_sts.sv", r"(sts\.load[^;]*;\s*)bresp <= 2'b00;", r"\g<1>"),
    # A copy of an old value matters only if the write and a later read can happen in one clock: not for in_act of rd, or
    # for out_left and save of wr, whose actions exclude each other.
    # in the generated C: old values, the channels, sleep, reset, the widths
    **{f"new-{e}-{x}": (e, "C", rf"(?s)const \w+ o_{x} = s->{x};(.*?)    return fired;",
                        rf"\n#define o_{x} s->{x}\n\g<1>\n#undef o_{x}\n    return fired;")
       for e, x in (("rd", "cmd_done"), ("rd", "run"), ("wr", "left"), ("wr", "run"), ("wr", "bon"), ("wr", "ended"))},
    "moves-when-full": (None, "C", r"c->mv - c->get < 1u;(\s*c->put \+=)", r"c->mv - c->get < 2u;\g<1>"),
    "moves-too-early": (None, "C", r"move = c->put != c->mv", "move = c->put + c->load != c->mv"),
    "room-a-clock-early": (None, "C", r"return c->put - c->mv < 1u;", "return c->put - c->mv - (c->mv == c->get) < 1u;"),
    "commit-forgets": (None, "C", r"c->busy = c->put != c->mv[^;]*;", "c->busy = 0;"),
    "no-wake-by-item": (None, "C", r"(c_cmd_a\.busy|c_ent_e\.busy)([^\n]*) if \(r & 1\) t->awake_\w+ = 1;", r"\g<1>\g<2>"),
    "no-wake-by-room": (None, "C", r"(c_axis\.busy|c_w\.busy)([^\n]*) if \(r & 2\) t->awake_\w+ = 1;", r"\g<1>\g<2>"),
    "reset-forgets": (None, "C", r"s->run = [^;]*;", ""),
    "reset-keeps-items": (None, "C", r"(\.put = t->c_\w+\.mv) = t->c_\w+\.get;", r"\g<1>;"),
    "address-width": (None, "C", r"(s->addr = [^;]*?)0xffffffffull", r"\g<1>0x7fffffffull"),
}

LOOK = """
typedef unsigned __int128 u128;
/* what a channel shows: room and has at its ends, and the handshake between its buffers; values are 0 when not valid */
typedef struct { int room, has, valid, ready; u128 item, data; } look_t;
#ifdef __cplusplus
extern "C" {
#endif
void model_look(look_t *l);
int model_clock(int rst, const unsigned char *valid, const u128 *data, const unsigned char *ready);
void model_dump(int end);       /* for a design with memories: writes them to files */
#ifdef __cplusplus
}
#endif
"""

MODEL = """
static eng_t t;
static int more = 1;
void model_look(look_t *l) {{
{look}
}}
/* One edge. Returns whether there was anything to do. */
int model_clock(int rst, const unsigned char *valid, const u128 *data, const unsigned char *ready) {{
    static int begun;
    if (!begun) {{ eng_init(&t); begun = 1;{fill} }}
    if (rst) {{ eng_reset(&t); return more = 1; }}
{pins}
    if (!more) return 0;
    more = eng_edge(&t);
    return 1;
}}
{dump}"""

MAIN = """
#include <cstdio>
#include <cstdlib>
#include "Vtb.h"
#include "look.h"
double sc_time_stamp() {{ return 0; }}
enum {{ N = {n} }};
static const char *const names[N] = {{{names}}};
static const int in[N] = {{{ins}}}, out[N] = {{{outs}}};
static uint32_t x_;
static uint32_t rnd(uint32_t n) {{ x_ ^= x_ << 13; x_ ^= x_ >> 17; x_ ^= x_ << 5; return (x_ >> 3) % n; }}
template <class T> static u128 get(const T &w) {{ u128 v = 0; for (int i = 3; i >= 0; i--) v = v << 32 | w[i]; return v; }}
template <class T> static void put(T &w, u128 v) {{ for (int i = 0; i < 4; i++) w[i] = (uint32_t)(v >> 32 * i); }}
template <class T> static int bit(const T &w, int k) {{ return w[k / 32] >> k % 32 & 1; }}
template <class T> static void set(T &w, int k, bool v) {{ w[k / 32] = (w[k / 32] & ~(1u << k % 32)) | (uint32_t)v << k % 32; }}
static bool next(FILE *f, u128 *v) {{
    char s[80]; *v = 0;
    if (!fgets(s, sizeof(s), f)) return false;
    for (char *p = s; *p > ' '; p++) *v = *v << 4 | (u128)(*p <= '9' ? *p - '0' : *p - 'a' + 10);
    return true; }}
static int bad(long n, int k, const char *what, u128 r, u128 c) {{
    printf("clock %ld: %s: %s: RTL %llx%016llx, C %llx%016llx\\n", n, names[k], what, (unsigned long long)(r >> 64),
           (unsigned long long)r, (unsigned long long)(c >> 64), (unsigned long long)c);
    return 1; }}
int main(int argc, char **argv) {{
    if (argc != 3) return 2;
    x_ = 2463534242u ^ (uint32_t)atoi(argv[1]) * 7919u; uint32_t stall = (uint32_t)atoi(argv[2]);
    static Vtb d; FILE *f[N] = {{}}, *left[N] = {{}}; bool end[N] = {{}};
    unsigned char valid[N] = {{}}, ready[N] = {{}}; u128 data[N] = {{}}; uint32_t rate[N] = {{}};
    long items[N] = {{}}, full[N] = {{}}, idle = 0, slept = 0, n, first = 0; int rst_left = 5, resets = 0, never = 0;
    for (int k = 0; k < N; k++) if (in[k]) {{
        char s[100]; snprintf(s, sizeof(s), "%s.in", names[k]);
        if (!(f[k] = fopen(s, "r"))) {{ perror(s); return 2; }} }}
    for (int k = 0; k < N; k++) if (out[k]) {{
        char s[100]; snprintf(s, sizeof(s), "%s.out", names[k]);
        if (!(left[k] = fopen(s, "w"))) {{ perror(s); return 2; }} }}
    d.clk = 0; d.eval();
    for (n = 0; ; n++) {{
        if (n > 5000000) {{ puts("runaway"); return 1; }}
        if (n % 512 == 0) for (int k = 0; k < N; k++) {{ uint32_t r = rnd(8); rate[k] = r < 2 ? 0 : r == 2 ? 95 : stall; }}
        if (first && !rst_left && rnd(400) == 0) {{ rst_left = 1 + (int)rnd(3); resets++; }}
        bool rst = rst_left > 0; if (rst) rst_left--;
        for (int k = 0; k < N; k++) {{
            if (in[k] && rst) valid[k] = 0;
            if (in[k] && !rst && !valid[k] && !end[k] && rnd(100) >= rate[k]) {{ valid[k] = next(f[k], &data[k]); end[k] = !valid[k]; }}
            if (out[k]) ready[k] = rnd(100) >= rate[k]; }}
        for (int k = 0; k < N; k++) {{ set(d.p_valid, k, valid[k]); set(d.p_ready, k, ready[k]); }}
        d.clk = 0; d.rst = rst;
{drive}
        d.eval();
        look_t r[N] = {{}}, c[N] = {{}};
{show}
        model_look(c);
        bool moved = false;
        for (int k = 0; k < N; k++) {{
            if (r[k].room != c[k].room) return bad(n, k, "room", r[k].room, c[k].room);
            if (r[k].has != c[k].has) return bad(n, k, "has", r[k].has, c[k].has);
            if (r[k].has && r[k].item != c[k].item) return bad(n, k, "item", r[k].item, c[k].item);
            if (!in[k] && !out[k]) {{
                if (r[k].valid != c[k].valid) return bad(n, k, "valid", r[k].valid, c[k].valid);
                if (r[k].ready != c[k].ready) return bad(n, k, "ready", r[k].ready, c[k].ready);
                if (r[k].valid && r[k].data != c[k].data) return bad(n, k, "data", r[k].data, c[k].data); }}
            bool x = !rst && (in[k] ? valid[k] && r[k].room : out[k] ? ready[k] && r[k].has : r[k].valid && r[k].ready);
            if (out[k] && x && !first) fprintf(left[k], "%llx%016llx\\n", (unsigned long long)(r[k].item >> 64), (unsigned long long)r[k].item);
            items[k] += x; full[k] += !r[k].room; moved |= x; }}
        slept += !model_clock(rst, valid, data, ready);
        for (int k = 0; k < N; k++) if (in[k] && !rst && valid[k] && r[k].room) valid[k] = 0;
        d.clk = 1; d.eval();
        idle = moved || rst ? 0 : idle + 1;
        if (!first && idle == 1000) {{
            for (int k = 0; k < N; k++) {{
                if (in[k] && (!end[k] || valid[k])) {{ printf("clock %ld: %s: input left\\n", n, names[k]); return 1; }}
                if (r[k].has) {{ printf("clock %ld: %s: an item left\\n", n, names[k]); return 1; }}
                never += !full[k];
                if (!items[k] || !full[k] && {full}) {{ printf("%s: %ld items, full in %ld clocks: nothing was compared\\n", names[k], items[k], full[k]); return 1; }}
                if (in[k]) {{ rewind(f[k]); end[k] = false; }} }}
            first = n; idle = 0;{dump} }}
        if (first && n > first + 40000) break;
    }}{dump_end}
    for (int k = 0; k < N; k++) fprintf(stderr, "%ld %s, ", items[k], names[k]);
    if (never) fprintf(stderr, "%d channels never full, ", never);
    fprintf(stderr, "%ld clocks, %ld of them asleep, %d resets", n, slept, resets);
    return resets < 20; }}
"""


class GDesign(Design):
    form = "gform"

    def __init__(self, name, *args, **more):
        self.memories = config(name)[0].get("memories", ())     # "<instance>.<array>"
        super().__init__(name, *args, **more)

    def generate(self, types, comps):
        self.prog = GformProgram(types)
        self.ctype = {ch.name: self.prog.channel(ch) for ch in self.channels}
        self.prog.cluster("eng", comps, self.channels)

    def c_text(self):
        look, pins = [], []
        for k, ch in enumerate(self.channels):
            c, x = self.ctype[ch.name], f"t.c_{c_ident(ch.name)}"
            value = (lambda v, c=c: self.prog.types.pack(c.item, v)) if c.item.struct else (lambda v: v)
            look.append(f"    l[{k}].room = {c.c_name}_room(&{x}); l[{k}].has = {c.c_name}_has(&{x});\n"
                        f"    if (l[{k}].has) l[{k}].item = {value(f'*{c.c_name}_item(&{x})')};")
            if ch.producer.is_pins:
                item = self.prog.types.unpack(c.item, f"data[{k}]") if c.item.struct else f"data[{k}]"
                pins.append(f"    if (valid[{k}] && {c.c_name}_room(&{x})) {{ {c.c_name}_load(&{x}, {item}); more = 1; }}")
            elif ch.consumer.is_pins:
                pins.append(f"    if (ready[{k}] && {c.c_name}_has(&{x})) {{ {c.c_name}_pop(&{x}); more = 1; }}")
            else:
                size = f"(sizeof({x}.q) / sizeof({x}.q[0]))"
                look.append(f"    l[{k}].valid = {x}.put != {x}.mv; l[{k}].ready = {x}.mv - {x}.get < {c.get_buf}u;\n"
                            f"    if (l[{k}].valid) l[{k}].data = {value(f'{x}.q[{x}.mv % {size}]')};")
        return ('#include <stdio.h>\n#include <stdlib.h>\n#include "look.h"\n#define ZSP_GFORM_CHECK(c, t) '
                "do { if (!(c)) { puts(t); exit(1); } } while (0)\n" + self.prog.text()
                + FILL + (DUMP if self.memories else "") + MODEL.format(look="\n".join(look), pins="\n".join(pins),
                               fill="".join(f' FILL(t.m_{m}, "{m}.in");' for m in self.memories),
                               dump="void model_dump(int end) {" + "".join(f' if (end) DUMP(t.m_{m}, "{m}.c2"); else DUMP(t.m_{m}, "{m}.c");'
                                                                          for m in self.memories) + " }\n" if self.memories else ""))


def build_rtl(name, design, buf, edit=None):
    """The folder with the Verilated engine and the object file of the program around it. ``edit``: a bug planted in a source."""
    eng, dw, unal = config(name)
    chans, n = design.channels, len(design.channels)
    bits = max(n, 65)       # a bit per channel; Verilator makes an array of words of it from 65 bits on
    decl, body, conn, drive, show = [], [], "", [], []
    for k, ch in enumerate(chans):
        i, w, pins = ch.name, design.width(ch), (ch.producer.is_pins, ch.consumer.is_pins)
        decl.append(f"input bit [127:0] d_{k}, output bit [127:0] item_{k}, data_{k}")
        # At the pins `room` is their ready, and `has` their valid.
        body.append(f"  assign room[{k}] = dut.{i}.{'ready' if pins[0] else 'room'}, has[{k}] = dut.{i}.{'valid' if pins[1] else 'has'},\n"
                    f"         valid[{k}] = dut.{i}.valid, ready[{k}] = dut.{i}.ready,\n"
                    f"         item_{k} = 128'(dut.{i}.{'data' if pins[1] else 'item'}), data_{k} = 128'(dut.{i}.data);")
        for p, e in zip(pins, (ch.producer, ch.consumer)):
            if p:
                a = e.pins
                v = {"valid": f"p_valid[{k}]", "ready": "", "data": f"d_{k}[{w - 1}:0]"} if e is ch.producer else \
                    {"valid": "", "ready": f"p_ready[{k}]", "data": ""}
                conn += "".join(f", .{a[x]}({v[x]})" for x in v)
        if pins[0]:
            drive.append(f"        put(d.d_{k}, data[{k}]);")
        show.append(f"        r[{k}] = {{bit(d.room, {k}), bit(d.has, {k}), bit(d.valid, {k}), bit(d.ready, {k}), get(d.item_{k}), get(d.data_{k})}};")
    mems = design.memories
    tb = (f"module tb(input bit clk, rst, {'input int dump, ' if mems else ''}input bit [{bits - 1}:0] p_valid, p_ready, output bit [{bits - 1}:0] room, has, valid, ready,\n  "
          + ",\n  ".join(decl) + f");\n  {eng['top']} dut (.clk(clk), .rst(rst){conn});\n" + "\n".join(body)
          + "".join(f'\n  initial $readmemh("{m}.in", dut.{m});' for m in mems)
          + "".join(f'\n  always @(dump) if (dump == 1) $writememh("{m}.out", dut.{m}); else if (dump == 2) $writememh("{m}.out2", dut.{m});' for m in mems)
          + "\nendmodule\n")
    dump = [f" d.dump = {e + 1}; d.eval(); model_dump({e});" if mems else "" for e in (0, 1)]
    # With room for two items some channels between the parts of a big system are never full: they are counted, not refused.
    full = int(buf == 1 or eng.get("channels", 1) * len(mems) <= 1)
    main = MAIN.format(n=n, full=full, dump=dump[0], dump_end=dump[1], names=", ".join(f'"{c.name}"' for c in chans), ins=", ".join(str(int(c.producer.is_pins)) for c in chans),
                       outs=", ".join(str(int(c.consumer.is_pins)) for c in chans), drive="\n".join(drive), show="\n".join(show))
    files = sources(eng, "gform")
    text = {f: once(edit[1], edit[2], f.read_text(), f.name) if edit and edit[0] == f.name else f.read_text() for f in files}
    ver = subprocess.run(["verilator", "--version"], capture_output=True, text=True, check=True).stdout
    key = hashlib.sha256("\0".join([ver, tb, LOOK, main, *text.values()]).encode()).hexdigest()[:12]
    d = OUT / f"verilator-{name}-b{buf}-{key}"
    if not (d / "ok").exists():
        d.mkdir(parents=True, exist_ok=True)
        for f, t in (("tb.sv", tb), ("main.cpp", main), ("look.h", LOOK)):
            (d / f).write_text(t)
        if edit:
            (d / edit[0]).write_text(next(text[f] for f in files if f.name == edit[0]))
            files = [d / f.name if f.name == edit[0] else f for f in files]
        r = subprocess.run(["verilator", "--cc", "--exe", "--build", "--assert", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "-Wno-MULTIDRIVEN",
                            "-CFLAGS", f"-O1 -I{d}", "-j", "1", "--Mdir", str(d / "obj"), "-o", "../rtl.o", "-LDFLAGS", "-r -nostdlib",
                            *(f"-D{k}={v}" for k, v in {**defines(eng, dw, unal), "RV_BUF": buf}.items()), "-DRV_IF_POISON", *map(str, files),
                            str(d / "tb.sv"), str(d / "main.cpp"), "--top-module", "tb"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (d / "build.log").write_text(r.stdout)
        if r.returncode:
            raise SystemExit(f"Verilator: {d}/build.log\n" + "\n".join(r.stdout.splitlines()[-8:]))
        (d / "ok").touch()
    return d


def run(d, rtl, design, seed, stall, edit=None):
    """Builds the C, links it with the RTL and runs both in ``d``, which has the input. Returns (complaints, counts)."""
    text = design.c_text()
    if edit and edit[0] == "C":
        text = once(edit[1], edit[2], text, "C")
    (d / "m.c").write_text(text)
    san = ["-g1", "-fsanitize=undefined,address", "-fno-sanitize-recover=all"]
    for cmd in (["gcc", "-O1", "-Wall", "-Wno-unused-function", *san, "-I", str(rtl), "-c", "m.c"],
                ["g++", *san, "m.o", str(rtl / "rtl.o"), "-o", "m", "-lpthread", "-latomic"]):
        r = subprocess.run(cmd, cwd=d, capture_output=True, text=True)
        if r.returncode or r.stderr and not edit:
            raise SystemExit(f"{' '.join(cmd)}, in {d}\n{r.stderr[:1500]}")
    try:
        r = subprocess.run(["./m", str(seed), str(stall)], cwd=d, capture_output=True, text=True, timeout=120, env={"ASAN_OPTIONS": "detect_leaks=0"})
    except subprocess.TimeoutExpired:
        return ["the program does not end"], {}
    if r.returncode or r.stdout:
        return (r.stdout.splitlines() or [f"stops with {r.returncode}: {r.stderr[:300]}"]), {}
    for m in design.memories:                   # at the end of the first pass and of the second
        for end in ("", "2"):
            a, b = items(d / f"{m}.out{end}"), items(d / f"{m}.c{end}")
            if a != b:
                i = next((i for i, (p, q) in enumerate(zip(a, b)) if p != q), min(len(a), len(b)))
                return [f"clocks of pass {end or 1}: {m}: word {i:x}: RTL {a[i] if i < len(a) else 0:x}, C {b[i] if i < len(b) else 0:x} ({len(a)} and {len(b)} words)"], {}
    return [], {k: n for n, k in re.findall(r"(\d+) ([^,]+)", r.stderr)}


def prepare(name, a, sub):
    """An empty folder with the input files."""
    eng, dw, unal = config(name)
    x = OUT / f"{name}-b{a.buf}-s{a.seed}" / sub
    shutil.rmtree(x, ignore_errors=True)
    x.mkdir(parents=True)
    for n, v in eng["stimulus"](random.Random(a.seed), dw, unal).items():
        (x / f"{n}.in").write_text("".join(f"{i:x}\n" for i in v))
    return x


def check(name, a):
    t0 = time.time()
    design = GDesign(name, RV_BUF=a.buf)
    bad, count = run(prepare(name, a, "same"), build_rtl(name, design, a.buf), design, a.seed, a.stall)
    return bad, count, {}, time.time() - t0


def plant(m, a):
    """Tries a planted bug on one configuration after the other until it is caught: [(configuration, what was seen)]."""
    (engine, *edit), tried = MUTANTS[m], []
    for name in a.configs:
        if engine in (None, name.split("-")[0]) and not (tried and tried[-1][1]):
            x = prepare(name, a, m)
            rtl = build_rtl(name, GDesign(name, RV_BUF=a.buf), a.buf)
            tried.append((name, (run(x, rtl, GDesign(name, edit, RV_BUF=a.buf), a.seed, a.stall, edit)[0] or [None])[0]))
            if tried[-1][1]:
                shutil.rmtree(x)
    return tried


def main():
    ap = arguments(__doc__)
    ap.add_argument("--buf", type=int, default=1, help="items in each buffer (RV_BUF); the planted bugs need 1")
    a = parse(ap)
    if a.mutants and a.buf != 1:
        ap.error("--mutants needs --buf 1")
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.j) as ex:
        failed = report([(c, ex.submit(check, c, a)) for c in a.configs])
        planted = [(m, ex.submit(plant, m, a)) for m in (MUTANTS if a.mutants else ())]
        for m, f in planted:
            tried = f.result()
            if tried:
                name, why = tried[-1]
                failed |= not why
                print(f"planted {m}: " + (f"caught in {name}: {why.strip()[:150]}" if why else f"NOT CAUGHT in {len(tried)}"))
    return failed


if __name__ == "__main__":
    sys.exit(main())
