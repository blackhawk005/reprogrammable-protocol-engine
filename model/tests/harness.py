"""Glue between the ISS and the bus models: resolves the wires each clock."""

import dataclasses
from pathlib import Path

from model.asm import assemble
from model.iss import Engine

PROGRAMS = Path(__file__).resolve().parent.parent / "programs"


def load(name, **cfg):
    """Assemble programs/<name>.pasm, apply config overrides (e.g. div=781), start."""
    prog = assemble((PROGRAMS / f"{name}.pasm").read_text())
    prog.config = dataclasses.replace(prog.config, **cfg)
    eng = Engine()
    eng.load(prog)
    eng.start()
    return eng, prog


def run(eng, cycles, wires, host=None, until=None):
    """wires(cycle, drive) -> 8-bit pad value for the cycle after the last edge.
    drive: pin -> 0/1 or None (released). host(eng) runs once per cycle."""
    for _ in range(cycles):
        if host:
            host(eng)
        eng.clock(wires(eng.cycle, eng.drive()))
        if until and until(eng):
            return True
    return False


def feeder(data):
    """Host model: writes the bytes in order whenever the TX FIFO has room."""
    q = list(data)

    def host(eng):
        if q and eng.host_write(q[0]):
            q.pop(0)
    host.pending = q
    return host
