"""Two read engines that share one memory (`model/system/rd_sys2.sv`), as C against its RTL, in every clock and by contents.

    python checks/csw/system.py [sys-32 sys-32u sys-64 sys-64u syslev-32 syslev-64u syswr-32 syswr-64u copy-32 copy-32u copy-64 copy-64u] [--seed N ..] [--stall N] [--buf N] [--mutants] [--runs [--room N ..] | --pform]

The comparison in every clock is that of `gform.py`: one program with the C and the Verilated RTL, resets in the second pass.
`syslev-*` is the same system with each engine in a module of its own that has another level inside, and an arbiter
and a router with arrays of channels as ports (`rd_sys2_levels.sv`). `syswr-*`: two write engines that store to one memory
(`wr_sys2.sv`); its jobs, contents and planted bugs are in `syswr.py`, and the memory at the end is compared too.
`copy-*`: one copy channel, jobs in and `done` out, with a memory that it reads and writes (`copy_sys.sv`, `syscopy.py`).
`copy2-*`, `copy4-*`, `copy8-*`: 2, 4 and 8 of them that share the memory; per clock, with `--runs` and with `--pform`.
`copy1m2-*` to `copy8m4-*`: 1 to 8 channels and 2 or 4 memories, each channel copies between all of them; as `copy2-*`.
It would not see a mistake that both sides share, because both come from the same source. So what leaves each channel in the first
pass is also compared with what this file computes from the descriptors and the memory alone: the bytes that count, `keep`, `last`,
the ID, `dest` and `user` of each beat, and the status. Not checked here: which channel the arbiter serves first (only that C and RTL agree).

`--mutants` plants bugs, each twice: in the C only, which the clocks must show, and in both sides, which only the contents (or
items that are left) can show. Output: `rundir/csw/gform/sys-*`.

`--runs`: the C that does many clocks in one call (`gruns.py`) instead, with the rooms `--room` in the channels of the beats. Its arbiter may
choose in another order than the RTL, and both are right. So the items of each channel are compared in their order, those in the two
channels that both engines share (`mem_ar`, `mem_r`) for each engine on its own; and the contents as above. How many
items of `mem_ar` stand at another place than in the RTL is shown as `moved`. `--mutants` then plants bugs in the C only, and both the
comparison and the contents must show each (those of the arbiter's own state: one of them). Output: `rundir/csw/gruns/sys-*`.

`--pform`: no C. The RTL with the P-form of every block that has one (engines, copy control; the arbiters and memories have one form only)
against the RTL with the G-form: the items of each channel in their order, as with `--runs`, the memory at the end, and the contents.
Not the clocks: the two forms take different ones. `--mutants` plants bugs in the P-form of the copy control (`copy-*`), in the blocks that
the channels share (`copy4-*`), or in the splitters and memories (`copy4m4-*`).

`--orig`: as `--pform`, but with the original's engines (verilog-axi) in the place of ours (`model/orig/`), for the copy systems. The rest is
G-form in both. The channels inside our engines are left out, and bytes of a write beat that are not stored do not count. `--mutants` plants
bugs in the adapters around those engines.

`--pick pform,0=orig`: as `--orig`, but a SystemVerilog `config` chooses the version of each channel (`gform`, `pform` or `orig`): here the P-form in
all and the original in channel 0. The simulator says which one each channel has, and a run fails if that is not the one asked for (`pick.py`).
`--mutants` plants wrong rules in the config, which Verilator takes without a message; they need channel 0 to differ from the others.

`--pick gform,memory=object`: the memories keep their bytes in the shared memory object (`model/object/ram.sv`, `model/mem_if.sv`), also with other versions of the
channels. There each channel has a claim on what it may write, so a write by another is reported. `--mutants` plants bugs in that version, and a config without its rule.
`--pick accel,memory=object`: an accelerator (`model/accel/copy_channel.sv`) in the place of each channel, or of one (`gform,0=accel,memory=object`). Both sides then get
only the jobs that stay inside the memories. Compared are every `done`, the bytes at the destination when it comes, and the memory at the end; the clocks of each
`done` are in `done<channel>.clk` of the run's folder, for a look at the time.

`--runs --pick gform,1=pform`: the C of `--runs`, made from the design with the same `config`: the front end reads the same libraries and rules. The run
prints which version each channel has in the C, and fails if it is not the one asked for. `orig` can't be in the C: the message names the channel's
instance and the module. `--mutants` plants the same wrong rules.

`--runs --pform`: the C of `--runs`, but with the P-form of those blocks, in one program with the G-form arbiters, against the G-form RTL
as with `--runs`. Every loop over beats must go many beats at a time when its channels have room. `--mutants` plants the bugs of both options,
and in the generated C those of a process that stops and goes on: waits, its place, what wakes it, what a run keeps."""
import argparse
import random
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gform
import gruns
import pform
import pick
from gform import GDesign, build_rtl, prepare, run
import syscopy  # noqa: F401  adds its entry to ENGINES
import syswr
from pform import AW, ENGINES, config, items, pack, report, run_c, run_rtl, split, transfers
from syswr import MEM       # bytes, at address 0; outside there is nothing

