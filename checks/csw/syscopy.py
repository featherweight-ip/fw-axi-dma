"""Copy channels that share memories (`model/system/copy_sys.sv`): what `system.py` needs for its configurations `copy-*` (one
channel), `copy2-*`, `copy4-*` and `copy8-*`, and those with several memories, `copy1m2-*` to `copy8m4-*` (channels, memories).

Jobs that are under way together must not overlap, also those of different channels, and the input here does not wait for `done`.
So every source is in the upper half of the memory, which nothing writes, and the destinations of each channel are in its own part of
the lower half; or either is outside the memory. With several memories see `between`. `contents` computes the memory at the end and every `done` from the jobs and the
first memory alone."""
from pform import AW, ENGINES, LIB, items, pack, split, transfers

MEM = 1 << 16       # bytes of each memory, the first at address 0 (`MEM_AW` of ram); outside, reads give 0 and nothing is stored
HALF = MEM // 2
BLOCK = 4096        # bytes of a job in the input `blocks`
JOB = (AW, AW, 20, 8)       # copy_job_t: src, dst, len, tag


def few_items(n, m):
    """The inner channels that carry one item for a transfer or a burst. Room there too makes fast C 4 to 12 % faster with 8 channels
    and 4 memories; with one memory it is up to 10 % slower."""
    each = ("ar[{}]", "aw[{}]", "b[{}]", "req_aw[{}]", *(f"ch{{}}.{x}" for x in ("rd_desc", "rd_sts", "wr_desc", "wr_sts", "ctl.ent", "rd.cmd", "rd.front.cmd_a", "wr.ent_e", "wr.ent_s")))
    return [*(x.format(k) for k in range(n) for x in each), *(f"{c}{i}[{k}]" for i in range(m) if m > 1 for k in range(n) for c in ("ar", "aw", "b")),
            *(f"{x}_{c}" for x in names(m) for c in ("ar", "aw", "b"))]


def names(mems):
    """The memories, as instances and as the first part of the names of their channels."""
    return [f"mem{m}" for m in range(mems)] if mems > 1 else ["mem"]


def memories(mems):
    return [f"{x}.mem" for x in names(mems)]


