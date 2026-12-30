# Capability contract — v1

**Status: v1, frozen with the ISA (Dec 12, 2026).** This states what the chip promises, at which rates, and
how each promise is checked. Anything not listed here is not promised. Instruction-level
details are in [isa.md](isa.md); the host command protocol is in [interfaces.md](interfaces.md).

## 1. What the chip is

A single programmable protocol engine. A host loads a small program (up to 32 16-bit
instructions plus a configuration block) over SPI, starts it, and exchanges data
through two FIFOs. The same hardware runs UART, SPI or I²C depending only on the
program loaded.

- **One program at a time.** UART TX and UART RX are separate programs, and
  simultaneous TX/RX (full-duplex UART) is **not** promised. SPI is full-duplex within
  its own program.
- **Controller role only** for SPI and I²C.

## 2. Pin map

| Pin | Direction | Function |
|---|---|---|
| `ui_in[0]` | in | Host SPI SCLK |
| `ui_in[1]` | in | Host SPI MOSI |
| `ui_in[2]` | in | Host SPI CS_N |
| `ui_in[7:3]` | in | Reserved (ignored) |
| `uo_out[0]` | out | Host SPI MISO |
| `uo_out[1]` | out | `RUNNING` |
| `uo_out[2]` | out | `FLAG` (set and cleared by the program) |
| `uo_out[3]` | out | `RX_READY` (RX FIFO not empty; use as a host interrupt) |
| `uo_out[4]` | out | `ERROR` (illegal instruction or RX overflow; sticky until cleared) |
| `uo_out[7:5]` | out | Reserved (driven 0) |
| `uio[7:0]` | in/out | Engine pins P0–P7, each with its own output enable |

The engine owns all eight `uio` pins. Which pin carries which protocol signal is chosen
by the program, not by the hardware.

## 3. Timing summary

| Item | Value |
|---|---|
| System clock | 60 MHz target (16.67 ns); the flow is constrained at 16.6 ns |
| Instruction rate | One instruction per tick; a tick is every `DIV` clocks (`DIV` 1–65535) |
| Input latency | An instruction sees each engine input as it was 2 clock edges before it commits (2-FF synchronizer) |
| Output latency | Pins change at the clock edge that ends the instruction's issue cycle |
| Wait resolution | `WAIT` checks every clock, independent of `DIV` |
| Minimum detectable pulse | 2 clocks (33 ns) for `WAIT` |
| Pad timing | Not characterised for this process. Tiny Tapeout estimates about 10 ns round trip; internal timing closure is not a pad-speed claim |

## 4. Protocol capabilities

"RTL" means verified on the RTL against an independent bus checker; "model" means
verified on the cycle-accurate ISS against an independent checker. Rates are derived
from the 60 MHz clock and must be confirmed by those tests.

| Protocol | Promised level | Framing / features | Demo rates | Limits and error behaviour |
|---|---|---|---|---|
| UART TX | RTL | 8N1, LSB first | 115,200 and 9,600 baud | Rate error from `DIV` rounding: +0.16 % at 115,200, −0.03 % at 9,600 |
| UART RX | RTL | 8N1, mid-bit sampling at 8 ticks/bit | 115,200 and 9,600 baud | Promised: sender rate within ±2.5 % of nominal, back-to-back frames. Measured on the ISS: about −5.5 % to +2.8 %. Bad stop bit sets `FLAG`; a full FIFO drops the byte and sets `RX_OVF` |
| SPI controller | RTL | Mode 0, MSB first, 8-bit bytes; CS_N per byte or held over a multi-byte transfer (`spi_burst`) | 1 MHz and 5 MHz | The target must drive MISO within 2·`DIV` − 2 clocks of SCLK falling (67 ns at 5 MHz, including pads; confirmed on the ISS). 15 MHz (`DIV` = 1) is not offered and fails on the ISS. Modes 1–3 are program changes, not yet written |
| I²C controller | RTL (firmware only: the I²C program passes on the same RTL as UART and SPI, with no RTL change) | 7-bit addressing, write and read, ACK/NACK detection, repeated START, clock stretching; host sends one command byte per bus operation | 99.5 kHz (`DIV` 120) and 392 kHz (`DIV` 30) with an ideal pull-up | Needs external pull-ups. A slow rise lowers the rate (351 kHz at 300 ns rise) but keeps every UM10204 timing limit. No multi-controller arbitration, no 10-bit addressing, no target role |

