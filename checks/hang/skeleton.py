"""Module IR (zuspec-fe-sv ModuleMapper) -> skeleton: its sites, what each site needs, and which site can follow which.

A site is one point where the module moves items: a P-form get/put call, or a G-form action (one site per way its
channel operations can turn out, so `beat` with and without ent.load are two sites). Both forms give the same thing:

  Site(name, ops={(port, 'in'|'out')}, needs={(port, 'has'|'room')})    preds[site] = sites that can come just before
  `None` in preds: the site can be the first.
Actions that can be enabled together (overlap) have no "just before"; there preds[site] = the sites that can enable it,
allowed only if the overlapping actions do not touch each other's registers or channels (interference() below).

P-form: read from the control flow; branch conditions are ignored, so more paths than the module has.
G-form: from z3, one action at a time (facts() below). Anything not modelled (item data, function results, arithmetic
inside comparisons) is an arbitrary value, so more behaviours than the module has, never fewer."""
import dataclasses as dc
import itertools
import re
import subprocess

W = 64


def sort(v):
    """State is 64-bit vectors; the counts of items moved wrap at 8 bits (only small differences are used)."""
    return "(_ BitVec 8)" if v.endswith(".n") else f"(_ BitVec {W})"


@dc.dataclass(frozen=True)
class Site:
    name: str
    ops: frozenset
    needs: frozenset
    blocking: bool          # P-form call: with BUF 0 a put waits for its own item


@dc.dataclass
class Skeleton:
    form: str
    sites: list
    preds: dict
    facts: list
    overlap: set = dc.field(default_factory=set)    # pairs of sites that can be enabled together
    diff: object = None                             # overlap only: diff(index, ports) -> {port: {site: (lo, hi)} or None};
                                                    # index: a port, or "<action>()"
    known: dict = dc.field(default_factory=dict)    # index -> diff(index)


class Unsupported(Exception):
    pass


def kind(x):
    return type(x).__name__


def port_call(x):
    """(port, method, args) of a call on a channel port, or None."""
    if kind(x) == "ExprAwait":
        x = x.value
    if kind(x) == "ExprCall" and kind(x.func) == "ExprAttribute" and kind(x.func.value) == "ExprHierarchical" \
            and len(x.func.value.elements) == 1:
        return x.func.value.elements[0].name, x.func.attr, x.args
    return None


def walk(x):
    yield x
    if isinstance(x, (list, tuple)):
        for y in x:
            yield from walk(y)
    elif dc.is_dataclass(x):
        for f in dc.fields(x):
            v = getattr(x, f.name, None)
            if isinstance(v, (list, tuple)) or dc.is_dataclass(v):
                yield from walk(v)


# ------------------------------------------------------------------ P-form

def p_skeleton(blk):
    sites, preds, count = [], {}, {}

    def seq(stmts, last):
        for s in stmts:
            last = stmt(s, last)
        return last

    def stmt(s, last):
        k = kind(s)
        if k == "StmtIf":
            return seq(s.body, last) | seq(s.orelse, last)
        if k == "StmtWhile":
            for _ in range(2):                         # second pass adds the back edge
                n = dict(count)
                out = seq(s.body, last)
                if _ == 0:
                    count.clear(), count.update(n)
                last = last | out
            forever = kind(s.test) == "ExprConstant" and bool(s.test.value)
            return set() if forever else last
        if k in ("StmtFor", "StmtMatch", "StmtBreak", "StmtContinue", "StmtReturn"):
            raise Unsupported(f"P-form {k}")
        calls = [c for c in map(port_call, [x for x in walk(s) if kind(x) == "ExprCall"]) if c]
        for port, m, _a in calls:
            if m not in ("get", "put"):
                raise Unsupported(f"P-form call {port}.{m}")
            nm = names.setdefault(id(s), f"{port}.{m}" + (f"#{count.get((port, m), 0) + 1}"
                                                         if count.get((port, m)) else ""))
            count[(port, m)] = count.get((port, m), 0) + 1
            if nm not in preds:
                d = "in" if m == "get" else "out"
                sites.append(Site(nm, frozenset({(port, d)}),
                                  frozenset({(port, "has" if d == "in" else "room")}), True))
                preds[nm] = set()
            preds[nm] |= last
            last = {nm}
        return last

    names = {}
    seq(blk.body, {None})
    return Skeleton("P", sites, preds, [])


