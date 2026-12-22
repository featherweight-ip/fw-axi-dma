# Pilot results: rewrites that carry their own proof

**Question.** Can an engine be improved in small named steps, each proved to keep its behaviour, with a check that the
whole engine still cannot hang? The G-form engines (named guarded actions on ready/valid channels) were the subject.

**Answer.** Yes for three rules. Two of them buy something in synthesis or simulation. The third, the newest idea, is
proved but fits one module only. Nothing has been placed, so no area or period below is final.

| rule | what it does | buys | costs |
|---|---|---|---|
| `buffer`, on the data channels | a channel holds two items, not one | **34-35% fewer bench cycles**: from 1.7 to 1.1 times the original's | 26% more area at 32 bits, 36-37% at 64 |
| `carry_select` | splits a long address adder | 13-14% shorter period with 64-bit addresses; at 32 bits 8% on the write engine, no clear gain on the read engine | 2% more area at 32 bits, 6-8% at 64 |
| `overlap` | two steps that ran in turn run together | one cycle for a lone read descriptor; no period or area gain | period slightly worse at 64 bits |

A second entry on the *command* channel (`cmd_a`) buys nothing measured and costs 15-20% of the read engine's area. The
rule is the same; where it is applied decides. No tool chose the place: a person did.

## What was proved

Every proof is for one configuration (widths, buffers) per run, and trusts slang, yosys, the solvers and the text matcher.

- **`carry_select`**: old and new expression are equal for every operand. The bound this needs (second operand below 2^13)
  is itself proved from the engine's source. With a bound that is too small, the rule is refused with a counterexample.
- **`buffer`**: the channel is a queue before and after, at any timing and for any length of time. Assumed, not checked: no
  module lets an item depend on timing.
- **`overlap`**: every channel carries the same items in the same order, for any length of time. No invariant was written by
  hand. Assumed, not checked: the module never pops an empty channel before the rewrite, and its surroundings do not
  depend on timing. Not covered: the order between channels, and a transfer cut off by a reset.

None of these proofs says the engine still makes progress. That is the job of the hang check, which reruns on the whole
engine after every rewrite. It is a search over who waits for whom, **not a proof**. It assumes legal descriptors (not
zero length), and can raise a false alarm.

## What was only simulated or synthesized

- **Simulated:** rewritten engines give the original's AXI traces: 4 configurations, 3 seeds, 16-bit addresses
  (`carry_select` also 32-bit). The data-channel buffers were also run with two awkward but legal memories (36 of 36 runs equal). All cycle counts come from simulation.
- **Synthesized, not placed:** area and period, sky130hd, no wires, ideal clock. A gain counts only if five synthesis recipes
  agree on its direction. Five agreeing by chance has odds of about 1 in 16, so small gains are weak evidence.
- **Not tried:** the rules combined, and the original's own area and period, so "1.1 times the cycles" is not yet a full
  comparison with it.

## A rewrite that is right by itself, and refused

Removing a buffer entry from the write address channel is proved correct for that channel, and all 12 normal
simulations pass. The checker still refuses it and names the cycle of waits. With a memory that accepts no address before it
sees data, which AXI allows, all 12 simulations hang. **The bug was planted**: the engine was first given an extra wait.
The unmodified engine is safe with one entry. This shows what the check can catch, not a fault found in the design.

## How much is specific to this design

| part | knows about this design |
|---|---|
| the rules' patterns and conditions | no signal or module names. `carry_select` has a default bound (2^13) that suits AXI's 4 KB bursts; `buffer` and `overlap` match the G-form's way of writing a channel and an action |
| the proofs (`rules/stream.py`, `rules/fifo.py`) | the channel library `rv_if` and its registers, nothing of an engine |
| the checker (`rules/check.py`) | this repo's folders and the `rd_`/`wr_` file names |
| the hang check (`checks/hang/`) | the list of modules, which pins are which AXI channel, AXI's own rules, and three assumptions about the read engine |

By use the picture is less general. `carry_select` and `buffer` work on both engines. **`overlap` works on one module.** Its
"before" was made for the pilot by undoing an overlap the model already had. The write engine, split by hand to give it a
second chance, was refused: its proof needs facts about reachable states, which the rule cannot find by itself.

## Recommendation: continue, with placement next

1. **Place and route the points found here**: the engines as they are, with `carry_select`, with deeper data channels, with both, and the
   original. This shows whether there is a real choice between area, period and cycles, reached by proved steps only.
   *Main risk:* the period gains are 0.2 to 0.4 ns before wires, and may vanish. The cycle gain does not depend on
   placement. OpenROAD is already pinned here.
2. **Then widen `overlap` to the write engine.** This is the test of the new idea. *Main risk:* finding the missing facts
   automatically may not work, and writing them by hand for each design would defeat the purpose. Set a stop rule first.

Do not add more rules before step 1. Stop if placement removes the period gains *and* `overlap` stays at one module: what is
left, deeper buffers with a hang check, is useful but does not need a rewrite system.

## Check it yourself

With the tools on the path (`direnv allow`, or `packages/{python,yosys,verilator}/bin`; the last holds a solver too):

```
python -m pytest -q rules                                              # accepts and refusals of each rule
checks/hang/run.sh                                                     # 13 cases with known verdicts
python checks/ppa/run.py --aw 32 --dw 32                               # area, period, cycles; also --aw 64 --dw 64

mkdir -p rundir/rw/data1 rundir/rw/data2                               # deeper data channels, then the bench
python rules/check.py rules/buffer model/gform/rd_eng_top.sv --at r --set BUF=2 -o rundir/rw/data1/rd_eng_top.sv
python rules/check.py rules/buffer rundir/rw/data1/rd_eng_top.sv --at axis --set BUF=2 -o rundir/rw/data2/rd_eng_top.sv
python rules/check.py rules/buffer model/gform/wr_eng_top.sv --at axis --set BUF=2 -o rundir/rw/data1/wr_eng_top.sv
python rules/check.py rules/buffer rundir/rw/data1/wr_eng_top.sv --at w --set BUF=2 -o rundir/rw/data2/wr_eng_top.sv
python bench/run.py --with rundir/rw/data2/rd_eng_top.sv rundir/rw/data2/wr_eng_top.sv [--strict]
```

Rule format and limits: [rules/README.md](../rules/README.md). Hang check: [checks/hang/README.md](../checks/hang/README.md).
