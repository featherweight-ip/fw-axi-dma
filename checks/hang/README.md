# Can this engine hang? Answered from its source

Derives who waits on whom from G- and P-form source, with nothing declared about the engine, and searches the result for
a cycle. It covers both engines in both forms, including actions that overlap and channels that move many items per
transaction. One of the four planted bugs looks like a false alarm.

```
direnv exec . checks/hang/run.sh [case ...]                          # all 13 cases, about 25 s
direnv exec . python bench/run.py gform --mutant <name> --strict     # the same verdict in the bench
```

`rules/check.py` runs the same search after every rewrite, on the rewritten engine.

## Results

"Strict" is a legal but awkward subordinate: `+awaitw` for writes (no AWREADY before W data), `+rout=1` for reads (accepts
one read burst at a time). Simulations: seeds 1-3, 100 descriptors each way.

| case | verdict | removed by | normal bench | strict subordinate |
|---|---|---|---|---|
| `p-buf0` P-form write, no buffers | hang | buffer 1 on AW | | hangs (P-form, not rerun here) |
| `p-buf1` same source, one entry | live | | | passes (not rerun here) |
| `g-buf1` G-form write | live | | passes | passes |
| `g-unal` same, unaligned | live | | not run | not run |
| `g-mut-buf1` a W beat also waits for room on AW | hang | buffer 2 on AW | **passes** | hangs |
| `g-mut-buf2` same mutant, two entries | live | | passes | passes |
| `rd` G-form read, command and ARs overlap | live | | passes | passes |
| `rd-unal` same, unaligned | live | | not run | not run |
| `rd-p-buf0`, `rd-p-buf1` P-form read | live | | not run | not run |
| `rd-mut-last` the command is sent after the last AR | hang | no buffer | hangs | hangs |
| `rd-mut-pace` the command waits until the ARs are ahead | hang | no buffer | **passes** | hangs |
| `rd-mut-room` the command also waits for room on AR | hang | no buffer | passes | **passes: probably a false alarm** |

Every mutant verdict was made before that mutant was simulated. `rd-mut-room` also passes with 16 descriptors in flight and
1 or 4 bursts outstanding. The likely reason: the command can fall behind its ARs only while four earlier commands
fill the path, and as those finish they free AR room. The graph treats each wait alone, so it cannot see that.

Without the "one read burst at a time" rule, `rd-mut-last` and `rd-mut-pace` come out live: the hang is the engine and that
subordinate together, as it should be. (`rd-mut-last` hangs on the normal bench because that stops at 32 bursts.)

The cycle for `rd-mut-pace`, shortened:

```
command offered      needs room on AR: an AR taken        [any AR of this descriptor]
that AR taken        AXI, AR-R: the burst before is read
that burst read      by rd_data, once it has the command
rd_data's command    is the command offered
```

## Method

1. **IR.** Each module goes through the front end's own mapper (`zuspec-fe-sv` `ModuleMapper`), before lowering.
2. **Skeleton.** Both forms become the same thing: the points where items move, what each needs, and which can follow
   which. P-form: read from the control flow. G-form: some hundreds of small z3 queries (a few seconds), each about one or
   two actions:
   - some action is always enabled once its channels are ready, so it can wait only on channels;
   - which channels each action needs, and which action can come next;
   - the invariants these need: implications between 1-bit registers and "is zero" tests, tried and pruned.
3. **Overlap.** If two actions can be enabled together, "comes next" means nothing. Then an action waits for the actions
   that can **enable** it. That needs two more facts, both checked:
   - the two do not interfere: neither writes a register the other names. They may share a channel only when one tests
     `room` where the other loads. Otherwise the module is refused;
   - a disabled action always has an enabled one behind it, so a stuck module is stuck on a channel the graph follows.
4. **Transactions.** Each module counts transactions by one of its channels: AW for writes, the descriptor or command for
   reads. One item per transaction is derived, not assumed (by path, or with counters in z3 for overlapping actions).
   If W beats may go before their AW, the AW count does not say which transaction a beat is in. Then the check looks for an
   action that never overlaps another and after which each AW, and each item to another module, is the first of its kind,
   and counts that action (`opener`; `plan` in the overlapped write engine). With none, the module is refused.
5. **Graph.** Events ("AW item taken", "beat done") with an edge for each wait. An edge carries a **lag** of two parts: how
   many transactions back it looks, then how many items back inside the transaction. A wait from a once-per-transaction
   event to a repeated one may be for any item, also a later one.
6. **Verdict.** A cycle whose lags add up to nothing back is a transaction waiting for itself: a possible hang. Any other
   cycle waits for something earlier, so it ends. The least buffer that clears every cycle is the load-bearing capacity
   (gap L). This takes milliseconds.

