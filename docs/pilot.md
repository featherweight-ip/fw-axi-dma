# Pilot results: rewrites that carry their own proof

**Question.** Can an engine be improved in small named steps, each proved to keep its behaviour, with a check that the
whole engine still cannot hang? The G-form engines (named guarded actions on ready/valid channels) were the subject.

**Answer.** Yes for three rules. Two of them buy something, and the gains hold after placement with wires. Used together they
bring our engines to about the speed of the original ones. The third rule, the newest idea, is proved but fits one module only.

| rule | what it does | buys | costs (placed area) |
|---|---|---|---|
| `buffer`, on the data channels | a channel holds two items, not one | **half the cycles for a long read**; 34-35% fewer bench cycles, from 1.7 to 1.1 times the original's | 23-26% at 32 bits, 32-33% at 64 |
| `carry_select` | splits a long address adder | **12-13% shorter period** at 64 bits; 3-5% at 32 bits | 5-6% at 64 bits; at 32 bits 5% on the write engine, within the noise on the read engine |
| `overlap` | two steps that ran in turn run together | one cycle for a lone read descriptor; no period or area gain | period slightly worse at 64 bits (synthesis; not placed) |

A second entry on the *command* channel (`cmd_a`) buys nothing measured and costs 15-20% of the read engine's area
(synthesis). The rule is the same; where it is applied decides. No tool chose the place: a person did.

## After placement

Period and area with placement, clock tree, repair and estimated wires, in sky130hd. Each figure is the median of 10 runs (5 synthesis
recipes, 2 densities). "32" and "64" are both the address and the data width. "Original" is the `verilog-axi` engine.

| engine | | original | plain G-form | `carry_select` | deeper data buffers | both |
|---|---|---|---|---|---|---|
| read 32 | period, ns | 2.87 | 2.84 | 2.70 | 2.81 | 2.73 |
| | area, um2 | 98009 | 25326 | 25820 | 31166 | 31413 |
| | one 4 KB read, us | 2.98 | 5.86 | 5.56 | 2.92 | 2.84 |
| read 64 | period, ns | 3.39 | 3.39 | 2.99 | 3.29 | 2.96 |
| | area, um2 | 155380 | 32489 | 34043 | 42888 | 44345 |
| | one 4 KB read, us | 1.78 | 3.53 | 3.11 | 1.74 | 1.57 |
| write 32 | period, ns | 2.89 | 2.86 | 2.78 | 2.80 | 2.67 |
| | area, um2 | 147334 | 27033 | 28261 | 34072 | 34297 |
| write 64 | period, ns | 3.39 | 3.41 | 2.98 | 3.28 | 2.91 |
| | area, um2 | 204424 | 35041 | 36984 | 46673 | 47785 |

The 4 KB time is cycles times period, for the read engine alone and a memory that answers after 10 cycles and never stalls. The write engine was not timed alone.
A gain counts only if all 10 runs agree on its direction. The two densities are nearly the same run, so that is worth about 5
independent ones.

**What survived**

- `carry_select`: yes. The gain is clear at 64 bits and small at 32, where the write engine's closest run gained only 0.01 ns.
- Deeper buffers: yes. They save cycles, and the period shows no clear change either way.
- Both together: the gains add up. A 4 KB read takes 52-56% less time than in the plain engine, for 24-36% more area.
- Not survived: the shorter period that deeper buffers seemed to give the 32-bit write engine in synthesis.

**Against the original**

- *Speed: about equal.* A long read takes the same cycles, within 0.5%. The write engine with both rules has a shorter period (8% at 32 bits,
  14% at 64). The read engine's is shorter in 9 of 10 runs, which by the rule above does not count. With random stalls ours still
  needs 1.11 times the cycles; times the period, that is 0.95 to 1.06 of the original's time. This last figure is an
  estimate, because the bench does not separate reads from writes.
- *Area: do not quote "3 to 4 times smaller".* The original's 32-entry FIFOs, built from flops here, hold 85-90% of its
  flops. Cut to 2 entries (synthesis only, not simulated) it is 2% larger to 16% smaller than our plain engines, and smaller than ours
  with both rules. On an FPGA its FIFOs are cheap memory, so the difference would shrink there too.
