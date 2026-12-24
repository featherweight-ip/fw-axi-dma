"""Lower the read and write engines through Zuspec synth. A thin driver: it picks sources and options, and changes no design.

  python checks/ppa/lower.py                          every variant, 32-bit data, 16-bit addresses, aligned
  python checks/ppa/lower.py gform lead --dw 64 --unal
  python checks/ppa/lower.py lead --check --cfg dw32 dw64u     lower and run in the bench: traces must equal the original's

Variants: gform, pform (as written), lead (the G-form with the best option set found in fw-hdl-gpform),
safe (lead without the one entry that can hang the write engine),
small (safe with quick short reads, without 17b, and with one address register per engine: least area at the clock period
of the hand-written engines; use this one),
fast (safe with quick short reads: a shorter period for more area),
flag (small with 16c: "nothing left" of a counter kept as a register).
lead-<entry> is lead without that entry, such as lead-wr_eng.aw=0s or lead-17a.
safe+<port>=<depth> is safe with another buffer at that port, such as safe+rd_addr.cmd=1p; several can follow each other.
A lowered engine is kept and reused while its sources, options and the lowering tools are the same.
To try other versions of the tools, set IVPM_PACKAGES to a folder like packages/ with those versions in it.
Output: rundir/ppa/lower/<variant>-dw<n>[u]-aw<n>/{rd,wr}/, with the modules in the order of files.f."""
import argparse
import functools
import hashlib
import os
import re
import shutil
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "rundir/ppa/lower"
os.environ.setdefault("IVPM_PACKAGES", str(ROOT / "packages"))      # where the front end finds fw-hdl-spec
for _p in ("zuspec-synth/src", "fw-hdl-fe-sv/python"):     # import the tools from there too, also when it is another folder
    sys.path.insert(0, str(Path(os.environ["IVPM_PACKAGES"]).resolve() / _p))
sys.path.append(str(ROOT))
from chanlib import RV_IF  # noqa: E402
MODS = {"rd": ("rd_addr", "rd_cmd_chan", "rd_data", "rd_eng_top"), "wr": ("wr_eng", "wr_sts_chan", "wr_sts", "wr_eng_top")}
LEAD_DEPTH = ("rd_addr.ar=2;rd_addr.desc=0h:len;rd_data.cmd=0;wr_eng.desc=0h:len;wr_sts.b=0;wr_sts.ent=0;wr_eng.axis=0;wr_eng.w=2;"
              "rd_data.r=0;rd_data.axis=2;rd_addr.cmd=0c;wr_sts.sts=0c;rd_data.axis=1p;wr_eng.w=1p;rd_addr.ar=0s;wr_eng.aw=0s")
LEAD = {"bypass": "c", "run_compl": "wr_eng.beat", "run_precompute": "rd_addr.issue_ar,wr_eng.issue_aw",
        "run_q3_fix_on": "9a,10c,10s,11a,13a,13c,13s,17a,17b", "run_port_depth": LEAD_DEPTH}
# the lead's wr_eng.aw=0s made W data wait until AW is taken, which hangs with a subordinate that takes W first (bench +awaitw);
# zuspec-synth c0f730d and later split that action, so SMALL has the entry again
SAFE = {**LEAD, "run_port_depth": LEAD_DEPTH.replace(";wr_eng.aw=0s", "")}
# short reads in a row need a command buffer that takes a new entry while the last one is still in use
FAST = {**SAFE, "run_port_depth": SAFE["run_port_depth"] + ";rd_addr.cmd=1p"}
SMALL = {**FAST, "run_q3_fix_on": FAST["run_q3_fix_on"].replace(",17b", ""),
         "run_port_depth": FAST["run_port_depth"] + ";wr_eng.aw=0s;rd_addr.ar=0t"}
