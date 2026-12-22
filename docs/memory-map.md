# Memory map results: the address map as part of the design

**Question.** Can the address map, and the routing between initiators and targets, be written in the design itself, as modules that are
instanced and connected, instead of in a separate file such as IP-XACT? And does that survive changes and growth?

**Answer.** Yes, on this test system. A program reads the local maps from the elaborated design and computes from them what each initiator
reaches. Nobody writes a system map. In every design tried, single accesses in simulation ended where computed. The passive maps add no
cells in synthesis (measured on the small example). The main weakness: whether a map of RTL we did not write is *true* is only simulated;
for a crossbar, at least the parameters of map and crossbar are compared before that.

The system: a CPU driver and the DMA share two RAMs through the unmodified `axi_crossbar`; one version adds a register block with an
interrupt that drives the DMA. For example, computed for the DMA's writes:

```
system.dma.m_axi writes
  0x00000000..0x0003ffff -> nothing: not in system.xbar_map.s_port[1].wr
  0x00040000..0x0004ffff -> system.ram[1].mem.s_axi 0x0..0xffff (MEM)
  0x00050000..0xffffffff -> nothing: not in system.xbar_map.s_port[1].wr
```

## How sure is each fact

| | What |
|---|---|
| **Derived** from the design | What each initiator reaches. The crossbar's windows, from the parameters it shares with its map. The register map: there the map *is* the decoder. Who is on which link |
| **Declared** by hand | What each RAM holds. Which addresses an initiator is meant to use (`ANY`: software decides). That a register slice or adapter changes no address. A bridge's regions and distances, once, for its logic and its map |
| **Checked without simulation** | Every memory-mapped interface has a map or an explicit "none". Maps are wired to the right pins. A crossbar's map has the crossbar's parameters. Regions are aligned and do not overlap |
| **Proved** (z3, runs of any length) | After the handler's clearing write, the interrupt is high only if another copy ended. Rule for software: clear `done` before starting the next copy |
| **Only simulated** | That passive maps are true: their assertions see only the traffic that occurs. That the computed map is right: 448 to 616 single accesses per design, at both sides of every edge and in samples between. That the register block uses its decoder's result correctly |
| **Assumed** | For the proof: the DMA reports the end of each copy once, and a one-item channel behaves as described by hand. An instance with AXI pins and no maps inside is a closed box |

All comparisons with simulation use one aligned word at a time, so bursts and overlapping traffic were not compared with the computed map.

## Does it last, and does it scale

| Change | Edits to existing maps | What else it needed |
|---|---|---|
| Register slices inserted | none | one line in the slice's own wrapper; a new reading rule in the tool |
| A module split | none | nothing |
| A window moved | none, if crossbar and map share the parameter | if only the crossbar is changed: an error before simulation, until the map is updated |
| A second crossbar level | none | nothing: tools unchanged, the new block brings its own maps |
| A bridge that translates addresses | none | new words in library and tool: a route can state a fixed distance per region |

The work by hand grows with the number of *kinds* of block, not with the number of paths through the system. But two of the five changes
needed the tool extended, so expect more of that with new kinds of block. The largest design had four RAMs and three crossbars; run time and
readability on a large system were not measured. Translation that software programs has no form yet.

## What is not caught

- **Before simulation:** any untrue map other than a crossbar's with different parameters. Examples: two ports swapped, or a bridge that moves
  addresses otherwise than its map says. Simulation reports these when an access goes there.
- **By no check:** the maps of two equal RAMs swapped; two RAMs that change places by the shared parameter; a cluster whose windows lie outside
  its port's window; a wrong number given to a bridge. No map is false in these cases. For the last three, the computed map shows the result,
  but someone must look, or compare it with an earlier one.
- **Only if asked:** software meant to use an address where nothing is. `dead_ends()` lists these, but it must be called, and says something
  useful only if the initiator's `ANY` map is narrower than "everything".
- **Too strict:** a crossbar's map that gives the same windows in another way than the crossbar's parameters is an error too.

## Found on the way

- `axi_crossbar` hangs: after a decode error with nothing else in flight, that port and direction accept no further mapped access
  (`trans_count_reg` in `axi_crossbar_addr.v` wraps). Seen in simulation; not reported to its authors, not worked around in the design.
- A DMA copy *from* an address where nothing is reports a read error, but still writes zeros to the destination and reports that write as good.
- If two copies end before one clear, software sees one interrupt for both.

## Proposed change to zuspec-ir-core

Not made; the prototype is the dataclasses in [`mmap/extract.py`](../mmap/extract.py). The IR has types for software's view (`DataTypeRegister`,
`DataTypeRegisterGroup` with offsets, and an empty `DataTypeAddressSpace`), but in what I read of it, nothing that says how hardware
routes an access. Three new nodes would:

| Node | Holds |
|---|---|
| Link | one direction (read or write) of one interface; its ends, each an instance, its pins, initiator or target, and address bits |
| Local map | the link it describes; its form (decoder, route, passive map, "none"); its regions; for a route, the link behind each port |
| Region | kind (memory, registers, route, any), base, size, port, and for a route the address it has behind the port |

The system map stays out of the IR: it is computed (`reach()` in [`mmap/reach.py`](../mmap/reach.py)), so it cannot go stale. A register region
should point to a `DataTypeRegisterGroup`: today it holds only register numbers, no names.

The interrupt proof also showed what the IR of a module lacks. These had to be fetched from the elaborated design: values of enum names,
fields of struct types, and the interrupt output, as the front end accepts no pins but clock and reset.

## Try it

`python mmap/reach.py` prints a system map; `python mmap/{example,system,regs,refactor,scale}/run.py` run the checks (each about a minute or
less). Details, fault tables and limits: [`mmap/README.md`](../mmap/README.md).
