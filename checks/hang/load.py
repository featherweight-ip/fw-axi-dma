"""An rv_if top (SV) -> its modules' IR, its channels and its pins.

The modules go through the front end's own mapper (zuspec-fe-sv ModuleMapper) before any lowering. The IR it makes for a
top does not carry channel capacities, so channels, BUF and pins are read from the elaborated top (pyslang)."""
import re
from pathlib import Path

import pyslang
from fw.hdl.fe.sv.pform import _ifports, _is_engine, _net, _simple_type, _slot, top_instance
from zuspec.fe.sv.module_mapper import ModuleMapper

SK = pyslang.ast.SymbolKind


class Chan:
    def __init__(self, name, buf, put_task, get_task):
        self.name, self.buf, self.put_task, self.get_task = name, buf, put_task, get_task
        self.prod = self.cons = None        # (instance, port)
        self.pin = None                     # top-level pin prefix when one end is the environment
        self.cap = None

    def __repr__(self):
        return f"{self.name}(cap {self.cap}, {self.prod}->{self.cons}, pin {self.pin})"


def load(files, top, defines=None, edit=None):
    """edit: {file name: fn(text) -> text}, for mutants. Returns ({instance: IR component}, {name: Chan})."""
    c = pyslang.ast.Compilation()
    head = "".join(f"`define {k} {v}\n" for k, v in (defines or {}).items())
    for f in map(Path, files):
        t = f.read_text()
        if edit and f.name in edit:
            t = edit[f.name](t)
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(f'{head}`line 1 "{f}" 0\n{t}', str(f)))
    errs = [d for d in c.getAllDiagnostics() if d.isError()]
    if errs:
        raise SystemExit(f"slang: {[str(d.code) for d in errs][:5]}")
    ti = top_instance(c, top)
    comps, chans, slots = {}, {}, []
    for m in ti.body:
        if m.kind == SK.Instance and m.definition.name == "rv_if":
            p = {x.name: x.value.value for x in m.body if x.kind == SK.Parameter and hasattr(x.value, "value")}
            chans[m.name] = Chan(m.name, int(p["BUF"]), bool(int(p["PUT_TASK"])), bool(int(p["GET_TASK"])))
    for m in ti.body:
        if m.kind != SK.Instance or m.definition.name == "rv_if":
            continue
        ports = {p.name: (_net(m, p), p.modport) for p in _ifports(m)}
        if _slot(m) is not None:
            slots.append((next(n for n, d in ports.values() if d == "cons"),
                          next(n for n, d in ports.values() if d == "prod")))
            continue
        if not _is_engine(m):
            raise SystemExit(f"{m.name}: not an engine")
        mm = ModuleMapper(_simple_type)
        comp = mm.map(m)
        if comp is None:
            raise SystemExit(f"{m.name}: {[e.message for e in mm.reporter.errors][:3]}")
        comps[m.name] = comp
        for p, (n, d) in ports.items():
            setattr(chans[n], "prod" if d == "prod" else "cons", (m.name, p))
    for ch in chans.values():
        ch.cap = (ch.buf if ch.put_task else 0) + (ch.buf if ch.get_task else 0)
    for a, b in slots:                       # an rv_slot joins two channels into one, one item deeper
        x, y = chans[a], chans.pop(b)
        x.cons, x.get_task, x.cap = y.cons, y.get_task, x.cap + 1 + y.cap
        x.slot = True
    # the pin of a channel with one end outside: `assign <pin>_valid = ch.valid` or the reverse
    src = "\n".join(str(m.assignment.syntax) for m in ti.body if m.kind == SK.ContinuousAssign)
    for ch in chans.values():
        if ch.prod is None or ch.cons is None:
            m = re.search(rf"(\w+)_valid\s*=\s*{ch.name}\.valid|\b{ch.name}\.valid\s*=\s*(\w+)_valid", src)
            ch.pin = (m.group(1) or m.group(2)) if m else ch.name
    return comps, chans