FIELDS = (AW, 20, 8, 8, 8, 1)       # rd_desc_t: addr, len, tag, id, dest, user


def stimulus(rng, dw, unal, n=200, big=(True, False)):
    """Descriptors for each channel, most of them inside the memory, some over its end or outside, and what the memory holds."""
    x = {"ram.mem": [rng.getrandbits(dw) for _ in range(MEM * 8 // dw)]}
    for ch in range(2):
        x[f"desc{ch}"] = desc = []
        for i, (addr, size) in enumerate(transfers(rng, dw // 8, unal, n, big=big[ch])):
            if size < 0x90000:                      # the long one wraps to address 0 and then reads the whole memory
                where = rng.random()
                if where < .9:
                    addr %= MEM
                elif where < .95:
                    addr = MEM - rng.randint(1, size + 20)
            desc.append(pack(*zip((addr, size, *(rng.getrandbits(8) for _ in range(3)), rng.getrandbits(1)), FIELDS)))
    return x


def count(stim, dw):
    """The beats that both engines give at AXIS."""
    return sum(-(-split(v, FIELDS)[1] // (dw // 8)) for ch in range(2) for v in stim[f"desc{ch}"])


ENGINES["sys"] = dict(count=count, speed={"long": dict(big=(True, True)), "short": dict(n=2000, big=(False, False))},    # for `speed.py`
    top="rd_sys2", stimulus=stimulus, memories=["ram.mem"], beats=["r0", "r1", "axis0", "axis1", "mem_r"], files=[
    "rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv", "pform/rd_addr.sv", "gform/rd_cmd_chan.sv", "pform/rd_data.sv",
    "system/ar_arb2.sv", "system/ram_rd.sv", "system/r_route2.sv", "system/rd_sys2.sv"])
# The same made of levels: other files, and the channels to the memory are an array.
ENGINES["syslev"] = {**ENGINES["sys"], "top": "rd_sys2_levels", "beats": ["r[0]", "r[1]", "axis0", "axis1", "mem_r"],
                     "files": [f.replace("_arb2", "_arb").replace("_route2", "_route") for f in ENGINES["sys"]["files"][:-1]] + ["system/rd_front.sv", "system/rd_engine.sv", "system/rd_sys2_levels.sv"]}
CONFIGS = [*(f"sys-{dw}{u}" for dw in (32, 64) for u in ("", "u")), "syslev-32", "syslev-64u"]
WRITE = ["syswr-32", "syswr-64u"]
COPY = ["copy-32", "copy-32u", "copy-64", "copy-64u"]
ALL = [*CONFIGS, *WRITE, *COPY]
MANY = [f"copy{n}-{w}" for n in (2, 4, 8, *(f"{n}m{m}" for n in (1, 2, 4, 8) for m in (2, 4))) for w in ("32", "32u", "64", "64u")]        # not in ALL: many builds

# (file, pattern, replacement). None may read an item that is not there: the RTL shows random data then, and both sides would differ.
MUTANTS = {
    "arbiter-id": ("ar_arb2.sv", r"CHW'\(FIRST \+ 1\), ar: i1", "CHW'(FIRST + (i1.item.len != 3)), ar: i1"),
    "arbiter-item": ("ar_arb2.sv", r"ar: i1\.item\}", "ar: i0.has ? i0.item : i1.item}"),
    "router-channel": ("r_route2.sv", r"(?s)o0\.load(.*?)o1\.load", r"o0.load\g<1>o0.load"),
    "memory-step": ("ram_rd.sv", r"word \+ WAW'\(1\)", "word + WAW'(left != 7)"),
    "memory-end": ("ram_rd.sv", r"\(q\.ar\.addr >> MEM_AW\) != 0", "(q.ar.addr >> (MEM_AW + 1)) != 0"),
    "memory-beats": ("ram_rd.sv", r"left <= q\.ar\.len;", "left <= q.ar.len == 9 ? 8'd8 : q.ar.len;"),
    "memory-channel": ("ram_rd.sv", r"ch   <= q\.ch;", "ch   <= q.ar.len == 5 ? CHW'(0) : q.ch;"),
}
# The same bugs where the arbiter and the router have arrays of channels.
ARRAYS = {
    "arbiter-id": ("ar_arb.sv", r"CHW'\(FIRST \+ k\), ar", "CHW'(FIRST + (k == 1 && i[k % N].item.len == 3 ? 0 : k)), ar"),
    "arbiter-item": ("ar_arb.sv", r"ar: i\[k % N\]\.item", "ar: i[0].has ? i[0].item : i[k % N].item"),
    "router-channel": ("r_route.sv", r"o\[k % N\]\.load", "o[0].load"),
}


def planted(name, runs=False, pform=False):
    """The bugs for this configuration, as {name: (file, pattern, replacement)}; with ``runs`` those for `--runs` too, with ``pform`` for the P-form."""
    own = config(name)[0].get("mutants") or {**MUTANTS, **(ARRAYS if name.startswith("syslev") else {})}
    one = config(name)[0].get("channels") == 1      # an arbiter with one input has nothing to choose: its `last` never changes
    forms = {**config(name)[0].get("pform_mutants", {}), **(PROCESS_MUTANTS if one else FULL_MUTANTS if name.startswith("copy") else {})} if pform else {}
    return {**own, **(RUN_MUTANTS if runs and not one else {}), **forms}


def all_planted(a, runs=False):
    return list(dict.fromkeys(m for name in a.configs for m in planted(name, runs, a.pform)))


def wrong_in(x, name, ext="out"):
    """What is wrong with the results in folder ``x``, by the jobs alone."""
    eng, dw, unal = config(name)
    return eng.get("contents", contents)(x, dw, unal, ext)


# For `--runs`: in the C, what an action sees of the action before it in the same clock.
RUN_MUTANTS = {
    "arbiter-new-last": ("C", r"(?s)const uint8_t o_last = s->last;(.*?)    \} while \(fired", r"\n#define o_last s->last\n\g<1>\n#undef o_last\n    } while (fired"),
}
# For `--runs --pform`: in the C of the first P-form block that has the text (channel 0). "RUNS": where loops over beats are runs, so not with `--room 0`.
PROCESS_MUTANTS = {
    "get-no-wait": ("C", r"(case \d+:\s*)if \(!\w+_items\(c_b\)\) return 0;", r"\g<1>"),
    "not-woken-by-items": ("C", r"\(t->c_b_0_\.news & 1\)", "0"),
    "run-forgets-count": ("RUNS", r"l->out_left = v_out_left;", ""),
    "run-forgets-error": ("RUNS", r"l->rresp = v_rresp;", ""),
    "run-wrong-place": ("RUNS", r"q_axis\[\(i_axis \+ k_axis\) & m_axis\] =", "q_axis[(i_axis + k_axis) & (m_axis >> 1)] ="),
    "run-too-long": ("RUNS", r"( k = \w+_places\(c_axis\));", r"\g<1> + 1;"),
}
# These show only where a put of a beat has to wait: not with one channel, whose memory takes every beat at once. Best with `copy4-32 --stall 60`.
FULL_MUTANTS = {
    "put-no-wait": ("C", r"(case \d+:\s*)if \(!\w+_places\(c_w\)\) return 0;", r"\g<1>"),
    "place-not-kept": ("C", r"l->at = \d+; (/\* w\.put)", r"\g<1>"),
    "not-woken-by-places": ("C", r"(awake_ch0_rd_data \|\|.*?)\(t->c_ch0_data\.news & 2\)", r"\g<1>0"),
}
INSIDE = re.compile(r"\.(rd|wr)\.")         # channels inside an engine
WHO = {"pform": "P-form", "orig": "original", "pick": "chosen"}
BEATS = re.compile(r"(req_|mem\d?_)?w\d?(\[\d\])?")     # those with write beats, wr_w_t
SHARED = re.compile(r"mem\d?_(ar|r|aw|b)")        # channels with items of both engines; the number of the engine is on top


def contents(d, dw, unal, ext="out"):
    """What is wrong with the items that left, by the descriptors and the memory in folder ``d``."""
    strb, bad = dw // 8, []
    mem = b"".join(w.to_bytes(strb, "little") for w in items(d / "ram.mem.in"))
    for ch in range(2):
        axis, sts = [], []
        for v in items(d / f"desc{ch}.in"):
            addr, size, tag, *ids = split(v, FIELDS)
            if not unal:
                addr -= addr % strb                 # an aligned engine does not look at these bits
            data = bytes(mem[a] if a < MEM else 0 for a in (x % (1 << AW) for x in range(addr, addr + size)))
            for i in range(0, size, strb):
                part = data[i:i + strb]
                axis.append((int.from_bytes(part, "little"), (1 << len(part)) - 1, int(i + strb >= size), *ids))
            touched = (a % (1 << AW) for a in range(addr, addr + size))
            sts.append((tag, 5 if any(a >= MEM for a in touched) else 0))       # 5: decode error
        got = []
        for v in items(d / f"axis{ch}.{ext}"):
            x, keep, *rest = split(v, (dw, strb, 1, 8, 8, 1))
            got.append((x & sum(0xff << 8 * i for i in range(strb) if keep >> i & 1), keep, *rest))
        for what, want, have in ((f"axis{ch}", axis, got), (f"sts{ch}", sts, [tuple(split(v, (8, 4))) for v in items(d / f"sts{ch}.{ext}")])):
            if want != have:
                i = next((i for i, (a, b) in enumerate(zip(want, have)) if a != b), min(len(want), len(have)))
                show = lambda x: " ".join(f"{f:x}" for f in x[i]) if i < len(x) else "nothing"
                bad.append(f"{what}: item {i} of {len(want)} is {show(have)}, not {show(want)}")
    return bad


def both(x, name, a, seed, edit=None, rtl_edit=None):
    """Runs one configuration in folder ``x``. Returns (complaints of the clocks, of the contents, counts)."""
    design = GDesign(name, edit, RV_BUF=a.buf)
    bad, count = run(x, build_rtl(name, design, a.buf, rtl_edit), design, seed, a.stall, edit)
    return bad, [] if bad else wrong_in(x, name), count


def options(a, seed):
    return argparse.Namespace(buf=a.buf, seed=seed, inside="accel" in (a.pick or ""))


def check(name, a, seed):
    t0 = time.time()
    bad, wrong, count = both(prepare(name, options(a, seed), "same"), name, a, seed)
    return bad + wrong, count, {}, time.time() - t0


def plant(m, a, shared):
    """A planted bug, in the C or (``shared``) in both sides: (configuration, what was seen, whether that is what must see it)."""
    seed = a.seed[0]
    for name in a.configs:
        edit = planted(name).get(m)
        if not edit:
            continue
        x = prepare(name, options(a, seed), f"{m}-{'both' if shared else 'c'}")
        bad, wrong, _ = both(x, name, a, seed, edit, edit if shared else None)
        why = (bad or wrong or [None])[0]
        if why:
            shutil.rmtree(x)
            differs = why.startswith("clock") and ": RTL " in why
            return name, why, differs != shared
    return name, None, False


def stored(x, dw):
    """A write beat (wr_w_t: data, strb, last) with 0 in the bytes that are not stored."""
    data, strb, last = split(x, (dw, dw // 8, 1))
    return pack((data & sum(0xff << 8 * i for i in range(dw // 8) if strb >> i & 1), dw), (strb, dw // 8), (last, 1))


def difference(design, rtl, d, mixed=(), engines=2, ext="c", who="C", dw=0):
    """What each channel shows of the first difference, the counts, and the items of `mem_ar` at another place.
    ``ext`` and ``who``: the files in ``d`` with the other side's items, and its name.
    With ``dw`` the bytes of a write beat that are not to be stored do not count: ours has 0 there, the original does not.
    Channels in ``mixed`` carry items of several sources without a number: they are only counted."""
    bad, count = [], {}
    c = {ch.name: items(d / f"{ch.name}.{ext}") for ch in design.channels}
    for ch in design.channels:
        a, b, w = rtl[ch.name], c[ch.name], design.width(ch) - 3
        if dw and BEATS.fullmatch(ch.name):
            a, b = ([stored(x, dw) for x in s] for s in (a, b))
        count[ch.name] = len(a)
        if ch.name in mixed:
            continue
        parts = [(f" of engine {e}", [x for x in a if x >> w == e], [x for x in b if x >> w == e]) for e in range(8)] if SHARED.fullmatch(ch.name) else [("", a, b)]
        if not all(x for _, x, _ in parts[:engines]):
            bad.append(f"{ch.name}: no items at all: nothing was compared")
        for of, x, y in parts:
            if x != y:
                i = next((i for i, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y)))
                show = lambda s: f"{s[i]:x}" if i < len(s) else "nothing"
                bad.append(f"{ch.name}: item {i}{of}: RTL {show(x)}, {who} {show(y)} ({len(x)} and {len(y)} items)")
    for m in design.memories:
        end = d / f"{m}.{ext}"
        if not end.exists():
            bad.append(f"{m}: the {who} stopped before the end and wrote no memory")
        elif m in rtl and rtl[m] != items(end):
            bad.append(f"{m}: at the end the {who} holds something else than the RTL")
    first = next(n for n in ("mem_ar", "mem0_ar", "mem_aw", "done0") if n in c)
    return bad, count, sum(x != y for x, y in zip(rtl[first], c[first]))


class PRunDesign(gruns.RunDesign):
    """The same with the P-form of the blocks that have one."""
    form = "pform"


def roomy(name, few=True):
    """The channels that get room in fast C."""
    eng = config(name)[0]
    return [*eng["beats"], *(eng.get("few", ()) if few else ())]


def in_runs(name, a, seed, n, sub, rtl, edit=None, few=True):
    """The C in runs with room ``n``, with `--pform` of the P-form blocks: (its complaints and differences, what is wrong with the contents, counts, items moved).
    Without ``few`` only the channels of beats have room, so that these run full."""
    x = gruns.prepare(name, options(a, seed), f"p-{sub}" if a.pform else f"pick-{a.pick}-{sub}" if a.pick else sub)
    design = (PRunDesign if a.pform else gruns.RunDesign)(name, edit, room={b: n for b in roomy(name, few)},
                                                          versions=picked(name, a.pick) if a.pick else None)
    why = run_c(x, design, [], seed, a.stall, edit)
    if a.pick:
        why = design.wrong_choice + why
        print(f"{name} seed {seed} room {n}: the C has " + ", ".join(f"channel {k} {v}" for k, v in enumerate(design.seen)))
    if n >= 4:      # otherwise equal results would say nothing about the loops over beats
        why += [f"{x.process} line {x.loc.line}: the loop over beats goes one by one: {x.why}" for x in design.prog.loops
                if Path(x.loc.file).name in ("rd_data.sv", "wr_eng.sv") and x.why]
    if a.pick and "accel" in design.versions:       # only the channels that an accelerator has too
        design = in_form(name, "pick", a.pick)
    bad, count, moved = difference(design, rtl, x, config(name)[0].get("mixed", ()), config(name)[0].get("channels", 2))
    return why + bad, wrong_in(x, name, "c"), count, moved


def rtl_items(name, a, seed, fresh):
    design = gruns.RunDesign(name, room={})
    if fresh:
        x = gruns.prepare(name, options(a, seed), "rtl")
        bad = run_rtl(x, pform.build_rtl(name, design), seed, a.stall)
        bad = [f"RTL: {b}" for b in bad or wrong_in(x, name, "rtl")]
    else:
        x, bad = gruns.OUT / f"{name}-s{seed}/rtl", []
    return bad, {n: items(x / f"{n}.rtl") for n in [*(c.name for c in design.channels), *design.memories]}


def check_runs(name, a, seed):
    t0 = time.time()
    bad, rtl = rtl_items(name, a, seed, True)
    places = {}
    for n in a.room:
        diff, wrong, count, places[f"moved with room {n}"] = in_runs(name, a, seed, n, f"room{n}", rtl)
        bad += [f"room {n}: {x}" for x in diff + wrong]
        if n and a.mutants and config(name)[0].get("few"):      # `plant_runs` needs it
            diff, wrong, *_ = in_runs(name, a, seed, n, f"beats{n}", rtl, few=False)
            bad += [f"room {n} for beats only: {x}" for x in diff + wrong]
    return bad, {**count, **places}, {}, time.time() - t0


def plant_choice(m, a):
    """In the C, with a version for each channel. A wrong rule in the config: the front end's parser refuses it, or what it chose is another version than
    the one asked for, in every configuration. A bug in the accelerator or in the memories on the object: the contents or a conflict show it in one."""
    for name in a.configs:
        versions = picked(name, a.pick)
        edit = {**{k: ("pick.sv", *e) for k, e in pick.WRONG.items()}, **versions.planted()}[m]
        if edit[0] == "pick.sv":
            try:
                why = gruns.RunDesign(name, edit, room={}, versions=versions).wrong_choice
            except SystemExit as e:
                why = [x for x in str(e).splitlines() if "error: " in x and "nolib" in x]
            if not why:
                return f"NOT CAUGHT in {name}"
        else:
            _, rtl = rtl_items(name, a, a.seed[0], False)
            diff, wrong, *_ = in_runs(name, a, a.seed[0], a.room[0], m, rtl, edit)
            why = [x for x in diff if "CONFLICT" in x] + wrong
            if why:
                break
    return f"caught in {name}: {why[0].strip()[:170]}" if why else "NOT CAUGHT"


def plant_runs(m, a):
    seed, seen = a.seed[0], []
    for name in a.configs:
        edit = planted(name, True, a.pform).get(m)
        if not edit:
            continue
        _, rtl = rtl_items(name, a, seed, False)
        for n, few in [(n, few) for few in (True, False) for n in a.room if few or n and config(name)[0].get("few")]:
            if edit[0] == "RUNS" and n < 4:
                continue
            diff, wrong, *_ = in_runs(name, a, seed, n, m, rtl, edit, few)
            if diff and wrong or (diff or wrong) and m in {**RUN_MUTANTS, **PROCESS_MUTANTS, **FULL_MUTANTS}:
                shutil.rmtree(gruns.OUT / f"{name}-s{seed}" / (f"p-{m}" if a.pform else m))
                return f"caught in {name} room {n}{'' if few else ' for beats only'}: {(diff or wrong)[0].strip()[:110]}" + (f"; {wrong[0][:80]}" if diff and wrong else "")
            seen += diff[:1] + wrong[:1]
    return "NOT CAUGHT" + (f" by both: {seen[0]}" if seen else "")


def main_runs(a):
    gruns.OUT.mkdir(parents=True, exist_ok=True)
    pform.OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.j) as ex:
        list(ex.map(lambda c: pform.build_rtl(c, gruns.RunDesign(c, room={})), a.configs))
        failed = report([(f"{c}{' P-form' if a.pform else f' {a.pick}' if a.pick else ''} seed {s}", ex.submit(check_runs, c, a, s)) for c in a.configs for s in a.seed])
        plant, bugs = (plant_choice, picked(a.configs[0], a.pick).planted()) if a.pick else (plant_runs, all_planted(a, True))
        for m, f in [(m, ex.submit(plant, m, a)) for m in (bugs if a.mutants else ())]:
            print(f"planted {m}: {f.result()}")
            failed |= f.result().startswith("NOT")
    return failed


def picked(name, text):
    return pick.parse(text, config(name)[0].get("channels", 1))


def in_form(name, form, choice=None):
    """The channels are those of the G-form: outside the blocks both have the same. Those inside our engines the original does not have.
    An accelerator has only jobs and `done`: nothing of its channel counts on the way to the memories, nor what the memories get from all channels."""
    design = gruns.RunDesign(name, room={})
    design.form = form
    if form == "orig":
        design.channels = [c for c in design.channels if not INSIDE.search(c.name)]
    if form == "pick":
        design.form, design.versions = "gform", picked(name, choice)
        original = tuple(f"ch{k}." for k, v in enumerate(design.versions) if v == "orig")
        design.channels = [c for c in design.channels if not (c.name.startswith(original) and INSIDE.search(c.name))]
        fast = "".join(str(k) for k, v in enumerate(design.versions) if v == "accel")
        if fast:
            design.channels = [c for c in design.channels if not re.match(rf"mem|ch[{fast}]\.|\w+\[[{fast}]\]$", c.name)]
    return design


def in_pform(name, a, seed, sub, rtl, edit=None):
    """The P-form RTL, or that with the original's engines, or with a version for each channel: (its complaints and differences from the G-form RTL, what is wrong with the contents, counts)."""
    x = gruns.prepare(name, options(a, seed), sub)
    design = in_form(name, a.form, a.pick)
    if a.pick and edit:         # with a wrong version, the testbench must not look inside the engines: the build would fail before the check
        design.channels = [c for c in design.channels if not INSIDE.search(c.name)]
    why = run_rtl(x, pform.build_rtl(name, design, edit), seed, a.stall)
    eng, dw, _ = config(name)
    if a.pick:
        said, why = [[x for x in why if x.startswith("version ") == is_it] for is_it in (True, False)]
        other, seen = pick.wrong(said, design.versions, pick.copies(pform.libraries(eng, design.versions)),
                                 memories=[m.split(".")[0] for m in eng["memories"]])
        why = other + why
        if not edit:
            print(f"{name} seed {seed}: the simulator has " + ", ".join(f"channel {k} {v}" for k, v in enumerate(seen))
                  + (", the memories in the shared object" if design.versions.memory == "object" else ""))
    bad, count, _ = difference(design, rtl, x, eng.get("mixed", ()), eng.get("channels", 2), "rtl", WHO[a.form], dw if a.form == "orig" or "orig" in (design.versions or ()) else 0)
    return why + bad, wrong_in(x, name, "rtl"), count


def check_pform(name, a, seed):
    t0 = time.time()
    bad, rtl = rtl_items(name, a, seed, True)
    diff, wrong, count = in_pform(name, a, seed, f"pick-{a.pick}" if a.pick else a.form, rtl)
    return bad + [f"{WHO[a.form]}: {x}" for x in diff + wrong], count, {}, time.time() - t0


def plant_pform(m, a):
    seed, seen = a.seed[0], []
    for name in a.configs:
        edit = config(name)[0].get(f"{a.form}_mutants", {}).get(m)
        if edit:
            _, rtl = rtl_items(name, a, seed, False)
            diff, wrong, _ = in_pform(name, a, seed, f"{a.form}-{m}", rtl, edit)
            if diff and wrong:
                return f"caught in {name}: {diff[0].strip()[:110]}; {wrong[0][:80]}"
            seen += diff[:1] + wrong[:1]
    return "NOT CAUGHT" + (f" by both: {seen[0]}" if seen else "")


def plant_pick(m, a):
    """A wrong rule in the config: the choice that the simulator reports must be another than the one asked for. A bug in the memories on the object: the
    contents or a claim must show it, in one of the configurations at least."""
    for name in a.configs:
        edit = picked(name, a.pick).planted()[m]
        _, rtl = rtl_items(name, a, a.seed[0], False)
        diff, wrong, _ = in_pform(name, a, a.seed[0], f"pick-{a.pick}-{m}", rtl, edit)
        if edit[0] == "pick.sv":
            why = [x for x in diff if x.startswith(("channel ", "memory "))]
            if not why:
                return f"NOT CAUGHT in {name}"
        else:
            why = [x for x in diff if "CONFLICT" in x] + wrong
            if why:
                break
    return f"caught in {name}: {why[0][:170]}" if why else "NOT CAUGHT"


def main_pform(a):
    for d in (gruns.OUT, pform.OUT):
        d.mkdir(parents=True, exist_ok=True)
    forms = [(c, form) for c in a.configs for form in ("gform", a.form)]

    def build(c, form):
        pform.build_rtl(c, in_form(c, form, a.pick))

    with ThreadPoolExecutor(a.j) as ex:
        list(ex.map(lambda x: build(*x), forms))
        failed = report([(f"{c} {a.pick or WHO[a.form]} seed {s}", ex.submit(check_pform, c, a, s)) for c in a.configs for s in a.seed])
        bugs = dict.fromkeys(m for c in a.configs for m in config(c)[0].get(f"{a.form}_mutants", ())) if a.mutants else ()
        plants = [(m, ex.submit(plant_pform, m, a)) for m in bugs]
        if a.pick and a.mutants:
            plants = [(m, ex.submit(plant_pick, m, a)) for m in picked(a.configs[0], a.pick).planted()]
        for m, f in plants:
            print(f"planted {m}: {f.result()}")
            failed |= f.result().startswith("NOT")
    return failed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("configs", nargs="*", default=ALL)
    ap.add_argument("--seed", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--stall", type=int, default=30, help="how often a pin stalls, in percent")
    ap.add_argument("--buf", type=int, default=1, help="items in each buffer (RV_BUF)")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--runs", action="store_true", help="the C that does many clocks in one call")
    ap.add_argument("--pform", action="store_true", help="the P-form RTL against the G-form RTL; with --runs the C of the P-form instead")
    ap.add_argument("--orig", action="store_true", help="the RTL with the original's engines (verilog-axi) against that with ours, copy systems only")
    ap.add_argument("--pick", metavar="VERSION[,CHANNEL=VERSION ..]", help="the RTL with a version for each channel, chosen by a `config`, against ours; with --runs the C instead")
    ap.add_argument("--room", type=int, nargs="+", default=[0, 64], help="with --runs: items in the channels of the beats (systems with several memories: in all inner channels); 0: as in the RTL")
    ap.add_argument("-j", type=int, default=2)
    a = ap.parse_args()
    if set(a.configs) - {*ALL, *MANY}:
        ap.error(f"configurations: {' '.join([*ALL, *MANY])}")
    if a.orig and (a.runs or a.pform or set(a.configs) - {*COPY, *MANY}):
        ap.error("--orig: RTL only, for the copy systems, without --runs and --pform")
    if a.pick:
        if a.pform or a.orig or set(a.configs) - {*COPY, *MANY}:
            ap.error("--pick: for the copy systems, without --pform and --orig")
        try:
            versions = [picked(c, a.pick) for c in a.configs]
        except ValueError as e:
            ap.error(f"--pick: {e}")
        if a.mutants and not all(v.planted() for v in versions):
            ap.error("--pick with --mutants: channel 0 must have another version than the others, as in pform,0=orig, or the memories, as in gform,memory=object")
    if a.runs:
        return main_runs(a)
    a.form = "orig" if a.orig else "pick" if a.pick else "pform"
    if a.pform or a.orig or a.pick:
        return main_pform(a)
    gform.OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.j) as ex:
        # One build for each configuration first: two seeds must not build in the same folder.
        list(ex.map(lambda c: build_rtl(c, GDesign(c, RV_BUF=a.buf), a.buf), a.configs))
        failed = report([(f"{c} seed {s}", ex.submit(check, c, a, s)) for c in a.configs for s in a.seed])
        # With several channels or memories only in the C: `--pform` plants the same bugs in both, where the jobs must show them.
        sides = (False,) if set(a.configs) <= set(MANY) else (False, True)
        planted = [(m, s, ex.submit(plant, m, a, s)) for m in (all_planted(a) if a.mutants else ()) for s in sides]
        for m, shared, f in planted:
            name, why, right = f.result()
            failed |= not right
            print(f"planted {m} in {'both' if shared else 'the C'}: " + ("NOT CAUGHT" if not why else
                  f"{'caught' if right else 'SEEN IN THE WRONG WAY'} in {name}: {why.strip()[:150]}"))
    return failed


if __name__ == "__main__":
    sys.exit(main())
