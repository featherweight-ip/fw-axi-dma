"""The shared memory object (`model/mem_if.sv`) alone, in Verilator: claims on byte ranges, copies, reads and writes, and the report of a conflict.

    python checks/mem/mem.py [--seed N ..] [--mutants [claims] [time]]

Random calls of 4 parties on 128 bytes are compared with a model that has a counter for each byte and party (`tb_mem.sv`): what is reported, against
which parties, at which byte, and all contents. Every kind of report must have come up. Then a scene in time: two copies that share a source,
with a processor that touches their buffers; the text of the reports must name both parties. Then a conflict must end a normal run (`STOP` = 1).
Last, the time of copies (`tb_busy.sv`): alone and in competition for a port, against clocks worked out by hand.
`--mutants` plants bugs in the object; each must be found. `claims` and `time` name the two groups (default: both, 75 s; 45 and 35 s alone). Output: `rundir/mem/`."""
import argparse
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "rundir/mem"
MUTANTS = {
    "overlap-end": ("end_t'(base) < held[i].stop", "end_t'(base) <= held[i].stop"),
    "overlap-start": ("end_t'(held[i].base) < stop", "end_t'(held[i].base) + 1 < stop"),
    "shared-twice": ("(mode == EXCLUSIVE || held[i].mode == EXCLUSIVE)", "1'b1"),
    "shared-then-exclusive": ("(mode == EXCLUSIVE || held[i].mode == EXCLUSIVE)", "held[i].mode == EXCLUSIVE"),
    "own-claims": (" || (what == CLAIM && mode == SHARE)", ""),
    "own-order": ("(what == CLAIM && mode == SHARE)", "(what == CLAIM)"),
    "own-source": (" || (what == WRITE && held[i].mode == SHARE)", ""),
    "wrong-party": ("r_with[held[i].who] = 1'b1;", "r_with[who] = 1'b1;"),
    "wrong-name": ("\", but \", name(held[i].who)", "\", but \", name(who)"),
    "release-any": ("held[i].used && held[i].who == who && held[i].base == base &&", "held[i].used && held[i].base == base &&"),
    "release-size": (" && held[i].stop == end_t'(base) + size) begin", ") begin"),
    "release-nothing": ("held[i].used = 1'b0;", ""),
    "read-unchecked": ("check(READ, who, addr, end_t'(STRB), SHARE);", ""),
    "write-strobes": ("if (!strb[i]) first = i + 1;", "if (!strb[i]) first = 0;"),
    "copy-source": ("covered(who, src, size, SHARE);", ""),
    "copy-shared-target": ("covered(who, dst, size, EXCLUSIVE);", "covered(who, dst, size, SHARE);"),
    "copy-last-byte": ("i < int'(size); i++) mem", "i < int'(size) - 1; i++) mem"),
    "outside": ("<= (end_t'(1) << AW)", "<= (end_t'(1) << AW) + 1"),
    "goes-on": ("if (STOP) $fatal", "if (0) $fatal"),
}
TIME_MUTANTS = {   # looked for with tb_busy.sv only
    "no-latency": ("over = end_ + clocks_t'(LATENCY);", "over = end_;"),
    "read-port-free": ("rd_at = later(from, rd_free[rd]);", "rd_at = from;"),
    "write-port-free": ("wr_at = later(rd_at + lead(rd_words), wr_free[wr]);", "wr_at = rd_at + lead(rd_words);"),
    "write-before-read": ("wr_at = later(rd_at + lead(rd_words), wr_free[wr]);", "wr_at = later(from + lead(rd_words), wr_free[wr]);"),
    "no-lead": ("wr_at = later(rd_at + lead(rd_words), wr_free[wr]);", "wr_at = later(rd_at, wr_free[wr]);"),
    "lead-of-short": ("(rd_words > clocks_t'(LEAD) ? clocks_t'(LEAD) : rd_words)", "clocks_t'(LEAD)"),
    "read-word": ("rd_at + rd_words * clocks_t'(WORD)", "rd_at + rd_words"),
    "write-word": ("wr_at + wr_words * clocks_t'(WORD)", "wr_at + wr_words"),
    "ask-late": ("end_) - clocks_t'(LEAD * WORD)", "end_)"),
    "ask-early": ("until_(later(rd_free[rd] + clocks_t'(LEAD * WORD), end_) - clocks_t'(LEAD * WORD));", "until_(rd_free[rd]);"),
    "ports-together": ("rd_at = later(from, rd_free[rd]);", "rd_at = later(later(from, rd_free[rd]), wr_free[wr]);"),
    "end-of-write": ("return later(rd_free[rd], wr_free[wr]);", "return wr_free[wr];"),
    "end-of-read": ("return later(rd_free[rd], wr_free[wr]);", "return rd_free[rd];"),
    "one-ram": ("return int'(end_t'(addr) >> PORT_AW);", "return 0;"),
    "no-turns": ("n    = left < end_t'(SLICE) ? left : end_t'(SLICE);", "n    = left;"),
    "source-crosses": ("(end_t'(src) & ((end_t'(1) << PORT_AW) - 1));", "0;"),
    "target-crosses": ("(end_t'(dst) & ((end_t'(1) << PORT_AW) - 1));", "0;"),
    "word-twice": ("(end_t'(base) + done + end_t'(STRB - 1)) / end_t'(STRB);", "(end_t'(base) + done) / end_t'(STRB);"),
    "first-word": ("if (done == 0) first = end_t'(base) / end_t'(STRB);", ""),
    "last-word": ("+ done + n - 1) / end_t'(STRB);", "+ done + n) / end_t'(STRB);"),
    "ports-swapped": ("take(now, rd, port(addr_t'(dst + done)), reads,", "take(now, port(addr_t'(dst + done)), rd, reads,"),
    "turn-at-once": ("at = later(now, is_write ? wr_copy[ram] : rd_copy[ram]);", "at = now;"),
    "turn-behind-bursts": ("is_write ? wr_copy[ram] : rd_copy[ram]", "is_write ? wr_free[ram] : rd_free[ram]"),
    "turn-other-port": ("is_write ? wr_copy[ram] : rd_copy[ram]", "is_write ? rd_copy[ram] : wr_copy[ram]"),
    "turn-read-free": ("else          rd_free[ram] = at + clocks_t'(beats * WORD);", ""),
    "turn-write-free": ("if (is_write) wr_free[ram] = at + clocks_t'(beats * WORD);\n        else ", "if (!is_write)"),
    "turn-word": ("rd_free[ram] = at + clocks_t'(beats * WORD);", "rd_free[ram] = at + clocks_t'(beats);"),
}
TEXTS = [   # of the scene, in this order
    r"the processor writes 00000118\.\.0000011f, but channel 0 holds 00000100\.\.00000120 shared",
    r"the processor writes 00000118\.\.0000011f, but channel 1 holds 00000110\.\.00000173 shared",
    r"the processor reads 00000220\.\.00000227, but channel 0 holds 00000203\.\.00000223 exclusive",
    r"the processor reads 00000220\.\.00000227, but channel 1 holds 00000224\.\.00000287 exclusive",
    r"the processor reads 00000228\.\.0000022f, but channel 1 holds 00000224\.\.00000287 exclusive",
    r"the processor claims 00000287\.\.00000287 shared, but channel 1 holds 00000224\.\.00000287 exclusive",
]


