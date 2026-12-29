# SPDX-License-Identifier: Apache-2.0
# RTL tests for the protocol engine. Every RTL test runs the ISS in lockstep (env.Tb)
# and checks the pins with the independent bus models in model/tests/bus.py.

import os

import cocotb
from cocotb.triggers import ClockCycles

# Gate-level runs (GATES=yes) have no internal signals, so the ISS lockstep switches
# itself off and only the pin-level checks run. The random-program test needs the
# lockstep as its checker, so it runs at RTL only.
GL = os.environ.get("GATES") == "yes"

from env import (READ_DEBUG, READ_PROG, START, STATUS, TX_WRITE, Tb, program)
from model.tests.bus import uart_decode


@cocotb.test()
async def test_reset_state(dut):
    tb = Tb(dut)
    await tb.reset()
    assert int(dut.uio_oe.value) == 0, "every engine pin must be released after reset"
    assert int(dut.uo_out.value) == 0
    st = await tb.status()
    assert st == [0x00, 0x80]                  # nothing valid, 8 TX free, 0 RX
    await tb.frame([START])                    # no program: refused
    st = await tb.status()
    assert st[0] == 0x08                       # CMD_ERR only, not running
    assert int(dut.uo_out.value) & 0x10        # ERROR pin
    tb.check()


@cocotb.test()
async def test_load_readback(dut):
    tb = Tb(dut)
    await tb.reset()
    prog = program("i2c_ctrl")
    await tb.load(prog, half=30)               # 1 MHz host SCLK
    n = len(prog.words)
    back = (await tb.frame([READ_PROG, 0] + [0] * (2 * n)))[2:]
    assert [back[i] << 8 | back[i + 1] for i in range(0, 2 * n, 2)] == prog.words
    dbg = (await tb.frame([READ_DEBUG] + [0] * 8))[1:]
    assert dbg == [0] * 8
    tb.check()


async def uart_tx(dut, baud, div, data):
    tb = Tb(dut)
    await tb.reset()
    wave = []

    def wires(cycle, d):
        v = 1 if d[0] is None else d[0]
        wave.append(v)
        return 0xFE | v

    tb.wires = wires
    await tb.load(program("uart_tx", div=div))
    await tb.frame([START])
    await tb.frame([TX_WRITE] + data)
    await ClockCycles(dut.clk, int((len(data) * 10 + 2) * 60e6 / baud))
    got, problems, _ = uart_decode(wave, baud)
    assert problems == [] and got == data, (got, problems)
    tb.check()


@cocotb.test()
async def test_uart_tx_115200(dut):
    await uart_tx(dut, 115200, 65, [0x55, 0x00, 0xFF, 0xA3])


@cocotb.test()
async def test_uart_tx_9600(dut):
    await uart_tx(dut, 9600, 781, [0xA3, 0x5C])


# ---------------------------------------------------------------- UART RX
import random  # noqa: E402

from cocotb.triggers import FallingEdge  # noqa: E402

from env import (CLEAR_ERR, HALT, RX_READ, SOFT_RESET, WRITE_CFG,  # noqa: E402
                 WRITE_PROG)
from model.tests.bus import I2cTarget, SpiTarget, UartSource, i2c_timing  # noqa: E402


async def read_rx(tb, expect_max=8):
    st = await tb.status()
    n = st[1] & 0x0F
    if not n:
        return []
    return (await tb.frame([RX_READ] + [0] * n))[1:]


async def uart_rx(dut, baud, div, data, err=0.0, stop_bit=1, gap_bits=0.0, read=True):
    tb = Tb(dut)
    await tb.reset()
    await tb.load(program("uart_rx", div=div))
    await tb.frame([START])
    rng = random.Random(len(data) * 7 + div)
    src = UartSource(data, baud, err=err, offset=tb.cyc + rng.random() * 300,
                     stop_bit=stop_bit, gap_bits=gap_bits)
    tb.wires = lambda c, d: 0xFD | src.level(c) << 1
    got = []
    while tb.cyc < src.end:
        await ClockCycles(dut.clk, 2000)
        if read:
            got += await read_rx(tb)
    if read:
        got += await read_rx(tb)
    return tb, got


