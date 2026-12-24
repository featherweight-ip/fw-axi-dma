#!/usr/bin/env python3
"""Check one rule on one source file: does it match, do its conditions hold, is it proved, what does it change, can it hang?

Usage: check.py <rule folder> <file.sv> [--at ACTION|LINE|CHANNEL] [--set K=V ...] [-D NAME=V ...] [-o out.sv]
Exit: 0 every match accepted, 1 a match refused, 2 no match. README.md has the format."""
import argparse
import dataclasses as dc
import importlib.util
import itertools
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "checks/hang"), str(ROOT)]

import hang                                                 # noqa: E402
import pyslang                                              # noqa: E402
from chanlib import RV_IF                                   # noqa: E402
from load import load, top_instance                         # noqa: E402
from match import fill, find                                # noqa: E402
from skeleton import Unsupported, skeleton                  # noqa: E402

PROVED, BOUNDED, FAILED, UNKNOWN = "proved", "bounded", "failed", "unknown"


# ---------------------------------------------------------------- what a rule.py uses

@dc.dataclass
class Cond:
    text: str
    ok: object              # True, False, or None: not decided (refuses the rule, like False)
    why: str = ""
    declared: bool = False  # nobody checked it: printed again under "assumed"


@dc.dataclass
class Proof:
    status: str             # PROVED | BOUNDED | FAILED | UNKNOWN; only PROVED accepts
    what: str               # the statement, in one sentence
    detail: str = ""        # the counterexample, the bound, or the reason


@dc.dataclass
class Site:
    """One match: its text, the rule's parameters, and the elaborated design around it."""
    match: object
    params: dict
    bind: dict              # name -> text, with the parameters and what rule.bind() adds
    before: str
    after: str
    widths: dict            # name -> (bits, signed) for each $x that is an expression
    design: object = None   # the Design it was found in


