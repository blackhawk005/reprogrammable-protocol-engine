# RTL tests

cocotb tests for the protocol engine, run with Icarus Verilog.

```sh
make            # all RTL tests (about 1 minute)
make GATES=yes  # gate-level smoke subset; needs gate_level_netlist.v from hardening
RAND_SEED=7 RAND_PROGRAMS=100 COCOTB_TEST_FILTER=test_random_programs make   # random soak
```

- `env.py`: the test environment.
  - A host SPI driver bit-bangs `ui_in`.
  - A wire resolver drives `uio_in` from bus models every clock.
  - A lockstep checker runs the Python ISS (`../model/iss.py`) on the same pad values
    and compares PC, X, Y, ISR, OSR, OUT, OE, flags, divider, delay, stall, FIFO
    occupancy and the pads after every clock edge.
- `test.py`: the tests. The protocol checks use the independent bus models in
  `../model/tests/bus.py`, which see only pin values.

The lockstep needs internal signals, so it switches itself off at gate level; the
gate-level run checks pins only. See [../docs/verification.md](../docs/verification.md).

Waveforms: `gtkwave tb.fst tb.gtkw` or `surfer tb.fst`.
