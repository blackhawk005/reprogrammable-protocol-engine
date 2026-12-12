"""Cycle-accurate instruction-set simulator (ISS) for the protocol engine.

This is the reference model: the RTL must match it cycle for cycle at the
observation points (pad out/oe, FIFO transfers, PC, X, Y, ISR, OSR).
It implements docs/isa.md draft v0, including the normative pseudocode in §2.

One call to clock() is one rising clock edge. Everything computed inside it
is "next state", committed together at the end, like an always_ff block.

Pad model (zero delay): the testbench reads pad_out()/pad_oe() after an edge,
resolves the wires for the following cycle, and passes the resolved value of
all eight engine pins to the next clock() call. That value is what the first
synchronizer flop captures at that edge.
"""

from dataclasses import dataclass, field

DEPTH = 32
FIFO_DEPTH = 8

# engine state / halt cause, numbered as READ_DEBUG reports it (docs/interfaces.md §3)
HALT_RESET, HALT_HOST, HALT_PROG, HALT_ILLEGAL, RUNNING = range(5)


@dataclass
class Config:
    div: int = 1
    side_pin: int = 0
    jmp_pin: int = 0
    od_mask: int = 0
    in_right: bool = True
    out_right: bool = True


@dataclass
class Program:
    words: list
    config: Config = field(default_factory=Config)
    labels: dict = field(default_factory=dict)


def _bits(x, n):
    return x & ((1 << n) - 1)


def _rev8(x):
    return int(f"{x & 0xFF:08b}"[::-1], 2)