def prove_comb(site, out, inputs, assume="1"):
    """before.sv and after.sv, as they stand, give $out the same value. Each input is an arbitrary value of the width it
    has in the design; `assume` is a condition over the inputs."""
    names = {**site.bind, **{i: f"i_{i}" for i in inputs}}
    side = lambda text, r: fill(text, {**names, out: r}, avoid=" ".join(map(str, names.values())))
    decl = lambda n, w: f"bit {'signed ' if w[1] else ''}[{w[0] - 1}:0] {n}"
    ports = ", ".join("input " + decl(f"i_{i}", site.widths[i]) for i in inputs)
    asm = fill(assume, names)
    sv = f"""module m({ports}, output bit ok, output bit asm);
  {decl('r1', site.widths[out])}; {decl('r2', site.widths[out])};
  always_comb begin {side(site.before, 'r1')} end
  always_comb begin {side(site.after, 'r2')} end
  assign asm = {asm};  assign ok = !asm || r1 == r2;
endmodule
"""
    show = ",".join(f"i_{i}" for i in inputs)
    what = "for every " + ", ".join(f"{site.widths[i][0]}-bit ${i}" for i in inputs) \
        + (f" with {fill(assume, {**names, **{i: '$' + i for i in inputs}})}" if assume != "1" else "") \
        + f", ${out} gets the same value"
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "m.sv").write_text(sv)
        try:
            r = subprocess.run(["yosys", "-Q", "-p", "read_slang m.sv --top m; prep -top m; "
                                f"sat -set asm 1 -show asm; log MARK; sat -prove ok 1 -show {show}"],
                               cwd=d, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return Proof(UNKNOWN, what, "yosys: no answer in 300 s")
    can, _, log = r.stdout.partition("MARK\n")
    if "SAT solving finished - model found" not in can:
        return Proof(UNKNOWN, what, "no input meets the assumption, or yosys stopped: " + (r.stdout + r.stderr)[-400:])
    if "no model found: SUCCESS" in log:
        return Proof(PROVED, what, "yosys sat")
    if "model found: FAIL" in log:
        cex = re.findall(r"\\i_(\w+)\s+\S+\s+\S+\s+([01]+)\s*$", log, re.M)
        return Proof(FAILED, what, "counterexample: " + ", ".join(f"${n} = 0x{int(v, 2):x}" for n, v in cex))
    return Proof(UNKNOWN, what, (log + r.stderr)[-400:])


# The registers go before async2sync, which samples each assertion through a flop of its own: those become wires. @see is
# the flop that only shows a value. A constant x becomes free too: sat would read it as 0.
AT_YS = """read_slang -DFORMAL -DRV_IF_NO_ASSERT {defines} {files} --top {top}
prep -flatten; memory; dffunmap
select -set see w:*{see}* %ci2 t:$dff %i
select -set regs t:$*ff t:$*ffe t:$*ffsr t:$*ffsre t:$*ffce t:$*latch t:$*latchsr
delete @regs @see %d
setundef -undriven -anyseq; delete t:$anyseq
async2sync; chformal -lower; setattr -unset init w:*
log KEPT
select -assert-min 1 t:$assert */*{reach} %i
log BOTH
select -assert-min 1 t:$assert */*{bound} %i
select -set see w:*{see}* %ci2 t:$dff %i
design -save shown
delete @see
techmap -map wire.v
opt_clean -purge
design -save free
delete t:$assert */*{reach} %d
log REACH
sat -prove-asserts
design -load free
delete t:$assert */*{bound} %d
log BOUND
sat -prove-asserts
design -load shown
delete t:$assert */*{bound} %d
techmap -map wire.v
log SHOWN
sat -prove-asserts -show-public
"""
WIRE_V = r"""module \$dff (CLK, D, Q);
parameter WIDTH = 0; parameter CLK_POLARITY = 0;
input CLK; input [WIDTH-1:0] D; output [WIDTH-1:0] Q; assign Q = D;
endmodule
"""


def prove_at(site, cond):
    """`cond`, a condition over the $x, holds whenever the design reaches the match. It is asserted just before the match in
    the module's own text, and yosys reads the whole engine. Every register, buffer and pin is free: one step from any
    state, so there is no depth and no invariant, and a counterexample may start in a state the engine never reaches."""
    d, m = site.design, site.match
    names = [n for n in m.bind if re.search(rf"\${n}\b", cond)]
    see, now, bound, reach = (fill(f"$new.{x}", {}, avoid=d.text) for x in ("see", "now", "at_bound", "at_reach"))
    what = f"{fill(cond, {**site.params, **{n: '$' + n for n in names}})} whenever {m.action or 'the match'} is reached"
    vec = {n: f"bit [{site.widths[n][0] - 1}:0]" for n in names}
    pre = [f"(* keep *) static {v} {see}_{n};" for n, v in vec.items()] \
        + [f"automatic {v} {now}_{n} = {m.bind[n]};" for n, v in vec.items()] \
        + [f"{see}_{n} <= {now}_{n};" for n in names] \
        + [f"{bound}: assert ({fill(cond, {**site.params, **{n: f'{now}_{n}' for n in names}})}); {reach}: assert (0);"]
    try:
        text = d.with_before(m, " ".join(pre))
    except Unsupported as e:
        return Proof(UNKNOWN, what, str(e))
    with tempfile.TemporaryDirectory() as t:
        for f in d.files:
            (Path(t) / f.name).write_text(text if f.name == d.path.name else f.read_text())
        (Path(t) / "wire.v").write_text(WIRE_V)
        (Path(t) / "at.ys").write_text(AT_YS.format(
            defines=" ".join(f"-D{k}={v}" for k, v in d.defines.items()), files=" ".join(f.name for f in d.files),
            top=d.top, see=see + "_", bound=bound, reach=reach))
        try:
            r = subprocess.run(["yosys", "-Q", "-s", "at.ys"], cwd=t, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return Proof(UNKNOWN, what, "yosys: no answer in 300 s")
    log, part = re.split(r"^(KEPT|BOTH|REACH|BOUND|SHOWN)\n", r.stdout, flags=re.M), {}
    part.update(zip(log[1::2], log[2::2]))
    never = Proof(UNKNOWN, what, "the match is never reached, so this would prove nothing")
    if list(part) == ["KEPT"]:              # yosys found the guard constant, and dropped the assertion
        return never
    if r.returncode or "SHOWN" not in part:
        return Proof(UNKNOWN, what, "yosys stopped: " + (r.stdout + r.stderr)[-400:])
    if "model found: FAIL" not in part["REACH"]:
        return never
    if "no model found: SUCCESS" in part["BOUND"]:
        return Proof(PROVED, what, "yosys sat, from any state")
    if "model found: FAIL" not in part["BOUND"]:
        return Proof(UNKNOWN, what, part["BOUND"][-400:])
    val = {n: int(v, 2) for n, v in re.findall(r"^\s*\\(\S+)\s+\S+\s+\S+\s+([01]+)\s*$", part["SHOWN"], re.M)}
    got, inst = [], ""
    for n in names:
        for w in val:
            if w.endswith(f".{see}_{n}"):
                inst = w.split(".")[0]
                got.append(f"${n} = 0x{val[w]:x}")
    near = dict.fromkeys(re.findall(r"[A-Za-z_]\w*", d.text[d.text.rfind(f": {m.action}", 0, m.start):m.end]))
    state = [f"{x} = 0x{val[f'{inst}.{x}']:x}" for x in near if f"{inst}.{x}" in val]
    return Proof(FAILED, what, f"counterexample: {', '.join(got)}, from {', '.join(state) or 'some state'}; "
                 "nobody checked that the engine reaches this state")


# ---------------------------------------------------------------- the design

class Widths(dict):
    def __missing__(self, name):
        raise SystemExit(f"${name}: slang gives no width for it, so the rule cannot be checked here")


class Design:
    """The engine that a module file belongs to: every file beside it, from the same types package. A module that is not
    beside it comes from model/gform."""

    def __init__(self, path, defines):
        self.path, self.defines = Path(path).resolve(), defines
        side = self.path.name.split("_")[0]
        self.top = f"{side}_eng_top"
        model = ROOT / "model"
        self.files = [RV_IF, model / f"{self.top}_types_pkg.sv"] \
            + sorted({f.name: f for d in (model / "gform", self.path.parent) for f in d.glob(f"{side}_*.sv")}.values())
        self.text = self.path.read_text()

    def with_before(self, m, stmts):
        """The file with statements put just before a match, in one block with it."""
        if not re.search(r"(;|\bend)$", m.text):
            raise Unsupported("the match is not a whole statement")
        return f"{self.text[:m.start]}begin {stmts} {m.text} end{self.text[m.end:]}"

    def rewritten(self, m, after, bind):
        """The file with the match replaced by after.sv."""
        return self.text[:m.start] + fill(after, bind, avoid=self.text) + self.text[m.end:]

    def alone(self, m, names):
        """{name: bits} of each $x read by itself. In place, `(p + q)` grows to the width around it; in a cast it does not."""
        v = fill("$new.alone", {}, avoid=self.text)
        text = self.with_before(m, " ".join(f"automatic bit [$bits({m.bind[n]})-1:0] {v}_{n};" for n in names))
        c, got = pyslang.ast.Compilation(), {}
        head = "".join(f"`define {k} {x}\n" for k, x in self.defines.items())
        for f in self.files:
            c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(
                head + (text if f.name == self.path.name else f.read_text()), f.name))

        def visit(n):
            if isinstance(n, pyslang.ast.VariableSymbol) and n.name.startswith(v + "_"):
                got[n.name[len(v) + 1:]] = n.type.bitWidth
        top_instance(c, self.top).body.visit(visit)
        return got

    def types(self, span, wanted):
        """{name: (bits, signed)} of the wanted expressions inside `span` of the file, from slang."""
        c = pyslang.ast.Compilation()
        head = "".join(f"`define {k} {v}\n" for k, v in self.defines.items())
        for f in self.files:
            c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(head + f.read_text(), f.name))
        got = {}
        lo, hi = (len((head + self.text[:x]).encode()) for x in span)       # slang counts bytes

        def visit(n):
            s = getattr(n, "syntax", None)
            if isinstance(n, pyslang.ast.Expression) and s is not None:
                r, t = n.sourceRange, " ".join(str(s).split())
                if n.kind != pyslang.ast.ExpressionKind.Conversion or not n.isImplicit:
                    if lo <= r.start.offset < hi:
                        got.setdefault(t, (n.type.bitWidth, n.type.isSigned))
        for m in top_instance(c, self.top).body:
            if m.kind == pyslang.ast.SymbolKind.Instance and m.definition.name == self.path.stem:
                m.body.visit(visit)
        return Widths({n: got[k] for n, t in wanted.items() if (k := " ".join(t.split())) in got})

    def contract(self, text=None):
        """What the hang check sees: each module's waits, and each channel's buffering. Derived, never declared. Third,
        what `hang` needs."""
        edit = {self.path.name: lambda _t: text} if text is not None else None
        comps, chans = load(self.files, self.top, self.defines, edit)
        waits, sks = {}, {i: skeleton(c) for i, c in comps.items()}
        for i, sk in sks.items():
            for s in sk.sites:
                waits[f"{i}.{s.name}"] = ("moves " + ", ".join(sorted(f"{p} {d}" for p, d in s.ops)) + "; needs "
                                          + ", ".join(sorted(f"{p}.{n}" for p, n in s.needs)) + "; after "
                                          + ", ".join(sorted(str(p or "reset") for p in sk.preds[s.name])))
        return waits, {n: f"{ch.cap} items" for n, ch in chans.items()}, (sks, chans)

    def hang(self, found):
        """The hang check on the whole engine: (the waits in a cycle, or none; what the verdict takes for granted)."""
        g = hang.graph(*found, self.top)
        return [" ".join(hang.show(e, g).split()) for e in g.cycle() or ()], g.assumed()


