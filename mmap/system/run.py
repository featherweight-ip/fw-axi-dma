"""The CPU, DMA and crossbar system.   python mmap/system/run.py [check ...]   (needs the pinned verilator on PATH)

- original, gform: data goes CPU -> RAM 0 -> DMA -> RAM 1 -> CPU and no map complains; with verilog-axi's DMA and with this repo's G-form
  `original` also runs meant_or_can: a promise about what the DMA uses is held apart from what the crossbar lets it reach
- local_maps: extract.py finds both facts on the links of both initiators, whichever DMA is inside"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import harness  # noqa: E402
from extract import extract  # noqa: E402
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


if __name__ == "__main__":
    sys.exit(harness.main(OUT, [original, gform, local_maps], sys.argv[1:]))
