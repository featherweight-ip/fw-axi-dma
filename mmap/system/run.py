"""The CPU, DMA and crossbar system.   python mmap/system/run.py [check ...]   (needs the pinned verilator on PATH)

- original, gform: data goes CPU -> RAM 0 -> DMA -> RAM 1 -> CPU and no map complains; with verilog-axi's DMA and with this repo's G-form
  `original` also runs meant_or_can: a promise about what the DMA uses is held apart from what the crossbar lets it reach
- local_maps: extract.py finds both facts on the links of both initiators, whichever DMA is inside
- search: reach.py on maps made by hand, for what this system does not have: two levels, a repeating target, a loop
- reach, packed: what reach.py computes from those facts for each initiator, against where single accesses really end up, at window edges,
  in holes and elsewhere; with the windows of the system, and with several windows per RAM that the crossbar places itself
- wrong_window, wrong_port, deleted_map, decode_error: faults planted in a copy of system.sv, and who catches each"""
import random
import re
import sys
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import harness  # noqa: E402
from extract import End, Link, LocalMap, LocalMaps, Region, extract  # noqa: E402
from reach import dead_ends, dump, look, reach as reaches  # noqa: E402
from harness import LIB, REPO, RTL, RV_IF, VENDOR, need, sh, simulate  # noqa: E402

OUT = REPO / "rundir/mmap/system"
MODEL = REPO / "model"
SYSTEM = [*LIB, *VENDOR, str(RTL / "axi_dma.v"), str(HERE / "cpu_driver.sv"), str(HERE / "system.sv")]
G_FORM = [str(RV_IF)] + [str(MODEL / f) for f in """rd_eng_top_types_pkg.sv gform/rd_addr.sv gform/rd_cmd_chan.sv gform/rd_data.sv
    gform/rd_eng_top.sv shell/axi_dma_rd_shell.v wr_eng_top_types_pkg.sv gform/wr_eng.sv gform/wr_sts_chan.sv gform/wr_sts.sv
    gform/wr_eng_top.sv shell/axi_dma_wr_shell.v""".split()]
# DMA -> its files and macros
DMAS = dict(original=([str(RTL / "axi_dma_rd.v"), str(RTL / "axi_dma_wr.v")], []), gform=(G_FORM, ["DW=32", "AW=32"]))
RAM = [(0, 0x10000), (1, 0x40000)]
NO_WRITE = {("dma", 0)}


def run(dma):
    files, defines = DMAS[dma]
    log = simulate(OUT / dma, "tb", [*files, *SYSTEM, str(HERE / "tb.sv")], *(f"+define+{d}" for d in defines))
    need("%Error" not in log, f"a map complains: {re.findall('.*%Error.*', log)[:1]}")
    copies = re.findall(r"COPY .* (\d+) wrong (\d+)", log)
    need(len(copies) == 5 and all(w == "0" for _, w in copies), f"wrong data: {copies}")
    need("DMAERR 0" in log, "the DMA reports an error")
    cpu, dma, *rams = [(int(w), int(r)) for w, r in re.findall(r"COUNT \d (\d+) (\d+)", log)]
    need(all(min(x) > 0 for x in (cpu, dma, *rams)), "an interface saw no traffic, so its map was not tested")
    need([sum(x) for x in zip(cpu, dma)] == [sum(x) for x in zip(*rams)], "accesses were lost")
    return f"{sum(int(n) for n, _ in copies)} words in 5 copies right, no complaint; writes/reads: CPU {cpu}, DMA {dma}, RAMs {rams}"


def original():
    done = run("original")
    return f"{done}\n      {meant_or_can()}"


def gform():
    return run("gform")


def meant_or_can():
    """Uses the build of `original`."""
    _, log = sh(OUT / "narrow.sim", str(OUT / "original/Vtb"), "+narrow", "+verilator+error+limit+1000000")
    who = set(re.findall(r"mmap (\S+?)\.a_\w+: access at (\w+)", log))
    need("DONE" in log and who and all(w == "tb.promise" and 0x43000 <= int(a, 16) < 0x43100 for w, a in who), f"not as expected: {sorted(who)}")
    return f"a promise to read only RAM 0 is broken {len(who)} times by the copy within RAM 1, and only the promise complains"


