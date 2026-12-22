"""Prove that a channel, as declared before and after a rewrite, is a queue: same items, same order, at any timing.

Each declaration is put by itself between a producer and a consumer that act whenever they like, with any items, and is
compared with an ideal queue (a list: append, take the first, empty at reset). The proof is by induction over time (sby), so
it has no bound. What makes it inductive is the list the buffers hold: the consumer side's items, then the producer side's.
That names registers of rv_if, not of the engine. The counterexample of a broken channel starts at a reset."""
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from check import BOUNDED, FAILED, PROVED, UNKNOWN, Proof
from load import load
from match import fill

CHECKS = {
    "a_order": "the item given is not the oldest one held",
    "a_ghost": "an item is given that was never taken in",
    "a_over": "an item is taken in when the channel is full",
    "a_come": "a held item is not offered in the next cycle",
    "a_room": "free space is not offered in the next cycle",
}
# take, give: an item goes in, or out, at this edge. A side is the module's calls (load, pop), or pins.
SV = """module m import {pkg}::*; (input logic clk, input logic rst, input logic want, input logic pull, input logic [{w}-1:0] din);
  localparam int W = {w}, D = {d}, CAP = {cap};
  typedef bit [$clog2(D):0] cnt_t;                  // as in rv_if
  {decl}
  wire room = {room}, has = {has};
  wire take = want && room && !rst, give = pull && has && !rst;
  wire [W-1:0] dout = {out};
{drive}
  // the ideal queue
  logic [W-1:0] q [CAP];  int n;
  logic first, owe_has, owe_room;                   // first: 1 at the start only (set by the script)
  always_ff @(posedge clk) begin
    first <= 1'b0;
    owe_has  <= !first && !rst && n > 0 && !give;       // an item is waiting, so it is there in the next cycle
    owe_room <= !first && !rst && n < CAP && !take;
    if (rst) n <= 0;
    else begin
      n <= n + int'(take) - int'(give);
      for (int i = 0; i < CAP; i++)
        if (i < n - int'(give)) q[i] <= give && i + 1 < CAP ? q[i + 1] : q[i];
        else if (take && i == n - int'(give)) q[i] <= din;
    end
  end
  // what the buffers hold: the consumer side first, then the producer side
  wire [31:0] nc = {nc}, np = {np};
  logic [W-1:0] h [CAP];
  always_comb for (int i = 0; i < CAP; i++) h[i] = {held};
  logic same;
  always_comb begin same = 1'b1; for (int i = 0; i < CAP; i++) if (i < n && h[i] != q[i]) same = 1'b0; end
  always_comb begin
    if (first) assume (rst);
    else begin
      a_order: assert (!has || n == 0 || dout == q[0]);
      a_ghost: assert (!has || n > 0);
      a_over:  assert (!room || n < CAP);
      a_come:  assert (!owe_has || has);
      a_room:  assert (!owe_room || room);
`ifndef SHOW                                         // the relation: a counterexample should show a fault seen outside
      a_count: assert (nc <= D && np <= D && nc + np == n);
      a_held:  assert (same);
`endif
    end
    c_full: cover (!first && n == CAP);
    c_out:  cover (!first && !rst && n == CAP && give);
  end
endmodule
"""
SBY = """[tasks]
prove
cover
show
[options]
prove: mode prove
prove: depth 4
cover: mode cover
cover: depth {depth}
show: mode bmc
show: depth {depth}
timeout 200
[engines]
smtbmc bitwuzla
[script]
~show: read_slang -DFORMAL -DRV_IF_NO_ASSERT {defines} rv_if.sv {pkg}.sv m.sv --top m
show: read_slang -DSHOW -DFORMAL -DRV_IF_NO_ASSERT {defines} rv_if.sv {pkg}.sv m.sv --top m
prep -top m
setundef -undriven -anyseq
setattr -unset init w:*
setattr -set init 1'b1 w:first
[files]
rv_if.sv
{pkg}.sv
m.sv
"""


def channel(design, name):
    return load(design.files, design.top, design.defines)[1].get(name)


def width(design, name):
    """The bits of one item, from the elaborated top."""
    import pyslang
    from check import top_instance
    c = pyslang.ast.Compilation()
    head = "".join(f"`define {k} {v}\n" for k, v in design.defines.items())
    for f in design.files:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(head + f.read_text(), f.name))
    ch = next(m for m in top_instance(c, design.top).body if m.name == name)
    return next(x for x in ch.body if x.name == "data").type.bitWidth


