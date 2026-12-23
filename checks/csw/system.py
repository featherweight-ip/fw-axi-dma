"""Two read engines that share one memory (`model/system/rd_sys2.sv`), as C against its RTL, in every clock and by contents.

    python checks/csw/system.py [sys-32 sys-32u sys-64 sys-64u] [--seed N ..] [--stall N] [--buf N] [--mutants]

The comparison in every clock is that of `gform.py`: one program with the C and the Verilated RTL, resets in the second pass.
It would not see a mistake that both sides share, because both come from the same source. So what leaves each channel in the first
pass is also compared with what this file computes from the descriptors and the memory alone: the bytes that count, `keep`, `last`,
the ID, `dest` and `user` of each beat, and the status. Not checked here: which channel the arbiter serves first (only that C and RTL agree).

`--mutants` plants bugs, each twice: in the C only, which the clocks must show, and in both sides, which only the contents (or
items that are left) can show. Output: `rundir/csw/gform/sys-*`."""
import argparse
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import gform
from gform import GDesign, build_rtl, prepare, run
from pform import AW, ENGINES, config, pack, report, transfers

MEM = 1 << 16       # bytes, at address 0 (`MEM_AW` of ram_rd); outside there is nothing
FIELDS = (AW, 20, 8, 8, 8, 1)       # rd_desc_t: addr, len, tag, id, dest, user


