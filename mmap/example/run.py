"""Does the map library do what it says?   python mmap/example/run.py [check ...]   (needs the pinned yosys and verilator on PATH)

- the decoder: right at all 65536 addresses; overlapping and misaligned regions do not elaborate (Verilator and yosys)
- the crossbar's map: silent when right (two configurations), every access answered as the windows say
- wrong maps beside the same crossbar: each one is caught, the right one is not
- the passive modules add no cells: yosys counts with and without them are equal"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
OUT = REPO / "rundir/mmap/example"
LIB = [str(REPO / "mmap/lib" / f) for f in ("mmap_pkg.sv", "mmap_lib.sv", "mmap_axi.sv")]
VENDOR = [str(REPO / "packages/verilog-axi/rtl" / f"{m}.v") for m in """axi_crossbar axi_crossbar_wr axi_crossbar_rd
    axi_crossbar_addr axi_register_wr axi_register_rd arbiter priority_encoder axi_ram""".split()]
DESIGN = [*LIB, *VENDOR, str(HERE / "example.sv")]
# The assertion each wrong map must set off; others may fire as well.
WRONG = dict(wrong_base="a_port", wrong_port="a_port", too_small="a_port", too_big="a_left", wrong_connect="a_left", split="a_whole",
             moved="a_same", small_ram="a_mapped", none="a_none")


def sh(name, *cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    (OUT / f"{name}.log").write_text(r.stdout + r.stderr)
    return r.returncode, r.stdout + r.stderr


def need(ok, text):
    if not ok:
        raise RuntimeError(text)


def simulate(name, top, files, *flags):
    rc, log = sh(name + ".build", "verilator", "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "-Wno-TIMESCALEMOD", *flags, "--top", top,
                 "--Mdir", str(OUT / name), *files)
    need(rc == 0, f"{name} does not build, see {OUT / name}.build.log")
    ours = [x for x in log.splitlines() if x.startswith("%Warning") and "/mmap/" in x]
    need(not ours, f"{name}: {len(ours)} warnings in our files, first: {ours[:1]}")
    _, log = sh(name + ".sim", str(OUT / name / f"V{top}"), "+verilator+error+limit+1000000")
    need("DONE" in log, f"{name} does not finish")
    return log


def answers(log, windows, no_write):
    """Every access is answered OKAY (0) inside a window its port is connected to, else DECERR (3)."""
    acc = re.findall(r"ACC (\d) (\w) (\w+) (\d)", log)
    for s, d, a, resp in acc:
        port = next((p for p, base, size in windows if int(a, 16) >> size == base >> size), None)
        want = 3 if port is None or (d == "w" and (int(s), port) in no_write) else 0
        need(int(resp) == want, f"port {s} {d} {a}: answer {resp}, expected {want}")
    need(len({x[3] for x in acc}) == 2, "both answers must occur")
    return len(acc)


def decoder():
    f = [LIB[0], LIB[1], str(HERE / "decode.sv")]
    log = simulate("decode", "decode_tb", f)
    need("BAD" not in log, "the decoder is wrong")
    for bad, text in (("OVERLAP", "overlap"), ("MISALIGNED", "not a multiple")):
        for tool, cmd in (("verilator", ["verilator", "--lint-only", f"+define+{bad}", "--top", "decode", *f]),
                          ("yosys", ["yosys", "-p", f"read_slang -D{bad} --top decode {' '.join(f)}"])):
            rc, log = sh(f"{bad}.{tool}", *cmd)
            need(rc != 0 and text in log, f"{tool} accepts a map with {bad}")
    return "65536 addresses right; overlapping and misaligned regions refused by both tools"


def explicit_windows():
    log = simulate("explicit", "tb", [*DESIGN, str(HERE / "tb.sv")])
    need("%Error" not in log, "a right map complains")
    return f"{answers(log, [(0, 0x10000, 16), (1, 0x40000, 16)], {(1, 1)})} accesses, no complaint; " + after_error()


def after_error():
    """A fact about the crossbar, not about the maps: systems built on it must not make a decode error from idle."""
    _, log = sh("after_error.sim", str(OUT / "explicit/Vtb"), "+after_error")
    n = re.findall(r"ACC 0 r (\w+) (\d)", log)
    need("TIMEOUT" in log and n == [("00010000", "0"), ("00000000", "3")], f"the crossbar no longer hangs after an error: {n}")
    return "crossbar hangs after a decode error (known)"


def default_windows():
    log = simulate("default", "tb", [*DESIGN, str(HERE / "tb.sv")], "+define+REGIONS2")
    need("%Error" not in log, "a right map complains")
    return f"{answers(log, [(0, 0, 13), (1, 0x10000, 16), (1, 0x20000, 12)], {(1, 1)})} accesses, no complaint"


def wrong_maps():
    log = simulate("wrong", "tb", [*DESIGN, str(HERE / "tb.sv")], "+define+WRONG")
    out = []
    for name, label in WRONG.items():
        first = re.search(rf"mmap \S*\.{name}\.(\S*{label}): (.*)", log)
        need(first, f"{name} is not caught by {label}")
        out.append(f"\n    {name:14} {first[1]}: {first[2]}")
    for name in ("right", "xbar_map"):
        need(f".{name}." not in log, f"{name} complains")
    return "each is caught by the assertion meant for it:" + "".join(out)


def cells():
    n = []
    for maps in (0, 1):
        rc, log = sh(f"cells{maps}", "yosys", "-p", f"read_slang --keep-hierarchy --ignore-initial -G MAPS={maps} --top example {' '.join(DESIGN)}; ls; "
                     "synth -flatten -run begin:fine; opt_clean -purge; stat")      # stops before the RAMs become flip-flops
        need(rc == 0, f"yosys fails, see {OUT}/cells{maps}.log")
        n.append(re.findall(r"^\s+(\d+)\s.*?(\$\w+|cells)\s*$", log[log.rindex("Printing statistics"):], re.M))
        need(("mmap_route" in log) == bool(maps), "the map modules are not where they should be")
    need(n[0] and n[0] == n[1], f"not equal: {n}")
    return f"equal for every cell type, {dict((t, c) for c, t in n[0])['cells']} cells"


def main(names):
    OUT.mkdir(parents=True, exist_ok=True)
    rc = 0
    checks = [decoder, explicit_windows, default_windows, wrong_maps, cells]
    checks = [c for c in checks if not names or c.__name__ in names]
    with ThreadPoolExecutor(2) as pool:
        for check, job in [(c, pool.submit(c)) for c in checks]:
            try:
                print(f"ok    {check.__name__}: {job.result()}")
            except Exception as e:
                rc = 1
                print(f"FAIL  {check.__name__}: {e}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
