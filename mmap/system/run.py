"""The CPU, DMA and crossbar system.   python mmap/system/run.py [check ...]   (needs the pinned verilator on PATH)

- original, gform: data goes CPU -> RAM 0 -> DMA -> RAM 1 -> CPU and no map complains; with verilog-axi's DMA and with this repo's G-form
  `original` also runs meant_or_can: a promise about what the DMA uses is held apart from what the crossbar lets it reach
- local_maps: extract.py finds both facts on the links of both initiators, whichever DMA is inside
- search: reach.py on maps made by hand, for what this system does not have: two levels, a repeating target, a loop
- reach, packed: what reach.py computes from those facts for each initiator, against where single accesses really end up, at window edges,
  in holes and elsewhere; with the windows of the system, and with several windows per RAM that the crossbar places itself"""
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import harness  # noqa: E402
from extract import End, Link, LocalMap, LocalMaps, Region, extract  # noqa: E402
from reach import dump, look, reach as reaches  # noqa: E402
from harness import LIB, REPO, RTL, VENDOR, need, sh, simulate  # noqa: E402

OUT = REPO / "rundir/mmap/system"
MODEL = REPO / "model"
SYSTEM = [*LIB, *VENDOR, str(RTL / "axi_dma.v"), str(HERE / "cpu_driver.sv"), str(HERE / "system.sv")]
G_FORM = [str(MODEL / f) for f in """rv_if.sv rd_eng_top_types_pkg.sv gform/rd_addr.sv gform/rd_cmd_chan.sv gform/rd_data.sv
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


def probe(name, params):
    """[(initiator, direction, address, (target, address inside), the line about it)] from simulation, and the computed map."""
    ir = extract([*DMAS["original"][0], *SYSTEM], "system", params=params)
    system = reaches(ir)
    (OUT / f"{name}.reach").write_text(dump(system) + "\n")
    need(set(system) == {(i, d) for i in INITIATORS for d in ("wr", "rd")}, f"initiators: {list(system)}")
    # The DMA copies: its other end is a word it can reach. Were the map wrong about that one, the probe would fail.
    other = {d: next(p.lo for p in system[INITIATORS[1], d] if p.target) + 0x840 for d in ("wr", "rd")}
    probes = [(i, d, a) for i in range(2) for d in ("wr", "rd") for a in addresses(system)]
    need(not {a for _, _, a in probes} & set(other.values()), "a probe hits the other end of the copy")
    (OUT / f"{name}.probes").write_text("".join(f"{i} {int(d == 'wr')} {a:x} {other['rd' if d == 'wr' else 'wr']:x}\n" for i, d, a in probes))
    log = simulate(OUT / name, "probe", [*DMAS["original"][0], *SYSTEM, str(HERE / "probe.sv")], *(f"-G{p}" for p in params),
                   run=[f"+probes={OUT / name}.probes"])
    need("%Error" not in log, f"a map complains: {re.findall('.*%Error.*', log)[:1]}")
    ram, at = look(system[INITIATORS[1], "rd"], other["rd"])
    source = 0xa5000000 | int(ram[len("system.ram[")]) << 16 | at        # what the DMA should find there, see `place` in probe.sv
    results = []
    for line in re.findall("PROBE .*", log):
        f = re.fullmatch(r"PROBE (\d) (\d) (\w+) answers (\d+) resp (\d) data (\w+) seen (\d+) (\d+) status (\S+) (\S+) changed(.*)", line)
        who, d, resp, seen = int(f[1]), "wr" if f[2] == "1" else "rd", int(f[5]), [int(f[7]), int(f[8])]
        need(f[4] == "1", f"not one answer: {line}")
        value = 0xc0de0000 if who == 0 else source
        if d == "wr":
            hits = [(int(r), int(a, 16)) for r, a, v in re.findall(r"(\d):(\w+)=(\w+)", f[11]) if int(v, 16) == value]
            need(len(hits) == len(f[11].split()), f"a wrong word was written: {line}")
        else:
            hits = [(int(f[6][3]), int(f[6][4:], 16))] if f[6].startswith("a50") else []
        if who == 1:            # 5 and 7: the DMA's codes for a refused read and a refused write
            need([f[9], f[10]] == ["0" if resp == 0 or d == "wr" else "5", "0" if resp == 0 or d == "rd" else "7"], f"the DMA reports something else: {line}")
            if d == "rd" and resp == 3:     # as it is, not as one would like it: zeros are written, and that half reports success
                need(re.fullmatch(r" \d:\w+=00000000", f[11]), f"after a refused read: {line}")
        if resp == 3:
            need(not hits and seen == [0, 0], f"refused, but something arrived: {line}")
            results.append((INITIATORS[who], d, int(f[3], 16), (None, None), line))
        else:
            need(resp == 0 and len(hits) == 1 and seen == [int(hits[0][0] == m) for m in range(2)], f"no clear result: {line}")
            results.append((INITIATORS[who], d, int(f[3], 16), (f"system.ram[{hits[0][0]}].mem.s_axi", hits[0][1]), line))
    need([(i, d, a) for i, d, a, *_ in results] == [(INITIATORS[i], d, a) for i, d, a in probes], "probes are missing")
    return system, results


def wrong(system, results):
    return [(i, d, a) for i, d, a, got, _ in results if look(system[i, d], a) != got]


def compare(name, params):
    system, results = probe(name, params)
    bad = wrong(system, results)
    need(not bad, f"{len(bad)} accesses end elsewhere than computed, first: {bad[0][0]} {bad[0][1]} {bad[0][2]:#x}" if bad else "")
    tried = {(i, d, a) for i, d, a, *_ in results}
    windows = [(k, p) for k, ps in system.items() for p in ps]
    need(all((*k, x) in tried for k, p in windows for x in (p.lo, p.hi - 3)), "an edge was not tried")
    hit = sum(got[0] is not None for *_, got, _ in results)
    return system, results, f"{hit} accesses end where computed, {len(results) - hit} are refused where computed; " \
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


if __name__ == "__main__":
    sys.exit(harness.main(OUT, [original, gform, local_maps, search, reach, packed], sys.argv[1:]))