def build(top, src, out):
    out.mkdir(parents=True, exist_ok=True)
    log = out / f"{top}.log"
    with log.open("w") as f:
        rc = subprocess.run(["verilator", "--binary", "--timing", "-Wall", "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM", "-Wno-BLKSEQ",
                             "-CFLAGS", "-O0", "--top", top, "-Mdir", str(out / top), str(src), str(ROOT / "checks/mem" / ("tb_busy.sv" if top == "tb_busy" else "tb_mem.sv"))],
                            stdout=f, stderr=subprocess.STDOUT).returncode
    if rc:
        raise SystemExit(f"{top} does not build: {log}")
    return out / top / f"V{top}"


def check(src, out, seeds, stop=True):
    """The failures (empty: all well) and the counts of the last seed; ``stop``: also the run that a conflict must end."""
    bad, counts = [], ""
    exe = build("tb_mem", src, out)
    for seed in seeds:
        r = subprocess.run([str(exe), f"+seed={seed}"], capture_output=True, text=True, timeout=60)
        (out / f"s{seed}.txt").write_text(r.stdout + r.stderr)
        if r.returncode or "\nPASS" not in r.stdout:
            first = next((x for x in r.stdout.splitlines() if x.startswith("BAD")), "no PASS")
            bad.append(f"seed {seed}: {first}")
        lines = [x for x in r.stdout.split("SCENE END")[0].splitlines() if "CONFLICT" in x]
        if len(lines) != len(TEXTS) or not all(re.search(t, x) for t, x in zip(TEXTS, lines)):
            bad.append(f"seed {seed}: the text of the reports in the scene")
        counts = next((x for x in r.stdout.splitlines() if x.startswith("COUNTS")), "")
        if not counts or re.search(r" 0\b", counts):
            bad.append(f"seed {seed}: a kind of report never came up: {counts}")
    if not stop:
        return bad, counts
    r = subprocess.run([str(build("tb_stop", src, out))], capture_output=True, text=True, timeout=60)
    if r.returncode == 0 or "WENT ON" in r.stdout or "OWN WRITE FINE" not in r.stdout or "party 0 reads" not in r.stdout:
        bad.append("STOP: a conflict does not end the run, or something else does")
    return bad, counts


def check_time(src, out):
    r = subprocess.run([str(build("tb_busy", src, out))], capture_output=True, text=True, timeout=60)
    (out / "busy.txt").write_text(r.stdout + r.stderr)
    if r.returncode or "\nPASS" not in r.stdout:
        return [next((x for x in r.stdout.splitlines() if x.startswith("BAD")), "no PASS")]
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--mutants", nargs="*", choices=["claims", "time"])
    a = ap.parse_args()
    src = ROOT / "model/mem_if.sv"
    with ThreadPoolExecutor(2) as pool:
        claims, time = pool.submit(check, src, OUT / "same", a.seed), pool.submit(check_time, src, OUT / "same")
        (bad, counts), late = claims.result(), time.result()
    print("mem_if:", "; ".join(bad) if bad else f"pass, {len(a.seed)} seeds, {counts}")
    print("time of copies:", "; ".join(late) or "pass")
    fail = bool(bad or late)
    if a.mutants is not None:
        groups = a.mutants or ["claims", "time"]
        todo = (MUTANTS if "claims" in groups else {}) | (TIME_MUTANTS if "time" in groups else {})
        text = src.read_text()

        def one(item):
            name, (old, new) = item
            if text.count(old) != 1:
                raise SystemExit(f"{name}: the text to change is there {text.count(old)} times")
            d = OUT / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "mem_if.sv").write_text(text.replace(old, new))
            if name in TIME_MUTANTS:
                return name, check_time(d / "mem_if.sv", d)
            return name, check(d / "mem_if.sv", d, a.seed, stop=name == "goes-on")[0]

        with ThreadPoolExecutor(2) as pool:
            for name, found in pool.map(one, todo.items()):
                print(f"  {name:22} {'found: ' + found[0][:110] if found else 'NOT FOUND'}")
                fail |= not found
    sys.exit(fail)


if __name__ == "__main__":
    main()
