"""A P-form engine as C against its RTL: the same items, in the same order, on every channel.

    python checks/csw/pform.py [rd-32 rd-32u rd-64 rd-64u ..] [--seed N] [--stall N] [--mutants]

Both sides are made from the same source (`model/pform/`): the C by zuspec-fe-sv and zuspec-be-sw, the RTL by Verilator.
Both get the same input files, with random stalls on every pin; the C has no time, there a stalled pin lets the other
threads go first, so that channels fill and run empty. Compared: the items of each channel, also of the ones inside
the engine (in C those at output pins as they leave), and that both took all their input. `--mutants` plants bugs in
the C side, one at a time; each must be caught in at least one of the configurations.

The C is made twice: with the buffers of the RTL, and with room for `--room` items in the channels of the beats, where the
generator makes runs of the beat loops (many beats without a wait). Both are compared.

Everything about an engine is in `ENGINES`; the rest works from the elaborated top. Output: `rundir/csw/pform/`."""
import argparse
import hashlib
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pick
import pyslang
import zuspec.be.sw
import zuspec.rt.core as rt
from zuspec.be.sw.proc import PformProgram, ProcError, beat_ports
from zuspec.be.sw.proc.types import c_ident
from zuspec.fe.sv.channel_mapper import ChannelMapper
from zuspec.fe.sv.config import SVToZuspecConfig
from zuspec.fe.sv.error import ErrorReporter
from zuspec.fe.sv.module_mapper import ModuleMapper
from zuspec.fe.sv.type_mapper import TypeMapper

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT))
from chanlib import RV_IF  # noqa: E402
LIB = str(RV_IF)        # first in the "files" of each entry of ENGINES; the others are under model/
OUT = ROOT / "rundir/csw/pform"
AW = 32


def pack(*fields):
    """(value, width) pairs, the first one on top, as one number."""
    v = 0
    for x, w in fields:
        v = v << w | x & (1 << w) - 1
    return v


def split(v, widths):
    """The fields of a packed value, the top one first."""
    out = []
    for w in reversed(widths):
        out.append(v & (1 << w) - 1)
        v >>= w
    return out[::-1]


def transfers(rng, strb, unal, n, big):
    """Addresses and lengths, with those that are likely to go wrong made likely. ``big``: one of them is 590 KB."""
    edges = [k * strb + d for k in (1, 2, 15, 16, 17, 32) for d in (-1, 0, 1)]
    for i in range(n):
        size = rng.choice([rng.randint(1, 3 * strb), rng.choice(edges), rng.randint(1, 700)])
        addr = rng.choice([rng.getrandbits(AW), rng.getrandbits(AW - 12) << 12 | 0x1000 - rng.randint(1, 200)])
        if rng.random() < .2:                       # ends at the next 4 KB boundary, or a byte beside it
            addr = addr & ~0xfff | 0x1000 - rng.randint(1, 80)
            size = max(1, 0x1000 - (addr & (0xfff if unal else 0xfff & -strb)) + rng.randint(-1, 1))
        if big and i == n // 2:
            size, addr = 0x90003, 0xfffffff1        # the upper bits of the counters, and an address that wraps
        yield addr, size


def read_stimulus(rng, dw, unal, n=250, big=True):
    """Descriptors, and exactly the R beats they need."""
    strb, desc, beats = dw // 8, [], 0
    for addr, size in transfers(rng, strb, unal, n, big):
        desc.append(pack((addr, AW), (size, 20), (rng.getrandbits(8), 8), (rng.getrandbits(8), 8),
                         (rng.getrandbits(8), 8), (rng.getrandbits(1), 1)))
        beats += (size + (addr % strb if unal else 0) - 1) // strb + 1
    resp = [0 if rng.random() < .99 else rng.randint(1, 3) for _ in range(beats)]
    return {"desc": desc, "r": [pack((rng.getrandbits(dw), dw), (x, 2)) for x in resp]}


def write_bursts(addr, size, keep, strb, unal):
    """Address and bytes of each burst of a write job, by the `keep` of the beats of its frame: none starts after the frame's last byte is out."""
    off = addr % strb if unal else 0
    need, beats = (size + strb - 1) // strb, len(keep)
    addr, left, out, fin = addr - addr % strb + off, size, 0, False
    while left and not fin:
        o = addr % strb
        burst = min(left, 16 * strb - o, 0x1000 - addr % 0x1000)
        yield addr, burst
        addr, left, out = addr + burst, left - burst, out + (burst + o - 1) // strb + 1
        over = keep[out - 1] >> strb - off if out <= min(need, beats) else 0    # bytes for the next beat
        fin = beats <= min(need, out) and not over