Declared, all about the environment: AXI's dependency rules (`axi_depends.yaml`) and which pins are which AXI channel.

## Assumed, and printed with the verdict

- Read engine: every descriptor has at least one AR and one R, and `rd_data` takes as many beats as `rd_addr` asked for.
  The first part matters: **the unmodified engine hangs on a zero-length descriptor** (`+zlen=20`), which is illegal
  input for the original too. So the printed assumption is a real rule for whoever writes descriptors.
- P-form write engine: every AW is followed by a W (branch conditions are ignored there; G-form derives it).

## What it found on the way

- `finish` pops `desc` without testing `has`. That is safe only because an earlier action saw the item and nothing popped it
  since. The check proves it by tracking "item still held" per input.
- The IR of a top module carries no channel capacity, so `load.py` reads `BUF` from the elaborated SystemVerilog. For
  the graph to come from IR alone, a channel needs its capacity in the IR.

## Limits

- **Not a proof.** "Live" rests on the argument in Method, checked on these cases only. It also does not look for an
  engine that loops for ever without moving an item.
- **A hang is a candidate.** Each wait is taken alone and alternatives count as "waits on all of them", so false alarms
  happen (`rd-mut-room`). Confirm one by simulation or a bounded check of that cycle.
- For an overlapped write engine "every transaction has a W beat" is printed as assumed: the graph follows one wait at a
  time, so it does not see that `next` waits for both AW and W.
- **Overlap that shares state is refused:** two actions enabled together where one writes what the other reads.
- Two-level transactions only (items in a transaction). A module must have a channel that opens or closes each one.
- The AXI rules were written from memory; confirm them against IHI 0022.
- Four mutants, all of one kind: an extra or moved wait. Other kinds of bug have not been tried.

## Shared parts: several channels, arbiters, splitters, memories

```
python checks/hang/share.py [case ...]        # search: 9 cases, two at a time, about 2 min; --list
python checks/hang/share.py [case ...] --prove   # proof for any number of clocks; all 12 about 5 min, `c2m1 c1m2` 6 s
```

The graph above takes one engine at a time. `share.py` asks the other question: can channels that share memories stop each
other for good? It takes `model/system/copy_sys.sv` with all its shared parts, and puts `channel.sv` in the place of each copy channel: a
stand-in that says what a channel may do and what it must do at the least. Yosys makes one netlist, and ABC searches it, for every choice of
the channels in every clock, for a **stop**: a copy is open, no item moves on any link, and no channel is obliged to move.

A group of channels that wait only for each other, while others go on, is such a stop too: the others may have no more
jobs, and then nothing moves. A channel that waits for ever because others always go first is not looked for; the arbiters are round robin.

| case (channels, memories) | result |
|---|---|
| 1 by 2 | no stop in 31 clocks |
| 2 by 1 | no stop in 23 clocks |
| 2 by 2 | no stop in 26 clocks |
| 4 by 1 | no stop in 21 clocks |
| 2 by 4 | no stop in 24 clocks |
| `burst_hold` sends a request before the burst is whole, 2 by 1 and 2 by 2 | **stop** after 16 and 23 clocks |
| a read goes to another memory without waiting for earlier data, 1 by 2 | **stop** after 20 clocks |
| a write goes to another memory without waiting for earlier answers, 1 by 2 | **stop** after 34 clocks |

- **Proved for any number of clocks** (`--prove`), at the smaller sizes below: 1 by 2, 2 by 1, 2 by 2, 4 by 1, 2 by 4, 8 by 1, 4 by 4 and 8 by 4 (channels by memories). The proof is an
  induction: `relations.svh` says what is always true between the registers of the parts, for example "beats that a channel waits for = beats of its
  requests under way + beats on their way back". If all of it holds and nothing has stopped, the same is true one clock later. ABC does it; Yosys' own SAT
  solver gave the same answer for 2 by 1, 1 by 2 and 2 by 2. Each planted bug breaks a relation (after 4, 6 and 23 clocks), and has no proof.
- A relation can't hide a stop: it is proved with the rest, never assumed of the design.
- **Not proved:** the sizes of the source, with bursts of 16 beats (`--full`): 1 by 2 was undecided after 240 s. That larger buffers bring no new way to
  stop is an argument from the parts (nothing in them depends on the size but the room), not a result.
- The search needs no relations, and shows a stop as such; it stays as a second, independent check.
- **Smaller sizes:** bursts of 1 or 2 beats and not up to 16, `burst_hold` for 4 beats, counters of the splitters for 4 beats and 2 bursts, at
  most 7 beats under way per channel. The text of the parts is changed only there (`SMALL`, `LOG2`).
- **Assumed:** that the engines do at least what `channel.sv` says they must. It was written from reading them, and no tool compares the two. Also
  that `done` is always taken. That no register changes while no item moves on any link is part of the proof.
