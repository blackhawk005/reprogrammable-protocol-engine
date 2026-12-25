![gds](../../workflows/gds/badge.svg) ![docs](../../workflows/docs/badge.svg) ![test](../../workflows/test/badge.svg)

# Reprogrammable Protocol Engine

One small programmable engine that speaks UART, SPI or I²C, depending only on the
program a host loads into it. No protocol is built into the hardware. Built for
Tiny Tapeout on the IHP SG13CMOS5L process, 8×4 tiles, 60 MHz.

A host (any microcontroller with SPI) loads up to 32 16-bit instructions over a fixed
SPI port, starts the engine, and exchanges data through two 8-byte FIFOs. The engine
drives eight general-purpose pins with per-pin output enable and optional open drain.
To change protocol, the host halts the engine and loads another program. No hardware
reset is needed.

## What it can do

| Protocol | Example program | Rates demonstrated | Verified on |
|---|---|---|---|
| UART TX | `model/programs/uart_tx.pasm` (9 instructions) | 9,600 and 115,200 baud, 8N1 | RTL |
| UART RX | `uart_rx.pasm` (10) | 9,600 and 115,200 baud; sender error ±2.5 %; framing and overflow flagged | RTL |
| SPI controller | `spi_mode0.pasm` (13), `spi_burst.pasm` (16) | Mode 0 at 1 and 5 MHz; CS per byte or held over a burst | RTL |
| I²C controller | `i2c_ctrl.pasm` (29) | 100 and 400 kHz; repeated START, ACK/NACK, clock stretching | RTL, with no RTL change |

The RTL was designed against UART and SPI. The I²C program was then run on the same
RTL with no hardware change and passed. That is the main evidence that the engine is
flexible rather than three hard-wired protocols.

**Not supported:** more than one protocol at a time (including full-duplex UART), SPI
or I²C target roles, SPI modes 1–3 (they need new programs, not new hardware), I²C
arbitration and 10-bit addressing. Pad timing on this process is not characterised.
The full list of promises and limits is in the
[capability contract](docs/capabilities.md).

## Architecture

```text
 host MCU                     tt_um_sds_protocol_engine
 ─────────                ┌──────────────────────────────────────────────┐
 SCLK  ── ui[0] ─────────►│ host_if   (SPI target, mode 0,               │
 MOSI  ── ui[1] ─────────►│            oversampled at 60 MHz)            │
 CS_N  ── ui[2] ─────────►│   │ load/readback   │ TX FIFO 8  ▲ RX FIFO 8 │
 MISO  ◄─ uo[0] ──────────│   ▼                 ▼            │           │
                          │ prog_mem 32×16 ──► engine (PC, X, Y, ISR,    │
 RUNNING, FLAG,           │                     OSR, divider, delay)     │
 RX_READY, ERROR ◄ uo[4:1]│                       │ out/oe     ▲ 2-FF sync│
                          └───────────────────────┼────────────┼─────────┘
                                                  ▼            │
                                         uio[7:0] = engine pins P0–P7
                                         (UART, SPI, I²C devices)
```

- **Engine** (`src/engine.v`): one instruction per tick; a 16-bit divider sets the tick
  rate. Eight operations: `jmp`, `wait`, `in`, `out`, `push`/`pull`, `mov`, `set`,
  `sys`. Every instruction can also drive a side-set pin (for example a clock) and add
  0–7 ticks of delay. Each instruction sees its inputs as they were exactly two clocks
  earlier, so programs can be timed to the clock edge. See the [ISA](docs/isa.md).
- **Host interface** (`src/host_if.v`): 11 commands (load, read back, configure,
  start, halt, soft reset, FIFO write/read, status, debug). Every frame returns a
  status byte first. See [interfaces](docs/interfaces.md).
- **Pins:** `uio[7:0]` are the engine's pins P0–P7. The program chooses which pin is
  which signal. `ui[2:0]`/`uo[0]` carry the host SPI; `uo[4:1]` are status outputs.

## Using it

1. Write or pick a program and assemble it:
   `python model/asm.py model/programs/uart_tx.pasm` prints a listing and the exact host
   frames to send (`WRITE_PROG`, `WRITE_CFG`, `START`).
2. Reset the chip (`rst_n` low, then high).
3. Over the host SPI: `0x01 0x00` + program words (high byte first), then `0x02` + the
   configuration bytes, then `0x03` (START).
