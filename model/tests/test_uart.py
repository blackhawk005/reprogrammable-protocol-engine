"""UART TX and RX programs on the ISS against the independent UART models in bus.py."""

import random

import pytest

from .bus import F_CLK, UartSource, uart_decode
from .harness import feeder, load, run

RATES = [(115200, 65), (9600, 781)]          # nominal baud, .div


@pytest.mark.parametrize("baud,div", RATES)
def test_uart_tx(baud, div):
    data = [0x55, 0x00, 0xFF, 0xA3] if baud > 10000 else [0xA3, 0x5C]
    eng, _ = load("uart_tx", div=div)
    wave = []

    def wires(cycle, drive):
        v = 1 if drive[0] is None else drive[0]     # pull-up while not driven
        wave.append(v)
        return v

    t_bit = F_CLK / baud
    run(eng, int((len(data) * 10 + 4) * t_bit), wires, host=feeder(data))
    got, problems, widths = uart_decode(wave, baud)
    assert problems == [] and got == data
    # every single-bit level run is within 0.5 % of the nominal bit time
    singles = [w for w in widths if w < 1.5 * t_bit]
    assert singles and all(abs(w / t_bit - 1) < 0.005 for w in singles)
    assert eng.drive()[0] == 1                      # idles high, driven


def rx_run(data, baud, div, err=0.0, offset=0.0, gap_bits=0.0, stop_bit=1, read=True):
    eng, _ = load("uart_rx", div=div)
    src = UartSource(data, baud, err=err, offset=offset, gap_bits=gap_bits, stop_bit=stop_bit)
    got = []

    def host(e):
        if read and (b := e.host_read()) is not None:
            got.append(b)

    run(eng, int(src.end), lambda c, d: src.level(c) << 1, host=host)
    return eng, got


@pytest.mark.parametrize("baud,div", RATES)
def test_uart_rx(baud, div):
    rng = random.Random(1)
    data = [rng.randrange(256) for _ in range(8 if baud > 10000 else 3)]
    eng, got = rx_run(data, baud, div, offset=rng.random() * 100)
    assert got == data and eng.flag == 0 and eng.rx_ovf == 0


def test_uart_rx_framing_error_sets_flag():
    eng, got = rx_run([0x3C], 115200, 65, stop_bit=0)
    assert got == [0x3C] and eng.flag == 1


def test_uart_rx_overflow_drops_and_flags():
    eng, _ = rx_run(list(range(10)), 115200, 65, gap_bits=1, read=False)
    assert [eng.host_read() for _ in range(9)] == list(range(8)) + [None]
    assert eng.rx_ovf == 1


def rx_ok(err, trials=6, nbytes=6):
    rng = random.Random(int(err * 1e4) + 7)
    for t in range(trials):
        data = [rng.randrange(256) for _ in range(nbytes)] + [0x00, 0xFF]
        eng, got = rx_run(data, 115200, 65, err=err, offset=rng.random() * 520)
        if got != data or eng.flag:
            return False
    return True


@pytest.mark.parametrize("err", [-0.025, -0.01, 0.0, 0.01, 0.025])
def test_uart_rx_tolerance_back_to_back(err):
    """Contract claim: +/-2.5 % sender rate error, back-to-back frames (one stop bit).
    err is the sender's rate error relative to nominal 115,200."""
    assert rx_ok(err)


@pytest.mark.parametrize("err,ok", [(-0.05, True), (-0.065, False), (0.035, False)])
def test_uart_rx_measured_limits(err, ok):
    """Measured margins (see capabilities.md): about -5.9 % / +2.8 %. Fast senders are
    limited because the program is back in WAIT only at 9.75 bit-times."""
    assert rx_ok(err) is ok
