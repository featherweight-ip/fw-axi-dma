# fw-axi-dma

An AXI DMA written once, as intent, and realized differently for each question asked of it: can it hang, how fast is it,
what may I change, where did it go wrong. It is the vehicle for a demo, and `axi_dma` from
[verilog-axi](https://github.com/alexforencich/verilog-axi) is the reference it is checked against.

| path | contents |
|---|---|
| `model/gform/` | the engines as named guarded actions on ready/valid channels (the main source) |
| `model/pform/` | the same engines as sequential processes with blocking `get`/`put` |
| `model/*_types_pkg.sv` | the item types, shared by both forms |
| `packages/fw-hdl-spec/modules/rv_if.sv` | the channel library `rv_if`, shared by both forms (path for the scripts: `chanlib.py`) |
| `model/shell/` | the original's pins around our engines, so its `axi_dma.v` takes them unchanged |
| `bench/` | one AXI bench for the original and both forms |
| `checks/csw/` | the engines as C against their RTL, item by item ([README](checks/csw/README.md)) |
| `checks/hang/` | the hang check, from source and AXI's rules ([README](checks/hang/README.md)) |
| `checks/mem/` | the shared memory object with claims on byte ranges and the time of a copy (`model/mem_if.sv`) alone: `python checks/mem/mem.py --mutants` |
| `model/object/` | the memories of the copy subsystem on that object: `python checks/csw/system.py copy4m2-32 --pick gform,memory=object` |
| `model/accel/` | an accelerator in the place of a copy channel, a whole job in one step: `python checks/csw/system.py copy4m2-32 --pick accel,memory=object` |
| `docs/pilot.md` | what the rewrite pilot showed, and what to do next ([page](docs/pilot.md)) |
| `rules/` | pilot: rewrites that carry their own proof, and a checker for them ([README](rules/README.md)) |

The original is not copied here: it comes from `packages/verilog-axi`, unmodified and pinned.

## Running

```
ivpm update && direnv allow                  # dependencies and tools, as listed in ivpm.yaml
direnv exec . python bench/run.py            # baseline: original, G-form, P-form; 4 configurations x 3 seeds
direnv exec . checks/hang/run.sh             # hang check: 13 cases against their expected verdicts, about 25 s
python checks/csw/system.py copy8m4-64u --seed 1   # 8 copy channels, 4 memories: generated C against the RTL in every clock, about 25 s; also copy2-32, copy4m2-32, ..
python checks/csw/system.py copy2m2-32 --seed 1 --runs --pform   # the same in fast C, here with the P-form engines (without --pform: G-form), about 8 s
python checks/hang/share.py                   # can channels that share memories stop each other: a search of the first clocks, about 2 min; --prove: for any number of clocks
direnv exec . python bench/run.py gform --mutant rd-pace --strict    # a planted bug the normal bench misses
```

The baseline passes when every run is clean and each model's AXI trace (all AR, all AW, every byte written) equals the
original's. The first run builds 12 simulators, two at a time.

### Versions

The original and the tools are pinned in `ivpm.yaml`. Our own packages (`zuspec-*`, `fw-hdl-*`) follow their `main`, so
results can move with them. Their folders in `packages/` are ordinary checkouts of `main`, to edit and commit in.

```
ivpm sync && ivpm update                     # move our packages to the latest main (update alone leaves a checkout as it is)
ivpm status                                  # the commit of each package in use
```

`ivpm sync` skips a checkout with a detached HEAD: run `git switch main` in it first. After a move, run the checks again.
`packages/package-lock.json` records the exact commits (`commit_resolved`) but is not in git, so a report of area, speed or
check results must name the commits of the `zuspec-*` and `fw-hdl-*` packages it used.
