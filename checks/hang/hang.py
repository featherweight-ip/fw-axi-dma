#!/usr/bin/env python3
"""Can this engine hang? From its SystemVerilog source (P- or G-form) through Zuspec IR, plus AXI's rules.

Usage: run.sh [case ...]          (no argument: every case, against its expected verdict)
       hang.py [case ...] --with FILE ... [--aw N] [--dw N]
           the G-form cases with these files in place of the engine's files of the same name, mutants included (their
           edit is made on the new file). No case named: every G-form case that uses one of the files
README.md has the method and its limits."""
import argparse
import collections
import sys
import time
from functools import partial
from pathlib import Path

import yaml

from load import load
from mutate import mutate
from skeleton import Unsupported, skeleton

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent.parent / "model"
sys.path.append(str(MODEL.parent))
from chanlib import RV_IF  # noqa: E402
Edge = collections.namedtuple("Edge", "src dst lag hard why chan")      # lag = (transactions back, position back)
ANY = -10**6            # position lag: may be any item of the transaction, also a later one


def rates(sk, index):
    """For each channel port, the range of how many items it has moved minus how many `index` has, after each site; None
    when there is no small bound (not one item per index item)."""
    if sk.diff:
        if index not in sk.known:       # does not depend on the buffers
            sk.known[index] = sk.diff(index)
        return sk.known[index]
    out = {}
    ports = {p for s in sk.sites for p, _ in s.ops}
    site = {s.name: s for s in sk.sites}
    for p in ports:
        phi, todo, ok = {}, [], True
        delta = lambda s: sum(x == p for x, _ in s.ops) - sum(x == index for x, _ in s.ops)
        succ = collections.defaultdict(set)
        for t, ps in sk.preds.items():
            for q in ps:
                succ[q].add(t)
        for t in succ[None]:
            todo.append((t, delta(site[t])))
        while todo and ok:
            t, v = todo.pop()
            if t in phi:
                ok = phi[t] == (v, v)
                continue
            phi[t] = (v, v)
            todo += [(u, v + delta(site[u])) for u in succ[t]]
        out[p] = phi if ok else None
    return out