def changes(old, new):
    return [f"{k}: {old.get(k, 'absent')} -> {new.get(k, 'absent')}" for k in sorted({*old, *new})
            if old.get(k) != new.get(k)]


# ---------------------------------------------------------------- the check

def load_rule(folder):
    folder = Path(folder)
    spec = importlib.util.spec_from_file_location("rule_" + folder.name, folder / "rule.py")
    rule = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rule)
    rule.name = folder.name
    rule.before, rule.after = ((folder / f"{x}.sv").read_text().strip() for x in ("before", "after"))
    return rule


def whole_operands(site):
    """An operand in (...) must have the same width by itself, or after.sv could cut a carry that before.sv keeps."""
    names = [n for n, t in site.match.bind.items() if t.startswith("(") and f"${n}:any" not in site.before]
    if names:
        try:
            alone = site.design.alone(site.match, names)
        except Unsupported:
            alone = {}
        for n in names:
            w = site.widths[n][0]
            yield Cond(f"${n} means the same outside this expression", None if n not in alone else alone[n] == w,
                       f"{alone[n]} bits by itself, {w} bits here" if n in alone else "its width by itself is not known")


def check(rule, design, m, params, say=print):
    """Check one match. Returns the rewritten file text, or None if refused."""
    say(f"\n== {rule.name} at {design.path.name}:{m.line}{f', action {m.action}' if m.action else ''}\n   matched     {' '.join(m.text.split())}")
    for n, v in m.bind.items():
        say(f"               ${n} = {' '.join(v.split())}")
    bad, assumed = [], list(getattr(rule, "ASSUMES", []))
    site = Site(m, params, {**m.bind, **params}, rule.before, rule.after, design.types((m.start, m.end), m.bind),
                design)
    if hasattr(rule, "bind"):
        site.bind.update(rule.bind(site))

    for c in itertools.chain(whole_operands(site), rule.conditions(site)):
        mark = {True: "holds", False: "FAILS", None: "UNDECIDED"}[c.ok]
        say(f"   condition   {mark}: {c.text}" + (f" ({c.why})" if c.why else ""))
        if c.declared:
            assumed.append(f"{c.text} (declared, not checked)")
        if c.ok is not True:
            bad.append(f"condition {mark.lower()}: {c.text}")
        if c.ok is False:       # the proof may not even make sense
            say(f"   REFUSED     {bad[-1]}")
            return None

    t = time.time()
    p = rule.prove(site)
    say(f"   proof       {p.status}, {time.time() - t:.1f} s: {p.what}" + (f" [{p.detail}]" if p.detail else ""))
    if p.status != PROVED:
        bad.append(f"proof {p.status}")

    text = design.rewritten(m, rule.after, site.bind)
    try:
        (*old, was), (*new, now) = design.contract(), design.contract(text)
        for what, a, b in zip(("waits", "buffers"), old, new):
            diff, claim = changes(a, b), rule.EFFECT[what]
            say(f"   {what:11} {'unchanged' if not diff else 'CHANGED: ' + '; '.join(diff)}   (rule says: {claim})")
            if bool(diff) != (claim != "same"):
                bad.append(f"{what} {'change' if diff else 'do not change'}, but the rule says: {claim}")
        checked = True
    except (Unsupported, SystemExit) as e:
        say(f"   waits       not derived: {e}")
        bad.append("the effect on waits and buffers could not be derived")
        checked = False
    if checked:
        bad += hang_check(design, was, now, assumed, say)
    else:
        say("   hang        not checked: it needs the waits")

    say("   assumed     " + "\n               ".join(assumed + [
        "this configuration only: " + (", ".join(f"{k}={v}" for k, v in design.defines.items()) or "the defaults"),
        "slang, yosys and z3 are right, and so is the text matcher"]))
    say(f"   {'REFUSED     ' + '; '.join(bad) if bad else 'ACCEPTED'}")
    return None if bad else text


