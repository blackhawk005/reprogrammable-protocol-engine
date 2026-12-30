# Verification

How the design is checked, what each check covers, and what it does not.

## Claims and evidence

Every claim in the [README](../README.md), with the check that backs it and how to rerun
it. Test names are cocotb tests in `test/test.py` unless a path is given; commands are in
[reproduce](reproduce.md).

| Claim | Evidence | Rerun |
|---|---|---|
| No protocol is built into the hardware | `src/` contains no UART, SPI or I²C logic (the only mention is a header comment); each protocol is a file in `model/programs/` | `grep -n -i -E "i2c\|uart\|spi\b\|baud" src/engine.v src/fifo.v src/prog_mem.v src/host_if.v` |
| UART TX at 9,600 and 115,200 baud, 8N1 | `test_uart_tx_9600`, `test_uart_tx_115200`: bit widths measured on the pin by an independent decoder | RTL tests |
| UART RX at both rates, ±2.5 % sender error, framing and overflow flagged | `test_uart_rx_9600`, `test_uart_rx_115200`, `test_uart_rx_tolerance`, `test_uart_rx_framing_and_overflow`; the ISS sweep in `model/tests/test_uart.py` passes from −5.5 % to +2.8 % | RTL and model tests |
| SPI mode 0 at 1 and 5 MHz, CS per byte or held over a burst | `test_spi_mode0_1mhz_and_5mhz`, `test_spi_burst`, against an SPI target model that checks mode-0 edges | RTL tests |
| I²C controller at 100 and 400 kHz with repeated START, ACK/NACK and clock stretching | `test_i2c_write_read_stretch` (RTL); `model/tests/test_i2c.py` (ISS, including address NACK and a slow pull-up); every SCL/SDA phase is checked against the UM10204 limits | RTL and model tests |
| I²C runs with no RTL change | The same `src/` passes the UART, SPI and I²C tests; the RTL has no I²C-specific logic (first row). The order of events (RTL built for UART and SPI, I²C program run afterwards) is recorded in the development log, not in this repository's history: both arrived in one commit | as above |
| One chip switches protocol with no hardware reset | `test_demo_one_chip_three_protocols`: UART, then SPI, then I²C, loaded over the host port, all three devices attached throughout | `make TESTCASE=test_demo_one_chip_three_protocols` |
| The RTL matches the reference model at every clock | Lockstep in `test/env.py`, on in every RTL test; `test_random_programs`: 265 random programs, about 2.7 million clocks, no divergence | RTL tests; `RAND_SEED`, `RAND_PROGRAMS` |
| The host interface matches its specification byte for byte | `test_host_frames_match_model` against `model/host.py`; `test_control_and_errors`, `test_aborted_byte_and_reset_while_running` | RTL tests |
| Host SPI up to 5 MHz | Derivation in [interfaces](interfaces.md) §5; the RTL tests drive the host port at 5 MHz (6 system clocks per half period), and `test_load_readback` and `test_host_frames_match_model` also at 1 MHz | RTL tests |
| Never runs an unloaded program; program memory and configuration change only while halted; FIFOs behave as queues | Unbounded induction in `formal/run.sh`; properties in `src/project.v`, `src/host_if.v`, `src/fifo.v` (`ifdef FORMAL`) | `sh formal/run.sh` |
| The tests catch real bugs | 18 of 18 planted bugs caught ([table below](#mutation-checks)) | By hand: see limitations |
| The routed netlist behaves like the RTL | Gate-level run of every test except the random one, in CI (`gl_test` job) | `make GATES=yes` |
| Closes timing at 60 MHz with no DRC, LVS or antenna errors | Tiny Tapeout `gds` and `precheck` jobs in CI; numbers in [flow notes](flow-notes.md) | CI, or local hardening |

## Layers

| Layer | What it checks | Where | Result |
|---|---|---|---|
| ISS + independent bus models | The ISA timing contract and every protocol program, against UART/SPI/I²C models written from the protocol specifications | `model/tests` (pytest) | 65 tests pass |
| RTL vs ISS lockstep | The RTL and the ISS run on identical pad inputs; architectural state, divider, delay, stall, FIFO occupancy and pads are compared after every clock | `test/env.py`, active in every RTL test | No divergence |
| RTL pins vs independent bus models | UART TX/RX at 9,600 and 115,200 baud; SPI mode 0 at 1 and 5 MHz, per byte and burst; I²C at 100 and 400 kHz with repeated START and clock stretching, including UM10204 timing limits | `test/test.py` | 17 tests pass |
| Demonstration | One chip with a UART terminal, an SPI target and an I²C memory attached: the host loads UART, SPI and I²C programs in turn (`HALT`, `SOFT_RESET`, load, `START`), with no `rst_n` in between; every exchange is checked by the bus models | `test_demo_one_chip_three_protocols` | Pass at RTL and gate level |
| Host interface vs host model | Random host frames on a halted engine: MISO must equal `model/host.py` byte for byte | `test_host_frames_match_model` | Pass |
| Constrained-random | Random 32-word programs and configurations, random input wires, random host traffic (writes, reads, halts, restarts); the lockstep is the checker | `test_random_programs` | 5 seeds, 265 programs, about 2.7 million clock cycles compared, no divergence |
| Formal (Yosys + yosys-smtbmc + z3) | Unbounded induction: the engine never runs without a loaded program; program memory is written only while halted; program/config frames exist only while halted. FIFO = reference queue (count, full/empty, order, data), unbounded. Bounded check from reset (12 cycles: a sanity check only, since one host command byte takes up to 40 cycles to arrive, so the unbounded proofs carry the result); covers rule out vacuous passes | `formal/run.sh` | All pass |
| Mutation checks | Bugs planted on purpose must make tests fail | see below | 18 of 18 caught |
| Gate level | The routed netlist from hardening, functional simulation (no timing), pin-level checks of every test except the random-program test | `make GATES=yes` | 16 tests pass |
| Static timing | Routed design at 16.6 ns (60 MHz) in slow, typical and fast corners | LibreLane (CI GDS flow) | Worst setup +4.10 ns (slow corner), worst hold +0.11 ns (fast corner), no violations |

### Mutation checks

| Planted bug | Caught by |
|---|---|
| ISS: 1-flop synchronizer, no divider restart, open-drain ignoring OUT, WAIT checked only on ticks, `jmp x--` order, FIFO depth 7, `push nb` keeping ISR | `model/tests` (1–28 failing tests each) |
| RTL: side-set losing to the instruction, `IN` shift off by one, `jmp !pin` inverted, `push nb` keeping ISR, no divider restart, FIFO full at 7, 1-flop pin synchronizer, `READ_PROG` byte order swapped | RTL suite (1–4 failing tests each) |
| RTL: `WRITE_PROG` accepted while running; FIFO accepting a push when full | Formal induction |
| RTL: delay counter off by one | Lockstep, at the first instruction |

## Coverage checklist

| Item | Status |
|---|---|
| All 8 opcodes executed | Yes, asserted in the random test (37–41 op/sub-operation/outcome bins per seed) |
| Stalls: `WAIT`, `PULL` on empty, blocking `PUSH` on full | Yes, asserted in the random test, plus directed tests |
| FIFO full and empty, simultaneous push and pop | Yes: overflow tests on RTL, formal cover at the full boundary |
| Divider values | 1, 2, 3, 5, 15, 30, 65, 120, 781, and the extremes in `test_divider_extremes`: 0 gives the same timing as 1, and 65535 gives 65,535 clocks per tick (measured on the pin, with the lockstep on) |
| Branch taken/not taken per condition, PC wrap 31 → 0 | Measured and asserted in the random test: all 16 reachable bins (7 conditions × taken/not taken, unconditional taken, wrap) hit on every seed (default and 1–4). Removing `jmp x!=y` from the generator makes the assertion fail, naming the two missing bins |
| Reset during activity | `rst_n` between random programs; `SOFT_RESET` in the middle of a UART frame |
| Malformed and aborted host commands | Unknown and refused commands, TX overflow, frames ending mid-word, CS_N rising mid-byte |
| Pin direction changes | `set`/`out`/`mov` to OE in random programs; open-drain I²C on RTL |

## Limitations

What the evidence does not show:

- **No silicon.** Every result is from simulation and the physical flow. Nothing here
  has been measured on a chip.
- **Independence has a limit.** The RTL, the reference model, the bus models and the
  tests were all written with the same AI assistant (see the README). The checks are
  independent of each other: the bus models see only pins and were written from the
  protocol specifications, not from the ISA. They are not independent of their common
  author.
- **Mutation checks were applied by hand.** The 18 planted bugs and their results are
  listed above, but no script in this repository replays them.
- **Only what was demonstrated is promised.** Other rates and SPI modes 1–3 should
  work as program changes, but they have not been written or tested.

- **Ideal pads.** Simulation treats pads as zero delay and resolves each wire once per
  clock. Pad timing on this process is not characterised.
- **Metastability is not simulated.** Digital simulation cannot show a synchronizer
  flop going metastable. The design relies on the 2-flop synchronizers; their
  physical reliability is not verified here.
- **Host SPI bit timing** is tested at 1 and 5 MHz with edges aligned to the system
  clock, not with arbitrary phase.
- **The formal proofs are safety properties** about loading and FIFOs. They do not
  prove the engine's instruction behaviour, which the lockstep checks only on the
  programs and inputs that were simulated.
- **Gate level.** The gate-level run is functional (no back-annotated delays) and checks
  pins only; timing is covered by static timing analysis.
- I²C rise time is modelled crudely (a fixed number of clocks). Multi-controller
  arbitration is not supported and not tested.