@cocotb.test()
async def test_uart_rx_115200(dut):
    data = [random.Random(1).randrange(256) for _ in range(6)] + [0x00, 0xFF]
    tb, got = await uart_rx(dut, 115200, 65, data)
    assert got == data
    assert (await tb.status())[0] & 0x30 == 0          # no FLAG, no RX_OVF
    tb.check()


@cocotb.test()
async def test_uart_rx_9600(dut):
    tb, got = await uart_rx(dut, 9600, 781, [0xC3, 0x18])
    assert got == [0xC3, 0x18]
    tb.check()


@cocotb.test()
async def test_uart_rx_tolerance(dut):
    """Promised +/-2.5 % sender rate error, back-to-back frames."""
    for err in (-0.025, 0.025):
        data = [0x5A, 0xA5, 0x0F]
        tb, got = await uart_rx(dut, 115200, 65, data, err=err)
        assert got == data, (err, got)
        tb.check()


@cocotb.test()
async def test_uart_rx_framing_and_overflow(dut):
    tb, got = await uart_rx(dut, 115200, 65, [0x3C], stop_bit=0)
    assert got == [0x3C]
    st = await tb.status()
    assert st[0] & 0x20 and int(dut.uo_out.value) & 0x04        # FLAG bit and pin
    tb.check()
    data = list(range(10))
    tb, _ = await uart_rx(dut, 115200, 65, data, gap_bits=1, read=False)
    st = await tb.status()
    assert st[0] & 0x10 and st[1] == 0x88                      # RX_OVF, 8 free, 8 queued
    assert (int(dut.uo_out.value) & 0x18) == 0x18                # RX_READY and ERROR pins
    assert (await tb.frame([RX_READ] + [0] * 9))[1:] == list(range(8)) + [0]
    await tb.frame([CLEAR_ERR])
    assert (await tb.status())[0] & 0x10 == 0
    tb.check()


# ---------------------------------------------------------------- SPI
SCLK, MOSI, MISO_P, CS = 2, 3, 4, 5


def spi_wires(tgt):
    def wires(c, d):
        sclk, mosi = d[SCLK] or 0, d[MOSI] or 0
        cs = 1 if d[CS] is None else d[CS]
        miso = tgt.step(c, sclk, mosi, cs)
        return 0xFF & ~(1 << MISO_P) | miso << MISO_P
    return wires


async def spi(dut, name, div, stream, replies, nresp):
    tb = Tb(dut)
    await tb.reset()
    tgt = SpiTarget(replies, delay=1)
    tb.wires = spi_wires(tgt)
    await tb.load(program(name, div=div))
    await tb.frame([START])
    got = []
    q = list(stream)
    for _ in range(400):
        if q:
            free = (await tb.status())[1] >> 4
            chunk, q = q[:free], q[free:]
            if chunk:
                await tb.frame([TX_WRITE] + chunk)
        got += await read_rx(tb)
        if not q and len(got) >= nresp:
            break
    return tb, tgt, got


@cocotb.test()
async def test_spi_mode0_1mhz_and_5mhz(dut):
    for div in (15, 3):
        rng = random.Random(div)
        sent = [rng.randrange(256) for _ in range(6)]
        replies = [rng.randrange(256) for _ in range(6)]
        tb, tgt, got = await spi(dut, "spi_mode0", div, sent, replies, 6)
        assert tgt.problems == [] and tgt.received == sent and got == replies
        rises = tgt.sclk_rise
        assert min(b - a for a, b in zip(rises, rises[1:])) == 4 * div
        tb.check()


@cocotb.test()
async def test_spi_burst(dut):
    rng = random.Random(9)
    frames = [[rng.randrange(256) for _ in range(n)] for n in (1, 4, 2)]
    replies = [rng.randrange(256) for _ in range(7)]
    stream = []
    for f in frames:
        stream += [len(f) - 1] + f
    tb, tgt, got = await spi(dut, "spi_burst", 3, stream, replies, 7)
    assert tgt.problems == [] and tgt.received == sum(frames, []) and got == replies
    tb.check()


