"""What the checks under mmap/ share: the file lists, and running a tool with its output kept in a log."""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.append(str(REPO))
from chanlib import RV_IF  # noqa: E402
RTL = REPO / "packages/verilog-axi/rtl"
LIB = [str(REPO / "mmap/lib" / f) for f in ("mmap_pkg.sv", "mmap_lib.sv", "mmap_axi.sv")]
VENDOR = [str(RTL / f"{m}.v") for m in """axi_crossbar axi_crossbar_wr axi_crossbar_rd axi_crossbar_addr axi_register_wr
    axi_register_rd arbiter priority_encoder axi_ram""".split()]


def sh(log, *cmd):
    """(exit code, output). The output is kept in the file `log`.log."""
    r = subprocess.run(cmd, capture_output=True, text=True)
    Path(f"{log}.log").write_text(r.stdout + r.stderr)
    return r.returncode, r.stdout + r.stderr


def need(ok, text):
    if not ok:
        raise RuntimeError(text)


def map_text(sv):
    """The statements in SystemVerilog text that make up its maps: the regions, and the instances of map modules with their connections."""
    return re.findall(r"^ *((?:localparam region_t|mmap_\w+ (?:#|\w+ \())[^;]*;)", sv, re.M)


def simulate(out, top, files, *flags, run=()):
    """Builds in directory `out`, runs to DONE, gives the output. No warnings are allowed in our own files."""
    rc, log = sh(f"{out}.build", "verilator", "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "-Wno-TIMESCALEMOD", *flags, "--top", top,
                 "--Mdir", str(out), *files)
    need(rc == 0, f"{out.name} does not build, see {out}.build.log")
    ours = [x for x in log.splitlines() if x.startswith("%Warning") and "/mmap/" in x]
    need(not ours, f"{out.name}: {len(ours)} warnings in our files, first: {ours[:1]}")
    _, log = sh(f"{out}.sim", str(out / f"V{top}"), "+verilator+error+limit+1000000", *run)
    need("DONE" in log, f"{out.name} does not finish")
    return log


def main(out, checks, names):
    """Runs the named checks (all, if none is named), two at a time. The exit code."""
    out.mkdir(parents=True, exist_ok=True)
    rc = 0
    checks = [c for c in checks if not names or c.__name__ in names]
    with ThreadPoolExecutor(2) as pool:
        for check, job in [(c, pool.submit(c)) for c in checks]:
            try:
                print(f"ok    {check.__name__}: {job.result()}")
            except Exception as e:
                rc = 1
                print(f"FAIL  {check.__name__}: {e}")
    return rc
