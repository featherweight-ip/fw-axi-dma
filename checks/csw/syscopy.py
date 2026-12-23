"""One copy channel and one memory (`model/system/copy_sys1.sv`): what `system.py` needs for its configurations `copy-*`.

Jobs that are under way together must not overlap, and the input here does not wait for `done`. So every source is in the upper half
of the memory and every destination in the lower one, or outside the memory. `contents` computes the memory at the end and
every `done` from the jobs and the first memory alone."""
from pform import AW, ENGINES, items, pack, split, transfers

MEM = 1 << 16       # bytes, at address 0 (`MEM_AW` of ram); outside, reads give 0 and nothing is stored
HALF = MEM // 2
JOB = (AW, AW, 20, 8)       # copy_job_t: src, dst, len, tag


def stimulus(rng, dw, unal, n=200, big=True):
    """Jobs, some with an end over the memory's or outside, some of length 0, and what the memory holds."""
    def outside(addr):
        return rng.choice([MEM, (1 << AW - 1) + addr % (1 << AW - 2)])

    jobs = []
    for (src, size), (dst, _) in zip(transfers(rng, dw // 8, unal, n, big), transfers(rng, dw // 8, unal, n, False)):
        if size >= 0x90000:                         # from the upper half far over the end; from the last addresses into the lower half
            src, dst = HALF + src % 0x1000, (1 << AW) - size + rng.randint(1, HALF)
        else:
            where = rng.random()
            src = outside(src) if where < .04 else MEM - rng.randint(1, size) if where < .08 else HALF + min(src % HALF, HALF - size)
            where = rng.random()
            dst = outside(dst) if where < .04 else (1 << AW) - rng.randint(1, size) if where < .08 else min(dst % HALF, HALF - size)
        if rng.random() < .05:
            size = 0
        jobs.append(pack(*zip((src, dst, size, rng.getrandbits(8)), JOB)))
    return {"mem.mem": [rng.getrandbits(dw) for _ in range(MEM * 8 // dw)], "job": jobs}


def contents(d, dw, unal, ext="out"):
    """What is wrong with each `done` and with the memory at the end, by the jobs and the first memory in folder ``d``."""
    strb, bad, want = dw // 8, [], []
    mem = bytearray(b"".join(w.to_bytes(strb, "little") for w in items(d / "mem.mem.in")))
    for v in items(d / "job.in"):
        src, dst, size, tag = split(v, JOB)
        if not unal:
            src, dst = src - src % strb, dst - dst % strb       # an aligned engine does not look at these bits
        data = [mem[a] if a < MEM else None for a in ((src + i) % (1 << AW) for i in range(size))]
        missed = False
        for i, x in enumerate(data):
            a = (dst + i) % (1 << AW)
            if a < MEM:
                mem[a] = x or 0
            else:
                missed = True
        want.append((tag, 5 if None in data else 7 if missed else 0))       # decode error at the source, at the destination
    got = [tuple(split(v, (8, 4))) for v in items(d / f"done.{ext}")]
    if want != got:
        i = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
        show = lambda x: " ".join(f"{f:x}" for f in x[i]) if i < len(x) else "nothing"
        bad.append(f"done: item {i} of {len(want)} is {show(got)}, not {show(want)}")
    if not (d / f"mem.mem.{ext}").exists():
        return bad + ["memory: the program stopped before the end and wrote none"]
    end = b"".join(w.to_bytes(strb, "little") for w in items(d / f"mem.mem.{ext}"))
    if mem != end:
        wrong = [i for i, (a, b) in enumerate(zip(mem, end)) if a != b]
        bad.append(f"memory: {len(wrong)} bytes of {len(mem)} differ ({len(end)} there)" + (f", the first at {wrong[0]:x} is {end[wrong[0]]:x}, not {mem[wrong[0]]:x}" if wrong else ""))
    return bad


# As in `system.py`.
MUTANTS = {
    "job-lengths": ("copy_start.sv", r"addr: j\.dst, len: j\.len", "addr: j.dst, len: j.len == 5 ? 20'd4 : j.len"),
    "job-swapped": ("copy_start.sv", r"addr: j\.src", "addr: j.len[7:0] == 9 ? j.dst : j.src"),
    "job-none": ("copy_start.sv", r"none: j\.len == 0", "none: j.len < 2"),
    "done-read-error": ("copy_done.sv", r"rd\.item\.error != 0 \? rd\.item\.error : wr\.item\.error", "wr.item.error"),
    "done-write-error": ("copy_done.sv", r": wr\.item\.error", ": 4'd0"),
    "done-order": ("copy_done.sv", r"rd\.item\.error != 0 \? rd\.item\.error : wr\.item\.error", "wr.item.error != 0 ? wr.item.error : rd.item.error"),
    "memory-step": ("ram.sv", r"rd_word \+ WAW'\(1\)", "rd_word + WAW'(rd_left != 7)"),
    "memory-read-end": ("ram.sv", r"\(qr\.ar\.addr >> MEM_AW\) != 0", "(qr.ar.addr >> (MEM_AW + 1)) != 0"),
    "store-strobes": ("ram.sv", r"if \(x\.strb\[i\]\)", "if (x.strb[i] || i == 1)"),
    "store-outside": ("ram.sv", r"if \(!wr_none\) mem", "if (!wr_none || w.item.last) mem"),
}

# For `--pform`: the same bugs in the P-form files.
PFORM_MUTANTS = {
    "job-lengths": ("copy_start.sv", r"w\.len  = j\.len", "w.len  = j.len == 5 ? 20'd4 : j.len"),
    "job-swapped": ("copy_start.sv", r"r\.addr = j\.src", "r.addr = j.len[7:0] == 9 ? j.dst : j.src"),
    "job-none": ("copy_start.sv", r"(?s)e\.none = j\.len == 0;(.*?)if \(j\.len != 0\)", r"e.none = j.len < 2;\g<1>if (j.len >= 2)"),
    "done-read-error": ("copy_done.sv", r"r\.error != 0 \? r\.error : w\.error", "w.error"),
    "done-write-error": ("copy_done.sv", r": w\.error", ": 4'd0"),
    "done-order": ("copy_done.sv", r"r\.error != 0 \? r\.error : w\.error", "w.error != 0 ? w.error : r.error"),
}

# `pform/` is the form that was asked for. The two pass-through blocks are always the G-form ones: the others are slots on pins,
# made for a channel without a buffer on that side (as in `rd_eng_top`), and here every channel has both buffers.
ENGINES["copy"] = dict(
    top="copy_sys1", stimulus=stimulus, contents=contents, mutants=MUTANTS, pform_mutants=PFORM_MUTANTS, memories=["mem.mem"], channels=1,
    beats=["ch0.data", "r[0]", "w[0]", "mem_r", "mem_w"],
    files=["rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv",
           "pform/rd_addr.sv", "gform/rd_cmd_chan.sv", "pform/rd_data.sv", "pform/wr_eng.sv", "gform/wr_sts_chan.sv", "pform/wr_sts.sv",
           "pform/copy_start.sv", "pform/copy_done.sv", "system/rd_front.sv", "system/rd_engine.sv", "system/wr_engine.sv",
           "system/copy_ctl.sv", "system/copy_channel.sv", "system/ar_arb.sv", "system/aw_arb.sv", "system/r_route.sv", "system/ram.sv", "system/copy_sys1.sv"])
