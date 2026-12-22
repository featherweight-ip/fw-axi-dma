# Rewrite rules that carry their own proof

A rule is a folder. `check.py` checks one rule on one source file and says yes or no, with the reasons. It does not
search for rules, choose between them or put them in order: a person or a tool proposes, this decides.

```
direnv exec . python rules/check.py rules/carry_select model/gform/rd_addr.sv -D AW=32 [--at issue_ar] [-o new.sv]
direnv exec . python -m pytest -q rules          # the checker accepts, and refuses for each reason it should
```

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
   `declared=True`, and is printed again under "assumed".
3. **Proof.** Only `proved` counts; `bounded` and `unknown` refuse. `prove_comb` puts `before.sv` and `after.sv`
   themselves into one circuit, with every operand an arbitrary value of its real width, and asks yosys for a
   difference. So the proof is about the text that gets pasted in, not a model of it. It also checks that the assumption
   can be met.
4. **Effect on waits and buffers.** Read from the source before and after, with the hang check's own extraction
   (`checks/hang/skeleton.py`), and compared with `EFFECT`. A change the rule does not claim refuses it, and so does a
   claimed change that does not happen. **This is not the hang check**: that must still run on the rewritten engine.
5. **Verdict.** `ACCEPTED`, or `REFUSED` with every reason. `-o` writes only an accepted rewrite, never into `model/`.

## Limits

- A verdict holds for the printed configuration (widths, buffers) only.
- `EFFECT` that names a change is compared as "changed or not"; the words are for the reader.
- `prove_comb` covers rewrites inside one cycle. A rewrite that moves work between cycles needs a proof per channel (same
  items, same order), which does not exist yet.
- The matcher, slang, yosys and z3 are trusted.

## Rules

| rule | state |
|---|---|
| `carry_select` | matches and is proved for a small operand; refused on both engines until that bound is proved from the source |