FLAG = {**SMALL, "run_q3_fix_on": SMALL["run_q3_fix_on"] + ",16c"}
VARIANTS = {"gform": ("gform", {}), "pform": ("pform", {}), "lead": ("gform", LEAD), "safe": ("gform", SAFE),
            "fast": ("gform", FAST), "small": ("gform", SMALL), "flag": ("gform", FLAG)}


def options(side, opts):
    """The arguments of emit_module_top for one engine: only the entries that name its own modules."""
    own = lambda s, sep: [x for x in s.split(sep) if x.split(".")[0] in MODS[side]]  # noqa: E731
    kw = {k: opts[k].split(",") for k in ("bypass", "run_q3_fix_on") if k in opts}
    kw.update({k: ",".join(own(opts[k], ",")) for k in ("run_precompute", "run_compl") if k in opts})
    kw.update({k: ";".join(own(opts[k], ";")) for k in ("run_port_depth",) if k in opts})
    return kw


def variant_of(name):
    """(form, options) of a variant's name."""
    name, *adds = re.split(r"\+(?=\w+\.\w+=)", name)     # not the + inside a depth, such as 0h:len+id
    if "+" in name:
        raise ValueError(f"{name}: what follows + is not <module>.<port>=<depth>")
    base, _, drop = name.partition("-")
    form, opts = VARIANTS[base]
    for add in adds:     # the last entry of a port counts
        if add.split(".")[0] not in sum(MODS.values(), ()):
            raise ValueError(f"{add}: no such module")
        opts = {**opts, "run_port_depth": ";".join(x for x in (opts.get("run_port_depth"), add) if x)}
    if not drop:
        return form, opts
    seps = {k: ";" if k == "run_port_depth" else "," for k in opts}
    if not any(drop in v.split(seps[k]) for k, v in opts.items()):
        raise ValueError(f"{base} has no entry {drop}")
    left = {k: seps[k].join(x for x in v.split(seps[k]) if x != drop) for k, v in opts.items()}
    return form, {k: v for k, v in left.items() if v}


@functools.lru_cache
def tools():
    """A hash of the lowering tools' source."""
    h = hashlib.sha256(sys.version.encode())
    for pkg in ("fw-hdl-fe-sv", "fw-hdl-spec", "zuspec-synth", "zuspec-be-sv", "zuspec-ir-core", "zuspec-dataclasses", "zuspec-fe-sv"):
        for f in sorted((Path(os.environ["IVPM_PACKAGES"]) / pkg).rglob("*")):
            if f.suffix in (".py", ".sv", ".svh") and f.is_file():
                h.update(f"{f}\0".encode() + f.read_bytes())
    return h.hexdigest()


def folder(variant, dw=32, aw=16, unal=False):
    return OUT / f"{variant}-dw{dw}{'u' if unal else ''}-aw{aw}"


def lower(variant, side, dw=32, aw=16, unal=False):
    """The files of the lowered engine, in compile order."""
    from fw.hdl.fe.sv.modtop import emit_module_top
    form, opts = variant_of(variant)
    d, w = folder(variant, dw, aw, unal) / side, folder(variant, dw, aw, unal) / f"{side}.work"
    top = MODS[side][-1]
    srcs = [RV_IF, ROOT / f"model/{top}_types_pkg.sv", *(ROOT / f"model/{form}/{m}.sv" for m in MODS[side])]
    defs = {"DW": str(dw), "AW": str(aw), **({"UNAL": "1"} if unal else {})}
    kw = options(side, opts)
    key = hashlib.sha256("\0".join([tools(), repr((defs, kw)), *(f.read_text() for f in srcs)]).encode()).hexdigest()
    if not (d / "key").exists() or (d / "key").read_text() != key:
        for x in (d, w):
            shutil.rmtree(x, ignore_errors=True)
        # two engines lowered at once must not share a proof folder: one could silently lose an optimization
        os.environ["ZS_COUNTREL_SBY"] = str(w / "countrel")
        emit_module_top(srcs, top, d, defines=defs, imports=[f"{top}_types_pkg"], work_dir=w, **kw)
        (d / "key").write_text(key)
    return [Path(x) for x in (d / "files.f").read_text().split()]


