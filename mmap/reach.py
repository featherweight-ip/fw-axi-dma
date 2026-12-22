"""What each initiator reaches at each address, computed from the local maps.

python mmap/reach.py --top TOP [-D NAME[=VALUE] ...] [-G NAME=VALUE ...] FILE ...      (the arguments of extract.py)

A graph search: start at a link that no route leads to, look up the address in the map on that link, follow the route to the next link, and
so on until a target's map has it. Nothing about the system as a whole is written down anywhere; it all comes from the maps on the links."""
import sys
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Piece:
    """A range of the initiator's addresses, lo..hi, that is treated alike."""
    lo: int
    hi: int
    target: str | None          # the component reached ("inst.pins"), or the map if it is in the top itself; None: a hole
    at: int                     # the address lo has inside the target, or where it ended
    by: str                     # the map that has the last word: the target's, or the one with no region for it
    kind: str | None = None     # MEM or REGS
    path: tuple = ()            # the links on the way
    meant: bool = True          # the initiator's own map says it is meant to come here

    def __str__(self):
        to = f"{self.target} {self.at:#x}..{self.at + self.hi - self.lo:#x} ({self.kind})" if self.target else f"nothing: not in {self.by}"
        return f"{self.lo:#010x}..{self.hi:#010x} -> {to}{'' if self.meant else '; not meant to be used'}"


def ends(link, role):
    return " and ".join(f"{e.inst}.{e.pins}" for e in link.ends if e.role == role)


def walk(ir, net, lo, hi, at, path=(), said=()):
    """The pieces of lo..hi (the initiator's addresses), where lo has become the address `at` on link `net`. said: maps on links before a
    register slice, which hold behind it too."""
    if net in path:
        raise ValueError(f"a loop: {' -> '.join((*path, net))}")
    path = (*path, net)
    here = [m for m in map(ir.maps.get, ir.links[net].maps) if m.form != "watch" or any(r.kind != "ANY" for r in m.regions)] + list(said)
    slice_map, said = ir.passes().get(net), ()
    if slice_map:                                               # first through the slice, then see what the other maps say
        here, said = [slice_map], [m for m in here if m is not slice_map]
    if len(here) != 1:
        raise ValueError(f"{net}: {len(here)} maps say what is behind it, one is needed")
    m, size = here[0], 1 << here[0].bits
    if (hi - lo) // size > 4096:
        raise ValueError(f"{m.inst}: repeats more than 4096 times in {lo:#x}..{hi:#x}")
    while lo <= hi:                                             # one turn per repetition, if fewer address bits get here than vary
        at %= size
        end = min(hi, lo + size - 1 - at)
        for r in sorted(m.regions, key=lambda r: r.base):
            first, last = lo + max(r.base - at, 0), min(lo + r.base + (1 << r.size) - 1 - at, end)
            if first > last:
                continue
            if first > lo:
                yield Piece(lo, first - 1, None, at, m.inst, path=path)
            at += first - lo
            if r.kind == "ROUTE":
                yield from walk(ir, m.outs[r.port], first, last, at, path, said)      # a translating route would change `at` here
            else:
                yield Piece(first, last, ends(ir.links[net], "target") or m.inst, at, m.inst, r.kind, path)
            at, lo = at + last + 1 - first, last + 1
        if lo <= end:
            yield Piece(lo, end, None, at, m.inst, path=path)
            at, lo = at + end + 1 - lo, end + 1


def narrow(piece, regions):
    """The piece, cut where the initiator's own regions begin and end."""
    cuts = {piece.lo, *(x for r in regions for x in (r.base, r.base + (1 << r.size)) if piece.lo < x <= piece.hi)}
    for lo, after in zip(sorted(cuts), [*sorted(cuts)[1:], piece.hi + 1]):
        yield replace(piece, lo=lo, hi=after - 1, at=piece.at + lo - piece.lo, meant=any(r.base <= lo < r.base + (1 << r.size) for r in regions))


def reach(ir):
    """{(initiator, "wr" or "rd"): its pieces}, in order, without gaps, over the initiator's whole address space."""
    if ir.errors:
        raise ValueError(f"the local maps are not complete: {ir.errors[0]}")
    inner = {net for m in ir.maps.values() if m.form == "route" for net in m.outs}
    out = {}
    for net, link in ir.links.items():
        if net in inner or link.tied_off:
            continue
        bits = max(e.bits for e in link.ends if e.role == "initiator")
        pieces = list(walk(ir, net, 0, (1 << bits) - 1, 0))
        for m in (ir.maps[m] for n in ir.chain(net, bits) for m in ir.links[n].maps):
            if m.regions and all(r.kind == "ANY" for r in m.regions):       # several such maps: all of them must allow it
                pieces = [replace(q, meant=q.meant and p.meant) for p in pieces for q in narrow(p, m.regions)]
        out[ends(link, "initiator"), link.dir] = pieces
    return out


def look(pieces, addr):
    """(target or None, address inside it)"""
    p = next(p for p in pieces if p.lo <= addr <= p.hi)
    return (p.target, p.at + addr - p.lo) if p.target else (None, None)


def dead_ends(system):
    """Where an initiator is meant to go but nothing is: each access there will be a decode error. One line per range."""
    return [f"{who} is meant to {'write' if d == 'wr' else 'read'} {p}" for (who, d), pieces in system.items() for p in pieces if p.meant and not p.target]


def dump(system):
    return "\n".join(line for (who, d), pieces in system.items() for line in (f"{who} {'writes' if d == 'wr' else 'reads'}", *(f"  {p}" for p in pieces)))


if __name__ == "__main__":
    from extract import arguments
    maps = arguments(__doc__)
    if maps.errors:
        sys.exit("\n".join(maps.errors))
    print(dump(reach(maps)))
