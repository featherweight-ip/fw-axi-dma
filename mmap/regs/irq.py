"""Can the interrupt still be high after the handler's clearing write is answered? Asked of the lifted model of `dma_regs_core`.

One clock cycle of the lifted model becomes a z3 formula: every `next` value over the values before the edge. Taken from the IR: the actions,
their guards, their order (the last write to a register wins), and the reset values. From the elaborated design, because the IR does not
have them: the numbers behind names such as STATUS, the fields of an item, and `irq`, which is an assignment outside the core.
Written here by hand: what a channel of rv_if.sv with room for one item does, and that the DMA ends each copy it was given once."""
from pathlib import Path

import pyslang
import z3
from fw.hdl.fe.sv.pform import _simple_type
from zuspec.fe.sv.module_mapper import ModuleMapper

ONE, ZERO = z3.BitVecVal(1, 1), z3.BitVecVal(0, 1)


def lift(files):
    """(IR of dma_regs_core, its instance, the instance of dma_regs, the compilation), from the elaborated design."""
    c = pyslang.ast.Compilation()
    for f in files:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(Path(f).read_text(), Path(f).name))
    top = next(i for i in c.getRoot().topInstances if i.name == "dma_regs")
    core = next(m for m in top.body if m.name == "core")
    mapper = ModuleMapper(_simple_type)
    ir = mapper.map(core)
    if ir is None:
        raise RuntimeError(f"{[e.message for e in mapper.reporter.errors][:3]}")
    return ir, core, top, c                                 # the instances live as long as the compilation


def true(v):
    return v != 0


def bit(b):
    return z3.If(b, ONE, ZERO)


def fit(v, bits):
    if isinstance(v, int):
        return z3.BitVecVal(v, bits)
    return z3.Extract(bits - 1, 0, v) if v.size() > bits else z3.ZeroExt(bits - v.size(), v) if v.size() < bits else v


