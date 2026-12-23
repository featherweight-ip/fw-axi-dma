# Prior art: modeling a design at several levels in SystemVerilog

**Question.** Transaction-level models (TLM) in SystemVerilog are mostly known from testbenches, where they predict what the design should do. Is it new to
use them as *versions of the design's own parts*, in one assembly with RTL? And is a toolchain that evaluates one such description in many ways new?

**Answer.** Neither idea is new alone. The first was shown in SystemVerilog in 2008. The second exists in several research systems, each with
its own language. I found nothing that does both in ordinary SystemVerilog. This was one session of searching, not a survey, so treat that last point as
"not found", not "does not exist".

*Marks: **[read]** passages read in the paper itself, not always the whole paper. **[abstract]** only its abstract. **[search]** only a search summary.*

## Where the model sits

| | testbench use (UVM) | this project |
|---|---|---|
| The model is | a predictor beside the design | a version of a part, inside the design |
| It connects by | class objects, bound while running | module ports, bound at elaboration |
| Its output goes to | a scoreboard | the next block |
| It is replaced by | nothing: it stays in the testbench | a more detailed version of the same part |

The 2008 paper below gives the technical reason for the second column: RTL is always connected through the module hierarchy, so a model that
RTL will replace must be connected there too.

## The closest work on the framework

**Bromley, "Seamless Refinement from Transaction Level to RTL Using SystemVerilog Interfaces", SNUG Europe 2008** ([PDF][doulos]) **[read]**. This is our framework idea,
18 years earlier. A CPU, a DMA, a bus fabric and memories are written as transaction-level modules that call tasks through interfaces. Then parts
become RTL one at a time, with the rest unchanged.

| configuration | modeled instructions per second |
|---|---|
| all transaction level | 1,155,000 |
| RAM as RTL | 650,000 |
| RAM and ROM as RTL | 194,000 |
| all RTL | 12,800 |

- **What differs.** Its abstract models are thrown away when RTL is written by hand; ours in P-form and G-form also synthesize. It swaps parts by editing the
  top; it does not mention `config`. Its stated aim is still verification: checking RTL inside a model of its system.
- **What to learn.** *A little RTL dominates the time:* two memories as RTL cost a factor of 6. So a mixed assembly will be about as slow as its RTL parts.
- *It met our port problem too.* It recommends plain `interface` ports, with a small adapter module where tools do not support them.
- Its text says TLM was "about a factor of 30" faster; its own table gives 90. I could not tell why.

Others:

- **"SystemVerilog for Design" (Sutherland, Davidmann, Flake)** has a chapter on transaction-level models, including joining them to RTL ([contents][svfd]) **[search]**.
- **SpecC (Gajski and others, about 2003)** refined abstract channels step by step into buses, with generated adapters ([DAC 2003][specc]) **[search]**. The oldest clear form of
  "replace the channel".
- **`config`** has long been used to swap RTL and gate-level versions ([slides][configs]) **[search]**. I found no published use for swapping abstraction levels as a method,
  though a presentation from Renesas swaps digital and analog views **[search]**.
- **Interface tasks in synthesis** are unevenly supported. AMD's Vivado guide lists exported tasks as unsupported ([UG901][vivado]) **[search]**. Our front end turns the calls into
  ports before synthesis, which avoids this.

## The closest work on the toolchain

| system | language | one source gives | reported speed against RTL simulation |
|---|---|---|---|
| **PyMTL** (2014, [paper][pymtl]) **[read]**, **PyMTL3** (2020, [paper][pymtl3]) **[read]** | Python | functional, cycle and RTL versions of a part, mixed in one simulation; Verilog from the RTL version | compared with C++, not with our baseline |
| **MatchLib / Connections**, NVIDIA (2018, [paper][matchlib]) **[read]** | SystemC | a fast model and, by high-level synthesis, RTL | 20-30 times, under 3% cycle error |
| **Koika / Cuttlesim** (2021, [paper][cuttle]) **[read]** | own, rule-based | circuits, and C++ that runs rules directly | 2-3 times Verilator, cycle-exact |
| **Assassyn** (2025, [paper][assassyn]) **[abstract]** | Python | a cycle-accurate simulator and RTL | 1.4-6 times, cycle-exact |
| **TPCS** (Oct 2026 preprint, [paper][tpcs]) **[abstract]** | C++ | a cycle-accurate simulator and RTL | 3.4-7.2 times single-thread Verilator on accelerators |
| **Bluespec** ([article][bsv]) **[search]** | own, close to SystemVerilog | models and hardware from guarded actions | - |
| **Bombieri, Fummi and others** ([paper][bombieri]) **[search]** | existing RTL | a transaction-level model derived automatically, equivalent by construction | 10-1000 times in one of their flows |

