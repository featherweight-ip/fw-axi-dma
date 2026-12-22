# Rewrite rules that carry their own proof

A rule is a folder. `check.py` checks one rule on one source file and says yes or no, with the reasons. It does not
search for rules, choose between them or put them in order: a person or a tool proposes, this decides.

```
direnv exec . python rules/check.py rules/carry_select model/gform/rd_addr.sv -D AW=32 [--at issue_ar] [-o new.sv]
direnv exec . python rules/check.py rules/buffer model/gform/rd_eng_top.sv --at cmd_a --set BUF=2     # --at a channel
direnv exec . python -m pytest -q rules          # the checker accepts, and refuses for each reason it should
```

The checker runs the hang check itself, on the whole engine with the rewritten text in it (step 5 below). The bench is
separate, and so is the hang check for other widths, for unaligned transfers or with the planted bugs:

```
direnv exec . python bench/run.py --with new/rd_addr.sv new/wr_eng.sv --aw 32 --strict      # traces against the original's
direnv exec . python checks/hang/hang.py --with new/rd_addr.sv new/wr_eng.sv --aw 32        # every G-form hang case
```

`after.sv` has its widths as numbers: make the file with the AW and DW it will run with. The tools do not check this.

## The folder

| file | contents |
|---|---|
| `before.sv` | the pattern: SystemVerilog with holes. `$x` is one operand, `$x:any` any balanced text |
| `after.sv` | the replacement. `$new.x` is a local name used nowhere else in the file |
| `rule.py` | the rest, below |

```python
TITLE   = "one line"
PARAMS  = {"K": 13}                             # defaults; change with --set K=12
EFFECT  = {"waits": "same", "buffers": "same"}  # or a few words on what changes
ASSUMES = []                                    # optional: facts nobody checks, always printed
def bind(site): ...                             # optional: more names for after.sv, such as a width
def conditions(site): yield Cond(text, ok, why) # True, False, or None: not decided
def prove(site): return Proof(status, what, detail)
```

`site` has the matched text (`bind`), its widths from the elaborated design (`widths`) and the parameters.

## What the checker does

1. **Match.** On text, not on a syntax tree. An operand never takes in an operator, so too few matches are possible
   (`a * b + c` is not `$a + $b`), and each match is printed.
2. **Conditions.** Each must hold. "Not decided" refuses the rule, as a failure does. A condition nobody checked must say
   `declared=True`, and is printed again under "assumed". `prove_at(site, "($b >> $K) == 0")` decides a fact about the
   operands from the source: it asserts it just before the match in the module's own text, and yosys checks the whole
   engine from any register state. A match that cannot be reached proves nothing. The checker adds one condition itself:
   an operand in `(...)` must have the same width by itself as in its place, or the rewrite could cut a carry.
3. **Proof.** Only `proved` counts; `bounded` and `unknown` refuse. `prove_comb` puts `before.sv` and `after.sv`
   themselves into one circuit, with every operand an arbitrary value of its real width, and asks yosys for a
   difference. So the proof is about the text that gets pasted in, not a model of it. It also checks that the assumption
   can be met.
4. **Effect on waits and buffers.** Read from the source before and after, with the hang check's own extraction
   (`checks/hang/skeleton.py`), and compared with `EFFECT`. A change the rule does not claim refuses it, and so does a
   claimed change that does not happen.
5. **Hang check.** After every rewrite, on the whole engine: the rewritten text with the files beside it, or with the
   model's where there is none. It is the search of `checks/hang`, on what step 4 read. A possible hang refuses the
   rewrite and prints who waits for whom, and whether the original has a cycle too; an engine it cannot judge is refused.
   To apply several rules, keep the rewritten files in one folder: each check then sees the ones before it.
6. **Verdict.** `ACCEPTED`, or `REFUSED` with every reason. `-o` writes only an accepted rewrite, never into `model/`.

## Limits

- The hang check is a search, not a proof, and can raise a false alarm (`checks/hang/README.md`): it then refuses a
  rewrite that is fine. Confirm a hang on the bench with `--strict`.
- A verdict holds for the printed configuration (widths, buffers) only.
- `EFFECT` that names a change is compared as "changed or not"; the words are for the reader.
- `prove_at` looks at one cycle, from any state. A fact that needs history (an invariant) is refused, and the
  counterexample may start in a state the engine never reaches; the checker says so.
- An operand written `$x:any` does not get the width check on `(...)`.
- `prove_comb` covers rewrites inside one cycle. `prove_overlap` (`stream.py`) covers one kind that moves work between
  cycles: later work no longer waits for an action's done flag. Per channel it proves the same items in the same order, not
  the cycle times, not the order between channels, and not that the engine still makes progress.
- `prove_overlap` needs rv_if ports only, one clock and reset, and no memories; it refuses anything else. A channel may be
  loaded or popped in several places: the proof shows that no clock does it twice. When the proof fails from a state that may be
  unreachable, it looks for facts of the form `a || b` on one-bit registers and held channels, proves them by induction, and
  tries once more; the report lists them. A transfer cut off by a reset is not compared.
