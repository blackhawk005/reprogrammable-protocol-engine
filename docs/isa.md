# Protocol engine ISA — v1 (frozen)

**Status: frozen on Dec 12, 2026.** Every rule below is implemented in the
cycle-accurate instruction-set simulator (ISS) in [`model/`](../model/README.md), and
UART TX/RX, SPI and I²C programs pass on it against independent bus models. The
program memory (32 × 16) has been synthesised: 3.5 % of the 8×4 core. Any change from
now on must update the ISS, the assembler, the tests and this document together, and
is recorded in the change list at the end.

## 1. Programmer's model

One engine runs one program at a time.

| State | Width | Reset value | Notes |
|---|---|---|---|
| `PC` | 5 | 0 | Program counter; increments modulo 32 |
| `X`, `Y` | 8 each | 0 | Scratch registers and loop counters |
| `OSR` | 8 | 0 | Output shift register, filled by `PULL` from the TX FIFO (8 entries) |
| `ISR` | 8 | 0 | Input shift register, emptied by `PUSH` into the RX FIFO (8 entries) |
| `OUT[7:0]` | 8 | 0 | Output value register for engine pins P0–P7 |
| `OE[7:0]` | 8 | 0 | Output enable register (1 = pin participates in driving) |
| `FLAG` | 1 | 0 | General-purpose host-visible status bit |
| Program memory | 32 × 16 | **not reset** | Contents undefined after power-up; the host must load it |

The engine pins **P0–P7 are the Tiny Tapeout `uio[7:0]` pins**, because those are the
only top-level pins with an output enable.

### Configuration (part of the program image)

The host writes these while the engine is halted, with `WRITE_CFG` ([interfaces.md §4](interfaces.md)). The assembler emits them from
directives, so a protocol program and its configuration travel together.

| Field | Width | Directive | Meaning |
|---|---|---|---|
| `DIV` | 16 | `.div N` | Clock divider: one *tick* every `N` clocks. `0` is treated as `1`. |
| `SIDE_PIN` | 3 | `.side Pn` | Pin controlled by the side-set field |
| `JMP_PIN` | 3 | `.jmppin Pn` | Pin tested by `JMP PIN` / `JMP !PIN` |
| `OD_MASK` | 8 | `.od Pn, …` | Pins that behave as open-drain (see §3) |
| `IN_RIGHT` | 1 | `.shift_in right\|left` | `IN` shift direction (right = LSB-first protocols) |
| `OUT_RIGHT` | 1 | `.shift_out right\|left` | `OUT` shift direction |

## 2. Timing contract

These rules are the reason the ISA exists. The ISS and the RTL must agree with them
cycle for cycle.

1. **Clock and ticks.** Everything runs on the one system clock (target 60 MHz). A
   *tick* is a clock-enable pulse every `DIV` clocks. There are no divided clocks.
2. **Issue.** A non-stalled instruction executes in a single clock cycle, called its
   *issue cycle*, which is always a tick.
3. **Commit.** All effects of an instruction (registers, `OUT`, `OE`, side-set) are
   written at the clock edge that ends its issue cycle. The pad drive changes right
   after that edge.
4. **Delay.** An instruction with delay `d` (0–7) occupies `1 + d` ticks: the next
   instruction issues `(1 + d) × DIV` clocks after this one completes.
5. **Stalls.** `WAIT`, `PULL` on an empty FIFO and blocking `PUSH` on a full FIFO
   **re-check their condition every clock, not every tick.** Side-set is applied on the
   first attempt and held. When the condition becomes true in cycle `c`, the instruction
   completes in `c` and **the divider restarts**, so the following instructions are
   timed from `c`. This makes edge detection accurate to one clock regardless of `DIV`.
6. **Input sampling.** Every engine input goes through a 2-flip-flop synchronizer. An
   instruction that commits at clock edge `E` sees **the pad value captured at edge
   `E − 2`**. This applies to `IN`, `MOV … PINS`, `WAIT` and `JMP PIN`. The
   synchronizer flops reset to 0, so for the first two cycles after START every input
   reads 0 whatever the pad is. Programs that look for a low level (a UART start bit)
   must first wait for the idle level.
7. **Loopback latency.** A pin driven at commit edge `E` can be seen by an instruction
   committing at `E + 3` at the earliest, assuming the pad round-trip is under one
   clock (not characterised on this process).
8. **Minimum pulse.** A `WAIT` is guaranteed to see an input pulse that lasts at least
   2 clocks. `IN` and `JMP PIN` only look on their issue cycles, so they can miss
   anything shorter than the gap between those cycles.

