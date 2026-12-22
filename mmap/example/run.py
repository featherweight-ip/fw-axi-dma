"""Does the map library do what it says?   python mmap/example/run.py [check ...]   (needs the pinned yosys and verilator on PATH)

- the decoder: right at all 65536 addresses; overlapping and misaligned regions do not elaborate (Verilator and yosys)
- the crossbar's map: silent when right (two configurations), every access answered as the windows say
- wrong maps beside the same crossbar: each one is caught, the right one is not
- the passive modules add no cells: yosys counts with and without them are equal
- extract.py reads the same windows from the design as the simulation is held to, and names what is wrong with an incomplete design"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
OUT = REPO / "rundir/mmap/example"
sys.path.insert(0, str(HERE.parent))
from extract import extract  # noqa: E402

LIB = [str(REPO / "mmap/lib" / f) for f in ("mmap_pkg.sv", "mmap_lib.sv", "mmap_axi.sv")]
VENDOR = [str(REPO / "packages/verilog-axi/rtl" / f"{m}.v") for m in """axi_crossbar axi_crossbar_wr axi_crossbar_rd
    axi_crossbar_addr axi_register_wr axi_register_rd arbiter priority_encoder axi_ram""".split()]
DESIGN = [*LIB, *VENDOR, str(HERE / "example.sv")]
TB = str(HERE / "tb.sv")
# The two configurations in tb.sv: (port, base, size) of each window. Simulation and extraction are both compared with these.
EXPLICIT = [(0, 0x10000, 16), (1, 0x40000, 16)]
DEFAULT = [(0, 0, 13), (1, 0x10000, 16), (1, 0x20000, 12)]
NO_WRITE = {(1, 1)}                     # initiator port 1 has no write path to RAM 1
# The assertion each wrong map must set off; others may fire as well.
WRONG = dict(wrong_base="a_port", wrong_port="a_port", too_small="a_port", too_big="a_left", wrong_connect="a_left", split="a_whole",
             moved="a_same", small_ram="a_mapped", none="a_none")


def sh(name, *cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    (OUT / f"{name}.log").write_text(r.stdout + r.stderr)
    return r.returncode, r.stdout + r.stderr


def need(ok, text):
    if not ok:
        raise RuntimeError(text)


def simulate(name, top, files, *flags):
    rc, log = sh(name + ".build", "verilator", "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "-Wno-TIMESCALEMOD", *flags, "--top", top,
                 "--Mdir", str(OUT / name), *files)
    need(rc == 0, f"{name} does not build, see {OUT / name}.build.log")
    ours = [x for x in log.splitlines() if x.startswith("%Warning") and "/mmap/" in x]
    need(not ours, f"{name}: {len(ours)} warnings in our files, first: {ours[:1]}")
    _, log = sh(name + ".sim", str(OUT / name / f"V{top}"), "+verilator+error+limit+1000000")
    need("DONE" in log, f"{name} does not finish")
    return log


def answers(log, windows, no_write):
    """Every access is answered OKAY (0) inside a window its port is connected to, else DECERR (3)."""
    acc = re.findall(r"ACC (\d) (\w) (\w+) (\d)", log)
    for s, d, a, resp in acc:
        port = next((p for p, base, size in windows if int(a, 16) >> size == base >> size), None)
        want = 3 if port is None or (d == "w" and (int(s), port) in no_write) else 0
        need(int(resp) == want, f"port {s} {d} {a}: answer {resp}, expected {want}")
    need(len({x[3] for x in acc}) == 2, "both answers must occur")
    return len(acc)


def decoder():
    f = [LIB[0], LIB[1], str(HERE / "decode.sv")]
    log = simulate("decode", "decode_tb", f)
    need("BAD" not in log, "the decoder is wrong")
    for bad, text in (("OVERLAP", "overlap"), ("MISALIGNED", "not a multiple")):
        for tool, cmd in (("verilator", ["verilator", "--lint-only", f"+define+{bad}", "--top", "decode", *f]),
                          ("yosys", ["yosys", "-p", f"read_slang -D{bad} --top decode {' '.join(f)}"])):
            rc, log = sh(f"{bad}.{tool}", *cmd)
            need(rc != 0 and text in log, f"{tool} accepts a map with {bad}")
    return "65536 addresses right; overlapping and misaligned regions refused by both tools"


def explicit_windows():
    log = simulate("explicit", "tb", [*DESIGN, TB])
    need("%Error" not in log, "a right map complains")
    return f"{answers(log, EXPLICIT, NO_WRITE)} accesses, no complaint; " + after_error()


def after_error():
    """A fact about the crossbar, not about the maps: systems built on it must not make a decode error from idle."""
    _, log = sh("after_error.sim", str(OUT / "explicit/Vtb"), "+after_error")
    n = re.findall(r"ACC 0 r (\w+) (\d)", log)
    need("TIMEOUT" in log and n == [("00010000", "0"), ("00000000", "3")], f"the crossbar no longer hangs after an error: {n}")
    return "crossbar hangs after a decode error (known)"


def default_windows():
    log = simulate("default", "tb", [*DESIGN, TB], "+define+REGIONS2")
    need("%Error" not in log, "a right map complains")
    return f"{answers(log, DEFAULT, NO_WRITE)} accesses, no complaint"


def wrong_maps():
    log = simulate("wrong", "tb", [*DESIGN, TB], "+define+WRONG")
    out = []
    for name, label in WRONG.items():
        first = re.search(rf"mmap \S*\.{name}\.(\S*{label}): (.*)", log)
        need(first, f"{name} is not caught by {label}")
        out.append(f"\n    {name:14} {first[1]}: {first[2]}")
    for name in ("right", "xbar_map"):
        need(f".{name}." not in log, f"{name} complains")
    return "each is caught by the assertion meant for it:" + "".join(out)


def cells():
    n = []
    for maps in (0, 1):
        rc, log = sh(f"cells{maps}", "yosys", "-p", f"read_slang --keep-hierarchy --ignore-initial -G MAPS={maps} --top example {' '.join(DESIGN)}; ls; "
                     "synth -flatten -run begin:fine; opt_clean -purge; stat")      # stops before the RAMs become flip-flops
        need(rc == 0, f"yosys fails, see {OUT}/cells{maps}.log")
        n.append(re.findall(r"^\s+(\d+)\s.*?(\$\w+|cells)\s*$", log[log.rindex("Printing statistics"):], re.M))
        need(("mmap_route" in log) == bool(maps), "the map modules are not where they should be")
    need(n[0] and n[0] == n[1], f"not equal: {n}")
    return f"equal for every cell type, {dict((t, c) for c, t in n[0])['cells']} cells"


def local_maps():
    """Everything in the extracted maps, both configurations: links, who is on them, regions."""
    for name, windows, top, defines, dut in (("explicit", EXPLICIT, "example", [], "example"), ("default", DEFAULT, "tb", ["REGIONS2"], "tb.dut")):
        ir = extract([*DESIGN, *([TB] if top == "tb" else [])], top, defines)
        (OUT / f"{name}.maps").write_text(ir.dump() + "\n")
        need(not ir.errors, f"{name}: {ir.errors[:1]}")
        got = {l.net: (l.dir, sorted((e.role, f"{e.inst}.{e.pins}", e.bits) for e in l.ends if not e.outside),
                       [(m.form, m.bits, m.through, m.outs, sorted((r.kind, r.port, r.base, r.size) for r in m.regions)) for m in map(ir.maps.get, l.maps)])
               for l in ir.links.values()}
        want = {}
        for d, ch in (("wr", "aw"), ("rd", "ar")):
            for i in range(2):
                reach = [w for w in windows if d == "rd" or (i, w[0]) not in NO_WRITE]
                want[f"{top}.s_axi_{ch}valid[{i}]"] = (d, [("target", f"{dut}.xbar.s_axi[{i}]", 32)], [
                    ("route", 32, f"{dut}.xbar", [f"{dut}.m_axi_{ch}valid[{m}]" for m in range(2)], sorted(("ROUTE", *w) for w in reach))])
                want[f"{dut}.m_axi_{ch}valid[{i}]"] = (d, [("initiator", f"{dut}.xbar.m_axi[{i}]", 32), ("target", f"{dut}.ram[{i}].mem.s_axi", 16)], [
                    ("watch", 16, None, [], [("MEM", 0, 0, 16)])])
        need(got == want, f"{name}: the maps differ from the expected ones, see {OUT / name}.maps")
    ir = extract([LIB[0], LIB[1], str(HERE / "decode.sv")], "decode")
    m = ir.maps["decode.map"]
    need((m.form, m.addr, [(r.kind, r.port, r.base, r.size) for r in m.regions], ir.errors) ==
         ("decode", "decode.addr[15:0]", [("MEM", 2, 0, 12), ("REGS", 1, 0x1010, 4), ("MEM", 3, 0x8000, 15)], []), "the decoder's map")
    return f"8 links and their maps right in both configurations, dumps in {OUT.relative_to(REPO)}/*.maps; a decoder's map right"


RD_MAP = "mmap_watch #(1, MAP) rd_map (.clk, .rst, .acc(rd));"
XBAR_MAP = ".M_CONNECT_WRITE(M_CONNECT_WRITE)) xbar_map (.*);"
AWADDR = ".awaddr(m_axi_awaddr[m*32 +: 16])"
BOTH = ["example.ram[0]", "example.ram[1]"]
# An edit of example.sv, and for each error it must give, in order: how it starts and a part of it. No other error is allowed.
EDITS = dict(
    no_maps=("bit MAPS = 1", "bit MAPS = 0", [(f"example.xbar.s_axi[{i}]:", f"no map and no mmap_none for {d}") for d in ("writes", "reads") for i in (0, 1)]
             + [(f"{r}.mem.s_axi:", f"no map and no mmap_none for {d}") for d in ("writes", "reads") for r in BOTH]),
    one_deleted=(RD_MAP, "if (m == 0) begin " + RD_MAP + " end", [("example.ram[1].mem.s_axi:", "no map and no mmap_none for reads")]),
    only_any=(RD_MAP, "localparam region_t [0:0] FREE = '{'{ANY, 64'h0, 7'd16, 8'd0}}; " + RD_MAP.replace("MAP)", "FREE)"),
              [(f"{r}.mem.s_axi:", "no map and no mmap_none for reads") for r in BOTH]),
    wrong_pins=(AWADDR, AWADDR.replace("[m*32", "[(1-m)*32"), [(f"{r}.maps.view:", "its awaddr is not the awaddr of") for r in BOTH
                                                              for _ in range(2)]),
    logic_between=(XBAR_MAP, XBAR_MAP.replace(".*", ".*, .s_axi_araddr(s_axi_araddr ^ 64'h40)"),
                   [(f"example.maps.xbar_map.s_port[{i}].view:", "araddr: not a plain net") for i in (0, 1)]),
    narrow_view=("mmap_axi_view #(16) view", "mmap_axi_view #(12) view", [(f"{r}.maps.view:", "sees 12 of the 16 address bits") for r in BOTH for _ in range(2)]),
    map_and_none=(RD_MAP, RD_MAP + " mmap_none no_rd (.clk, .rst, .acc(rd));", [("example.m_axi_arvalid[", "has mmap_none and also a map")] * 2),
    no_view=(RD_MAP, RD_MAP.replace("(rd)", "('0)"), [(f"{r}.maps.rd_map:", "does not come straight from a view") for r in BOTH]
             + [(f"{r}.mem.s_axi:", "no map and no mmap_none for reads") for r in BOTH]),
    stray_view=(XBAR_MAP, XBAR_MAP + " access_t w, r; mmap_axi_view stray (.*, .wr(w), .rd(r), .awvalid(m_axi_bready[0]), .arvalid('0), .awready('0), "
                ".arready('0), .awaddr('0), .araddr('0), .awlen('0), .arlen('0), .awsize('0), .arsize('0), .awburst('0), .arburst('0));",
                [("example.maps.stray:", "no component has its awvalid")]),
    wrong_route=(XBAR_MAP, XBAR_MAP + " mmap_route #(1, '{'{ROUTE, 64'h0, 7'd16, 8'd2}}, 2) back (.clk, .rst, .answer('0), "
                 ".in(ram[0].maps.wr), .out({ram[1].maps.wr, ram[0].maps.wr}));",
                 [("example.maps.back:", "a region names port 2, there are 2"), ("example.maps.back:", "no single component")]),
    not_connected=("  if (MAPS) begin : maps\n    mmap_axi_crossbar", "  axi_ram spare (.clk, .rst);\n  if (MAPS) begin : maps\n    mmap_axi_crossbar",
                   [("example.spare.s_axi:", f"{ch}valid is not connected") for ch in ("aw", "ar")]),
    # These two are right, and must stay silent.
    tied_off=("  if (MAPS) begin : maps\n    mmap_axi_crossbar",
              "  axi_ram spare (.clk, .rst, .s_axi_awvalid('0), .s_axi_arvalid('0));\n  if (MAPS) begin : maps\n    mmap_axi_crossbar", []),
    joined_net=(AWADDR, ".awaddr({m_axi_awaddr[m*32+8 +: 8], m_axi_awaddr[m*32 +: 8]})", []))


def incomplete_maps():
    out = []
    for name, (old, new, want) in EDITS.items():
        need((HERE / "example.sv").read_text().count(old) >= 1, f"{name}: nothing to edit")
        got = extract(DESIGN, "example", edit={"example.sv": lambda t: t.replace(old, new)}).errors
        need(len(got) == len(want) and all(g.startswith(a) and b in g for g, (a, b) in zip(got, want)), f"{name}: " + ("; ".join(got) or "no error"))
        out.append(f"\n    {name:14} {got[0] if got else 'silent, as it must be'}" + (f" (and {len(got) - 1} more)" if len(got) > 1 else ""))
    return "each is named:" + "".join(out)


def main(names):
    OUT.mkdir(parents=True, exist_ok=True)
    rc = 0
    checks = [decoder, explicit_windows, default_windows, wrong_maps, cells, local_maps, incomplete_maps]
    checks = [c for c in checks if not names or c.__name__ in names]
    with ThreadPoolExecutor(2) as pool:
        for check, job in [(c, pool.submit(c)) for c in checks]:
            try:
                print(f"ok    {check.__name__}: {job.result()}")
            except Exception as e:
                rc = 1
                print(f"FAIL  {check.__name__}: {e}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
