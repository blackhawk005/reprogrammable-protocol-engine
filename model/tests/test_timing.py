"""Checks of the ISA timing contract (docs/isa.md §2) on small programs."""

import pytest

from model.asm import AsmError, assemble
from model.iss import HALT_ILLEGAL, HALT_PROG, Engine
from .harness import PROGRAMS


def make(src, **start):
    eng = Engine()
    eng.load(assemble(src))
    eng.start()
    return eng


def edges_until(eng, cond, pads=lambda c: 0, limit=10_000):
    for _ in range(limit):
        eng.clock(pads(eng.cycle))
        if cond(eng):
            return eng.cycle
    raise AssertionError("condition never met")


def test_worked_encoding():
    assert assemble("set pins P0, 1").words == [0xC081]
    assert assemble("set pins P0, 0").words == [0xC080]


def test_uart_tx_listing_matches_isa_doc():
    words = assemble((PROGRAMS / "uart_tx.pasm").read_text()).words
    assert words == [0xC081, 0xC0C1, 0x8080, 0xC007, 0xC780, 0x6601, 0x0045, 0xC781, 0x0002]


@pytest.mark.parametrize("div,delay", [(1, 0), (1, 3), (4, 0), (5, 2), (7, 7)])
def test_instruction_period_is_1_plus_delay_ticks(div, delay):
    eng = make(f".div {div}\nloop: set pins P0, 1 [{delay}]\nset pins P0, 0 [{delay}]\njmp loop")
    t = []
    prev = eng.out & 1
    for _ in range(40 * div * (delay + 1)):
        eng.clock(0)
        if (eng.out & 1) != prev:
            t.append(eng.cycle)
            prev = eng.out & 1
    gaps = [b - a for a, b in zip(t, t[1:])]
    period = (1 + delay) * div
    # set 1 -> set 0 is one instruction; set 0 -> jmp -> set 1 is two
    assert gaps[0::2] == [period] * len(gaps[0::2]) or gaps[1::2] == [period] * len(gaps[1::2])
    assert sorted(set(gaps)) == [period, period + div]


@pytest.mark.parametrize("div", [1, 5, 13])
def test_wait_sees_pad_two_edges_late_and_restarts_divider(div):
    """Rule 5 and 6: the pad goes high in the cycle before edge k0+1; WAIT completes at
    edge k0+3 for any DIV; the next instruction issues DIV clocks later."""
    eng = make(f".div {div}\nwait 1 P1\nset pins P0, 1\nhalt")
    k0 = 101
    done = edges_until(eng, lambda e: e.pc == 1, pads=lambda c: 0b10 if c >= k0 else 0)
    assert done == k0 + 3
    seen = edges_until(eng, lambda e: e.out & 1)
    assert seen == k0 + 3 + div


def test_loopback_latency_is_three_edges():
    """Rule 7: a pin driven at commit edge E is seen by an instruction committing at E+3."""
    eng = make("set oe P0, 1\nset pins P0, 1\nwait 1 P0\nhalt")
    pad = lambda c: eng.pad_out() & eng.pad_oe()   # wire = our own drive, zero delay
    e_drive = edges_until(eng, lambda e: e.out & 1, pads=pad)
    e_wait = edges_until(eng, lambda e: e.pc == 3, pads=pad)
    assert e_wait == e_drive + 3


def test_open_drain_pad_mapping():
    eng = make(".od P1\nset oe P0, 1\nset oe P1, 1\nset pins P0, 1\nset pins P1, 1\nset pins P1, 0\nhalt")
    seen = []
    for _ in range(6):
        eng.clock(0)
        seen.append(eng.drive())
    after_oe = seen[1]
    assert after_oe[0] == 0 and after_oe[1] == 0        # push-pull drives OUT=0; OD drives low
    assert seen[3][0] == 1 and seen[3][1] is None        # OD with OUT=1: released
    assert seen[4][1] == 0                               # OD with OUT=0: driven low
    assert eng.drive()[2] is None                        # never enabled: input


def test_reset_releases_all_pins():
    eng = Engine()
    assert eng.pad_oe() == 0 and not eng.running


def test_side_set_wins_over_instruction():
    eng = make(".side P0\nset pins P0, 1 side 0\nhalt")
    eng.clock(0)
    assert eng.out & 1 == 0


def test_pull_stall_restarts_divider():
    eng = make(".div 10\npull\nset pins P0, 1\nhalt")
    for _ in range(57):
        eng.clock(0)
    assert eng.stalled
    eng.host_write(0xAB)
    done = edges_until(eng, lambda e: e.pc == 1)
    assert eng.osr == 0xAB and done == 58          # FIFO write visible at the next edge
    assert edges_until(eng, lambda e: e.out & 1) == done + 10


def test_halt_and_illegal():
    eng = make("nop\nhalt")
    edges_until(eng, lambda e: not e.running)
    assert eng.state == HALT_PROG and eng.halt_pc == 1
    eng = Engine()
    eng.load(assemble("nop") .__class__([0xE000, 0xE0FF]))
    eng.start()
    edges_until(eng, lambda e: not e.running)
    assert eng.state == HALT_ILLEGAL and eng.halt_pc == 1


def test_start_without_program_is_refused():
    with pytest.raises(RuntimeError):
        Engine().start()


@pytest.mark.parametrize("src,msg", [
    ("jmp nowhere", "undefined label"),
    ("set x, 64", "out of range"),
    ("nop [8]", "out of range"),
    ("out pins P8, 1", "pin"),
    ("in pins P0, 9", "out of range"),
    ("frob x", "unknown instruction"),
    ("a: nop\na: nop", "defined twice"),
    ("nop\n" * 33, "only 32 slots"),
])
def test_assembler_errors(src, msg):
    with pytest.raises(AsmError, match=msg):
        assemble(src)


def test_push_nb_on_full_fifo_drops_clears_isr_and_flags():
    eng = make("set x, 5\nin x, 8\npush nb\nhalt")
    eng.rx_fifo += [0xAA] * 8                       # full (depth 8)
    edges_until(eng, lambda e: not e.running)
    assert eng.rx_fifo == [0xAA] * 8 and eng.isr == 0 and eng.rx_ovf == 1


def test_push_blocking_on_full_fifo_stalls_until_room():
    eng = make("set x, 5\nin x, 8\npush\nhalt")
    eng.rx_fifo += [0xAA] * 8
    for _ in range(20):
        eng.clock(0)
    assert eng.running and eng.stalled and eng.isr == 5
    eng.host_read()
    edges_until(eng, lambda e: not e.running)
    assert eng.rx_fifo[-1] == 5 and eng.rx_ovf == 0
