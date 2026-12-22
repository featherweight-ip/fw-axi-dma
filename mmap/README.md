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
