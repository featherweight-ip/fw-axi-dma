"""Area, shortest period and cycles of the engines before and after each rule. SYNTHESIS ONLY: no placement, no wires, ideal
clock (sky130hd, tt, 25C, 1.8V). Real periods are longer, and a gain seen here can go away in placement.

  python checks/ppa/run.py [--aw 32] [--dw 32] [--rule buffer] [-v]     -v also prints every recipe

yosys synthesizes, OpenSTA times the netlist (inputs at 0, outputs due at the edge). The same engine gives periods from
2.7 to 7.5 ns depending on the abc script, so one run proves nothing: every design goes through the same recipes and is
compared with its "before" recipe by recipe. `own` is yosys's own abc script, which leaves long carry chains; `fast K` are
delay scripts that differ only in the cut size K of one step, a choice with no meaning for the design. So their spread is
the noise. A change is called a gain or a loss only if all the `fast` recipes agree on its sign; else "none".
abc's delay target is not varied: it had no effect on these engines (same netlist from 0.5 to 6 ns).

The "after" files are made here by rules/check.py: a refused rule has no result. "alone" is the rewritten module with the
buffers of its channels and nothing else. Cycles are of the read engine alone (latency.sv); bench/run.py has the rest."""
import argparse
import os
import re
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.append(str(ROOT))
from chanlib import RV_IF  # noqa: E402
PKG = Path(os.environ.get("IVPM_PACKAGES", ROOT / "packages")).resolve()
LIB = PKG / "openroad-pdk-sky130/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib"
STA = PKG / "openroad-bin/bin/sta"
G, OUT = ROOT / "model/gform", ROOT / "rundir/ppa"
MODS = {"rd": ("rd_addr", "rd_cmd_chan", "rd_data", "rd_eng_top"), "wr": ("wr_eng", "wr_sts_chan", "wr_sts", "wr_eng_top")}
KS = (4, 5, 6, 8, 10)
FAST = "strash; ifraig; scorr; strash; if -g -K {K}; strash; dch -f; map -B 0.9 -D 1000; topo; buffer -c; topo; upsize; dnsize"
RECIPES = {"own": None, **{f"fast {k}": FAST.replace("{K}", str(k)) for k in KS}}
# the module of each side with its channels: (channel, type, direction seen from the module)
ALONE = {"rd": ("rd_addr", [("desc", "rd_desc_t", "i"), ("cmd", "rd_cmd_t", "o"), ("ar", "rd_ar_t", "o")]),
         "wr": ("wr_eng", [("desc", "wr_desc_t", "i"), ("aw", "wr_aw_t", "o"), ("axis", "wr_axis_t", "i"), ("w", "wr_w_t", "o"),
                           ("ent", "wr_ent_t", "o")])}


