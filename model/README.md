# Reference model: ISS and assembler

- `iss.py` — cycle-accurate instruction-set simulator. One `clock()` call is one
  rising edge. It implements [docs/isa.md](../docs/isa.md) §2 line for line and is the
  reference the RTL (`src/engine.v`) is compared against, clock by clock, in every
  cocotb test (`test/env.py`).
- `asm.py` — assembler with labels, directives, range checks and line-numbered errors.
  `python model/asm.py model/programs/uart_tx.pasm` (from the repository root) prints the
  configuration, a listing and the host frames that load and start the program.
- `programs/` — UART TX, UART RX, SPI mode 0 (per byte and burst) and I²C controller programs.
- `host.py` — frame-level model of the host SPI interface ([docs/interfaces.md](../docs/interfaces.md)); `asm.config_bytes()` gives the `WRITE_CFG` block.
- `tests/bus.py` — independent bus models (UART decoder and source, SPI mode-0 target,
  I²C target with clock stretching, UM10204 timing checker). They see only wire
  values, one sample per clock, and do not import the model.

## Running the tests

From the `design/` folder, with Python 3.11+ and pytest:

```
python -m pytest model/tests -q
```

| File | What it checks |
|---|---|
| `test_timing.py` | Encodings, delay/divider timing, 2-edge input latency, divider restart after a stall, loopback latency, open-drain pads, side-set priority, `PUSH` on a full FIFO, halt/illegal, assembler errors |
| `test_uart.py` | TX at 115,200 and 9,600 baud; RX at both rates, framing error, overflow, baud tolerance (±2.5 % promised, measured limits) |
| `test_spi.py` | Mode 0 at 1 and 5 MHz in both directions; multi-byte transfers under one CS_N; MISO latency limit, including `DIV = 1` failing |
| `test_host.py` | Load, readback, start, send through host frames; refused commands and `CMD_ERR`; TX overflow; illegal instruction reporting; soft reset |
| `test_i2c.py` | Write and read with repeated START at 100 and 400 kHz, with and without clock stretching; address NACK; slow pull-up; every UM10204 timing limit |

To check that the tests can fail, seven deliberate bugs were put into the ISS one at a
time: a one-flop synchronizer, no divider restart, open-drain ignoring `OUT`, `WAIT`
checked only on ticks, `jmp x--` testing after the decrement, FIFO depth 7, and
`push nb` keeping `ISR` on a drop. Each one made between 1 and 28 tests fail. Run
mutants with `PYTHONDONTWRITEBYTECODE=1`: a mutant the same size as the original,
written in the same second, can otherwise run from stale bytecode.

## Model assumptions to revisit with the RTL

- The pads are ideal: zero delay, and the testbench resolves each wire once per clock.
- A host write to the TX FIFO is visible to `PULL` at the next edge. `host.py` works
  per frame, with no SPI bit timing; the RTL adds the latency in interfaces.md §5.
- Synchronizer flops reset to 0.

## Program memory synthesis

`src/prog_mem.v` (32 × 16 flip-flops, no reset, one write port, one read port) on its
own, with Yosys and the CMOS5L typical-corner library (1.20 V, 25 °C):

```
yosys -p "read_verilog src/prog_mem.v; synth -top prog_mem -flatten; \
          dfflibmap -liberty $LIB; abc -liberty $LIB; stat -liberty $LIB"
```

513 flops, 1,447 cells, 41,689 µm² (60 % flops), which is 3.5 % of the 8×4 core
(1.208 mm²). The library has no enable flip-flop, so each storage bit also costs a
2-input mux for its write enable (531 `mux2`). This is synthesis area only, before
placement, routing and buffering.
