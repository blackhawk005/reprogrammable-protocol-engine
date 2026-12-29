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

## Demo: one chip, three protocols

![Waveforms from one RTL simulation: UART TX sends 'H', SPI sends 0x9F and receives 0xC1, I²C sends START and address 0x50 with an ACK](docs/figures/demo.svg)

In one simulation, a UART terminal, an SPI device and an I²C memory are all wired to
the chip's pins at the same time. The host:

1. loads the UART program and sends `Hello`, which the terminal receives at 115,200 baud;
2. halts the engine, loads the SPI program, and exchanges three bytes at 5 MHz
   (sends `9F 00 00`, reads back `C1 A0 5E`);
3. halts again, loads the I²C program, writes `DE AD` to address `0x10` of the
   memory at `0x50`, then reads it back with a repeated START.

The chip is never reset in between; changing protocol is a host command sequence
(HALT, SOFT_RESET, WRITE_PROG, WRITE_CFG, START). Each step is checked twice: by
protocol models that only see the pins, and by a reference model that is compared
with the RTL at every one of the run's 61,564 clock edges.

The figure is drawn from that run's own pin levels, and every bit label is decoded
from them, not typed in. To run the demo:
`cd test && make TESTCASE=test_demo_one_chip_three_protocols`
(redrawing the figure: [reproduce](docs/reproduce.md#demo-figure)).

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

## How it works

![Block diagram: host MCU, host_if, program memory, configuration, FIFOs, engine, pins and attached devices](docs/figures/architecture.svg)

- **Engine** (`src/engine.v`): one instruction per tick; a 16-bit divider sets the tick
  rate. Eight operations: `jmp`, `wait`, `in`, `out`, `push`/`pull`, `mov`, `set`,
  `sys`. Every instruction can also drive a side-set pin (for example a clock) and add
  0–7 ticks of delay. Each instruction sees its inputs as they were exactly two clocks
  earlier, so programs can be timed to the clock edge. See the [ISA](docs/isa.md).
- **Host interface** (`src/host_if.v`): 11 commands (load, read back, configure,
  start, halt, soft reset, FIFO write/read, status, debug). Every frame returns a
  status byte first. SCLK is sampled in the 60 MHz domain rather than used as a clock,
  so the whole chip has one clock domain. See [interfaces](docs/interfaces.md).
- **Pins:** the program decides which engine pin carries which signal; each pin has
  its own output enable and can be open drain, which is what I²C needs.

| Pin | Use |
|---|---|
| `ui[0]`, `ui[1]`, `ui[2]` | Host SPI: SCLK, MOSI, CS_N (mode 0, up to 5 MHz) |
| `uo[0]` | Host SPI: MISO |
| `uo[1]`–`uo[4]` | Status: RUNNING, FLAG (set by the program), RX_READY, ERROR |
| `uio[0]`–`uio[7]` | Engine pins P0–P7 (bidirectional, per-pin output enable and open drain) |
| `ui[3]`–`ui[7]`, `uo[5]`–`uo[7]` | Unused |

The example programs use P0/P1 for UART, P2–P5 for SPI (SCLK, MOSI, MISO, CS_N) and
P6/P7 for I²C (SCL, SDA), so all three devices can stay connected, as in the demo.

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

## How we know it works

The design is checked by four kinds of evidence, chosen so that no single mistake can
fool all of them.

1. **Two implementations, compared at every clock.** A cycle-accurate Python model
   of the instruction set (the ISS) is the executable specification. Every RTL test
   runs it in lockstep with the RTL and compares the program counter, registers, FIFO
   counts and pin drives after each clock. The first difference names the register and
   the clock: a delay counter made off by one on purpose was reported as `dly (1, 0)`
   at the very first instruction.
2. **Protocol checkers that only see the pins.** A shared misunderstanding would make
   the model and the RTL agree and both be wrong. So separate UART, SPI and I²C models,
   written from the protocol specifications, decode the pin waveforms and check their
   timing (for I²C: SCL low and high times, START/STOP setup and hold, data setup,
   against the UM10204 limits for 100 and 400 kHz).
3. **Proofs that hold forever, not just for N cycles.** Formal induction proves that
   the engine never runs without a loaded program, that program memory is written
   only while the engine is halted, and that each FIFO behaves exactly like a
   reference queue. A bounded check (BMC) only covers the first N cycles after reset.
   Here, 12 cycles are not even enough for the host to send one command byte, so a
   planted bug that accepts WRITE_PROG while the engine runs passes the 12-cycle BMC
   and is caught by induction.
4. **Testing the tests.** 18 bugs were planted on purpose in the model and the RTL;
   every one made at least one check fail. Coverage bins are asserted, so a test
   that stops reaching a branch fails instead of passing quietly.

| Check | Result |
|---|---|
| Reference model (ISS) against the independent UART/SPI/I²C bus models | 65 tests pass |
| RTL against the ISS in lockstep, plus the bus models on the pins | 17 tests pass, no divergence |
| Constrained-random programs, configurations and host traffic | 265 programs, about 2.7 million clocks, no divergence |
| Formal (Yosys + SMT): induction proofs and FIFO-equals-queue | Unbounded proofs pass; covers show the properties are not vacuous |
| Mutation checks: bugs planted on purpose in the ISS and the RTL | 18 of 18 caught |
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