def write_stimulus(rng, dw, unal, n=250, big=True, zero=.03, place=lambda addr, size: (addr, size)):
    """Descriptors, one AXIS frame for each, and exactly the B responses they need (one per burst). A frame ends with
    the transfer, before it (the engine then stops after that burst) or after it (the engine drops the rest).
    ``place`` moves a transfer to where it may write."""
    strb, desc, axis, bursts = dw // 8, [], [], 0
    full = (1 << strb) - 1
    for i, (addr, size) in enumerate(transfers(rng, strb, unal, n, big)):
        addr, size = place(addr, size)
        if rng.random() < zero:
            size = 0                                # no burst and no status; the frame is dropped
        desc.append(pack((addr, AW), (size, 20), (rng.getrandbits(8), 8)))
        need = (size + strb - 1) // strb            # the beats the engine takes before it drops the rest
        beats, last = need, full >> -size % strb
        if not (big and i == n // 2) and rng.random() < .4:
            beats = rng.choice([rng.randint(1, max(1, need)), need - 1, need + 1, need + rng.randint(1, 9)])
            last = full >> rng.randrange(strb)
        beats = max(1, beats)
        keep = [full if rng.random() < .97 else rng.getrandbits(strb) for _ in range(beats - 1)] + [last]
        ids = [rng.getrandbits(17) for _ in range(2)]
        for j, k in enumerate(keep):                # id, dest and user change in the frame: the last beat's count
            axis.append(pack((rng.getrandbits(dw), dw), (k, strb), (j == beats - 1, 1), (ids[j == beats - 1], 17)))
        bursts += sum(1 for _ in write_bursts(addr, size, keep, strb, unal))
    return {"desc": desc, "axis": axis, "b": [0 if rng.random() < .9 else rng.randint(1, 3) for _ in range(bursts)]}


ENGINES = {
    "rd": dict(top="rd_eng_top", stimulus=read_stimulus,
               files=[LIB, "rd_eng_top_types_pkg.sv", "pform/rd_addr.sv", "pform/rd_cmd_chan.sv",
                      "pform/rd_data.sv", "pform/rd_eng_top.sv"]),
    "wr": dict(top="wr_eng_top", stimulus=write_stimulus,
               files=[LIB, "wr_eng_top_types_pkg.sv", "pform/wr_eng.sv", "pform/wr_sts_chan.sv",
                      "pform/wr_sts.sv", "pform/wr_eng_top.sv"]),
}
CONFIGS = [f"{e}-{dw}{u}" for e in ENGINES for dw in (32, 64) for u in ("", "u")]

# Bugs planted on the C side: (engine or None for all, where, pattern, replacement). `where` is a source file, "RUNS" for the C with runs, or "C" for
# the generated text.
MUTANTS = {
    # in the model: what a wrong translation of one expression or statement would do
    "4k-boundary": ("rd", "rd_addr.sv", r"if \(to_4k < burst\)", "if (to_4k + 1 < burst)"),
    "ar-len-offset": ("rd", "rd_addr.sv", r"burst \+ off - 1", "burst - 1"),
    "tkeep-shift": ("rd", "rd_data.sv", r"& \(OW\+1\)'\(STRB - 1\)", "& (OW+1)'(STRB - 2)"),
    "sticky-error": ("rd", "rd_data.sv", r"rresp = 2'b00;", ""),
    "bubble-beat": ("rd", "rd_data.sv", r"save = b\.data;", ""),
    "one-beat-less": ("rd", "rd_data.sv", r"out_left = c\.out_cycles;", "out_left = c.out_cycles - 1;"),
    "status-twice": ("rd", "rd_data.sv", r"sts\.put\(st\);", "sts.put(st); sts.put(st);"),
    "beat-not-taken": ("rd", "rd_data.sv", r"cmd\.get\(c\);", "cmd.get(c); if (c.in_cycles == 7) c.in_cycles = 6;"),
    "wr-4k-boundary": ("wr", "wr_eng.sv", r"if \(to_4k < burst\)", "if (to_4k + 1 < burst)"),
    "aw-len-offset": ("wr", "wr_eng.sv", r"burst \+ off - 1", "burst - 1"),
    "strobe-shift": ("wr", "wr_eng.sv", r"\(glast \? ksh : '0\)", "'0"),
    "strobe-first": ("wr", "wr_eng.sv", r"fmask = '1;", ""),
    "strobe-save": ("wr", "wr_eng.sv", r"ksave = kin;", ""),
    "data-save": ("wr", "wr_eng.sv", r"save = rd;", ""),
    "early-tlast-ignored": ("wr", "wr_eng.sv", r"left != 0 && !fin\)", "left != 0)"),
    "early-tlast-bytes": ("wr", "wr_eng.sv", r"fin = ended && [^;]*;", "fin = ended;"),
    "frame-not-dropped": ("wr", "wr_eng.sv", r"while \(!ended\)", "if (!ended)"),
    "stale-tlast": ("wr", "wr_eng.sv", r"ended = 1'b0;", ""),
    "id-of-first-beat": ("wr", "wr_eng.sv", r"e\.id = x\.id;", "if (in_left == CCW'((d.len + LEN_W'(STRB - 1)) >> BS) - 1) e.id = x.id;"),
    "status-length": ("wr", "wr_eng.sv", r"e\.len = d\.len - left;", "e.len = d.len;"),
    "wr-sticky-error": ("wr", "wr_sts.sv", r"(?s)(sts\.put\(s\);\s*)bresp = 2'b00;", r"\g<1>"),
    "error-kind": ("wr", "wr_sts.sv", r"bresp\[1\] & bresp\[0\]", "bresp[1]"),
    # in the generated C: the channels, the waits, the widths
    "ring-order": (None, "C", r"c->r = c->r \+ k == 3 \? 0 : c->r \+ k;", "c->r = c->r == 0 ? 2 : c->r - 1;"),
    "full-ignored": (None, "C", r"n == 3\)", "n == 4)"),
    "w-full-ignored": ("wr", "C", r"io->w->n == 1\)", "io->w->n == 2)"),     # "full-ignored" is of the status entries
    "empty-ignored": (None, "C", r"n == 0\) \{", "n == 9) {"),
    "no-wake": (None, "C", r"c->getter = 0; zsp_timebase_schedule\(tb, t\);", ""),
    "run-too-long": (None, "RUNS", r"_items\(c_(r|axis)\);", r"_items(c_\g<1>) + 1;"),
    "run-ignores-room": (None, "RUNS", r"_places\(c_(axis|w)\);", r"_places(c_\g<1>) + 1;"),
    "run-forgets-local": (None, "RUNS", r"\n *l->save = v_save;", ""),
    "run-forgets-count": (None, "RUNS", r"\n *l->out_left = v_out_left;", ""),
    "run-pops-one-less": (None, "RUNS", r"_popped\(tb, c_(r|axis), k_\w+\)", r"_popped(tb, c_\g<1>, k_\g<1> - (k_\g<1> > 1))"),
    "run-ignores-its-end": (None, "RUNS", r"while \(--n && ", "while (--n && 1 | "),
    "counter-width": ("rd", "C", r"(l->left = [^;]*?)0xfffffull", r"\g<1>0x7ffffull"),
    "address-width": ("rd", "C", r"(l->addr = \(+uint64_t\)l->addr\) \+ [^;]*?)0xffffffffull", r"\g<1>0x7fffffffull"),
}


def config(name):
    e, w = name.split("-")
    return ENGINES[e], int(w.rstrip("u")), w.endswith("u")


def defines(eng, dw, unal):
    return {**eng.get("defines", {}), "DW": dw, "AW": AW, **({"UNAL": 1} if unal else {})}


def once(pattern, new, text, what):
    text, n = re.subn(pattern, new, text, count=1)
    if n != 1:
        raise SystemExit(f"{what}: the text to change is not there")
    return text


# ---- the C side

# What the programs of `gruns.py` have too: the files, and pins that stall.
LOGS = """
#include <stdio.h>
#include <stdlib.h>
typedef unsigned __int128 u128;
{channels}
static struct {{ const void *chan; int leaves; FILE *f; u128 (*pack)(const void *); }} logs[{count}];
static void put_hex(FILE *f, u128 v) {{ fprintf(f, "%llx%016llx\\n", (unsigned long long)(v >> 64), (unsigned long long)v); }}
/* An item is written down when it enters its channel; when it leaves, if it leaves through pins. */
static void see(const void *c, const void *item, int leaves) {{
    for (int i = 0; i < {count}; i++) if (logs[i].chan == c) {{
        if (logs[i].leaves == leaves && logs[i].pack) put_hex(logs[i].f, logs[i].pack(item));
        return; }}
    abort(); }}
static void on_push(const void *c, const void *item) {{
    static long pushes;
    if (++pushes > 2000000) {{ fprintf(stderr, "runaway\\n"); exit(3); }}
    see(c, item, 0); }}
{packs}
static int get_hex(FILE *f, u128 *v) {{
    char s[80]; *v = 0;
    if (!fgets(s, sizeof(s), f)) return 0;
    for (char *p = s; *p > ' '; p++) *v = *v << 4 | (u128)(*p <= '9' ? *p - '0' : *p - 'a' + 10);
    return 1; }}
/* A pin that lets the others go first: often a few times, seldom so long that every channel fills or empties. */
static int stall;
static int pause(int *left) {{
    if (*left) return --*left > 0;
    if (rand() % 100 < stall) *left = rand() % 50 ? 1 + rand() % 4 : 1 + rand() % 1000;
    return *left > 0; }}
static FILE *file(const char *name, const char *ext, const char *mode) {{
    char s[200]; snprintf(s, sizeof(s), "%s.%s", name, ext);
    FILE *f = fopen(s, mode); if (!f) {{ perror(s); exit(2); }} return f; }}
"""
HARNESS = LOGS + """
#include "zsp_alloc.h"
static zsp_frame_t *start(zsp_thread_t *th, zsp_task_func f) {{
    zsp_frame_t *r = zsp_timebase_alloc_frame(th, 8, f); r->idx = 1; return r; }}
{ends}
int main(int argc, char **argv) {{
    zsp_alloc_t al; zsp_timebase_t tb;
{setup}
    if (argc != 3) return 2;
    srand((unsigned)atoi(argv[1])); stall = atoi(argv[2]);
    zsp_alloc_malloc_init(&al); zsp_timebase_init(&tb, &al, ZSP_TIME_NS);
{threads}
    while (zsp_timebase_run(&tb)) ;
{finish}
    return 0; }}
"""
FEED = """static FILE *in_{n};
static zsp_frame_t *feed_{n}(zsp_timebase_t *tb, zsp_thread_t *th, int idx, va_list *a) {{
    static int left; u128 v; (void)a;
    if (!idx) return start(th, feed_{n});
    while (ch_{n}.n < {cap}) {{
        if (pause(&left)) {{ zsp_timebase_yield(th); return th->leaf; }}
        if (!get_hex(in_{n}, &v)) return zsp_timebase_return(th, 0);
        ch_{n}.q[ch_{n}.w] = {unpack}; {c}_push(tb, &ch_{n}); }}
    ch_{n}.putter = th; th->flags |= ZSP_THREAD_FLAGS_BLOCKED; return th->leaf; }}"""
DRAIN = """static zsp_frame_t *drain_{n}(zsp_timebase_t *tb, zsp_thread_t *th, int idx, va_list *a) {{
    static int left; (void)a;
    if (!idx) return start(th, drain_{n});
    while (ch_{n}.n) {{
        if (pause(&left)) {{ zsp_timebase_yield(th); return th->leaf; }}
        see(&ch_{n}, &ch_{n}.q[ch_{n}.r], 1); {c}_pop(tb, &ch_{n}); }}
    ch_{n}.getter = th; th->flags |= ZSP_THREAD_FLAGS_BLOCKED; return th->leaf; }}"""


def sources(eng, form):
    """The files of an engine in one form. "orig", for the copy systems: the G-form, with the original's engines (verilog-axi) in the place of ours."""
    if form == "accel":
        return [f for f in sources(eng, "gform") if pick.is_shared(f)] + pick.ACCEL
    if form == "orig":
        ours = ("rd_addr", "rd_cmd_chan", "rd_data", "wr_eng", "wr_sts_chan", "wr_sts", "rd_front")
        files = [f for f in sources(eng, "gform") if f.stem not in ours]
        return [ROOT / f"packages/verilog-axi/rtl/axi_dma_{e}.v" for e in ("rd", "wr")] + \
               [ROOT / "model/orig" / f.name if f.stem in ("rd_engine", "wr_engine") else f for f in files]
    return [ROOT / "model" / f.replace("pform/", form + "/") for f in eng["files"]]


def libraries(eng, versions):
    """The files of each version, for the libraries: all versions, but the accelerator only if a channel has it, since it needs the memory object."""
    return {v: sources(eng, v) for v in pick.VERSIONS if v != "accel" or v in versions}


class Design:
    """An engine of one configuration, read by the front end."""
    form = "pform"
    versions = None                             # of the channels of a copy system (`pick.py`)
    has_object = False                          # the program has the shared memory object, for versions with `memory=object`

    def __init__(self, name, edit=None, room=0, versions=None, **more):
        """``edit``: a planted bug; ``room``: how many items the channels of the beats hold at least; ``versions``: for each channel of a copy system,
        chosen by a `config`; ``more``: further defines."""
        self.name = name
        self.room, self.versions = room, versions
        eng, dw, unal = config(name)
        in_object, accel = (bool(versions) and x for x in (getattr(versions, "memory", "") == "object", "accel" in (versions or ())))
        if in_object and not self.has_object:
            raise SystemExit(f"{type(self).__name__} has no shared memory object")
        head = "".join(f"`define {k} {v}\n" for k, v in {**defines(eng, dw, unal), **more}.items())
        self.keep = c, _ = self.chosen(eng, head, edit) if versions else self.plain(eng, head, edit)
        top = next(t for t in c.getRoot().topInstances if t.name == ("tb" if in_object else eng["top"]))
        if in_object:
            top = next(m for m in top.body if m.name == "dut")
        if versions:
            libs = pick.copies(libraries(eng, self.versions))
            self.wrong_choice, self.seen = pick.wrong(pick.chosen(top), versions, libs, "the C", [m.split(".")[0] for m in eng["memories"]])
        types = TypeMapper(SVToZuspecConfig(), ErrorReporter())
        cm = ChannelMapper(types.map_type, simulation=accel)
        self.channels = cm.map(top)
        self.check(self.channels, cm)
        self.ports = {}                         # instance: {port: channel}
        for ch in self.channels:
            for e in (ch.producer, ch.consumer):
                if not (e.is_pins or e.idle):
                    self.ports.setdefault(e.inst, {})[e.port] = ch.name
        comps = {}
        for name, m in cm.instances.items():
            mm = ModuleMapper(types.map_type, inputs=accel, simulation=in_object)
            comps[name] = mm.map(m)
            self.check(comps[name], mm)
        self.generate(types.types, comps)

    def plain(self, eng, head, edit):
        c, sm = pyslang.ast.Compilation(), pyslang.SourceManager()
        for f in sources(eng, self.form):
            t = f.read_text()
            if edit and edit[0] == f.name:
                t = once(edit[1], edit[2], t, f.name)
            c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(f'{head}`line 1 "{f}" 0\n{t}', sm, str(f)))
        errs = [d for d in c.getAllDiagnostics() if d.isError()]
        if errs:
            raise SystemExit(pyslang.DiagnosticEngine.reportAll(sm, errs))
        return c, sm

    def chosen(self, eng, head, edit):
        memory = shared_object(eng, config(self.name)[1]) if self.versions.memory == "object" else ""
        c, keep, errs = pick.compilation(libraries(eng, self.versions), self.versions, eng["top"], head,
                                         edit if edit and (edit[0] == "pick.sv" or "/" in str(edit[0])) else None, memory)
        if errs:
            raise SystemExit("\n".join(errs))
        return c, keep

    def generate(self, types, comps):
        self.prog = PformProgram(types)
        self.beats = beats = {self.ports[inst][p] for inst, comp in comps.items() for p in beat_ports(comp)}
        self.ctype = {ch.name: self.prog.channel(ch.item_type, max(ch.capacity, self.room if ch.name in beats else 0)) for ch in self.channels}
        for inst, comp in comps.items():
            self.prog.process(f"eng_{c_ident(inst)}", comp, {p: self.ctype[n] for p, n in self.ports[inst].items()})

    @staticmethod
    def check(result, mapper):
        if result is None:
            raise SystemExit("\n".join(map(str, mapper.reporter.errors)))

    def width(self, ch):
        return self.ctype[ch.name].item.width

    @staticmethod
    def item(f, c, v):
        """The C that packs or unpacks (``f``) the item ``v`` of a channel."""
        return f(c.item, v) if c.item.struct else v

    def logged(self, ch):
        """An item of more than 128 bits has no value to write down: those of its channel are not compared."""
        return self.width(ch) <= 128

    def log_setup(self, prefix):
        return [f'    logs[{i}].chan = &{prefix}{c_ident(c.name)}; logs[{i}].leaves = {int(c.consumer.is_pins)}; logs[{i}].f = file("{c.name}", "c", "w"); logs[{i}].pack = {f"pack_{c_ident(c.name)}" if self.logged(c) else 0};'
                for i, c in enumerate(self.channels)]

    def packs(self):
        t, ct = self.prog.types, self.ctype
        return "\n".join(f"static u128 pack_{c_ident(c.name)}(const void *p) {{ const {t.store(ct[c.name].item)} *v = p; "
                         f"return {self.item(t.pack, ct[c.name], '*v')}; }}" for c in self.channels if self.logged(c))

    def c_text(self):
        t, ct = self.prog.types, self.ctype
        ends, threads = [], []
        setup = self.log_setup("ch_")
        for ch in self.channels:
            c, n = ct[ch.name], c_ident(ch.name)
            if ch.producer.is_pins:
                ends.append(FEED.format(n=n, cap=c.capacity, c=c.c_name, unpack=self.item(t.unpack, c, "v")))
                setup.append(f'    in_{n} = file("{ch.name}", "in", "r");')
                threads.append(f"    zsp_timebase_thread_create(&tb, feed_{n}, 0);")
            if ch.consumer.is_pins:
                ends.append(DRAIN.format(n=n, c=c.c_name))
                threads.append(f"    zsp_timebase_thread_create(&tb, drain_{n}, 0);")
        for inst, ports in self.ports.items():
            inst = c_ident(inst)
            setup.append(f"    eng_{inst}_ports_t p_{inst} = {{" + ", ".join(f".{p} = &ch_{c_ident(n)}" for p, n in ports.items()) + "};")
            threads.append(f"    zsp_timebase_thread_create(&tb, eng_{inst}, 0, &p_{inst});")
        finish = "\n".join(f'    if (ch_{c_ident(c.name)}.n) printf("left {c.name} %u\\n", ch_{c_ident(c.name)}.n);'
                           + (f'\n    if (fgetc(in_{c_ident(c.name)}) != EOF) printf("unread {c.name}\\n");' if c.producer.is_pins else "")
                           for c in self.channels)
        return ("static void on_push(const void *c, const void *item);\n#define ZSP_ON_PUSH on_push\n"
                + self.prog.text() + HARNESS.format(
            channels="\n".join(f"static {ct[c.name].c_name} ch_{c_ident(c.name)};" for c in self.channels), count=len(self.channels),
            packs=self.packs(), ends="\n".join(ends), setup="\n".join(setup), threads="\n".join(threads), finish=finish))