def harness(decl, ch, d, w, pkg):
    c, put, get = "ch", ch.put_task, ch.get_task
    held = {(1, 1): f"i < nc ? {c}.cmem[({c}.crd_q + i) % D] : {c}.pmem[({c}.prd_q + (i - nc)) % D]",
            (1, 0): f"{c}.pmem[({c}.prd_q + i) % D]", (0, 1): f"{c}.cmem[({c}.crd_q + i) % D]"}[put, get]
    sub = lambda a, b: f"32'(cnt_t'({c}.{a} - {c}.{b}))"
    drive = [f"  always_ff @(posedge clk) if (take) {c}.load(din);" if put else
             f"  assign {c}.valid = want; assign {c}.data = din;",
             f"  always_ff @(posedge clk) if (give) {c}.pop();" if get else f"  assign {c}.ready = pull;"]
    return SV.format(pkg=pkg, w=w, d=d, cap=d * (put + get), decl=decl, held=held, drive="\n".join(drive),
                     room=f"{c}.room" if put else f"{c}.ready", has=f"{c}.has" if get else f"{c}.valid",
                     out=f"{c}.item" if get else f"{c}.data",
                     nc=sub("cwr_q", "crd_q") if get else "0", np=sub("pwr_q", "prd_q") if put else "0")


def trace(vcd):
    """What went in and out, cycle by cycle, from the harness's own signals."""
    ids, now, rows = {}, {}, []
    scope = []
    for x in vcd.read_text().splitlines():
        t = x.split()
        if x.startswith("$scope"):
            scope.append(t[2])
        elif x.startswith("$upscope"):
            scope.pop()
        elif x.startswith("$var") and len(scope) == 1:
            ids.setdefault(t[3], []).append(t[4])
        elif x.startswith("#"):
            rows.append(dict(now))
        elif x and x[0] in "01xb":
            v, i = t if x[0] == "b" else (x[0], x[1:])
            for n in ids.get(i, ()):
                now[n] = v.lstrip("b")
    rows.append(dict(now))
    out, seen = [], None
    for r in rows:
        if r.get("clk") == "1" and seen != "1":
            hexa = lambda n: "0x%x" % int(r[n].replace("x", "0"), 2)
            ev = ["reset"] if r["rst"] == "1" else [f"in {hexa('din')}"] * (r["take"] == "1") + [f"out {hexa('dout')}"] * (r["give"] == "1")
            out.append(" and ".join(ev) or "-")
        seen = r.get("clk")
    return ", ".join(out)


def one(design, decl, ch, d, w):
    """(status, detail) for one declaration."""
    lib, pkg = design.files[0], next(f for f in design.files if f.name.endswith("_pkg.sv"))
    depth = 2 * d * (ch.put_task + ch.get_task) + 4      # enough to fill it, and for the counters to wrap
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        (t / "rv_if.sv").write_text(lib.read_text()), (t / pkg.name).write_text(pkg.read_text())
        (t / "m.sv").write_text(harness(decl, ch, d, w, pkg.stem))
        (t / "m.sby").write_text(SBY.format(depth=depth, pkg=pkg.stem, defines=" ".join(
            f"-D{k}={v}" for k, v in design.defines.items())))
        run = lambda task: subprocess.run(["sby", "-f", "m.sby", task], cwd=t, capture_output=True, text=True).stdout
        log = run("prove")
        if "DONE (PASS" not in log:
            why = [x for x in log.splitlines() if re.search("error:|ERROR:", x)]
            if why or not re.search(r"DONE \((FAIL|UNKNOWN)", log):
                return UNKNOWN, "sby: " + " | ".join(why or log.splitlines()[-4:])[:600]
            log = run("show")
            if "DONE (FAIL" in log:
                bad = [v for k, v in CHECKS.items() if re.search(rf"[Aa]ssert.* failed.*\b{k}\b", log)]
                vcd = next((t / "m_show").glob("engine_*/trace.vcd"))
                return FAILED, "; ".join(bad or ["a check fails"]) + f". From the start: {trace(vcd)}"
            if "DONE (PASS" in log:
                return BOUNDED, f"no fault in {depth} cycles from a reset, but the induction does not close"
            return UNKNOWN, "the induction does not close, and the search for a fault did not finish"
        if "DONE (PASS" not in run("cover"):
            return UNKNOWN, "the channel never fills up and gives an item, so the proof would say nothing"
    return PROVED, ""


def prove_fifo(site):
    """before.sv and after.sv, as they stand, each declare a channel that is a queue."""
    name = site.bind["chan"]
    ch, w = channel(site.design, name), width(site.design, name)
    names = {**site.bind, "chan": "ch", "clk": "clk", "rst": "rst"}
    sides = [(ch.buf, site.before), (site.params["BUF"], site.after)]
    what = f"{name} gives the items it took, in the same order, at any timing and for any {w}-bit items, with BUF " \
        + " and with BUF ".join(str(d) for d, _ in sides) + "; a held item or free space is offered within one cycle"
    with ThreadPoolExecutor(2) as ex:
        got = list(ex.map(lambda x: one(site.design, fill(x[1].replace(":any", ""), names), ch, x[0], w), sides))
    for (d, _), (status, why) in zip(sides, got):
        if status != PROVED:
            return Proof(status, what, f"BUF {d}: {'counterexample: ' if status == FAILED else ''}{why}")
    return Proof(PROVED, what, "sby, induction from any state")