def stimulus(rng, dw, unal, n=200):
    """Descriptors for each channel, most of them inside the memory, some over its end or outside, and what the memory holds."""
    x = {"ram.mem": [rng.getrandbits(dw) for _ in range(MEM * 8 // dw)]}
    for ch in range(2):
        x[f"desc{ch}"] = desc = []
        for i, (addr, size) in enumerate(transfers(rng, dw // 8, unal, n, big=ch == 0)):
            if size < 0x90000:                      # the long one wraps to address 0 and then reads the whole memory
                where = rng.random()
                if where < .9:
                    addr %= MEM
                elif where < .95:
                    addr = MEM - rng.randint(1, size + 20)
            desc.append(pack(*zip((addr, size, *(rng.getrandbits(8) for _ in range(3)), rng.getrandbits(1)), FIELDS)))
    return x


ENGINES["sys"] = dict(top="rd_sys2", stimulus=stimulus, memories=["ram.mem"], files=[
    "rv_if.sv", "rd_eng_top_types_pkg.sv", "system/sys_types_pkg.sv", "pform/rd_addr.sv", "pform/rd_cmd_chan.sv", "pform/rd_data.sv",
    "system/ar_arb2.sv", "system/ram_rd.sv", "system/r_route2.sv", "system/rd_sys2.sv"])
CONFIGS = [f"sys-{dw}{u}" for dw in (32, 64) for u in ("", "u")]

# (file, pattern, replacement). None may read an item that is not there: the RTL shows random data then, and both sides would differ.
MUTANTS = {
    "arbiter-id": ("ar_arb2.sv", r"CHW'\(FIRST \+ 1\), ar: i1", "CHW'(FIRST + (i1.item.len != 3)), ar: i1"),
    "arbiter-item": ("ar_arb2.sv", r"ar: i1\.item\}", "ar: i0.has ? i0.item : i1.item}"),
    "router-channel": ("r_route2.sv", r"(?s)o0\.load(.*?)o1\.load", r"o0.load\g<1>o0.load"),
    "memory-step": ("ram_rd.sv", r"word \+ WAW'\(1\)", "word + WAW'(left != 7)"),
    "memory-end": ("ram_rd.sv", r"\(q\.ar\.addr >> MEM_AW\) != 0", "(q.ar.addr >> (MEM_AW + 1)) != 0"),
    "memory-beats": ("ram_rd.sv", r"left <= q\.ar\.len;", "left <= q.ar.len == 9 ? 8'd8 : q.ar.len;"),
    "memory-channel": ("ram_rd.sv", r"ch   <= q\.ch;", "ch   <= q.ar.len == 5 ? CHW'(0) : q.ch;"),
}


def numbers(path):
    return [int(x, 16) for x in path.read_text().split()]


def split(v, widths):
    """The fields of a packed value, the top one first."""
    out = []
    for w in reversed(widths):
        out.append(v & (1 << w) - 1)
        v >>= w
    return out[::-1]


def contents(d, dw, unal):
    """What is wrong with the items that left, by the descriptors and the memory in folder ``d``."""
    strb, bad = dw // 8, []
    mem = b"".join(w.to_bytes(strb, "little") for w in numbers(d / "ram.mem.in"))
    for ch in range(2):
        axis, sts = [], []
        for v in numbers(d / f"desc{ch}.in"):
            addr, size, tag, *ids = split(v, FIELDS)
            if not unal:
                addr -= addr % strb                 # an aligned engine does not look at these bits
            data = bytes(mem[a] if a < MEM else 0 for a in (x % (1 << AW) for x in range(addr, addr + size)))
            for i in range(0, size, strb):
                part = data[i:i + strb]
                axis.append((int.from_bytes(part, "little"), (1 << len(part)) - 1, int(i + strb >= size), *ids))
            touched = (a % (1 << AW) for a in range(addr, addr + size))
            sts.append((tag, 5 if any(a >= MEM for a in touched) else 0))       # 5: decode error
        got = []
        for v in numbers(d / f"axis{ch}.out"):
            x, keep, *rest = split(v, (dw, strb, 1, 8, 8, 1))
            got.append((x & sum(0xff << 8 * i for i in range(strb) if keep >> i & 1), keep, *rest))
        for what, want, have in ((f"axis{ch}", axis, got), (f"sts{ch}", sts, [tuple(split(v, (8, 4))) for v in numbers(d / f"sts{ch}.out")])):
            if want != have:
                i = next((i for i, (a, b) in enumerate(zip(want, have)) if a != b), min(len(want), len(have)))
                show = lambda x: " ".join(f"{f:x}" for f in x[i]) if i < len(x) else "nothing"
                bad.append(f"{what}: item {i} of {len(want)} is {show(have)}, not {show(want)}")
    return bad


def both(x, name, a, seed, edit=None, rtl_edit=None):
    """Runs one configuration in folder ``x``. Returns (complaints of the clocks, of the contents, counts)."""
    design = GDesign(name, edit, RV_BUF=a.buf)
    bad, count = run(x, build_rtl(name, design, a.buf, rtl_edit), design, seed, a.stall, edit)
    return bad, [] if bad else contents(x, *config(name)[1:]), count


def options(a, seed):
    return argparse.Namespace(buf=a.buf, seed=seed)


def check(name, a, seed):
    t0 = time.time()
    bad, wrong, count = both(prepare(name, options(a, seed), "same"), name, a, seed)
    return bad + wrong, count, {}, time.time() - t0


def plant(m, a, shared):
    """A planted bug, in the C or (``shared``) in both sides: (configuration, what was seen, whether that is what must see it)."""
    seed, edit = a.seed[0], MUTANTS[m]
    for name in a.configs:
        x = prepare(name, options(a, seed), f"{m}-{'both' if shared else 'c'}")
        bad, wrong, _ = both(x, name, a, seed, edit, edit if shared else None)
        why = (bad or wrong or [None])[0]
        if why:
            shutil.rmtree(x)
            differs = why.startswith("clock") and ": RTL " in why
            return name, why, differs != shared
    return name, None, False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("configs", nargs="*", default=CONFIGS)
    ap.add_argument("--seed", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--stall", type=int, default=30, help="how often a pin stalls, in percent")
    ap.add_argument("--buf", type=int, default=1, help="items in each buffer (RV_BUF)")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("-j", type=int, default=2)
    a = ap.parse_args()
    if set(a.configs) - set(CONFIGS):
        ap.error(f"configurations: {' '.join(CONFIGS)}")
    gform.OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.j) as ex:
        # One build for each configuration first: two seeds must not build in the same folder.
        list(ex.map(lambda c: build_rtl(c, GDesign(c, RV_BUF=a.buf), a.buf), a.configs))
        failed = report([(f"{c} seed {s}", ex.submit(check, c, a, s)) for c in a.configs for s in a.seed])
        planted = [(m, s, ex.submit(plant, m, a, s)) for m in (MUTANTS if a.mutants else ()) for s in (False, True)]
        for m, shared, f in planted:
            name, why, right = f.result()
            failed |= not right
            print(f"planted {m} in {'both' if shared else 'the C'}: " + ("NOT CAUGHT" if not why else
                  f"{'caught' if right else 'SEEN IN THE WRONG WAY'} in {name}: {why.strip()[:150]}"))
    return failed


if __name__ == "__main__":
    sys.exit(main())