# In C, for an engine with memories inside (`memories` in its entry).
FILL = """/* words of up to 64 bits, in hex, one for each element */
#define FILL(a, name) do { FILE *f = fopen(name, "r"); unsigned long long v; \\
    for (size_t i = 0; i < sizeof(a) / sizeof((a)[0]); i++) { \\
        if (!f || fscanf(f, "%llx", &v) != 1) { puts("too few words in " name); exit(1); } (a)[i] = v; } \\
    fclose(f); } while (0)
"""
# In C, after the run: what a memory holds, as FILL reads it.
DUMP = """#define DUMP(a, name) do { FILE *f = fopen(name, "w"); if (!f) { perror(name); exit(2); } \\
    for (size_t i = 0; i < sizeof(a) / sizeof((a)[0]); i++) fprintf(f, "%llx\\n", (unsigned long long)(a)[i]); \\
    fclose(f); } while (0)
"""
GCC = ["gcc", "-O1", "-Wall", "-g", "-fsanitize=undefined,address", "-fno-sanitize-recover=all", "-I", rt.include_dir(),
       "-idirafter", str(Path(zuspec.be.sw.__file__).parent / "share/include")]


def build_runtime(d):
    """The runtime's object files, which every program here links: built once per call of this script."""
    subprocess.run([*GCC, "-c", *map(str, rt.source_files())], cwd=d, check=True)
    return sorted(map(str, Path(d).glob("*.o")))


