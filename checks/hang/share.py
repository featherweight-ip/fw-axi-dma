"""Can the shared parts of the copy system stop for good? share.py [case ...] [--list] [--prove] [--seconds N] [--clocks N]

Takes model/system/copy_sys.sv as it is, with its arbiters, routers, splitters, burst_hold and memories, and puts `channel.sv` in the
place of each copy channel. Searches for a state in which a copy is open, nothing moves, and no channel is obliged to move. README, "Shared parts".
--prove shows it for any number of clocks, with the relations of relations.svh."""
import argparse, json, re, subprocess, sys, time
from multiprocessing.pool import ThreadPool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = ROOT / "model"
OUT = ROOT / "rundir/hang/share"
sys.path.append(str(ROOT))
from chanlib import RV_IF  # noqa: E402
PARTS = "ar_arb aw_arb burst_hold r_route ram rd_split wr_split copy_sys".split()
COUNTERS = ("pwr_q", "prd_q", "cwr_q", "crd_q")       # of rv_if: every action of every part loads or pops

# Sizes: the longest burst in beats, bits of the counters of a channel, LOG2 of burst_hold, rd_split and wr_split. The search needs small ones, in
# which what has to hold two bursts still does; --full has those of the source.
SMALL = dict(BURST=2, COUNT=3, HOLD=2, RD=2, WR=1)
FULL = dict(BURST=16, COUNT=8, HOLD=5, RD=8, WR=4)
LOG2 = [("burst_hold", 5, "HOLD"), ("rd_split", 8, "RD"), ("wr_split", 4, "WR")]
WAITS = r"\(at == idx_t'\(k\) \|\| none\) && "
MUTANTS = {"hold-early": [("burst_hold", r" && aw_sent != whole", "")],
           "read-no-wait": [("rd_split", WAITS, "")],
           "write-no-wait": [("wr_split", WAITS, "")]}

# case: channels, memories, planted bug, clocks that must be searched without a find (None: a stop must be found)
CASES = {"c1m2": (1, 2, None, 28), "c2m1": (2, 1, None, 20), "c2m2": (2, 2, None, 24), "c4m1": (4, 1, None, 18), "c2m4": (2, 4, None, 20),
         "c2m1-hold-early": (2, 1, "hold-early", None), "c2m2-hold-early": (2, 2, "hold-early", None),
         "c1m2-read-no-wait": (1, 2, "read-no-wait", None), "c1m2-write-no-wait": (1, 2, "write-no-wait", None)}

PROOF_ONLY = {"c8m1": (8, 1, None, 0), "c4m4": (4, 4, None, 0), "c8m4": (8, 4, None, 0)}    # too large for the search
ALL = CASES | PROOF_ONLY


def sources(d, mutant, relations, size):
    """Copies of the parts with the small sizes and the planted bug; each pattern must be there exactly once."""
    text = {p: (MODEL / f"system/{p}.sv").read_text() for p in PARTS}
    edits = [(part, rf"parameter int LOG2 = {real}\b", f"parameter int LOG2 = {size[name]}") for part, real, name in LOG2]
    if size["RD"] < 8:
        edits.append(("rd_split", r"if \(LOG2 < 8\) \$fatal\([^;]*;", ""))
    for part, pat, new in edits + (MUTANTS[mutant] if mutant else []):
        text[part], n = re.subn(pat, new, text[part])
        assert n == 1, f"{part}: {pat} found {n} times"
    if relations:
        head, tail = text["copy_sys"].rsplit("endmodule", 1)
        text["copy_sys"] = head + (HERE / "relations.svh").read_text() + "endmodule" + tail
    for p in PARTS:
        (d / f"{p}.sv").write_text(text[p])
    return [RV_IF] + [MODEL / f for f in ("rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv")] \
        + [HERE / "channel.sv"] + [d / f"{p}.sv" for p in PARTS]


def add_stop(netlist, channels, counts, relations):
    """Adds the output `bad` to the flat netlist: nothing moves, no channel must move, and one is busy; or, with `counts`, a count is wrong;
    or, with `relations`, one of relations.svh is broken or a register changes while nothing moves."""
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
    outside = {b for n, v in nets.items() if re.match(r'(job|done)\d', n) for b in v["bits"]}
    moves, changes, seen = [], [], set()
    for c in list(cells.values()):
        if "ff" not in c["type"]:
            continue
        assert c["type"] == "$dff", c["type"]
        q = c["connections"]["Q"]
        if any(b in own for b in q):
            moves += gate("$ne", c["connections"]["D"], q)
            seen |= {own[b] for b in q if b in own}
        elif relations and not outside & set(q):
            changes += gate("$ne", c["connections"]["D"], q)
    pick = lambda what: [b for k in range(channels) for b in nets[f"ch{k}.{what}"]["bits"]]
    still = gate("$logic_not", moves + pick("must"))
    terms = {"stop": gate("$logic_and", still, gate("$reduce_or", pick("busy")))}
    if counts:
        terms["wrong"] = gate("$reduce_or", pick("wrong"))
    if relations:
        for name in ("rel_ch", "rel_mem", "rel_len"):
            terms |= {f"{name}[{k}]": gate("$logic_not", [b]) for k, b in enumerate(nets[name]["bits"])}
        terms["change"] = gate("$logic_and", gate("$logic_not", moves), gate("$reduce_or", changes))
    bad = sum(terms.values(), [])
    m["ports"]["bad"] = dict(direction="output", bits=bad)
    nets["bad"] = dict(hide_name=0, bits=bad, attributes={})
    return len(seen), list(terms)