def attempt(job):
    """(job, files or None, line to print)."""
    v, side, dw, aw, unal = job
    t, name = time.time(), f"{folder(*job[:1], *job[2:]).name:22} {side}"
    try:
        fs = lower(*job)
        return job, fs, f"{name}  lowered {time.time() - t:5.1f} s"
    except Exception as e:      # noqa: BLE001  one refused engine must not hide the others
        log = folder(v, dw, aw, unal) / f"{side}.err"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(traceback.format_exc())
        return job, None, f"{name}  REFUSED {type(e).__name__}: {str(e)[:300]}  ({log})"


def check(variants, cfgs, files, aw, seeds, strict, workers=2):
    """Run each lowered DMA in the bench. A design passes when every run is clean and its trace equals the original's."""
    sys.path.insert(0, str(ROOT / "bench"))
    from run import one
    jobs = [(v, c) for c in cfgs for v in ("orig", *variants)]

    def go(job):
        v, c = job
        swap = () if v == "orig" else [f for side in MODS for f in files[v, c, side] or ()]
        if v != "orig" and not all(files[v, c, side] for side in MODS):
            return "not run: an engine was refused"
        try:
            return one("orig" if v == "orig" else "gform", c, seeds, strict=strict, swap=swap, aw=aw)
        except SystemExit as e:
            return str(e)
    with ThreadPoolExecutor(workers) as ex:
        res = dict(zip(jobs, ex.map(go, jobs)))
    bad = 0
    for v, c in jobs:
        rows, refs = res[v, c], res["orig", c]
        if isinstance(rows, str) or isinstance(refs, str):
            bad += 1
            print(f"{v:22} {c:6} {rows if isinstance(rows, str) else 'the original did not run'}")
            continue
        for r, o in zip(rows, refs):
            ref = o[7].read_bytes()
            same = bool(ref) and r[7].read_bytes() == ref
            bad += not (r[4] and same)
            print(f"{v:22} {c:6} seed {r[2]} {r[3]:8} cycles {r[5]:7} (original {o[5]:7})  {'same' if same else 'DIFFER'}  {r[6]}")
    return bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("variants", nargs="*", metavar="variant", help=", ".join(VARIANTS))
    p.add_argument("--dw", type=int, default=32)
    p.add_argument("--aw", type=int, default=16)
    p.add_argument("--unal", action="store_true")
    p.add_argument("--check", action="store_true", help="also run them in the bench, for each --cfg (instead of --dw, --unal)")
    p.add_argument("--cfg", nargs="+", default=["dw32"], choices=["dw32", "dw32u", "dw64", "dw64u"])
    p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    p.add_argument("--strict", action="store_true", help="with --check: also with each strict subordinate")
    p.add_argument("-j", type=int, default=2, help="engines and bench runs at once; -j 1 to run two calls with other --cfg side by side")
    a = p.parse_args()
    for v in a.variants:
        try:
            variant_of(v)
        except (KeyError, ValueError) as e:
            p.error(f"{v}: {e}; variants are {', '.join(VARIANTS)}")
    vs = a.variants or list(VARIANTS)
    dims = {c: (int(c[2:4]), a.aw, c.endswith("u")) for c in a.cfg} if a.check else {"": (a.dw, a.aw, a.unal)}
    keys = [(v, c, side) for c in dims for v in vs for side in MODS]
    files = {}
    with ProcessPoolExecutor(a.j) as ex:
        for k, (_, fs, line) in zip(keys, ex.map(attempt, [(v, side, *dims[c]) for v, c, side in keys])):
            files[k] = fs
            print(line, flush=True)
    bad = sum(not f for f in files.values())
    if a.check:
        bad += check(vs, a.cfg, files, a.aw, a.seeds, a.strict, a.j)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
