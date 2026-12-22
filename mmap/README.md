# Memory map as part of the design

The address map of a system, written as instanced modules, so that it reaches the IR with the behaviour. Results on one page:
[`docs/memory-map.md`](../docs/memory-map.md).

## The form of a map

A map is a parameter: a packed array of packed structs, `parameter region_t [N-1:0] MAP`. It is the only form that every
tool below takes without errors or warnings. `python mmap/toolcheck/run.py` (12 s) tries five forms on a small decoder, with the
map written out and with it computed from flat vectors by a function, and compares the decoder's output at all 256 addresses.

| Form | Verilator | yosys (`read_slang`) | Elaborated design (pyslang) |
|---|---|---|---|
| packed array `[N-1:0]`, packed struct | yes | yes | yes |
| packed array `[0:N-1]`, packed struct | yes, with a warning at each use | yes | yes |
| unpacked array, packed struct | not when computed by a function | yes | yes |
| unpacked array, unpacked struct | yes | yes | yes |
| unsized array `[]` | no | no | yes (written-out map only) |

What follows for the library:

- With `[N-1:0]` the entry written first is number N-1. So nothing may depend on the order of the entries: the port is a field of
  the entry, and overlapping entries are an error, not a priority.
- The Zuspec front end (`ModuleMapper`) refuses modules with pins, so map modules are recognised by name and their
  parameters read from the elaborated design, as `checks/hang/load.py` does for `rv_if`.
- A behaviour module must not index a map itself. `ModuleMapper` accepts `MAP[1].base`, but the IR then holds the map as a bare
  number without field layout or index order: `[N-1:0]` and `[0:N-1]` give the same IR for different values. A field named by
  a localparam first (`localparam B = MAP[1].base`) arrives correctly.

## The library

`mmap/lib/`: a design states its map by instancing these modules. `mmap/example/example.sv` shows the passive ones on two initiator
ports, the unmodified `axi_crossbar` and two RAMs; `mmap/example/decode.sv` shows the active one.

| Module | What it is |
|---|---|
| `mmap_pkg` | `region_t` (kind, base, size as a power of two, port) and `access_t` (address, bytes, read or write) |
| `mmap_decode` | active map: it is the decoder, address in, hit and port out |
| `mmap_axi_view` | turns the address channels of one AXI interface into accesses |
| `mmap_watch` | passive map of one interface: every access lies in one region |
| `mmap_none` | the explicit "none": this interface never carries an access |
| `mmap_route` | passive route: an access leaves through the port the map names, at the same address or, with `ADD`, a fixed distance per region away |
| `mmap_axi_crossbar` | the map of an `axi_crossbar`, from the same parameters and connections: nothing is typed twice |
| `mmap_axi_through` | the map of a component that hands on every access unchanged, such as a register slice; no addresses to give. With `MAP` and `ADD`: of a bridge that translates |
| `mmap_rules` | inside every map: misaligned or overlapping regions stop elaboration |

An initiator whose addresses software decides (a DMA) gets a map with one region of kind `ANY`, not `mmap_none`.

`python mmap/example/run.py` (about 20 s when it must build) checks it. By simulation: the decoder at 65536 addresses; the crossbar's map with given and
with default windows; nine wrong maps, each caught by the assertion meant for it. By synthesis: the passive modules add no cells
(same count of every cell type with and without them, after flattening, before mapping to gates).

Limits:

- The assertions are checked in simulation only: they see the traffic that occurs, and nothing is proved for all traffic.
- The address an access leaves with is checked by comparing the sums of the addresses that should leave and that left whenever none is on its way, not one by one.
- An access that enters and never leaves or gets an answer is not reported: there is no time limit in the map.
- `M_SECURE` is refused. The AXI view reports what an access covers; it is not an AXI protocol checker.