def run(cmd, log):
    with open(log, "w") as f:
        if subprocess.run(list(map(str, cmd)), stdout=f, stderr=subprocess.STDOUT).returncode:
            sys.exit(f"failed: {log}")
    return Path(log).read_text()


def build(case, size, relations):
    n, m, mutant, _ = ALL[case]
    d = OUT / case
    d.mkdir(parents=True, exist_ok=True)
    defs = [f"CH{n}", f"MEM{m}", "DW=32", "AW=18", *(f"SHARE_{k}={v}" for k, v in size.items()), "RV_IF_NO_ASSERT", "SYNTHESIS"]
    files = sources(d, mutant, relations, size)
    (d / "a.ys").write_text(f"""read_slang {' '.join('-D' + x for x in defs)} {' '.join(map(str, files))} --top copy_sys
hierarchy -top copy_sys; proc; flatten; setundef -undriven -anyseq; opt_clean
memory_collect; delete t:$mem_v2 r:SIZE>1000 %i; setundef -undriven -anyseq
memory_map; setundef -anyseq; opt -full; dffunmap; opt_clean; setattr -unset init
write_json {d}/a.json
""")
    run(["yosys", "-q", "-s", d / "a.ys"], d / "a.log")
    net = json.loads((d / "a.json").read_text())
    links, terms = add_stop(net, n, not mutant, relations)
    (d / "b.json").write_text(json.dumps(net))
    # reset in the first clock only: `first` is 0 at the start
    (d / "top.v").write_text(f"""module top(input clk, output [{len(terms) - 1}:0] bad);
  reg first = 0; always @(posedge clk) first <= 1;
  wire [{len(terms) - 1}:0] b; copy_sys s(.clk(clk), .rst(!first), .bad(b)); assign bad = first ? b : 0;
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
    return d, links, terms


def check(case, a):
    n, m, mutant, want = ALL[case]
    t = time.time()
    d, links, terms = build(case, FULL if a.full else SMALL, a.prove)
    prep = f"read_aiger {d}/s.aig; strash; "
    if a.prove:     # the start: nothing broken in the first clocks (this also names a broken term). The step: if no term is, none is after a clock.
        steps = f"print_stats; bmc3 -T {a.seconds} -F {40 if mutant else 5}; orpos; ind -F 2 -C 0 -T {a.seconds}"
    else:
        steps = f"scorr; dc2; scorr; print_stats; bmc3 -T {a.seconds} -F {a.clocks}"
    log = run(["yosys-abc", "-c", prep + steps], d / "abc.log")
    regs = re.findall(r"lat =\s*(\d+)", log)
    hit = re.search(r"Output (\d+) of miter .* asserted in frame (\d+)", log)
    clean = int((re.findall(r"No output asserted in (\d+) frames", log) or [0])[-1])
    proved = not hit and clean >= 3 and "Networks are equivalent" in log
    what = hit and terms[int(hit[1])]
    good = proved if a.prove else not hit and clean >= (want or 0)
    ok = bool(hit) if want is None else good
    says = f"{what.replace('stop', 'STOP')} after {hit[2]} clocks" if hit else "proved: no stop" if proved else f"no stop in {clean} clocks" if clean else "not decided"
    print(f"{case:20} {says:23} {links} links, {regs[0 if a.prove else -1] if regs else '?'} registers, {time.time() - t:.0f} s   "
          + ("as expected" if ok else "NOT AS EXPECTED: " + ("a find" if want is None else "a proof" if a.prove else f"no stop in {want} clocks")), flush=True)
    return ok


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cases", nargs="*", default=[])
    p.add_argument("--list", action="store_true")
    p.add_argument("--prove", action="store_true", help="prove it for any number of clocks, with relations.svh; a planted bug must break a relation")
    p.add_argument("--seconds", type=int, help="limit of a solver run; 40, or 240 with --prove")
    p.add_argument("--clocks", type=int, default=60)
    p.add_argument("--full", action="store_true", help="the sizes of the source, bursts of up to 16 beats")
    a = p.parse_args()
    a.seconds = a.seconds or (240 if a.prove else 40)
    if a.list:
        print("\n".join(ALL))
    else:
        sys.exit(0 if all(list(ThreadPool(2).map(lambda c: check(c, a), a.cases or (ALL if a.prove else CASES), 1))) else 1)
