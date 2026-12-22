# Memory map as part of the design

Work in progress: the address map of a system, written as instanced modules, so that it reaches the IR with the behaviour.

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
| `mmap_route` | passive route: an access leaves through the port the map names, address unchanged |
| `mmap_axi_crossbar` | the map of an `axi_crossbar`, from the same parameters and connections: nothing is typed twice |
| `mmap_rules` | inside every map: misaligned or overlapping regions stop elaboration |

An initiator whose addresses software decides (a DMA) gets a map with one region of kind `ANY`, not `mmap_none`.

`python mmap/example/run.py` (about 20 s) checks it. By simulation: the decoder at 65536 addresses; the crossbar's map with given and
with default windows; nine wrong maps, each caught by the assertion meant for it. By synthesis: the passive modules add no cells
(same count of every cell type with and without them, after flattening, before mapping to gates).

Limits:

- The assertions are checked in simulation only: they see the traffic that occurs, and nothing is proved for all traffic.
- "Address unchanged" compares the sums of the addresses that came in and left whenever none is on its way, not one by one.
- An access that enters and never leaves or gets an answer is not reported: there is no time limit in the map.
- `M_SECURE` is refused. The AXI view reports what an access covers; it is not an AXI protocol checker.

A fact about the crossbar, found here: after a decode error with nothing else in flight, that port and direction accept no further
mapped access. `axi_crossbar_addr` counts the error as a finished transaction but not as a started one, so `trans_count_reg` goes below
zero and `trans_limit` holds. The testbench resets after each error; `run.py` checks that the hang is still there.