def local_maps():
    seen = []
    for dma, (files, defines) in DMAS.items():
        ir = extract([*files, *SYSTEM], "system", defines)
        (OUT / f"{dma}.maps").write_text(ir.dump() + "\n")
        need(not ir.errors, f"{dma}: {ir.errors[:1]}")
        got = {l.net: ({(e.role, f"{e.inst}.{e.pins}") for e in l.ends},
                       sorted((m.form, m.through, *((r.kind, r.port, r.base, r.size) for r in m.regions)) for m in map(ir.maps.get, l.maps)))
               for l in ir.links.values()}
        want = {}
        for d, ch in (("wr", "aw"), ("rd", "ar")):
            for i, who in enumerate(("cpu", "dma")):
                can = [("ROUTE", p, base, 16) for p, base in RAM if d == "rd" or (who, p) not in NO_WRITE]
                want[f"system.s_axi_{ch}valid[{i}]"] = ({("initiator", f"system.{who}.m_axi"), ("target", f"system.xbar.s_axi[{i}]")},
                                                        [("route", "system.xbar", *can), ("watch", None, ("ANY", 0, 0, 32))])
                want[f"system.m_axi_{ch}valid[{i}]"] = ({("initiator", f"system.xbar.m_axi[{i}]"), ("target", f"system.ram[{i}].mem.s_axi")},
                                                        [("watch", None, ("MEM", 0, 0, 16))])
        need(got == want, f"{dma}: the maps differ from the expected ones, see {OUT / dma}.maps")
        seen.append(ir.dump())
    need(seen[0] == seen[1], "the maps depend on which DMA is inside")
    # Without the initiators' own maps, each of them is named.
    text = "mmap_watch #(1, MAP) wr_map (.clk, .rst, .acc(wr));\n    mmap_watch #(1, MAP) rd_map (.clk, .rst, .acc(rd));"
    files, _ = DMAS["original"]
    got = extract([*files, *SYSTEM], "system", edit={"system.sv": lambda t: t.replace(text, "", 1)}).errors
    need([g.split(":")[0] for g in got] == ["system.cpu.m_axi"] * 2 + ["system.dma.m_axi"] * 2 and all("meant to use" in g for g in got), f"errors: {got}")
    return f"8 links right, the same with either DMA, dumps in {OUT.relative_to(REPO)}/*.maps; an initiator without its own map is named"


def search():
    def maps(*rows):
        """net, who drives it, who listens, then maps: (form, bits, regions, nets behind the ports)"""
        ir = LocalMaps()
        for net, start, end, *here in rows:
            ir.links[net] = Link(net, "rd", [End(start, "", "m", "initiator", 32), End(end, "", "s", "target", here[-1][1])], [f"{net}.{i}" for i in range(len(here))])
            for i, (form, bits, regs, outs) in enumerate(here):
                ir.maps[f"{net}.{i}"] = LocalMap(f"{net}.{i}", form, [Region(*x) for x in regs], bits, net, outs)
        return ir
    x1 = ("a", "cpu", "x1", ("watch", 32, [("ANY", 0x10000, 16, 0)], []), ("route", 32, [("ROUTE", 0, 17, 0), ("ROUTE", 0x40000, 12, 1)], ["b", "r"]))
    x2 = ("b", "x1", "x2", ("route", 32, [("ROUTE", 0xc000, 14, 0), ("ROUTE", 0x10000, 13, 1)], ["r", "s"]))
    ram, small = (("r", "x", "ram", ("watch", 13, [("MEM", 0, 13, 0)], [])), ("s", "x2", "regs", ("watch", 12, [("REGS", 0x100, 8, 0)], [])))
    got = [(p.lo, p.hi, p.target, p.at if p.target else p.by, p.meant) for p in reaches(maps(x1, x2, ram, small))["cpu.m", "rd"]]
    want = [(0, 0xbfff, None, "b.0", False), (0xc000, 0xdfff, "ram.s", 0, False), (0xe000, 0xffff, "ram.s", 0, False),
            (0x10000, 0x100ff, None, "s.0", True), (0x10100, 0x101ff, "regs.s", 0x100, True), (0x10200, 0x10fff, None, "s.0", True),
            (0x11000, 0x110ff, None, "s.0", True), (0x11100, 0x111ff, "regs.s", 0x100, True), (0x11200, 0x11fff, None, "s.0", True),
            (0x12000, 0x1ffff, None, "b.0", True), (0x20000, 0x3ffff, None, "a.1", False), (0x40000, 0x40fff, "ram.s", 0, False),
            (0x41000, 0xffffffff, None, "a.1", False)]
    need(got == want, f"got {got}")
    # Unchanged, or moved: only the first is a slice, and hands the ANY behind it on to the initiator.
    for to in (None, 0x1000):
        ir = maps(("a", "cpu", "x", ("route", 32, [("ROUTE", 0, 32, 0, to)], ["b"])), ("b", "x", "ram", ("watch", 32, [("MEM", 0, 13, 0)], [])))
        first = next(iter(reaches(ir)["cpu.m", "rd"]))
        need((list(ir.passes()), first.hi, first.at) == ((["a"], 0x1fff, 0) if to is None else ([], 0xfff, 0x1000)), f"to {to}: {first}")
    try:
        loop = reaches(maps(x1, ("b", "x1", "x2", ("route", 32, [("ROUTE", 0, 16, 0)], ["b"])), ram))
    except ValueError as e:
        loop = str(e)
    need(loop == "a loop: a -> b -> b", f"a loop gives {loop}")
    return f"{len(want)} pieces right through two levels, with a repeating target; a loop is named"