def build_c(d, design, runtime, edit=None):
    """Builds the C in folder ``d``. Returns the program, for `start_c`."""
    text = design.c_text()
    if edit and edit[0] in ("C", "RUNS"):
        text = once(edit[1], edit[2], text, "C")
    (d / "m.c").write_text(text)
    r = subprocess.run([*GCC, "m.c", *runtime, "-o", "m", "-lm"],
                       cwd=d, capture_output=True, text=True)
    (d / "gcc.log").write_text(r.stderr)
    if r.returncode:
        raise SystemExit(f"gcc: {d}/gcc.log\n{r.stderr[:1500]}")
    return d / "m"


def start_c(d, exe, seed, stall, more=()):
    """Runs the C in folder ``d``, which has the input files. Returns its complaints."""
    try:
        r = subprocess.run([str(exe.resolve()), str(seed), str(stall), *more], cwd=d, capture_output=True, text=True, timeout=60, env={"ASAN_OPTIONS": "detect_leaks=0"})
    except subprocess.TimeoutExpired:
        return ["the C does not end"]
    return r.stdout.splitlines() + ([f"the C stops with {r.returncode}: {r.stderr[:600]}"] if r.returncode else [])


def run_c(d, design, runtime, seed, stall, edit=None):
    """`build_c` and `start_c` in the same folder."""
    return start_c(d, build_c(d, design, runtime, edit), seed, stall)


