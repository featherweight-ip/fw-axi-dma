"""Prove that two forms of a module move the same items, in the same order, on every channel, at any timing.

For a rewrite that lets later work start before action A is done (A sets the one-bit flag f). Every run of After is matched
by a run of Before that does A as early as it can. The relation between the two is written from A and f only:

  R:  Before and After have equal registers; or Before's f is 1, After's is 0, the other registers are equal, and Before
      is ahead by exactly the items A would load now, if it had room (A is "owed").

One clock of After, from any two states in R, is matched by up to two clocks of Before: A alone if it can run, then the
same clock. The second is left out when After did nothing but A, or nothing: Before must not run on while After waits. (A run
with a clock left out is still a run, because the environment may choose any timing.) yosys sat checks that the items agree
and that R holds again: a step from any state, so the result has no depth.
If that fails, one-bit facts about Before's registers are looked for (`facts`), each proved to hold after a reset and after
any clock, and the step is tried again from the states that have them. None is typed in for a design.
Channels are stubs: `has`, `room` and items are free every clock, but an item that arrived stays until it is popped.

What this does not say:
- that After still makes progress: that is the hang check's job.
- that Before never pops an empty channel. The first time After does, the matching clock of Before does too, so After is as
  good as the file it came from. (Loads are checked to have room, and an item read while `has` is low is junk, different
  in each copy.)
- anything about a transfer cut off by a reset: Before may have sent the owed items by then, and After not."""
import dataclasses as dc
import json
import re
import subprocess
import tempfile
from pathlib import Path

import pyslang

from check import FAILED, PROVED, UNKNOWN, Proof
from load import load, top_instance
from match import closing, find, lex
from skeleton import Unsupported, kind, port_call, walk

SK = pyslang.ast.SymbolKind
STUB = """interface rv_if #(type T = logic, int unsigned BUF = 1, bit PUT_TASK = 1, bit GET_TASK = 1)
        (input logic clk, input logic rst);
    logic room, has;  T item;       // free
    bit ld, pp, twice;  T it;       // written this clock: read from the registers' inputs, with 0 at their outputs
    function automatic void load(input T d); twice = twice | ld; ld = 1'b1; it = d; endfunction
    function automatic void pop(); twice = twice | pp; pp = 1'b1; endfunction
    modport prod (input room, import load);
    modport cons (input has, input item, import pop);
endinterface
"""
# Each register becomes an input (.q) and an output (.d), so the module is its next-state function.
SPLIT = """read_slang -DFORMAL -DRV_IF_NO_ASSERT {defines} stub.sv {pkg} {form}.sv dut.sv --top dut
proc; flatten; dffunmap
select -assert-none t:$*ff* t:$dff %d t:$*latch* t:$sr %u t:$mem* %u t:$dff r:CLK_POLARITY=0 %i %u
expose -evert-dff
opt_clean
rename dut dut_{form}
write_json {form}.json
write_rtlil {form}.il
"""
# A constant x and an undriven wire become free, separately in each copy: sat would read x as 0.
# Not `opt -full`: it turns what was just made free back into x, and drops cases without a word (test_free_stays_free).
SAT = """read_rtlil before.il
read_rtlil after.il
read_verilog -sv m.sv
hierarchy -top m; proc; flatten; opt_clean
setundef -undriven -anyseq; delete t:$anyseq
opt -fine; opt_clean
"""
# The same for one form by itself.
ALONE = SAT.replace("read_rtlil after.il\n", "").replace("m.sv", "f.sv").replace("-top m", "-top f")


class Refuse(Exception):
    pass