A fact about the crossbar, found here: after a decode error with nothing else in flight, that port and direction accept no further
mapped access. `axi_crossbar_addr` counts the error as a finished transaction but not as a started one, so `trans_count_reg` goes below
zero and `trans_limit` holds. The testbench resets after each error; `run.py` checks that the hang is still there.

## Reading the maps

`python mmap/extract.py --top TOP [-D NAME=VALUE] [-G NAME=VALUE] FILE ...` prints the local maps of a design and exits with 1 if they are not
complete; `extract()` returns the same as data (`LocalMaps`: links, maps, errors). It reads the elaborated design (pyslang), not a netlist.
One link of the example:

```
link wr example.s_axi_awvalid[0]
  initiator example.s_axi[0] (outside, 32 address bits)
  target    example.xbar.s_axi[0] (axi_crossbar, 32 address bits)
  route example.maps.xbar_map.s_port[0].wr (32 address bits), through example.xbar
    ROUTE 0x00010000..0x0001ffff -> port 0: example.m_axi_awvalid[0]
    ROUTE 0x00040000..0x0004ffff -> port 1: example.m_axi_awvalid[1]
```

- A link is one address channel, named by the net of its valid signal, which is followed up through ports, slices and concatenations.
  Whoever has a pin on that net is on the link; a map belongs to it if its view watches that net.
- Components are found by their pins (`<prefix>awaddr` with `<prefix>awvalid`, or `ar`), map modules by their name.
- Pins of the top are open ends: "outside" is the initiator behind input pins and the target behind output pins.

Errors, each with the instance and pins it is about:

- a target with no map and no `mmap_none` on its link. A map of only `ANY` regions speaks for the initiator, so it does not count;
- an initiator with nothing that says which addresses it is meant to use: no map of only `ANY` regions, no `mmap_none`, and no route that has
  this link as a way out (as the crossbar's target side has). What is behind input pins of the top is not asked: it states that where it is;
- `mmap_none` and a map on the same link;
- a view whose other pins are not those of the component, that sees fewer address bits than the target, or that watches the result of logic;
- an `mmap_axi_crossbar` with a parameter other than that of the crossbar it is wired to (each is compared, by name);
- a map without a view, a view on a net no component uses, a route that no component could do, a valid pin left open.

`local_maps` in `mmap/example/run.py` compares every link and region with the windows the simulation is held to, in both configurations.
`incomplete_maps` makes eleven wrong designs and two right ones, and allows only the expected errors.

Limits:

- An instance with AXI pins and no map module inside is taken as a closed box, as vendor RTL must be. So an unmapped link hidden inside such a
  module is not reported.
- A map belongs to a link, not to one component on it: only its kind (`ANY` or not) says whether it speaks for the initiator or the target.
- A net passed on by an `assign` or through a SystemVerilog interface is not followed: it counts as another link, or is not seen.
- A decoder (`mmap_decode`) belongs to an interface only if it decodes the address on the pins directly, lowest bit first, inside the component
  that has them (see "The registers"). Any other decoder is listed with the net it decodes.
- Whether the map is true is not checked here, only that a crossbar's map has the crossbar's parameters; the assertions do the rest, in simulation.
- Parameters are compared, not what follows from them: windows typed out in the map, which the crossbar would place at the same addresses by
  itself, are an error too. Give both the same parameters.

## The system

`mmap/system/system.sv`: a CPU driver and the DMA share two RAMs through the unmodified crossbar. Every initiator's link carries two facts:

```
link wr system.s_axi_awvalid[1]
  initiator system.dma.m_axi (axi_dma, 32 address bits)
  target    system.xbar.s_axi[1] (axi_crossbar, 32 address bits)
  watch system.uses[1].wr_map (32 address bits)                             what it is meant to address: declared
    ANY   0x00000000..0xffffffff
  route system.xbar_map.s_port[1].wr (32 address bits), through system.xbar   what it can address: from the crossbar's parameters
    ROUTE 0x00040000..0x0004ffff -> port 1: system.m_axi_awvalid[1]
```

The DMA goes where software sends it, so `ANY` over its whole address space is all the hardware can say. The system then narrows it: this DMA
cannot write to RAM 0. If more is known about the software, a smaller `ANY` region says so, and is checked like any map.

`python mmap/system/run.py` (about 25 s when it must build) checks, by simulation: data goes CPU -> RAM 0 -> DMA -> RAM 1 -> CPU, also within RAM 1
and up to the end of the windows, and no map complains, with verilog-axi's DMA and with this repo's G-form. A smaller promise (the DMA reads only
RAM 0), broken by a copy the crossbar allows, is reported by that promise alone. By extraction: all links and maps are as expected and the
same for both DMAs, and an initiator without its own map is named.

## What each initiator reaches

`python mmap/reach.py` (same arguments as `extract.py`; `reach()` returns data) computes the system map from the local ones: start at an
initiator's link, look the address up in the map on that link, follow the route to the next link, until a target's map has it. For the DMA's writes:

```
system.dma.m_axi writes
  0x00000000..0x0003ffff -> nothing: not in system.xbar_map.s_port[1].wr
  0x00040000..0x0004ffff -> system.ram[1].mem.s_axi 0x0..0xffff (MEM)
  0x00050000..0xffffffff -> nothing: not in system.xbar_map.s_port[1].wr
```

Every address of the initiator is in exactly one line; a hole names the map that has no region for it. A line outside the initiator's own `ANY`
map ends in "not meant to be used". A target that gets fewer address bits than its window has repeats in it, and is listed once per repetition.
Loops, incomplete local maps, and links where two maps claim to say what is behind them are errors.

`python mmap/system/run.py reach packed` compares this with where single accesses really end up, for both initiators, reads and writes.
`mmap/system/probe.sv` does not know the maps: every word of every RAM holds its own place, so a read tells where it came from, and a write is
found by searching both RAMs for changed words. Tried: both sides of every computed edge; and, not taken from the map, both sides of every power
of two from 4 KB up, 32 random addresses, and each window's first address with each higher bit changed. All 448 accesses per
configuration end where computed, or are refused with a decode error and touch no RAM. `packed` has several windows per RAM, placed by the
crossbar itself, so RAM 1 is seen at two addresses. The same results held against a wrong map differ exactly where that map is wrong.

Limits: the edges are all tried, the inside of a range only in samples; single aligned words only, one at a time, with a reset before each (the
crossbar does not recover from a decode error, see above). Loops are checked on maps made by hand (`search`), not on a design; for two levels and
translation in a design see below. `packed` and `reach` use verilog-axi's DMA, not the G-form.

Seen on the way: when software tells the DMA to copy from a hole, the DMA reports the read as failed (error 5), but still writes zeros to the
destination and reports that write as good. A copy to a hole is reported as failed (error 7). The check holds the DMA to both.

## The registers

`mmap/regs/dma_regs.sv`: the registers that drive the DMA, behind an AXI-Lite port, with an interrupt. Here the map is active: `mmap_decode` turns
the address into the number of a register, and nothing else in the block knows an address. Reads and writes have a map each, as `START`
can only be written.

The decoder sits before the first flop, on the port's own address pins, and what is stored is its result. So the design itself says whose map it
is: `extract.py` finds that the decoder's input is the address of the port. Nothing has to be declared, and the map cannot be tied to the
wrong port. The price is a rule for whoever writes such a block: decode first, then store. A decoder behind a flop, or on the other channel's
address, is not taken for the port's map, and the port is reported as having none.

`python mmap/regs/run.py` checks the block alone, with a stand-in for the DMA:

- the map read from the design, the answers in simulation to a write and a read of all 1024 words, and a list written by hand agree;
- `STATUS` moved in the map, and nowhere else: answers and extracted map both follow;
- each register does what the header of the file says, and `irq` follows done and enable;
- the front end takes the behaviour (`dma_regs_core`) as three guarded actions;
- yosys synthesizes the block without warnings or latches (with `RV_IF_NO_ASSERT`: it cannot read the assertion in `rv_if`).

`mmap/regs/regs_system.sv` puts the block in a system: the system above with a third crossbar port, a 4 KB window that leads through
verilog-axi's AXI-Lite adapter to the registers, and from there to the DMA. No tool or library module had to change. By hand, only the adapter got
a map (what comes in goes out, at the same address); the crossbar's is made from its parameters and the registers' is their decoder.
The `system` check of the same script:

- in simulation the CPU fills RAM 0, programs the DMA, waits for `irq`, reads and clears `STATUS`, and finds the data in RAM 1. No map complains;
- from the design alone, `reach.py` follows the CPU's addresses through two routes into single registers, and shows that the DMA cannot get there:

```
regs_system.cpu.m_axi reads
  0x40000008..0x4000000b -> regs_system.regs.s_axil 0x8..0xb (REGS)
  0x4000000c..0x4000000f -> nothing: not in regs_system.regs.rd_map       START: can only be written
  0x40000010..0x40000013 -> regs_system.regs.s_axil 0x10..0x13 (REGS)
```

The adapter cuts a burst into words, and a route is one access in, one out. So the adapter's map also states that software sends only single words
to the registers. A burst is reported by that map (`a_came_in`; tried with a read), although the hardware would carry it out.

**Can the interrupt still be high after the handler's clearing write?** Not from the copy it cleared. Only a second copy can do it: one that ends on
the very edge of the clear, or before the answer is taken. The rule for software: clear `done` before starting the next copy. Then `irq` is low when
the answer comes, and stays low until that next copy ends. (With two copies ended before one clear, software sees one interrupt for both.)
The `interrupt` check, with `mmap/regs/irq.py` and `tb_irq.sv`:

- Proved with z3, for runs of any length, on one clock cycle of the lifted model: the clearing write is answered OKAY and `irq` is low from that edge
  unless a copy ends on it; done rises only when a copy ends; a copy that ends always sets done; there is one copy exactly while busy; the rule above.
- From the IR: the actions with their guards, values and order, and the reset values. From the elaborated design, as the IR lacks them: the numbers behind
  names like `STATUS`, the fields of an item, and the assignment to `irq`, which is outside the core.
- By hand: how a one-item channel behaves, and that the DMA reports the end of each copy it was given once. "One copy" and the rule rest on the latter.
- Simulated: the end of a second copy on each of 13 edges around the clear, with the answer taken at once and late, and no second copy. `irq` is as
  predicted, and the model agrees with the registers and channels in every cycle.
- It can fail: a clear ignored while busy, a `START` that ignores busy, and `finish` placed before `write` each make exactly one statement false. The
  last one loses an interrupt in simulation too.

Limits: the map has no names for registers, only the number the decoder gives. That the block uses the decoder's result correctly is
only simulated. The front end takes no pins but clock and reset, so `irq` is made outside the core, from the core's state.

## Four faults, and who catches them

`python mmap/system/run.py wrong_window wrong_port deleted_map decode_error` plants each fault in a copy of `system.sv`. The crossbar is never
changed, only what is said about it. Every message must name the right instance, and no other message is allowed.

| Fault | Extraction (no simulation) | Simulation: assertion of the map, and computed map against probes |
|---|---|---|
| Window of RAM 1 half as long in the crossbar's map | `xbar_map: M_ADDR_WIDTH is ..., but ... in system.xbar` | `xbar_map.s_port[i].*.out_port[1].a_port`, with the address |
| The same window twice as long | the same error | `xbar_map.s_port[i].*.a_left`, only when something goes to the part that is not there |
| Crossbar's map with its two target ports swapped | silent | `a_port`, on every access that reaches a RAM |
| RAM map with the index forgotten: both watch RAM 1 | `ram[0].mem.s_axi: no map ...` | not run |
| Maps of the two equal RAMs swapped | **not caught** | not run: both maps say the same |
| Deleted: reads of RAM 1, or the crossbar's whole map | each interface left without one is named | not run: a map that is gone cannot complain |
| Decode error: software means to use a hole | `dead_ends()` in `reach.py`, if the initiator's `ANY` map is precise | `a_hole`, always; `a_mapped` of the initiator, if precise |

- Extraction finds what is missing, connected to the wrong thing, or given other parameters than its crossbar; anything else that is untrue only
  simulation finds. The check of the parameters came with "Moving a window"; before it, the first two faults were silent too. They are still
  simulated, with that error set aside, because the assertions must find them on their own. In the three simulated map faults,
  the accesses that set off an assertion of their port are exactly those that end elsewhere than computed.
- A window that is too long stays unnoticed until an access goes there. The probes do, because they try both sides of every computed edge.
- The swapped twins do no harm (what each initiator reaches is computed right), but the map inside `ram[0]` then speaks for `ram[1]`.
- A decode error is not a fault of a map, so `mmap_route` gives a warning (`a_hole`: port and address), not an error. It appears for each of the
  refused probes and for no other.
- With `ANY` over 32 bits, as in `system.sv`, nothing is promised, so `dead_ends()` lists every hole. In `decode_error` the initiators promise to
  use only the two RAMs. Exactly one contradiction is left, found without simulation: the DMA is meant to write RAM 0 and has no path to it.

## Changes that move no address

`python mmap/refactor/run.py slices split missed` (about 15 s) edits a copy of the system and requires every map statement in it (regions, and map instances with
their connections) to be there still, word for word. Then the computed map must equal the original's in every piece, and the same 448
single accesses must end where computed.

| Change | Existing maps | New by hand |
|---|---|---|
| a register slice in the DMA's link and one before each RAM (verilog-axi's `axi_register`) | none edited | one line, `mmap_axi_through`, in the slice's wrapper `axi_slice.sv`: once, for all uses |
| crossbar, RAMs and their maps moved into a module of their own | none edited, text moved | nothing |
| the decoder of `dma_regs` moved into a module of its own (`split` in `mmap/regs/run.py`) | none edited, text moved | nothing |