# ---- the RTL side

TB = """module tb;
  bit clk, rst = 1; int stall, idle;
  always #5 clk = !clk;
  initial begin
    if (!$value$plusargs("stall=%d", stall)) stall = 0;
    repeat (5) @(posedge clk);
    rst <= 0;
  end
{decl}
  {top} dut (.clk(clk), .rst(rst){pins});
{body}
  always @(posedge clk) begin
    idle <= ({any}) ? 0 : idle + 1;
    if (idle == 1000) begin
{finish}
      $finish;
    end
  end
endmodule
"""
DRIVE = """  int in_{v}; bit end_{v}; bit [{w}-1:0] v_{v};
  initial in_{v} = $fopen("{n}.in", "r");
  always @(posedge clk)
    if (rst) {valid} <= 0;
    else if (!{valid} || {ready}) begin
      {valid} <= 0;
      if (!end_{v} && $urandom_range(99) >= stall) begin
        if ($fscanf(in_{v}, "%h", v_{v}) == 1) begin {valid} <= 1; {data} <= v_{v}; end
        else end_{v} = 1;
      end
    end"""


# For an accelerator: at each new `done` a sum of the bytes at the job's destination, as they are then in the memory object. A long job has no
# transfers, so while one is open the testbench waits, but not without end.
SEEN = """  int f_seen{k}, open{k}; bit was{k}; copy_job_t jobs{k} [$];
  initial f_seen{k} = $fopen("seen{k}.rtl", "w");
  always @(posedge clk) if (!rst) begin
    copy_job_t j; bit [31:0] sum, at;
    open{k} <= open{k} + int'(dut.job{k}.xfer) - int'(dut.done{k}.xfer);
    if (dut.job{k}.xfer) jobs{k}.push_back(dut.job{k}.data);
    if (dut.done{k}.valid && !was{k}) begin
      j = jobs{k}.pop_front(); sum = 0; at = {at};
      for (int i = 0; i < int'(j.len); i++) sum = sum * 31 + 32'(shared.peek(at + i));
      $fdisplay(f_seen{k}, "%h", sum);
    end
    was{k} <= dut.done{k}.valid && !dut.done{k}.xfer;
  end"""