class Model:
    """One cycle. `now` {name: variable}; `next` {name: formula over now and inputs}; `calls` {(channel, load|pop): when}; `fires` {action: when}."""

    def __init__(self, files):
        self.ir, self.core, self.top, self.compilation = lift(files)
        block = self.ir.proc_blocks[0]
        self.now, self.next, self.inputs, self.calls, self.loaded, self.fires, self.start = {}, {}, {}, {}, {}, {}, {}
        self.items = {e.name: self.item_fields(e.api_params["T"]) for e in self.ir.api_endpoints}
        actions = [s for s in block.body if type(s).__name__ != "StmtAnnAssign"]
        for s in block.body:
            if s not in actions:
                self.now[s.target.name] = z3.BitVec(s.target.name, s.ir_type.bits)
        self.next = dict(self.now)
        self.registers = list(self.now)
        used = {(p.path[0], p.method) for p in block.port_calls}
        self.consumed = [c for c in self.items if (c, "has") in used]
        self.produced = [c for c in self.items if (c, "room") in used]
        for c in self.consumed:
            self.now[f"{c}.has"] = z3.BitVec(f"{c}.has", 1)
            for f, bits in self.items[c].items():
                self.now[f"{c}.item{f}"] = z3.BitVec(f"{c}.item{f}", bits)
        for c in self.produced:
            self.now[f"{c}.room"] = z3.BitVec(f"{c}.room", 1)
        for s in actions:
            self.fires[s.pragmas["fw_action"]] = true(self.value(s.test, {}))
            self.run([s], z3.BoolVal(True), {})
        for s in block.reset_body:
            self.start[s.targets[0].name] = fit(self.value(s.value, {}), self.now[s.targets[0].name].size())
        if set(self.start) != set(self.registers):
            raise RuntimeError("a register without a reset value")
        self.channels()
        self.irq = self.irq_assign()

    # ---- from the elaborated design
    def item_fields(self, t):
        """{".field": bits} of a struct, in the order they are declared, or {"": bits}."""
        if hasattr(t, "bits"):
            return {"": t.bits}
        s = self.core.body.lookupName(t.ref_name).targetType.type.canonicalType
        return {f".{f.name}": f.type.bitWidth for f in s} if s.isStruct else {"": s.bitWidth}

    def irq_assign(self):
        found = [m.assignment for m in self.top.body if m.kind == pyslang.ast.SymbolKind.ContinuousAssign
                 and getattr(m.assignment.left, "symbol", None) is not None and m.assignment.left.symbol.name == "irq"]
        kinds = pyslang.ast.ExpressionKind

        def ev(x):
            if x.kind == kinds.Conversion:
                return ev(x.operand)
            if x.kind == kinds.BinaryOp and x.op == pyslang.ast.BinaryOperator.LogicalAnd:
                return z3.And(ev(x.left), ev(x.right))
            if x.kind == kinds.HierarchicalValue and x.symbol.hierarchicalPath == f"dma_regs.core.{x.symbol.name}":
                return true(self.now[x.symbol.name])
            raise NotImplementedError(f"irq: {x.kind}")
        assert len(found) == 1
        return ev(found[0].right)

    # ---- from the IR
    def value(self, x, local):
        kind = type(x).__name__
        if kind == "ExprConstant":
            return z3.BitVecVal(x.value, x.width) if x.width else x.value
        if kind == "ExprRefLocal":
            if x.name in local:
                return local[x.name]
            if x.name in self.now:
                return self.now[x.name]
            constant = self.core.body.lookupName(x.name)
            return z3.BitVecVal(int(constant.value.value), constant.type.bitWidth)
        if kind == "ExprBool":
            vs = [true(self.value(v, local)) for v in x.values]
            return bit({"And": z3.And, "Or": z3.Or}[x.op.name](*vs))
        if kind == "ExprUnary" and x.op.name == "Not":
            return bit(z3.Not(true(self.value(x.operand, local))))
        if kind == "ExprCompare" and len(x.ops) == 1:
            a, b = self.value(x.left, local), self.value(x.comparators[0], local)
            bits = max(v.size() for v in (a, b) if not isinstance(v, int))
            a, b = fit(a, bits), fit(b, bits)
            return bit({"Eq": a == b, "NotEq": a != b}[x.ops[0].name])
        if kind == "ExprIfExp":
            a, b = self.value(x.body, local), self.value(x.orelse, local)
            return z3.If(true(self.value(x.test, local)), a, b)
        if kind == "ExprConcat":
            return z3.Concat(*(self.value(v, local) for v in x.values))
        if kind in ("ExprSubscript", "ExprPartSelect"):
            low = self.value(x.slice if kind == "ExprSubscript" else x.base, local)
            low = low if isinstance(low, int) else z3.simplify(low).as_long()
            return z3.Extract(low + (1 if kind == "ExprSubscript" else x.width) - 1, low, self.value(x.value, local))
        if kind == "ExprStructLiteral":
            return {f".{f.name}": self.value(f.value, local) for f in x.fields}
        if kind == "ExprAttribute":
            return self.value(x.value, local)[f".{x.attr}"]
        if kind == "ExprCall" and x.func.attr in ("has", "room"):
            return self.now[f"{x.func.value.elements[0].name}.{x.func.attr}"]
        if kind == "ExprCall" and x.func.attr == "item":
            c = x.func.value.elements[0].name
            item = {f: self.now[f"{c}.item{f}"] for f in self.items[c]}
            return item[""] if "" in item else item
        raise NotImplementedError(f"expression {kind}")

    def run(self, stmts, path, local):
        for s in stmts:
            kind = type(s).__name__
            if kind == "StmtAnnAssign" and s.value is None:
                local[s.target.name] = z3.BitVec(f"unset {s.target.name}", s.ir_type.bits)
            elif kind == "StmtAssign" and len(s.targets) == 1:
                name = s.targets[0].name
                into = self.next if s.pragmas.get("nonblocking") else local
                into[name] = z3.If(path, fit(self.value(s.value, local), into[name].size()), into[name])
            elif kind == "StmtIf":
                test = true(self.value(s.test, local))
                self.run(s.body, z3.And(path, test), local)
                self.run(s.orelse, z3.And(path, z3.Not(test)), local)
            elif kind == "StmtExpr" and s.expr.func.attr in ("load", "pop"):
                c = s.expr.func.value.elements[0].name, s.expr.func.attr
                if c in self.calls:
                    raise NotImplementedError(f"{c} in two places")
                self.calls[c] = path
                self.loaded[c[0]] = [self.value(a, local) for a in s.expr.args]
            else:
                raise NotImplementedError(f"statement {kind}")

    # ---- by hand: rv_if.sv with BUF = 1 (a full buffer takes nothing, not even while it is emptied), and the DMA
    def channels(self):
        def new(name, bits=1):
            self.inputs[name] = z3.BitVec(name, bits)
            return self.inputs[name]
        for c in self.consumed:
            has, moves = self.now[f"{c}.has"], new(f"{c}.moves")
            self.start[f"{c}.has"] = ZERO
            self.next[f"{c}.has"] = z3.If(true(has), bit(z3.Not(self.calls[c, "pop"])), moves)
            for f, bits in self.items[c].items():
                item = self.now[f"{c}.item{f}"]
                self.next[f"{c}.item{f}"] = z3.If(z3.And(has == 0, moves == 1), new(f"{c}.new{f}", bits), item)
        for c in self.produced:
            self.start[f"{c}.room"] = ONE
            self.next[f"{c}.room"] = z3.If(true(self.now[f"{c}.room"]), bit(z3.Not(self.calls[c, "load"])), new(f"{c}.moves"))
        # owed: the DMA was given this half of a copy and has not reported its end. It reports only then.
        self.dma = []
        for side in ("rd", "wr"):
            owed = self.now[f"{side}.owed"] = z3.BitVec(f"{side}.owed", 1)
            ends = self.inputs[f"{side}_sts.moves"]
            self.start[f"{side}.owed"] = ZERO
            self.next[f"{side}.owed"] = z3.If(self.calls[f"{side}_desc", "load"], ONE, z3.If(true(ends), ZERO, owed))
            self.dma.append(z3.Implies(true(ends), true(owed)))

    def after(self, x):
        """x, a formula over `now`, after the edge."""
        return z3.substitute(x, *((v, self.next[n]) for n, v in self.now.items()))


