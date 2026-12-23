"""Two write engines that store to one memory (`model/system/wr_sys2.sv`): what `system.py` needs for its configurations `syswr-*`.

The jobs of each engine stay in its own half of the memory, or outside the memory, because the order in which two engines store is free.
`contents` computes the memory at the end and every status from the jobs and the frames alone."""
from pform import AW, ENGINES, items, split, write_bursts, write_stimulus

MEM = 1 << 16       # bytes, at address 0 (`MEM_AW` of ram_wr); outside nothing is stored
HALF = MEM // 2
DESC, IDS = (AW, 20, 8), (8, 8, 1)      # wr_desc_t: addr, len, tag; id, dest, user


def stimulus(rng, dw, unal, n=200, big=(False, True)):
    """Jobs and frames for each channel, most jobs in its half, some over the end of the memory or outside, and what the memory holds."""
    def place(ch):
        def f(addr, size):
            where = rng.random()
            if size >= 0x90000:                     # from the half of channel 1 to far behind the end
                return HALF + addr % 0x1000, size
            if where < .05:                         # all outside, at the first byte or anywhere
                return rng.choice([MEM, (1 << AW - 1) + addr % (1 << AW - 2)]), size
            if where < .1:                          # over the end; from the last address to the first
                return (MEM if ch else 1 << AW) - rng.randint(1, size), size
            return ch * HALF + min(addr % HALF, HALF - size), size
        return f

    x = {"ram.mem": [rng.getrandbits(dw) for _ in range(MEM * 8 // dw)]}
    for ch in range(2):
        s = write_stimulus(rng, dw, unal, n, big[ch], place=place(ch))
        x[f"desc{ch}"], x[f"axis{ch}"] = s["desc"], s["axis"]
    return x


def contents(d, dw, unal, ext="out"):
    """What is wrong with the statuses that left and with the memory at the end, by the jobs, the frames and the first memory in folder ``d``."""
    strb, bad = dw // 8, []
    mem = bytearray(b"".join(w.to_bytes(strb, "little") for w in items(d / "ram.mem.in")))
    for ch in range(2):
        want, beats = [], (split(v, (dw, strb, 1, *IDS)) for v in items(d / f"axis{ch}.in"))
        for v in items(d / f"desc{ch}.in"):
            addr, size, tag = split(v, DESC)
            frame = [next(beats)]
            while not frame[-1][2]:
                frame.append(next(beats))
            if not size:
                continue                            # no burst and no status
            if not unal:
                addr -= addr % strb                 # an aligned engine does not look at these bits
            bursts = list(write_bursts(addr, size, [x[1] for x in frame], strb, unal))
            done = sum(b for _, b in bursts)
            for i in range(done):
                a = (addr + i) % (1 << AW)
                if i // strb < len(frame) and a < MEM and frame[i // strb][1] >> i % strb & 1:
                    mem[a] = frame[i // strb][0] >> 8 * (i % strb) & 0xff
            out = (addr % strb + done + strb - 1) // strb   # beats at W: the engine has taken as many of the frame, if there are
            taken = min(out, len(frame), (size + strb - 1) // strb)
            want.append((done, tag, *frame[taken - 1][3:], 7 if any(a % (1 << AW) >= MEM for a, _ in bursts) else 0))      # 7: decode error
        got = [tuple(split(v, (20, 8, *IDS, 4))) for v in items(d / f"sts{ch}.{ext}")]
        if want != got:
            i = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
            show = lambda x: " ".join(f"{f:x}" for f in x[i]) if i < len(x) else "nothing"
            bad.append(f"sts{ch}: item {i} of {len(want)} is {show(got)}, not {show(want)}")
    if not (d / f"ram.mem.{ext}").exists():
        return bad + ["memory: the program stopped before the end and wrote none"]
    end = b"".join(w.to_bytes(strb, "little") for w in items(d / f"ram.mem.{ext}"))
    if mem != end:
        wrong = [i for i, (a, b) in enumerate(zip(mem, end)) if a != b]
        bad.append(f"memory: {len(wrong)} bytes of {len(mem)} differ ({len(end)} there)" + (f", the first at {wrong[0]:x} is {end[wrong[0]]:x}, not {mem[wrong[0]]:x}" if wrong else ""))
    return bad


# As in `system.py`. A burst must keep its beats and its answer, or the system stops.
MUTANTS = {
    "store-strobes": ("ram_wr.sv", r"if \(x\.strb\[i\]\)", "if (x.strb[i] || i == 1)"),
    "store-step": ("ram_wr.sv", r"word \+ WAW'\(1\)", "word + WAW'(w.item.strb != 5)"),
    "store-too-far": ("ram_wr.sv", r"\(q\.aw\.addr >> MEM_AW\) != 0", "(q.aw.addr >> (MEM_AW + 1)) != 0"),
    "store-outside": ("ram_wr.sv", r"if \(!none\) mem", "if (!none || w.item.last) mem"),
    "answer-error": ("ram_wr.sv", r"none \? 2'b11", "none && word[0] ? 2'b11"),
    "answer-channel": ("ram_wr.sv", r"ch   <= q\.ch;", "ch   <= q.aw.len == 5 ? CHW'(0) : q.ch;"),
    "write-turn-item": ("aw_arb.sv", r"aw: aw\[k % N\]\.item", "aw: aw[0].has ? aw[0].item : aw[k % N].item"),
    "write-beat-item": ("aw_arb.sv", r"o_w\.load\(w\[k % N\]\.item\)", "o_w.load('{data: w[0].has ? w[0].item.data : w[k % N].item.data, strb: w[k % N].item.strb, last: w[k % N].item.last})"),
}

ENGINES["syswr"] = dict(
    top="wr_sys2", stimulus=stimulus, contents=contents, mutants=MUTANTS, memories=["ram.mem"], beats=["axis0", "axis1", "w[0]", "w[1]", "mem_w"], mixed=["mem_w"],
    files=["rv_if.sv", "rd_eng_top_types_pkg.sv", "wr_eng_top_types_pkg.sv", "system/sys_types_pkg.sv", "pform/wr_eng.sv", "pform/wr_sts_chan.sv", "pform/wr_sts.sv",
           "system/wr_engine.sv", "system/aw_arb.sv", "system/ram_wr.sv", "system/r_route.sv", "system/wr_sys2.sv"])
