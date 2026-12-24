# Integration: one structure, lifted where wanted

**Status: proposal.** It builds on the frame in [sw-subsystem.md](sw-subsystem.md) and changes how levels are chosen there: per connection first, `config` second.

**The idea.** There is one description of the design: parts, and the typed connections between them. It is simple, runs in a standard simulator, and has a path
to synthesis. A faster model is never a second design. It is the same structure with some connections and parts *lifted*: carried out more abstractly, in
SystemVerilog, in classes or in C, without changing what they mean.

This works because tools can read two things from the source: the **structure** (what is connected to what) and the **intent** (what each connection and part
promises). A connection made of loose wires says neither.

## What makes a lift safe

**A part whose behavior does not depend on when items arrive, only on their order, gives the same output items whatever carries them.** Then any channel that keeps the
order and the capacity can replace any other, and nothing has to be compared to know it.

| part | depends on timing? | so |
|---|---|---|
| P-form, using only blocking `get`/`put` | no: it cannot tell whether an item was late | safe by construction |
| G-form, with guards on `has`/`room` | possibly | must be shown per module; `rules/stream.py` already does a close relative of this proof, for a rewrite |
| arbiter: "whichever comes first" | **yes, that is its purpose** | must be marked as a choice; see below |
| timers, abort inputs, polling software | yes | marked the same way |
| hand-coded RTL behind pins | unknown | assumed, and compared |

This property has a long history: it is what makes dataflow networks and latency-insensitive designs work. Capacity stays part of it, or a real hang may disappear.

## Comparing two versions

Three relations, from strict to loose. Every comparison names the one it uses.

| relation | what is equal | used for |
|---|---|---|
| **cycle** | every item, in the same cycle | G-form in C against its RTL |
| **stream** | the items of each channel, in order | beat and burst levels; the default |
| **commit** | memory and statuses at each "done" | whole transfers, accelerators |

**Two versions at different sizes need a map** between them, for example "this address and these 16 beats are one burst". Write it once per *protocol*, not per block, as
code that runs. The same map is then the adapter between levels, the translator inside the comparison, and the definition of what lifting that protocol means.

**The place to compare is the channel.** It can record its own items, so no part changes, and every implementation (SystemVerilog, class or C) writes the same trace. One tool
compares traces and reports the first difference, by channel and item.

**Choices need their own rule.** Two correct runs of an arbiter can differ. The versions below differ only in buffer size:

```
one item:  200 100 201 101 202 102 203 103 204 104 205 105 206 106 ...
two items: 200 201 100 202 203 204 101 205 206 207 102 208 209 210 ...
```

Each source's items keep their order, but the merged order differs, and neither is wrong. So a choice is declared as one in the source, and then either:
- the choices are recorded in one run and imposed on the other, and everything else must match exactly (*recommended for finding bugs*), or
- only what does not depend on the choice is compared (*for speed comparisons*).

An undeclared choice shows up as an unexplained mismatch, which is what we want.

## Mixing levels inside one model

A **region** is a set of connected parts, cut only at channels. A region can be lifted, and the rest stays as it was. The structure stays the only source; a lift is a setting
on it, or a replacement body attached to it, never a second top.

**Tried,** with the pinned Verilator: three parts in a row, two channels, 2000 items, using a copy of `rv_if` with one more parameter, `LIFT`.

| channel a | channel b | middle part | items on both channels |
|---|---|---|---|
| detailed | detailed | SystemVerilog | reference |
| detailed | lifted | SystemVerilog | same |
| lifted | lifted | SystemVerilog | same |
| detailed | lifted | in C | same |
| lifted | lifted | in C | same |
| detailed | lifted | SystemVerilog, one planted bug | **difference found at the item with the bug** |

- **The level is a parameter inside one interface type,** so each channel is chosen separately. This removes the "all channels or none" limit that `config` has. `config` is
  still the way to replace a *part*.
- **Not tried:** a lift inside an engine of this repo, a C region that blocks on its own or keeps its own time, class-based channels, and synthesis with the parameter present.
- **Known gap in the trial:** its lifted channel holds `BUF` items, while the real one holds up to that many at *each* end. The real `LIFT` must match the full capacity.
- **A lifted channel takes no time.** Time must then come from the parts or from a delay on the channel, or simulated time stops.

**What may carry out a lifted region:**

| | good for | limits |
|---|---|---|
| SystemVerilog, same modules | default; every simulator | speed |
| SystemVerilog classes | choosing the version when the run starts, without a rebuild; meeting testbench code | not synthesizable; Verilator supports only part of the language |
| C | speed, once a region is large | must be generated from the source, or compared with it as an accelerator is |

Crossing between SystemVerilog and C costs time per call, so C pays off for a **large region with few items crossing its edge**. One small part in C inside a detailed
model gains little.

## Structure and intent the source must carry

| what a tool must know | today |
|---|---|
| what is connected, and which end produces | yes: interface type and direction |
| the item, and the capacity | yes; capacity is new in the IR |
| what a part may do next, and why it waits | yes: `get`/`put` in P-form, named actions and guards in G-form |
| which protocol a group of channels forms (AR and R belong together; AXI's rules) | **no:** the hang check has it as a hand-written list for this design |
| the map between levels of a protocol | **no** |
| where a choice is made | **no** |
| which memory a transfer owns | **no:** proposed as claims |
| what an address range is | partly: `mmap/`, not in the IR |

**Intent is written as code that runs, and is checked, not believed.** The address maps already work this way: each comes with assertions that watch the traffic. A declared choice, claim
or protocol should do the same. This makes the framework useful for verification too: the same statements that let a tool lift a design are the ones a testbench wants to check.

## Proposed next steps

None of these disturbs steps 1 to 4, which are running.

1. **Protocol as a unit:** a bundle of channels with its rules and its level map, AXI first. It replaces the hand-written AXI list in `checks/hang`. This is the largest gap.
2. **Choice as a declared construct,** used by the arbiters of step 5.
3. **Recording in the channel, one trace format, one comparison tool** with the three relations. `checks/csw` compares every channel already and is the place to start.
4. **`LIFT` in `rv_if`,** which is in `fw-hdl-spec` now, without `LIFT`.
5. **A check that a G-form module does not depend on timing,** from `rules/stream.py`. Where it fails, the module needs a declared choice or stays unlifted.