4. Write data with `0x10` + bytes; read received data with `0x20` + dummy bytes.
   `uo[3]` (RX_READY) shows when data is waiting.

Example: with `uart_tx.pasm` loaded and started, sending `0x10 0x48 0x69` puts "Hi"
on `uio[0]` at 115,200 baud. The datasheet page is [docs/info.md](docs/info.md).

## Verification

| Check | Result |
|---|---|
| Reference model (cycle-accurate Python ISS) against independent UART/SPI/I²C bus models | 65 tests pass |
| RTL against the ISS, compared after every clock (lockstep), plus independent bus models on the pins | 17 tests pass, no divergence |
| Constrained-random programs, configurations and host traffic | 265 programs, about 2.7 million clocks, no divergence |
| Formal (Yosys + SMT): no run without a loaded program, no program writes while running, FIFOs equal a reference queue | Unbounded proofs pass; covers show the properties are not vacuous |
| Mutation checks: bugs planted on purpose in the ISS and the RTL | All caught |
| Gate-level simulation of the routed netlist | 16 tests pass |

Details, coverage and limitations: [verification](docs/verification.md).

## Physical results

Tiny Tapeout GDS flow in CI (the build that would be submitted), 8×4 tiles,
constrained at 16.6 ns (60 MHz):

| Metric | Value |
|---|---|
| Standard cells / flip-flops | 7,435 / 857 |
| Utilization | 9.8 % of the core |
| Worst setup slack | +4.10 ns (slow corner, 1.08 V, 125 °C) |
| Worst hold slack | +0.11 ns (fast corner, 1.32 V, −40 °C) |
| Setup, hold, slew, capacitance violations | 0, 0, 0, 0 |
| DRC, LVS, antenna | 0, 0, 0 |

These are post-route flow results, not silicon measurements. More in the
[flow notes](docs/flow-notes.md).

## Reproducing

Model tests take seconds, RTL tests a minute and hardening about half an hour, all
with open-source tools: [docs/reproduce.md](docs/reproduce.md).

## Repository map

| Path | Contents |
|---|---|
| `src/` | RTL: `project.v` (top), `host_if.v`, `engine.v`, `fifo.v`, `prog_mem.v` |
| `model/` | ISS, assembler, host model, example programs, model tests |
| `test/` | cocotb RTL and gate-level tests |
| `formal/` | Formal checks |
| `docs/` | ISA, interfaces, capability contract, verification, flow notes, reproduction |

## Development and AI use

This project was developed with an AI coding assistant, Claude (Anthropic), used
through Claude Code.

- **Who did what.** The author chose the architecture and scope: one programmable
  engine, the host interface, which protocols and rates to support, and when to
  freeze the ISA. The author also decided to keep the full scope (UART and SPI on the
  RTL at both demo rates, plus the I²C-on-RTL stretch) rather than cut features. The
  assistant wrote the code and documentation in this repository (RTL, the Python
  ISS, assembler and host model, bus models, cocotb and formal tests, and these
  documents), proposed details for the author to accept or change, and ran the
  tools. The author reviewed all code and documents.
- **How the results are checked.** No result depends on trusting the assistant's
  code. Every claim is backed by a check that can be rerun ([reproduce](docs/reproduce.md)):
  the RTL is compared clock by clock with a separately written reference model; the
  protocol checkers were written from the UART, SPI and I²C specifications and look
  only at pin values; bugs planted on purpose were all caught; and the physical
  results come from the standard Tiny Tapeout flow. All of this code was also written
  with the assistant, so the checks are independent of each other, not of the
  assistant.
- **Mistakes the checks caught.** Examples: the UART receiver read the
  synchronizer's reset value as a start bit (caught by the model tests); several
  testbench bugs (a stale coroutine, a misaligned SPI target, stale Python bytecode
  that made one mutation run report wrong results); one wrong claim about Python
  operator precedence, corrected.
- **Not done.** No separate AI debugging agent was built, and no measurement of AI
  effectiveness was made. This section describes how the assistant was used, not how
  well it worked.

## License

Apache License 2.0 (see [LICENSE](LICENSE)). The project structure, CI workflows and
`test/tb.v` come from the Tiny Tapeout
[ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template),
also Apache 2.0. The ISA's general style (instructions with side-set and delay
fields) is inspired by the Raspberry Pi RP2040 PIO. The encoding, timing rules and
implementation are this project's own.
