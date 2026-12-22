"""The local memory maps of an elaborated design, as data.

python mmap/extract.py --top TOP [-D NAME[=VALUE] ...] [-G NAME=VALUE ...] FILE ...      exit 1 if the maps are not complete

Reads the design with pyslang, no netlist. Map modules are recognised by name (mmap/lib); components by their pins: an instance with
`<prefix>awaddr` and `<prefix>awvalid`, or the same with `ar`, has an AXI interface. A link is one address channel: the net of its
valid signal, followed up through the ports. A map belongs to the link its view watches, a component to the links its pins are on.
A decoder belongs to the link whose address it decodes, if it is inside the component that link leads to.
Nothing here is global: what an initiator reaches through several maps is computed in reach.py."""
import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pyslang
from pyslang import ast

sys.path.insert(0, str(Path(__file__).resolve().parent))
from regions import param, regions  # noqa: E402

SK, EK = ast.SymbolKind, ast.ExpressionKind
FORMS = {"mmap_watch": "watch", "mmap_none": "none", "mmap_route": "route", "mmap_decode": "decode"}
LIBRARY = {*FORMS, "mmap_axi_view", "mmap_axi_crossbar", "mmap_axi_through", "mmap_rules"}


# ---- the IR

@dataclass(frozen=True)
class Region:
    kind: str           # MEM, REGS, ROUTE, ANY (see mmap_pkg)
    base: int
    size: int           # 2**size bytes
    port: int
    to: int | None = None       # ROUTE: the address `base` has behind the port; None: the same

    def __str__(self):
        to = f" -> port {self.port}" + ("" if self.to is None else f" at {self.to:#x}") if self.kind == "ROUTE" else ""
        return f"{self.kind:5} {self.base:#010x}..{self.base + (1 << self.size) - 1:#010x}{to}"


@dataclass(frozen=True)
class End:
    """A component's interface on a link. The pins of the top stand for what is outside: input pins are an initiator."""
    inst: str
    module: str
    pins: str           # "s_axi", or "s_axi[1]" where one set of pins carries several interfaces
    role: str           # initiator or target
    bits: int           # address bits of the component; the link may have more
    outside: bool = False

    def __str__(self):
        return f"{self.role:9} {self.inst}.{self.pins} ({'outside' if self.outside else self.module}, {self.bits} address bits)"


@dataclass
class LocalMap:
    inst: str
    form: str                                       # watch, none, route, decode
    regions: list[Region]                           # base and size are in the address as the map sees it: `bits` wide
    bits: int
    link: str | None = None                         # the link it describes; None for a decoder of some other address
    outs: list[str] = field(default_factory=list)   # route: the link behind each port
    through: str | None = None                      # route: the component that does the routing
    addr: str | None = None                         # decode: the net it decodes


@dataclass
class Link:
    net: str            # the net of the valid signal
    dir: str            # wr or rd
    ends: list[End] = field(default_factory=list)
    maps: list[str] = field(default_factory=list)
    tied_off: bool = False


@dataclass
class LocalMaps:
    links: dict[str, Link] = field(default_factory=dict)
    maps: dict[str, LocalMap] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def passes(self):
        """{link: its route} where all of a link's traffic goes on, unchanged, to one other link that nothing else leads to: a register
        slice. Both links carry the same accesses, so a map on either is true of both."""
        routes = [m for m in self.maps.values() if m.form == "route" and m.link]
        fed = [net for m in routes for net in m.outs]
        return {m.link: m for m in routes if len(m.outs) == 1 and [(r.kind, r.base, r.size, r.to) for r in m.regions] == [("ROUTE", 0, m.bits, None)]
                and fed.count(m.outs[0]) == 1 and [r.link for r in routes].count(m.link) == 1}

    def chain(self, net, bits=0):
        """The link and those its traffic is passed on to, as long as `bits` address bits get through."""
        out, passes = [], self.passes()
        while net not in out:
            out.append(net)
            if net in passes and passes[net].bits >= bits:
                net = passes[net].outs[0]
        return out

    def dump(self):
        out = []
        for l in self.links.values():
            out.append(f"link {l.dir} {l.net}" + ("  (valid is tied to 0)" if l.tied_off else ""))
            out += [f"  {e}" for e in l.ends]
            for m in map(self.maps.get, l.maps):
                out.append(f"  {m.form} {m.inst} ({m.bits} address bits)" + (f", through {m.through}" if m.through else ""))
                out += [f"    {r}" + (f": {m.outs[r.port]}" if m.form == "route" and r.port < len(m.outs) else
                                      f", select {r.port}" if m.form == "decode" else "") for r in m.regions]
        for m in self.maps.values():
            if m.form == "decode" and not m.link:
                out += [f"decode {m.inst}, address {m.addr}", *(f"    {r}, port {r.port}" for r in m.regions)]
        return "\n".join([*out, *(f"error: {e}" for e in self.errors)])