### Execution pseudocode (normative for the ISS)

Runs once per clock edge while running; all assignments commit together, as in an
`always_ff` block.

```python
tick = (divcnt == 0)
if dly > 0:                                  # still in the delay of the last instruction
    if tick: dly -= 1
    divcnt = DIV - 1 if tick else divcnt - 1
elif tick or stalled:                        # attempt the instruction at PC
    apply_side_set(mem[pc])                  # every attempt; idempotent
    ok = execute(mem[pc])                    # False = stall condition not met
    if ok:
        pc, dly, stalled = next_pc, delay_field, False
        divcnt = DIV - 1                     # restart the divider on completion
    else:
        stalled = True
        divcnt = DIV - 1 if tick else divcnt - 1
else:
    divcnt -= 1
```

On a host START command: `divcnt = 0`, `dly = 0`, `stalled = False`, `PC = 0`, so the
first instruction issues on the first running cycle.

## 3. Pins: push-pull and open-drain

The register state is the same for every pin. `OD_MASK` only changes how the pad is
driven:

| `OD_MASK[i]` | `uio_oe[i]` | `uio_out[i]` | Use |
|---|---|---|---|
| 0 (push-pull) | `OE[i]` | `OUT[i]` | UART, SPI |
| 1 (open-drain) | `OE[i] & ~OUT[i]` | `0` | I²C: writing 1 releases the wire, writing 0 pulls it low |

So on an open-drain pin **every instruction that writes the pin value also decides the
output enable**, and `SET OE` / `OUT OE` / `MOV OE` set it directly on any pin. After
reset all `OE` bits are 0, so every engine pin is an input until the program enables it.

If side-set and the instruction itself write the same pin in the same cycle, side-set
wins.

## 4. Instruction format

```
 15  13 12 11 10   8 7            0
+------+-----+------+--------------+
|  op  | side| delay|   operand    |
+------+-----+------+--------------+
```

- `side`: `0x` = no side-set, `10` = `SIDE_PIN ← 0`, `11` = `SIDE_PIN ← 1`.
- `delay`: extra ticks after the instruction completes (0–7).
- Bits marked "reserved" must be zero. The assembler enforces this; the hardware
  ignores them.

| op | Mnemonic | Operand `[7:0]` |
|---|---|---|
| `000` | `JMP cond, addr` | `[7:5]` cond, `[4:0]` addr |
| `001` | `WAIT pol, Pn` | `[7]` pol, `[6:3]` reserved, `[2:0]` pin |
| `010` | `IN src, Pn, count` | `[7:6]` src, `[5:3]` pin base, `[2:0]` count (0 = 8) |
| `011` | `OUT dst, Pn, count` | `[7:6]` dst, `[5:3]` pin base, `[2:0]` count (0 = 8) |
| `100` | `PUSH [nb]` / `PULL` | `[7]` 0 = PUSH, 1 = PULL; `[6]` block (PUSH only); `[5:0]` reserved |
| `101` | `MOV dst, op src` | `[7:5]` dst, `[4:3]` op, `[2:0]` src |
| `110` | `SET dst, data` | `[7:6]` dst, `[5:0]` data |
| `111` | `SYS sub` | `[7:0]` sub-operation |

### JMP

Jumps to `addr` if the condition holds; otherwise continues at `PC + 1`.

| cond | Syntax | Jumps when | Side effect |
|---|---|---|---|
| `000` | `jmp addr` | always | |
| `001` | `jmp !x` | `X == 0` | |
| `010` | `jmp x--` | `X != 0` (before decrement) | `X ← X − 1` always (0 wraps to 255) |
| `011` | `jmp !y` | `Y == 0` | |
| `100` | `jmp y--` | `Y != 0` (before decrement) | `Y ← Y − 1` always |
| `101` | `jmp x!=y` | `X != Y` | |
| `110` | `jmp pin` | `JMP_PIN` input is 1 | |
| `111` | `jmp !pin` | `JMP_PIN` input is 0 | |

### WAIT

Stalls until the synchronized input of pin `Pn` equals `pol` (rule 5: checked every
clock). Used for UART start bits, I²C clock stretching and waiting for an ACK window.

### IN

Shifts `count` bits into `ISR`. Sources: `00` PINS (bits from pins `base, base+1, …`
modulo 8, synchronized), `01` X (low bits), `10` Y (low bits), `11` NULL (zeros).
With `IN_RIGHT = 1`: `ISR ← (data << (8 − count)) | (ISR >> count)`, so after eight 1-bit
shifts the first bit received is the LSB. With `IN_RIGHT = 0`, `ISR ← (ISR << count) | data`.

