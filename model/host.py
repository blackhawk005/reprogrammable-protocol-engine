"""Transaction-level model of the host SPI interface (docs/interfaces.md).

frame(mosi_bytes) -> miso_bytes runs one CS_N-low frame against an Engine. Commands
act between clock edges (no SPI bit timing here); the RTL host interface is checked
against this model at the frame level, and its bit timing against interfaces.md §5.
"""

try:
    from .asm import config_from_bytes
    from .iss import DEPTH, FIFO_DEPTH, HALT_HOST, HALT_PROG, HALT_ILLEGAL, Engine
except ImportError:
    from asm import config_from_bytes
    from iss import DEPTH, FIFO_DEPTH, HALT_HOST, HALT_PROG, HALT_ILLEGAL, Engine

STATUS, WRITE_PROG, WRITE_CFG, START, HALT, SOFT_RESET, CLEAR_ERR, READ_PROG, READ_DEBUG = range(9)
TX_WRITE, RX_READ = 0x10, 0x20


def status_byte(e: Engine):
    return (e.running << 7 | e.prog_valid << 6 | e.flag << 5 | e.rx_ovf << 4 | e.cmd_err << 3
            | (e.state == HALT_ILLEGAL) << 2 | (e.state == HALT_PROG) << 1 | bool(e.rx_fifo))


def fifo_byte(e: Engine):
    return (FIFO_DEPTH - len(e.tx_fifo)) << 4 | len(e.rx_fifo)


class HostPort:
    def __init__(self, eng: Engine):
        self.e = eng

    def frame(self, mosi):
        e = self.e
        if not mosi:
            return []
        miso = [status_byte(e)]                  # latched at CS_N fall
        cmd, args = mosi[0], list(mosi[1:])
        halted = not e.running

        def refuse():
            e.cmd_err = 1

        if cmd == STATUS:
            miso += [fifo_byte(e)] + [0] * (len(args) - 1) if args else []
        elif cmd == WRITE_PROG:
            if not halted:
                refuse()
            elif args:
                a = args[0] % DEPTH
                for hi, lo in zip(args[1::2], args[2::2]):
                    e.mem[a] = hi << 8 | lo
                    e.prog_valid = True
                    a = (a + 1) % DEPTH
            miso += [0] * len(args)
        elif cmd == WRITE_CFG:
            if not halted:
                refuse()
            elif len(args) >= 4:
                e.cfg = config_from_bytes(args[:4])
            miso += [0] * len(args)
        elif cmd == START:
            if halted and e.prog_valid:
                e.start()
            else:
                refuse()
        elif cmd == HALT:
            e.halt()
        elif cmd == SOFT_RESET:
            e.reset(soft=True)
        elif cmd == CLEAR_ERR:
            e.rx_ovf = e.cmd_err = 0
            if e.state == HALT_ILLEGAL:
                e.state = HALT_HOST                # cause cleared; PC kept in halt_pc
        elif cmd == READ_PROG:
            if not halted:
                refuse()
                miso += [0] * len(args)
            elif args:
                a, out = args[0] % DEPTH, [0]          # streams hi, lo, hi, ... per byte
                while len(out) < len(args):
                    w = e.mem[a] or 0                  # unwritten memory: unknown, shown as 0
                    out += [w >> 8, w & 0xFF]
                    a = (a + 1) % DEPTH
                miso += out[:len(args)]
        elif cmd == READ_DEBUG:
            pc = e.pc if e.running else e.halt_pc if e.state in (HALT_ILLEGAL, HALT_PROG, HALT_HOST) else e.pc
            regs = [e.state, pc, e.x, e.y, e.isr, e.osr, e.out, e.oe]
            miso += (regs + [0] * len(args))[:len(args)]
        elif cmd == TX_WRITE:
            for b in args:
                if not e.host_write(b):
                    refuse()
            miso += [0] * len(args)
        elif cmd == RX_READ:
            for _ in args:
                b = e.host_read()
                miso.append(0 if b is None else b)
        else:
            refuse()
        return (miso + [0] * len(mosi))[:len(mosi)]     # one MISO byte per MOSI byte

    def load(self, prog, cfg_bytes):
        words = []
        for w in prog.words:
            words += [w >> 8, w & 0xFF]
        self.frame([WRITE_PROG, 0] + words)
        self.frame([WRITE_CFG] + cfg_bytes)