class Graph:
    """Events, and what each waits for. An event is indexed by a transaction number n, and by a position in the
    transaction when it happens many times in one. An edge with lag (d, j) says that event n, position k waits for the
    other event n - d, position k - j."""

    def __init__(self, sks, chans, proto, bind, bufs=None):
        self.edges, self.notes, self.many = [], [], set()
        self.sk, self.chans, self.bufs = sks, chans, bufs or {}
        pin = {bind[c.pin]: c for c in chans.values() if c.pin in bind}
        self.role = {c.name: r for r, c in pin.items()}
        self.groups = set(proto["groups"])
        for i, sk in self.sk.items():
            mine = {(c.prod if c.prod and c.prod[0] == i else c.cons)[1]: c for c in chans.values()
                    if (c.prod and c.prod[0] == i) or (c.cons and c.cons[0] == i)}
            self.module(i, sk, *self.index(i, sk, mine, proto.get("index")), mine)
        self.environment(proto, pin)

    def index(self, i, sk, mine, lead):
        """The channel whose items count this module's transactions, and whether its item opens or closes one: the
        protocol's transaction channel if the module has it; else a channel that opens or closes every round. If other
        actions may run before the protocol's item moves, its count says nothing about them: then an action that opens
        every transaction, if there is one."""
        ops = lambda s: {q for q, _ in s.ops}
        first = [s for s in sk.sites if None in sk.preds[s.name]]
        order = sorted(mine, key=lambda p: mine[p].pin is not None)       # channels between modules first
        apart = lambda p: not any(s.name in x for x in sk.overlap for s in sk.sites if p in ops(s))
        for p in order:
            if lead and self.role.get(mine[p].name) == lead:
                return (None if apart(p) else self.opener(sk, mine, p)) or p, "opens"
        for p in order:
            if apart(p) and all(p in ops(s) for s in first):
                return p, "opens"
        for p in order:
            me = {s.name for s in sk.sites if p in ops(s)}
            after = {s.name for s in sk.sites if me & sk.preds[s.name]}
            if apart(p) and me and after and after <= {s.name for s in first}:
                return p, "closes"
        raise Unsupported(f"{i}: no channel to count transactions by")

    @staticmethod
    def opener(sk, mine, lead):
        """An action that is never enabled together with another, and after which each `lead` item and each item to another
        module is the first of its kind: it opens the transaction they belong to. As "<action>()", or None."""
        own = [p for p, c in mine.items() if p == lead or c.pin is None]
        for a in dict.fromkeys(s.name.split("/")[0] for s in sk.sites):
            if any(n.split("/")[0] == a for x in sk.overlap for n in x):
                continue
            for p in own:
                phi = sk.diff(a + "()", [p])[p]
                if not phi or any(phi[s.name] != (0, 0) for s in sk.sites if any(q == p for q, _ in s.ops)):
                    break
            else:
                return a + "()"
        return None

    @staticmethod
    def reaches(sk, start, stop, goal):
        """From a site in start, can a site in goal come later without passing one in stop?"""
        seen, todo = set(), list(start)
        while todo:
            u = todo.pop()
            for t, ps in sk.preds.items():
                if u in ps:
                    if t in goal:
                        return True
                    if t not in seen and t not in stop:
                        seen.add(t)
                        todo.append(t)
        return False

    def add(self, src, dst, lag, hard, why, chan=None):
        self.edges.append(Edge(src, dst, lag, hard, why, chan))

    def cap(self, c):
        """(whole capacity, the producer's own buffer)"""
        if c.name in self.bufs:
            b = self.bufs[c.name]
            return (b if c.put_task else 0) + (b if c.get_task else 0) + (1 if hasattr(c, "slot") else 0), b
        return c.cap, c.buf

    def module(self, i, sk, index, how, mine):
        phi = rates(sk, index)
        has = lambda p: {s.name for s in sk.sites if any(q == p for q, _ in s.ops)}
        lead = has(index) or {s.name for s in sk.sites if s.name.split("/")[0] + "()" == index}
        if how == "closes":         # the closing item belongs to the transaction it ends, not to the next one
            phi = {p: f and {s: (a - (s not in lead), b - (s not in lead)) for s, (a, b) in f.items()}
                   for p, f in phi.items()}
        grouped = [p for p, c in mine.items() if self.role.get(c.name) in self.groups and phi.get(p) is None]
        for p, c in mine.items():       # transaction numbers must mean the same thing in every module
            f = phi.get(p)
            if c.pin is None and f is None:
                raise Unsupported(f"{i}: {p} does not move one item per {index} item")
            if c.pin is None and grouped and any(f[s] != (0, 0) for s in has(p)):
                raise Unsupported(f"{i}: {p} and {', '.join(grouped)} may belong to different transactions")
        for p in grouped:
            self.notes.append((i, p, index, self.reaches(sk, lead, has(p), lead)))
        for s in sk.sites:
            me, start = (f"{i}.{s.name}", "done"), (f"{i}.{s.name}", "start")
            # a position in the transaction: the site repeats in one, or its item does (the last beat has the last one)
            if self.reaches(sk, {s.name} - lead, lead, {s.name}) or any(phi.get(p) is None for p, _ in s.ops):
                self.many |= {me, start}
            self.add(me, start, (0, 0), False, "")
            for q in sk.preds[s.name]:
                if q is not None:
                    adv = int((s.name if how == "opens" else q) in lead)
                    self.add(start, (f"{i}.{q}", "done"), (adv, 0), False, "comes after")
            for p, what in s.needs:
                c = mine[p]
                own = any(x == p for x, _ in s.ops)
                f = phi.get(p)
                # item number, relative to the transaction; the latest it can be
                n = None if f is None else f[s.name][1] + (0 if own else 1)
                whole, buf = self.cap(c)
                if what == "has":
                    self.add(me, (c.name, "offered"), (0 if n is None else -n, 0), c.pin is None, "needs an item on", c)
                elif c.pin is not None:
                    if buf == 0 and s.blocking:
                        self.add(me, (c.name, "taken"), (0 if n is None else -n, 0), False, "put returns when taken:", c)
                    else:
                        self.add(me, (c.name, "taken"), (0 if n is None else buf - n, 0), False,
                                 f"needs room (buffer {buf}) on", c)
                else:
                    self.add(me, (c.name, "taken"), (0 if n is None else whole - n, 0), True,
                             f"needs room (capacity {whole}) on", c)
            for p, d in s.ops:
                c, f = mine[p], phi.get(p)
                lag = 0 if f is None else f[s.name][0]
                whole, buf = self.cap(c)
                early = s.blocking and (buf == 0 if d == "out" else whole == 0)
                ev = "offered" if d == "out" else "taken"
                if f is None:
                    self.many |= {(c.name, "offered"), (c.name, "taken")}
                self.add((c.name, ev), start if early else me, (lag, 0), c.pin is None, "is made by", c)
        for c in mine.values():
            if c.pin is not None and c.prod:
                self.add((c.name, "taken"), (c.name, "offered"), (0, 0), False, "needs it offered:", c)

    def assumed(self):
        """What the verdict takes from outside the graph: items of one transaction agree between modules."""
        one = lambda x: x if x.endswith("()") else f"{x} item"
        out = [f"{i}: every {one(x)} has at least one {p} item" for i, p, x, skip in self.notes if skip]
        g = sorted({f"{i}.{p}" for i, p, _, _ in self.notes})
        return out + ([f"{' and '.join(g)}: the items of one transaction belong together (as many beats taken as asked)"]
                      if len(g) > 1 else [])

    def environment(self, proto, pin):
        for r in proto["environment"]:
            a, b = r["event"].split("."), r["may_wait_for"].split(".")
            if a[0] in pin and b[0] in pin:
                self.add((pin[a[0]].name, a[1]), (pin[b[0]].name, b[1]), tuple(r.get("back", (0, 0))), True,
                         f"AXI, {r['id']}:", pin[a[0]])
        # an event that happens once per transaction may wait for any of the many of another kind
        self.edges = [e._replace(lag=(e.lag[0], ANY)) if e.dst in self.many and e.src not in self.many else e
                      for e in self.edges]

    def cycle(self):
        """A shortest cycle that never reaches an earlier transaction, or None. Cycles inside one module are not
        counted: they only go back along its own order of actions."""
        out = collections.defaultdict(list)
        for e in self.edges:
            out[e.src].append(e)
        best = None
        for h in (e for e in self.edges if e.hard):
            dist = {h.dst: ((0, 0), 0, None)}           # (lag, length, how: (edge, the entry before))
            todo = [h.dst]
            for _ in range(2 * len(out) + 2):           # Bellman-Ford on (lag, length)
                nxt = []
                for u in todo:
                    for e in out[u] if u != h.src else ():      # there, the cycle is closed
                        d = (plus(dist[u][0], e.lag), dist[u][1] + 1)
                        if e.dst not in dist or d < dist[e.dst][:2]:
                            dist[e.dst] = d + ((e, dist[u]),)
                            nxt.append(e.dst)
                todo = list(dict.fromkeys(nxt))
                if not todo:
                    break
            if todo:
                raise Unsupported("an event would wait for a later transaction")
            if h.src in dist and plus(dist[h.src][0], h.lag) <= (0, 0):
                path, at = [], dist[h.src]
                while at[2]:
                    path.append(at[2][0])
                    at = at[2][1]
                path = [h] + path[::-1]
                if best is None or len(path) < len(best):
                    best = path
        return best


