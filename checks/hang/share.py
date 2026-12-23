"""Can the shared parts of the copy system stop for good? share.py [case ...] [--list] [--prove] [--seconds N] [--clocks N]

Takes model/system/copy_sys.sv as it is, with its arbiters, routers, splitters, burst_hold and memories, and puts `channel.sv` in the
place of each copy channel. Searches for a state in which a copy is open, nothing moves, and no channel is obliged to move. README, "Shared parts"."""
import argparse, json, re, subprocess, sys, time
from multiprocessing.pool import ThreadPool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = ROOT / "model"
OUT = ROOT / "rundir/hang/share"
PARTS = "ar_arb aw_arb burst_hold r_route ram rd_split wr_split copy_sys".split()
COUNTERS = ("pwr_q", "prd_q", "cwr_q", "crd_q")       # of rv_if: every action of every part loads or pops

# Smaller sizes: (file, pattern, text). A burst has up to 2 beats instead of 16, and what has to hold two bursts still does.
SMALL = [("burst_hold", r"parameter int LOG2 = 5", "parameter int LOG2 = 2"),
         ("rd_split", r"parameter int LOG2 = 8", "parameter int LOG2 = 2"),
         ("rd_split", r"if \(LOG2 < 8\) \$fatal\([^;]*;", ""),
         ("wr_split", r"parameter int LOG2 = 4", "parameter int LOG2 = 1")]
WAITS = r"\(at == idx_t'\(k\) \|\| none\) && "
MUTANTS = {"hold-early": [("burst_hold", r" && aw_sent != whole", "")],
           "read-no-wait": [("rd_split", WAITS, "")],
           "write-no-wait": [("wr_split", WAITS, "")]}

# case: channels, memories, planted bug, clocks that must be searched without a find (None: a stop must be found)
CASES = {"c1m2": (1, 2, None, 28), "c2m1": (2, 1, None, 20), "c2m2": (2, 2, None, 24), "c4m1": (4, 1, None, 18), "c2m4": (2, 4, None, 20),
         "c2m1-hold-early": (2, 1, "hold-early", None), "c2m2-hold-early": (2, 2, "hold-early", None),
         "c1m2-read-no-wait": (1, 2, "read-no-wait", None), "c1m2-write-no-wait": (1, 2, "write-no-wait", None)}


def sources(d, mutant):
    """Copies of the parts with the small sizes and the planted bug; each pattern must be there exactly once."""
    text = {p: (MODEL / f"system/{p}.sv").read_text() for p in PARTS}
    for part, pat, new in SMALL + (MUTANTS[mutant] if mutant else []):
        text[part], n = re.subn(pat, new, text[part])
        assert n == 1, f"{part}: {pat} found {n} times"
    for p in PARTS:
        (d / f"{p}.sv").write_text(text[p])
    return [MODEL / f for f in ("rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv")] \
        + [HERE / "channel.sv"] + [d / f"{p}.sv" for p in PARTS]


def add_stop(netlist, channels, counts):
    """Adds the output `bad` to the flat netlist: nothing moves, no channel must move, and one is busy; or, with `counts`, a count is wrong."""
    (m,) = netlist["modules"].values()
    nets, cells = m["netnames"], m["cells"]
    fresh = 1 + max(b for n in nets.values() for b in n["bits"] if isinstance(b, int))

    def gate(kind, a, b=None):
        nonlocal fresh
        par = {"A_SIGNED": 0, "A_WIDTH": len(a), "Y_WIDTH": 1}
        con = {"A": a}
        if b is not None:
            par.update(B_SIGNED=0, B_WIDTH=len(b))
            con["B"] = b
        out, fresh = [fresh], fresh + 1
        cells[f"stop${fresh}"] = dict(hide_name=1, type=kind, parameters=par, attributes={}, port_directions={**{k: "input" for k in con}, "Y": "output"},
                                      connections={**con, "Y": out})
        return out

    own = {b: n for n, v in nets.items() if n.split(".")[-1] in COUNTERS and not re.match(r'(job|done)\d', n) for b in v["bits"]}
    moves, seen = [], set()
    for c in list(cells.values()):
        if "ff" not in c["type"]:
            continue
        assert c["type"] == "$dff", c["type"]
        q = c["connections"]["Q"]
        if any(b in own for b in q):
            moves += gate("$ne", c["connections"]["D"], q)
            seen |= {own[b] for b in q if b in own}
    pick = lambda what: [b for k in range(channels) for b in nets[f"ch{k}.{what}"]["bits"]]
    still = gate("$logic_not", moves + pick("must"))
    bad = gate("$reduce_or", gate("$logic_and", still, gate("$reduce_or", pick("busy"))) + (pick("wrong") if counts else []))
    m["ports"]["bad"] = dict(direction="output", bits=bad)
    nets["bad"] = dict(hide_name=0, bits=bad, attributes={})
    return len(seen)