def between(rng, src, dst, size, part, mems, ch):
    """Source and destination of a job with several memories, each in any of them. Sources are in the upper half of memories 0 and 2
    and in the lower half of 1 and 3, destinations in the other halves. So a source can cross from 0 to 1 and from 2 to 3, and a
    destination from 1 to 2 and over the end of the last one. The parts of the channels stand in opposite order in 1 and 3: then
    channel 0 has both sides of each place where a destination can cross."""
    def outside(addr):
        return rng.choice([mems * MEM, (1 << AW - 1) + addr % (1 << AW - 2)])

    if size >= 0x90000:                         # reads nothing; from the last addresses into the start of the first memory
        return mems * MEM + src % 0x1000, (1 << AW) - size + rng.randint(1, part), size
    size = min(size, part)
    m, where = rng.randrange(mems), rng.random()
    src = outside(src) if where < .04 else (m | 1) * MEM - rng.randint(1, max(size - 1, 1)) if where < .15 else m * MEM + (not m & 1) * HALF + min(src % HALF, HALF - size)
    m, where = rng.randrange(mems), rng.random()
    if where < .04:
        dst = outside(dst)
    elif where < .15 and not ch:
        dst = rng.randrange(0, mems + 1, 2) * MEM - rng.randint(1, max(size - 1, 1))
    else:
        dst = m * MEM + (HALF + (HALF // part - 1 - ch) * part if m & 1 else ch * part) + min(dst % part, part - size)
    return src, dst % (1 << AW), size


def stimulus(channels, mems=1):
    part = HALF // channels

    def jobs(rng, dw, unal, n, big, ch):
        """Some with an end over the memory's or outside, some of length 0. Only channel 0 has the start of the memory, so only its
        destinations go from the last address to the first."""
        def outside(addr):
            return rng.choice([MEM, (1 << AW - 1) + addr % (1 << AW - 2)])

        for (src, size), (dst, _) in zip(transfers(rng, dw // 8, unal, n, big), transfers(rng, dw // 8, unal, n, False)):
            if mems > 1:
                src, dst, size = between(rng, src, dst, size, part, mems, ch)
            elif size >= 0x90000:                       # from the upper half far over the end; from the last addresses into the lower half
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

    def within(rng, n, sizes, ch):
        for _ in range(n):
            size, m, k = min(rng.randint(*sizes), part), rng.randrange(mems), rng.randrange(mems)
            src = m * MEM + (not m & 1) * HALF + rng.randint(0, HALF - size)
            dst = k * MEM + (HALF + (channels - 1 - ch) * part if k & 1 else ch * part) + rng.randint(0, part - size)      # as in `claims`
            yield pack(*zip((src, dst, size, rng.getrandbits(8)), JOB))

    def blocks(rng, n, ch):
        """Whole 4 KB blocks at 4 KB addresses, each channel always from one memory to the next."""
        m, k = ch % mems, (ch + 1) % mems
        for _ in range(n):
            src = m * MEM + (not m & 1) * HALF + rng.randrange(0, HALF, BLOCK)
            dst = k * MEM + (HALF + (channels - 1 - ch) * part if k & 1 else ch * part) + rng.randrange(0, part, BLOCK)
            yield pack(*zip((src, dst, BLOCK, rng.getrandbits(8)), JOB))

    def f(rng, dw, unal, n=max(200 // channels, 60) if mems == 1 else max(400 // channels, 100), big=mems == 1 or channels == 1, sizes=None, even=False):
        """The jobs of each channel, and what the memory holds. Several channels at several memories: no 590 KB job, in which channel 0
        would run alone most of the time, but more jobs, so that all pairs of memories are in use at the same time.
        With ``sizes`` all jobs have between so many bytes and are inside the memories (for `speed.py`).
        With ``even`` they are `blocks`."""
        return {**{m: [rng.getrandbits(dw) for _ in range(MEM * 8 // dw)] for m in memories(mems)},
                **{f"job{ch}": list(blocks(rng, n, ch)) if even else list(within(rng, n, sizes, ch)) if sizes else list(jobs(rng, dw, unal, n, big and not ch, ch)) for ch in range(channels)}}
    return f


def inside(channels, mems):
    """The jobs without those that have an end outside the memories: an accelerator refuses them."""
    def fits(v):
        src, dst, size, _ = split(v, JOB)
        return max(src, dst) + size <= mems * MEM

    return lambda stim: {n: list(filter(fits, v)) if n.startswith("job") else v for n, v in stim.items()}


def contents(channels, mems=1):
    def f(d, dw, unal, ext="out"):
        """What is wrong with each `done` and with the memory at the end, by the jobs and the first memory in folder ``d``."""
        strb, bad = dw // 8, []
        mem = bytearray(b"".join(w.to_bytes(strb, "little") for m in memories(mems) for w in items(d / f"{m}.in")))
        END = mems * MEM
        for ch in range(channels):
            want, sums = [], []
            for v in items(d / f"job{ch}.in"):
                src, dst, size, tag = split(v, JOB)
                if not unal:
                    src, dst = src - src % strb, dst - dst % strb       # an aligned engine does not look at these bits
                data = [mem[a] if a < END else None for a in ((src + i) % (1 << AW) for i in range(size))]
                missed, total = False, 0
                for x in data:
                    total = (total * 31 + (x or 0)) & 0xffffffff
                sums.append(total)
                for i, x in enumerate(data):
                    a = (dst + i) % (1 << AW)
                    if a < END:
                        mem[a] = x or 0
                    else:
                        missed = True
                want.append((tag, 5 if None in data else 7 if missed else 0))       # decode error at the source, at the destination
            got = [tuple(split(v, (8, 4))) for v in items(d / f"done{ch}.{ext}")]
            seen = d / f"seen{ch}.{ext}"        # of an accelerator: a sum of the destination when `done` came
            if seen.exists() and items(seen) != sums:
                i = next((i for i, (x, y) in enumerate(zip(sums, items(seen))) if x != y), min(len(sums), len(items(seen))))
                bad.append(f"done{ch}: item {i} of {len(sums)}: the bytes were not all in the destination when it came")
            if want != got:
                i = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
                show = lambda x: " ".join(f"{f:x}" for f in x[i]) if i < len(x) else "nothing"
                bad.append(f"done{ch}: item {i} of {len(want)} is {show(got)}, not {show(want)}")
        if not all((d / f"{m}.{ext}").exists() for m in memories(mems)):
            return bad + ["memory: the program stopped before the end and wrote none"]
        end = b"".join(w.to_bytes(strb, "little") for m in memories(mems) for w in items(d / f"{m}.{ext}"))
        if mem != end:
            wrong = [i for i, (a, b) in enumerate(zip(mem, end)) if a != b]
            bad.append(f"memory: {len(wrong)} bytes of {len(mem)} differ ({len(end)} there)" + (f", the first at {wrong[0]:x} is {end[wrong[0]]:x}, not {mem[wrong[0]]:x}" if wrong else ""))
        return bad
    return f


def claims(channels, mems):
    """Who may touch what for the whole run, by `stimulus`, for a memory object: (party, first byte, bytes, mode). Each channel has its part of the
    destinations; the sources are held shared by a party that is no channel, so whoever writes there is reported."""
    part, out = HALF // channels, []
    for m in range(mems):
        out += [(ch, m * MEM + (HALF + (channels - 1 - ch) * part if m & 1 else ch * part), part, "EXCLUSIVE") for ch in range(channels)]
        out.append((channels, m * MEM + (not m & 1) * HALF, HALF, "SHARE"))
    return out


def count(channels):
    """The beats of all copies."""
    return lambda stim, dw: sum(-(-split(v, JOB)[2] // (dw // 8)) for ch in range(channels) for v in stim[f"job{ch}"])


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

# With several memories, for `--pform` too: bugs in the splitters, and in what tells one memory from another. The rest is caught with one memory.
# An address in no memory that goes to another one than memory 0 is no bug here (each answers DECERR); `split.py` shows it.
WAITS = r"\(at == idx_t'\(k\) \|\| none\) && "
SPLIT_MUTANTS = {
    "memory-base": ("ram.sv", r"\(qr\.ar\.addr >> MEM_AW\) != BASE", "(qr.ar.addr >> MEM_AW) != 0"),
    "memory-base-store": ("ram.sv", r"\(qw\.aw\.addr >> MEM_AW\) != BASE", "(qw.aw.addr >> MEM_AW) != 0"),
    "split-read-no-wait": ("rd_split.sv", WAITS, ""),
    "split-write-no-wait": ("wr_split.sv", WAITS, ""),
    "split-read-place": ("rd_split.sv", r"< M \? idx_t'\(q\.addr >> MEM_AW\)", "< M - 1 ? idx_t'(q.addr >> MEM_AW)"),
    "split-write-place": ("wr_split.sv", r"< M \? idx_t'\(q\.addr >> MEM_AW\)", "< M - 1 ? idx_t'(q.addr >> MEM_AW)"),
    "wires-crossed": ("copy_sys.sv", r"\.i_r1\(r1\[k\]\)", ".i_r1(r1[N - 1 - k])"),
}

# For `--orig`: bugs in the adapters around the original engines.
ORIG_MUTANTS = {
    "orig-read-beat": ("rd_engine.sv", r"if \(r\.has && r_ready\)", "if (r.has)"),
    "orig-read-error": ("rd_engine.sv", r"<= c_sts;", "<= '{tag: c_sts.tag, error: 4'd0};"),
    "orig-write-beat": ("wr_engine.sv", r"if \(w_valid && w\.room\)", "if (w_valid)"),
    "orig-write-status": ("wr_engine.sv", r"ends\[got\[LOG2-1:0\]\]", "ends[0]"),
}

# `pform/` is the form that was asked for. The two pass-through blocks are always the G-form ones: the others are slots on pins,
# made for a channel without a buffer on that side (as in `rd_eng_top`), and here every channel has both buffers.
ENGINES.update({"copy" + (f"{n}m{m}" if m > 1 else str(n) if n > 1 else ""): dict(
    top="copy_sys", defines={f"CH{n}": 1, f"MEM{m}": 1}, stimulus=stimulus(n, m), contents=contents(n, m), memories=memories(m), claims=claims(n, m), inside=inside(n, m), channels=n, count=count(n),
    speed={"long": dict(n=128 // n, sizes=(HALF // n // 2, HALF // n)), "short": dict(n=4000 // n, sizes=(1, 700)), "blocks": dict(n=128 // n, even=True)},      # for `speed.py`
    mutants={**(SHARED_MUTANTS if n > 1 else {}), **(SPLIT_MUTANTS if m > 1 else {})} or MUTANTS,
    pform_mutants=SPLIT_MUTANTS if m > 1 else SHARED_MUTANTS if n > 1 else PFORM_MUTANTS,       # those of the control are caught with one channel
    orig_mutants=ORIG_MUTANTS,
    beats=[*(f"{c}{k}{e}" for k in range(n) for c, e in (("ch", ".data"), ("r[", "]"), ("w[", "]"), ("req_w[", "]"))), *(f"{x}_{c}" for x in names(m) for c in "rw"),
           *(f"{c}{i}[{k}]" for i in range(m) if m > 1 for k in range(n) for c in "rw")],     # between splitters and arbiters
    few=few_items(n, m) if m > 1 else [],
    mixed=[f"{x}_w" for x in names(m)] if n > 1 else [],       # its beats have no number of the channel
    files=[LIB, "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv",
           "pform/rd_addr.sv", "gform/rd_cmd_chan.sv", "pform/rd_data.sv", "pform/wr_eng.sv", "gform/wr_sts_chan.sv", "pform/wr_sts.sv",
           "pform/copy_start.sv", "pform/copy_done.sv", "system/rd_front.sv", "system/rd_engine.sv", "system/wr_engine.sv",
           "system/copy_ctl.sv", "system/copy_channel.sv", "system/ar_arb.sv", "system/aw_arb.sv", "system/burst_hold.sv", "system/r_route.sv", "system/ram.sv",
           *(["system/rd_split.sv", "system/wr_split.sv"] if m > 1 else []), "system/copy_sys.sv"]) for m in (1, 2, 4) for n in (1, 2, 4, 8)})