- `prove_fifo` (`fifo.py`) covers one channel by itself: `before.sv` and `after.sv`, with the design's own `rv_if.sv`, each against
  an ideal queue, by induction, so for any length of time. It assumes that no module lets an item depend on timing, and it
  says nothing about the engine's progress: fewer items can hang an engine, and only the hang check sees that.
- The matcher, slang, yosys, sby, z3 and bitwuzla are trusted.

## A rewrite that is right by itself and hangs the engine

The planted bug `mut` makes a W beat also wait for room on AW. With two entries on `aw` that is harmless; with one it is not.
Taking the second entry out is an ordinary use of the `buffer` rule:

```
mkdir -p rundir/rw/need/deep rundir/rw/need/shallow; cp model/gform/wr_*.sv rundir/rw/need/deep/
python -c 'import sys; sys.path.insert(0, "checks/hang"); from mutate import mutate; print(mutate("mut", sys.stdin.read()), end="")' \
    < model/gform/wr_eng.sv > rundir/rw/need/deep/wr_eng.sv
python rules/check.py rules/buffer model/gform/wr_eng_top.sv --at aw --set BUF=2 -o rundir/rw/need/deep/wr_eng_top.sv
python rules/check.py rules/buffer rundir/rw/need/deep/wr_eng_top.sv --at aw --set BUF=1          # REFUSED
```

```
   proof       proved, 0.5 s: aw gives the items it took, in the same order, at any timing ...
   hang        POSSIBLE in wr_eng_top after the rewrite; the original has none. Each waits for the next:
               AW item taken AXI, AW-W: W item offered [any of them]
               W item offered is made by e.beat/axis+ent+w
               e.beat/axis+ent+w needs room (buffer 1) on AW item taken
   REFUSED     the rewritten engine can hang
```

A refused file is not written, so to simulate it put `.BUF(1)` in a copy by hand (`shallow/`, with the same `wr_eng.sv`):

```
python bench/run.py --with rundir/rw/need/shallow/wr_eng.sv rundir/rw/need/shallow/wr_eng_top.sv --strict
```

| 4 configurations, 3 seeds | normal | `+rout=1` | `+awaitw`: no AW taken before W data is seen |
|---|---|---|---|
| `aw` with 2 entries | 12 of 12 pass | 12 of 12 | 12 of 12 |
| `aw` with 1 entry, refused | **12 of 12 pass**, up to 3% slower | 12 of 12 | **0 of 12: each hangs** at the first write, no AW or W beat taken |

A pass means the original's traces. So the proof of the channel is true, a normal simulation sees nothing wrong, and only the
check of the whole engine refuses the rewrite. The hang is the cycle the checker printed. Two limits of the example: the wait is
planted (the unmodified engine is live with one entry), and the hang needs that subordinate, which AXI allows.
`test_the_bench_agrees_with_the_refusal` repeats it for one configuration and seed.

## Rules

| rule | state |
|---|---|
| `overlap` | accepted on `overlap/example/rd_addr.sv` (`--at start`), and gives `model/gform/rd_addr.sv` back: AW 16, 32 and 64. The relation between the two forms is made from the action and its flag; nothing about `rd_addr` is typed in. Refused with the reason in words, read from the source before the proof: an action that clears the flag without waiting for it, a register written by one side and used by the other, an action that writes more than its flag, a load that never tests `room`. The tests check that the proof refuses each of these by itself too. **The write engine**, split by hand to have a done flag (`overlap/example/wr_eng.sv`, `--at beat`): accepted, with facts the proof finds itself; the hang check finds no wait cycle. A wait planted in the result is reported as a hang, and hangs on the bench. No file in `model/gform` has a done flag to drop. No clear speed gain on the bench |
| `carry_select` | accepted on both engines with K=13, S=6: AW and DW 32 and 64, aligned and unaligned. Refused with K=6 at DW=32: a burst can be 64 bytes. Both engines rewritten: the original's traces and the G-form's cycle counts at AW 16 (also strict) and 32, DW 32 and 64, aligned and unaligned, 3 seeds; hang report the same as before the rewrite |
| `buffer` | on a channel's declaration in `model/gform/*_eng_top.sv` (`--at` the channel, `--set BUF=n`). Accepted on `cmd_a`, `cmd_d`, `r`, `ar`, `ent_e` and `desc`, 1 to 2 (and `ent_e` to 4), and back from 2 to 1 on `cmd_d`; the report gives the capacity: `cmd_a: 2 items -> 4 items`. A channel between two modules has a buffer on each side, so it grows by two items at a time, a channel to the pins by one. BUF is a power of two. The model has 1 everywhere and the G-form needs 1, so an entry can only be taken out of a channel made deeper before. Tested with `rv_if.sv` broken in five ways (drops, repeats, swaps, overfills, wastes space): each is refused with a counterexample from a reset. The invariant names registers of `rv_if`, nothing of an engine. Two entries on the data channels (`r` and `axis` of the read engine, `axis` and `w` of the write engine) take about a third off the bench's cycles; on `cmd_a` they gain nothing (`docs/pilot.md`) |