def hang_check(design, was, now, assumed, say):
    """The hang check on the rewritten engine: reasons to refuse. A hang refuses the rewrite even if the original has one."""
    try:
        cycle, needs = design.hang(now)
    except Unsupported as e:
        say(f"   hang        UNDECIDED: {e}")
        return ["the hang check cannot judge the rewritten engine"]
    assumed += needs
    if not cycle:
        say(f"   hang        none: no wait cycle in {design.top} after the rewrite")
        return []
    try:
        before = "the original has a wait cycle too" if design.hang(was)[0] else "the original has none"
    except Unsupported as e:
        before = f"the original cannot be judged: {e}"
    say(f"   hang        POSSIBLE in {design.top} after the rewrite; {before}. Each waits for the next:\n               "
        + "\n               ".join(cycle))
    return ["the rewritten engine can hang"]


def pairs(xs):
    return {k: int(v) if v.isdigit() else v for k, v in (x.split("=", 1) for x in xs)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rule")
    ap.add_argument("file")
    ap.add_argument("--at", help="only the match in this action, on this line, or of this channel ($chan)")
    ap.add_argument("--set", nargs="*", default=[], metavar="K=V", help="rule parameters")
    ap.add_argument("-D", action="append", default=[], metavar="NAME=V", help="a define, such as DW=64")
    ap.add_argument("-o", help="write the rewritten file (one accepted match)")
    a = ap.parse_args(argv)
    rule, design = load_rule(a.rule), Design(a.file, {"RV_BUF": 1, **pairs(a.D)})
    params = {**getattr(rule, "PARAMS", {}), **pairs(a.set)}
    ms = [m for m in find(rule.before, design.text) if a.at is None or a.at in (m.action, str(m.line), m.bind.get("chan"))]
    print(f"{rule.name}: {rule.TITLE}\n{len(ms)} match{'' if len(ms) == 1 else 'es'} in {design.path.name}")
    if not ms:
        return 2
    if a.o and len(ms) != 1:
        ap.error("-o needs exactly one match: choose it with --at")
    if a.o and (ROOT / "model") in Path(a.o).resolve().parents:
        ap.error("-o must not write into model/: it is the reference")
    texts = [check(rule, design, m, params) for m in ms]
    if a.o and texts[0]:
        Path(a.o).write_text(texts[0])
        print(f"   written     {a.o}")
    return 0 if all(texts) else 1


if __name__ == "__main__":
    sys.modules["check"] = sys.modules["__main__"]      # rule.py imports from check
    sys.exit(main())
