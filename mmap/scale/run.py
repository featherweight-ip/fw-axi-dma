"""A second crossbar level.   python mmap/scale/run.py [check ...]

`cluster.sv` is two RAMs behind a crossbar of their own, with the pins of one RAM. It takes a RAM's place in copies of mmap/system/system.sv. What each initiator
reaches is computed by the unchanged reach.py, and compared with single accesses in simulation, as `reach` in mmap/system/run.py does.

- two_levels: the cluster instead of RAM 1; no map statement of the system is edited or added
- twice: a cluster behind each port; again none, the cluster's maps serve both
- missed: a map at the second level that is stale or not there is named; a cluster whose windows are not where its port's window is, is not"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "system"))
import harness  # noqa: E402
import run as original  # noqa: E402            mmap/system/run.py
from extract import extract  # noqa: E402
from harness import REPO, map_text, need  # noqa: E402
from reach import reach  # noqa: E402

OUT = original.OUT = REPO / "rundir/mmap/scale"
DMA = original.DMAS["original"][0]
CLUSTER = HERE / "cluster.sv"
TEXT = (HERE.parent / "system/system.sv").read_text()
LOOP = "  for (genvar m = 0; m < 2; m++) begin : ram\n"
RAMS = TEXT[TEXT.index(LOOP):TEXT.rindex("endmodule")]
RAM = RAMS[RAMS.index("    axi_ram #("):RAMS.index(";", RAMS.index("    axi_ram #(")) + 1]
WINDOW = ["M_ADDR_WIDTH=64'h00000012_00000010"]                                 # the window of port 1: 256 KB, for a whole cluster
TWO_WINDOWS = ["M_ADDR_WIDTH=64'h00000012_00000012", "M_BASE_ADDR=64'h00040000_00080000"]


def cluster(port, name, base=""):
    """A cluster connected as RAM `port` was; it takes the whole address."""
    return RAM.replace("axi_ram #(.ADDR_WIDTH(16), .ID_WIDTH(9)) mem", f"cluster {base}{name}").replace("[m*", f"[{port}*").replace("[m]", f"[{port}]") \
        .replace("+: 16]", "+: 32]") + "\n"


def design(name, *edits, inside=()):
    """The files, with these edits to system.sv, and those `inside` to cluster.sv."""
    files, text = original.planted(name, *edits), CLUSTER.read_text()
    for old, new in inside:
        need(text.count(old) == 1, f"{name}: {old!r} is there {text.count(old)} times")
        text = text.replace(old, new)
    (OUT / f"{name}.cluster.sv").write_text(text)
    return [*files[:-1], str(OUT / f"{name}.cluster.sv"), files[-1]]


def one(name, **where):
    return design(name, (LOOP, cluster(1, "cluster") + LOOP.replace("m < 2", "m < 1")), **where)


def windows(system, who, d):
    return [(p.lo, p.hi, p.target.removeprefix("system.").removesuffix(".mem.s_axi"), p.at) for p in system[f"system.{who}.m_axi", d] if p.target]


def two_levels():
    files = one("two_levels")
    need(map_text(Path(files[-1]).read_text()) == map_text(TEXT), "the map statements of the system have changed")
    system, _, text = original.compare("two_levels", WINDOW, files=files, base=files)
    # Written down once here, so that computing and simulating the same mistake would show.
    ram, first, half = (0x10000, 0x1ffff, "ram[0]", 0), (0x40000, 0x4ffff, "cluster.ram[0]", 0), (0x60000, 0x67fff, "cluster.ram[1]", 0)
    want = {("cpu", "rd"): [ram, first, half], ("cpu", "wr"): [ram, first], ("dma", "rd"): [ram, first, half], ("dma", "wr"): [first]}
    got = {k: windows(system, *k) for k in want}
    need(got == want, f"{got}")
    return f"all {len(map_text(TEXT))} map statements of the system unchanged, none added; the cluster brings {len(map_text(CLUSTER.read_text()))}\n      {text}"


def twice():
    files = design("twice", (RAMS, cluster(0, "low", "#(.BASE(32'h8_0000)) ") + cluster(1, "high")))
    here = map_text(Path(files[-1]).read_text())
    need(set(here) < set(map_text(TEXT)), "a map statement was added")
    system, _, text = original.compare("twice", TWO_WINDOWS, files=files, base=files)
    ends = {t for *_, t, _ in windows(system, "cpu", "rd")}
    need(ends == {f"{c}.ram[{i}]" for c in ("low", "high") for i in (0, 1)}, f"reached: {ends}")
    return f"four RAMs, the system itself has {len(here)} map statements left (its RAMs are gone), none new\n      {text}"


def missed():
    # In the second crossbar only, RAM 1 moves up by 64 KB.
    text = CLUSTER.read_text()
    xbar_map = text[text.index("  mmap_axi_crossbar #("):text.index("xbar_map (.*);") + len("xbar_map (.*);")]
    xbar = xbar_map.replace("mmap_axi_crossbar", "axi_crossbar").split("xbar_map")[0] + "xbar "
    moved = [(x, x.replace(".M_BASE_ADDR(M_BASE_ADDR)", ".M_BASE_ADDR(M_BASE_ADDR + (128'h1_0000 << 64))")) for x in (xbar, xbar_map)]
    good, stale = one("updated", inside=moved), one("stale", inside=moved[:1])
    said, real = (0x60000 << 64 | 0x140000 << 32 | 0x40000), (0x70000 << 64 | 0x140000 << 32 | 0x40000)
    told = f"system.cluster.xbar_map: M_BASE_ADDR is {said:#x}, but {real:#x} in system.cluster.xbar"
    system, results = original.probe("stale", WINDOW, files=stale, base=good, told=told)
    bad = original.wrong(system, results)
    need(bad and bad == [(i, d, a) for i, d, a, *_ in results if d == "rd" and a >> 15 in (0x60000 >> 15, 0x70000 >> 15)], f"these end elsewhere: {bad}")
    for i, d, a, _, messages in results:
        want = {("a_left" if a < 0x70000 else "a_port")} if (i, d, a) in bad else set()
        errors = [m for m in messages if m[0] == "Error"]
        need(want <= {m[2] for m in errors} and bool(want) == bool(errors) and all(m[1].startswith("system.cluster.xbar_map.s_port[0].rd") for m in errors),
             f"{i} {d} {a:#x}: {messages}")
    out = f"\n    stale map in the cluster: extraction: {told}\n      simulation: {len(bad)} of {len(results)} accesses end elsewhere than computed, each reported by the cluster's map, no others"

    # No map: the way into the cluster and the RAMs' links are not spoken for.
    errors = extract([*DMA, *one("no_map", inside=[(xbar_map, "")])], "system", params=WINDOW).errors
    need(errors and all("system.cluster." in e for e in errors) and any(e.startswith("system.cluster.xbar.s_axi: ") for e in errors), f"no map: {errors}")
    out += f"\n    no crossbar map in the cluster: extraction: {errors[0]} (and {len(errors) - 1} more)"

    # The second cluster left at its default BASE: no map is wrong, nothing gets there.
    files = design("misplaced", (RAMS, cluster(0, "low") + cluster(1, "high")))
    ir = extract([*DMA, *files], "system", params=TWO_WINDOWS)
    system = reach(ir)
    need(not ir.errors and not any("low" in t for d in ("rd", "wr") for i in ("cpu", "dma") for *_, t, _ in windows(system, i, d)), f"misplaced: {ir.errors}")
    return out + "\n    a cluster whose windows are outside its port's window: NOT an error, no map is wrong; the computed map shows that nobody reaches it"


if __name__ == "__main__":
    sys.exit(harness.main(OUT, [two_levels, twice, missed], sys.argv[1:]))