# ------------------------------------------------------------------ G-form

def neg(p):
    return p[1:] if p.startswith("!") else "!" + p


class Smt:
    def __init__(self):
        self.p = subprocess.Popen(["z3", "-in"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.queries = 0

    def sat(self, decls, asserts):
        self.queries += 1
        t = "(push)\n" + "".join(f"(declare-const |{n}| {s})\n" for n, s in decls.items()) \
            + "".join(f"(assert {a})\n" for a in asserts) + "(check-sat)\n(pop)\n"
        self.p.stdin.write(t)
        self.p.stdin.flush()
        r = self.p.stdout.readline().strip()
        if r not in ("sat", "unsat"):
            raise Unsupported(f"z3: {r}")
        return r == "sat"

    def broken(self, decls, asserts, exprs):
        """The exprs that are false in one state that the asserts allow and where some are; none if they always hold."""
        self.queries += 1
        n = [f"broken!{i}" for i in range(len(exprs))]
        self.p.stdin.write("(push)\n" + "".join(f"(declare-const |{v}| {s})\n" for v, s in decls.items())
                           + "".join(f"(define-fun {v} () Bool {e})\n" for v, e in zip(n, exprs))
                           + "".join(f"(assert {a})\n" for a in asserts)
                           + f"(assert (not (and true {' '.join(n)})))\n(check-sat)\n")
        self.p.stdin.flush()
        r, bad = self.p.stdout.readline().strip(), []
        if r == "sat":
            self.p.stdin.write(f"(get-value ({' '.join(n)}))\n(echo \"end\")\n")
            self.p.stdin.flush()
            t = "".join(iter(self.p.stdout.readline, "end\n"))
            val = dict(re.findall(r"\((broken!\d+) (true|false)\)", t))
            bad = [e for v, e in zip(n, exprs) if val.get(v) == "false"]
        if r not in ("sat", "unsat") or (r == "sat" and not bad):
            raise Unsupported(f"z3: {r}")
        self.p.stdin.write("(pop)\n")
        return bad


def b2v(b):
    return f"(ite {b} (_ bv1 {W}) (_ bv0 {W}))"


class Action:
    """Symbolic execution of one action from an arbitrary state."""

    def __init__(self, name, st, state, decls):
        self.name, self.state, self.decls = name, state, decls
        self.env, self.next, self.ops, self.atoms = {}, {}, [], {}
        self.guard = self.bool_(st.test)
        self.run(st.body, "true")
        for v in state:     # "<port>.n": items moved
            if v.endswith(".n"):
                mv = " ".join(c for c, q, _ in self.ops if q == v[:-2])
                self.next[v] = f"(bvadd |{v}| (ite (or false {mv}) (_ bv1 8) (_ bv0 8)))"
        for v in state:     # "<port>.held": an item was seen here and not popped since, so it is still there
            if v.endswith(".held"):
                p = v[:-5]
                pop = " ".join(c for c, q, d in self.ops if (q, d) == (p, "in"))
                seen = self.atoms.get((p, "has"), "false")
                self.next[v] = b2v(f"(and (or {seen} (= |{v}| (_ bv1 {W}))) (not (or false {pop})))")

    def fresh(self, sort=None):
        n = f"h{len(self.decls)}"
        self.decls[n] = sort or f"(_ BitVec {W})"
        return f"|{n}|"

    def atom(self, port, m):
        n = f"{port}.{m}"
        self.decls[n] = "Bool"
        self.atoms[(port, m)] = f"|{n}|"
        return f"|{n}|"

    def bool_(self, x):
        t, v = self.ev(x)[:2]
        return v if t == "b" else f"(distinct {v} (_ bv0 {W}))"

    def ev(self, x):
        """('b', smt) | ('v', smt, exact): exact = the value, else only its low bits are right."""
        k = kind(x)
        if k == "ExprConstant" and isinstance(x.value, bool):
            return "b", "true" if x.value else "false"
        if k == "ExprConstant" and isinstance(x.value, int) and 0 <= x.value < 1 << 32:
            return "v", f"(_ bv{x.value} {W})", True
        if k == "ExprRefLocal":
            if x.name in self.env:
                return self.env[x.name]
            if x.name in self.state:
                return "v", f"|{x.name}|", True
            return "v", self.fresh(), True
        c = port_call(x)
        if c and c[1] in ("has", "room"):
            return "b", self.atom(c[0], c[1])
        path, y = [], x
        while kind(y) == "ExprAttribute" and not port_call(y):
            path.append(y.attr)
            y = y.value
        c = port_call(y)
        if path and c and c[1] == "item":       # a field of the item at the head of a channel: arbitrary, but one value
            n = ".".join([c[0], "item"] + path[::-1])
            self.decls[n] = f"(_ BitVec {W})"
            return "v", f"|{n}|", True
        op = getattr(getattr(x, "op", None), "name", None)
        if k == "ExprUnary" and op == "Not":
            return "b", f"(not {self.bool_(x.operand)})"
        if k == "ExprBool":
            return "b", f"({op.lower()} " + " ".join(map(self.bool_, x.values)) + ")"
        if k == "ExprBin" and op in ("And", "Or"):
            return "b", f"({op.lower()} {self.bool_(x.lhs)} {self.bool_(x.rhs)})"
        if k == "ExprCompare" and len(x.ops) == 1:
            op, lhs, rhs = x.ops[0].name, x.left, x.comparators[0]
        elif k == "ExprBin":
            lhs, rhs = x.lhs, x.rhs
        if k in ("ExprBin", "ExprCompare"):
            cmp = {"Eq": "=", "NotEq": "distinct", "Lt": "bvult", "LtE": "bvule", "Gt": "bvugt", "GtE": "bvuge"}
            if op in cmp:
                a, b = self.val(lhs), self.val(rhs)
                return "b", f"({cmp[op]} {a[1]} {b[1]})" if a[2] and b[2] else self.fresh("Bool")
            if op in ("Add", "Sub"):
                return "v", f"({'bvadd' if op == 'Add' else 'bvsub'} {self.val(lhs)[1]} {self.val(rhs)[1]})", False
        if k == "ExprIfExp":
            a, b = self.val(x.body), self.val(x.orelse)
            return "v", f"(ite {self.bool_(x.test)} {a[1]} {b[1]})", a[2] and b[2]
        return "v", self.fresh(), True

    def val(self, x):
        r = self.ev(x)
        return ("v", b2v(r[1]), True) if r[0] == "b" else r

    def trunc(self, v, bits):
        if bits >= W:
            return v
        return f"((_ zero_extend {W - bits}) ((_ extract {bits - 1} 0) {v}))"

    def run(self, stmts, path):
        for s in stmts:
            k = kind(s)
            if k == "StmtIf":
                c = self.bool_(s.test)
                e0, n0 = dict(self.env), dict(self.next)
                self.run(s.body, f"(and {path} {c})")
                e1, n1 = self.env, self.next
                self.env, self.next = dict(e0), dict(n0)
                self.run(s.orelse, f"(and {path} (not {c}))")
                for v in set(e1) | set(self.env):
                    a, b = e1.get(v), self.env.get(v)
                    if a != b:
                        a, b = [("v", b2v(z[1]), True) if z and z[0] == "b" else z for z in (a, b)]
                        self.env[v] = ("v", f"(ite {c} {a[1]} {b[1]})", a[2] and b[2]) if a and b \
                            else ("v", self.fresh(), True)
                for v in set(n1) | set(self.next):
                    self.next[v] = f"(ite {c} {n1.get(v, f'|{v}|')} {self.next.get(v, f'|{v}|')})"
            elif k == "StmtAnnAssign":
                if s.value is not None:
                    self.env[s.target.name] = self.ev(s.value)
            elif k == "StmtAssign":
                t = s.targets[0]
                if kind(t) != "ExprRefLocal":
                    raise Unsupported(f"{self.name}: assignment to {kind(t)}")
                if s.pragmas.get("nonblocking"):
                    if t.name in self.state and self.state[t.name]:
                        self.next[t.name] = self.trunc(self.val(s.value)[1], self.state[t.name])
                    elif t.name in self.state:      # a struct: arbitrary after a write
                        self.next[t.name] = self.fresh()
                else:       # blocking: a local; its width is not tracked, so only exact values are kept
                    v = self.ev(s.value)
                    self.env[t.name] = v if v[0] == "b" or v[2] else ("v", self.fresh(), True)
            elif k == "StmtExpr" and port_call(s.expr):
                port, m, _ = port_call(s.expr)
                self.ops.append((path, port, {"load": "out", "pop": "in"}[m]))
            else:
                raise Unsupported(f"{self.name}: {k}")


def g_skeleton(blk):
    z = Smt()
    state = {}          # name -> width (None: a struct, not modelled)
    for s in blk.body:
        if kind(s) == "StmtAnnAssign":
            state[s.target.name] = getattr(s.ir_type, "bits", None)
    ins = sorted({c[0] for c in map(port_call, walk(blk.body)) if c and c[1] in ("has", "pop", "item")})
    state.update({f"{p}.held": 1 for p in ins})
    ports = sorted({c[0] for c in map(port_call, walk(blk.body)) if c})
    state.update({f"{p}.n": W for p in ports})
    base = {n: sort(n) for n in state}
    rng = [f"(bvult |{n}| (_ bv{1 << b} {W}))" for n, b in state.items() if b and b < W]
    acts = [Action(s.pragmas["fw_action"], s, state, dict(base)) for s in blk.body if kind(s) == "StmtIf"]
    # reset values
    init = [f"(= |{s.targets[0].name}| (_ bv{int(s.value.value)} {W}))" for s in blk.reset_body or []
            if kind(s) == "StmtAssign" and kind(s.value) == "ExprConstant" and state.get(s.targets[0].name)]

    init += [f"(= |{p}.held| (_ bv0 {W}))" for p in ins] + [f"(= |{p}.n| (_ bv0 8))" for p in ports]

    def nxt(a, e):      # e over the next state
        for v in sorted(state, key=len, reverse=True):
            e = e.replace(f"|{v}|", f"|{v}'|")
        return e

    def step(a):
        d = dict(a.decls)
        d.update({f"{v}'": sort(v) for v in state})
        return d, rng + [a.guard] + [f"(= |{v}'| {a.next.get(v, f'|{v}|')})" for v in state]

    # invariant: implications between 1-bit variables that hold at reset and that every action keeps (Houdini)
    # and "is zero" for registers that the module compares with 0
    zero = sorted({x.left.name for x in walk(blk.body) if kind(x) == "ExprCompare" and kind(x.left) == "ExprRefLocal"
                   and state.get(x.left.name) and state[x.left.name] > 1 and kind(x.comparators[0]) == "ExprConstant"
                   and x.comparators[0].value == 0}
                  | {x.lhs.name for x in walk(blk.body) if kind(x) == "ExprBin" and kind(x.lhs) == "ExprRefLocal"
                     and state.get(x.lhs.name) and state[x.lhs.name] > 1 and kind(x.rhs) == "ExprConstant"
                     and x.rhs.value == 0})
    one = [n for n, b in state.items() if b == 1] + [f"{n}==0" for n in zero]

    def lit(v, x):
        if v.endswith("==0"):
            return f"({'=' if x else 'distinct'} |{v[:-3]}| (_ bv0 {W}))"
        return f"(= |{v}| (_ bv{x} {W}))"

    cand = [(f"{'' if x else '!'}{a} => {'' if y else '!'}{b}", f"(=> {lit(a, x)} {lit(b, y)})")
            for a, b in itertools.permutations(one, 2) for x in (0, 1) for y in (0, 1)]
    cand += [(f"{'' if x else '!'}{a}", lit(a, x)) for a in one for x in (0, 1)]
    cand = [c for c in cand if not z.sat(base, rng + init + [f"(not {c[1]})"])]
    while True:
        bad = []
        for a in acts:
            d, t = step(a)
            left = [c for c in cand if c not in bad]
            if left and z.sat(d, t + [x[1] for x in cand] + ["(not (and " + " ".join(nxt(a, c[1]) for c in left) + "))"]):
                bad += [c for c in left if z.sat(d, t + [x[1] for x in cand] + [f"(not {nxt(a, c[1])})"])]
        if not bad:
            break
        cand = [c for c in cand if c not in bad]
    inv = [c[1] for c in cand]
    pretty = [c[0] for c in cand]
    pretty = [p for p in pretty if " => " in p and not any(p.split(" => ")[1] == q or p.split(" => ")[0] == neg(q)
                                                         for q in pretty if " => " not in q)] \
        + [p for p in pretty if " => " not in p]
    seen = []
    for p in pretty:            # drop contrapositives
        if " => " in p and " => ".join(neg(x) for x in reversed(p.split(" => "))) in seen:
            continue
        seen.append(p)
    pretty = seen

    # state-enabled: the guard with every channel ready
    def ready(a, e):
        for at in a.atoms.values():
            e = e.replace(at, "true")
        return e

    facts = []
    for a in acts:      # a channel can only delay an action
        if z.sat(a.decls, rng + inv + [a.guard, f"(not {ready(a, a.guard)})"]):
            raise Unsupported(f"{a.name}: enabled by the absence of an item or of room")
    allv = dict(base)
    en = {}
    for a in acts:
        e = ready(a, a.guard)
        for n in a.decls:
            if n not in base:
                allv[f"{a.name}:{n}"] = a.decls[n]
                e = e.replace(f"|{n}|", f"|{a.name}:{n}|")
        en[a.name] = e
    together = [(a, b) for a, b in itertools.combinations(acts, 2) if z.sat(allv, rng + inv + [en[a.name], en[b.name]])]
    for a, b in together:
        interference(blk, state, a.name, b.name)
    if together:
        facts.append("can be enabled together, and do not touch each other's registers or channels: "
                     + ", ".join(f"{a.name} and {b.name}" for a, b in together))
    else:
        facts.append("at most one action is ever enabled, so the module is one sequence of actions")
    if z.sat(allv, rng + inv + [f"(not {e})" for e in en.values()]):
        raise Unsupported("a state where no action is enabled whatever the channels do (a hang inside the module, "
                          "or an invariant this check does not find)")
    facts.append("some action is always enabled once its channels are ready, so the module waits only on channels")
    if pretty:
        facts.append("invariants: " + ", ".join(pretty))

    # sites: one per outcome of the conditions around channel operations
    sites, meta = [], {}
    for a in acts:
        conds = sorted({p for p, _, _ in a.ops if p != "true"})
        for vals in itertools.product((True, False), repeat=len(conds)):
            cond = [c if v else f"(not {c})" for c, v in zip(conds, vals)]
            if not z.sat(a.decls, rng + inv + [a.guard] + cond):
                continue
            tv = dict(zip(conds, vals), true=True)
            ops = [(p, d) for c, p, d in a.ops if tv[c]]
            if len(ops) != len(set(ops)):
                raise Unsupported(f"{a.name}: two operations on one channel")
            needs = {at for at, n in a.atoms.items() if not z.sat(a.decls, rng + inv + [a.guard, f"(not {n})"] + cond)}
            for p, d in ops:    # the G API's own rule, checked rather than assumed
                if (p, "has" if d == "in" else "room") in needs:
                    continue
                if d == "out" or z.sat(a.decls, rng + inv + [a.guard, f"(= |{p}.held| (_ bv0 {W}))"] + cond):
                    raise Unsupported(f"{a.name}: {p} used without has/room in the guard")
                facts.append(f"{a.name} pops {p} without testing has: safe, the item is still held")
            if z.sat(a.decls, rng + inv + cond + [ready(a, a.guard), f"(not {a.guard})"]
                     + [a.atoms[n] for n in needs]):    # a wait that holds only for some data would be missed
                raise Unsupported(f"{a.name}: waits on a channel only in some cases, not tied to its operations")
            nm = a.name + (("/" + "+".join(sorted(p for p, _ in ops))) if conds else "")
            s = Site(nm, frozenset(ops), frozenset(needs), False)
            if any(x.name == nm for x in sites):
                raise Unsupported(f"{a.name}: site name {nm} twice")
            sites.append(s)
            meta[nm] = (a, cond)

    if together:
        preds = enablers(z, sites, meta, state, base, rng, init, inv, ready, step, nxt)
        waits_end(z, acts, sites, meta, preds, allv, rng + inv, en)
        facts.append("a disabled action always has an enabled one behind it, through what can enable it")
        pairs = {frozenset((s.name, u.name)) for a, b in together for s in sites for u in sites
                 if meta[s.name][0] is a and meta[u.name][0] is b}
        facts.append(f"{z.queries} solver queries")
        flags = [v for v in one if any(f"|{v}|" in a.guard for ab in together for a in ab)]
        return Skeleton("G", sites, preds, facts, pairs,
                        lambda index, only=ports: differences(z, index, state, only, flags, one, lit, acts, sites, meta,
                                                              base, rng, init, inv, step, nxt))

    # order: b can come next after a
    def later(b, cond):  # b's site is what the module does next, over the next state, with its own fresh values
        a = b
        e = "(and " + " ".join([ready(a, x) for x in [a.guard] + cond]) + ")"
        d = {}
        for n in a.decls:
            if n not in base:
                d[f"N:{n}"] = a.decls[n]
                e = e.replace(f"|{n}|", f"|N:{n}|")
        return d, nxt(a, e)

    preds = {s.name: set() for s in sites}
    for t in sites:
        b, cb = meta[t.name]
        d2, e2 = later(b, cb)
        d0 = {n: v for n, v in d2.items()}
        d0.update({f"{v}'": sort(v) for v in state})
        d0.update(base)
        if z.sat(d0, rng + init + [f"(= |{v}'| |{v}|)" for v in state] + [e2]):
            preds[t.name].add(None)
        for s in sites:
            a, ca = meta[s.name]
            d, tr = step(a)
            d.update(d2)
            if z.sat(d, tr + inv + ca + [e2]):
                preds[t.name].add(s.name)
    facts.append(f"{z.queries} solver queries")
    z.p.stdin.close()
    z.p.wait()
    return Skeleton("G", sites, preds, facts)


def interference(blk, state, a, b):
    """Refuse two actions that can fire in the same cycle unless the order between them cannot matter: neither writes a
    register the other names, and they share a channel only to look at it, or one tests room where the other loads (then
    it acts as if it went first, and what it may wait for next is a channel wait, which the graph has)."""
    use = {}
    for s in blk.body:
        if kind(s) == "StmtIf" and s.pragmas["fw_action"] in (a, b):
            names = {x.name for x in walk(s) if kind(x) == "ExprRefLocal" and x.name in state}
            wr = {x.targets[0].name for x in walk(s) if kind(x) == "StmtAssign" and kind(x.targets[0]) == "ExprRefLocal"}
            calls = [c for c in map(port_call, walk(s)) if c]
            use[s.pragmas["fw_action"]] = (names, wr & set(state), {c[0] for c in calls if c[1] != "room"},
                                           {c[0] for c in calls if c[1] in ("load", "pop")},
                                           {c[0] for c in calls if c[1] == "room"})
    first = [bool(use[x][4] & use[y][3]) for x, y in ((a, b), (b, a))]
    for x, y in ((a, b), (b, a)):
        hit = (use[x][1] & use[y][0]) | (use[x][3] & use[y][2]) | (use[x][3] & use[y][4] if all(first) else set())
        if hit:
            raise Unsupported(f"{a} and {b} can be enabled together, and {x} changes {', '.join(sorted(hit))}, "
                              f"which {y} uses")


def renamed(a, e, tag, base):
    """e with a's arbitrary values renamed, and their declarations."""
    d = {}
    for n in a.decls:
        if n not in base:
            d[f"{tag}:{n}"] = a.decls[n]
            e = e.replace(f"|{n}|", f"|{tag}:{n}|")
    return d, e


def enablers(z, sites, meta, state, base, rng, init, inv, ready, step, nxt):
    """preds for overlapping actions. s waits for q if q can turn s on (s off before q, on after), and for itself if it
    can still be on after it fired."""
    on = {s.name: "(and " + " ".join(ready(meta[s.name][0], x) for x in [meta[s.name][0].guard] + meta[s.name][1]) + ")"
          for s in sites}
    preds = {}
    for t in sites:
        b = meta[t.name][0]
        d0, e0 = renamed(b, on[t.name], "B", base)
        d1, e1 = renamed(b, on[t.name], "N", base)
        e1 = nxt(b, e1)
        preds[t.name] = {None} if z.sat({**base, **d0}, rng + init + [e0]) else set()
        for s in sites:
            a, ca = meta[s.name]
            d, tr = step(a)
            off = [] if s.name == t.name else [f"(not {e0})"]
            if z.sat({**d, **d0, **d1}, tr + inv + ca + off + [e1]):
                preds[t.name].add(s.name)
    return preds


def waits_end(z, acts, sites, meta, preds, allv, ctx, en):
    """For every set of actions that can be the enabled ones: each other action is reached back from, through actions
    that can enable it, to an enabled one. So a stuck module is always stuck on a channel that the graph follows."""
    if len(acts) > 8:
        raise Unsupported("more than 8 overlapping actions")
    by = {a.name: {meta[q][0].name for s in sites if meta[s.name][0] is a for q in preds[s.name] if q} for a in acts}
    for vals in itertools.product((True, False), repeat=len(acts)):
        on = {a.name for a, v in zip(acts, vals) if v}
        if not z.sat(allv, ctx + [en[a.name] if a.name in on else f"(not {en[a.name]})" for a in acts]):
            continue
        for a in acts:
            seen, todo = {a.name}, [a.name]
            while todo and not seen & on:
                new = by[todo.pop()] - seen
                seen |= new
                todo += new
            if not seen & on:
                raise Unsupported(f"{a.name} can be disabled with nothing enabled that leads to it")


def differences(z, index, state, ports, flags, one, lit, acts, sites, meta, base, rng, init, inv, step, nxt):
    """For each port, the range of (items moved - items moved on `index`) after each site; None if not bounded by 2.
    The range is found by induction, from bounds that hold in every state or while one condition on the registers holds;
    if that is not enough, while two of `flags` have given values: the one-bit registers that the guards of overlapping
    actions read (a done bit each, say).
    An index "<action>()" counts how often that action fired."""
    if index.endswith("()"):
        n = f"{index}.n"
        state[n], base[n], init = W, sort(n), init + [f"(= |{n}| (_ bv0 8))"]
        for a in acts:
            a.decls[n] = sort(n)
            a.next[n] = f"(bvadd |{n}| (_ bv{int(index == a.name + '()')} 8))"
    both = [f"(and {lit(v, x)} {lit(u, y)})" for v, u in itertools.combinations(flags, 2)
            for x in (0, 1) for y in (0, 1)]
    both = [c for c in both if z.sat(base, rng + inv + [c])]
    conds = ["true"] + [lit(v, x) for v in one for x in (0, 1)]

    def bounds(val, conds):
        rel = [f"(bvule {val} (_ bv{8 + c} 8))" for c in range(-2, 3)] \
            + [f"(bvuge {val} (_ bv{8 + c} 8))" for c in range(-2, 3)]
        cand = [f"(=> {c} {r})" for r in rel for c in conds]
        while bad := z.broken(base, rng + init, cand):
            cand = [c for c in cand if c not in bad]
        before = None
        while before != cand:       # until every action keeps all that is left
            before = cand
            for a in acts:
                d, t = step(a)
                while bad := z.broken(d, t + inv + cand, [nxt(a, c) for c in cand]):
                    cand = [c for c in cand if nxt(a, c) not in bad]
        out = {}
        for s in sites:
            a, ca = meta[s.name]
            d, t = step(a)
            hit = [c for c in range(-4, 5) if z.sat(d, t + inv + cand + ca + [f"(= {nxt(a, val)} (_ bv{8 + c} 8))"])]
            if not hit or hit[0] < -2 or hit[-1] > 2:
                return None
            out[s.name] = (hit[0], hit[-1])
        return out

    val = lambda p: f"(bvadd (bvsub |{p}.n| |{index}.n|) (_ bv8 8))"        # 8 = no difference
    return {p: bounds(val(p), conds) or bounds(val(p), conds + both) for p in ports}


def skeleton(comp):
    b = comp.proc_blocks[0]
    return g_skeleton(b) if b.name == "actions" else p_skeleton(b)