def ports(design):
    """(parameters, {channel: (direction, item type)}) of the design's module, from the elaborated engine."""
    c = pyslang.ast.Compilation()
    head = "".join(f"`define {k} {v}\n" for k, v in design.defines.items())
    for f in design.files:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(head + f.read_text(), f.name))
    body = [m for m in top_instance(c, design.top).body if m.kind == SK.Instance]
    item = {m.name: str(x.targetType.type) for m in body for x in m.body
            if m.definition.name == "rv_if" and x.kind == SK.TypeParameter}
    insts = [m for m in body if m.definition.name == design.path.stem]
    if len(insts) != 1:
        raise Refuse(f"{len(insts)} instances of {design.path.stem} in {design.top}, not one")
    chans = {}
    for p in insts[0].portConnections:
        if p.port.kind == SK.InterfacePort:
            net, mode = p.ifaceConn
            chans[p.port.name] = (mode.name, item[net.name])
        elif p.port.name not in ("clk", "rst"):
            raise Refuse(f"port {p.port.name} is not a channel")
    return {x.name: x.value for x in insts[0].body if x.kind == SK.Parameter and not x.isLocalParam}, chans


def calls(text, what):
    return re.findall(rf"\b(\w+)\.{what}\s*\(", " ".join(t.text for t in lex(text)).replace(" . ", "."))


def setter(text, flag):
    """(name of the one action that sets the flag, the channels it loads)."""
    ms = [m for v in ("1'b1", "1", "'1") for m in find(f"{flag} <= {v};", text)]
    if len(ms) != 1 or not ms[0].action:
        raise Refuse(f"{len(ms)} places set {flag} to 1, not one named action")
    t = lex(text)
    i = next(i for i in range(len(t) - 2) if [x.text for x in t[i:i + 3]] == ["begin", ":", ms[0].action])
    return ms[0].action, sorted(set(calls(text[t[i].start:t[closing(t, i) - 1].end], "load")))


def conjuncts(x):
    """The terms of an `&&` guard."""
    if kind(x) == "ExprBool" and x.op.name == "And":
        return [t for v in x.values for t in conjuncts(v)]
    return conjuncts(x.lhs) + conjuncts(x.rhs) if kind(x) == "ExprBin" and x.op.name == "And" else [x]


@dc.dataclass
class Use:
    """What one action touches, from the IR (wires are already replaced by what drives them). A register that is read inside
    a function without being an argument is not seen: the proof still judges that."""
    guard: list         # the conjuncts of its guard
    names: set          # registers it reads or writes
    writes: set
    blind: list         # channels it loads without testing their room


def uses(design, text):
    """{action: Use} of the file `text` in place of design.path. Raises Unsupported or SystemExit if it cannot be read."""
    comps, _ = load(design.files, design.top, design.defines, {design.path.name: lambda _t: text})
    blk = next(c for c in comps.values() if c.name == design.path.stem).proc_blocks[0]
    if blk.name != "actions":
        raise Unsupported(f"{design.path.name} is not made of guarded actions")
    state = {s.target.name for s in blk.body if kind(s) == "StmtAnnAssign"}
    refs = lambda x: {y.name for y in walk(x) if kind(y) == "ExprRefLocal"} & state

    def blind(x, room):
        """Channels loaded in x outside every `if` that names their room. Whether the test is enough is for the proof."""
        if isinstance(x, (list, tuple)):
            return [c for y in x for c in blind(y, room)]
        if not dc.is_dataclass(x):
            return []
        if kind(x) in ("StmtIf", "StmtIfClause"):
            has = {c[0] for c in map(port_call, walk(x.test)) if c and c[1] == "room"}
            return blind(x.body, room | has) + blind(getattr(x, "orelse", []), room)
        c = port_call(x)
        return ([c[0]] if c and c[1] == "load" and c[0] not in room else []) \
            + [n for f in dc.fields(x) for n in blind(getattr(x, f.name), room)]

    def target(x):      # the register under x.field, x[i], x[a:b]
        while kind(x) != "ExprRefLocal" and hasattr(x, "value"):
            x = x.value
        return refs(x)
    return {s.pragmas["fw_action"]: Use(
        conjuncts(s.test), refs(s),
        {n for a in walk(s) if kind(a) in ("StmtAssign", "StmtAugAssign")
         for t in (a.targets if kind(a) == "StmtAssign" else [a.target]) for n in target(t)},
        sorted(set(blind(s, set())))) for s in blk.body if kind(s) == "StmtIf"}