# ---------------------------------------------------------------- I2C (stretch goal)
SCL, SDA = 6, 7


async def i2c(dut, div, cmds, nresp, stretch=0, preload=None):
    tb = Tb(dut)
    await tb.reset()
    tgt = I2cTarget(0x50, stretch=stretch)
    for k, v in (preload or {}).items():
        tgt.mem[k] = v
    t_drv = [False, False]
    scl_w, sda_w = [], []

    def wires(c, d):
        scl = int(not (d[SCL] == 0 or t_drv[0]))
        sda = int(not (d[SDA] == 0 or t_drv[1]))
        scl_w.append(scl)
        sda_w.append(sda)
        t_drv[0], t_drv[1] = tgt.step(scl, sda)
        return 0x3F | scl << SCL | sda << SDA

    tb.wires = wires
    await tb.load(program("i2c_ctrl", div=div))
    await tb.frame([START])
    got, q = [], list(cmds)
    for _ in range(2000):
        if q:
            free = (await tb.status())[1] >> 4
            chunk, q = q[:free], q[free:]
            if chunk:
                await tb.frame([TX_WRITE] + chunk)
        got += await read_rx(tb)
        if not q and len(got) >= nresp:
            break
    await ClockCycles(dut.clk, 40 * div)
    return tb, tgt, got, scl_w, sda_w


@cocotb.test()
async def test_i2c_write_read_stretch(dut):
    """I2C on the RTL with no RTL change: the firmware-only stretch goal."""
    for div, mode, stretch in ((30, 400e3, 200), (120, 100e3, 0)):
        wr = [0x00, 0xC0, 0xA0, 0xC0, 0x10, 0xC0, 0xDE, 0xC0, 0xAD, 0x40]
        tb, tgt, got, scl, sda = await i2c(dut, div, wr, 8, stretch)
        assert list(tgt.mem[0x10:0x12]) == [0xDE, 0xAD]
        assert got[1::2] == [0, 0, 0, 0]
        problems, stats = i2c_timing(scl, sda, mode)
        assert problems == [], (problems, stats)
        tb.check()
        rd = [0x00, 0xC0, 0xA0, 0xC0, 0x10, 0x00, 0xC0, 0xA1, 0x80, 0xFF, 0xC0, 0xFF, 0x40]
        tb, tgt, got, scl, sda = await i2c(dut, div, rd, 10, stretch,
                                           preload={0x10: 0xDE, 0x11: 0xAD})
        assert tgt.log == ["S", ("A", 0x50, 0, 1), ("W", 0x10), "S", ("A", 0x50, 1, 1),
                           ("R", 0xDE, 0), ("R", 0xAD, 1), "P"]
        assert got[6::2] == [0xDE, 0xAD] and got[7::2] == [0, 1]
        problems, stats = i2c_timing(scl, sda, mode)
        assert problems == [], (problems, stats)
        tb.check()