def run(cmd, log):
    with open(log, "w") as f:
        if subprocess.run(list(map(str, cmd)), stdout=f, stderr=subprocess.STDOUT).returncode:
            sys.exit(f"failed: {log}")
    return Path(log).read_text()


def build(case, burst, count):
    n, m, mutant, _ = CASES[case]
    d = OUT / case
    d.mkdir(parents=True, exist_ok=True)
    defs = [f"CH{n}", f"MEM{m}", "DW=32", "AW=18", f"SHARE_BURST={burst}", f"SHARE_COUNT={count}", "RV_IF_NO_ASSERT", "SYNTHESIS"]
    files = sources(d, mutant)
    (d / "a.ys").write_text(f"""read_slang {' '.join('-D' + x for x in defs)} {' '.join(map(str, files))} --top copy_sys
hierarchy -top copy_sys; proc; flatten; setundef -undriven -anyseq; opt_clean
memory_collect; delete t:$mem_v2 r:SIZE>1000 %i; setundef -undriven -anyseq
memory_map; setundef -anyseq; opt -full; dffunmap; opt_clean; setattr -unset init
write_json {d}/a.json
""")
    run(["yosys", "-q", "-s", d / "a.ys"], d / "a.log")
    net = json.loads((d / "a.json").read_text())
    links = add_stop(net, n, not mutant)
    (d / "b.json").write_text(json.dumps(net))
    # reset in the first clock only: `first` is 0 at the start
    (d / "top.v").write_text("""module top(input clk, output bad);
  reg first = 0; always @(posedge clk) first <= 1;
  wire b; copy_sys s(.clk(clk), .rst(!first), .bad(b)); assign bad = first && b;
endmodule
""")
    (d / "b.ys").write_text(f"""read_json {d}/b.json
read_verilog {d}/top.v
hierarchy -top top; proc; flatten; setundef -undriven -anyseq; setundef -anyseq; opt -full
delete t:$assert; clean -purge
setundef -init -zero; techmap; dffunmap; simplemap; aigmap; opt_clean
write_aiger -zinit {d}/s.aig
""")
    run(["yosys", "-s", d / "b.ys"], d / "b.log")
    return d, links


def check(case, a):
    n, m, mutant, want = CASES[case]
    t = time.time()
    d, links = build(case, a.burst, a.count)
    prep = f"read_aiger {d}/s.aig; strash; scorr; dc2; scorr; print_stats; "
    log = run(["yosys-abc", "-c", prep + (f"pdr -T {a.seconds}" if a.prove else f"bmc3 -T {a.seconds} -F {a.clocks}")], d / "abc.log")
    regs = re.findall(r"lat =\s*(\d+)", log)
    hit = re.search(r"asserted in frame (\d+)", log)
    proved = "Property proved" in log
    clean = int((re.findall(r"No output asserted in (\d+) frames", log) or [0])[-1])
    ok = bool(hit) if want is None else not hit and (proved or not a.prove and clean >= want)
    says = f"STOP after {hit[1]} clocks" if hit else "proved: no stop" if proved else f"no stop in {clean} clocks" if clean else "not decided"
    print(f"{case:20} {says:23} {links} links, {regs[-1] if regs else '?'} registers, {time.time() - t:.0f} s   "
          + ("as expected" if ok else f"NOT AS EXPECTED: {'a stop' if want is None else f'no stop in {want} clocks'}"), flush=True)
    return ok


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cases", nargs="*", default=[])
    p.add_argument("--list", action="store_true")
    p.add_argument("--prove", action="store_true", help="try to prove it for any number of clocks (undecided so far)")
    p.add_argument("--seconds", type=int, default=40)
    p.add_argument("--clocks", type=int, default=60)
    p.add_argument("--burst", type=int, default=2, help="longest burst, in beats")
    p.add_argument("--count", type=int, default=3, help="bits of the counters of a channel")
    a = p.parse_args()
    if a.list:
        print("\n".join(CASES))
    else:
        sys.exit(0 if all(list(ThreadPool(2).map(lambda c: check(c, a), a.cases or CASES, 1))) else 1)
