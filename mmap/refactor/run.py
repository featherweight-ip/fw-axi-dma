"""Changes to the system, and what they do to its maps.   python mmap/refactor/run.py [check ...]

The first two move no address. Each edits a copy of system.sv, holds every map statement of the original to be there still, word for word, and compares what each
initiator reaches with the original: computed, and by single accesses in simulation, as `reach` in mmap/system/run.py does.

- slices: a register slice in the DMA's link and one before each RAM. The slice brings its own map; the others stay where they are
- split: the crossbar, the RAMs and their maps move into a module of their own
- missed: what is still found in the design with slices: a slice without its map, a slice that changes an address, a deleted map
- moved_window: RAM 1's window goes to another address: with its map, without its map, and past what the initiators promise to use"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "system"))
import harness  # noqa: E402
import run as original  # noqa: E402            mmap/system/run.py
from extract import extract  # noqa: E402
from harness import REPO, RTL, map_text, need  # noqa: E402
from reach import dead_ends, reach  # noqa: E402

OUT = original.OUT = REPO / "rundir/mmap/refactor"
DMA = original.DMAS["original"][0]
SLICE = [str(RTL / "axi_register.v"), str(HERE / "axi_slice.sv")]
TEXT = (HERE.parent / "system/system.sv").read_text()
WIDTH = dict(id=None, addr=None, len=8, size=3, burst=2, data=32, strb=4, resp=2)       # of the signals of one interface; others have 1 bit


def cut(name, instance, pins, id_bits, addr_bits):
    """The instance with a slice before its pins: the slice is connected as the instance was, the instance to new nets `<name>_axi_*`."""
    head, _, body = instance.partition(f".{pins}_axi_awid(")
    body = f".{pins}_axi_awid(" + body
    unused = r"\n? *\.\w+_axi_a[wr](?:lock|cache|prot)\([^()]*\),?"                      # nobody uses them; the slice does not carry them
    old = re.sub(unused, "", body)
    signals = re.findall(rf"\.{pins}_axi_(\w+)\(", old)
    bits = {s: dict(WIDTH, id=id_bits, addr=addr_bits).get(re.sub("^(aw|ar|w|b|r)", "", s), 1) for s in signals}
    other = {"s": "m", "m": "s"}[pins]
    return "".join(f"  logic [{n - 1}:0] {name}_axi_{s};\n" for s, n in bits.items()) \
        + f"  axi_slice #(.ID_WIDTH({id_bits}), .ADDR_WIDTH({addr_bits})) {name}_slice (.clk, .rst,\n    " \
        + ", ".join(f".{other}_axi_{s}({name}_axi_{s})" for s in signals) + f",\n    {old.strip()}\n" \
        + head + re.sub(rf"\.{pins}_axi_(\w+)\([^()]*\)", lambda m: f".{pins}_axi_{m[1]}({name}_axi_{m[1]})" if m[1] in bits else m[0], body)


def statement(start):
    """An instance in system.sv, up to its semicolon."""
    at = TEXT.index(start)
    return TEXT[at:TEXT.index(";", at) + 1]


DMA_INST, RAM_INST = statement("  axi_dma #("), statement("    axi_ram #(")
SLICES = [(DMA_INST, cut("dma", DMA_INST, "m", 8, 32)), (RAM_INST, cut("ram", RAM_INST, "s", 9, 16))]

# The split: everything from the crossbar on, and the nets between it and the RAMs, move to a module with the initiators' links as pins.
S_NETS = TEXT[TEXT.index("  logic [15:0] s_axi_awid"):TEXT.index("  // The target side")]
M_NETS = TEXT[TEXT.index("  // The target side"):TEXT.index("  cpu_driver cpu")]
MOVED = TEXT[TEXT.index("  axi_crossbar #("):TEXT.rindex("endmodule")]
PARAMETERS = TEXT[TEXT.index("    parameter int M_REGIONS"):TEXT.index("  (input logic clk, rst,")]


def memories():
    pins = []
    for width, names in re.findall(r"logic (\[\d+:0\]) ([^;]*);", S_NETS):
        for n in names.split(", "):
            out = re.search(r"_(aw|w|ar)ready$|_[br](id|data|resp|last|valid)$", n)
            pins.append(f"   {'output' if out else 'input'} logic {width} {n}")
    names = re.findall(r"parameter .*?(\w+) =", PARAMETERS)
    return f"module memories import mmap_pkg::*; #(\n{PARAMETERS}  (input logic clk, rst,\n" + ",\n".join(pins) + f");\n\n{M_NETS}{MOVED}endmodule\n", \
        f"  memories #({', '.join(f'.{n}({n})' for n in names)}) memories (.*);\n"


def edited(name, *edits):
    """The files of the system after the edits. No map statement may be lost or changed."""
    files = original.planted(name, *edits)
    before, after = map_text(TEXT), map_text(Path(files[-1]).read_text())
    need(len(before) == len(re.findall(r"\bmmap_(?!pkg)\w+ [#\w]", re.sub("//.*", "", TEXT))) + TEXT.count("localparam region_t"), "map statements not seen")
    need(sorted(before) == sorted(after), f"{name}: map statements differ: {set(before) ^ set(after)}")
    return [*files[:-1], *SLICE, files[-1]], len(before)


def same(name, files, maps, below=""):
    system, _, text = original.compare(name, files=files, below=below)
    before = reach(extract([*DMA, *original.SYSTEM], "system"))
    facts = lambda s: {k: [(p.lo, p.hi, p.target, p.at, p.by, p.kind, p.meant) for p in v] for k, v in s.items()}       # noqa: E731    not the path
    need(facts(system) == facts(before), f"{name}: what is reached has changed, see {OUT / name}.reach")
    other = reach(extract([*DMA, *files], "system", params=["M_ADDR_WIDTH=64'h0000000f_00000010"]))
    need([k for k in before if [(p.lo, p.hi) for p in other[k]] == [(p.lo, p.hi) for p in before[k]]] == [], "a smaller window is not told from the right one")
    return f"all {maps} map statements unchanged; computed reach the same as before\n      {text}"


def slices():
    files, maps = edited("slices", *SLICES)
    ir = extract([*DMA, *files], "system")
    need(sorted({m.through for m in ir.passes().values()}) == ["system.dma_slice.register", *(f"system.ram[{i}].ram_slice.register" for i in (0, 1))],
         f"slices: {ir.passes()}")
    return same("slices", files, maps)


def split():
    module, instance = memories()
    files, maps = edited("split", (MOVED, instance), (M_NETS, ""), ("module system ", f"{module}\nmodule system "))
    return same("split", files, maps, "memories.")


def missed():
    files, _ = edited("missed", *SLICES)
    unsaid, no_map = "nothing says which addresses its {} are meant to use", "no map and no mmap_none for {}"
    uses, ram = (next(x for x in map_text(TEXT) if x.startswith("localparam") and kind in x) for kind in ("ANY", "MEM"))

    def errors(want, file, *edits):
        def edit(text):
            for old, new in edits:
                need(old in text, f"{old!r} is not there")
                text = text.replace(old, new)
            return text
        got = {re.sub(r" \(\S+\)$", "", e) for e in extract([*DMA, *files], "system", edit={file: edit}).errors}
        want = {f"system.{x}: {text.format(d)}" for x, text in want for d in ("reads", "writes")}
        need(got == want, f"errors: {got ^ want}")
        return len(got)
    rams = [f"ram[{i}]." for i in (0, 1)]
    lone = errors([("dma.m_axi", unsaid), ("dma_slice.s_axi", no_map), *((f"{r}ram_slice.m_axi", unsaid) for r in rams), *((f"{r}mem.s_axi", no_map) for r in rams)],
                  "axi_slice.sv", ("mmap_axi_through #(ADDR_WIDTH) through (.*);", ""))
    # A map is still asked for, wherever it is: without `uses` the initiators are named, without the RAMs' maps the RAMs, not the slices.
    errors([("dma.m_axi", unsaid), ("cpu.m_axi", unsaid)], "missed.sv", (uses, uses.replace("ANY", "OFF")))
    errors([(f"{r}mem.s_axi", no_map) for r in rams], "missed.sv", (ram, ram.replace("MEM", "ANY")))

    # A slice that is one address bit too narrow. Its map does not know.
    good, bad = (HERE / "axi_slice.sv").read_text(), OUT / "narrow_slice.sv"
    short = ", ".join(f".{p}_axi_{ch}addr({p}_axi_{ch}addr[ADDR_WIDTH-2:0])" for p in "sm" for ch in ("aw", "ar"))
    bad.write_text(good.replace("axi_register #(.ADDR_WIDTH(ADDR_WIDTH)", "axi_register #(.ADDR_WIDTH(ADDR_WIDTH-1)").replace("register (.*,", f"register (.*, {short},")
                   .replace("  mmap_axi_through", "  assign m_axi_awaddr[ADDR_WIDTH-1] = 1'b0;\n  assign m_axi_araddr[ADDR_WIDTH-1] = 1'b0;\n  mmap_axi_through"))
    system, results = original.probe("narrow", files=[str(bad) if f == SLICE[1] else f for f in files])
    wrong = original.wrong(system, results)
    need(wrong, "no access ends elsewhere")
    for i, d, a, _, said in results:
        by = {(s[1].split(".")[-2], s[2]) for s in said if s[0] == "Error"}
        # Reported whenever the slice changes the address, also if it turns one hole into another. Every access that ends elsewhere is one of these.
        changed = i == original.INITIATORS[1] and a >> 31 or (original.look(system[i, d], a)[1] or 0) >> 15
        need(bool(changed) == (("through", "a_same") in by) and (changed or (i, d, a) not in wrong), f"{i} {d} {a:#x}: {said}")
    return f"slice without its map: {lone} errors; the maps of the DMA or of the RAMs taken away: they are named, though a slice is between;\n" \
        f"      a slice that loses the top address bit: extraction silent, {len(wrong)} of {len(results)} accesses end elsewhere, each reported by the slice's own map"


def moved_window():
    windows = lambda s: {k: [(p.target, p.lo, p.hi) for p in v if p.target] for k, v in s.items()}      # noqa: E731
    at = lambda *base: "64'h" + "_".join(f"{b:08x}" for b in reversed(base))        # noqa: E731    of RAM 0 and RAM 1
    by_parameter = lambda *base: [f"M_BASE_ADDR={at(*base)}"]                       # noqa: E731
    old, new = (0x10000, 0x40000), (0x10000, 0x80000)

    # Moved by the parameter of the system: crossbar and map both take it.
    system, _, text = original.compare("moved", by_parameter(*new))
    was = windows(reach(extract([*DMA, *original.SYSTEM], "system")))
    moved = {k: [(t, new[1] + lo - old[1], new[1] + hi - old[1]) if "ram[1]" in t else (t, lo, hi) for t, lo, hi in v] for k, v in was.items()}
    need(windows(system) == moved != was, f"not where it should be, see {OUT}/moved.reach")
    out = f"\n    by the system's parameter: no edit needed, the map takes the same parameter;\n      {text}"

    # Moved in the crossbar's instance only: its map is stale until it is given the same.
    given = ".M_BASE_ADDR(M_BASE_ADDR)"
    xbar = original.XBAR_MAP.replace("mmap_axi_crossbar", "axi_crossbar").split("xbar_map")[0] + "xbar "
    there = [(x, x.replace(given, f".M_BASE_ADDR({at(*new)})")) for x in (xbar, original.XBAR_MAP)]
    told = f"system.xbar_map: M_BASE_ADDR is {old[1] << 32 | old[0]:#x}, but {new[1] << 32 | new[0]:#x} in system.xbar"
    out += original.simulated("stale_map", there[0], lambda i, d, a: a >> 16 in (old[1] >> 16, new[1] >> 16),
                              lambda a: "a_left" if a >> 16 == old[1] >> 16 else "a_port", told, by_parameter(*new))
    ir = extract([*DMA, *original.planted("updated_map", *there)], "system")
    need(not ir.errors and windows(reach(ir)) == moved, f"after the map is updated: {ir.errors}")
    out += "\n      with the map updated: no error, and the same computed map as by the parameter"

    # The initiators promise to use the RAMs where they were. The map is right, so this is all that can disagree.
    files = original.planted("old_promise", original.PROMISE)
    ends = lambda *base: [e.split(" -> ")[0] for e in dead_ends(reach(extract([*DMA, *files], "system", params=by_parameter(*base))))]     # noqa: E731
    no_path = "system.dma.m_axi is meant to write 0x00010000..0x0001ffff"                               # so in the original too, see decode_error
    lost = [f"system.{i}.m_axi is meant to {d} 0x00040000..0x0004ffff" for i in ("cpu", "dma") for d in ("read", "write")]
    need(ends(*old) == [no_path] and sorted(ends(*new)) == sorted([no_path, *lost]), f"dead ends: {ends(*new)}")
    out += f"\n    old_promise: before simulation: {lost[0]} -> nothing (and {len(lost) - 1} more)"
    # A promise names addresses, not who is there. If the RAMs change places, only the DMA's missing path moves with them.
    need(ends(*reversed(old)) == [no_path.replace("0x0001", "0x0004")], f"dead ends, RAMs exchanged: {ends(*reversed(old))}")
    return out + "\n    two windows exchanged by the parameter: the map follows; the promises do NOT notice that another RAM is at the promised address"


if __name__ == "__main__":
    sys.exit(harness.main(OUT, [slices, split, missed, moved_window], sys.argv[1:]))