The slice needed a new reading rule in the tool, not only a new module. A slice cuts a link in two, and a map wired beside the component stays with
the nets that kept their name: the DMA's `uses` map ends up behind its slice, a RAM's map before its slice. Read link by link, that is an
error. So now: if all traffic of a link goes on, unchanged, to one other link that nothing else feeds, a map on either link counts for both
(`passes()` in `extract.py`). The slice's own map makes that claim, and its assertions check it in simulation.

What is still found (`missed`): a slice without its map is an error that names the slice, the DMA and the RAMs; a missing map of the DMA or of a RAM is still
reported, with the slice between. A slice that loses the top address bit is not seen by extraction, but each address it changes sets off
the slice's own assertion `a_same` in simulation.

Limits: the slices are tried with single accesses, one at a time, not with bursts or overlapping traffic. The rule is for one link in, one link out. The edits are made by the script, as text; the results are in `rundir/mmap/refactor/*.sv`.

## Moving a window

`python mmap/refactor/run.py moved_window` moves RAM 1 from `0x40000` to `0x80000`, in the ways below:

| Change | Before simulation | In simulation |
|---|---|---|
| By the parameter of `system` | no edit needed: crossbar and map take the same parameter, and the computed map moves | 448 accesses end where computed |
| In the crossbar's instance only, its map left as it was | error: `xbar_map: M_BASE_ADDR is ..., but ... in system.xbar` | every access to the old or the new window is reported: `a_left` at the old, `a_port` at the new |
| The same, then the map updated | no error; the computed map is that of the first row | not run |
| By the parameter, while the initiators promise (`ANY`) to use the RAMs at their old addresses | `dead_ends()` names each initiator and direction, with the old range | not run |

