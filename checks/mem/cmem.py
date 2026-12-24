"""The memory object of the C runtime (`zsp_mem.h` in zuspec-be-sw) against `model/mem_if.sv` in Verilator.

    python checks/mem/cmem.py [--seed N ..] [--mutants]

The random calls of `tb_mem.sv` (20000 for each seed) are written to a file with what Verilator found, and done again in C: for each call the same
kind of report, parties, lowest byte and data, then the same bytes in memory; and the same lines of text, in the same order.
`--mutants` plants bugs in the C; each must be found. The end of the program at a conflict is tested in zuspec-be-sw. Output: `rundir/mem/c/`."""
import argparse
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mem
import zuspec.be.sw

OUT = mem.OUT / "c"
INCLUDE = Path(zuspec.be.sw.__file__).parent / "share/include"
MUTANTS = {
    "overlap-end": ("base < h->stop && h->base < stop", "base <= h->stop && h->base < stop"),
    "overlap-start": ("base < h->stop && h->base < stop", "base < h->stop && h->base + 1 < stop"),
    "shared-twice": ("(mode == ZSP_MEM_EXCLUSIVE || h->mode == ZSP_MEM_EXCLUSIVE)", "1"),
    "own-order": (" || (what == ZSP_MEM_CLAIM && mode == ZSP_MEM_SHARE)", ""),
    "own-source": (" || (what == ZSP_MEM_WRITE && h->mode == ZSP_MEM_SHARE)", ""),
    "wrong-party": ("(uint64_t)1 << h->who", "(uint64_t)1 << (h->who ^ 1)"),
    "wrong-name": ("zsp_mem_name(m, h->who, buf)", "zsp_mem_name(m, h->who ^ 1, buf)"),
    "wrong-range": ("(uint32_t)(h->stop - 1), modes", "(uint32_t)h->stop, modes"),
    "highest-byte": ("|| at < m->r_at)", "|| at > m->r_at)"),
    "release-any": ("h->used && h->who == who && h->base == base", "h->used && h->base == base"),
    "release-size": (" && h->stop == base + size", ""),
    "release-top": ("while (m->top && !m->held[m->top - 1].used) m->top--;", "m->top--;"),
    "claim-top": ("if (i == m->top) m->top = i + 1;", "m->top = i + 1;"),
    "read-unchecked": ("zsp_mem_check(m, ZSP_MEM_READ, who, addr, n, ZSP_MEM_SHARE);", ""),
    "full-word-unchecked": ("zsp_mem_check(m, ZSP_MEM_WRITE, who, addr, n, ZSP_MEM_EXCLUSIVE);", ""),
    "write-strobes": ("first = i + 1;", "first = 0;"),
    "copy-source": ("zsp_mem_covered(m, who, src, size, ZSP_MEM_SHARE);", ""),
    "copy-shared-target": ("zsp_mem_covered(m, who, dst, size, ZSP_MEM_EXCLUSIVE);", "zsp_mem_covered(m, who, dst, size, ZSP_MEM_SHARE);"),
    "copy-last-byte": ("m->bytes + src, size);", "m->bytes + src, size ? size - 1 : 0);"),
    "outside": ("base <= m->size - size", "base <= m->size - size + 1"),
}


def lines(text):
    return re.findall(r"CONFLICT: .*", text)


def replay(d, include, seeds):
    """The first difference for each seed; empty: all the same."""
    d.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["gcc", "-O1", "-Wall", "-Wextra", "-fsanitize=undefined,address", "-fno-sanitize-recover=all", "-I", str(include),
                        "-o", str(d / "replay"), str(mem.ROOT / "checks/mem/replay.c")], capture_output=True, text=True)
    (d / "gcc.log").write_text(r.stderr)
    if r.returncode:
        raise SystemExit(f"replay.c does not build: {d}/gcc.log")
    bad = []
    for s in seeds:
        r = subprocess.run([str(d / "replay"), str(OUT / f"s{s}.trace")], capture_output=True, text=True, errors="replace", timeout=60)
        (d / f"s{s}.txt").write_text(r.stdout + r.stderr)
        want, have = lines((OUT / f"s{s}.rtl").read_text().split("SCENE END")[1]), lines(r.stdout)
        if r.returncode or "END" not in r.stderr:
            bad.append(f"seed {s}: {(r.stderr.strip() or 'no output').splitlines()[0]}")
        elif not want:
            bad.append(f"seed {s}: Verilator reported nothing")
        elif want != have:
            bad.append(f"seed {s}: text: " + next((f"{b!r}, Verilator {a!r}" for a, b in zip(want, have) if a != b), "number of lines"))
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--mutants", action="store_true")
    a = ap.parse_args()
    exe = mem.build("tb_mem", mem.ROOT / "model/mem_if.sv", OUT)
    for s in a.seed:
        (OUT / f"s{s}.trace").unlink(missing_ok=True)
        r = subprocess.run([str(exe), f"+seed={s}", f"+trace={OUT}/s{s}.trace"], capture_output=True, text=True, timeout=60)
        (OUT / f"s{s}.rtl").write_text(r.stdout + r.stderr)
        if r.returncode or "\nPASS" not in r.stdout:
            raise SystemExit(f"tb_mem fails: {OUT}/s{s}.rtl")
    bad = replay(OUT / "same", INCLUDE, a.seed)
    print("zsp_mem.h:", "; ".join(bad) or f"pass, {len(a.seed)} seeds, " + (OUT / "same" / f"s{a.seed[-1]}.txt").read_text().splitlines()[-1])
    fail = bool(bad)
    if a.mutants:
        text = (INCLUDE / "zsp_mem.h").read_text()

        def one(item):
            name, (old, new) = item
            if text.count(old) != 1:
                raise SystemExit(f"{name}: the text to change is there {text.count(old)} times")
            d = OUT / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "zsp_mem.h").write_text(text.replace(old, new))
            return name, replay(d, d, a.seed)

        with ThreadPoolExecutor(2) as pool:
            for name, found in pool.map(one, MUTANTS.items()):
                print(f"  {name:22} {'found: ' + found[0][:120] if found else 'NOT FOUND'}")
                fail |= not found
    sys.exit(fail)


if __name__ == "__main__":
    main()