**PyMTL is the nearest in spirit:** parts at several levels, mixed freely, with generated adapters between levels. Its authors wrote that SystemC began with much
the same goal, that most of that effort "did not see wide adoption", and that it is mainly used for virtual prototypes and high-level synthesis. That is a warning about the goal, not
only about C++.

**Cuttlesim is the nearest to our G-form path.** It gets its speed from what guarded actions say and RTL does not: a rule that cannot fire is left at once. We add sleeping
until a channel changes, and batching.

## Are our speed goals realistic?

| our level | our goal or estimate | reported by others |
|---|---|---|
| cycle | about 5 times | 2-3, 1.4-6 and 3.4-7.2 times |
| burst | 20 to 50 times | 20-30 times (MatchLib) |
| transfer | far more, on large blocks | 1,200 times for a memory controller, with up to 7.7% average time error ([DATE 2012][date12]) **[read]** |

The goals are within what others report, though at the upper end for the cycle level. Designs and baselines differ, so this is a plausibility check only.

## Claimed memory

- **SystemC's direct memory interface** gives a model a pointer straight into a target's memory, for speed ([manual][tlm2]) **[search]**. It lets a model skip the bus as our
  accelerators would. I found no ownership check in it.
- **Drivers** have this problem for real. DMARacer finds races between Linux drivers and devices on DMA buffers ([CCS 2025][dmaracer]), and SADA finds unsafe DMA accesses by
  static analysis **[search]**. Both look from the software side.
- I found no hardware modeling framework where a DMA's claim on memory, shared or exclusive, is part of the model and checked on every access. Of our ideas,
  this has the least prior art found.

## What we can fairly say

| claim | verdict |
|---|---|
| "TLM in SystemVerilog as part of the design is new" | **No.** Bromley 2008 |
| "One source for a fast model and for hardware is new" | **No.** Bluespec, MatchLib, Koika, Assassyn, TPCS |
| "Mixing levels in one hierarchy is new" | **No.** PyMTL, SystemC, SpecC |
| "In ordinary SystemVerilog that runs in a normal simulator, with parts from behavioral to hand-coded RTL, where the abstract parts also synthesize" | **Not found elsewhere.** Bluespec and the others need their own language or library |
| "The same source also gives hang checks, an address map and a C model" | **Not found as one toolchain;** the individual analyses exist |
| "Memory claims as part of the hardware model" | **Not found** |

**So the value is less a new idea than a lower price for a known one:** no new language, any part replaceable by plain RTL, and no second model to keep in step. That is also what the
earlier attempts say went wrong: separate languages, and models that drift from the hardware.

## What to take over

1. **Expect mixed assemblies to run at the speed of their RTL parts.** Report time per part, so that this is visible.
2. **Measure cycle error at every level,** as MatchLib does, and publish it beside the speed.
3. **Generate the adapters between levels,** as PyMTL3 does, once we have written the first by hand.
4. **Compare with Cuttlesim's method** at the step 4 review: leaving a blocked action early is the part we share, so gains beyond 2-3 times must come from sleeping and batching.

## Not covered

Commercial tools beyond what is public, patents (several turned up on generating models from RTL; none read), Bluespec's own practice in depth, FPGA-based simulators, and most papers behind
paywalls. I could not download the full Assassyn paper.

[doulos]: https://www.doulos.com/media/1302/doulos_snug08_paper.pdf
[svfd]: https://www.globalspec.com/reference/79160/203279/chapter-12-behavioral-and-transaction-level-modeling
[specc]: https://www.cecs.uci.edu/~cad/publications/SpecC/2003/dac03.sccr.pdf
[configs]: https://accellera.org/images/eda/sv-ec/att-2447/ADV01_Configs_51_55.pdf
[vivado]: https://docs.amd.com/r/en-US/ug901-vivado-synthesis/SystemVerilog-Constructs
[pymtl]: https://www.csl.cornell.edu/~cbatten/pdfs/lockhart-pymtl-micro2014.pdf
[pymtl3]: https://www.csl.cornell.edu/~cbatten/pdfs/jiang-pymtl3-ieeemicro2020.pdf
[matchlib]: https://research.nvidia.com/sites/default/files/pubs/2018-06_A-Modular-Digital/dac2018.submitted.pdf
[cuttle]: https://people.csail.mit.edu/bthom/asplos21-1.pdf
[assassyn]: https://users.cs.duke.edu/~lkw34/papers/weng-assassyn-isca2025.pdf
[tpcs]: https://arxiv.org/pdf/2610.13067
[bsv]: https://queue.acm.org/detail.cfm?id=2020861
[bombieri]: https://iris.univr.it/handle/11562/345644
[date12]: https://past.date-conference.com/date15/files/proceedings/2012/pdffiles/09.6_1.pdf
[tlm2]: https://www.cl.cam.ac.uk/research/srg/han/ACS-P35/documents/TLM_2_0_user_manual.pdf
[dmaracer]: https://download.vusec.net/papers/dmaracer_ccs25.pdf
