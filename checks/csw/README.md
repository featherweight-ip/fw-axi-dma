# Does the C of an engine do what its RTL does?

`pform.py` makes C from the P-form engine (zuspec-fe-sv, then zuspec-be-sw `proc/`) and RTL from the same source with
Verilator, gives both the same input, and compares every item of every channel, in order, also inside the engine.

```
python checks/csw/pform.py                        # both engines (rd, wr): 32 and 64 bits, `u` = unaligned; about 25 s when it must build
python checks/csw/pform.py --mutants              # also 35 planted bugs, each must be caught; 55 s
python checks/csw/pform.py rd-64u --seed 2 --stall 70
```

- The input is random, with the hard places made likely: lengths beside a beat and a burst, transfers that end beside a
  4 KB boundary, an address that wraps, one length that uses the top bit, error responses. The R beats are exactly those
  the descriptors need, so an engine that takes one too few or waits for one too many is seen.
- Pins stall at random on both sides. The C has no time: there a stalled pin lets the other threads go first, sometimes for
  long, so that every channel fills and runs empty. The comparison says nothing about cycles.
- Write engine: one AXIS frame per descriptor, which ends with the transfer, before it or after it; and exactly the B
  responses needed, one per burst.
- A length of 0 is in the input of the write engine (no burst, no status, the frame is dropped), not of the read engine.
- Simulation only: this is a test, not a proof.
- Another engine is one entry in `ENGINES`: its files, its top, its input.

The P-form C is compared twice: with the buffers of the RTL, and in runs, with room for `--room` items (64) in the channels of the beats.
The check prints which loops became runs.

`speed.py` measures how fast both forms run, as C and in Verilator at full optimization, beside verilog-axi's engine, on the same
input and with the cost of the bench on its own. `--buf 2` gives the G-form a beat in every clock. `c-pr` is the P-form C in runs on rt-core, `c-gpr` the P-form
in runs without it, the way it stands beside arbiters. It also takes the copy systems (`copy2-32`), where statuses and, in C, memories are checked.
There `--pause 5000` lets each channel wait so many clocks between its jobs, and `--inputs blocks` gives the jobs of `bench/sizing`; `pure.py` has both options too.

`system.py` does the same per clock for two read engines that share one memory (`model/system/rd_sys2.sv`), with the clock comparison of
`gform.py`. C and RTL come from one source, so it also computes what each channel must deliver from the descriptors and the memory
alone, and compares that with the beats and statuses. `--mutants` plants each of 7 bugs twice: in the C, seen by the clocks, and in
both sides, seen by the contents or by items that are left. It does not check whether the arbiter is fair.
`syswr-*` are two write engines that store to one memory (`model/system/wr_sys2.sv`; jobs, contents and planted bugs in `syswr.py`): the
memory at the end and each status are compared with what the jobs and frames say. Each engine keeps to its own half of the memory.
`copy-*` are one copy channel (`model/system/copy_channel.sv`: `copy_ctl` and both engines) on a memory that it reads and writes: jobs in,
`done` out, memory and each `done` compared with what the jobs say (`syscopy.py`). Sources and destinations are in different halves,
since jobs that are under way together must not overlap.
`copy2-*`, `copy4-*` and `copy8-*` are several copy channels that share the memory (`copy_sys.sv`), so far only with `--pform`. They need
`burst_hold.sv`: an arbiter that gives the write bus to a channel whose data has not come yet can stop all channels for good.
`copy1m2-*` to `copy8m4-*` (channels, memories) have 2 or 4 memories and a pair of splitters per channel, also only with `--pform`. Each
channel copies between all of them, also across the border of two memories and to addresses in none.
`--pform` runs no C: it compares the RTL with P-form engines and P-form copy control against the G-form RTL, for all of these systems. The
items of each channel, the memory and the contents must be the same, the clocks need not. Arbiters, memories and the two pass-through
blocks (`rd_cmd_chan`, `wr_sts_chan`) are G-form in both: the P-form pass-through blocks are slots on pins and do not fit between channels
with buffers. A build in which a signal has two drivers is refused.
`--orig` is the same comparison with the engines of verilog-axi, unchanged, in the place of ours, for the `copy*` systems. `model/orig/` has the
adapters from their pins to our channels. The channels inside our engines are left out, and bytes of a write beat that are not stored do not
count: ours has 0 there, the original does not.

```
python checks/csw/system.py                       # 32 and 64 bits, aligned and `u`, two seeds; 15 s
python checks/csw/system.py syslev-32 syslev-64u  # the same system made of levels (`rd_sys2_levels.sv`)
python checks/csw/system.py syswr-32 syswr-64u --seed 1 --mutants   # two write engines; also with `--runs`
python checks/csw/system.py copy-32 copy-64u --seed 1 --mutants    # one copy channel; also with `--runs`
python checks/csw/system.py copy-32 copy-64u --seed 1 --pform --mutants   # P-form RTL against G-form RTL; 1 min when it must build
python checks/csw/system.py copy-32 copy-64u --seed 1 --orig --mutants   # the original's engines in the copy channel; 4 planted bugs; also copy8m4-64u
python checks/csw/system.py copy2-32 copy4-64u copy8-32u --seed 1 --pform   # 2, 4 and 8 copy channels on one memory; RTL only
python checks/csw/system.py copy8m4-64u --seed 1 --runs   # 8 copy channels, 4 memories, the C that does many clocks in one call: 1 min, nearly all of it gcc
python checks/csw/system.py copy2m2-32 --seed 1 --runs --mutants   # 16 planted bugs; 80 s
python checks/csw/system.py copy4m4-32 --seed 1 --pform --mutants -j 1   # 4 channels, 4 memories, 7 planted bugs; under 1 min
python checks/csw/arrays.py --mutants --synth    # both arbiters and the router alone with 2, 3 and 8 channels, also in runs and in yosys; 35 s
python checks/csw/split.py --mutants --synth     # `rd_split`, `wr_split`: one channel to 2 and 4 memories (stand-ins, `echo.sv`), as `arrays.py`; 75 s
python checks/csw/system.py sys-32 sys-32u --seed 1 --mutants -j 1     # 25 s
python checks/csw/system.py --seed 1 --runs --mutants   # the C that does many clocks in one call; about 30 s
python checks/csw/speed.py sys-32 --only rtl-g c-g c-gr --buf 2 --parts   # speed, and which module takes the time; 10 s
python checks/csw/speed.py copy2-32 --only rtl-g c-g c-gr c-gpr --buf 2   # speed of the whole copy subsystem; 20 s
python checks/csw/pure.py   # the same C against the unmodified verilog-axi DMAs and crossbar; builds nothing, see its first lines; 15 s
bash bench/sizing/run.sh rtl "8 4 32 5000"; python checks/csw/speed.py copy8m4-32 --buf 2 --copies 1 --only rtl-g c-gpr --pause 5000 --inputs blocks   # builds for the next line; 100 s
python checks/csw/pure.py copy8m4-32 --pause 5000 --inputs blocks --only c-gpr rtl-g   # with idle channels; 12 s
```

`timing.py` measures how far the time of the accelerator (`system.py --pick accel,memory=object`) is from the detailed copy channel, by size of the job:
`python checks/csw/timing.py copy-32 copy4m2-32`. With `--pick gform,0=accel`: a mix, each channel against itself among detailed ones only.
Fast C with a time in clocks: `--side c --pick gform` (our detailed channels, how far off) and `--side both --mutants` (accelerators in C against those in Verilator, with a limit).
The time is that of the memory ports (`timed` in `sim_mem.h`).