# ---------------------------------------------------------------- host interface
@cocotb.test()
async def test_host_frames_match_model(dut):
    """Random host frames on a halted engine: RTL MISO must equal model/host.py."""
    from model.host import HostPort
    from model.iss import Engine
    tb = Tb(dut, lockstep=False)
    await tb.reset()
    ref = HostPort(Engine())
    rng = random.Random(5)
    cmds = [0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x10, 0x20, 0x33, 0xFF]
    for i in range(60):
        cmd = rng.choice(cmds)
        n = rng.randrange(0, 10)
        args = [rng.randrange(256) for _ in range(n)]
        if cmd in (0x01, 0x07) and args:
            args[0] &= 0x1F
        if cmd == 0x01 and len(args) % 2 == 0:
            args = args + [rng.randrange(256)]   # whole words only
        if cmd == 0x03:
            continue                           # running engine: covered elsewhere
        if cmd == 0x07:                        # unwritten words are unknown in HW
            words = [w for w in ref.e.mem]
            if args and any(words[(args[0] + k) % 32] is None for k in range(n // 2 + 1)):
                continue
        frame = [cmd] + args
        exp = ref.frame(frame)
        got = await tb.frame(frame, half=rng.choice((6, 30)))
        assert got == exp, (i, [hex(b) for b in frame], got, exp)


@cocotb.test()
async def test_control_and_errors(dut):
    tb = Tb(dut)
    await tb.reset()
    prog = program("uart_tx")
    await tb.load(prog)
    await tb.frame([START])
    st = await tb.status()
    assert (st[0] & 0xC0) == 0xC0 and int(dut.uo_out.value) & 0x02   # RUNNING bit and pin
    await tb.frame([WRITE_PROG, 0, 0xE0, 0x01])                    # refused while running
    await tb.frame([WRITE_CFG, 0, 1, 0, 0])
    await tb.frame([READ_PROG, 0, 0, 0])
    assert (await tb.status())[0] & 0x08
    await tb.frame([HALT])
    back = (await tb.frame([READ_PROG, 0, 0, 0]))[2:]
    assert back[0] << 8 | back[1] == prog.words[0]
    await tb.frame([CLEAR_ERR])
    assert (await tb.status())[0] == 0x40
    await tb.frame([0x99])                                          # unknown command
    assert (await tb.status())[0] & 0x08
    await tb.frame([SOFT_RESET])
    assert (await tb.status())[0] == 0x40 and int(dut.uio_oe.value) == 0
    await tb.frame([START])                                         # program kept
    assert (await tb.status())[0] & 0x80
    # the running program pulls the first byte at once: 1 in OSR + 8 queued + 1 too many
    await tb.frame([TX_WRITE] + list(range(10)))
    assert (await tb.status())[0] & 0x08
    tb.check()
    # illegal instruction: halts with cause 3 and the PC
    tb = Tb(dut)
    await tb.reset()
    from model.iss import Program
    bad = Program([0xE000, 0xE000, 0xE07F])
    await tb.load(bad)
    await tb.frame([START])
    await ClockCycles(dut.clk, 10)
    st = await tb.status()
    assert (st[0] & 0x84) == 0x04
    dbg = (await tb.frame([READ_DEBUG] + [0] * 8))[1:]
    assert dbg[:2] == [3, 2]
    await tb.frame([CLEAR_ERR])
    assert (await tb.frame([READ_DEBUG, 0]))[1] == 1
    tb.check()


# ---------------------------------------------------------------- random programs
def random_program(rng):
    from model.iss import Config, Program
    words = []
    n = 32                         # fill every slot: unwritten memory is undefined in HW
    for _ in range(n):
        op = rng.choices(range(8), weights=[4, 2, 3, 3, 2, 3, 4, 1])[0]
        side = rng.choice([0, 0, 2, 3])
        delay = rng.choice([0, 0, 0, 1, 2, 7])
        opd = rng.randrange(256)
        if op == 0:
            opd = (opd & 0xE0) | rng.randrange(n)            # stay inside the program
        if op == 7:
            opd = rng.choice([0, 0, 2, 3, 0x7F] + [1] * (rng.random() < 0.05))
        if op == 5 and rng.random() < 0.9:                   # mostly legal MOV
            opd = rng.randrange(6) << 5 | rng.randrange(3) << 3 | rng.randrange(6)
        words.append(op << 13 | side << 11 | delay << 8 | opd)
    cfg = Config(div=rng.choice([1, 1, 2, 3, 5]), side_pin=rng.randrange(8),
                 jmp_pin=rng.randrange(8), od_mask=rng.randrange(256),
                 in_right=rng.random() < 0.5, out_right=rng.random() < 0.5)
    return Program(words, cfg)


@cocotb.test(skip=GL)
async def test_random_programs(dut):
    """Constrained-random programs, input wires and host traffic; the ISS lockstep
    is the checker. The seed is printed so a failure can be replayed."""
    import os
    seed = int(os.environ.get("RAND_SEED", "12345"))
    count = int(os.environ.get("RAND_PROGRAMS", "25"))
    rng = random.Random(seed)
    cover = set()
    branch = set()                 # (jmp cond, taken) and ("wrap", True)
    cycles = 0
    for k in range(count):
        tb = Tb(dut)
        await tb.reset()
        prog = random_program(rng)
        dut._log.info(f"seed {seed} program {k}: {[hex(w) for w in prog.words]} {prog.config}")
        execute = tb.iss._execute

        def spy(instr, pins, execute=execute, tb=tb):
            r = execute(instr, pins)
            op = instr >> 13
            sub = (instr >> 5) & 7 if op in (0, 5) else (instr >> 6) & 3 if op in (2, 3, 6) else \
                (instr >> 7) & 1 if op in (1, 4) else min(instr & 0xFF, 4)
            cover.add((op, sub, r[0]))
            pc = tb.iss.pc
            if op == 0 and (instr & 0x1F) != pc + 1:      # taken vs not is unambiguous
                branch.add((sub, r[1] == (instr & 0x1F)))
            if r[0] and r[1] == 32:                       # completed at PC 31, falls through
                branch.add(("wrap", True))
            return r
        tb.iss._execute = spy
        state = {"v": rng.randrange(256)}

        def wires(c, d, state=state, r=random.Random(rng.random())):
            if r.random() < 0.05:
                state["v"] ^= 1 << r.randrange(8)
            return sum((state["v"] >> i & 1 if d[i] is None else d[i]) << i for i in range(8))

        tb.wires = wires
        await tb.load(prog)
        await tb.frame([START])
        for _ in range(rng.randrange(3, 8)):
            action = rng.random()
            if action < 0.4:
                await tb.frame([TX_WRITE] + [rng.randrange(256) for _ in range(rng.randrange(1, 4))])
            elif action < 0.7:
                await tb.frame([RX_READ] + [0] * rng.randrange(1, 4))
            elif action < 0.8:
                await tb.frame([READ_DEBUG] + [0] * 8)
            elif action < 0.85:
                await tb.frame([HALT])
                await tb.frame([START])
            await ClockCycles(dut.clk, rng.randrange(50, 600))
        tb.check()
        cycles += tb.compared
    ops = {(o, s) for o, s, _ in cover}
    dut._log.info(f"random: {count} programs, {cycles} cycles compared, {len(cover)} op/sub/outcome bins")
    missing = [(c, t) for c in range(8) for t in (False, True) if (c, t) not in branch]
    missing.remove((0, False))     # an unconditional jmp is never "not taken"
    dut._log.info(f"branch bins: {len(branch)} of 16 reachable hit; missing {missing}; "
                  f"PC wrap 31->0: {('wrap', True) in branch}")
    assert not missing, f"jmp (cond, taken) bins never hit: {missing}"
    assert ("wrap", True) in branch, "PC never wrapped from 31 to 0"
    for op in range(8):
        assert any(o == op for o, _ in ops), f"op {op} never executed"
    assert any(o == 4 and not ok for o, _, ok in cover), "no stalled PULL/PUSH"
    assert any(o == 1 and not ok for o, _, ok in cover), "no stalled WAIT"


@cocotb.test()
async def test_aborted_byte_and_reset_while_running(dut):
    tb = Tb(dut)
    await tb.reset()
    prog = program("uart_tx")
    await tb.load(prog)
    # CS_N rises after 5 bits of a START byte: the partial byte is discarded, no error
    s = tb.spi
    await FallingEdge(dut.clk)
    s["csn"] = 0
    tb._drive_spi()
    await ClockCycles(dut.clk, 6, rising=False)
    for b in range(7, 2, -1):
        s["mosi"] = (START >> b) & 1
        tb._drive_spi()
        await ClockCycles(dut.clk, 6, rising=False)
        s["sclk"] = 1
        tb._drive_spi()
        await ClockCycles(dut.clk, 6, rising=False)
        s["sclk"] = 0
        tb._drive_spi()
    s["csn"], s["mosi"] = 1, 0
    tb._drive_spi()
    await ClockCycles(dut.clk, 10, rising=False)
    assert (await tb.status())[0] == 0x40                 # valid program, idle, no error
    # the next frame is decoded from a clean byte boundary
    await tb.frame([START])
    assert (await tb.status())[0] & 0x80
    # SOFT_RESET in the middle of a UART frame: pins released, FIFOs emptied, program kept
    await tb.frame([TX_WRITE, 0x41, 0x42, 0x43])
    await ClockCycles(dut.clk, 1500)
    assert int(dut.uio_oe.value) & 1
    await tb.frame([SOFT_RESET])
    assert int(dut.uio_oe.value) == 0
    assert await tb.status() == [0x40, 0x80]
    wave = []

    def wires(c, d):
        v = 1 if d[0] is None else d[0]
        wave.append(v)
        return 0xFE | v
    tb.wires = wires
    await tb.frame([START])
    await tb.frame([TX_WRITE, 0x5A])
    await ClockCycles(dut.clk, 12 * 520)
    assert uart_decode(wave, 115200)[0] == [0x5A]
    tb.check()


# ---------------------------------------------------------------- demonstration
async def exchange(tb, stream, nresp, polls=2000):
    """Feed stream into the TX FIFO as space allows; collect nresp RX bytes."""
    got, q = [], list(stream)
    for _ in range(polls):
        if q:
            free = (await tb.status())[1] >> 4
            chunk, q = q[:free], q[free:]
            if chunk:
                await tb.frame([TX_WRITE] + chunk)
        got += await read_rx(tb)
        if not q and len(got) >= nresp:
            break
    return got


@cocotb.test()
async def test_demo_one_chip_three_protocols(dut):
    """Demonstration: one chip with a UART terminal, an SPI target and an I2C memory
    on its pins. The host loads UART, then SPI, then I2C firmware over the host port
    (HALT, SOFT_RESET, WRITE_PROG, WRITE_CFG, START), with no rst_n in between."""
    say = dut._log.info
    tb = Tb(dut)
    await tb.reset()
    uart_wave = []
    spi_dev = SpiTarget([0xC1, 0xA0, 0x5E], delay=1)
    i2c_mem = I2cTarget(0x50)
    i2c_drv = [False, False]
    # DEMO_WAVES=<file>: also save the resolved pin levels for docs/figures (off by default)
    record = os.environ.get("DEMO_WAVES")
    rec, marks = [], []

    def wires(c, d):                     # every device is attached the whole time
        tx = 1 if d[0] is None else d[0]
        uart_wave.append(tx)
        sclk, mosi = d[SCLK] or 0, d[MOSI] or 0
        cs = 1 if d[CS] is None else d[CS]
        miso = spi_dev.step(c, sclk, mosi, cs)
        scl = int(not (d[SCL] == 0 or i2c_drv[0]))
        sda = int(not (d[SDA] == 0 or i2c_drv[1]))
        i2c_drv[0], i2c_drv[1] = i2c_mem.step(scl, sda)
        if record:
            rec.append((c, tx | sclk << SCLK | mosi << MOSI | miso << MISO_P | cs << CS
                        | scl << SCL | sda << SDA))
        return tx | 0b0010_1110 | miso << MISO_P | scl << SCL | sda << SDA
    tb.wires = wires

    async def reprogram(name, div):
        if record:
            marks.append((tb.cyc, name))
        await tb.frame([HALT])
        await tb.frame([SOFT_RESET])
        prog = program(name, div=div)
        await tb.load(prog)
        await tb.frame([START])
        say(f"loaded {name}.pasm: {len(prog.words)} instructions, DIV={div}")

    # 1. UART TX at 115,200 baud on P0
    await reprogram("uart_tx", 65)
    text = b"Hello"
    await tb.frame([TX_WRITE] + list(text))
    await ClockCycles(dut.clk, (len(text) * 10 + 2) * 521)
    got, problems, _ = uart_decode(uart_wave, 115200)
    say(f"UART: host sent {text!r}; terminal decoded {bytes(got)!r}")
    assert problems == [] and bytes(got) == text
    tb.check()

    # 2. SPI mode 0 at 5 MHz on P2-P5: three bytes out, three replies back
    await reprogram("spi_mode0", 3)
    sent = [0x9F, 0x00, 0x00]
    got = await exchange(tb, sent, 3)
    say(f"SPI: target received {[hex(b) for b in spi_dev.received]}; "
        f"host read back {[hex(b) for b in got]}")
    assert spi_dev.problems == [] and spi_dev.received == sent and got == [0xC1, 0xA0, 0x5E]
    tb.check()

    # 3. I2C at 400 kHz on P6/P7 (open drain): write two bytes, read them back
    await reprogram("i2c_ctrl", 30)
    wr = [0x00, 0xC0, 0xA0, 0xC0, 0x10, 0xC0, 0xDE, 0xC0, 0xAD, 0x40]
    await exchange(tb, wr, 8)
    rd = [0x00, 0xC0, 0xA0, 0xC0, 0x10, 0x00, 0xC0, 0xA1, 0x80, 0xFF, 0xC0, 0xFF, 0x40]
    got = await exchange(tb, rd, 10)
    await ClockCycles(dut.clk, 40 * 30)
    say(f"I2C: memory 0x50 holds {[hex(b) for b in i2c_mem.mem[0x10:0x12]]} at 0x10; "
        f"host read back {[hex(b) for b in got[6::2]]}")
    assert list(i2c_mem.mem[0x10:0x12]) == [0xDE, 0xAD] and got[6::2] == [0xDE, 0xAD]
    tb.check()
    check = (f"ISS lockstep compared {tb.compared} clock edges, no divergence"
             if tb.eng is not None else "gate level: pins checked, no lockstep")
    say(f"same chip, three protocols, no hardware reset; {check}")
    if record:
        import json
        with open(record, "w") as f:
            json.dump({"pins": {"P0 UART TX": 0, "P2 SCLK": SCLK, "P3 MOSI": MOSI,
                                "P4 MISO": MISO_P, "P5 CS_N": CS, "P6 SCL": SCL, "P7 SDA": SDA},
                       "marks": marks, "cycles": [c for c, _ in rec],
                       "levels": bytes(v for _, v in rec).hex()}, f)


# ---------------------------------------------------------------- divider extremes
@cocotb.test()
async def test_divider_extremes(dut):
    """DIV = 0 behaves as DIV = 1; DIV = 65535 gives 65,535 clocks per tick.
    Square wave on P0: low for 1 tick, high for 2 ticks (set, set, jmp)."""
    import dataclasses

    from model.asm import assemble
    src = """
            set oe P0, 1
    loop:   set pins P0, 0
            set pins P0, 1
            jmp loop
    """
    for div, want in ((0, 1), (1, 1), (65535, 65535)):
        prog = assemble(src)
        prog.config = dataclasses.replace(prog.config, div=div)
        tb = Tb(dut)
        await tb.reset()
        edges = []

        def wires(c, d, edges=edges, last=[None]):
            v = 1 if d[0] is None else d[0]
            if last[0] is not None and v != last[0]:
                edges.append((c, v))
            last[0] = v
            return 0xFE | v
        tb.wires = wires
        await tb.load(prog)
        await tb.frame([START])
        await ClockCycles(dut.clk, 3 * want * 3 + 200)
        rises = [c for c, v in edges if v == 1]
        falls = [c for c, v in edges if v == 0]
        assert len(rises) >= 2 and len(falls) >= 2, (div, edges)
        low = rises[-1] - max(f for f in falls if f < rises[-1])
        period = rises[-1] - rises[-2]
        dut._log.info(f"DIV={div}: low {low} clocks, period {period} clocks")
        assert (low, period) == (want, 3 * want), (div, low, period)
        tb.check()