"Firmware-only" means the I²C program runs on the RTL without any RTL change. It
does: the RTL was written for UART and SPI, and the I²C program passed on it
unchanged, at 100 and 400 kHz with clock stretching ([verification.md](verification.md)).

## 5. Storage and host interface

| Item | Value | Basis |
|---|---|---|
| Program memory | 32 × 16-bit, flip-flops, not reset | Largest program (I²C) uses 29 slots. Synthesised alone (`src/prog_mem.v`, Yosys, typical corner): 513 flops, 1,447 cells, 41,700 µm² = 3.5 % of the 8×4 core |
| TX FIFO (host → engine) | 8 × 8-bit | About 0.5 % of the core (estimate from the program-memory synthesis) |
| RX FIFO (engine → host) | 8 × 8-bit | Same |
| Host interface | SPI target, mode 0 | Fixed hardware; not programmable |
| Host SCLK | Demo at 1 MHz; maximum 5 MHz | Derived in [interfaces.md §5](interfaces.md) from synchronizer and MISO latency |
| Host data rate | About 110 kB/s per direction at 1 MHz host SCLK (8-byte frames) | [interfaces.md §6](interfaces.md) |

**What the host must keep up with:**
- UART RX at 115,200 baud delivers about 11.5 kB/s. The 8-byte RX FIFO gives the host
  about 690 µs of slack before bytes are dropped (and flagged).
- The SPI controller at 5 MHz can move data faster than the host can supply it. The
  engine stalls on `PULL`, which only pauses SCLK, and that is legal because the engine
  is the bus controller.
- UART TX stalls on `PULL`, which only lengthens the idle time between bytes.

## 6. Reset, load, start and halt

| Event | Effect |
|---|---|
| `rst_n` low | Engine halted; `PC`, `X`, `Y`, `ISR`, `OSR` = 0; **all `OE` = 0 (every engine pin released)**; `OUT` = 0; FIFOs empty; status and configuration at defaults; `PROG_VALID` = 0. Program memory is **not** reset |
| Power loss / deselection | All state is lost. The host must assert reset and reload the program |
| Host program or config write | Allowed only while halted. A write while running is ignored and sets `CMD_ERR`. Any program write sets `PROG_VALID` |
| Host START | Starts at `PC = 0` if `PROG_VALID = 1`; otherwise it is ignored and `CMD_ERR` is set. There is no execution from never-loaded memory after reset |
| Host HALT, `halt` instruction, illegal instruction | Execution stops; pins keep their current state; status records the cause and `PC` |
| Host soft RESET | Same as `rst_n`, except program memory and `PROG_VALID` are kept |

The host is responsible for loading a complete program before START. `PROG_VALID` only
rules out running memory that was never written.

## 7. External parts (3.3 V board)

- I²C: pull-up resistors on SCL and SDA to 3.3 V (for example 4.7 kΩ at 100 kHz,
  2.2 kΩ at 400 kHz, depending on bus capacitance). There are no internal pull-ups.
- UART RX: if the line can float while disconnected, add a pull-up so it idles high.
- No level shifting or analog parts are required for 3.3 V peripherals.

## 8. Explicitly not promised

- More than one protocol at the same time, or full-duplex UART.
- SPI or I²C target (peripheral) roles.
- I²C multi-controller arbitration, 10-bit addressing, high-speed modes.
- Edge capture or replay.
- Any pad-level speed beyond what is stated in §3.

## 9. Decisions settled before the ISA freeze

| # | Decision | Value | Evidence |
|---|---|---|---|
| 1 | Program depth | 32 instructions | The largest example, I²C, uses 29 |
| 2 | FIFO depths | 8 bytes each way | interfaces.md §6; storage is cheap (512 bits = 3.5 % of the core) |
| 3 | Host SPI command format and maximum SCLK | 11 commands, 5 MHz | interfaces.md |
| 4 | UART RX tolerance promise | ±2.5 % sender error | ISS sweep passes from −5.5 % to +2.8 % |
| 5 | Program storage | Flip-flops, 41,700 µm² | `src/prog_mem.v` synthesis |
