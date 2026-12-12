"""Independent bus models and checkers.

Written from the protocol specifications, not from the ISA or the ISS: nothing
here imports the model. Each model sees only wire values, one sample per system
clock (60 MHz), the way a logic analyser would.
"""

import math

F_CLK = 60e6


# ---------------------------------------------------------------- UART
def uart_decode(wave, baud, f_clk=F_CLK):
    """Decode 8N1 frames from a per-clock line sample list, using the *nominal*
    baud rate. Returns (bytes, problems, bit_widths_in_clocks)."""
    t_bit = f_clk / baud
    out, problems, widths = [], [], []
    i, n = 1, len(wave)
    while i < n:
        if not (wave[i - 1] == 1 and wave[i] == 0):        # idle -> start edge
            i += 1
            continue
        start = i
        if start + 10 * t_bit > n:
            break
        if wave[int(start + 0.5 * t_bit)] != 0:
            problems.append(f"glitch/false start at clock {start}")
            i += 1
            continue
        byte = 0
        for b in range(8):
            byte |= wave[int(start + (1.5 + b) * t_bit)] << b
        if wave[int(start + 9.5 * t_bit)] != 1:
            problems.append(f"framing error in byte starting at clock {start}")
        out.append(byte)
        # measured width of each level run inside the frame (for rate checks)
        j, end = start, int(start + 9.5 * t_bit)
        while j < end:
            k = j
            while k < end and wave[k] == wave[j]:
                k += 1
            if k < end:
                widths.append(k - j)
            j = k
        i = int(start + 9.5 * t_bit)
        while i < n and wave[i] == 0:                      # skip a bad stop bit
            i += 1
    return out, problems, widths


class UartSource:
    """Drives a UART line: 8N1 frames at baud*(1+err), starting at a fractional
    clock offset, with `gap_bits` idle bit-times between frames (0 = back to back,
    i.e. exactly one stop bit). stop_bit=0 forces framing errors."""

    def __init__(self, data, baud, err=0.0, offset=0.0, gap_bits=0.0, stop_bit=1, f_clk=F_CLK):
        t_bit = f_clk / (baud * (1 + err))
        self.edges = []                    # (time, level)
        t = offset + 3 * t_bit             # some idle first
        for byte in data:
            bits = [0] + [(byte >> i) & 1 for i in range(8)] + [stop_bit]
            for b in bits:
                self.edges.append((t, b))
                t += t_bit
            self.edges.append((t, 1))
            t += gap_bits * t_bit
        self.end = t + 2 * t_bit
        self._k, self._level = 0, 1

    def level(self, cycle):
        while self._k < len(self.edges) and self.edges[self._k][0] <= cycle:
            self._level = self.edges[self._k][1]
            self._k += 1
        return self._level


# ---------------------------------------------------------------- SPI
class SpiTarget:
    """SPI mode 0 target (CPOL=0, CPHA=0), MSB first, 8-bit.
    Samples MOSI on SCLK rising edges; changes MISO after SCLK falling edges
    (and drives the first bit when CS_N falls). `delay` = clocks from seeing an
    edge to MISO changing (models t_CO plus pads). Also checks mode-0 framing."""

    def __init__(self, replies, delay=0):
        self.replies, self.delay = list(replies), delay
        self.received, self.problems = [], []
        self.p_sclk, self.p_cs = 0, 1
        self.rx = self.nrx = 0
        self.tx = self.ntx = 0
        self.miso = 0
        self.pending = []                  # (cycle, value)
        self.fresh = False
        self.sclk_rise = []

    def _next_tx(self):
        self.tx = self.replies.pop(0) if self.replies else 0
        self.ntx = 0
        self.fresh = True                  # loaded, no bit shifted yet
        return (self.tx >> 7) & 1

    def step(self, cycle, sclk, mosi, cs_n):
        if self.p_cs and not cs_n:                         # select
            if sclk:
                self.problems.append(f"CS_N fell with SCLK high at {cycle} (not mode 0)")
            self.nrx = 0
            # a byte preloaded after the previous 8th bit is kept, not skipped
            bit = (self.tx >> 7) & 1 if self.fresh else self._next_tx()
            self.pending.append((cycle + self.delay, bit))
        if not self.p_cs and cs_n:                         # deselect
            if self.nrx % 8:
                self.problems.append(f"CS_N rose mid-byte at {cycle} ({self.nrx % 8} bits)")
        if not cs_n:
            if sclk and not self.p_sclk:                   # rising: sample
                self.sclk_rise.append(cycle)
                self.fresh = False
                self.rx = ((self.rx << 1) | mosi) & 0xFF
                self.nrx += 1
                self.ntx += 1
                if self.nrx % 8 == 0:
                    self.received.append(self.rx)
            if not sclk and self.p_sclk:                   # falling: shift out
                if self.ntx == 8:
                    bit = self._next_tx()
                else:
                    bit = (self.tx >> (7 - self.ntx)) & 1
                self.pending.append((cycle + self.delay, bit))
        while self.pending and self.pending[0][0] <= cycle:
            self.miso = self.pending.pop(0)[1]
        self.p_sclk, self.p_cs = sclk, cs_n
        return self.miso