def plus(a, b):
    return a[0] + b[0], max(a[1] + b[1], ANY)       # ANY stays ANY


WR = dict(top="wr_eng_top", mods=["wr_eng", "wr_sts_chan", "wr_sts"], bind={"e_aw": "AW", "e_w": "W", "s_b": "B"})
RD = dict(top="rd_eng_top", mods=["rd_addr", "rd_cmd_chan", "rd_data"], bind={"a_ar": "AR", "d_r": "R"})


def graph(sks, chans, top, bufs=None):
    """The waits of a whole engine, from the skeleton of each instance: `.cycle()` is the verdict. rules/check.py uses it."""
    proto = yaml.safe_load((HERE / "axi_depends.yaml").read_text())["read" if top == RD["top"] else "write"]
    return Graph(sks, chans, proto, next(k["bind"] for k in (RD, WR) if k["top"] == top), bufs)


CASES = {}


def case(name, expect, doc, **kw):
    CASES[name] = dict(expect=expect, doc=doc, **kw)


case("p-buf0", "hang", "P-form write engine, no channel buffers", src="pform", buf=0, **WR)
case("p-buf1", "live", "the same source, one buffer entry per side", src="pform", buf=1, **WR)
case("g-buf1", "live", "G-form write engine", src="gform", buf=1, **WR)
case("g-mut-buf1", "hang", "G-form mutant: a W beat also waits for room on AW", src="gform", buf=1,
     edit={"wr_eng.sv": partial(mutate, "mut")}, **WR)
case("g-mut-buf2", "live", "the same mutant with two buffer entries", src="gform", buf=2,
     edit={"wr_eng.sv": partial(mutate, "mut")}, **WR)


case("g-unal", "live", "G-form write engine, unaligned transfers", src="gform", buf=1, unal=1, **WR)
case("rd", "live", "G-form read engine: the command and the ARs overlap", src="gform", buf=1, **RD)
case("rd-unal", "live", "the same, unaligned transfers", src="gform", buf=1, unal=1, **RD)
case("rd-p-buf0", "live", "P-form read engine, no channel buffers", src="pform", buf=0, **RD)
case("rd-p-buf1", "live", "the same source, one buffer entry per side", src="pform", buf=1, **RD)
case("rd-mut-last", "hang", "G-form mutant: the command is sent after the last AR", src="gform", buf=1,
     edit={"rd_addr.sv": partial(mutate, "rd-last")}, **RD)