def addresses(system):
    """Both sides of every edge in the computed map. And, not taken from it: both ends of the space and of each power of two, and some at random.
    Also each window's first word with one higher address bit changed: finds a decoder that ignores a bit."""
    pieces = [p for ps in system.values() for p in ps]
    edges = {x for p in pieces for x in (p.lo - 4, p.lo, p.hi - 3, p.hi + 1)}
    flipped = {p.lo ^ 1 << k for p in pieces if p.target for k in range(12, 32)}
    powers = {x for k in range(12, 33) for x in ((1 << k) - 4, 1 << k)}
    rng = random.Random(1)
    return sorted(x for x in {0, *edges, *flipped, *powers, *(rng.randrange(1 << 30) * 4 for _ in range(8)),
                              *(rng.randrange(1 << 17) * 4 for _ in range(24))} if 0 <= x < 1 << 32)


INITIATORS = ["system.cpu.m_axi", "system.dma.m_axi"]


MESSAGE = r"%(Error|Warning).*?mmap probe\.dut\.(\S+)\.(a_\w+): (.*)"


def probe(name, params=(), files=SYSTEM, below="", told="", truth=None, base=SYSTEM):
    """told: the one error extraction must give; what the map says is then computed all the same. truth: the parameters with which the original
    system does what this one really does, if not `params`. base: the files of the
    "original", if it is another system. below: where the crossbar and the RAMs are, if not in the top itself; names are given as if they were.
    The computed map, and from simulation [(initiator, direction, address, (target, address inside), what the maps said meanwhile)]."""
    ir = extract([*DMAS["original"][0], *files], "system", params=params)
    if told:
        need(ir.errors == [told], f"{name}: extraction says {ir.errors}")
        ir.errors.clear()
    system = reaches(ir)
    if below:
        higher = lambda s: s and s.replace(f"system.{below}", "system.")        # noqa: E731
        system = {k: [replace(p, target=higher(p.target), by=higher(p.by)) for p in v] for k, v in system.items()}
    right = system if files is base else reaches(extract([*DMAS["original"][0], *base], "system", params=params if truth is None else truth))
    (OUT / f"{name}.reach").write_text(dump(system) + "\n")
    need(set(system) == {(i, d) for i in INITIATORS for d in ("wr", "rd")}, f"initiators: {list(system)}")
    # The DMA copies: its other end is a word it can reach, by the map without planted faults. Were that one wrong, the probe would fail.
    other = {d: next(p.lo for p in right[INITIATORS[1], d] if p.target) + 0x840 for d in ("wr", "rd")}
    probes = [(i, d, a) for i in range(2) for d in ("wr", "rd") for a in sorted({*addresses(system), *addresses(right)})]
    need(not {a for _, _, a in probes} & set(other.values()), "a probe hits the other end of the copy")
    (OUT / f"{name}.probes").write_text("".join(f"{i} {int(d == 'wr')} {a:x} {other['rd' if d == 'wr' else 'wr']:x}\n" for i, d, a in probes))
    log = simulate(OUT / name, "probe", [*DMAS["original"][0], *files, str(HERE / "probe.sv")], *(f"-G{p}" for p in params),
                   run=[f"+probes={OUT / name}.probes"])
    results = []
    rams = {}                   # number -> (its port, accesses that arrived, [(address, new word)]), printed before that line too
    said = []                   # printed before the line of the probe it is about
    for line in log.splitlines():
        if "mmap " in line:
            m = re.search(MESSAGE, line)
            need(m, f"a message from elsewhere: {line}")
            said.append((m[1], f"system.{m[2].removeprefix(below)}", m[3], m[4]))
        if m := re.fullmatch(r"RAM (\d+) probe\.dut\.(\S+)\.spy seen (\d+) changed(.*)", line):
            rams[int(m[1])] = f"system.{m[2].removeprefix(below)}.s_axi", int(m[3]), [tuple(int(x, 16) for x in w.split("=")) for w in m[4].split()]
        if not line.startswith("PROBE"):
            continue
        f = re.fullmatch(r"PROBE (\d) (\d) (\w+) answers (\d+) resp (\d) data (\w+) status (\S+) (\S+)", line)
        who, d, a, resp, data = int(f[1]), "wr" if f[2] == "1" else "rd", int(f[3], 16), int(f[5]), int(f[6], 16)
        changed = [(ram, at, now) for ram, _, words in rams.values() for at, now in words]
        need(f[4] == "1", f"not one answer: {line}")
        if d == "wr":           # the DMA writes what it found at the other end, see `place` in probe.sv
            ram, at = look(right[INITIATORS[1], "rd"], other["rd"])
            value = 0xc0de0000 if who == 0 else 0xa5000000 | next(n for n, r in rams.items() if r[0] == ram) << 16 | at
            hits = [(ram, at) for ram, at, now in changed if now == value]
            need(len(hits) == len(changed), f"a wrong word was written: {line} {changed}")
        else:
            hits = [(rams[data >> 16 & 0xff][0], data & 0xffff)] if data >> 24 == 0xa5 else []
        if who == 1:            # 5 and 7: the DMA's codes for a refused read and a refused write
            need([f[7], f[8]] == ["0" if resp == 0 or d == "wr" else "5", "0" if resp == 0 or d == "rd" else "7"], f"the DMA reports something else: {line}")
            if d == "rd" and resp == 3:     # as it is, not as one would like it: zeros are written, and that half reports success
                need([now for *_, now in changed] == [0], f"after a refused read: {line} {changed}")
        arrived = [r[0] for r in rams.values() for _ in range(r[1])]
        if resp == 3:
            need(not hits and not arrived, f"refused, but something arrived: {line} {arrived}")
            results.append((INITIATORS[who], d, a, (None, None), said))
        else:
            need(resp == 0 and len(hits) == 1 and arrived == [hits[0][0]], f"no clear result: {line} {hits} {arrived}")
            results.append((INITIATORS[who], d, a, hits[0], said))
        said = []
    need([(i, d, a) for i, d, a, *_ in results] == [(INITIATORS[i], d, a) for i, d, a in probes], "probes are missing")
    return system, results


