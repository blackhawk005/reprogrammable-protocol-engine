"""Host SPI interface model (docs/interfaces.md) driving whole sessions."""

from model.asm import assemble, config_bytes
from model.host import (CLEAR_ERR, HALT, READ_DEBUG, READ_PROG, RX_READ, SOFT_RESET, START,
                        STATUS, TX_WRITE, WRITE_CFG, WRITE_PROG, HostPort)
from model.iss import Config, Engine

from .bus import uart_decode
from .harness import PROGRAMS


def uart_tx_session():
    prog = assemble((PROGRAMS / "uart_tx.pasm").read_text())
    eng = Engine()
    h = HostPort(eng)
    h.load(prog, config_bytes(prog.config))
    return prog, eng, h


def test_config_bytes_round_trip():
    from model.asm import config_from_bytes
    c = Config(div=781, side_pin=6, jmp_pin=7, od_mask=0xC0, in_right=False, out_right=True)
    assert config_from_bytes(config_bytes(c)) == c
    assert config_bytes(c) == [0x03, 0x0D, 0b110_111_0_1, 0xC0]


def test_load_readback_start_and_send():
    prog, eng, h = uart_tx_session()
    n = len(prog.words)
    back = h.frame([READ_PROG, 0] + [0] * (2 * n))[2:]
    assert [back[i] << 8 | back[i + 1] for i in range(0, 2 * n, 2)] == prog.words
    st = h.frame([STATUS, 0])
    assert st[0] & 0x40 and not st[0] & 0x80          # PROG_VALID, not running
    assert st[1] == 0x80                               # 8 TX free, 0 RX
    h.frame([START])
    assert h.frame([STATUS, 0])[0] & 0x80
    h.frame([TX_WRITE, 0x48, 0x69])
    wave = []
    for _ in range(25 * 520):
        d = eng.drive()[0]
        wave.append(1 if d is None else d)
        eng.clock(wave[-1])
    assert uart_decode(wave, 115200)[0] == [0x48, 0x69]


def test_writes_refused_while_running():
    prog, eng, h = uart_tx_session()
    h.frame([START])
    h.frame([WRITE_PROG, 0, 0xE0, 0x01])
    h.frame([WRITE_CFG, 0, 1, 0, 0])
    assert eng.mem[0] == prog.words[0] and eng.cfg.div == 65
    assert h.frame([STATUS])[0] & 0x08                 # CMD_ERR
    h.frame([CLEAR_ERR])
    assert not h.frame([STATUS])[0] & 0x08


def test_start_without_program_refused():
    eng = Engine()
    h = HostPort(eng)
    h.frame([START])
    assert not eng.running and eng.cmd_err


def test_tx_overflow_sets_cmd_err():
    _, eng, h = uart_tx_session()
    h.frame([TX_WRITE] + list(range(9)))
    assert eng.cmd_err and len(eng.tx_fifo) == 8


def test_illegal_reported_with_pc():
    eng = Engine()
    h = HostPort(eng)
    h.frame([WRITE_PROG, 0, 0xE0, 0x00, 0xE0, 0x00, 0xE0, 0x7F])   # nop, nop, illegal
    h.frame([START])
    for _ in range(10):
        eng.clock(0)
    st = h.frame([STATUS])[0]
    assert st & 0x04 and not st & 0x80
    dbg = h.frame([READ_DEBUG] + [0] * 8)[1:]
    assert dbg[0] == 3 and dbg[1] == 2                 # cause illegal, PC 2


def test_soft_reset_keeps_program_and_config():
    prog, eng, h = uart_tx_session()
    h.frame([START])
    for _ in range(50):
        eng.clock(1)
    h.frame([HALT])
    h.frame([SOFT_RESET])
    assert eng.pad_oe() == 0 and eng.prog_valid and eng.cfg.div == 65
    h.frame([START])
    assert eng.running


def test_rx_read_returns_fifo_then_zero():
    eng = Engine()
    h = HostPort(eng)
    eng.rx_fifo += [0x11, 0x22]
    assert h.frame([STATUS, 0])[1] == 0x82
    assert h.frame([RX_READ, 0, 0, 0])[1:] == [0x11, 0x22, 0x00]
