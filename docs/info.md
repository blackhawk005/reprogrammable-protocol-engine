<!---
This file is used to generate the project datasheet.
-->

## How it works

One small programmable engine speaks UART, SPI or I²C, depending only on the program
a host loads into it. No protocol is built into the hardware.

- **Engine.** 16-bit instructions in a 32-word program memory: jump (with counters
  and pin tests), wait for a pin level, shift bits in and out, push/pull bytes
  through FIFOs, move, set, and a few system operations. Every instruction can also
  drive one "side-set" pin (for example a clock) and add 0–7 ticks of delay. A
  16-bit clock divider sets the tick rate. The full instruction set and its
  cycle-exact timing are in `docs/isa.md`.
- **Pins.** The eight `uio` pins are the engine's pins P0–P7. Each has its own output
  enable, and any of them can be made open-drain (writing 1 releases the wire), which
  is what I²C needs. Inputs pass through a 2-flip-flop synchronizer.
- **Host interface.** A fixed SPI target (mode 0, up to 5 MHz) on `ui[2:0]`/`uo[0]`
  loads the program and configuration, starts and halts the engine, and moves data
  through two 8-byte FIFOs. Every SPI frame returns a status byte first. See
  `docs/interfaces.md`.

Example programs, all in `model/programs/`: UART TX and RX (8N1, 9,600 and
115,200 baud), SPI controller mode 0 (1 and 5 MHz, per byte or with CS held over a
burst), and an I²C controller (100 and 400 kHz, repeated START, clock stretching).

## How to test

1. Hold `rst_n` low for a few cycles, then release it. All `uio` pins are inputs.
2. Over the host SPI (`ui[0]` SCLK, `ui[1]` MOSI, `ui[2]` CS_N, `uo[0]` MISO; mode 0):
   send `0x01 0x00` followed by the program words (high byte first), then `0x02` and
   the 4 configuration bytes. The assembler (`model/asm.py`) prints both.
3. Send `0x03` (START). `uo[1]` (RUNNING) goes high.
4. Send `0x10` followed by data bytes to feed the program; read received bytes with
   `0x20` followed by dummy bytes. `uo[3]` (RX_READY) shows when data is waiting.

Example: load `model/programs/uart_tx.pasm`, start it, send `0x10 0x48 0x69`, and
"Hi" appears on `uio[0]` at 115,200 baud.

Simulation: `cd test && make` runs the cocotb tests. Each test runs the Python
instruction-set simulator in lockstep with the RTL and checks the pins with
independent UART/SPI/I²C models.

## External hardware

Whatever the loaded program talks to, at 3.3 V: for example a USB-serial adapter
(UART), an SPI sensor or flash chip, or an I²C device with pull-up resistors on SCL
and SDA (for example 4.7 kΩ at 100 kHz, 2.2 kΩ at 400 kHz). The host can be the
demo board's RP2040 or any microcontroller with SPI.
