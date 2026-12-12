"""Host-sequenced I2C controller program on the ISS against the independent I2C
target (bus.py) and the UM10204 timing checker."""

import pytest

from .bus import I2cTarget, i2c_timing
from .harness import load, run

SCL, SDA = 6, 7
START, STOP, WR, RD_ACK, RD_NACK = [0x00], [0x40], 0xC0, 0x80, 0xC0
ADDR = 0x50


def i2c_run(cmds, div, stretch=0, rise=0, nreply=None, addr=ADDR, preload=None):
    """cmds: host byte stream. Returns (target, replies, scl wave, sda wave).
    rise: clocks for a released line to reach high (pull-up RC, crude)."""
    eng, _ = load("i2c_ctrl", div=div)
    tgt = I2cTarget(addr, stretch=stretch)
    if preload:
        for k, v in preload.items():
            tgt.mem[k] = v
    t_low, t_sda = [False], [False]          # target drive, registered (from last cycle)
    hi = {SCL: 0, SDA: 0}                    # clocks each line has been released
    scl_w, sda_w, got = [], [], []
    q = list(cmds)

    def wires(cycle, d):
        lv = {}
        for pin, other in ((SCL, t_low[0]), (SDA, t_sda[0])):
            low = d[pin] == 0 or other
            hi[pin] = 0 if low else hi[pin] + 1
            lv[pin] = int(not low and hi[pin] > rise)
        scl_w.append(lv[SCL])
        sda_w.append(lv[SDA])
        t_low[0], t_sda[0] = tgt.step(lv[SCL], lv[SDA])
        return (lv[SCL] << SCL) | (lv[SDA] << SDA) | 0x3F   # other pins released: pulled up

    def host(e):
        if q and e.host_write(q[0]):
            q.pop(0)
        if (b := e.host_read()) is not None:
            got.append(b)

    n = nreply if nreply is not None else 0
    run(eng, 2_000_000, wires, host=host,
        until=lambda e: not q and len(got) >= n and not e.tx_fifo and e.stalled and e.pc == 2)
    for _ in range(40 * div):                # let the last STOP finish
        eng.clock(wires(eng.cycle, eng.drive()))
    return tgt, got, scl_w, sda_w


def write_cmds(reg, data):
    c = START + [WR, ADDR << 1, WR, reg]
    for b in data:
        c += [WR, b]
    return c + STOP


def read_cmds(reg, n):
    c = START + [WR, ADDR << 1, WR, reg] + START + [WR, (ADDR << 1) | 1]
    for i in range(n):
        c += [RD_NACK if i == n - 1 else RD_ACK, 0xFF]
    return c + STOP


@pytest.mark.parametrize("mode,div", [(400e3, 30), (100e3, 120)])
@pytest.mark.parametrize("stretch", [0, 200])
def test_i2c_write_then_read(mode, div, stretch):
    data = [0xDE, 0xAD, 0x5A]
    tgt, got, scl, sda = i2c_run(write_cmds(0x10, data), div, stretch, nreply=2 * (2 + len(data)))
    assert list(tgt.mem[0x10:0x13]) == data
    assert tgt.log == ["S", ("A", ADDR, 0, 1), ("W", 0x10)] + [("W", b) for b in data] + ["P"]
    assert got[1::2] == [0] * (2 + len(data))            # every byte ACKed
    problems, stats = i2c_timing(scl, sda, mode)
    assert problems == [], stats

    # read back with a repeated START
    tgt2, got2, scl, sda = i2c_run(read_cmds(0x10, 3), div, stretch, nreply=2 * 6,
                                   preload={0x10 + i: b for i, b in enumerate(data)})
    assert tgt2.log == ["S", ("A", ADDR, 0, 1), ("W", 0x10), "S", ("A", ADDR, 1, 1),
                        ("R", 0xDE, 0), ("R", 0xAD, 0), ("R", 0x5A, 1), "P"]
    assert got2[6::2] == data                            # data bytes as seen on SDA
    assert got2[7::2] == [0, 0, 1]                       # we sent ACK, ACK, NACK
    problems, stats = i2c_timing(scl, sda, mode)
    assert problems == [], stats


def test_i2c_address_nack():
    tgt, got, scl, sda = i2c_run(START + [WR, 0x21 << 1] + STOP, 30, nreply=2)
    assert got == [0x21 << 1, 1]                         # NACK reported to the host
    assert tgt.log == ["S", ("A", 0x21, 0, 0), "P"]


def test_i2c_slow_rise_stretches_high_time():
    """A slow pull-up delays when SCL is *seen* high; the high time is counted from
    then, so t_HIGH still meets Fast-mode limits (rise = 300 ns ~ 18 clocks)."""
    tgt, got, scl, sda = i2c_run(write_cmds(0x00, [0x42]), 30, rise=18, nreply=6)
    assert tgt.mem[0] == 0x42
    problems, stats = i2c_timing(scl, sda, 400e3)
    assert problems == [], stats
    assert stats["f_scl_max"] <= 400e3


def test_i2c_rate():
    _, _, scl, sda = i2c_run(write_cmds(0x00, [0x01]), 30, nreply=6)
    _, stats = i2c_timing(scl, sda, 400e3)
    assert 380e3 < stats["f_scl_max"] <= 400e3
    _, _, scl, sda = i2c_run(write_cmds(0x00, [0x01]), 120, nreply=6)
    _, stats = i2c_timing(scl, sda, 100e3)
    assert 95e3 < stats["f_scl_max"] <= 100e3