def run(cmd, log):
    r = subprocess.run([str(c) for c in cmd], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log.write_text(r.stdout)
    if r.returncode:
        raise SystemExit(f"{cmd[0]} failed, see {log}\n" + "\n".join(r.stdout.splitlines()[-6:]))
    return r.stdout


def alone(side):
    mod, chans = ALONE[side]
    ports, body = ["input logic clk", "input logic rst"], []
    for c, t, d in chans:
        i, o = ("input", "output") if d == "i" else ("output", "input")
        ports += [f"{i} logic {c}_valid", f"{o} logic {c}_ready", f"{i} {t} {c}_data"]
        body.append(f"rv_if #(.T({t}), .{'PUT' if d == 'i' else 'GET'}_TASK(0)) {c} (clk, rst);")
        body += [f"assign {c}.valid = {c}_valid; assign {c}.data = {c}_data; assign {c}_ready = {c}.ready;" if d == "i" else
                 f"assign {c}_valid = {c}.valid; assign {c}_data = {c}.data; assign {c}.ready = {c}_ready;"]
    return f"module alone import {side}_eng_top_types_pkg::*; ({', '.join(ports)});\n" + "\n".join(body) + \
        f"\n{mod} m (.clk(clk), .rst(rst), " + ", ".join(f".{c}({c})" for c, _, _ in chans) + ");\nendmodule\n"


def rewrite(rule, src, out, defs, *opts):
    run([sys.executable, "rules/check.py", f"rules/{rule}", src, *(x for d in defs for x in ("-D", d)), *opts, "-o", out],
        out.with_suffix(".check.log"))
    return out


# design: (side, the rewritten files it uses, by their name in made() of make)
DESIGNS = {"rd": ("rd", ()), "rd_cs": ("rd", ("carry",)), "rd_seq": ("rd", ("seq",)), "rd_ov": ("rd", ("overlap",)),
           "rd_buf2": ("rd", ("buffer",)), "rd_data2": ("rd", ("data2",)), "rd_both": ("rd", ("carry", "data2")),
           "wr": ("wr", ()), "wr_cs": ("wr", ("carry",)), "wr_data2": ("wr", ("data2",)), "wr_both": ("wr", ("carry", "data2")),
           **{f"{s}_data{n}": (s, (f"data{n}",)) for s in ("rd", "wr") for n in (4, 8, 42, 24)},  # deeper still
           "rd_orig": ("rd", ("orig",)), "wr_orig": ("wr", ("orig",))}  # the original engines, from verilog-axi
ORIG = Path(__file__).resolve().parent / "orig"
DATA = {"rd": ("r", "axis"), "wr": ("axis", "w")}


def make(ex, names, defs, base):
    """{design: (side, rewritten files)}. Every rule must be accepted. The rules' own hang check sees one rule at a time: for a
    design with two rules, run checks/hang/hang.py --with both files."""
    def made(side, kind):
        mod, top = G / f"{ALONE[side][0]}.sv", G / f"{side}_eng_top.sv"
        before, buf = ROOT / "rules/overlap/example/rd_addr.sv", ("--set", "BUF=2")
        if kind == "seq":
            return before
        if kind == "orig":
            return ORIG / top.name
        out = base / kind
        out.mkdir(exist_ok=True)
        if kind == "carry":
            return rewrite("carry_select", mod, out / mod.name, defs)
        if kind == "overlap":
            return rewrite("overlap", before, out / before.name, defs, "--at", "start")
        if kind == "buffer":
            return rewrite("buffer", top, out / top.name, defs, "--at", "cmd_a", *buf)
        # data<N>: N entries on the channels the data goes through; data<NM>: N on the first, M on the second. The buffer rule
        # twice, the second time on its own result
        half = base / f"{kind}_1"
        half.mkdir(exist_ok=True)
        first, second = DATA[side]
        mid = rewrite("buffer", top, half / top.name, defs, "--at", first, "--set", f"BUF={kind[4]}")
        return rewrite("buffer", mid, out / top.name, defs, "--at", second, "--set", f"BUF={kind[-1]}")

    need = dict.fromkeys((DESIGNS[n][0], k) for n in names for k in DESIGNS[n][1])
    done = {x: ex.submit(made, *x) for x in need}
    done = {x: f.result() for x, f in done.items()}
    return {n: (DESIGNS[n][0], [done[DESIGNS[n][0], k] for k in DESIGNS[n][1]]) for n in names}


def files(side, swap):
    """Sources of an engine; swap: files that replace the G-form's file of the same name."""
    if [f.parent for f in swap] == [ORIG]:
        return [ROOT / f"model/{side}_eng_top_types_pkg.sv", PKG / f"verilog-axi/rtl/axi_dma_{side}.v", *swap]
    new = {f.stem: f for f in swap}
    types = f"{side}_eng_top_types_pkg"     # a lowered engine brings its own
    if len(new) != len(swap) or not new.keys() <= {types, *MODS[side]}:
        raise SystemExit(f"cannot use these files together in the {side} engine: {', '.join(map(str, swap))}")
    return [RV_IF, new.get(types, ROOT / f"model/{types}.sv"),
            *(new.get(m, G / f"{m}.sv") for m in MODS[side])]


def measure(job):
    """{recipe: (area um2, period ns, critical path)} of one design."""
    name, side, swap, top, defs, base = job
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    fs = files(side, swap)
    if top == "alone":
        (d / "alone.sv").write_text(alone(side))
        fs = fs[:3] + [d / "alone.sv"]
    (d / "c.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_1\nset_load 9 [all_outputs]\n")
    # no enable flops: abc does not see how many flops an enable drives and leaves the net without buffers
    ys = [f"read_slang -DRV_IF_NO_ASSERT {' '.join('-D' + x for x in defs)} {' '.join(map(str, fs))} --top {top}",
          f"synth -flatten -top {top}", f"dfflibmap -dont_use *edf* -liberty {LIB}", "opt", "design -save pre"]
    tcl = [f"read_liberty {LIB}"]
    for i, (r, script) in enumerate(RECIPES.items()):
        if script:
            (d / f"{i}.abc").write_text(script.replace("; ", "\n") + "\n")
        ys += ["design -load pre", f"abc {f'-script {d}/{i}.abc' if script else '-D 1000'} -constr {d}/c.constr -liberty {LIB} "
               "-dont_use *lpflow* -dont_use *probe*", "opt_clean -purge", f"tee -o {d}/{i}.stat stat -liberty {LIB}",
               f"write_verilog -noattr {d}/{i}.v"]
        tcl += [f"read_verilog {d}/{i}.v", f"link_design {top}", "create_clock -name clk -period 10 [get_ports clk]",
                "set_input_delay 0 -clock clk [all_inputs -no_clocks]", "set_output_delay 0 -clock clk [all_outputs]",
                "set_load 0.009 [all_outputs]", f'puts "RECIPE {r}"', "report_worst_slack -max -digits 4",
                "report_checks -path_delay max"]
    (d / "run.ys").write_text("\n".join(ys) + "\n")
    (d / "run.tcl").write_text("\n".join(tcl) + "\n")
    run(["yosys", "-Q", d / "run.ys"], d / "yosys.log")
    text = run([STA, "-no_splash", "-no_init", "-exit", d / "run.tcl"], d / "sta.log")
    res = {}
    for i, (r, part) in enumerate(zip(RECIPES, text.split("RECIPE ")[1:], strict=True)):
        area = float(re.search(r"Chip area for module.*: ([\d.]+)", (d / f"{i}.stat").read_text())[1])
        slack = float(re.search(r"worst slack max (-?[\d.]+)", part)[1])
        net = (d / f"{i}.v").read_text()
        ends = []
        for e in re.findall(r"^(?:Start|End)point: (\S+)", part, re.M):
            q = re.search(rf" {re.escape(e)} \(.*?\.Q\((.*?)\)\n", net, re.S)
            ends.append(re.sub(r"[\\ ]", "", q[1]) if q else e)
        res[r] = area, 10 - slack, " > ".join(ends)
    return res


def cycles(job):
    """Lines of latency.sv (read engine) or latency_wr.sv (write engine)."""
    name, side, swap, _, defs, base = job
    d = base / name / "sim"
    d.mkdir(parents=True, exist_ok=True)
    run(["verilator", "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "-Wno-MULTIDRIVEN", "-CFLAGS", "-O0", "-j", "1",
         "--Mdir", d, "-o", "simv", *("-D" + x for x in defs), *files(side, swap), ROOT / f"checks/ppa/latency{'_wr' * (side == 'wr')}.sv", "--top-module", "tb"],
        d / "build.log")
    return [x.split()[1:] for x in run([d / "simv"], d / "sim.log").splitlines() if x.startswith("LAT ")]


def verdict(b, a, i, unit):
    """Paired over the fast recipes. b, a: measure() of before and after; i: 0 area, 1 period. Also takes the results of place.py."""
    ds = [a[r][i] - b[r][i] for r in b if r != "own"]
    word = "less" if max(ds) < 0 else "more" if min(ds) > 0 else "same" if not any(ds) else "none (noise)"
    return f"{min(ds):+.{unit}f} .. {max(ds):+.{unit}f} {word}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aw", type=int, default=32)
    p.add_argument("--dw", type=int, default=32)
    p.add_argument("--rule", choices=("carry_select", "overlap", "buffer", "both", "depth", "one"),
                   help="this rule only; both: carry_select with two entries on the data channels; depth: 4 and 8 entries there; "
                        "one: 4 entries on one of them, 2 on the other")
    p.add_argument("-v", action="store_true")
    a = p.parse_args()
    defs, base = [f"AW={a.aw}", f"DW={a.dw}"], OUT / f"a{a.aw}d{a.dw}"
    base.mkdir(parents=True, exist_ok=True)
    rows = [x for x in (("carry_select read", "rd", "rd_cs"), ("carry_select write", "wr", "wr_cs"), ("overlap", "rd_seq", "rd_ov"),
                        ("buffer cmd_a 1>2", "rd", "rd_buf2"), ("buffer r, axis 1>2", "rd", "rd_data2"),
                        ("buffer axis, w 1>2", "wr", "wr_data2"),
                        ("both read", "rd", "rd_both"), ("both write", "wr", "wr_both"),
                        *((f"depth {s} 1>{n}", s, f"{s}_data{n}") for s in ("rd", "wr") for n in (4, 8)),
                        *((f"one {DATA[s][i]}=4, {DATA[s][1 - i]}=2", s, f"{s}_data{n}") for s in ("rd", "wr") for i, n in enumerate((42, 24))))
            if (x[0].startswith(a.rule) if a.rule else not x[0].startswith(("depth", "one")))]
    with ThreadPoolExecutor(2) as ex:
        designs = make(ex, dict.fromkeys(n for row in rows for n in row[1:]), defs, base)
        jobs = {}
        for n, (s, f) in designs.items():
            jobs[n, "engine"] = (n, s, f, f"{s}_eng_top", defs, base)
            if not f or f[0].stem == ALONE[s][0] and len(f) == 1:
                jobs[n, "alone"] = (n + "_alone", s, f, "alone", defs, base)
        lat = {n: ex.submit(cycles, jobs[n, "engine"]) for n in designs if n.startswith("rd")}
        res = dict(zip(jobs, ex.map(measure, jobs.values())))
        lat = {n: f.result() for n, f in lat.items()}
    print(f"AW={a.aw} DW={a.dw}, synthesis only, no placement. Median of {len(KS)} fast recipes; change: smallest .. largest over them\n")
    print(f"{'rule':20}{'measured':9}{'area um2':>17}  {'change':28}{'period ns':>13}  {'change':30}{'own recipe ns':>14}")
    for rule, b, n in rows:
        for part in ("alone", "engine"):
            if (n, part) in res:
                x, y = res[b, part], res[n, part]
                med = [[statistics.median(z[r][i] for r in RECIPES if r != "own") for z in (x, y)] for i in (0, 1)]
                print(f"{rule:20}{part:9}{med[0][0]:8.0f} >{med[0][1]:7.0f}  {verdict(x, y, 0, 0):28}{med[1][0]:5.2f} >{med[1][1]:6.2f}  "
                      f"{verdict(x, y, 1, 2):30}{x['own'][1]:6.2f} >{y['own'][1]:6.2f}")
    for (n, part), r in res.items() if a.v else ():
        for k, (ar, per, path) in r.items():
            print(f"  {n:8}{part:8}{k:9}{ar:8.0f}{per:7.2f}  {path}")
    print("\nread engine alone, cycles (memory answers after 10 cycles, nothing stalls)")
    print(f"{'':10}" + "".join(f"{' '.join(x[:-1]):>22}" for x in next(iter(lat.values()))))
    for n, r in lat.items():
        print(f"{n:10}" + "".join(f"{x[-1]:>22}" for x in r))


if __name__ == "__main__":
    main()
