# Does the C of an engine do what its RTL does?

`pform.py` makes C from the P-form engine (zuspec-fe-sv, then zuspec-be-sw `proc/`) and RTL from the same source with
Verilator, gives both the same input, and compares every item of every channel, in order, also inside the engine.

```
python checks/csw/pform.py                        # the read engine: 32 and 64 bits, `u` = unaligned; about 15 s when it must build
python checks/csw/pform.py --mutants              # also 14 planted bugs, each must be caught; 35 s
python checks/csw/pform.py rd-64u --seed 2 --stall 70
```

- The input is random, with the hard places made likely: lengths beside a beat and a burst, transfers that end beside a
  4 KB boundary, an address that wraps, one length that uses the top bit, error responses. The R beats are exactly those
  the descriptors need, so an engine that takes one too few or waits for one too many is seen.
- The RTL's pins stall at random. The C has no time: the comparison says nothing about cycles.
- A length of 0 is not in the input.
- Simulation only: this is a test, not a proof.
- Another engine is one entry in `ENGINES`: its files, its top, its input.