So a window cannot move away from its map unnoticed. Two things are not noticed, because no map is wrong:

- With `ANY` over all 32 bits, as in `system.sv`, nothing is promised. Software that still uses the old address gets a decode error, and the
  warning `a_hole`, when it runs. `dead_ends()` is a function to call; `extract.py` and `reach.py` do not fail because of it.
- A promise names addresses, not the target expected there. If the two RAMs change places by the parameter, the computed map shows it, but the
  promises still hold and no one complains. Only a comparison of the computed map with an earlier one would tell.

## A second crossbar level

`python mmap/scale/run.py two_levels twice missed` (about 25 s). `mmap/scale/cluster.sv` is two RAMs behind a second unmodified `axi_crossbar`, with the pins of one RAM. It brings its
own maps: one `mmap_axi_crossbar` and one map for its RAMs. Copies of the system get it in place of a RAM:

| Design | Map statements in the system | Computed against simulated |
|---|---|---|
| the cluster instead of RAM 1 | the same 9, word for word | 528 single accesses, all agree |
| a cluster behind each port, four RAMs | none new; those of the RAMs are gone | 612 single accesses, all agree |

No system map is written, and neither `extract.py` nor `reach.py` was changed for it. The search passes through both crossbars, so what the second one offers
outside the window of the first is not reached: the cluster's RAM 0 has a second window for that. A decode error at the second level is reported by
the second level's map.