- *Where the original wins:* random stalls, which its deep FIFOs absorb; short 64-byte transfers (6% fewer cycles); and logic area
  apart from storage. On a run of 16-byte transfers ours takes 36% fewer cycles.

**Limits.** One corner (typical, 25C, 1.8V), no power, no signal integrity. Wires are estimated from global routing; two plain engines were routed
in full to check that, and agreed within 0.03 ns.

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

## What was only simulated or measured

- **Simulated:** rewritten engines give the original's AXI traces: 4 configurations, 3 seeds, 16-bit addresses
  (`carry_select` also 32-bit; `carry_select` and deeper buffers together also 32 and 64-bit). The data-channel buffers were also run with two awkward but legal memories (36 of 36 runs equal). All cycle counts come from simulation.
- **Combined rules:** each rule is proved by itself. That the two work together rests on the bench and the hang check, not on a proof.
- **Measured:** area and period, as described above. Five recipes agreeing by chance has odds of about 1 in 16, so small gains are
  weak evidence.
- **Not tried:** placing `overlap`, or the original with shallow FIFOs on the bench.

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

## Recommendation: continue, with `overlap` on a second module

Placement was the first test, and it passed: there is a real choice, reached by proved steps only. Keep the plain engine for
smallest area, add `carry_select` for clock period at 64 bits, or use both rules for about half the time per 4 KB read.

That justifies the two rules, but both are well-known edits that a designer could make by hand. Whether a *system* of rewrites is worth
building depends on the harder kind, so:

1. **Next: make `overlap` work on the write engine**, with no facts typed in for that design. The proof must find by itself which states
   can be reached. *Main risk:* this may not work. *Stop rule:* if the write engine is not accepted after five work steps, record why and stop.
   Facts written by hand do not count as success.
2. **Alternative, safer and smaller: a rule for deep, cheap buffers** (storage in latches or a RAM instead of flops). It would attack
   the 1.11 times cycles under stalls and the 23-33% area. *Main risk:* how much depth helps is not measured, and it says
   little about the rewrite idea.

If step 1 fails, keep `buffer`, `carry_select` and the hang check as stand-alone tools and do not build a rewrite system.

## Check it yourself

With the tools on the path (`direnv allow`, or `packages/{python,yosys,verilator}/bin`; the last holds a solver too):

```
python -m pytest -q rules                                              # accepts and refusals of each rule
checks/hang/run.sh                                                     # 13 cases with known verdicts
python checks/ppa/run.py --aw 32 --dw 32                               # area, period, cycles; also --aw 64 --dw 64
python checks/ppa/run.py --rule both                                   # the two rules together

# placement: 2 to 8 minutes per engine group, uses all cores, so one at a time; add --aw 64 --dw 64 for 64 bits
python checks/ppa/place.py rd rd_cs rd_data2 rd_both -v                # the same with wr
python checks/ppa/place.py rd_orig wr_orig -v                          # the original engines

mkdir -p rundir/rw/data1 rundir/rw/data2                               # deeper data channels, then the bench
python rules/check.py rules/buffer model/gform/rd_eng_top.sv --at r --set BUF=2 -o rundir/rw/data1/rd_eng_top.sv
python rules/check.py rules/buffer rundir/rw/data1/rd_eng_top.sv --at axis --set BUF=2 -o rundir/rw/data2/rd_eng_top.sv
python rules/check.py rules/buffer model/gform/wr_eng_top.sv --at axis --set BUF=2 -o rundir/rw/data1/wr_eng_top.sv
python rules/check.py rules/buffer rundir/rw/data1/wr_eng_top.sv --at w --set BUF=2 -o rundir/rw/data2/wr_eng_top.sv
python bench/run.py --with rundir/rw/data2/rd_eng_top.sv rundir/rw/data2/wr_eng_top.sv [--strict]
```

Rule format and limits: [rules/README.md](../rules/README.md). Hang check: [checks/hang/README.md](../checks/hang/README.md).