# ---- from the elaborated design

def width(t):
    return t.bitstreamWidth


def show(bits):
    """Bits as text: `net[7:0]`."""
    b = [x for x in bits if isinstance(x, tuple)]
    if len(b) != len(bits) or not b or len({p for p, _ in b}) > 1:
        return "(not one net)"
    return f"{b[0][0]}[{b[-1][1]}:{b[0][1]}]" if len(b) > 1 else f"{b[0][0]}[{b[0][1]}]"


class Nets:
    """What a pin is connected to, bit by bit, lowest first: (net, bit), 0, 1, or None if it is the result of logic."""

    def __init__(self, top):
        self.top = top
        self.up = {}            # port inside an instance -> what the parent connects: an expression, then its bits

    def add(self, inst):
        for c in inst.portConnections:
            if c.port.kind == SK.Port and c.port.internalSymbol is not None and c.expression is not None:
                self.up[c.port.internalSymbol.hierarchicalPath] = c.expression

    def symbol(self, sym):
        """The bits of a net or port, each at the highest level it reaches."""
        path = sym.hierarchicalPath
        n = width(sym.type)
        if path not in self.up:
            return [(path, i) for i in range(n)]
        if not isinstance(self.up[path], list):
            b = self.expr(self.up[path])
            self.up[path] = (b + [None] * n)[:n]
        return self.up[path]

    def const(self, e):
        try:
            v = e.eval(ast.EvalContext(self.top)).value
            return int(v) if v is not None and not getattr(v, "hasUnknown", False) else None
        except (TypeError, ValueError, AttributeError):
            return None

    def expr(self, e):
        n = width(e.type)
        if e.kind == EK.Assignment:                                     # an output port: the net is on the left
            return self.expr(e.left)
        if e.kind in (EK.NamedValue, EK.HierarchicalValue) and e.symbol.kind != SK.Parameter:
            return self.symbol(e.symbol)
        if e.kind == EK.Conversion and self.const(e) is None:
            b = self.expr(e.operand)
            pad = b[-1] if e.operand.type.isSigned else 0
            return (b + [pad] * n)[:n]
        if e.kind == EK.Concatenation:
            return [b for o in reversed(list(e.operands)) for b in self.expr(o)]
        if e.kind in (EK.ElementSelect, EK.RangeSelect):
            r, b = e.value.type.canonicalType.fixedRange, self.expr(e.value)
            w = len(b) // r.width                                       # bits per element
            if e.kind == EK.ElementSelect:
                idx = [self.const(e.selector)]
            else:
                a, z = self.const(e.left), self.const(e.right)
                kind = e.selectionKind.name
                idx = [a, z] if kind == "Simple" or None in (a, z) else [a, a + z - 1 if kind == "IndexedUp" else a - z + 1]
            if None in idx:
                return [None] * n                                       # selected by a signal
            low = min(i - r.right if r.left >= r.right else r.right - i for i in idx) * w
            return [b[i] if 0 <= i < len(b) else None for i in range(low, low + n)]
        if e.kind == EK.MemberAccess and e.value.type.isIntegral:
            return self.expr(e.value)[e.member.bitOffset:][:n]
        v = self.const(e)
        return [None] * n if v is None else [v >> i & 1 for i in range(n)]


def instances(scope):
    """The instances directly in a scope, those in generate blocks included."""
    for m in scope:
        if m.kind == SK.Instance:
            if m.isModule:
                yield m
        elif m.kind in (SK.GenerateBlockArray, SK.InstanceArray) or (m.kind == SK.GenerateBlock and not m.isUninstantiated):
            yield from instances(m)