PATIENCE = 200000

# With +touch=ON_DONE,CHANNEL,N,CLOCKS,WRITE,ADDR(hex): so many clocks after the N-th job (or `done`) of a channel, the processor reads or writes the
# word at ADDR. It writes what is there already, so the memory at the end does not depend on it.
PROCESSOR = """  int n_job [CHANNELS], n_done [CHANNELS];
  always @(posedge clk) if (!rst) begin
COUNT
  end
  initial begin
    string text; int on_done, ch, n, clocks, write, who; bit [31:0] addr; bit [STRB*8-1:0] v;
    if ($value$plusargs("touch=%s", text)) begin
      if ($sscanf(text, "%d,%d,%d,%d,%d,%h", on_done, ch, n, clocks, write, addr) != 6) $fatal(1, "touch=%s", text);
      who = shared.enter("the processor");
      while ((on_done != 0 ? n_done[ch] : n_job[ch]) < n) @(posedge clk);
      repeat (clocks) @(posedge clk);
      for (int i = 0; i < STRB; i++) v[8*i +: 8] = shared.peek(addr + i);
      if (write != 0) shared.write(who, addr, v, '1);
      else void'(shared.read(who, addr));
      $display("touched");
    end
  end"""


def shared_object(eng, dw):
    """The instance of the shared memory object, with a place for each memory of the engine's entry."""
    return f"mem_if #(.AW({16 + (len(eng['memories']) - 1).bit_length()}), .DW({dw}), .PARTIES(32)) shared (.clk(clk));"


def object_memory(eng, dw, versions, ext="rtl"):
    """In the testbench: the shared memory object, filled and dumped as words like the arrays of `ram`, with the claims of the entry (`claims`).
    An accelerator claims for each job, so its channel gets none here."""
    mems, words = eng["memories"], (1 << 16) * 8 // dw
    each = lambda what: "\n".join(what.format(m=m, i=i) for i, m in enumerate(mems))
    claims = "\n".join(f"    shared.claim({who}, {base}, {size}, mem_pkg::{mode});" for who, base, size, mode in eng["claims"]
                       if versions[who:who + 1] != ["accel"])
    names = "".join(f'    shared.set_name({k}, "channel {k}");\n' for k in range(len(versions))) + f'    shared.set_name({len(versions)}, "the owner of the sources");\n'
    return f"""  {shared_object(eng, dw)}
  bit [{dw - 1}:0] words [{words}];
  initial begin
{names}{each('    $readmemh("{m}.in", words); store({i});')}
{claims}
  end
  function automatic void store(input int m);
    for (int i = 0; i < 65536; i++) shared.poke((m << 16) + i, words[i / {dw // 8}][i % {dw // 8} * 8 +: 8]);
  endfunction
  function automatic void load(input int m);
    for (int i = 0; i < 65536; i++) words[i / {dw // 8}][i % {dw // 8} * 8 +: 8] = shared.peek((m << 16) + i);
  endfunction
  task dump();
{each('    load({i}); $writememh("{m}.EXT", words);').replace("EXT", ext)}
  endtask
"""


