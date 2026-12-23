"""Copy channels that share one memory (`model/system/copy_sys.sv`): what `system.py` needs for its configurations `copy-*` (one
channel), `copy2-*`, `copy4-*` and `copy8-*`.

Jobs that are under way together must not overlap, also those of different channels, and the input here does not wait for `done`.
So every source is in the upper half of the memory, which nothing writes, and the destinations of each channel are in its own part of
the lower half; or either is outside the memory. `contents` computes the memory at the end and every `done` from the jobs and the
first memory alone."""
from pform import AW, ENGINES, items, pack, split, transfers

MEM = 1 << 16       # bytes, at address 0 (`MEM_AW` of ram); outside, reads give 0 and nothing is stored
HALF = MEM // 2
JOB = (AW, AW, 20, 8)       # copy_job_t: src, dst, len, tag


def stimulus(channels):
    part = HALF // channels

    def jobs(rng, dw, unal, n, big, ch):
        """Some with an end over the memory's or outside, some of length 0. Only channel 0 has the start of the memory, so only its
        destinations go from the last address to the first."""
        def outside(addr):
            return rng.choice([MEM, (1 << AW - 1) + addr % (1 << AW - 2)])

        for (src, size), (dst, _) in zip(transfers(rng, dw // 8, unal, n, big), transfers(rng, dw // 8, unal, n, False)):
            if size >= 0x90000:                         # from the upper half far over the end; from the last addresses into the lower half
                src, dst = HALF + src % 0x1000, (1 << AW) - size + rng.randint(1, part)
            else:
                size = min(size, part)
                where = rng.random()
                src = outside(src) if where < .04 else MEM - rng.randint(1, size) if where < .08 else HALF + min(src % HALF, HALF - size)
                where = rng.random()
                dst = outside(dst) if where < .04 else (1 << AW) - rng.randint(1, size) if where < .08 and not ch else ch * part + min(dst % part, part - size)
            if rng.random() < .05:
                size = 0
            yield pack(*zip((src, dst, size, rng.getrandbits(8)), JOB))

    def f(rng, dw, unal, n=max(200 // channels, 60), big=True):
        """The jobs of each channel, and what the memory holds."""
        return {"mem.mem": [rng.getrandbits(dw) for _ in range(MEM * 8 // dw)],
                **{f"job{ch}": list(jobs(rng, dw, unal, n, big and not ch, ch)) for ch in range(channels)}}
    return f


def contents(channels):
    def f(d, dw, unal, ext="out"):
        """What is wrong with each `done` and with the memory at the end, by the jobs and the first memory in folder ``d``."""
        strb, bad = dw // 8, []
        mem = bytearray(b"".join(w.to_bytes(strb, "little") for w in items(d / "mem.mem.in")))
        for ch in range(channels):
            want = []
            for v in items(d / f"job{ch}.in"):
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
            got = [tuple(split(v, (8, 4))) for v in items(d / f"done{ch}.{ext}")]
            if want != got:
                i = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
                show = lambda x: " ".join(f"{f:x}" for f in x[i]) if i < len(x) else "nothing"
                bad.append(f"done{ch}: item {i} of {len(want)} is {show(got)}, not {show(want)}")
        if not (d / f"mem.mem.{ext}").exists():
            return bad + ["memory: the program stopped before the end and wrote none"]
        end = b"".join(w.to_bytes(strb, "little") for w in items(d / f"mem.mem.{ext}"))
        if mem != end:
            wrong = [i for i, (a, b) in enumerate(zip(mem, end)) if a != b]
            bad.append(f"memory: {len(wrong)} bytes of {len(mem)} differ ({len(end)} there)" + (f", the first at {wrong[0]:x} is {end[wrong[0]]:x}, not {mem[wrong[0]]:x}" if wrong else ""))
        return bad
    return f


# As in `system.py`.
MUTANTS = {
    "job-lengths": ("copy_start.sv", r"addr: j\.dst, len: j\.len", "addr: j.dst, len: j.len == 5 ? 20'd4 : j.len"),
    "job-swapped": ("copy_start.sv", r"addr: j\.src", "addr: j.len[7:0] == 9 ? j.dst : j.src"),
    "job-none": ("copy_start.sv", r"none: j\.len == 0", "none: j.len < 2"),
    "done-read-error": ("copy_done.sv", r"rd\.item\.error != 0 \? rd\.item\.error : wr\.item\.error", "wr.item.error"),
    "done-write-error": ("copy_done.sv", r": wr\.item\.error", ": 4'd0"),
    "done-order": ("copy_done.sv", r"rd\.item\.error != 0 \? rd\.item\.error : wr\.item\.error", "wr.item.error != 0 ? wr.item.error : rd.item.error"),
    "memory-step": ("ram.sv", r"rd_word \+ WAW'\(1\)", "rd_word + WAW'(rd_left != 7)"),
    "memory-read-end": ("ram.sv", r"\(qr\.ar\.addr >> MEM_AW\) != BASE", "(qr.ar.addr >> (MEM_AW + 1)) != BASE"),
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

# For `--pform` with several channels: bugs in the blocks between the channels and the memory, which have one form only. The last channel is `N - 1`.
SHARED_MUTANTS = {
    "arbiter-id": ("ar_arb.sv", r"CHW'\(FIRST \+ k\), ar", "CHW'(FIRST + (k == N - 1 && i[k % N].item.len == 3 ? 0 : k)), ar"),
    "arbiter-item": ("ar_arb.sv", r"ar: i\[k % N\]\.item", "ar: i[0].has ? i[0].item : i[k % N].item"),
    "arbiter-skips-last": ("ar_arb.sv", r"if \(!found && has\[k\]\)", "if (!found && has[k] && k != idx_t'(N - 1))"),
    "write-id": ("aw_arb.sv", r"CHW'\(FIRST \+ k\), aw", "CHW'(FIRST + (k == N - 1 && aw[k % N].item.len == 3 ? 0 : k)), aw"),
    "write-beat-of-another": ("aw_arb.sv", r"o_w\.load\(w\[k % N\]\.item\)", "o_w.load('{data: w[0].has ? w[0].item.data : w[k % N].item.data, strb: w[k % N].item.strb, last: w[k % N].item.last})"),
    "hold-request-early": ("burst_hold.sv", r" && aw_sent != whole", ""),       # the deadlock that this block is there for
    "memory-read-channel": ("ram.sv", r"rd_ch   <= qr\.ch;", "rd_ch   <= qr.ar.len == 5 ? CHW'(0) : qr.ch;"),
    "memory-write-channel": ("ram.sv", r"wr_ch   <= qw\.ch;", "wr_ch   <= qw.aw.len == 5 ? CHW'(0) : qw.ch;"),
}

# `pform/` is the form that was asked for. The two pass-through blocks are always the G-form ones: the others are slots on pins,
# made for a channel without a buffer on that side (as in `rd_eng_top`), and here every channel has both buffers.
ENGINES.update({"copy" + (str(n) if n > 1 else ""): dict(
    top="copy_sys", defines={f"CH{n}": 1}, stimulus=stimulus(n), contents=contents(n), mutants=MUTANTS, memories=["mem.mem"], channels=n,
    pform_mutants=SHARED_MUTANTS if n > 1 else PFORM_MUTANTS,       # those of the control are caught with one channel
    beats=[*(f"{c}{k}{e}" for k in range(n) for c, e in (("ch", ".data"), ("r[", "]"), ("w[", "]"), ("req_w[", "]"))), "mem_r", "mem_w"],
    mixed=["mem_w"] if n > 1 else [],       # its beats have no number of the channel
    files=["rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv",
           "pform/rd_addr.sv", "gform/rd_cmd_chan.sv", "pform/rd_data.sv", "pform/wr_eng.sv", "gform/wr_sts_chan.sv", "pform/wr_sts.sv",
           "pform/copy_start.sv", "pform/copy_done.sv", "system/rd_front.sv", "system/rd_engine.sv", "system/wr_engine.sv",
           "system/copy_ctl.sv", "system/copy_channel.sv", "system/ar_arb.sv", "system/aw_arb.sv", "system/burst_hold.sv", "system/r_route.sv", "system/ram.sv", "system/copy_sys.sv"]) for n in (1, 2, 4, 8)})
