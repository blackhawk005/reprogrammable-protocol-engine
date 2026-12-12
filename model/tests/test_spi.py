"""SPI mode-0 controller program on the ISS against the independent SPI target."""

import random

import pytest

from .bus import F_CLK, SpiTarget
from .harness import feeder, load, run

SCLK, MOSI, MISO, CS = 2, 3, 4, 5


def spi_run(div, delay, n=6, seed=3):
    rng = random.Random(seed)
    sent = [rng.randrange(256) for _ in range(n)]
    replies = [rng.randrange(256) for _ in range(n)]
    eng, _ = load("spi_mode0", div=div)
    tgt = SpiTarget(replies, delay=delay)
    got = []

    def wires(cycle, d):
        sclk, mosi = d[SCLK] or 0, d[MOSI] or 0
        cs = 1 if d[CS] is None else d[CS]
        miso = tgt.step(cycle, sclk, mosi, cs)
        return (miso << MISO) | (sclk << SCLK) | (mosi << MOSI) | (cs << CS)

    def host(e):
        if (b := e.host_read()) is not None:
            got.append(b)

    feed = feeder(sent)
    run(eng, n * 60 * div + 200, wires, host=lambda e: (feed(e), host(e)))
    return sent, replies, tgt, got


@pytest.mark.parametrize("div,mhz", [(15, 1.0), (3, 5.0)])
def test_spi_mode0(div, mhz):
    sent, replies, tgt, got = spi_run(div, delay=1)
    assert tgt.problems == []
    assert tgt.received == sent            # MOSI, checked by the target
    assert got == replies                  # MISO, as the engine pushed it to the host
    period = [b - a for a, b in zip(tgt.sclk_rise, tgt.sclk_rise[1:])]
    assert min(period) == 4 * div          # within a byte; between bytes is longer
    assert abs(F_CLK / min(period) / 1e6 - mhz) < 1e-9


@pytest.mark.parametrize("div,delay,ok", [
    (3, 3, True), (3, 4, False),           # limit: delay <= 2*DIV - 3 whole clocks
    (2, 1, True), (2, 2, False),
    (1, 0, False),                         # DIV = 1 fails even with a zero-delay target
])
def test_spi_miso_latency_limit(div, delay, ok):
    """isa.md §5: MISO must settle within (2*DIV - 2) clocks of our falling edge.
    A target that responds within (k, k+1] clocks after seeing the edge passes iff
    k <= 2*DIV - 3."""
    sent, replies, tgt, got = spi_run(div, delay)
    assert tgt.received == sent
    assert (got == replies) is ok


@pytest.mark.parametrize("div", [15, 3])
def test_spi_burst_holds_cs(div):
    """Multi-byte transfer under one CS_N (e.g. a register read: command, then data)."""
    rng = random.Random(9)
    frames = [[rng.randrange(256) for _ in range(n)] for n in (1, 3, 2)]
    replies = [rng.randrange(256) for _ in range(6)]
    eng, _ = load("spi_burst", div=div)
    tgt = SpiTarget(replies, delay=1)
    got, cs_falls, prev = [], [], [1]

    def wires(cycle, d):
        sclk, mosi = d[SCLK] or 0, d[MOSI] or 0
        cs = 1 if d[CS] is None else d[CS]
        if prev[0] and not cs:
            cs_falls.append(cycle)
        prev[0] = cs
        miso = tgt.step(cycle, sclk, mosi, cs)
        return (miso << MISO) | (sclk << SCLK) | (mosi << MOSI) | (cs << CS)

    stream = []
    for f in frames:
        stream += [len(f) - 1] + f
    feed = feeder(stream)

    def host(e):
        feed(e)
        if (b := e.host_read()) is not None:
            got.append(b)

    run(eng, 80 * div * 10, wires, host=host)
    assert tgt.problems == []
    assert tgt.received == sum(frames, [])
    assert got == replies
    assert len(cs_falls) == len(frames)            # one CS_N assertion per frame