class Extractor:
    def __init__(self, top):
        self.nets, self.ir = Nets(top), LocalMaps()
        self.watched = {}       # bits of an access -> (link, address bits), from the views
        self.view_out = {}      # view -> {wr, rd: link}
        self.pins_of = {}       # link -> [(end or view, {signal: bits})], to compare what a view sees with what a component has
        self.boxes, self.found = {}, []         # boxes: the crossbar maps, {path: instance}
        self.walk(top, True)
        kinds = {"views": [], "maps": [], "parts": []}
        for inst, is_top in self.found:
            name = inst.definition.name
            kinds["views" if name == "mmap_axi_view" else "maps" if name in FORMS else "parts"].append((inst, is_top))
        for inst, is_top in kinds["parts"]:
            if inst.definition.name not in LIBRARY:
                self.component(inst, is_top)
        self.inner_ends()
        for inst, _ in kinds["views"]:
            self.view(inst)
        for inst, _ in kinds["maps"]:
            self.map(inst)
        self.crossbars()
        self.complete()

    def error(self, text):
        self.ir.errors.append(text)

    def walk(self, inst, is_top=False):
        """Collects the instances to look at. A component with AXI pins and no map module inside is a closed box."""
        self.nets.add(inst)
        path = inst.hierarchicalPath
        if inst.definition.name == "mmap_axi_crossbar":
            self.boxes[path] = inst
        at = len(self.found)
        self.found.append((inst, is_top))
        for m in instances(inst.body):
            self.walk(m)
        if not is_top and self.interfaces(inst) and not any(i.definition.name in LIBRARY for i, _ in self.found[at:]):
            del self.found[at + 1:]

    @staticmethod
    def ports(inst):
        return {p.name: p for p in inst.body.portList if p.kind == SK.Port and p.internalSymbol is not None}

    def interfaces(self, inst):
        """[(prefix, aw or ar)]"""
        p = self.ports(inst)
        found = [re.fullmatch(r"(|.*_)(aw|ar)addr", n) for n in p]
        return [(m[1], m[2]) for m in found if m and f"{m[1]}{m[2]}valid" in p]

    def signals(self, inst, prefix, ch, i=0, n=1):
        """The address channel's signals, for interface i of n on these pins."""
        out = {}
        for s in ("valid", "ready", "addr", "len", "size", "burst"):
            p = self.ports(inst).get(f"{prefix}{ch}{s}")
            if p is not None:
                b = self.nets.symbol(p.internalSymbol)
                w = len(b) // n
                out[s] = b[i * w:(i + 1) * w]
        return out

    def link(self, bit, ch):
        net = show([bit])
        self.pins_of.setdefault(net, [])
        return self.ir.links.setdefault(net, Link(net, "wr" if ch == "aw" else "rd"))

    def component(self, inst, is_top):
        path = inst.hierarchicalPath
        for prefix, ch in self.interfaces(inst):
            valid = self.ports(inst)[f"{prefix}{ch}valid"]
            n = width(valid.type)
            drives = (valid.direction == ast.ArgumentDirection.Out) != is_top
            for i in range(n):
                sig = self.signals(inst, prefix, ch, i, n)
                pins = prefix.rstrip("_") + (f"[{i}]" if n > 1 else "")
                end = End(path, inst.definition.name, pins, "initiator" if drives else "target", len(sig["addr"]), is_top)
                bit = sig["valid"][0]
                if bit == 0:                                            # derived: no access can occur
                    self.ir.links[f"{path}.{pins} {ch}"] = Link(f"{path}.{pins} {ch}", "wr" if ch == "aw" else "rd", [end], [], True)
                elif not isinstance(bit, tuple):
                    self.error(f"{path}.{pins}: {ch}valid is not a plain net, so no map can be matched to it")
                elif bit[0].startswith(path + ".") and not is_top:
                    self.error(f"{path}.{pins}: {ch}valid is not connected")
                else:
                    link = self.link(bit, ch)
                    link.ends.append(end)
                    self.pins_of[link.net].append((end, sig))

    def inner_ends(self):
        """Of a component and the levels of hierarchy around it, keep the component."""
        for link in self.ir.links.values():
            link.ends = [e for e in link.ends if e.outside or not any(
                o.inst.startswith(e.inst + ".") and o.role == e.role for o in link.ends)]

    def view(self, inst):
        path = inst.hierarchicalPath
        self.view_out[path] = {}
        for ch, out in (("aw", "wr"), ("ar", "rd")):
            sig = self.signals(inst, "", ch)
            bad = [s for s, b in sig.items() if None in b]
            if bad:
                self.error(f"{path}: {', '.join(ch + s for s in bad)}: not a plain net, so it is not what a component sees")
            bit = sig["valid"][0]
            if not isinstance(bit, tuple):
                continue
            net = show([bit])
            if net not in self.ir.links:
                self.error(f"{path}: no component has its {ch}valid ({net}) as an AXI address channel")
            link = self.link(bit, ch)
            self.view_out[path][out] = link.net
            self.watched[tuple(self.nets.symbol(self.ports(inst)[out].internalSymbol))] = link.net, len(sig["addr"])
            for end, theirs in self.pins_of[link.net]:
                if end not in link.ends:
                    continue
                for s, b in sig.items():
                    t = theirs.get(s, [])
                    open_pin = any(isinstance(x, tuple) and x[0].startswith(end.inst + ".") for x in t) and not end.outside
                    if s not in bad and not open_pin and any(x != y for x, y in zip(b, t)):
                        self.error(f"{path}: its {ch}{s} is not the {ch}{s} of {end.inst}.{end.pins}, though {ch}valid is")
                if end.role == "target" and end.bits > len(sig["addr"]):
                    self.error(f"{path}: sees {len(sig['addr'])} of the {end.bits} address bits of {end.inst}.{end.pins}")

    def map(self, inst):
        path, form, ports = inst.hierarchicalPath, FORMS[inst.definition.name], self.ports(inst)
        add = int(param(ast, inst, "ADD")[1].value) if form == "route" else 0           # 64 bits for each region, that of region 0 lowest
        add = lambda i, base, add=add: (base + (add >> 64 * i)) % (1 << 64)             # noqa: E731
        regs = [] if form == "none" else [Region(*r, None if add(i, r[1]) == r[1] else add(i, r[1])) for i, r in enumerate(regions(ast, inst)) if r[0] != "OFF"]
        m = self.ir.maps[path] = LocalMap(path, form, sorted(regs, key=lambda r: r.base), 64)
        if form == "decode":
            self.decoder(m, self.nets.symbol(ports["addr"].internalSymbol))
            return
        acc = tuple(self.nets.symbol(ports["in" if form == "route" else "acc"].internalSymbol))
        if acc not in self.watched:
            self.error(f"{path}: its access does not come straight from a view")
            return
        m.link, m.bits = self.watched[acc]
        self.ir.links[m.link].maps.append(path)
        if form == "route":
            self.route(m, self.nets.symbol(ports["out"].internalSymbol), len(acc))

    def decoder(self, m, addr):
        """Ties it to a link if what it decodes is the address on the pins, lowest bit first, of a component it is inside of."""
        while addr and addr[-1] == 0:
            addr = addr[:-1]
        m.addr = show(addr)
        for net, seen in self.pins_of.items():
            for end, sig in seen:
                if addr and m.inst.startswith(end.inst + ".") and (end.role == "target" or end.outside and end.role == "initiator") \
                        and sig["addr"][:len(addr)] == addr:
                    if m.link not in (None, net):
                        self.error(f"{m.inst}: decodes the address of two links, {m.link} and {net}")
                        return
                    m.link, m.bits = net, len(addr)
        if m.link:
            self.ir.links[m.link].maps.append(m.inst)
            if any(r.kind == "ROUTE" for r in m.regions):
                self.error(f"{m.inst}: a decoder does not say where a ROUTE region leads")

    def route(self, m, out, w):
        box = m.inst.rsplit(".", 2)[0]
        for p in range(len(out) // w):
            if box in self.boxes:       # the library's own: it picks from the view of port p the accesses of one initiator
                net = self.view_out[f"{box}.m_port[{p}].view"].get(self.ir.links[m.link].dir)
            else:
                net = self.watched.get(tuple(out[p * w:(p + 1) * w]), (None,))[0]
            if net is None:
                self.error(f"{m.inst}: port {p} does not come straight from a view")
            m.outs.append(net)
        for r in m.regions:
            if r.port >= len(m.outs):
                self.error(f"{m.inst}: a region names port {r.port}, there are {len(m.outs)}")
        on = lambda net, role: {e.inst for e in self.ir.links[net].ends if e.role == role and not e.outside}    # noqa: E731
        both = on(m.link, "target").intersection(*(on(o, "initiator") for o in m.outs if o))
        if len(both) == 1:
            m.through = both.pop()
        else:
            self.error(f"{m.inst}: no single component is on its input and all its outputs")

    def crossbars(self):
        """The map of a crossbar takes the crossbar's own parameters. Where they differ, the map describes another crossbar."""
        values = lambda inst: {p.name: int(p.value.value) for p in inst.body.parameters if p.kind == SK.Parameter and not p.isLocalParam}   # noqa: E731
        parts = {i.hierarchicalPath: i for i, _ in self.found}
        for path, box in self.boxes.items():
            for through in sorted({m.through for m in self.ir.maps.values() if m.through and m.inst.startswith(path + ".")}):
                real = values(parts[through])
                for name, said in values(box).items():
                    if name not in real:
                        self.error(f"{path}: {through} has no parameter {name} to compare with")
                    elif said != real[name]:
                        self.error(f"{path}: {name} is {said:#x}, but {real[name]:#x} in {through}")

    def complete(self):
        """Every end of a link must be spoken for, or the link have mmap_none. For a target, by a map with more than ANY in it. For an
        initiator, by a map of only ANY (what it is meant to use), or by a route it is the way out of. Outside initiators are not asked.
        If a register slice cuts the link in two, the target's map may be before the slice and the initiator's behind it."""
        passes = self.ir.passes()
        before = {m.outs[0]: net for net, m in passes.items()}
        only_any = lambda m: m.regions and all(r.kind == "ANY" for r in m.regions)      # noqa: E731
        maps = self.ir.maps
        routed = {(net, m.through) for m in maps.values() if m.form == "route" for net in m.outs}
        for link in self.ir.links.values():
            if link.tied_off:
                continue
            here, net = [maps[m] for m in link.maps], link.net
            for _ in before:                                            # no more steps than there are slices, even in a loop
                net = before.get(net)
                here += [maps[m] for m in self.ir.links[net].maps if maps[m] is not passes[net]] if net else []
            behind = lambda bits: [maps[m] for n in self.ir.chain(link.net, bits) for m in self.ir.links[n].maps]     # noqa: E731
            what = "writes" if link.dir == "wr" else "reads"
            none = any(m.form == "none" for m in here + behind(0))
            meant = [m for m in here if only_any(m)]
            targets = [e for e in link.ends if e.role == "target"]
            if link.ends and not none and len(meant) == len(here) and (targets or not here):
                self.error(f"{' and '.join(f'{e.inst}.{e.pins}' for e in targets or link.ends)}: no map and no mmap_none for {what} ({link.net})")
            for e in link.ends:
                if e.role == "initiator" and not (e.outside or none or any(map(only_any, behind(e.bits))) or (link.net, e.inst) in routed):
                    self.error(f"{e.inst}.{e.pins}: nothing says which addresses its {what} are meant to use ({link.net})")
            both = [m for m in here if m is not passes.get(link.net)]
            if len(both) > 1 and any(m.form == "none" for m in both):
                self.error(f"{link.net}: has mmap_none and also a map: {', '.join(m.inst for m in both)}")


def extract(files, top, defines=(), params=(), edit=None):
    """The local maps below module `top`. defines, params: "NAME" or "NAME=VALUE". edit: {file name: fn(text) -> text}, for mutants."""
    o = ast.CompilationOptions()
    o.topModules = {top}
    o.paramOverrides = list(params)
    o.defaultTimeScale = pyslang.TimeScale.fromString("1ns/1ps")       # some files give one, some not; it does not matter here
    c = ast.Compilation(pyslang.Bag([o]))
    head = "".join(f"`define {d.replace('=', ' ', 1)}\n" for d in defines)
    for f in map(Path, files):
        text = f.read_text()
        if edit and f.name in edit:
            text = edit[f.name](text)
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(head + text, f.name))
    errs = [d for d in c.getAllDiagnostics() if d.isError()]
    if errs:
        raise RuntimeError(f"slang: {', '.join(sorted({str(d.code) for d in errs}))}")
    return Extractor(next(i for i in c.getRoot().topInstances if i.name == top)).ir


def arguments(doc):
    """The local maps of the design on the command line."""
    p = argparse.ArgumentParser(description=doc.split("\n")[0])
    p.add_argument("--top", required=True)
    p.add_argument("-D", action="append", default=[], metavar="NAME[=VALUE]")
    p.add_argument("-G", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("files", nargs="+")
    a = p.parse_args()
    return extract(a.files, a.top, a.D, a.G)


def main():
    ir = arguments(__doc__)
    print(ir.dump())
    return bool(ir.errors)


if __name__ == "__main__":
    sys.exit(main())