### OUT

Shifts `count` bits out of `OSR` (from the LSB if `OUT_RIGHT = 1`, otherwise from the
MSB) and fills with zeros. Destinations: `00` PINS (`OUT[base…]`), `01` OE
(`OE[base…]`), `10` X, `11` Y (zero-extended).

### PUSH / PULL

- `PULL`: `OSR ← TX FIFO`. Stalls while the FIFO is empty.
- `PUSH`: `RX FIFO ← ISR`, then `ISR ← 0`. If the FIFO is full: with block = 1 it
  stalls; with block = 0 (`push nb`) the byte is dropped, `ISR` is still cleared, and
  the sticky `RX_OVF` status bit is set.
- A byte the host writes to the TX FIFO can be pulled by an instruction committing at
  the next clock edge (ISS assumption; `interfaces.md` will fix the real latency of the
  host SPI path).

### MOV

`dst ← op(src)`.
- dst: `000` X, `001` Y, `010` ISR, `011` OSR, `100` PINS (all of `OUT`), `101` OE,
  `11x` reserved.
- src: `000` X, `001` Y, `010` ISR, `011` OSR, `100` PINS (all 8 synchronized inputs),
  `101` NULL (zero), `11x` reserved.
- op: `00` copy, `01` bitwise invert, `10` bit-reverse, `11` reserved.
- A reserved `dst`, `src` or `op` value is an illegal instruction (stop with `ILLEGAL`).

Main use: data-dependent loop counts (the host sends a length, `pull`, `mov x, osr`).

### SET

- dst `00` X, `01` Y: `data` is a 6-bit immediate (0–63), zero-extended.
- dst `10` PINS, `11` OE: `data[5:3]` = pin, `data[2:1]` reserved, `data[0]` = value.

### SYS

| sub | Syntax | Effect |
|---|---|---|
| `0x00` | `nop` | nothing |
| `0x01` | `halt` | stop; status shows "halted by program" |
| `0x02` | `flag clr` | `FLAG ← 0` |
| `0x03` | `flag set` | `FLAG ← 1` |
| others | (illegal) | stop; status shows `ILLEGAL` with the faulting `PC` |

Halting leaves `OUT`/`OE` unchanged. Only reset (pin or host command) clears them. A
halting instruction does not apply its side-set.

### Worked encoding

`set pins P0, 1`: op `110`, side `00`, delay `000` → `0xC0`; dst PINS `10`, pin `000`,
reserved `00`, value `1` → `0x81`. **Word: `0xC081`.**

## 5. Example programs

The source of truth is [`model/programs/`](../model/programs); the listings below are
copies. All of them pass on the ISS (`model/tests`). Pin assignment is chosen per
program. These use non-overlapping pins:
UART TX P0, RX P1; SPI SCLK P2, MOSI P3, MISO P4, CS_N P5; I²C SCL P6, SDA P7.

### UART TX, 8N1, LSB first (9 instructions)

8 ticks per bit. `DIV = 65` gives 60 MHz / 520 = 115,385 baud (+0.16 %).

```
.div 65
.shift_out right
 0  C081          set pins P0, 1          ; idle high before enabling the driver
 1  C0C1          set oe   P0, 1
 2  8080  loop:   pull                    ; wait for a byte from the host
 3  C007          set x, 7
 4  C780          set pins P0, 0  [7]     ; start bit, 8 ticks
 5  6601  bit:    out pins P0, 1  [6]     ; data bit: 7 ticks ...
 6  0045          jmp x-- bit             ; ... + 1 = 8 ticks per bit
 7  C781          set pins P0, 1  [7]     ; stop bit (at least 8 ticks)
 8  0002          jmp loop
```

### UART RX, 8N1 (10 instructions)

```
.div 65
.shift_in right
.jmppin P1
idle:   wait 1 P1               ; line idle first (synchronizer reads 0 after START)
start:  wait 0 P1               ; tick 0: start-bit edge (checked every clock)
        set x, 7        [7]     ; ticks 1-8
        nop             [2]     ; ticks 9-11
bit:    in pins P1, 1   [6]     ; samples at ticks 12, 20, ... = 1.5, 2.5, ... bits
        jmp x-- bit
        push nb                 ; tick 76; drop + RX_OVF if the host is behind
        jmp pin start           ; tick 77: stop bit high -> back in WAIT at 9.75 bits
        flag set                ; framing error (the byte was already pushed)
        jmp idle                ; wait for the line to go idle
```

Without the first `wait 1`, the program saw the synchronizer's reset value (0) as a
start bit and lost the first byte. The ISS test found this.

