"""Which form of a typed map parameter gets through Verilator, yosys (read_slang) and the Zuspec front end?

python mmap/toolcheck/run.py [form ...]     needs the pinned yosys and verilator on PATH

Each tool must do more than accept the file: the decoder's output is compared with the expected one at all 256
addresses (Verilator by simulation, yosys by evaluating the netlist), and the map's fields are read back by name."""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SV = HERE / "probe.sv"
OUT = REPO / "rundir/mmap/toolcheck"
FORMS = ["PACKED_UP", "PACKED_ARRAY", "UNPACKED_ARRAY", "UNPACKED_STRUCT", "UNSIZED"]
LIT = [("MEM", 0x00, 6, 2), ("REGS", 0x40, 4, 1), ("MEM", 0x80, 7, 3)]
CALC = [("MEM", 0x00, 6, 0), ("MEM", 0x40, 4, 1), ("MEM", 0x80, 7, 2)]


def decode(regions, a):
    return next(((1, p) for _, b, s, p in regions if a >> s == b >> s), (0, 0))


def expect(form):
    calc = [] if form == "UNSIZED" else CALC
    return {a: decode(LIT, a) + decode(calc, a) for a in range(256)}


def sh(cmd, log):
    r = subprocess.run(cmd, capture_output=True, text=True)
    log.write_text(r.stdout + r.stderr)
    if r.returncode:
        m = re.search(r"^.*(?:%Error|error:|ERROR:).*$", r.stdout + r.stderr, re.M)
        raise RuntimeError(m.group(0).replace(str(HERE) + "/", "")[:150] if m else f"exit {r.returncode}")
    return r.stdout


def compare(form, got):
    bad = [a for a, e in expect(form).items() if got.get(a) != e]
    if bad:
        raise RuntimeError(f"{len(bad)} of 256 addresses decode wrongly, first {bad[0]:#x}: {got.get(bad[0])}")


def verilator(form, d):
    (d / "tb.sv").write_text("""module tb; logic [7:0] addr; logic hit, hit_c; logic [1:0] sel, sel_c; top t (.*);
initial begin for (int i = 0; i < 256; i++) begin addr = 8'(i); #1; $display("R %0d %0d %0d %0d %0d", i, hit, sel, hit_c, sel_c); end
$finish; end endmodule""")
    sh(["verilator", "--binary", "--timing", "-Wno-fatal", f"+define+FORM_{form}", "--top", "tb", "--Mdir", str(d / "obj"),
        str(SV), str(d / "tb.sv")], d / "verilator.log")
    out = sh([str(d / "obj/Vtb")], d / "sim.log")
    compare(form, {int(m[0]): tuple(map(int, m[1:])) for m in re.findall(r"R (\d+) (\d+) (\d+) (\d+) (\d+)", out)})


