# A DMA subsystem as a C software model: design for review

**Status: accepted on 2026-12-23, all seven recommendations included. All seven steps are built and measured: up to 8 channels and 4 memories run as C, with the same memory
and statuses as in Verilator. The goal of 20 times is reached against our own subsystem in Verilator, but [missed against the unmodified `verilog-axi` system](#what-the-whole-subsystem-gains-measured),
where it is 5 to 8 times.** The decisions are [at the end](#decisions).

**Question.** Can the engine sources in this repo, in both forms (P-form processes and G-form guarded actions), also become a C model
that is much faster than RTL simulation, and how large must the design be for that to show?

**Proposal.** Build a multi-channel copy subsystem: 8 DMA channels, 4 RAMs and the interconnect between them. Sizing says a C model
can be about 6 times faster than Verilator when it works beat by beat, and about 50 times when it works burst by burst. Those were
estimates from a hand-written sketch. Generated and measured, at 8 by 4 and burst by burst, it is 5 to 8 times against the RTL of that estimate, and 19 to 34 times against our own subsystem
in Verilator. Single engines gain 11 to 43 times.

## The frame: one design assembly, parts at any level

The design is one **assembly**: SystemVerilog modules connected by channels, with a `config` that picks the version of each part. It always runs in
simulation. Parts can be:

| part | synthesizes | becomes C | connects by |
|---|---|---|---|
| behavioral (accelerators, not-yet-designed blocks) | no | yes, planned | channels, and the shared `mem` object |
| P-form | yes | yes, for both engines | channels |
| G-form | yes | yes, for both engines | channels |
| hand-coded RTL | yes | no | pins, so it needs an adapter to channels |

What follows from this:

- **Zuspec defines the meaning, and standard simulation must show it.** If the two disagree, one of them has a bug. A C model is a faster way to run an assembly, never the only way. So every part, `mem` included, must be
  SystemVerilog that runs in Verilator, and the C is checked against that.
- **Not every configuration can do everything.** One with a behavioral part does not synthesize; one with hand-coded RTL does not become C by this path. The tools
  must refuse such a configuration and name the part.
- **Versions of a part agree on ports, item types, channel capacity and results,** not on cycles. Each version is checked against the more detailed one.

**This belongs to three things,** none of which prescribes a design flow:

| | what it is | today |
|---|---|---|
| **Zuspec** | the meaning: what a channel, an action, a choice, a claim and a protocol guarantee at each level, and how the levels relate | held in the IR's node types and the code that reads them. `zuspec-ir-core/docs` has no page that states it |
| **On-ramps and off-ramps** | languages in and out: SystemVerilog modules, fw-hdl classes, Python, PSS; SystemVerilog, C and Python. Each language has its own library for the shared elements | several exist. In SystemVerilog the module form is `rv_if` in `fw-hdl-spec`; the tests of several packages still have definitions of their own |
| **Tools on the IR** | lower, lift, compare, and answer questions: area and speed, hangs, address map | the parts exist, several only as scripts in this repo that know this design's names |

Every transform states which relation it keeps: same cycles, same items in order, or same memory and statuses at each "done" ([integration.md](integration.md)). That is
what lets people combine steps into their own flows.

The SystemVerilog library goes to `fw-hdl-spec`; `rv_if` is there (`modules/rv_if.sv`). The meaning of its elements goes to Zuspec, because the other
languages share it. How this relates to earlier work: [prior-art.md](prior-art.md).

## What we had at the start

This was the state before step 1. Gaps 1 to 5 below are closed by the new path in `zuspec-be-sw`; the older paths there are unchanged.

| part | state |
|---|---|
| Engine sources, P-form and G-form | ready; the same function in both |
| Front end to Zuspec IR | keeps what we need: blocking `get`/`put` in P-form; named actions, guards and channel calls in G-form |
| `zuspec-rt-core` scheduler | works: threadless coroutines, 38 of 38 tests pass, 9-20 ns per resume |
| `zuspec-be-sw` C generator | **cannot take our engines.** Given their IR, three paths report success and emit C without the engine bodies |
| Interconnect and RAM | only as pin-level Verilog, which the front end does not accept |

What is missing in `zuspec-be-sw`, by importance:

1. No input path for the IR our front end produces (`ProcBlock`, `ApiEndpoint`).
2. A wait inside `for`, `while` or `if` is miscompiled, mostly without an error. Every P-form engine has one.
3. No guarded actions. Its clocked path evaluates everything on every clock and copies all state each time.
4. Values over 64 bits are silently cut to 64. The aligner needs 128 bits when the data is 64 bits wide.
5. Unsupported constructs become comments in the C, not errors.
6. Child components are not clocked, and processes do not share one scheduler.

`zuspec-rt-eng` interprets bytecode for test scenarios, so it is not used here. `zuspec-be-sw` carries its own older copy of the scheduler;
this work uses the one in `zuspec-rt-core`.

## How large, and what to expect

**This section is the estimate made before the work.** What came out is [below](#what-the-whole-subsystem-gains-measured), also [with idle channels](#with-idle-channels).

Both sides copy 4 KB blocks between RAMs, with all channels always busy unless noted.

- **RTL:** the unmodified `verilog-axi` DMA, crossbar and RAMs in Verilator at full optimization, no trace, no assertions.
- **C sketch:** written by hand on the `zuspec-rt-core` scheduler. It moves and checks real data and shares each RAM port between channels.

| channels x RAMs, data width | RTL, MB/s | C beat by beat, MB/s | C burst by burst, MB/s | gain, beat / burst |
|---|---|---|---|---|
| 1 x 1, 32 bits | 33 | 80 | 700 | 2.4 / 21 |
| 2 x 2, 32 bits | 21 | - | - | - |
| 4 x 2, 32 bits | 12 | 79 | 640 | 6.6 / 53 |
| **8 x 4, 32 bits** | **11** | **71** | **595** | **6.3 / 53** |
| 4 x 2, 64 bits | 25 | - | 1350 | - / 55 |
| 8 x 4, 32 bits, channels pause 5000 cycles between blocks | 4.5 | - | 610 | - / 135 |

- **One channel is too small** to show the benefit well. From 4 channels the gain is steady, and 8 gives margin.
- **Batching gives most of the gain.** Beat by beat costs about 82 resumes per 16 beats, burst by burst about 7.
- **Idle time is nearly free in C** and nearly full price in RTL. Real systems are often idle, so this row may matter most.

**The one-channel RTL figure is a best case.** Identical copies of that simulator file ran at 17 to 34 MB/s, depending on where the file landed in the
processor's cache. The table uses the fast end. At 4 and 8 channels copies differ by up to 13%, which does not change the conclusion.

**Read these as an upper bound.** The sketch is not generated code. It leaves out errors, unaligned data, resets and most AXI fields, and its
timing is simpler than the RTL's. The machine was also busy with other work. The bench in this repo is not a fair baseline: it runs at
0.1 million cycles/s, mostly because of its testbench and an unoptimized build.

To repeat: `direnv exec . bench/sizing/run.sh` (the RTL half builds six simulators, a few minutes; `run.sh c` takes seconds; `run.sh rtl "4 2 32 0"` runs one configuration).

## The subsystem

```
 copy jobs --> [channel 0] --AR/AW/W--> +--------------+ --> [RAM 0]
 done     <--  [channel 1] <----R/B---- | interconnect | --> [RAM 1]
               ...                      | (per RAM: an | --> [RAM 2]
               [channel 7]              |  arbiter)    | --> [RAM 3]
                                        +--------------+
```

| block | per | source | form |
|---|---|---|---|
| `rd_addr`, `rd_cmd_chan`, `rd_data`, `wr_eng`, `wr_sts` | channel | exists | P and G |
| `copy_ctl`: a job in, a read and a write descriptor out, both statuses joined into "done" | channel | new, small | P and G |
| request arbiter (AR; AW with its W burst kept together) | RAM | new | G |
| response router (R and B back to the channel by ID) | RAM | new | G |
| RAM read side and write side | RAM | new, small | G |

- **Parameters:** channels 1 to 8, RAMs 1 to 4, data 32 or 64 bits, aligned or unaligned.
- **New blocks are G-form** because arbitration means "act on whichever input is ready", which `get` cannot express and `has` can.
- **AXI IDs:** the shell ties them to 0 today. The interconnect adds the channel number, and each channel still sees its own answers in order.
- **Front end:** a G-form RAM with a memory array and a two-input arbiter both map to IR today (tried). Arrays of channel ports do not, so either
  the front end learns them or an 8-input arbiter is built from two-input ones. I propose teaching the front end.

## How each form becomes C

Both forms become the same thing: an **activation**, which is a C function with a state struct that runs until it can do no more, then says what it is
waiting for. They share channels, scheduler and data types.

**P-form.** The process becomes a state machine that resumes at each `get` or `put`, at any depth of loops and branches. A `get` that finds
an item goes straight on, with no scheduler call.

*Runs (built).* An innermost `while` loop that waits is also written as a loop without waits. It goes round n times, where n is what the items and
places in its channels allow for the most a round can use, and it keeps the loop's own test, so a `tlast` ends it as before. Nothing about the
loop has to be proved: a round that might wait takes the ordinary way. The channels of the beats need room for this (64 items in our checks,
where the RTL has 1 or 2), so an engine can be further ahead of its neighbour than in RTL: this is burst level, order and contents only. A `for`
loop, or a channel without room for four rounds, stays beat by beat, and `PformProgram.loops` says so.

**G-form.** The form looks like RTL, but it says more, and three facts make it fast:

1. **Sleep.** A guard reads only the module's own state and its channels. If no action fires, nothing can change until a channel does. So the
   module sleeps on the channels its guards read, instead of being evaluated every clock. In our bench no action fires in 33-58% of
   the cycles with work in the engine, and never when it is idle.
2. **Commit only what changed.** All actions of a cycle see the old state. Only a register that one action writes and a later one reads
   needs a copy; the generator finds these. In our engines two actions rarely fire together (100 times in the bench run, only in `rd_addr`).
3. **Batch the self-repeating action (built).** `beat` makes up 94% of the firings in `wr_eng` and over 99% in `rd_data`. So a module does many clocks in one
   call while its neighbours stand still, and an action that repeats alone gets its own small loop.

The design wanted to show first that an action fires n times in a row. What was built needs no such proof: the guards are asked again at every beat, against
the items and places that are there, so a `tlast` or a counter ends the loop as it does in the RTL. The price is one test per guard and beat. Taking the tests
of the other guards out by hand made no measurable difference. `GformProgram.cluster_runs` makes this version, `GformProgram.cluster` the cycle-exact one.

## Two timing levels from one source

| level | promise | how it is checked | expected gain at 8 x 4 | measured, one engine | measured at 8 x 4: our subsystem with original engines / unmodified `verilog-axi` |
|---|---|---|---|---|---|
| **cycle** (G-form) | the same action in the same cycle as the RTL of the same source | a trace of every channel, cycle by cycle, against Verilator | about 5 times (estimate) | 8 to 11 times | 4 to 7 / 1 to 1.5 times |
| **burst** (both forms) | the same items in the same order on every channel, same memory, same statuses; time is approximate | channel contents, memory and statuses against Verilator; time error [reported for copy systems](#accelerators-chosen-with-config) | 20 to 50 times (sketch) | 11 to 43 times | 20 to 34 / 5 to 8 times |

The cycle level is what makes the G-form lowering trustworthy: any mistake shows as a first differing cycle. The burst level then has a correct
reference and removes only timing detail. With several channels, approximate time can change who wins an arbiter. So order is compared per
channel, and jobs that run together must not write memory that another one uses.

## What the engines gain, measured

How many times faster the generated C is than the original `verilog-axi` engine in optimized Verilator, for the same input:

| engine, data width | input | P-form, beat by beat | P-form, in runs | G-form, cycle-exact | G-form, in runs |
|---|---|---|---|---|---|
| read, 32 bits | long / short | 4.9 / 4.5 | 43 / 17 | 10 / 9 | 34 / 21 |
| read, 64 bits | long / short | 5.0 / 4.6 | 32 / 14 | 11 / 9 | 32 / 19 |
| write, 32 bits | long / short | 5.3 / 5.0 | 20 / 12 | 9 / 8 | 23 / 18 |
| write, 64 bits | long / short | 5.2 / 4.6 | 18 / 11 | 8 / 8 | 17 / 15 |

- **Conditions.** One engine alone, aligned data, no stalls, `RV_BUF` 2, room for 64 items in the beat channels of the runs, best of several copies of each
  program, time of the bench taken off. "Long" is nearly all one 590 KB transfer, the best case; "short" is many small transfers. Judge by "short".
  The columns in runs come from the same measurement as the original; the other two from a second one with the same settings.
- **Every engine in runs is over the limit of 10 times,** but the P-form write engine with short transfers only just (11 and 12). **Without runs most are under
  it:** the cycle-exact G-form gives 8 to 11 times and the P-form beat by beat about 5. Those two are for checking, not for speed.
- **Against our own source** in Verilator the gain is higher for the P-form, whose RTL simulates 20 to 60% slower than the original, and about the same for the G-form.
- **Where the time goes** (32 bits, G-form in runs): half of the read side is the data engine, 60% of the write side is `wr_eng`, nearly all in the body of the beat.
  Most of the rest is the test program with its copies at the pins; queues and small modules are under 10% each. Short transfers cost more,
  probably because each starts and ends its own run (not measured separately).
- **Not measured:** single engines with unaligned data or with stalls.

To repeat: `python checks/csw/speed.py --buf 2`.

## What the whole subsystem gains, measured

**The goal was 20 times at 8 channels by 4 memories. It depends on what the C is compared with:**

| 8 x 4, `c-gpr` against | 32 bits, long / short | 64 bits, long / short | goal of 20 |
|---|---|---|---|
| our subsystem in Verilator, with the original `verilog-axi` engines in it | 34 / 27 | 28 / 20.5 | reached |
| our subsystem in Verilator, our own source | 30 / 24 | 25 / 18.9 | reached in three of four |
| **the unmodified `verilog-axi` DMAs and crossbar** | **8 / 6** | **6 / 5** | **missed** |

The third row is the RTL of the [sizing table](#how-large-and-what-to-expect), from which the goal was derived. So measured the way the goal was set, **it is missed by
a factor of 3 to 4.** The first two rows say what the generated C saves someone who simulates this subsystem; the third what it saves against the
Verilog that one could have used instead.

**Why the rows differ so much.** Our subsystem is slow in Verilator: with the original engines in it, it takes about 1600 ns per beat at 32 bits, the `verilog-axi` one 350 to 370. Two things multiply:
- One clock costs about 2.5 times as much (3.3 against 1.3 microseconds). The reason was not looked into. The engines are not it, since they are the same.
  Candidates are the `rv_if` channels, our arbiters and routers, and the build with `--timing`, which `rv_if` needs.
- A clock moves fewer beats, 2.2 against 3.6. The jobs differ: ours go between random memories, so some memories idle; in the sizing bench every channel has its own pair.
  With the jobs of the sizing bench ours moves 3.8 ([below](#with-idle-channels)).

### 1 to 8 channels

32 bits, time in ns per beat. A beat is one word read, moved and written; all channels' beats count. "Long" copies fill half to all of a channel's
part of a memory, "short" ones have up to 700 bytes; both stand as long / short.

| channels x memories | original engines in our subsystem | our source | cycle-exact C | fast C, G-form | fast C, P-form | gain over original engines | gain over our source |
|---|---|---|---|---|---|---|---|
| 1 x 1 | 154 / 176 | 139 / 148 | 28 / 32 | 14 / 19 | 16 / 18 | 10 / 10 | 9 / 8 |
| 2 x 1 | 391 / 443 | 326 / 332 | 41 / 52 | 21 / 26 | 20 / 23 | 20 / 19 | 17 / 14 |
| 4 x 1 | 782 / 850 | 672 / 687 | 75 / 89 | 30 / 32 | 25 / 27 | 31 / 32 | 26 / 26 |
| 8 x 1 | 1677 / 1703 | 1237 / 1315 | 133 / 154 | 40 / 45 | 29 / 32 | 57 / 53 | 42 / 41 |
| 1 x 4 | 499 / 618 | 486 / 576 | 72 / 179 | 24 / 31 | 23 / 30 | 22 / 20 | 21 / 19 |
| 2 x 4 | 597 / 689 | 592 / 640 | 84 / 153 | 29 / 40 | 28 / 36 | 22 / 19 | 21 / 18 |
| 4 x 4 | 975 / 1009 | 844 / 907 | 128 / 225 | 38 / 48 | 36 / 43 | 27 / 23 | 24 / 21 |
| 8 x 4 | 1603 / 1638 | 1403 / 1478 | 242 / 326 | 50 / 65 | 47 / 61 | 34 / 27 | 30 / 24 |
| 8 x 4, 64 bits, unaligned | 1688 / 1672 | 1476 / 1544 | 297 / 388 | 62 / 87 | 60 / 82 | 28 / 20.5 | 25 / 18.9 |

The gains are those of the P-form. Against the unmodified `verilog-axi` system (`pure.py`; 4 KB blocks, aligned; ns per beat):

| channels x memories | 1 x 1 | 2 x 1 | 4 x 1 | 8 x 1 | 1 x 4 | 2 x 4 | 4 x 4 | **8 x 4** | 8 x 4, 64 bits |
|---|---|---|---|---|---|---|---|---|---|
| `verilog-axi` | 126 | 203 | 526 | 1143 | 315 | 255 | 222 | **354 to 374** | 381 to 387 |
| gain, long / short | 8 / 7 | 10 / 9 | 20 / 18 | 39 / 35 | 14 / 10 | 9 / 6 | 6 / 5 | **8 / 6** | 6 / 5 |

- **Conditions.** `RV_BUF` 2, no stalls, all jobs inside the memories. **The host was busy with other work** (load 14 on 16 cores). The 8 x 4 rows, except the cycle-exact C, and the second table
  are from programs that took turns 3 to 8 times (medians; for short jobs at 2 x 4 and 4 x 4 the best, as the turns differed by up to 40 %). The other rows are the best of
  2 or 3 copies, one program after another, so single values can be off; one was once off by 50 %.
- **The 64-bit comparison with `verilog-axi` favours neither side cleanly:** ours handles unaligned data there, the sizing bench does not.
- **More channels on one memory gain most,** since an RTL clock costs more with each channel while still only one beat moves.
- **Cycle-exact C** is 3 to 13 times faster than our subsystem with the original engines. Against the unmodified `verilog-axi` system at 8 x 4 it is only 1 to 1.5 times: use it for checking.
- **One tuning step was taken:** with several memories all inner channels have room for 64 items, not only those of the beats. 4 to 12 % faster at 8 x 4; with one memory no gain, so not done there.
  The extra room hid one planted bug, so the checks also run with less room.
- **Accelerators in C have no time here** ([with one](#accelerators-chosen-with-config) they are slower). They need 0.03 to 9 ns per beat, about one `memcpy` per job. That is real copying, but no model of how long the DMA takes, so it is not a gain in this table.
- **Accelerators in Verilator are not faster** than the detailed channels: the same time or up to 1.5 times more. The reason was not looked into.
- **Not measured:** speed with stalls, and of mixes with accelerators.

To repeat: `python checks/csw/speed.py copy8m4-32 --buf 2 --copies 2 --only orig rtl-g c-g c-gr c-gpr`; for `verilog-axi` `python checks/csw/pure.py` (its first lines say what to build before).

### With idle channels

8 x 4, 32 bits, the same jobs on both sides: 4 KB blocks, each channel from one memory to the next. "Paused": each channel waits 5000 clocks between its
jobs. Medians in ns per beat; the programs took turns, twice 4 times, on a quiet host.

| | unmodified `verilog-axi` | our source in Verilator | fast C (`c-gpr`) | gain over `verilog-axi` | gain over our source |
|---|---|---|---|---|---|
| always busy | 321 to 327 | 668 to 671 | 32 | 10 | 21 |
| **paused** | 817 to 860 | 1957 to 1972 | 28 | **29 to 31** | **70** |
| the sketch, paused | 890 (4.5 MB/s) | - | 6.6 (610 MB/s) | 135 | - |

- **With channels that are often idle the goal of 20 is reached,** also against the unmodified `verilog-axi`. The generated C gets a little faster, the Verilog 2.5 to 3 times slower:
  it simulates every clock of a pause.
- **The sketch promised 135.** Its Verilog figure holds (4.7 to 4.9 MB/s now). What is missing is the speed of the C for each beat, as in the busy case.
- **How the C pauses.** Fast C has no clocks. When nothing moves any more, the driver goes to the end of the next pause. So a job takes no time, and two channels
  are never at work together; in Verilog 1.5 to 2 of the 8 are, on average. The bytes and statuses are the same and are checked; how the channels get in each other's way is not modelled.
- **The gain depends on the length of the pause:** longer pauses cost Verilog more and the C nothing. 5000 clocks for blocks that take 1200 to 1700 is the sketch's choice, not a measurement of a real system.
- **Even jobs explain the beats per clock.** With these blocks our subsystem moves 3.8 beats per clock, `verilog-axi` 3.6. So the 2.2 above came from jobs that choose memories at random.
  Our jobs above also cost the C more: 42 to 47 ns per beat for long ones, 32 here.

To repeat: the last two lines of the examples in `checks/csw/README.md`.

### Moving whole bursts in the generated C: tried, not built

Could fast C reach 20 times with all channels busy if each shared block handed on a whole run of beats in one move? This was tried by hand in the generated
C of the small system (2 channels, 2 memories, 32 bits), in all shared blocks that carry data. Memories and `done` stayed the same. Whole program, medians of 8 turns:

| jobs | long | short | equal 4 KB blocks |
|---|---|---|---|
| times faster than the generated C | 1.28 | 1.15 | 1.57 |

- **It is a best case for a generator.** Each block did all its work in one bulk round, and the memories had a fast path for full words besides.
- **The engines do not get faster,** and they take about 30 % of the time here. The plan needed 2.7 times on long jobs.
- **Estimated, not measured, for 8 x 4:** 10 to 16 times over the unmodified `verilog-axi` with equal jobs, 7.7 to 10 with long ones. The goal of 20 stays out of reach that way,
  so the generator was not changed. Bursts as the item that the blocks pass on were not tried.

### Where the time goes

Profiles of 8 x 4, 32 bits, long jobs (`perf`, `speed.py --parts`). Nothing was tuned.

**The generated C** needs about 46 ns per beat, and no single part dominates:

| part of the time | splitters | memories | arbiters, routers | burst hold | write engine | read engine |
|---|---|---|---|---|---|---|
| | 29 % | 18 % | 20 % | 12 % | 12 % | 9 % |

- **Every beat is handed on about nine times,** each time copied and tested as an item of its own, at 4 to 8 ns. Calls are not the problem: one call moves about 28 beats.
- **The sketch is fast because it moves a burst of 16 beats as one item.** Set to one beat per item (`K=1`) it falls from about 570 to about 65 MB/s, less than the generated C on the same host at the
  same time (87 MB/s). So the factor of 7 to 9 fits the size of the items, not poor code for each beat. That bursts as items would bring the generated C near the sketch is an expectation; it was not built.

**The Verilog** at 8 x 4 needs 3.4 us per clock in our subsystem with the original engines, and 1.3 us in the unmodified `verilog-axi` system:

- **Channels between blocks (`rv_if`) take about 1.0 us of ours,** more than two thirds of a whole `verilog-axi` clock. 160 of them join the splitters to the arbiters. The rest of the difference is in the common
  clocked code, which was not divided further.
- **Not the cause:** `--timing` (no scheduler function reaches 1 % of the time), `--flatten` (no faster), the depth of the buffers (`RV_BUF` 1: the same time per clock, but 1.8 times the clocks).
- Our system also moves fewer beats per clock, 2.2 instead of 3.6. Our jobs choose memories at random and can collide, the sizing bench spreads them evenly. [With the same jobs](#with-idle-channels) ours moves 3.8.

## What is proved, what is only simulated, what is assumed

- **Proved: nothing about the C.** No formal tool compares it with the RTL.
- **Proved about the RTL:** the shared parts (arbiters, splitters, memories) never stop for good, for 8 combinations up to 8 x 4 (`checks/hang/share.py --prove`). Assumed there: a stand-in for the copy channel waits
  at least as much as the real one.
- **Simulated, the whole subsystem, C against Verilator:** cycle-exact, every channel in every clock; fast C with either form, with a version for each channel, and with accelerators: memory, statuses
  and contents (`checks/csw/system.py`). A few configurations and seeds, not all combinations.
- **Simulated, C against Verilator on the same source,** both engines, 32 and 64 bits, aligned and unaligned, random stalls, several seeds: cycle-exact G-form, every
  channel in every clock (`checks/csw/gform.py`); P-form, plain and in runs, and G-form in runs, contents and order per channel (`checks/csw/pform.py`,
  `checks/csw/gruns.py`). Each check also has to catch planted errors in the C. Expressions are compared with Verilator on random values.
- **Assumed for runs: contents do not depend on time.** For the P-form this follows from the form: `get` and `put` wait, each channel has one producer and one consumer,
  and nothing can ask whether a channel is empty. A G-form module can ask, so it holds only for modules written that way. Our engines pass. **An arbiter does not qualify:** the generator refuses
  such a module unless its source is marked `(* fw_choice *)`. The mark says that every order it can choose is acceptable. The generator does not check that claim; the comparison of memory and statuses does, by simulation.
- **Runs can hide a hang.** They give the beat channels more room than the RTL has. A design that hangs for lack of room may finish in C, so hangs are judged
  on the RTL (`checks/hang`) or with the cycle-exact C.
- **Fast C can miss a conflict** between an accelerator and a detailed channel, unless it runs with its time in clocks, and even then some short ones ([details](#what-to-add-to-the-model)). Run such a mix in Verilator before you rely on it.
- **Simulation starts after reset** in the version in runs; a reset in mid-operation is not modelled there.
- **The original write engine is a reference for speed only.** It moves the same number of beats, but some contents differ from ours: it sets all strobes on a
  beat with a partial `tkeep` in mid-frame, and reports another length for some transfers. This was not looked into.

## What this design got wrong

- **The gain at 8 x 4 is far below the estimate.** Expected was 53 times burst by burst; against the same RTL it is 5 to 8. The RTL's speed was estimated right (11 MB/s then, 11 now). The C was not:
  the sketch moves 595 MB/s, the generated C 66 to 87. The page called the sketch an upper bound, but a goal of 20 left room for a factor of 2.6, and the factor is 7 to 9. What the
  sketch leaves out is listed [above](#how-large-and-what-to-expect); where the time goes is shown [here](#where-the-time-goes).
- **A subsystem of our own is not faster in Verilator than `verilog-axi`'s.** That was named as a risk to the gain. The opposite came: ours takes over 4 times as long per beat, which makes the gain over it look larger.
- **"From 4 channels the gain is steady" is wrong.** It still grows from 4 to 8 channels, and depends as much on the number of memories.
- **Beat-by-beat C was expected to be about 6 times faster at 8 x 4.** The cycle-exact C is 4 to 7 times faster than our own subsystem, but hardly faster than `verilog-axi`'s.

- **Batching does not need a proof.** The design expected to derive when an action is certain to repeat, and to give up elsewhere. Asking the guards at every beat works for every action,
  and dropping the tests that a proof could have removed gave no measurable gain.
- **Room matters more than expected.** The RTL's channels hold 1 or 2 items, too few for a run to pay off: a P-form run needs room for four rounds. The rule that capacity must stay the
  same therefore holds for the cycle level, not for runs.
- **The cycle level is faster than estimated:** 8 to 11 times for one engine, not 5.
- **More was missing in the front end than listed:** signs of constants and casts, widths of named wires and functions of P-form modules were lost, and some loops were misread. These
  are fixed or refused with the source line.

## A third level: transfers as claimed copies

Built, in Verilator and in C. The numbers in the first table are the sketch's; the generated accelerators have no time, so they are not comparable with it.

**Can a whole DMA operation be one copy between claimed memory, shared for the source and exclusive for the destination?** For speed, yes.
For knowledge, not yet: the engines tell us which bytes, but nothing in the model says that nobody else touches them meanwhile.

One activation per job: claim the source shared and the destination exclusive, wait for the computed time, copy once, release, report "done".

### What it buys

Hand-written sketch, 8 channels x 4 RAMs, 32-bit bus timing, with page claims and one simple bandwidth rule per RAM:

| block size | burst level, MB/s | transfer level, MB/s | time per job | gain over burst |
|---|---|---|---|---|
| 64 bytes | 595 | 3,400 | 19 ns | 6 |
| 1 KB | 625 | 30,000 | 35 ns | 48 |
| 4 KB | 600 | 74,000 | 55 ns | 120 |

This is again an upper bound. All data sits in the processor's cache, and nothing else runs. In a whole system the rest (software, other models) will then
dominate, so expect far less end to end. The gain is per job, so many small blocks gain least. To repeat: `bench/sizing/run.sh transfer`.

### What we know, and what we don't

| needed fact | today | how to get it |
|---|---|---|
| Which bytes a job reads and writes | **in the source:** descriptor address and length (an aligned-only engine rounds the address down) | state it as a function of the descriptor, check it against the AXI addresses |
| That the engine only copies bytes, unchanged and in order | implicit in the loops | a declared summary, tested against the burst level; a proof can come later |
| Which read belongs to which write | nowhere: two separate descriptors, joined by a stream | the new `copy_ctl`: one job, both descriptors, equal lengths |
| When the bytes are taken and given back | only that a status item appears | claim when the job is submitted; release the source at read status, the destination at write status |
| **That nobody else touches them meanwhile** | **nowhere. AXI does not promise it, and the hardware does not lock** | a rule for the users of the DMA, checked while the model runs |
| That the target is plain memory | `mmap/` separates `MEM` from `REGS`, but this is not in the IR | put regions into the IR, as `docs/memory-map.md` proposes |
| How long it takes | only in the lower levels | bandwidth per RAM port and a fixed delay, fitted to the cycle level |
| What happens on an error | partly: the engine reports it, bytes already moved stay moved | report it and stop; rerun the case with the detailed configuration |

Zuspec already has the words, but not joined up for this. `lock`/`share` claims work on numbered resources, not address ranges. Address claims exist for
test scenarios, and they place buffers rather than guard running hardware. `DataTypeAddressSpace` is an empty type.

### What to add to the model

1. **Range claims:** `claim(space, base, size, share | exclusive)` and `release`, on an address space whose regions have a kind. This extends the existing
   `lock`/`share` idea to memory.
2. **An accelerator module** that replaces the detailed one and says what a whole job does. See [below](#accelerators-chosen-with-config). It takes
   the place of a separate contract language: the facts in the table above become its code.
3. **Every other access checks the claims.** A processor write into a claimed source, or a read of a claimed destination, is a conflict. Without this the
   level can give wrong data silently.
4. **A shared-bandwidth clock per RAM port,** so jobs that compete slow each other down.

**Use byte ranges for the rule and pages only for speed.** Two buffers can share a page without conflict: with pages alone, that is a false alarm. A page table
finds the common case quickly; only pages with several owners need the exact ranges.

**A conflict must never just wait.** The hardware would not wait, so waiting would hide a real bug. The model reports the conflict and names both
parties. This is useful in itself: it finds software that touches a buffer the DMA still owns, which RTL simulation only shows as wrong data, if at all.

**The memory object exists in Verilator:** `model/mem_if.sv`, with claims on byte ranges, copies that take time, and reads and writes that respect the claims.
Not there yet: the page table. A conflict ends the run with a line such as
`CONFLICT: the processor reads 00000220..00000227, but channel 0 holds 00000203..00000223 exclusive`. A copy also needs its own claims: an accelerator that
forgets one is reported. `python checks/mem/mem.py --mutants` compares random calls with a model that counts per byte, and finds 19 planted bugs.

**The same operations exist in C, by themselves without time** ([a time can be added](#accelerators-chosen-with-config)): `zsp_mem.h` in the runtime of zuspec-be-sw. `python checks/mem/cmem.py --mutants` repeats the random calls of the
Verilator bench there: same reports in the same words, same data; 20 planted bugs are found. The generated C
calls it for accelerators and for the detailed memories (`system.py --runs --pick accel,memory=object`).

**Planted conflicts in a whole system are all reported,** with both parties and their bytes: `python checks/csw/conflicts.py --mutants`, two channels on one memory,
both accelerators or one of them beside a detailed channel. The processor writes a source or touches a destination in use, also those of the next job in line; two channels write the
same bytes, or one reads what the other writes. Touches after `done`, beside a buffer, or reads of a source are not reported. Five planted bugs in the claims are found.

**The generated C reports the same conflicts,** in the same words (the same command runs both). How much it finds depends on whether it runs with its time in clocks (`timed`, see "Fast C has this time too"):

- **With the time, all scenes and all five planted bugs are found as in Verilator,** also "the processor reads N clocks later", and the accelerator beside a detailed channel with one job each.
- **Still missed with the time: some short overlaps with a detailed channel,** because the C runs that channel a little too fast. Tried at 79 distances: an accelerator's copy of 64, 256 or 1024 bytes, and a detailed
  channel that writes into it after a job of its own of growing length. Verilator reports 17 of them, C with the time 14, C without it none. The three missed ones are the last or the last two before the copy ends. For a processor
  that reads the destination at 194 chosen clocks, C with the time agrees with Verilator each time. No false report was seen.
- **Without the time, C has only an order.** A processor touch while a job is under way, or after `done`, is judged, but "20 clocks later" has no meaning. An accelerator's copy is over one round of the C after it began,
  whatever its length, so a detailed channel that writes the same bytes some rounds later meets no claim, unless the accelerator has several jobs in a row. One planted bug, a claim dropped only while the
  accelerator waits for a memory port, is not found, since this C never waits there.

**So a C run without a report does not prove that software is free of conflicts between an accelerator and a detailed channel.** In the scenes tried, two accelerators are reported in all of them.

- **Jobs of one channel** may write the same bytes, or write where an earlier job reads: they are done in order. But a job that reads what the job before it has yet to write is a conflict:
  wait for `done` first. This is no invention of the model: with two copies of 32 bytes, the detailed channel does read the old bytes. With 256 bytes the write happened to be ahead
  and the data was right; the accelerator reports both.
- **From when to when:** from the clock in which the accelerator takes the job until just before `done`. It takes one job beyond the two under way. Jobs that wait in the
  channel before it are not claimed yet, so a touch of their bytes is not reported.
- **A detailed channel claims nothing for each job.** The testbench holds its part of the destinations for the whole run, also after `done`, and nobody holds its sources by job.
  So software errors with buffers are found with accelerators, or where a detailed channel meets one.

**How long a copy takes in it:** the read takes two clocks per bus word, the write starts 16 words after the read, and the copy is over 26 clocks after the
last word. The next job of the same channel starts while the last one is still being written, with at most two under way. Each RAM has a read port and a write
port that work at the same time, and each port has a clock "free from". Jobs that compete for a port take turns of one burst (16 words). These numbers are
parameters of the object, fitted to the detailed channel with one-item buffers (`RV_BUF` 1). With two-item buffers a word should take one clock; that is not
fitted. The rules are checked against clocks worked out by hand, with planted bugs. The port clocks see only accelerators, not the reads and writes of detailed blocks.

**The detailed memories can keep their bytes in it:** `model/object/ram.sv` has the ports and the clocks of `model/system/ram.sv`, but reads and writes the object. A
`config` rule, `cell ram use object.ram`, chooses it, so the design source does not change. It finds the object by name, as an instance `shared` in the testbench above
it, so no module between needs a port for it. `python checks/csw/system.py copy4m2-32 --pick gform,memory=object --mutants` gives the same memory and statuses as the
normal memories, also with the original's engines in a channel; four planted bugs and a config without the rule are found. The testbench holds claims on what each
channel may write, for the whole run. The number a channel gives with a read is not tested yet: no source is claimed exclusively there.

### Accelerators, chosen with `config`

An accelerator is a behavioral module with the same name, parameters and ports as the module it replaces, kept in its own library. A SystemVerilog `config`
picks it, so the design source does not change:

```systemverilog
// library accel: a whole job is one step (sketch)
module copy_channel #(parameter int ID = 0) (input logic clk, input logic rst,
    rv_if.cons job, rv_if.prod done,
    rv_if.prod ar, /* the other AXI channels: unused here */
    mem_if.user mem);
  always begin
    job_t j;  sts_t s;
    job.get(j);
    mem.claim(ID, j.dst, j.len, EXCLUSIVE);  mem.claim(ID, j.src, j.len, SHARE);
    mem.busy(ID, j.dst, j.src, j.len);      // waits: delay + bandwidth, shared with other jobs
    mem.copy(ID, j.dst, j.src, j.len);
    mem.release_(ID, j.src, j.len);  mem.release_(ID, j.dst, j.len);
    s.tag = j.tag;  s.error = 0;
    done.put(s);
  end
endmodule

config fast;  design work.copy_system;  cell rv_if use work.rv_if;  cell copy_channel use accel.copy_channel;  endconfig
```

**Built for Verilator:** `model/accel/copy_channel.sv`. It differs from the sketch in three points: it has no memory port, but finds the object by the name
`shared`, as the memories do; it needs no `ID`, since the object gives it a number (`enter`), and its instance path stands in the messages; and it clears the low
address bits where the aligned engines do. Inside it are three small parts in a row, joined by channels: one takes a job and claims its bytes, one lets the object
count the time, one copies and says `done`. Each is one process that uses only channels and the object, so that the C generator can take it later. `python checks/csw/system.py copy4m2-32 --pick accel,memory=object --mutants` compares it with the detailed channels:
every `done`, the bytes at the destination when `done` comes, and the memory at the end are the same, for up to 8 channels and 4 memories. The jobs are random, but
those with an end outside the memory are left out: there the accelerator stops the run. Five planted bugs and a config without the memory rule are found.

**Fast beside detailed channels** works too, with the same comparison and planted bugs, on seed 1: `copy2-32 --pick gform,0=accel,memory=object`,
`copy2-32 --pick accel,1=orig,memory=object` and `copy4m2-32 --pick pform,2=accel,memory=object`.

**How far its time is off:** `python checks/csw/timing.py copy4m2-32` runs both and compares the clocks of `done`. Random jobs of up to 1 KB, no stalls; fitted
on seed 1, and seed 2 (1 and 4 channels) gives about the same:

| Channels, memories | Last `done` of a channel | One job, mean error without sign |
|---|---|---|
| 1, 1 | within 1 % | 0 to 6 %, by size |
| 4, 2 | -11 to +3 % | 20 to 63 % |
| 8, 4 | -4 to +10 % | 37 to 79 % |

So use it for the time of a whole workload, not for the latency of one job among others. Before the fit it was up to twice too fast: it took one clock per word.

**Fast C has this time too, if asked for** (`timed` in `checks/csw/sim_mem.h`; without it, C still only orders things). The memory ports are the clock: a copy or a burst takes its port for
so many clocks, and when nothing can move any more the program jumps to the next clock in which something is due. The memories must be on the shared object.

- **Accelerators in C take the same time as in Verilator:** the last `done` of a channel is at most 1.2 % apart (1 and 4 channels, 2 seeds). With several channels single jobs can differ more, since two
  channels that ask for a port at about the same time may be served in either order. `timing.py copy-32 copy4m2-32 --side both --mutants` fails above 2 %; seven planted bugs are found.
- **Our detailed channels in fast C** (`timing.py copy4m2-32 --side c --pick gform`) against their exact clocks, which are those of Verilator and of the cycle-exact C. Jobs of up to 1 KB, no stalls, one-item buffers, seed 1:

| Channels, memories, bits | Last `done` of a channel | One job of 256 to 1023 bytes: sum, mean error without sign | One job of 1 to 63 bytes: the same |
|---|---|---|---|
| 1, 1, 32 | -12 % | -2 %, 5 % | -36 %, 36 % |
| 2, 2, 64 | -10 and -12 % | -1 %, 18 % | -26 %, 65 % |
| 4, 2, 32 | -5 to -10 % | +1 %, 16 % | -27 %, 55 % |
| 8, 4, 32 | 0 to -12 % | +9 %, 32 % | -25 %, 65 % |

- **It is too fast, mostly for short jobs:** alone, a job lacks about 4 to 10 clocks, the time inside the engines, which has no place in this model. Nothing was fitted for these channels.
- **Room in the buffers costs accuracy:** with 64 items instead of the RTL's, which makes fast C fast, the totals are off by -24 to +8 % and short jobs by twice as much or more.
- **Not covered:** bursts outside the memories take no time, so jobs that fail are left out; two-item buffers; pauses.
- **Accelerators of 64 bits are too fast,** in Verilator as in C: 40 % in a mix with three detailed channels (`copy4m2-64`). Their numbers were fitted with 32 bits.

**What this time costs in speed,** in ns per beat, long / short jobs, 32 bits, `RV_BUF` 2 (`speed.py copy2m2-32 copy8m4-32 --buf 2 --copies 2 --only rtl-g rtl-a c-g c-gr c-gro c-grt c-a c-at`; the best of 2 copies):

| | 2 x 2 | 8 x 4 |
|---|---|---|
| accelerators in C, no time (`c-a`) | 0.05 / 1.2 | 0.3 / 4.3 |
| **accelerators in C with the time** (`c-at`) | 4.1 / 8.6 | 18 / 40 |
| accelerators in Verilator (`rtl-a`) | 648 / 673 | 1658 / 1685 |
| our detailed channels in fast C, no time, own memories (`c-gr`) | 28 / 33 | 46 / 60 |
| the same on the shared object (`c-gro`) | 40 / 45 | 76 / 90 |
| **the same with the time** (`c-grt`) | 437 / 634 | 1084 / 1366 |
| cycle-exact C (`c-g`) | 67 / 132 | 229 / 307 |
| our source in Verilator (`rtl-g`) | 456 / 534 | 1267 / 1340 |

- **Accelerators keep most of their speed:** with the time they are 40 to 160 times faster than the same accelerators in Verilator, and count the same clocks per beat (within 1 %).
- **Do not use the time for detailed channels: cycle-exact C is 4 to 7 times faster and its clocks are exact.** With the time, fast C is about as slow as Verilator, 11 to 15 times slower than without it.
- **The reason is waiting, not the bookkeeping:** a burst that waits for its port is asked again up to 256 times per call (`TURNS` in `checks/csw/gruns.py`). With 16 instead, long jobs take 136 ns (2 x 2) and 395 ns (8 x 4)
  with the same clocks, still slower than cycle-exact C. Nothing was changed: this was a measurement, not tuning.

In a mix the two kinds share the time of each RAM port: a burst of a detailed RAM waits for the slices of the accelerators that came before it, and they for the
burst. Without that they did not see each other, and a channel was up to 54 % too fast. Without accelerators the clocks of the detailed memories do not
change. `python checks/csw/timing.py copy4m2-32 --pick gform,0=accel`, last `done` of a channel against a run with detailed channels only, seed 1:

| Mix (configuration) | Accelerators | Detailed channels |
|---|---|---|
| 1 accelerator, 1 detailed (`copy2-32`) | -11 % | +20 % |
| 1 accelerator, 1 detailed (`copy2-32u`) | -11 % | +13 % |
| 3 accelerators, 1 detailed (`copy4m2-64u`) | -12 to -5 % | +15 % |
| 1 accelerator, 3 detailed (`copy4m2-32`) | -36 % | +1 to +7 % |

The last row is the weak one. The likely reason: only one burst of all the detailed channels waits at a RAM at a time, so a lone accelerator gets about every second turn
instead of every fourth. Read the time of the detailed channels from such a mix, not that of the accelerator.

**The form is P-form plus a memory port.** The same generator handles it, and only the few `mem` operations are new, in the runtime. It is just as
useful for blocks without a detailed version yet.

**Where to cut.** The unit is `copy_channel`: `copy_ctl` and the five engine modules of one channel. An accelerator must keep the ports of what it replaces, and a module that has only AXI ports can reach memory only through the
bus, which is the cost we want to skip. So the storage moves out of the RAM blocks into one shared `mem` object, which also holds the claims and the bandwidth clocks.
The detailed RAM blocks use it too, and check claims there. Fast and detailed channels can then run side by side on the same memory. The alternative, replacing
the whole subsystem at once, is simpler but all or nothing.

**What this changes.** The choice is made when the model is built, not per job. A job the accelerator cannot do (overlapping ranges, a register target, an error)
is reported and the run stops; rerun that case with the detailed configuration. An accelerator could hand such jobs to a detailed channel inside it, but
the inner one needs another module name, or the `config` replaces it as well, without end.

**An accelerator is written by hand, so it can be wrong.** Each one comes with a check that runs the same jobs on both versions and compares memory and
statuses at every "done", with its timing error reported. The promise is weaker than at burst level: nothing on the AXI channels can be compared.

**Tool support.** Verilator has supported `config` since issue #5891, including as `--top`. Tried on small examples with the pinned 5.055, `-Wall` on:

| `config` rule | slang (our front end's parser) | Verilator 5.055 |
|---|---|---|
| `cell m use accel.m` | works | works |
| `default liblist accel work` | works | works, **but it also decides about everything inside a chosen module** (so says the language): leave it out |
| `cell m liblist accel work` | not tried | works |
| `instance top.u1 use accel.m` | works | works, **unless the module around the instance is used more than once: then it replaces all of them, without a message** |
| `instance ... liblist accel work` | works | **ignored without a message** |
| `cell m use other_name`, no library named | works | **ignored without a message** |
| a library that does not exist | reported | **ignored without a message** |
| `instance top.ch[1].u ...` | not in the language | not in the language |

- **Put accelerators in their own library, and select with `use library.module`.** For all channels, use `cell`.
- **To mix levels by channel,** use `instance`, with the channels as separately named instances directly in the top. A path cannot name one element of a generate
  loop.
- **Each version is a complete library:** `copy_channel` and everything inside it. Shared parts (`rv_if`, packages, arbiters, memories) are once in `work`. Without
  `default liblist`, what is inside a chosen module is looked for in its own library first. slang then needs `cell rv_if use work.rv_if`.
- **Order for Verilator:** packages first, then the libraries, then `work` with the config in it as the last. Otherwise it does not find the config.
- **Every run prints which modules were chosen, and fails if they are not those asked for,** because a wrong choice is otherwise silent. The simulator reports it
  itself: `%m %l` in every module of a library.
- **It works in the real design, in Verilator:** `python checks/csw/system.py copy4m2-32 --pick gform,1=orig,2=pform` gives channel 1 the original's engines, channel 2 the
  P-form and the others the G-form. Memory and statuses are the same as with our G-form everywhere. With `--mutants` four wrong rules are planted; all are found.
- **The fast C follows the same choice:** `python checks/csw/system.py copy2-32 --runs --pick gform,1=pform` reads the design through the same libraries and rules, makes
  the C with the G-form in channel 0 and the P-form in channel 1, and compares it with the G-form RTL. The run prints the choice and fails if it is another. The same four
  wrong rules are found. Not possible yet: the C for every clock (`gform.py`) with a choice; it has the G-form only.
- **A version that can't become C is refused by name:** with `1=orig` the message is `copy_sys.ch1.rd: module rd_engine of library orig is neither an engine nor a slot`.

### Replacing the channel itself

`config` can also replace the interface `rv_if`, so a more abstract channel can go in when the blocks at its ends do not need the detail. Tried on a
source, a middle block and a checking sink, all in P-form, 32-bit beats, Verilator 5.055:

| channel | time per beat | gain |
|---|---|---|
| `rv_if` as it is, with clock and handshake | 128 ns | 1 |
| abstract: a queue and an event, no clock | 97 ns | 1.3 |
| the same, each item 16 beats | 7.4 ns | 17 |

- **Removing the handshake buys little; larger items buy a lot.** Larger items change the item type, so the blocks at both ends must change too. `config` cannot do that
  by replacing the channel alone.
- **All or none, for now.** `cell rv_if use lib.rv_if` works in slang and Verilator. Replacing one channel is refused by both, because the blocks' ports are tied to
  the original `rv_if`. Ports declared as plain `interface` solve that in slang, but Verilator stops with an internal error, and our front end accepts only `rv_if` ports.
- **Both ends must use only what the abstract channel offers.** P-form ends need `get`/`put`. G-form ends need `has`/`room`/`load`/`pop` and a clock. An end wired to
  the pins, as in the shells and `rv_slot`, needs the detailed channel or an adapter.
- **Capacity must stay the same** (the runs of step 4 already break this, see [above](#what-is-proved-what-is-only-simulated-what-is-assumed)), or a design that hangs may stop hanging in the abstract model.

## Where the code goes

- **`zuspec-be-sw`:** a new path from `ProcBlock` to C beside the existing ones, on the `zuspec-rt-core` scheduler. It refuses what it does not
  support, with the source line. Extending the present coroutine path would mean replacing its core anyway.
- **`zuspec-ir-core`:** channel capacity (done: `ItemChannel`, filled in by `ChannelMapper` in `zuspec-fe-sv`), and the action analysis, moved out of `checks/hang` so that other backends can use it.
- **`zuspec-fe-sv`:** arrays of channel ports; for the third level, `config`, libraries and the `mem` port.
- **This repo:** the new blocks, the subsystem top, the comparison bench and the measurements.

This path starts from Zuspec IR and does not touch any synthesis engine.

## Steps, each with a check that can stop the work

| # | step | done when |
|---|---|---|
| 1 | P-form read engine to C, beat by beat (done: `checks/csw/pform.py`, by simulation) | contents equal the RTL's, aligned and unaligned, 32 and 64 bits |
| 2 | G-form read engine to C, cycle level (done, and the write engine too: `checks/csw/gform.py`, by simulation) | every channel equal in every cycle, with random stalls |
| 3 | Both on the write engine (done: the same two checks, nothing in the generator is special to one engine) | the same checks; no change to the generator that is special to one engine |
| 4 | Batching, both forms (done, lowest gain 11 times; contents checked by simulation: `checks/csw/pform.py`, `checks/csw/gruns.py`; speed: `checks/csw/speed.py`) | contents unchanged. **Stop and review if one engine gains less than 10 times over Verilator** (the sketch's one channel: 21), taking the best of several copies of the simulator |
| 5 | (done: `checks/csw/system.py`) The assembly: new blocks and the subsystem top, with separately named channels and selection by `config`; an adapter from AXI pins to channels, so that the `verilog-axi` DMA can take the place of our engines | same memory and statuses for 1, 2, 4 and 8 channels, in Verilator and in C; in Verilator also with the `verilog-axi` DMA in the same place |
| 6 | (done, with one limit: fast C can miss some conflicts, few of them if it runs with a time; `checks/csw/conflicts.py`) Transfer level: shared `mem` object with range claims, an accelerator for the copy channel, chosen by `config` | same memory and statuses as burst level at every "done"; planted conflicts are all reported |
| 7 | Measure (done: `checks/csw/speed.py`, `checks/csw/pure.py`; [goal reached against our own subsystem, missed against `verilog-axi`](#what-the-whole-subsystem-gains-measured)) | the table above with generated code. **Goal: 20 times at 8 x 4, burst level** |

Speed is always compared with an optimized Verilator build, both of the same source and of the `verilog-axi` original.

## Main risks

As seen before the work, with what became of each.

- **Generated code may be much slower than the sketch,** through struct copies, wide values and small calls. **It is:** 7 to 9 times slower at 8 x 4. Step 4 found 11 to 43 times for single engines, so this did not stop the work.
- **Arbiters in runs.** Their results depend on time. Solved by a mark in the source; they run in fast C, and order is compared per channel.
- **Cycle accuracy depends on `rv_if` details:** both ends hold a buffer, and items are seen a cycle later. The C channel copies this, and the comparison in every cycle passes.
- **A Verilator model of our own interconnect may be faster than `verilog-axi`'s crossbar,** which would reduce the gain. It is slower, see [above](#what-this-design-got-wrong).

## Decisions

Each was accepted as recommended.

1. **Size:** 8 channels by 4 RAMs, with 1 to 8 channels as the sweep? *Recommended: yes.*
2. **Interconnect:** write our own in G-form, or model the `verilog-axi` crossbar by hand in C? *Recommended: our own.* Then everything in the
   C model is generated from source, and arbitration tests G-form well. `verilog-axi` stays as the outside reference.
3. **Timing levels:** both, with cycle level first for G-form? *Recommended: both.* Burst level alone is less work, but errors would be much harder to find.
4. **Generator:** a new path in `zuspec-be-sw`, leaving the existing ones alone? *Recommended: yes.*
5. **Transfer level:** add it as step 6, with range claims as a general Zuspec feature and not a DMA special? *Recommended: yes,* after burst level, which is its
   reference.
6. **Conflicts:** report and stop, as above? *Recommended: yes.*
7. **Accelerators:** one copy channel is the unit that gets replaced, with storage in a shared `mem` object? *Recommended: yes.* Replacing the whole subsystem is
   less work, but fast and detailed channels could not be mixed.