Being back in `WAIT` by 9.75 bit-times is what limits tolerance to a fast transmitter.
`WAIT` checks the line level rather than an edge, so a start bit that began a little
early is still caught, only with a later reference point. Measured on the ISS with
back-to-back frames: the sender may be up to about 5.5 % slow or 2.8 % fast.

### SPI controller, mode 0, 8-bit, MSB first (13 instructions)

4 ticks per bit (SCLK low 2, high 2). `DIV = 3` → 5 MHz; `DIV = 15` → 1 MHz.

```
.side P2
.shift_out left
.shift_in left
        set pins P5, 1          side 0      ; CS_N idle high, SCLK low
        set oe P2, 1
        set oe P3, 1
        set oe P5, 1
loop:   pull                    side 0
        set pins P5, 0          side 0      ; assert CS_N
        set x, 7                side 0
bit:    out pins P3, 1          side 0 [1]  ; SCLK low; MOSI changes
        in  pins P4, 1          side 1      ; SCLK rises; MISO sampled (rule 6)
        jmp x-- bit             side 1
        push                    side 0
        set pins P5, 1          side 0      ; deassert CS_N
        jmp loop
```

**Why 15 MHz (`DIV = 1`) is not offered.** The target changes MISO after our falling
edge, which commits at edge `F`. The `IN` commits at `F + 2·DIV` and sees the pad as
it was at `F + 2·DIV − 2` (rule 6). The new bit has to reach the pad by then:
`(2·DIV − 2) × 16.7 ns > t_pad_out + t_target_CO + t_pad_in`. With `DIV = 1` that is
0 ns, so we would read the old bit. With `DIV = 3` it is 67 ns of margin.

### I²C controller, host-sequenced (29 instructions)

The full program is [`model/programs/i2c_ctrl.pasm`](../model/programs/i2c_ctrl.pasm).
The host sends one command byte per bus operation: `0x00` START (or repeated START),
`0x40` STOP, `0x80`/`0xC0` followed by a data byte to transfer one byte with the 9th
bit driven low (ACK) or released. Each byte operation returns two bytes: the 8 bits
seen on SDA and the 9th bit. So a write is `0xC0, data`, a read is `0x80, 0xFF` (or
`0xC0, 0xFF` for the last byte, NACK), and one program handles any transaction shape.

The bit loop:

```
bit:    out pins P7, 1  side 0 [1]      ; SCL low 3 ticks (with the jmp); SDA = data bit
        wait 1 P6       side 1          ; release SCL; wait until it is seen high (stretching)
        in pins P7, 1   side 1          ; sample SDA while SCL is high
        jmp x-- bit     side 0          ; SCL low
```

It uses all three I²C requirements: open-drain writes (`OD_MASK`; the program makes
every pin open-drain, so `mov pins, ~null` followed by `mov oe, ~null` releases them
all), wait-on-pin (`wait 1 P6`), and a defined sample point (`in` while SCL is high,
rule 6). Because the high time is counted from when SCL is *seen* high, a slow rise
or a stretching target lengthens the bit instead of breaking it. Measured on the ISS:
`DIV = 30` gives 392 kHz (t_LOW 1.5 µs, t_HIGH 1.05 µs); `DIV = 120` gives 99.5 kHz
(6.0 / 4.05 µs). Both meet the UM10204 limits, including with a 300 ns rise time and
with a target that stretches SCL.

## 6. Questions settled for the freeze

1. **Depth:** 32 slots. The host-sequenced I²C program covers any transaction (START,
   address, write, repeated START, read with ACK/NACK, STOP) in 29.
2. **Data width:** 8 bits. Longer words are sent as several bytes under one CS_N:
   [`spi_burst.pasm`](../model/programs/spi_burst.pasm) (16 instructions) takes a byte
   count and keeps CS_N low for the whole transfer; tested on the ISS.
3. **Non-blocking `PULL` and a "FIFO empty" jump condition:** not in v1. No program
   needed them.
4. **SPI modes 1–3:** expressible with the same instructions (side-set polarity and
   the order of `out`/`in`), but not run on the ISS. Only mode 0 is promised.

## Change list

| Date | Version | Change |
|---|---|---|
| Nov 28, 2026 | v0 | First draft |
| Dec 12, 2026 | v1 | Frozen. Depth 32 settled. Reserved `MOV` values are illegal; `push nb` on a full FIFO still clears `ISR`; a halting instruction does not apply side-set; synchronizer resets to 0 (UART RX waits for idle first); FIFOs 8 deep |