class Engine:
    def __init__(self):
        self.mem = [None] * DEPTH          # program memory is not reset
        self.reset()

    # ------------------------------------------------------------------ host side
    def reset(self, soft=False):
        """rst_n low. soft=True is the host SOFT_RESET: program memory, PROG_VALID
        and configuration are kept."""
        if not soft:
            self.cfg = Config()
            self.prog_valid = False
        self.pc = self.x = self.y = self.isr = self.osr = 0
        self.out = self.oe = 0
        self.flag = 0
        self.tx_fifo, self.rx_fifo = [], []
        self.rx_ovf = self.cmd_err = 0
        self.state = HALT_RESET
        self.halt_pc = 0
        self.sync1 = self.sync2 = 0       # 2-FF input synchronizer (unknown at power-up in HW)
        self.divcnt = self.dly = 0
        self.stalled = False
        self.cycle = 0
        self.retired = 0                  # instructions completed (for tests)

    def load(self, prog: Program):
        assert self.state != RUNNING, "program writes are only allowed while halted"
        assert len(prog.words) <= DEPTH
        for i, w in enumerate(prog.words):
            self.mem[i] = w & 0xFFFF
        self.cfg = prog.config
        self.prog_valid = True

    def start(self):
        if not self.prog_valid:
            raise RuntimeError("START with PROG_VALID = 0 (CMD_ERR)")
        self.pc, self.divcnt, self.dly, self.stalled = 0, 0, 0, False
        self.state = RUNNING

    def halt(self):
        if self.state == RUNNING:
            self.state, self.halt_pc = HALT_HOST, self.pc

    def host_write(self, byte):
        """Host -> TX FIFO. Returns False if full (host must retry)."""
        if len(self.tx_fifo) >= FIFO_DEPTH:
            return False
        self.tx_fifo.append(byte & 0xFF)
        return True

    def host_read(self):
        """RX FIFO -> host. Returns None if empty."""
        return self.rx_fifo.pop(0) if self.rx_fifo else None

    @property
    def running(self):
        return self.state == RUNNING

    # ------------------------------------------------------------------ pads
    def pad_oe(self):
        od = self.cfg.od_mask
        return (self.oe & ~od | self.oe & ~self.out & od) & 0xFF

    def pad_out(self):
        return self.out & ~self.cfg.od_mask & 0xFF

    def drive(self):
        """Per-pin view for testbenches: dict pin -> 0/1 driven, or None (released)."""
        oe, out = self.pad_oe(), self.pad_out()
        return {i: ((out >> i) & 1) if (oe >> i) & 1 else None for i in range(8)}

    # ------------------------------------------------------------------ clock
    def clock(self, pad_in):
        """One rising edge. pad_in: resolved value of P0-P7 during the cycle ending here."""
        pins = self.sync2                 # what instructions see this cycle (pad at E-2)
        if self.running:
            self._step(pins)
        self.sync2, self.sync1 = self.sync1, pad_in & 0xFF
        self.cycle += 1

    def _step(self, pins):
        c = self.cfg
        div = c.div or 1
        tick = self.divcnt == 0
        if self.dly > 0:
            if tick:
                self.dly -= 1
            self.divcnt = div - 1 if tick else self.divcnt - 1
        elif tick or self.stalled:
            instr = self.mem[self.pc]
            if instr is None:
                raise RuntimeError(f"executing unwritten memory at PC={self.pc}")
            ok, next_pc = self._execute(instr, pins)
            if self.state != RUNNING:     # halt / illegal: stop where we are
                return
            # side-set: every attempt, and it wins over the instruction's own write
            side = _bits(instr >> 11, 2)
            if side & 2:
                bit = 1 << c.side_pin
                self.out = (self.out | bit) if side & 1 else (self.out & ~bit)
            if ok:
                self.pc = next_pc % DEPTH
                self.dly = _bits(instr >> 8, 3)
                self.stalled = False
                self.divcnt = div - 1
                self.retired += 1
            else:
                self.stalled = True
                self.divcnt = div - 1 if tick else self.divcnt - 1
        else:
            self.divcnt -= 1

    # ------------------------------------------------------------------ execute
    def _illegal(self):
        self.state, self.halt_pc = HALT_ILLEGAL, self.pc
        return True, self.pc

    def _execute(self, instr, pins):
        """Returns (completed, next_pc). Mutates architectural state only if completed,
        except for halts. Reads of pins use the synchronized value."""
        op = instr >> 13
        opd = instr & 0xFF
        c = self.cfg
        nxt = self.pc + 1

        if op == 0b000:                                   # JMP
            cond, addr = opd >> 5, _bits(opd, 5)
            pin = (pins >> c.jmp_pin) & 1
            if cond == 0b000:
                take = True
            elif cond == 0b001:
                take = self.x == 0
            elif cond == 0b010:
                take = self.x != 0
                self.x = (self.x - 1) & 0xFF
            elif cond == 0b011:
                take = self.y == 0
            elif cond == 0b100:
                take = self.y != 0
                self.y = (self.y - 1) & 0xFF
            elif cond == 0b101:
                take = self.x != self.y
            elif cond == 0b110:
                take = pin == 1
            else:
                take = pin == 0
            return True, addr if take else nxt

        if op == 0b001:                                   # WAIT
            pol, pin = opd >> 7, _bits(opd, 3)
            return ((pins >> pin) & 1) == pol, nxt

        if op == 0b010:                                   # IN
            src, base, count = opd >> 6, _bits(opd >> 3, 3), _bits(opd, 3) or 8
            if src == 0b00:
                data = 0
                for i in range(count):
                    data |= ((pins >> ((base + i) % 8)) & 1) << i
            elif src == 0b01:
                data = _bits(self.x, count)
            elif src == 0b10:
                data = _bits(self.y, count)
            else:
                data = 0
            if c.in_right:
                self.isr = ((data << (8 - count)) | (self.isr >> count)) & 0xFF
            else:
                self.isr = ((self.isr << count) | data) & 0xFF
            return True, nxt

        if op == 0b011:                                   # OUT
            dst, base, count = opd >> 6, _bits(opd >> 3, 3), _bits(opd, 3) or 8
            if c.out_right:
                data = _bits(self.osr, count)
                self.osr = self.osr >> count
            else:
                data = self.osr >> (8 - count)
                self.osr = (self.osr << count) & 0xFF
            if dst in (0b00, 0b01):
                reg = self.out if dst == 0b00 else self.oe
                for i in range(count):
                    bit = 1 << ((base + i) % 8)
                    reg = (reg | bit) if (data >> i) & 1 else (reg & ~bit)
                if dst == 0b00:
                    self.out = reg
                else:
                    self.oe = reg
            elif dst == 0b10:
                self.x = data
            else:
                self.y = data
            return True, nxt

        if op == 0b100:                                   # PUSH / PULL
            if opd >> 7:                                  # PULL
                if not self.tx_fifo:
                    return False, nxt
                self.osr = self.tx_fifo.pop(0)
                return True, nxt
            block = (opd >> 6) & 1
            if len(self.rx_fifo) >= FIFO_DEPTH:
                if block:
                    return False, nxt
                self.rx_ovf = 1                           # dropped; ISR still cleared
            else:
                self.rx_fifo.append(self.isr)
            self.isr = 0
            return True, nxt

        if op == 0b101:                                   # MOV
            dst, mop, src = opd >> 5, _bits(opd >> 3, 2), _bits(opd, 3)
            if dst >= 0b110 or src >= 0b110 or mop == 0b11:
                return self._illegal()
            val = [self.x, self.y, self.isr, self.osr, pins, 0][src]
            if mop == 0b01:
                val = ~val & 0xFF
            elif mop == 0b10:
                val = _rev8(val)
            if dst == 0b000:
                self.x = val
            elif dst == 0b001:
                self.y = val
            elif dst == 0b010:
                self.isr = val
            elif dst == 0b011:
                self.osr = val
            elif dst == 0b100:
                self.out = val
            else:
                self.oe = val
            return True, nxt

        if op == 0b110:                                   # SET
            dst, data = opd >> 6, _bits(opd, 6)
            if dst == 0b00:
                self.x = data
            elif dst == 0b01:
                self.y = data
            else:
                bit = 1 << (data >> 3)
                reg = self.out if dst == 0b10 else self.oe
                reg = (reg | bit) if data & 1 else (reg & ~bit)
                if dst == 0b10:
                    self.out = reg
                else:
                    self.oe = reg
            return True, nxt

        # SYS
        if opd == 0x00:
            return True, nxt
        if opd == 0x01:
            self.state, self.halt_pc = HALT_PROG, self.pc
            return True, self.pc
        if opd in (0x02, 0x03):
            self.flag = opd & 1
            return True, nxt
        return self._illegal()