# ---------------------------------------------------------------- I2C
class I2cTarget:
    """7-bit I2C target with a 256-byte register file (EEPROM-like):
    write [reg, data...] stores at reg, reg+1, ...; read returns from the pointer.
    Observes the wires each clock and drives (open-drain) from the next clock.
    `stretch`: clocks to hold SCL low after the falling edge that starts each
    ACK bit (clock stretching)."""

    def __init__(self, addr, stretch=0):
        self.addr, self.stretch = addr, stretch
        self.mem = bytearray(256)
        self.ptr = 0
        self.sda_low = self.scl_low = False
        self.p_scl = self.p_sda = 1
        self.phase = "idle"                # idle | rx | tx | done
        self.first = False                 # next rx byte is the address
        self.reg_next = False              # next write byte is the register pointer
        self.nbit = self.shift = 0
        self.ack_out = False
        self.hold = 0
        self.log = []                      # 'S', 'P', ('A', addr, rw, ack), ('W', b), ('R', b, ack_from_ctrl)

    def step(self, scl, sda):
        if self.hold:
            self.hold -= 1
            self.scl_low = self.hold > 0
        if self.p_scl and scl and self.p_sda and not sda:
            self.log.append("S")
            self.phase, self.first, self.nbit, self.shift = "rx", True, 0, 0
            self.sda_low = False
        elif self.p_scl and scl and not self.p_sda and sda:
            self.log.append("P")
            self.phase, self.sda_low = "idle", False
        elif scl and not self.p_scl:
            self._rise(sda)
        elif not scl and self.p_scl:
            self._fall()
        self.p_scl, self.p_sda = scl, sda
        return self.scl_low, self.sda_low

    def _rise(self, sda):
        if self.phase == "rx":
            if self.nbit < 8:
                self.shift = ((self.shift << 1) | sda) & 0xFF
            self.nbit += 1
        elif self.phase == "tx":
            if self.nbit == 8:
                self.ctrl_ack = sda
            self.nbit += 1

    def _fall(self):
        if self.phase == "rx":
            if self.nbit == 8:                             # drive ACK/NACK
                byte = self.shift
                if self.first:
                    self.mode_read = byte & 1
                    self.ack_out = (byte >> 1) == self.addr
                    self.log.append(("A", byte >> 1, self.mode_read, int(self.ack_out)))
                    self.reg_next = not self.mode_read
                else:
                    self.ack_out = True
                    self.log.append(("W", byte))
                    if self.reg_next:
                        self.ptr, self.reg_next = byte, False
                    else:
                        self.mem[self.ptr] = byte
                        self.ptr = (self.ptr + 1) & 0xFF
                self.sda_low = self.ack_out
                self._stretch()
            elif self.nbit == 9:                           # end of ACK bit
                self.sda_low = False
                if not self.ack_out:
                    self.phase = "done"
                elif self.first and self.mode_read:
                    self.phase = "tx"
                    self._load()
                else:
                    self.nbit = self.shift = 0
                self.first = False
        elif self.phase == "tx":
            if self.nbit < 8:
                self.sda_low = not ((self.byte >> (7 - self.nbit)) & 1)
            elif self.nbit == 8:                           # release for controller ACK
                self.sda_low = False
                self._stretch()
            else:
                self.log.append(("R", self.byte, self.ctrl_ack))
                if self.ctrl_ack == 0:
                    self._load()
                else:
                    self.phase, self.sda_low = "done", False

    def _load(self):
        self.byte = self.mem[self.ptr]
        self.ptr = (self.ptr + 1) & 0xFF
        self.nbit = 0
        self.sda_low = not ((self.byte >> 7) & 1)

    def _stretch(self):
        if self.stretch:
            self.hold, self.scl_low = self.stretch, True