def questions(m):
    """([(name, statement, does it hold, a counterexample)], a cycle in which irq stays high after a clear). Each is about one step from any state,
    reachable or not; "one copy" and "rule" are about a set of states which no step leaves. So they hold for runs of any length."""
    now, done, busy = m.now, true(m.now["done"]), true(m.now["busy"])
    reg = {n: int(m.core.body.lookupName(n).value.value) for n in ("STATUS",)}
    # The handler's write, as software sees it. That it is accepted is to be shown, not assumed.
    clear = z3.And(m.fires["write"], now["aw.item.hit"] == 1, now["aw.item.sel"] == reg["STATUS"], now["w.item.strb"] == 15,
                   z3.Extract(0, 0, now["w.item.data"]) == 1)
    finish, start = m.fires["finish"], m.calls["rd_desc", "load"]
    # busy: exactly one copy is out, and each half of it is either still owed or has arrived. Not busy: neither.
    one = z3.And(*(z3.If(busy, now[f"{s}.owed"] + now[f"{s}_sts.has"] == 1, z3.And(now[f"{s}.owed"] == 0, now[f"{s}_sts.has"] == 0))
                   for s in ("rd", "wr")))
    quiet = z3.And(one, z3.Not(done), z3.Not(busy))

    def always(*claim, given=()):
        s = z3.Solver()
        s.add(*m.dma, *given, z3.Not(z3.And(*claim)))
        if s.check() == z3.unsat:
            return True, ""
        cex = s.model()
        return False, ", ".join(f"{n}={cex[v]}" for n, v in now.items() if cex[v] is not None and v.size() == 1)
    begin = z3.And(*(now[n] == v for n, v in m.start.items()))
    irq, low = m.irq, lambda x: z3.Not(m.after(x))
    out = [
        ("clears", "the clearing write is answered OKAY, and irq is low from that edge on, unless a copy ends on the same edge",
         always(m.calls["b", "load"], m.loaded["b"][0] == 0, z3.Implies(z3.Not(finish), low(irq)), given=[clear])),
        ("rises", "done rises only when a copy ends", always(low(done), given=[z3.Not(done), z3.Not(finish)])),
        ("kept", "a copy that ends always sets done, also on the edge of a clearing write", always(m.after(done), given=[finish])),
        ("one copy", "the DMA has at most one copy, and has one exactly while busy is set",
         tuple(map(all, zip(*[(always(one, given=[begin])), (always(m.after(one), given=[one]))])))),
        ("rule", "cleared while no copy runs, irq stays low until software starts another copy",
         always(m.after(quiet), given=[one, z3.Or(quiet, z3.And(clear, z3.Not(busy))), z3.Not(start)])),
    ]
    out = [(n, text, ok, d if isinstance(d, str) else "") for n, text, (ok, d) in out]
    return out, z3.And(clear, finish, done, m.after(irq))