def yosys(form, d):
    evals = "\n".join(f"eval -set addr {a} -show hit -show sel -show hit_c -show sel_c" for a in range(256))
    (d / "p.ys").write_text(f"read_slang -DFORM_{form} {SV} --top top\nproc\nflatten\nopt\n{evals}\n")
    out = sh(["yosys", "-s", str(d / "p.ys")], d / "yosys.log")
    v = [int(x, 2) for x in re.findall(r"Eval result: \\\w+ = \d+'([01]+)", out)]
    compare(form, {a: tuple(v[4 * a:4 * a + 4]) for a in range(len(v) // 4)})


def elaborate(form, extra="", files=()):
    import pyslang
    c = pyslang.ast.Compilation()
    for f in [*files, SV]:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(f"`define FORM_{form}\n{extra}" + Path(f).read_text(), Path(f).name))
    errs = [d for d in c.getAllDiagnostics() if d.isError()]
    if errs:
        raise RuntimeError(f"slang: {errs[0].code}")
    return pyslang.ast, c


def param(ast, inst, name):
    """(type, value) of a parameter of an elaborated instance."""
    p = next(m for m in inst.body if m.kind == ast.SymbolKind.Parameter and m.name == name)
    return p.type, p.value


def regions(ast, inst):
    """The map of an instance as [(kind, base, size, port)], fields taken by name from the type."""
    t, v = param(ast, inst, "MAP")
    t = t.canonicalType
    et = t.elementType.canonicalType
    fields = [(f.name, f.type.canonicalType, getattr(f, "bitOffset", 0)) for f in et if f.kind == ast.SymbolKind.Field]
    out = []
    if t.isIntegral:                                    # packed array: one number; [N-1:0] has element 0 lowest, [0:N-1] highest
        n, w, bits = t.range.width, et.bitWidth, int(v.value)
        elems = [(bits >> (i * w)) & ((1 << w) - 1) for i in range(n)]
        if t.range.left < t.range.right:
            elems.reverse()
    else:
        elems = list(v.value)
    for e in elems:
        r = {}
        for i, (n, ft, off) in enumerate(fields):
            if et.isIntegral:
                e_int = e if isinstance(e, int) else int(getattr(e, "value", e))
                x = (e_int >> off) & ((1 << ft.bitWidth) - 1)
            else:
                f = getattr(e, "value", e)[i]
                x = int(getattr(f, "value", f))
            if ft.kind == ast.SymbolKind.EnumType:
                x = next(m.name for m in ft if m.kind == ast.SymbolKind.EnumValue and int(m.value.value) == x)
            r[n] = x
        out.append((r["kind"], r["base"], r["size"], r["port"]))
    return out


def elaborated(form, d):
    """The fields by name from the elaborated instance. The order may differ from the written one: with [N-1:0] the entry
    written first is N-1. So a map must not depend on its order; `port` is a field for that reason."""
    ast, c = elaborate(form)
    top = next(i for i in c.getRoot().topInstances if i.name == "top")
    for name, want in [("lit", LIT)] + ([] if form == "UNSIZED" else [("calc", CALC)]):
        mid = next(m for m in top.body if m.kind == ast.SymbolKind.Instance and m.name == name)
        inst = next(m for m in mid.body if m.kind == ast.SymbolKind.Instance)
        got = regions(ast, inst)
        if got != want and got[::-1] != want:
            raise RuntimeError(f"{name}: read back {got}")


def mapper_indexed(form, d):
    """A behaviour module that indexes the map itself, `MAP[1].base`."""
    module_mapper(form, d, "`define INDEXED\n")


def mapper_localparam(form, d):
    """The same module, with the field first named by a localparam."""
    module_mapper(form, d, "")


def module_mapper(form, d, defs):
    from fw.hdl.fe.sv.pform import _simple_type
    from zuspec.fe.sv.module_mapper import ModuleMapper
    ast, c = elaborate(form, "`define WITH_RV_IF\n" + defs, [REPO / "model/rv_if.sv"])
    top = next(i for i in c.getRoot().topInstances if i.name == "gtop")
    inst = next(m for m in top.body if m.kind == ast.SymbolKind.Instance and m.name == "g")
    mm = ModuleMapper(_simple_type)
    comp = mm.map(inst)
    if comp is None or mm.reporter.errors:
        raise RuntimeError("; ".join(e.message for e in mm.reporter.errors)[:200])
    (d / "ir.txt").write_text(repr(comp))
    if "MAP" in repr(comp):
        raise RuntimeError("accepted, but MAP is left as a name: its value is not in the IR")
    want = 0x11 if form == "PACKED_ARRAY" else 0x2f     # MAP[1].base
    if f"value={want}," not in repr(comp):
        raise RuntimeError(f"accepted, but MAP[1].base ({want:#x}) is not in the IR: the map is a bare number there, "
                           "without its field layout or index order")


TOOLS = [verilator, yosys, elaborated, mapper_localparam, mapper_indexed]
CHOSEN, NEEDED = "PACKED_ARRAY", TOOLS[:4]      # exit 1 when the chosen form stops working in a tool we need


def main(forms):
    rc = 0
    for form in forms:
        print(form)
        for tool in TOOLS:
            d = OUT / form.lower() / tool.__name__
            d.mkdir(parents=True, exist_ok=True)
            try:
                tool(form, d)
                print(f"  {tool.__name__:17} ok")
            except Exception as e:
                rc |= form == CHOSEN and tool in NEEDED
                print(f"  {tool.__name__:17} NO  {type(e).__name__ + ': ' if not isinstance(e, RuntimeError) else ''}{e}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or FORMS))