def wrong(system, results):
    return [(i, d, a) for i, d, a, got, _ in results if look(system[i, d], a) != got]


def compare(name, params=(), **where):
    system, results = probe(name, params, **where)
    for i, d, a, (target, _), said in results:      # a decode error is reported by the map that the computed one names, with the address it has there, and nothing else is
        p = next(p for p in system[i, d] if p.lo <= a <= p.hi)
        want = [] if target else [("Warning", p.by, "a_hole", f"access at {p.at + a - p.lo:016x}")]
        need(len(said) == len(want) and all(s[:3] == w[:3] and s[3].startswith(w[3]) for s, w in zip(said, want)), f"{i} {d} {a:#x}: {said}")
    bad = wrong(system, results)
    need(not bad, f"{len(bad)} accesses end elsewhere than computed, first: {bad[0][0]} {bad[0][1]} {bad[0][2]:#x}" if bad else "")
    tried = {(i, d, a) for i, d, a, *_ in results}
    windows = [(k, p) for k, ps in system.items() for p in ps]
    need(all((*k, x) in tried for k, p in windows for x in (p.lo, p.hi - 3)), "an edge was not tried")
    hit = sum(got[0] is not None for *_, got, _ in results)
    return system, results, f"{hit} accesses end where computed, {len(results) - hit} are refused where computed, and reported as decode errors; " \
        f"{sum(p.target is not None for _, p in windows)} windows and {sum(p.target is None for _, p in windows)} holes, both ends of each tried"


def reach():
    system, results, text = compare("reach", [])
    # The comparison can fail: the same results against the map of a system whose second window is half as long.
    other = reaches(extract([*DMAS["original"][0], *SYSTEM], "system", params=["M_ADDR_WIDTH=64'h0000000f_00000010"]))
    bad = wrong(other, results)
    need(bad and all(0x48000 <= a < 0x50000 for *_, a in bad), f"a wrong map is not told from the right one: {bad}")
    return f"{text}\n      against a map with half the window of RAM 1: {len(bad)} accesses differ, all in the missing half"