def first(m, goal, most=24):
    """The shortest run from reset to a cycle where `goal` holds: [{name: value}] per cycle, or None."""
    s = z3.Solver()
    names = {**m.now, **m.inputs}

    def at(x, t):
        return z3.substitute(x, *((v, z3.BitVec(f"{n}@{t}", v.size())) for n, v in names.items()))
    s.add(*(at(m.now[n] == v, 0) for n, v in m.start.items()))
    for t in range(most):
        s.add(*(at(a, t) for a in m.dma))
        if s.check(at(goal, t)) == z3.sat:
            w = s.model()
            return [{n: w.eval(at(v, u), model_completion=True).as_long() for n, v in names.items()} for u in range(t + 1)]
        s.add(*(z3.BitVec(f"{n}@{t + 1}", v.size()) == at(m.next[n], t) for n, v in m.now.items()))
    return None


def story(m, run):
    """What happens in a run, one line per cycle in which an action fires."""
    regs = {int(m.core.body.lookupName(n).value.value): n for n in ("SRC", "DST", "LEN", "START", "STATUS", "IRQ_EN")}
    lines = []
    for t, v in enumerate(run):
        at = [(var, z3.BitVecVal(v[n], var.size())) for n, var in m.now.items()]
        on = [a for a, when in m.fires.items() if z3.is_true(z3.simplify(z3.substitute(when, *at)))]
        what = [f"write {regs.get(v['aw.item.sel'], '?')} = {v['w.item.data']:#x}" if a == "write" else a for a in on if a != "read"]
        if what:
            lines.append(f"{t:3}  {'; '.join(what)}")
    return lines


def follows(m, rows):
    """Holds the model against a simulation, `rows` [{name: value}] of `now`, inputs and irq in each cycle: the first difference, or None."""
    every = {n: v for n, v in {**m.now, **m.inputs}.items() if n in rows[0]}
    then = {n: z3.BitVec(f"{n} then", m.now[n].size()) for n in m.next if n in every}
    # An item is defined only while there is one.
    same = {n: z3.Or(m.next[n] == v, then[n.split(".")[0] + ".has"] == 0) if ".item" in n else m.next[n] == v for n, v in then.items()}
    same["irq"] = m.irq == (z3.BitVec("irq", 1) == 1)
    whole, seen = z3.And(*same.values()), set()
    for t, (a, b) in enumerate(zip(rows, rows[1:])):
        key = *a.values(), *b.values()
        if key in seen:
            continue
        seen.add(key)
        at = [(z3.BitVec("irq", 1), z3.BitVecVal(a["irq"], 1)), *((v, z3.BitVecVal(a[n], v.size())) for n, v in every.items()),
              *((v, z3.BitVecVal(b[n], v.size())) for n, v in then.items())]
        if not z3.is_true(z3.simplify(z3.substitute(whole, *at))):
            return f"cycle {t}: {[n for n, x in same.items() if not z3.is_true(z3.simplify(z3.substitute(x, *at)))]}"
    return None
