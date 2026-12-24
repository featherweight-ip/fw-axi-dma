"""Run the axi_dma bench. Use the project environment: direnv exec . python bench/run.py ...

  run.py                                   the baseline: original, G-form and P-form in all four configurations, 3 seeds,
                                           two jobs at a time; the models' traces must equal the original's
  run.py gform [--cfg dw32] [--seeds 1 2]  one design
  run.py gform --mutant rd-pace --strict   with a planted bug (checks/hang/mutate.py), also with strict subordinates
  run.py --with new/rd_addr.sv --aw 32     the original, the G-form, and the G-form with these files in place of its own
                                           (from rules/check.py -o, made with the same AW and DW)

Designs: orig (verilog-axi, unmodified), gform, pform (model/). Strict subordinates are legal but awkward: +awaitw takes no
AW before W data, +rout=1 accepts one read burst at a time. Builds are kept in rundir/bench and reused while the sources
and the tool are the same."""
import argparse
import hashlib
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = Path(os.environ.get("IVPM_PACKAGES", ROOT / "packages"))
OUT = ROOT / "rundir/bench"
sys.path[:0] = [str(ROOT / "checks/hang"), str(ROOT)]
from chanlib import RV_IF  # noqa: E402
from mutate import EDITS, mutate  # noqa: E402

CFGS = {"dw32": ["-DDW=32"], "dw32u": ["-DDW=32", "-DUNAL"], "dw64": ["-DDW=64"], "dw64u": ["-DDW=64", "-DUNAL"]}
DESIGNS = ("orig", "gform", "pform")
MODS = {"rd": ("rd_addr", "rd_cmd_chan", "rd_data", "rd_eng_top"), "wr": ("wr_eng", "wr_sts_chan", "wr_sts", "wr_eng_top")}
NORMAL, STRICT = "normal", ("+awaitw", "+rout=1")


def sources(design):
    kit, orig, model = PKG / "fw-proto-axi/src", PKG / "verilog-axi/rtl", ROOT / "model"
    fs = [kit / "core/fw_proto_axi4_defs_pkg.sv", kit / "checker/axi4_checker.sv", orig / "axi_dma.v"]
    if design == "orig":
        fs += [orig / "axi_dma_rd.v", orig / "axi_dma_wr.v"]
    else:
        fs += [RV_IF]
        for side, mods in MODS.items():
            fs += [model / f"{side}_eng_top_types_pkg.sv"] + [model / design / f"{m}.sv" for m in mods]
            fs += [model / f"shell/axi_dma_{side}_shell.v"]
    return fs + [ROOT / "bench/bench.sv"]