| Fault (`missed`) | Found by |
|---|---|
| The second crossbar's window moved, its map left as it was | extraction names map and crossbar; in simulation each access that ends elsewhere sets off the cluster's map, no other |
| The second crossbar's map deleted | extraction names the way into the cluster, and the RAMs behind it |
| A cluster whose own windows lie outside the window of its port | nothing: each map is right. The computed map shows that no initiator reaches it |

Limits: single accesses, one at a time. The cluster has one way in, so its crossbar cannot tell the CPU from the DMA. Here both
crossbars see the address the initiator sent; the next section changes that.

## A bridge that translates addresses

`python mmap/scale/run.py translated reused bad_bridge` (about 20 s). `mmap/scale/axi_translate.sv` is a small bridge of ours: an access in region i of
its parameter `MAP` goes on with `ADD[i]` added to its address. It is put between a port of the first crossbar and a cluster.

| Design | Map statements in the system | Computed against simulated |
|---|---|---|
| a cluster at address 0 behind a bridge with two regions, its halves exchanged | the same 9, word for word | 528 single accesses, all agree |
| the same cluster twice, both with their windows at 0x4_0000, each behind its own bridge | none new; those of the RAMs are gone | 616 single accesses, all agree |

No system map is written. Stated by hand: each bridge's regions and distances, once, as its parameters. Its logic and its map both take them from there.
In the second design the clusters are not told where the system has them, which without bridges leaves one unreachable (`missed`).

Unlike the second crossbar level, this needed new words in the library and the tools:

- `mmap_route` has `ADD`, one 64 bit distance per region, by default 0. `region_t` is as it was, so no existing map changes.
- `mmap_axi_through` takes a map and `ADD`. A region moved out of the address space, or not by a multiple of 4 KB, stops elaboration.
- In the local maps a region has `to`, the address its base has behind the port. `reach.py` goes on from there. A route that moves addresses is not
  taken for a register slice, so no map counts for both of its sides.
- A decode error behind a bridge is reported with the translated address, as the map there sees it, not the one the initiator sent.

| Fault (`bad_bridge`) | Found by |
|---|---|
| The bridge's logic drops address bits instead of adding, so one half shows the other's RAM | extraction is silent; in simulation each access it moves wrongly sets off the bridge's map (`a_same`), no other |
| The bridge's map deleted | extraction names both sides of the bridge |

Limits: single accesses, one at a time. Translation is a fixed distance per region: one that software programs has no form. The logic and the map share
their parameters, so a wrong number there is not a disagreement: only the computed map shows it. An access outside the bridge's regions was not tried.