def yosys(script, cwd):
    try:
        r = subprocess.run(["yosys", "-Q", "-p", script.replace("\n", "; ").replace(";;", ";")], cwd=cwd,
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise Refuse("yosys: no answer in 300 s")
    return r.returncode, r.stdout + r.stderr


def split(d, form, defines, pkg):
    rc, log = yosys(SPLIT.format(form=form, defines=defines, pkg=pkg), d)
    if rc:
        raise Refuse(f"yosys stopped on the {form} form: " + log[-600:])
    p = json.loads((Path(d) / f"{form}.json").read_text())["modules"][f"dut_{form}"]["ports"]
    return {n[:-2]: len(v["bits"]) for n, v in p.items() if n.endswith(".q") and v["direction"] == "input"}


def names(regs):
    """{register: its name in the generated Verilog}"""
    v = {r: re.sub(r"\W", "_", r) for r in regs}
    if len(set(v.values())) != len(v):
        raise Refuse("two registers get the same name here")
    return v


def scratch(r):
    """A variable of a named block (u.beat.x). Its old value is free in every copy and it is not compared, so the proof
    fails if any action reads it before writing it."""
    return r.startswith("u.") and r.count(".") > 1


def facts(d, regs, chans):
    """Facts `a`, `!a`, `a || b`, ... on Before's one-bit registers that hold after a reset and are kept by every clock.
    `c.has` takes part, but never `!c.has`: an item may arrive while Before takes no clock (`skip` in `miter`).
    Starts from all of them and drops what a counterexample breaks, until none is left to drop: the rest are inductive
    together, whatever the channels do. As lists of (register, value)."""
    v = names(regs)
    side = {f"{c}.{x}" for c in chans for x in ("ld", "it", "pp", "twice")}
    bits = [r for r, w in regs.items() if w == 1 and r not in side and not scratch(r)]
    ins = [c for c, (m, _) in chans.items() if m == "cons"]
    v |= {f"{c}.has": f"{c}_has" for c in ins}
    lits = [(r, x) for r in bits for x in (1, 0)] + [(f"{c}.has", 1) for c in ins]
    left = [[a] for a in lits] + [[a, b] for i, a in enumerate(lits) for b in lits[i + 1:] if a[0] != b[0]]
    con = [".clk(1'b0)", ".rst(rst)"]
    con += [f".\\{r}.q ({chr(39) + '0' if r in side else 's_' + v[r]})" for r in regs]
    con += [f".\\{r}.d (n_{v[r]})" for r in bits] + [f".{c}_has(s_{c}_has)" for c in ins]
    pops = [c for c in ins if f"{c}.pp" in regs]
    con += [f".\\{c}.pp.d (pop_{c})" for c in pops]
    free = ["input bit rst"] + [f"input bit s_{c}_has, more_{c}" for c in ins] + [f"input bit [{w - 1}:0] s_{v[r]}" for r, w in regs.items() if r not in side]
    while left:
        n = len(left)
        say = lambda k: "{" + ", ".join(clause(c, lambda r: f"{k}_{v[r]}") for c in reversed(left)) + "}"
        (Path(d) / "f.sv").write_text(
            f"module f({', '.join(free)}, output bit [{n - 1}:0] kept, output bit ok);\n"
            + "".join(f"  bit n_{v[r]};\n" for r in bits) + "".join(f"  bit pop_{c};\n" for c in pops)
            + "".join(f"  wire n_{c}_has = s_{c}_has && !{f'pop_{c}' if c in pops else chr(39) + '0'} && !rst || more_{c};\n" for c in ins)
            + f"  dut_before u({', '.join(con)});\n"
            f"  wire [{n - 1}:0] now = {say('s')};\n  assign kept = {say('n')};\n"
            "  assign ok = !(rst || &now) || &kept;\nendmodule\n")
        rc, log = yosys(ALONE + "sat -prove ok 1 -show kept", d)
        if "no model found: SUCCESS" in log and not rc:
            return left
        m = re.search(r"^\s*\\kept\s+\S+\s+\S+\s+([01]+)\s*$", log, re.M)
        if rc or not m or "0" not in m[1].zfill(n):
            raise Refuse("yosys stopped while looking for facts: " + log[-600:])
        left = [c for c, b in zip(left, reversed(m[1].zfill(n))) if b == "1"]
    return left


def clause(c, name):
    return "(" + " || ".join(("" if x else "!") + name(r) for r, x in c) + ")"


def miter(regs, flag, chans, owes, known=()):
    """The one-step check as SystemVerilog, and {signal: what it means} for a counterexample. `known`: see `facts`."""
    ins = [c for c, (m, _) in chans.items() if m == "cons"]
    outs = [c for c, (m, _) in chans.items() if m == "prod"]
    side = {f"{c}.{x}" for c in chans for x in (("pp", "twice") if c in ins else ("ld", "it", "twice"))}
    state = {r: w for r, w in regs.items() if r not in side and not scratch(r)}
    fr = f"u.{flag}"
    if state.get(fr) != 1:
        raise Refuse(f"{flag} is not a one-bit register")
    v = names(regs)
    ty = lambda c: chans[c][1]
    free, body, checks = ["input bit rst", "input bit owed"], [], []
    free += [f"input bit [{w - 1}:0] s_{v[r]}" for r, w in state.items()]
    for c in ins:
        free += [f"input bit has_{c}, more_{c}", f"input {ty(c)} item_{c}, next_{c}"]
        free += [f"input {ty(c)} junk{k}_{c}" for k in "ANBM"]       # what `item` shows while `has` is low
    free += [f"input bit room_{c}" for c in outs]

    def copy(k, form, rst, st, has, item, room):
        """One clock of one form: outputs <k>_<register>."""
        con = [".clk(1'b0)", f".rst({rst})"]
        for c in ins:
            con += [f".{c}_has({has(c)})", f".{c}_item({has(c)} ? {item(c)} : junk{k}_{c})"]
        con += [f".{c}_room({room(c)})" for c in outs]
        for r, w in regs.items():
            body.append(f"bit [{w - 1}:0] {k}_{v[r]};")
            if r not in side and r not in state:
                free.append(f"input bit [{w - 1}:0] old{k}_{v[r]}")
            con += [f".\\{r}.q ({'0' if r in side else st(r) if r in state else f'old{k}_{v[r]}'})", f".\\{r}.d ({k}_{v[r]})"]
        body.append(f"dut_{form} u{k} ({', '.join(con)});")
    now = (lambda c: f"has_{c}"), (lambda c: f"item_{c}")
    alone = lambda c: "1'b1" if c in owes else "1'b0"
    clear = lambda k: lambda r: "1'b0" if r == fr else f"{k}_{v[r]}"
    has = lambda k, x: f"{k}_{v[x]}" if x in regs else "1'b0"
    F = v[fr]
    copy("A", "after", "rst", lambda r: f"s_{v[r]}", *now, lambda c: f"room_{c}")
    copy("N", "before", "1'b0", clear("s"), *now, alone)            # A by itself, now
    body.append(f"wire pre = !rst && !owed && !s_{F} && N_{F};")
    start = lambda r: f"(pre ? N_{v[r]} : s_{v[r]}{' | owed' if r == fr else ''})"
    copy("C", "before", "rst", start, *now, lambda c: f"room_{c}")
    # After did nothing but (perhaps) A: Before takes no clock at all, B_ is what it had
    quiet = [f"A_{v[r]} == s_{v[r]}" for r in state if r != fr] + [f"(A_{F} || !s_{F})"] \
        + [f"!A_{v[r]}" for r in regs if r.endswith(".pp") and r in side] \
        + [f"!A_{c}_ld" for c in outs if f"{c}.ld" in regs and c not in owes]
    body.append(f"wire skip = !rst && {' && '.join(quiet)};")
    for r, w in regs.items():
        if r in state or r in side:
            body.append(f"wire [{w - 1}:0] B_{v[r]} = skip ? {start(r) if r in state else '0'} : C_{v[r]};")
    for c in ins:
        keep = f"has_{c} && !{has('A', c + '.pp')} && !rst"
        body.append(f"wire has2_{c} = ({keep}) || more_{c};  wire {ty(c)} item2_{c} = ({keep}) ? item_{c} : next_{c};")
    copy("M", "before", "1'b0", clear("A"), lambda c: f"has2_{c}", lambda c: f"item2_{c}", alone)   # A by itself, next
    held = {f"{c}.has": f"has_{c}" for c in ins}
    known = [clause(c, lambda r: f"(s_{v[r]} | owed)" if r == fr else held.get(r) or f"s_{v[r]}") for c in known]  # Before's state
    body += [f"wire hyp = {' && '.join([f'(!owed || (!s_{F} && N_{F}))', *known])};", f"wire owed2 = B_{F} && !A_{F};"]

    checks.append((f"{flag}: Before is not ahead", f"B_{F} || !A_{F}"))
    checks.append(("what is owed can still be done", f"!owed2 || (!rst && M_{F})"))
    checks += [(f"register {r.split('.', 1)[1]} differs", f"B_{v[r]} == A_{v[r]}") for r in state if r != fr]
    for c in chans:
        if (t := f"{c}.twice") in regs:
            t = v[t]
            checks.append((f"{c}: used twice in one clock", f"!(A_{t} || B_{t} || pre && N_{t} || owed2 && M_{t})"))
    for c in outs:
        if f"{c}.ld" not in regs:
            continue
        ld, it = f"{c}_ld", f"{c}_it"
        body.append(f"wire l0_{c} = (owed || pre) && !rst && N_{ld}, l1_{c} = B_{ld}, "
                    f"r0_{c} = A_{ld}, r1_{c} = owed2 && M_{ld};")
        checks += [
            (f"items on {c}: not the same number", f"rst || 2'(l0_{c}) + 2'(l1_{c}) == 2'(r0_{c}) + 2'(r1_{c})"),
            (f"items on {c}: the first differs", f"rst || !(l0_{c} || l1_{c}) || !(r0_{c} || r1_{c}) || "
             f"(l0_{c} ? N_{it} : B_{it}) == (r0_{c} ? A_{it} : M_{it})"),
            (f"items on {c}: the second differs", f"rst || !(l0_{c} && l1_{c} && r0_{c} && r1_{c}) || B_{it} == M_{it}"),
            (f"{c}: loaded in reset", f"!rst || !(A_{ld} || B_{ld})"),
            (f"{c}: loaded without room", f"!((A_{ld} || B_{ld}) && !room_{c})" + ("" if c in owes else f" && !(pre && N_{ld})")),
        ]
    for c in ins:
        if f"{c}.pp" in regs:
            pp = f"{c}_pp"
            checks.append((f"{c}: not popped together", f"A_{pp} == B_{pp} && !(pre && N_{pp})"))
    moved = " || ".join(f"A_{v[r]} != s_{v[r]}" for r in state if r != fr) or "1'b0"
    covers = {"A falls behind": "!owed && owed2", "later work runs while A is owed": f"owed && owed2 && ({moved})",
              "A is paid": f"owed && A_{F} && !rst"}
    n, k = len(checks), len(covers)
    sv = f"module m({', '.join(free)}, output bit ok, output bit [{n - 1}:0] holds, output bit [{k - 1}:0] seen);\n  " \
        + "\n  ".join(body) + "".join(f"\n  assign holds[{i}] = !hyp || ({e});  // {t}" for i, (t, e) in enumerate(checks)) \
        + "".join(f"\n  assign seen[{i}] = hyp && ({e});" for i, e in enumerate(covers.values())) \
        + "\n  assign ok = &holds;\nendmodule\n"
    show = {"rst": "rst", "owed": "owed", **{f"s_{v[r]}": r.split(".", 1)[1] for r in state},
            **{f"has_{c}": f"{c}.has" for c in ins}, **{f"room_{c}": f"{c}.room" for c in outs}}
    return sv, [t for t, _ in checks], list(covers), show


def step(d, what, made, chans, wide):
    """Run yosys sat on what `miter` made, in folder d."""
    sv, checks, covers, show = made
    for c, w in wide.items():
        sv = re.sub(rf"\b{re.escape(chans[c][1])} (?=(item2?|next|junk[ANBM])_{c}\b)", f"[{w - 1}:0] ", sv)
    (Path(d) / "m.sv").write_text(sv)
    rc, log = yosys(SAT + "".join(f"log COVER{i}\nsat -set seen[{i}] 1\n" for i in range(len(covers)))
                    + "log PROVE\nsat -prove ok 1 -show holds," + ",".join(show), d)
    part = re.split(r"^(COVER\d+|PROVE)\n", log, flags=re.M)
    part = dict(zip(part[1::2], part[2::2]))
    if rc or "PROVE" not in part:
        return Proof(UNKNOWN, what, "yosys stopped: " + log[-600:])
    if "model found: FAIL" in part["PROVE"]:
        val = {n: x for n, x in re.findall(r"^\s*\\(\S+)\s+\S+\s+\S+\s+([01]+)\s*$", part["PROVE"], re.M)}
        broken = [t for t, b in zip(checks, reversed(val.get("holds", ""))) if b == "0"]
        at = ", ".join(f"{n} = 0x{int(val[s], 2):x}" for s, n in show.items() if s in val)
        return Proof(FAILED, what, f"counterexample: {'; '.join(broken)}, from {at}; "
                     "nobody checked that the engine reaches this state")
    if "no model found: SUCCESS" not in part["PROVE"]:
        return Proof(UNKNOWN, what, part["PROVE"][-400:])
    for i, t in enumerate(covers):
        if "SAT solving finished - model found" not in part[f"COVER{i}"]:
            return Proof(UNKNOWN, what, f"this never happens, so the proof would say nothing: {t}")
    return Proof(PROVED, what, "yosys sat, one step from any pair of related states")


def prove_overlap(design, before, after, flag):
    """`before` and `after` are whole files for design.path's module. `flag` is what the action A sets when it is done."""
    what = f"every channel carries the same items in the same order when later work does not wait for {flag}"
    try:
        act, owes = setter(before, flag)
        what = f"every channel carries the same items in the same order when later work does not wait for {act}"
        params, chans = ports(design)
        with tempfile.TemporaryDirectory() as d:
            put = lambda n, t: (Path(d) / n).write_text(t)
            pkg = [f for f in design.files if f.name.endswith("_pkg.sv")]
            for f in pkg:
                put(f.name, f.read_text())
            pins = "".join(f", input logic {c}_has, input {t} {c}_item" if m == "cons" else f", input logic {c}_room"
                           for c, (m, t) in chans.items())
            put("stub.sv", STUB), put("before.sv", before), put("after.sv", after)
            put("dut.sv", f"module dut(input logic clk, input logic rst{pins});\n" + "".join(
                f"  rv_if #(.T({t})) {c} (clk, rst);\n" + (
                    f"  assign {c}.has = {c}_has; assign {c}.item = {c}_item;\n" if m == "cons" else
                    f"  assign {c}.room = {c}_room;\n") for c, (m, t) in chans.items())
                + f"  {design.path.stem} #({', '.join(f'.{n}({x})' for n, x in params.items())}) u (.clk, .rst, "
                + ", ".join(f".{c}({c})" for c in chans) + ");\nendmodule\n")
            defines, pkgs = " ".join(f"-D{k}={x}" for k, x in design.defines.items()), " ".join(f.name for f in pkg)
            regs = split(d, "before", defines, pkgs)
            if regs != split(d, "after", defines, pkgs):
                raise Refuse("the two forms do not have the same registers")
            # item types come from the package: plain vectors here, of the same width
            j = json.loads((Path(d) / "before.json").read_text())["modules"]["dut_before"]["ports"]
            wide = {c: len(j[c + "_item"]["bits"]) for c, (m, _) in chans.items() if m == "cons"}
            proof = step(d, what, miter(regs, flag, chans, owes), chans, wide)
            if proof.status == FAILED:
                known = facts(d, regs, chans)
                if known:
                    proof = step(d, what, miter(regs, flag, chans, owes, known), chans, wide)
                    said = ", ".join(clause(c, lambda r: r.removeprefix("u.")) for c in known)
                    proof.detail += f"; with {len(known)} facts found and proved on the file before the rewrite: {said}"
            return proof
    except Refuse as e:
        return Proof(UNKNOWN, what, str(e))
