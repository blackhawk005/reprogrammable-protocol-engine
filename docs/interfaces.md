# Host interface — v1

**Status: frozen with ISA v1.** How a host (microcontroller, the Tiny Tapeout demo
board's RP2040, or a test bench) loads, starts, feeds and reads the engine. Pin numbers
are in [capabilities.md §2](capabilities.md); the instruction set is in [isa.md](isa.md).

## 1. Physical layer

| Item | Value |
|---|---|
| Role | SPI target, fixed hardware (not programmable) |
| Mode | Mode 0 (CPOL = 0, CPHA = 0), MSB first, 8-bit bytes |
| Pins | SCLK `ui_in[0]`, MOSI `ui_in[1]`, CS_N `ui_in[2]`, MISO `uo_out[0]` |
| Host SCLK | Demo at 1 MHz; maximum 5 MHz (derivation in §5) |
| MISO when CS_N is high | Driven 0 (`uo_out` has no output enable) |

**Clocking.** SCLK is not used as a clock. SCLK, MOSI and CS_N each pass through a
2-flip-flop synchronizer into the 60 MHz system clock domain, and the interface detects
SCLK edges there. So every register the host writes lives in the system clock domain,
and there is no multi-bit clock-domain crossing: each bit crosses alone, on a single
wire, and is used only after a synchronized SCLK edge says it is stable.

## 2. Frames

A frame is everything between CS_N falling and CS_N rising. The first byte is a
command; argument or data bytes follow. Raising CS_N ends the frame. A partial byte
(fewer than 8 SCLK rising edges) is discarded.

During the command byte, MISO always returns **STATUS** (§3), latched when CS_N falls.
So the host gets the status for free at the start of every frame.

| Cmd | Name | Host sends after the command | MISO after the command | Allowed while running |
|---|---|---|---|---|
| `0x00` | `STATUS` | 1 dummy byte | `FIFO` byte (§3) | yes |
| `0x01` | `WRITE_PROG` | `addr`, then `hi, lo` pairs (auto-increment, wraps at 32) | 0 | no |
| `0x02` | `WRITE_CFG` | 4 bytes, see §4 | 0 | no |
| `0x03` | `START` | — | — | no (ignored, `CMD_ERR`) |
| `0x04` | `HALT` | — | — | yes |
| `0x05` | `SOFT_RESET` | — | — | yes |
| `0x06` | `CLEAR_ERR` | — | — | yes |
| `0x07` | `READ_PROG` | `addr`, then dummy bytes | `hi, lo, hi, lo, …` (auto-increment; a frame may end mid-word) | no (returns 0, `CMD_ERR`) |
| `0x08` | `READ_DEBUG` | 8 dummy bytes | `cause, PC, X, Y, ISR, OSR, OUT, OE` | yes (values may be mid-update) |
| `0x10` | `TX_WRITE` | data bytes | 0 | yes |
| `0x20` | `RX_READ` | dummy bytes | RX FIFO bytes; `0x00` once empty | yes |
| other | — | — | 0 | sets `CMD_ERR` |

- A command that is not allowed while running is ignored, and `CMD_ERR` is set.
- `TX_WRITE` into a full TX FIFO drops that byte and sets `CMD_ERR`. The host should
  check the `FIFO` byte first.
- `RX_READ` past the last byte returns `0x00` and does not set an error. The host
  should read only as many bytes as the `FIFO` byte reports.
- `SOFT_RESET` does what `rst_n` does (capabilities.md §6), except that program memory,
  `PROG_VALID` and configuration are kept.

## 3. Status bytes

**STATUS** (MISO during every command byte):

| Bit | Name | Meaning |
|---|---|---|
| 7 | `RUNNING` | Engine is executing |
| 6 | `PROG_VALID` | At least one program word written since reset |
| 5 | `FLAG` | Program-controlled flag (also on `uo_out[2]`) |
| 4 | `RX_OVF` | Sticky: `push nb` found the RX FIFO full and dropped a byte |
| 3 | `CMD_ERR` | Sticky: refused or unknown command, or `TX_WRITE` overflow |
| 2 | `ILLEGAL` | Sticky: halted on an illegal instruction (`READ_DEBUG` gives the `PC`) |
| 1 | `HALTED_BY_PROG` | Last halt came from a `halt` instruction |
| 0 | `RX_READY` | RX FIFO not empty (also on `uo_out[3]`) |

The sticky bits are cleared by `CLEAR_ERR`, `SOFT_RESET` or `rst_n`. `uo_out[4]`
(`ERROR`) is `RX_OVF | CMD_ERR | ILLEGAL`.

**FIFO** (returned by `STATUS`): `[7:4]` free TX FIFO entries (0–8), `[3:0]` RX FIFO
entries (0–8).

**cause** (first `READ_DEBUG` byte): `0` reset, `1` host `HALT`, `2` `halt`
instruction, `3` illegal instruction, `4` running.

## 4. Configuration block (`WRITE_CFG`)

| Byte | Bits | Field |
|---|---|---|
| 0 | `[7:0]` | `DIV[15:8]` |
| 1 | `[7:0]` | `DIV[7:0]` (`DIV = 0` is treated as 1) |
| 2 | `[7:5]` `SIDE_PIN`, `[4:2]` `JMP_PIN`, `[1]` `IN_RIGHT`, `[0]` `OUT_RIGHT` | |
| 3 | `[7:0]` | `OD_MASK` |

The assembler emits these 4 bytes from the program's directives.

## 5. Timing the host must meet

All figures assume the 60 MHz system clock (T = 16.7 ns).

- **SCLK high and low times:** each at least 4 T (67 ns). The interface needs 2 T to
  synchronize and 1 T to detect an edge, plus a cycle of margin for the
  synchronizer's uncertainty.
- **MISO:** the interface updates MISO within 4 T of the SCLK falling edge (2 T
  synchronizer, 1 T edge detect, 1 T output register), plus pad delays (about 10 ns,
  not characterised). The host samples MISO at the next rising edge, half a period
  later. At 5 MHz the half period is 100 ns ≈ 6 T, so the margin is about 2 T minus
  pad delays. **5 MHz is the supported maximum.** Faster SCLK is not supported.
- **CS_N:** at least 4 T between CS_N falling and the first SCLK rising edge, and
  between the last SCLK falling edge and CS_N rising. Hold CS_N high for at least
  4 T between frames.
- **Effect time:** a command takes effect within 2 T of its last bit's synchronized
  rising edge. `START` therefore begins execution within about 5 T (83 ns) of the
  host's last SCLK rising edge.

## 6. Bandwidth and FIFO sizing

Both FIFOs are **8 × 8 bits**. Flip-flop storage costs about 4 % of the core per
512 bits (program memory synthesis: 41,700 µm² for 513 flops and muxes), so two
64-bit FIFOs cost about 1 % together. Depth 8 doubles the host's slack compared with 4.

At 1 MHz SCLK, one `TX_WRITE` frame carrying 8 bytes takes 72 bits = 72 µs, so
sustained transfer is about 110 kB/s per direction, before status polls.

| Program | Engine data rate | Host must service the FIFO within |
|---|---|---|
| UART RX, 115,200 baud | 11.5 kB/s | 8 bytes × 86.8 µs ≈ **690 µs** (`RX_READY` can interrupt) |
| UART TX, 115,200 baud | 11.5 kB/s | No deadline: an empty FIFO only lengthens the idle time |
| SPI controller, 5 MHz | up to 625 kB/s burst | No deadline: the engine stalls on `PULL`/`PUSH` and SCLK pauses; sustained rate is host-limited |
| I²C controller, 400 kHz | about 45 kB/s | No deadline: SCL is held low while the engine waits (the controller may stretch its own clock) |

Only receive-only programs that use `push nb` (UART RX) can lose data, and they report
it in `RX_OVF`.

## 7. Loading and running a program

```
rst_n low, then high            ; or SOFT_RESET if the engine was in use
WRITE_PROG 0x00, w0hi, w0lo, w1hi, w1lo, ...
WRITE_CFG  DIVhi, DIVlo, pins, OD_MASK
READ_PROG  0x00, ...            ; optional: verify the load
START
TX_WRITE / RX_READ / STATUS     ; exchange data
HALT                            ; before loading another program
```

Reloading after power loss or deselection is the same sequence: nothing survives.