def build(design, cfg, buf=1, mutant=None, maxout=4, swap=(), aw=None):
    """The simulator's path. Copies nothing back: a mutant is edited in the build directory. swap: files used in place of
    the design's files of the same name (before the mutant's edit)."""
    texts = {f: f.read_text() for f in sources(design)}
    for new in map(Path, swap):
        f = next((f for f in texts if f.name == new.name and ROOT / "model" in f.parents), None)
        if not f:
            raise SystemExit(f"--with {new}: {design} has no {new.name}")
        texts[f] = new.read_text()
    if mutant:
        name = "wr_eng.sv" if mutant == "mut" else "rd_addr.sv"
        f = ROOT / "model" / design / name
        texts[f] = mutate(mutant, texts[f])
    opts = CFGS[cfg] + [f"-DRV_BUF={buf}", f"-DMAXOUT={maxout}"] + ([f"-DAW={aw}"] if aw else [])
    ver = subprocess.run(["verilator", "--version"], capture_output=True, text=True, check=True).stdout
    key = hashlib.sha256("\0".join([ver, *opts, *(f"{f.name}\0{t}" for f, t in texts.items())]).encode()).hexdigest()[:12]
    d = OUT / f"{design}-{cfg}{'-with' if swap else ''}{'-' + mutant if mutant else ''}-b{buf}-{key}"
    if not (d / "ok").exists():
        (d / "src").mkdir(parents=True, exist_ok=True)
        for f, t in texts.items():
            (d / "src" / f.name).write_text(t)
        r = subprocess.run(["verilator", "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "-Wno-MULTIDRIVEN",
                            "-CFLAGS", "-O0", "-j", "1", "--Mdir", str(d / "obj"), "-o", "simv", *opts,
                            *(str(d / "src" / f.name) for f in texts), "--top-module", "tb"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (d / "build.log").write_text(r.stdout)
        if r.returncode:
            raise SystemExit(f"build failed: {d}/build.log\n" + "\n".join(r.stdout.splitlines()[-8:]))
        (d / "ok").touch()
    return d


def sim(d, seed, mode=NORMAL, limit=400000, extra=()):
    """(ok, cycles, text). The trace is left in <build>/<seed><mode>.trc."""
    trc = d / f"s{seed}{'' if mode == NORMAL else mode}.trc"
    args = [str(d / "obj/simv"), f"+seed={seed}", f"+limit={limit}", f"+trace={trc}", *([] if mode == NORMAL else [mode]), *extra]
    r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300)
    b = [x for x in r.stdout.splitlines() if x.startswith("B1")]
    m = re.search(r"cycles=(\d+)", " ".join(b))
    err = next((x for x in b if x.startswith("B1 errors")), "")
    clean = r.returncode == 0 and m and err and not re.search(r"[1-9]", err.split(":", 1)[1].replace("m_axi", ""))
    hang = any("HANG" in x for x in b)
    st = re.search(r"rd_status=\d+|$", " ".join(b))[0] + " " + re.search(r"wr_status=\d+|$", " ".join(b))[0]
    return bool(clean and not hang and "status_err=0" in " ".join(b)), int(m[1]) if m else 0, \
        ("HANG " + st) if hang else "ok" if clean else "FAIL " + " | ".join(b or r.stdout.splitlines()[-2:]), trc


def one(design, cfg, seeds, buf=1, mutant=None, strict=False, maxout=4, swap=(), aw=None):
    d = build(design, cfg, buf, mutant, maxout, swap, aw)
    return [(design, cfg, s, m, *sim(d, s, m)) for s in seeds for m in ((NORMAL, *STRICT) if strict else (NORMAL,))]


def show(rows):
    for design, cfg, s, m, ok, cyc, text, _ in rows:
        print(f"{design:6} {cfg:6} seed {s} {m:8} cycles {cyc:7}  {text}", flush=True)


def baseline(seeds, swap=(), aw=None, strict=False):
    """Every design in every configuration, traces against the original's. With swap: original, G-form, swapped G-form."""
    cols = {"orig": (), "gform": (), "with": swap} if swap else dict.fromkeys(DESIGNS, ())
    jobs = [(d, c) for c in CFGS for d in cols]
    with ThreadPoolExecutor(2) as ex:         # one build peaks at about 300 MB
        res = dict(zip(jobs, ex.map(lambda j: one("gform" if j[0] == "with" else j[0], j[1], seeds, strict=strict,
                                                 swap=cols[j[0]], aw=aw), jobs)))
    bad = 0
    print(f"{'config':8}{'seed':6}{'mode':10}" + "".join(f"{d + ' cycles':>16}" for d in cols) + "   traces")
    for c in CFGS:
        for row in zip(*(res[d, c] for d in cols)):
            s, mode = row[0][2:4]
            ref = row[0][7].read_bytes()
            same = all(r[7].read_bytes() == ref for r in row) and len(ref) > 0
            ok = all(r[4] for r in row) and same
            bad += not ok
            print(f"{c:8}{s:<6}{mode:10}" + "".join(f"{r[5]:16}" for r in row) + "   " + ("same" if same else "DIFFER")
                  + ("" if ok else "   " + "; ".join(r[6] for r in row)))
    n = sum(len(res["orig", c]) for c in CFGS)
    print(f"\n{n - bad}/{n} pass with traces equal to the original's")
    return bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("design", nargs="?", choices=DESIGNS)
    p.add_argument("--cfg", choices=CFGS, default="dw32")
    p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    p.add_argument("--buf", type=int, default=1, help="buffer entries on each side of a channel (gform: at least 1)")
    p.add_argument("--maxout", type=int, default=4, help="descriptors in flight per direction")
    p.add_argument("--mutant", choices=EDITS)
    p.add_argument("--strict", action="store_true", help="also run each strict subordinate")
    p.add_argument("--with", dest="swap", nargs="+", default=[], metavar="FILE",
                   help="use these files in place of the G-form's files of the same name")
    p.add_argument("--aw", type=int, help="address width (default 16)")
    a = p.parse_args()
    if a.swap and a.design not in (None, "gform"):
        p.error("--with replaces files of the G-form")
    if not a.design:
        return 1 if baseline(a.seeds, a.swap, a.aw, a.strict) else 0
    if a.mutant and a.design != "gform":
        p.error("the mutants are edits of the G-form")
    rows = one(a.design, a.cfg, a.seeds, a.buf, a.mutant, a.strict, a.maxout, a.swap, a.aw)
    show(rows)
    return 0 if all(r[4] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