case("rd-mut-room", "hang", "G-form mutant: the command also waits for room on AR (still overlapping)", src="gform",
     buf=1, edit={"rd_addr.sv": partial(mutate, "rd-room")}, **RD)
case("rd-mut-pace", "hang", "G-form mutant: the command waits until the ARs are ahead (overlapping)", src="gform",
     buf=1, edit={"rd_addr.sv": partial(mutate, "rd-pace")}, **RD)


def read(k, swap=None, defines=None):
    """swap: {file name: path}, used in place of the case's own file of that name."""
    d = MODEL / k["src"]
    files = [RV_IF, MODEL / f"{k['top']}_types_pkg.sv"] + [
        (swap or {}).get(f"{m}.sv", d / f"{m}.sv") for m in k["mods"] + [k["top"]]]
    return load(files, k["top"], {"RV_BUF": k["buf"], **({"UNAL": 1} if k.get("unal") else {}), **(defines or {})}, k.get("edit"))


def show(e, g):
    def ev(x):
        a, b = x
        if a in g.chans:
            return f"{g.role.get(a, a)} item {b}"
        return a if b == "done" else f"{a} (start)"
    return f"{ev(e.src):28} {e.why} {ev(e.dst)}" + (f"   [{e.lag[0]} back]" if e.lag[0] else "") \
        + ("   [burst before]" if e.lag[1] > 0 else "   [any of them]" if e.lag[1] == ANY else "")


def run(name, verbose=True, swap=None, defines=None):
    k = CASES[name]
    comps, chans = read(k, swap, defines)
    t = time.time()
    try:
        sks = {i: skeleton(c) for i, c in comps.items()}
        g = graph(sks, chans, k["top"])
    except Unsupported as e:
        print(f"\n== {name}: {k['doc']}\n   REFUSED: {e}{'' if k['expect'] == 'refused' else '   UNEXPECTED'}")
        return k["expect"] == "refused"
    cyc = g.cycle()
    dt = time.time() - t
    got = "hang" if cyc else "live"
    print(f"\n== {name}: {k['doc']}\n   {'POSSIBLE HANG' if cyc else 'no wait cycle'}"
          f"   ({len(g.edges)} edges, {dt * 1000:.0f} ms){'' if got == k['expect'] else '   UNEXPECTED'}")
    if verbose:
        for i, sk in g.sk.items():
            print(f"   {i} ({sk.form}-form): " + "; ".join(
                f"{s.name} {'enabled by' if sk.overlap else 'after'} {{{', '.join(sorted(str(p or 'reset') for p in sk.preds[s.name]))}}}" for s in sk.sites))
            for f in sk.facts:
                print(f"      derived: {f}")
        for n in g.assumed():
            print(f"   assumed, not derived: {n}")
    if cyc:
        for e in cyc:
            print("     " + show(e, g))
        fixes = []
        for c in {e.chan.name: e.chan for e in cyc if e.chan is not None and e.chan.prod}.values():
            for b in range(g.cap(c)[1] + 1, 9):
                if graph(sks, chans, k["top"], {c.name: b}).cycle() is None:
                    fixes.append(f"buffer {b} on {g.role.get(c.name, c.name)}")
                    break
        print("   removed by: " + ("; or ".join(fixes) or "no single buffer up to 8"))
    return got == k["expect"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cases", nargs="*", metavar="case")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--with", dest="swap", nargs="+", type=Path, default=[], metavar="FILE")
    ap.add_argument("--aw", type=int)
    ap.add_argument("--dw", type=int)
    a = ap.parse_args()
    if a.list:
        sys.exit(print("\n".join(CASES)))
    swap = {f.name: f for f in a.swap}
    if len(swap) != len(a.swap):
        ap.error("--with: two files have the same name")
    uses = {n: {f"{m}.sv" for m in k["mods"] + [k["top"]]} & swap.keys() if k["src"] == "gform" else set()
            for n, k in CASES.items()}
    names = a.cases or [n for n in CASES if uses[n] or not swap]
    if bad := [n for n in names if n not in CASES]:
        ap.error(f"no case {', '.join(bad)}")
    if swap and (bad := [n for n in names if not uses[n]]):
        ap.error(f"--with changes nothing in {', '.join(bad)}")
    if unused := swap.keys() - set().union(*(uses[n] for n in names)):
        ap.error(f"--with: no case here uses {', '.join(sorted(unused))}")
    defines = {k: v for k, v in (("AW", a.aw), ("DW", a.dw)) if v}
    ok = [run(n, swap=swap, defines=defines) for n in names]
    print(f"\n{sum(ok)}/{len(ok)} as expected")
    sys.exit(0 if all(ok) else 1)
