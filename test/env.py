"""cocotb environment: host SPI driver, engine-pin wire resolver and the ISS lockstep
checker. The protocol bus models come from model/tests/bus.py and never look at the
RTL or the ISS, only at pin values.
"""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model.asm import assemble, config_bytes  # noqa: E402
from model.iss import HALT_HOST, HALT_ILLEGAL, Engine  # noqa: E402

PROGRAMS = Path(__file__).resolve().parents[1] / "model" / "programs"

STATUS, WRITE_PROG, WRITE_CFG, START, HALT, SOFT_RESET, CLEAR_ERR, READ_PROG, READ_DEBUG = range(9)
TX_WRITE, RX_READ = 0x10, 0x20


def program(name, **cfg):
    import dataclasses
    p = assemble((PROGRAMS / f"{name}.pasm").read_text())
    p.config = dataclasses.replace(p.config, **cfg)
    return p


_clock = None


class Divergence(AssertionError):
    pass


class Tb:
    def __init__(self, dut, lockstep=True):
        self.dut = dut
        self.cyc = 0
        self.spi = dict(sclk=0, mosi=0, csn=1)
        self.wires = None                       # f(cycle, drive) -> pad byte
        self.iss = Engine()
        self.compared = 0
        self.eng = self.host = None
        if lockstep:
            try:
                self.eng = dut.user_project.u_eng
                self.host = dut.user_project.u_host
                self.txf = dut.user_project.u_txf
                self.rxf = dut.user_project.u_rxf
            except AttributeError:              # gate-level netlist: pins only
                self.eng = None

    # ------------------------------------------------------------ setup
    _tasks = []          # background coroutines of the previous Tb in this test

    async def reset(self):
        d = self.dut
        for t in Tb._tasks:
            t.cancel()
        Tb._tasks = []
        global _clock
        if _clock is None or _clock.done():        # cocotb ends tasks between tests
            _clock = cocotb.start_soon(Clock(d.clk, 16666, unit="ps").start())  # ~60 MHz
        d.ena.value = 1
        self._drive_spi()
        d.uio_in.value = 0xFF
        d.rst_n.value = 0
        await ClockCycles(d.clk, 5)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        self.iss.reset()
        Tb._tasks.append(cocotb.start_soon(self._resolve()))
        if self.eng is not None:                # all control pulses are 0 out of reset
            self.ctl = dict(start=0, halt=0, soft=0, clr=0, txpush=0, rxpop=0)
            Tb._tasks.append(cocotb.start_soon(self._lockstep()))  # first step = first edge after release
        await ClockCycles(d.clk, 2)

    def _drive_spi(self):
        s = self.spi
        self.dut.ui_in.value = s["sclk"] | s["mosi"] << 1 | s["csn"] << 2

    # ------------------------------------------------------------ engine pins
    def drive(self):
        oe, out = int(self.dut.uio_oe.value), int(self.dut.uio_out.value)
        return {i: ((out >> i) & 1) if (oe >> i) & 1 else None for i in range(8)}

    async def _resolve(self):
        """Mid-cycle: compute the wires from what the chip drives now; the next rising
        edge captures them."""
        while True:
            await FallingEdge(self.dut.clk)
            d = self.drive()
            if self.wires:
                pad = self.wires(self.cyc, d)
            else:                               # nothing attached: pull-ups
                pad = sum((1 if d[i] is None else d[i]) << i for i in range(8))
            self.dut.uio_in.value = pad & 0xFF
            self.cyc += 1

    # ------------------------------------------------------------ host SPI
    async def frame(self, mosi, half=6):
        """One CS_N-low frame, mode 0. half = system clocks per SCLK half period
        (6 -> 5 MHz, 30 -> 1 MHz). Returns the MISO bytes."""
        clk, s, miso = self.dut.clk, self.spi, []
        await FallingEdge(clk)
        s["csn"] = 0
        self._drive_spi()
        await ClockCycles(clk, half, rising=False)
        for byte in mosi:
            got = 0
            for b in range(7, -1, -1):
                s["mosi"] = (byte >> b) & 1
                self._drive_spi()
                await ClockCycles(clk, half, rising=False)
                got = got << 1 | (int(self.dut.uo_out.value) & 1)   # sample at SCLK rise
                s["sclk"] = 1
                self._drive_spi()
                await ClockCycles(clk, half, rising=False)
                s["sclk"] = 0
                self._drive_spi()
            miso.append(got)
        await ClockCycles(clk, half, rising=False)
        s["csn"], s["mosi"] = 1, 0
        self._drive_spi()
        await ClockCycles(clk, half, rising=False)
        return miso

    async def load(self, prog, half=6):
        """Load the RTL over SPI and the ISS directly with the same image."""
        words = []
        for w in prog.words:
            words += [w >> 8, w & 0xFF]
        await self.frame([WRITE_PROG, 0] + words, half)
        await self.frame([WRITE_CFG] + config_bytes(prog.config), half)
        self.iss.load(prog)
        self.iss.prog_valid = True

    async def status(self):
        return await self.frame([STATUS, 0])

    # ------------------------------------------------------------ lockstep
    def _controls(self):
        h, e = self.host, self.eng
        c = dict(start=int(h.start.value), halt=int(h.halt_req.value),
                 soft=int(h.soft_rst.value), clr=int(h.clr_err.value),
                 txpush=int(self.txf.push.value) and not int(self.txf.full.value),
                 rxpop=int(self.rxf.pop.value) and not int(self.rxf.empty.value))
        if c["txpush"]:
            c["txdata"] = int(self.txf.wdata.value)
        return c

    def _state(self):
        e = self.eng
        g = lambda s: int(s.value)
        return dict(pc=g(e.pc), x=g(e.x), y=g(e.y), isr=g(e.isr), osr=g(e.osr),
                    out=g(e.out_r), oe=g(e.oe_r), flag=g(e.flag), rx_ovf=g(e.rx_ovf),
                    state=g(e.state), dly=g(e.dly), stalled=g(e.stalled), divcnt=g(e.divcnt),
                    tx_n=g(self.txf.count), rx_n=g(self.rxf.count),
                    pad_oe=g(self.dut.uio_oe), pad_out=g(self.dut.uio_out))

    def _iss_state(self):
        i = self.iss
        return dict(pc=i.pc, x=i.x, y=i.y, isr=i.isr, osr=i.osr, out=i.out, oe=i.oe,
                    flag=i.flag, rx_ovf=i.rx_ovf, state=i.state, dly=i.dly,
                    stalled=int(i.stalled), divcnt=i.divcnt & 0xFFFF,
                    tx_n=len(i.tx_fifo), rx_n=len(i.rx_fifo),
                    pad_oe=i.pad_oe(), pad_out=i.pad_out())

    async def _lockstep(self):
        d, i = self.dut, self.iss
        while True:
            await RisingEdge(d.clk)
            pad = int(d.uio_in.value)
            c = self.ctl
            if c["halt"]:
                i.halt()
            i.clock(pad)
            if c["start"]:
                i.start()
            if c["soft"]:
                i.reset(soft=True)
            if c["clr"]:
                i.rx_ovf = 0
                if i.state == HALT_ILLEGAL:
                    i.state = HALT_HOST
            if c["txpush"]:
                i.tx_fifo.append(c["txdata"])
            if c["rxpop"]:
                i.rx_fifo.pop(0)
            await ReadOnly()
            rtl, ref = self._state(), self._iss_state()
            if rtl != ref:
                diff = {k: (rtl[k], ref[k]) for k in rtl if rtl[k] != ref[k]}
                msg = f"RTL/ISS divergence at engine cycle {i.cycle}: (rtl, iss) {diff}"
                d._log.error(msg)
                self.diverged = msg
                raise Divergence(msg)
            self.compared += 1
            self.ctl = self._controls()

    def check(self):
        """Call at the end of a test: lockstep must have run and not diverged."""
        assert not getattr(self, "diverged", None), self.diverged
        if self.eng is not None:
            assert self.compared > 0