# I2C timing limits in seconds (UM10204 Table 10): Standard-mode / Fast-mode
I2C_LIMITS = {
    100e3: dict(t_low=4.7e-6, t_high=4.0e-6, t_su_sta=4.7e-6, t_hd_sta=4.0e-6,
                t_su_sto=4.0e-6, t_buf=4.7e-6, t_su_dat=250e-9),
    400e3: dict(t_low=1.3e-6, t_high=0.6e-6, t_su_sta=0.6e-6, t_hd_sta=0.6e-6,
                t_su_sto=0.6e-6, t_buf=1.3e-6, t_su_dat=100e-9),
}


def i2c_timing(scl, sda, mode, f_clk=F_CLK):
    """Check bus timing from per-clock wire samples. Returns (problems, stats).
    Measures each SCL low/high phase between the first START and the last STOP,
    START/STOP setup/hold, bus-free time and data setup before SCL rises."""
    lim = I2C_LIMITS[mode]
    T = 1 / f_clk
    n = len(scl)
    problems, lows, highs = [], [], []
    starts, stops, rises, falls, sda_changes = [], [], [], [], []
    for i in range(1, n):
        if scl[i] and scl[i - 1]:
            if sda[i - 1] and not sda[i]:
                starts.append(i)
            if not sda[i - 1] and sda[i]:
                stops.append(i)
        if scl[i] and not scl[i - 1]:
            rises.append(i)
        if not scl[i] and scl[i - 1]:
            falls.append(i)
        if sda[i] != sda[i - 1] and not scl[i]:
            sda_changes.append(i)
    if not starts:
        return ["no START seen"], {}
    first, last = starts[0], (stops[-1] if stops else n)
    edges = sorted([(r, 1) for r in rises] + [(f, 0) for f in falls])
    edges = [e for e in edges if first <= e[0] <= last]
    for (t0, k0), (t1, _) in zip(edges, edges[1:]):
        (highs if k0 else lows).append((t1 - t0) * T)
    if lows and min(lows) < lim["t_low"]:
        problems.append(f"t_LOW {min(lows)*1e6:.3f} us < {lim['t_low']*1e6} us")
    # the last high phase before a STOP is bounded by the STOP, not by a falling edge
    if highs and min(highs) < lim["t_high"]:
        problems.append(f"t_HIGH {min(highs)*1e6:.3f} us < {lim['t_high']*1e6} us")
    for s in starts:
        r = max([x for x in rises if x < s], default=None)
        f = min([x for x in falls if x > s], default=None)
        if r is not None and s != first and (s - r) * T < lim["t_su_sta"]:
            problems.append(f"repeated START setup {(s-r)*T*1e6:.3f} us at {s}")
        if f is not None and (f - s) * T < lim["t_hd_sta"]:
            problems.append(f"START hold {(f-s)*T*1e6:.3f} us at {s}")
    for p in stops:
        r = max([x for x in rises if x < p], default=0)
        if (p - r) * T < lim["t_su_sto"]:
            problems.append(f"STOP setup {(p-r)*T*1e6:.3f} us at {p}")
        nxt = min([s for s in starts if s > p], default=None)
        if nxt is not None and (nxt - p) * T < lim["t_buf"]:
            problems.append(f"bus free {(nxt-p)*T*1e6:.3f} us at {p}")
    for r in rises:
        c = max([x for x in sda_changes if x < r], default=None)
        if c is not None and first < r < last and (r - c) * T < lim["t_su_dat"]:
            problems.append(f"data setup {(r-c)*T*1e9:.0f} ns at {r}")
    periods = [(b - a) * T for a, b in zip(rises, rises[1:]) if first < a and b < last]
    stats = dict(t_low_min=min(lows, default=math.nan), t_high_min=min(highs, default=math.nan),
                 f_scl_max=1 / min(periods) if periods else math.nan)
    return problems, stats