def packed():
    system, _, text = compare("packed", ["M_REGIONS=2", "M_BASE_ADDR=128'h0", "M_ADDR_WIDTH=128'h0000000c_00000010_00000000_0000000d"])
    twice = [p for p in system[INITIATORS[0], "wr"] if p.target == "system.ram[1].mem.s_axi" and p.at == 0]
    need(len(twice) == 2, "RAM 1 should be there twice")
    return text + f"; RAM 1 starts at {' and at '.join(f'{p.lo:#x}' for p in twice)}"


def planted(name, *edits):
    """The files of the system, with a copy of system.sv in which each `old` is replaced by `new`."""
    text = (HERE / "system.sv").read_text()
    for old, new in edits:
        need(text.count(old) == 1, f"{name}: {old!r} is there {text.count(old)} times")
        text = text.replace(old, new)
    (OUT / f"{name}.sv").write_text(text)
    return [*SYSTEM[:-1], str(OUT / f"{name}.sv")]


XBAR_MAP = """  mmap_axi_crossbar #(.S_COUNT(2), .M_COUNT(2), .S_ID_WIDTH(8), .M_REGIONS(M_REGIONS), .M_BASE_ADDR(M_BASE_ADDR), .M_ADDR_WIDTH(M_ADDR_WIDTH),
      .M_CONNECT_READ(M_CONNECT_READ), .M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar_map (.*);"""
# The pins of the crossbar's target side, the two ports swapped.
SWAPPED = ", ".join(f".m_axi_{ch}{s}({{m_axi_{ch}{s}[0 +: {n}], m_axi_{ch}{s}[{n} +: {n}]}})" for ch in ("aw", "ar")
                    for s, n in dict(valid=1, ready=1, id=9, addr=32, len=8, size=3, burst=2).items())
RAM_MAP = (HERE / "system.sv").read_text().split("'{'{MEM, 64'h0, 7'd16, 8'd0}};\n")[1].split("\n  end\nendmodule")[0]


def static(name, old, new, *want):
    """Extraction gives these errors, (instance, text), and no others."""
    got = sorted(extract([*DMAS["original"][0], *planted(name, (old, new))], "system").errors)
    need(len(got) == len(want) and all(g.startswith(f"{w}: ") and text in g for g, (w, text) in zip(got, sorted(want))), f"{name}: {got}")
    return f"\n    {name}: extraction: {got[0]}" + (f" (and {len(got) - 1} more)" if got[1:] else "")


def simulated(name, edit, differ, label, told="", truth=None):
    """What simulation tells, whether or not extraction has `told` already: exactly the accesses in `differ` end elsewhere than computed, and each of them sets off
    the assertion `label` (or `label(address)`) of the map of its own port and direction."""
    system, results = probe(name, files=planted(name, edit), told=told, truth=truth)
    want = label if callable(label) else lambda a: label
    bad = wrong(system, results)
    need(bad and bad == [(i, d, a) for i, d, a, *_ in results if differ(i, d, a)], f"{name}: these end elsewhere: {[(i, d, hex(a)) for i, d, a in bad]}")
    first = None
    for i, d, a, _, said in results:
        port = f"system.xbar_map.s_port[{INITIATORS.index(i)}]."
        errors = [s for s in said if s[0] == "Error"]
        mine = [s for s in errors if s[1].startswith(port + d)]
        need(bool(mine) == ((i, d, a) in bad) and (not mine or want(a) in {s[2] for s in mine}), f"{name}: {i} {d} {a:#x}: {errors}")
        # A copy has another half, to a RAM. The map can be wrong about that too.
        need(all(s in mine or i == INITIATORS[1] and s[1].startswith(port) for s in errors), f"{name}: named wrongly: {errors}")
        first = first or next((s for s in mine if s[2] == want(a)), None)
    return f"\n    {name}: extraction: {told or 'silent'}\n      simulation: {len(bad)} of {len(results)} accesses end elsewhere than computed, each reported, first by\n" \
        f"      {first[1]}.{first[2]}: {first[3]}"