def object_text(eng, dw, versions):
    """`object_memory`, and with `+touch=..` a processor that touches one word (`conflicts.py`)."""
    counts = "\n".join(f"    n_job[{k}] <= n_job[{k}] + int'(dut.job{k}.xfer); n_done[{k}] <= n_done[{k}] + int'(dut.done{k}.xfer);" for k in range(len(versions)))
    return object_memory(eng, dw, versions) + PROCESSOR.replace("STRB", str(dw // 8)).replace("CHANNELS", str(len(versions))).replace("COUNT", counts)


def build_rtl(name, design, edit=None):
    """The simulator with the sources in ``design.form``, or with ``design.versions`` for the channels of a copy system (`pick.py`).
    ``edit``: a bug planted in one of the files, in `pick.sv`, or in a library's (`object/ram.sv`)."""
    eng, dw, unal = config(name)
    decl, pins, body, finish = [], [], [], []
    for ch in design.channels:
        n, v, w = ch.name, c_ident(ch.name), design.width(ch)
        for e in (ch.producer, ch.consumer):
            if e.is_pins:
                p = e.pins
                decl.append(f"  bit {p['valid']}, {p['ready']}; bit [{w}-1:0] {p['data']};")
                pins += [f", .{x}({x})" for x in p.values()]
        if ch.producer.is_pins:
            body.append(DRIVE.format(n=n, v=v, w=w, **ch.producer.pins))
            finish.append(f'      if (!end_{v} || {ch.producer.pins["valid"]}) $display("unread {n}");')
            finish.append(f'      if (dut.{n}.has) $display("left {n}");')
        if ch.consumer.is_pins:
            body.append(f'  int c_{v}; initial c_{v} = $fopen("{n}.clk", "w");\n  always @(posedge clk) if (dut.{n}.xfer) $fdisplay(c_{v}, "%0d", $time / 10);')
            body.append(f"  always @(posedge clk) {ch.consumer.pins['ready']} <= $urandom_range(99) >= stall;")
        body.append(f'  int f_{v}; initial f_{v} = $fopen("{n}.rtl", "w");\n'
                    f'  always @(posedge clk) if (dut.{n}.xfer) $fdisplay(f_{v}, "%h", dut.{n}.data);')
    in_object = design.versions and design.versions.memory == "object"
    if in_object:
        body.append(object_text(eng, dw, design.versions))
        finish.append("      dump();")
    else:
        body += [f'  initial $readmemh("{m}.in", dut.{m});' for m in eng.get("memories", ())]
        finish += [f'      $writememh("{m}.rtl", dut.{m});' for m in eng.get("memories", ())]
    any_ = " || ".join(f"dut.{c.name}.xfer" for c in design.channels)
    fast = [k for k, v in enumerate(design.versions or ()) if v == "accel"]
    if fast:
        decl.append("  import sys_types_pkg::*;")
        body += [SEEN.format(k=k, at="j.dst" if unal else f"j.dst & ~32'd{dw // 8 - 1}") for k in fast]
        body.append(f"  int quiet; always @(posedge clk) quiet <= ({any_}) ? 0 : quiet + 1;")
        any_ += f" || (quiet < {PATIENCE} && ({' || '.join(f'open{k} != 0' for k in fast)}))"
    tb = TB.format(decl="\n".join(decl), top=eng["top"], pins="".join(pins), body="\n".join(body),
                   any=any_, finish="\n".join(finish))
    files, libs, more = sources(eng, design.form), {}, {}
    if design.versions:
        files = [f for f in files if pick.is_shared(f)]
        libs, more = pick.copies(libraries(eng, design.versions)), {"pick.sv": pick.config(design.versions)}
        if in_object:
            files.insert(0, ROOT / "model/mem_if.sv")
            libs["object"] = pick.copies({"object": [pick.OBJECT]}, shared=True)["object"]
        more.update({f"{lib}/{n}": t for lib, texts in libs.items() for n, t in texts.items()})
        if edit:
            more[edit[0]], edit = once(edit[1], edit[2], more[edit[0]], edit[0]), None
    text = {f: once(edit[1], edit[2], f.read_text(), f.name) if edit and edit[0] == f.name else f.read_text() for f in files}
    ver = subprocess.run(["verilator", "--version"], capture_output=True, text=True, check=True).stdout
    key = hashlib.sha256("\0".join([ver, tb, "one driver", *text.values(), *(x for f in more.items() for x in f)]).encode()).hexdigest()[:12]
    d = OUT / f"verilator-{name}-{key}"
    if not (d / "ok").exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / "tb.sv").write_text(tb)
        for n, t in more.items():
            (d / n).parent.mkdir(exist_ok=True)
            (d / n).write_text(t)
        if edit:
            (d / edit[0]).write_text(next(text[f] for f in files if f.name == edit[0]))
            files = [d / f.name if f.name == edit[0] else f for f in files]
        r = subprocess.run(["verilator", "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "-Wwarn-MULTIDRIVEN",
                            "-CFLAGS", "-O1", "-j", "1", "--Mdir", str(d / "obj"), "-o", "simv",
                            *(f"-D{k}={v}" for k, v in defines(eng, dw, unal).items()), *(pick.arguments(d, files, libs) if libs else [*map(str, files), str(d / "tb.sv"), "--top-module", "tb"])], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (d / "build.log").write_text(r.stdout)
        if r.returncode:
            raise SystemExit(f"Verilator: {d}/build.log\n" + "\n".join(r.stdout.splitlines()[-8:]))
        twice = [x for x in r.stdout.splitlines() if "MULTIDRIVEN" in x]
        if twice:           # as when a block that wants pins gets a channel with a buffer
            raise SystemExit(f"Verilator: {d}/build.log\n{twice[0]}")
        (d / "ok").touch()
    return d / "obj/simv"


def run_rtl(d, simv, seed, stall, more=()):
    r = subprocess.run([simv, f"+verilator+seed+{seed}", f"+stall={stall}", *more], cwd=d, capture_output=True, text=True, timeout=600)
    bad = [x for x in r.stdout.splitlines() if x and not x.startswith(("- ", "- S"))]
    return bad + ([f"the simulation stops with {r.returncode}: {r.stderr[:300]}"] if r.returncode else [])


# ---- the comparison

def items(path):
    return [int(x, 16) for x in path.read_text().split()]


def compare(design, rtl, d):
    """The first difference of each channel, and the number of items of each."""
    bad, count = [], {}
    for ch in design.channels:
        a, b = rtl[ch.name], items(d / f"{ch.name}.c")
        count[ch.name] = len(a)
        if not a:
            bad.append(f"{ch.name}: no items at all: nothing was compared")
        elif a != b:
            i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            show = lambda s: f"{s[i]:x}" if i < len(s) else "nothing"
            bad.append(f"{ch.name}: item {i}: RTL {show(a)}, C {show(b)} ({len(a)} and {len(b)} items)")
    return bad, count


def check(name, runtime, seed, stall, mutants, room):
    t0 = time.time()
    design = Design(name)
    eng, dw, unal = config(name)
    stim = eng["stimulus"](random.Random(seed), dw, unal)
    d = OUT / f"{name}-s{seed}"

    def fresh(sub):
        x = d / sub
        x.mkdir(parents=True, exist_ok=True)
        for f in x.iterdir():
            f.unlink()
        for n, v in stim.items():
            (x / f"{n}.in").write_text("".join(f"{i:x}\n" for i in v))
        return x
    base = fresh("same")
    bad = run_rtl(base, build_rtl(name, design), seed, stall)
    rtl = {c.name: items(base / f"{c.name}.rtl") for c in design.channels}
    bad = [f"RTL: {x}" for x in bad] + [f"C: {x}" for x in run_c(base, design, runtime, seed, stall)]
    diff, count = compare(design, rtl, base)
    x, runs = fresh("runs"), Design(name, room=room)
    diff += [f"runs: {y}" for y in run_c(x, runs, runtime, seed, stall) + compare(runs, rtl, x)[0]]
    loops = [str(y).split("/")[-1] for y in runs.prog.loops]
    caught = {}
    for m in mutants:
        engine, *edit = MUTANTS[m]
        if engine in (None, name.split("-")[0]):
            x = fresh(m)
            md = Design(name, edit, room=room if edit[0] == "RUNS" else 0)
            why = run_c(x, md, runtime, seed, stall, edit)
            caught[m] = (why + compare(md, rtl, x)[0] or [None])[0]
            if caught[m]:
                shutil.rmtree(x)        # 10 to 30 MB each; one that is not caught stays, to look at
    return bad + diff, count, caught, time.time() - t0, loops


def arguments(doc):
    ap = argparse.ArgumentParser(description=doc.split("\n")[0])
    ap.add_argument("configs", nargs="*", default=CONFIGS)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--stall", type=int, default=30, help="how often a pin stalls, in percent")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("-j", type=int, default=2)
    return ap


def parse(ap):
    a = ap.parse_args()
    if set(a.configs) - set(CONFIGS):
        ap.error(f"configurations: {' '.join(CONFIGS)}")
    return a


def main():
    ap = arguments(__doc__)
    ap.add_argument("--room", type=int, default=64, help="items in the channels of the beats, for the C with runs")
    a = parse(ap)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rt-", dir=OUT) as d, ThreadPoolExecutor(a.j) as ex:
        runtime = build_runtime(d)
        done = [(c, ex.submit(check, c, runtime, a.seed, a.stall, MUTANTS if a.mutants else (), a.room)) for c in a.configs]
    return report(done)


def report(done):
    """Prints the results of (configuration, future of `check`); returns whether something is wrong."""
    failed, caught = False, {}
    for c, f in done:
        try:
            bad, count, got, secs, *loops = f.result()
        except ProcError as e:
            bad, count, got, secs, loops = [str(e)], {}, {}, 0, []
        failed |= bool(bad)
        print(f"{c}: {'DIFFERENT' if bad else 'same'}: {', '.join(f'{n} {k}' for n, k in count.items())} ({secs:.0f} s)")
        for x in bad:
            print(f"    {x}")
        for x in loops[0] if loops else ():
            print(f"    {x}")
        for m, why in got.items():
            caught.setdefault(m, []).append((c, why))
    for m, rs in caught.items():
        hit = [(c, why) for c, why in rs if why]
        failed |= not hit
        print(f"planted {m}: " + (f"caught in {len(hit)} of {len(rs)}; {hit[0][0]}: {hit[0][1].strip()[:150]}" if hit else "NOT CAUGHT"))
    return failed


if __name__ == "__main__":
    sys.exit(main())
