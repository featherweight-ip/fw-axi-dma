"""The register block of the DMA, whose map is its decoder.   python mmap/regs/run.py [check ...]   (needs the pinned verilator on PATH)

- block: software's view of the registers as extract.py reads it from the design, against the answer to one write and one read of
  every word; and what each register does (tb_block.sv)
- moved: one register is moved by editing the map and nothing else; decoder and extracted map follow together
- untied: a decoder that is not fed from the port's address does not count as the port's map, and the port is named
- lifts: the front end takes the block's behaviour, `dma_regs_core`, as guarded actions
- system: the CPU starts the DMA through its registers and gets the interrupt (tb_system.sv), and no map complains except about a burst to the
  registers; what each initiator reaches, computed from the design, ends in the registers for the CPU and never for the DMA
- synthesis: yosys takes the block without a warning or a latch"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import harness  # noqa: E402
from extract import extract  # noqa: E402
from harness import LIB, REPO, RTL, VENDOR, need, sh, simulate  # noqa: E402
from reach import dump, look, reach  # noqa: E402

OUT = REPO / "rundir/mmap/regs"
BLOCK = [str(REPO / "model/rv_if.sv"), *LIB[:2], str(HERE / "dma_regs.sv")]
# Written down a second time, so that the check does not compare the map with itself. START cannot be read.
READS = {0x00, 0x04, 0x08, 0x10, 0x14}
WRITES = READS | {0x0c}
SYSTEM = [*LIB, *BLOCK[:1], *VENDOR, *(str(RTL / f"{m}.v") for m in """axi_axil_adapter axi_axil_adapter_rd axi_axil_adapter_wr
    axi_dma axi_dma_rd axi_dma_wr""".split()), BLOCK[-1], str(REPO / "mmap/system/cpu_driver.sv"), str(HERE / "regs_system.sv")]
STATUS = "'{REGS, 64'h10, 7'd2, STATUS}"


def every_word(name, files, want, *run):
    """Holds the extracted map and the simulated answers against `want`, {"w"/"r": addresses}, and so against each other."""
    ir = extract(files, "dma_regs")
    (OUT / f"{name}.maps").write_text(ir.dump() + "\n")
    need(not ir.errors, f"{name}: {ir.errors[:1]}")
    maps = {d[0]: pieces for (_, d), pieces in reach(ir).items()}
    need({d: {a for a in range(4096) if look(maps[d], a)[0] is not None} for d in "wr"} ==
         {d: {a + i for a in want[d] for i in range(4)} for d in "wr"}, f"{name}: the extracted map is wrong, see {OUT / name}.maps")
    log = simulate(OUT / name, "tb_block", [*files, str(HERE / "tb_block.sv")], run=run)
    bad = re.findall("BAD.*|.*%Error.*", log)
    need(not bad, f"{name}: {bad[:3]}")
    acc = re.findall(r"ACC (\w) (\w+) (\d)", log)
    need(len(acc) == 2048, f"{name}: {len(acc)} answers")
    wrong = [x for x in acc if (x[2] == "0") != (int(x[1], 16) in want[x[0]]) or x[2] not in "02"]
    need(not wrong, f"{name}: answers differ from the map: {wrong[:3]}")
    return log


def block():
    log = every_word("block", BLOCK, dict(w=WRITES, r=READS), "+behaviour")
    need("BEHAVED" in log, "the behaviour was not tested")
    return "6 registers to write, 5 to read: the extracted map and the answers at all 1024 words agree; the registers do what they should"


def edited(name, old, new):
    text = (HERE / "dma_regs.sv").read_text()
    need(text.count(old) == 1, f"{name}: the text to change is not there once")
    file = OUT / f"{name}_dma_regs.sv"
    file.write_text(text.replace(old, new))
    return [*BLOCK[:-1], str(file)]


def moved():
    want = dict(w=WRITES - {0x10} | {0x40}, r=READS - {0x10} | {0x40})
    every_word("moved", edited("moved", STATUS, STATUS.replace("h10", "h40")), want)
    return "STATUS moved to 0x40 in the map alone: answers and extracted map both follow"


def untied():
    old = ".addr(64'(s_axil_awaddr))"
    late = edited("untied", old, ".addr(64'(late))")
    file = Path(late[-1])
    file.write_text(file.read_text().replace("  sel_t aw_sel, ar_sel;", "  sel_t aw_sel, ar_sel;\n  logic [11:0] late;\n"
                                             "  always_ff @(posedge clk) late <= s_axil_awaddr;"))
    ir = extract(late, "dma_regs")
    need(len(ir.errors) == 1 and ir.errors[0].startswith("dma_regs.s_axil: no map and no mmap_none for writes"), f"errors: {ir.errors}")
    need(ir.maps["dma_regs.wr_map"].link is None and ir.maps["dma_regs.rd_map"].link, "the wrong decoder is tied")
    ir = extract(edited("crossed", old, old.replace("aw", "ar")), "dma_regs")
    need(ir.errors and "for writes" in ir.errors[0], f"errors: {ir.errors}")
    return "a decoder behind a flop, or on the other channel's address, is not taken for the port's map, and the port is named"


def lifts():
    import pyslang
    from fw.hdl.fe.sv.pform import _simple_type
    from zuspec.fe.sv.module_mapper import ModuleMapper
    c = pyslang.ast.Compilation()
    for f in BLOCK:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(Path(f).read_text(), Path(f).name))
    top = next(i for i in c.getRoot().topInstances if i.name == "dma_regs")
    mapper = ModuleMapper(_simple_type)
    ir = mapper.map(next(m for m in top.body if m.name == "core"))
    need(ir is not None, f"{[e.message for e in mapper.reporter.errors][:3]}")
    names = [s.pragmas["fw_action"] for s in ir.proc_blocks[0].body if "fw_action" in getattr(s, "pragmas", {})]
    need(names == ["write", "read", "finish"], f"actions: {names}")
    return f"actions {', '.join(names)}; {len(ir.api_endpoints)} channels"


def system():
    ir = extract(SYSTEM, "regs_system")
    (OUT / "system.maps").write_text(ir.dump() + "\n")
    need(not ir.errors, f"{ir.errors[:1]}")
    reached = reach(ir)
    (OUT / "system.reach").write_text(dump(reached) + "\n")
    want = {}                                               # initiator, direction -> {first address: (length, where)}
    for d, regs, dma_rams in (("wr", WRITES, [1]), ("rd", READS, [0, 1])):
        rams = [(0x10000, (0x10000, "regs_system.ram[0].mem.s_axi", 0)), (0x40000, (0x10000, "regs_system.ram[1].mem.s_axi", 0))]
        want["regs_system.cpu.m_axi", d] = dict(rams) | {0x40000000 + a: (4, "regs_system.regs.s_axil", a) for a in regs}
        want["regs_system.dma.m_axi", d] = dict(rams[i] for i in dma_rams)
    got = {who: {p.lo: (p.hi - p.lo + 1, p.target, p.at) for p in pieces if p.target} for who, pieces in reached.items()}
    need(got == want, f"computed reach is wrong, see {OUT}/system.reach")

    log = simulate(OUT / "system", "tb_system", [*SYSTEM, str(HERE / "tb_system.sv")])
    bad = re.findall("BAD.*|.*%Error.*|.*%Warning.*", log)
    need(not bad, f"{bad[:3]}")
    need(re.findall(r"COPY (\d+)", log) == ["16", "1", "200"], "a copy is missing")
    port, block = re.findall(r"COUNT (\d+) (\d+)", log)
    need(port == block and min(map(int, port)) > 0, f"accesses at the port {port}, at the registers {block}")
    _, log = sh(OUT / "burst.sim", str(OUT / "system/Vtb_system"), "+burst", "+verilator+error+limit+1000000")
    before, after = log.split("BURST\n")
    who = set(re.findall(r"mmap (\S+?): ", after))
    need("mmap" not in before and who and all(".adapter_map.rd" in w for w in who), f"a burst to the registers: complaints from {who}")
    return (f"3 copies started by registers and ended by an interrupt, {port[0]} writes and {port[1]} reads of registers, no complaint; "
            f"the CPU reaches all registers, the DMA none; a burst to them is reported by {', '.join(sorted(who))}")


def synthesis():
    rc, log = sh(OUT / "synthesis", "yosys", "-p", f"read_slang -DRV_IF_NO_ASSERT --top dma_regs {' '.join(BLOCK)}; synth -flatten; stat")
    need(rc == 0, f"yosys fails, see {OUT}/synthesis.log")
    ours = re.findall("^Warning.*", log, re.M)              # ABC has warnings of its own, about its method
    need("0 errors, 0 warnings" in log and not ours and "reported 0 problems" in log, f"warnings, see {OUT}/synthesis.log: {ours[:2]}")
    final = log[log.rindex("=== dma_regs"):]
    need("LATCH" not in final, "a latch")
    flops = sum(int(n) for n in re.findall(r"(\d+)\s+(?:[\d.]+\s+)?\$_\w*DFF\w*_", final))
    need(flops > 0, "no flip-flops")
    return f"{flops} flip-flops, no latch, no warning"


if __name__ == "__main__":
    sys.exit(harness.main(OUT, [block, moved, untied, lifts, system, synthesis], sys.argv[1:]))