# The crossbar itself is never touched below: only what is said about it.
def wrong_window():
    width = ".M_ADDR_WIDTH(M_ADDR_WIDTH)"
    said = "system.xbar_map: M_ADDR_WIDTH is {}, but 0x1000000010 in system.xbar"
    return simulated("window_too_small", (XBAR_MAP, XBAR_MAP.replace(width, ".M_ADDR_WIDTH({32'd15, 32'd16})")),
                     lambda i, d, a: 0x48000 <= a < 0x50000, "a_port", said.format("0xf00000010")) \
        + simulated("window_too_big", (XBAR_MAP, XBAR_MAP.replace(width, ".M_ADDR_WIDTH({32'd17, 32'd16})")),
                    lambda i, d, a: 0x50000 <= a < 0x60000, "a_left", said.format("0x1100000010"))


def wrong_port():
    system = reaches(extract([*DMAS["original"][0], *SYSTEM], "system"))
    out = simulated("ports_swapped", (XBAR_MAP, XBAR_MAP.replace("(.*)", f"(.*, {SWAPPED})")), lambda i, d, a: look(system[i, d], a)[0], "a_port")
    out += static("index_forgotten", RAM_MAP, re.sub(r"\[m\b", "[1", RAM_MAP),
                  *(("system.ram[0].mem.s_axi", f"no map and no mmap_none for {d}") for d in ("writes", "reads")))
    # Not a success: each RAM's map watches the other RAM. Both say the same, so nobody can tell, and what is computed is still right.
    ir = extract([*DMAS["original"][0], *planted("twins_swapped", (RAM_MAP, re.sub(r"\[m\b", "[(1-m)", RAM_MAP)))], "system")
    twins = reaches(ir)
    need(not ir.errors and twins != system and {k: [replace(p, by="") for p in v if p.target] for k, v in twins.items()} ==
         {k: [replace(p, by="") for p in v if p.target] for k, v in system.items()}, "swapped twins are not as silent as they were")
    return out + "\n    twins_swapped: NOT caught: the maps of two equal RAMs, exchanged; the computed map stays right"


def deleted_map():
    rd_map = RAM_MAP.splitlines()[-1]
    return static("ram_map_deleted", RAM_MAP, RAM_MAP.replace(rd_map, f"    if (m == 0) begin {rd_map.strip()} end"),
                  ("system.ram[1].mem.s_axi", "no map and no mmap_none for reads")) \
        + static("xbar_map_deleted", XBAR_MAP, "", *((f"system.xbar.{side}[{i}]", text.format(d)) for i in range(2) for d in ("reads", "writes") for side, text in (
            ("s_axi", "no map and no mmap_none for {}"), ("m_axi", "nothing says which addresses its {} are meant to use"))))


USES = (HERE / "system.sv").read_text().split("begin : uses\n")[1].split("\n  end\n")[0]
# An edit: the initiators promise to use the two RAMs only, by their addresses.
PROMISE = USES, USES.replace("[0:0] MAP = '{'{ANY, 64'h0, 7'd32, 8'd0}}", "[1:0] MAP = '{'{ANY, 64'h4_0000, 7'd16, 8'd0}, '{ANY, 64'h1_0000, 7'd16, 8'd0}}") \
    .replace("mmap_watch #(1,", "mmap_watch #(2,")


def decode_error():
    """Both initiators keep to the RAMs. Nothing is wrong with a map, but the DMA has no way to write to RAM 0."""
    files = planted("decode_error", PROMISE)
    system, results = probe("decode_error", files=files)
    ends = dead_ends(system)
    need(ends == ["system.dma.m_axi is meant to write 0x00010000..0x0001ffff -> nothing: not in system.xbar_map.s_port[1].wr"], f"dead ends: {ends}")
    n = [0, 0]
    for i, d, a, (target, _), said in results:
        k = INITIATORS.index(i)
        want = [] if target else [("Warning", f"system.xbar_map.s_port[{k}].{d}", "a_hole")]
        want += [] if a >> 16 in (1, 4) else [("Error", f"system.uses[{k}].{d}_map", "a_mapped")]
        need(sorted(s[:3] for s in said) == sorted(want) and all(s[3].startswith(f"access at {a:016x} ") for s in said), f"{i} {d} {a:#x}: {said}")
        n = [n[0] + (not target), n[1] + (a >> 16 not in (1, 4))]
    return f"\n    before simulation: {ends[0]}\n    in simulation: all {n[0]} decode errors are reported with port and address (warning a_hole), " \
        f"{n[1]} of them also as a broken promise of the initiator (a_mapped)"


if __name__ == "__main__":
    sys.exit(harness.main(OUT, [original, gform, local_maps, search, reach, packed, wrong_window, wrong_port, deleted_map, decode_error], sys.argv[1:]))
