"""Assembler for the protocol engine (docs/isa.md draft v0).

Syntax, one instruction per line:
    [label:] mnemonic operands [side 0|1] [[delay]]   ; comment
Directives: .div N  .side Pn  .jmppin Pn  .od Pn, ...  .shift_in left|right
            .shift_out left|right

Usage: python asm.py prog.pasm   -> prints address, hex and source
"""

import re
import sys

try:
    from .iss import Config, Program, DEPTH
except ImportError:                      # run as a script
    from iss import Config, Program, DEPTH


class AsmError(Exception):
    pass


JMP_COND = {None: 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!pin": 7}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3}
OUT_DST = {"pins": 0, "oe": 1, "x": 2, "y": 3}
MOV_DST = {"x": 0, "y": 1, "isr": 2, "osr": 3, "pins": 4, "oe": 5}
MOV_SRC = {"x": 0, "y": 1, "isr": 2, "osr": 3, "pins": 4, "null": 5}
SET_DST = {"x": 0, "y": 1, "pins": 2, "oe": 3}
SYS = {"nop": 0x00, "halt": 0x01}


def _num(tok, lo, hi, what):
    try:
        v = int(tok, 0)
    except (TypeError, ValueError):
        raise AsmError(f"{what}: expected a number, got {tok!r}")
    if not lo <= v <= hi:
        raise AsmError(f"{what} {v} out of range {lo}..{hi}")
    return v


def _pin(tok):
    m = re.fullmatch(r"[pP]([0-7])", tok or "")
    if not m:
        raise AsmError(f"expected a pin P0-P7, got {tok!r}")
    return int(m.group(1))


def _expect(toks, n, form):
    if len(toks) != n:
        raise AsmError(f"expected: {form}")


def assemble(src: str) -> Program:
    cfg = Config()
    lines = []                       # (lineno, text, tokens, side, delay)
    labels = {}
    for lineno, raw in enumerate(src.splitlines(), 1):
        text = raw.split(";", 1)[0].strip()
        try:
            while (m := re.match(r"([A-Za-z_]\w*)\s*:\s*", text)):
                name = m.group(1)
                if name in labels:
                    raise AsmError(f"label {name!r} defined twice")
                labels[name] = len(lines)
                text = text[m.end():]
            if not text:
                continue
            if text.startswith("."):
                _directive(cfg, text)
                continue
            delay = 0
            m = re.search(r"\[\s*([^\]]*)\]\s*$", text)
            if m:
                delay = _num(m.group(1), 0, 7, "delay")
                text = text[:m.start()].strip()
            side = 0
            m = re.search(r"\bside\s+(\S+)\s*$", text)
            if m:
                side = 2 | _num(m.group(1), 0, 1, "side-set value")
                text = text[:m.start()].strip()
            toks = [t for t in re.split(r"[\s,]+", text) if t]
            lines.append((lineno, raw.strip(), toks, side, delay))
        except AsmError as e:
            raise AsmError(f"line {lineno}: {e}  |  {raw.strip()}") from None

    if len(lines) > DEPTH:
        raise AsmError(f"program has {len(lines)} instructions; only {DEPTH} slots")

    words = []
    for lineno, raw, toks, side, delay in lines:
        try:
            operand, op = _encode(toks, labels)
        except AsmError as e:
            raise AsmError(f"line {lineno}: {e}  |  {raw}") from None
        words.append((op << 13) | (side << 11) | (delay << 8) | operand)
    return Program(words, cfg, labels)


def _directive(cfg, text):
    toks = [t for t in re.split(r"[\s,]+", text) if t]
    d, args = toks[0].lower(), toks[1:]
    if d == ".div":
        _expect(args, 1, ".div N")
        cfg.div = _num(args[0], 1, 65535, "divider")
    elif d == ".side":
        _expect(args, 1, ".side Pn")
        cfg.side_pin = _pin(args[0])
    elif d == ".jmppin":
        _expect(args, 1, ".jmppin Pn")
        cfg.jmp_pin = _pin(args[0])
    elif d == ".od":
        if not args:
            raise AsmError("expected: .od Pn, ...")
        for a in args:
            cfg.od_mask |= 1 << _pin(a)
    elif d in (".shift_in", ".shift_out"):
        _expect(args, 1, f"{d} left|right")
        if args[0] not in ("left", "right"):
            raise AsmError(f"{d}: expected left or right, got {args[0]!r}")
        setattr(cfg, "in_right" if d == ".shift_in" else "out_right", args[0] == "right")
    else:
        raise AsmError(f"unknown directive {d}")


def _target(tok, labels):
    if tok in labels:
        return labels[tok]
    if tok and re.fullmatch(r"\d+|0x[0-9a-fA-F]+", tok):
        return _num(tok, 0, DEPTH - 1, "jump address")
    raise AsmError(f"undefined label {tok!r}")


def _encode(toks, labels):
    """Returns (operand, op)."""
    mn, args = toks[0].lower(), [t.lower() if not t in labels else t for t in toks[1:]]

    if mn == "jmp":
        if len(args) == 1:
            cond, tgt = None, args[0]
        elif len(args) == 2 and args[0] in JMP_COND:
            cond, tgt = args
        else:
            raise AsmError("expected: jmp [!x|x--|!y|y--|x!=y|pin|!pin] target")
        return (JMP_COND[cond] << 5) | _target(tgt, labels), 0b000

    if mn == "wait":
        _expect(args, 2, "wait 0|1 Pn")
        return (_num(args[0], 0, 1, "wait polarity") << 7) | _pin(args[1]), 0b001

    if mn in ("in", "out"):
        table = IN_SRC if mn == "in" else OUT_DST
        if not args or args[0] not in table:
            raise AsmError(f"{mn}: first operand must be one of {', '.join(table)}")
        field = table[args[0]]
        if args[0] in ("pins", "oe"):
            _expect(args, 3, f"{mn} {args[0]} Pn, count")
            base = _pin(args[1])
        else:
            _expect(args, 2, f"{mn} {args[0]}, count")
            base = 0
        count = _num(args[-1], 1, 8, "bit count")
        return (field << 6) | (base << 3) | (count & 7), 0b010 if mn == "in" else 0b011

    if mn == "pull":
        _expect(args, 0, "pull")
        return 0x80, 0b100
    if mn == "push":
        if args == []:
            return 0x40, 0b100
        if args == ["nb"]:
            return 0x00, 0b100
        raise AsmError("expected: push [nb]")

    if mn == "mov":
        _expect(args, 2, "mov dst, [~|::]src")
        dst, src = args
        mop = 0
        if src.startswith("~"):
            mop, src = 1, src[1:]
        elif src.startswith("::"):
            mop, src = 2, src[2:]
        if dst not in MOV_DST:
            raise AsmError(f"mov: bad destination {dst!r}")
        if src not in MOV_SRC:
            raise AsmError(f"mov: bad source {src!r}")
        return (MOV_DST[dst] << 5) | (mop << 3) | MOV_SRC[src], 0b101

    if mn == "set":
        if not args or args[0] not in SET_DST:
            raise AsmError("set: destination must be x, y, pins or oe")
        if args[0] in ("x", "y"):
            _expect(args, 2, f"set {args[0]}, 0..63")
            return (SET_DST[args[0]] << 6) | _num(args[1], 0, 63, "set immediate"), 0b110
        _expect(args, 3, f"set {args[0]} Pn, 0|1")
        return (SET_DST[args[0]] << 6) | (_pin(args[1]) << 3) | _num(args[2], 0, 1, "pin value"), 0b110

    if mn in SYS:
        _expect(args, 0, mn)
        return SYS[mn], 0b111
    if mn == "flag":
        if args == ["clr"]:
            return 0x02, 0b111
        if args == ["set"]:
            return 0x03, 0b111
        raise AsmError("expected: flag set|clr")

    raise AsmError(f"unknown instruction {toks[0]!r}")


def config_bytes(cfg: Config):
    """The 4-byte WRITE_CFG block (docs/interfaces.md §4)."""
    return [cfg.div >> 8 & 0xFF, cfg.div & 0xFF,
            cfg.side_pin << 5 | cfg.jmp_pin << 2 | int(cfg.in_right) << 1 | int(cfg.out_right),
            cfg.od_mask & 0xFF]


def config_from_bytes(b):
    return Config(div=b[0] << 8 | b[1], side_pin=b[2] >> 5, jmp_pin=b[2] >> 2 & 7,
                  in_right=bool(b[2] >> 1 & 1), out_right=bool(b[2] & 1), od_mask=b[3])


def listing(prog: Program, src: str):
    srclines = [l for l in src.splitlines()
                if (t := re.sub(r"^\s*([A-Za-z_]\w*\s*:\s*)*", "", l.split(";", 1)[0]).strip())
                and not t.startswith(".")]
    return "\n".join(f"{i:2d}  {w:04X}  {s.strip()}" for i, (w, s) in enumerate(zip(prog.words, srclines)))


if __name__ == "__main__":
    text = open(sys.argv[1]).read()
    try:
        p = assemble(text)
    except AsmError as e:
        sys.exit(f"{sys.argv[1]}: {e}")
    print(p.config)
    print(listing(p, text))
    hexs = lambda bs: " ".join(f"{b:02X}" for b in bs)
    print("host frames:")
    print("  WRITE_PROG ", hexs([0x01, 0x00] + [b for w in p.words for b in (w >> 8, w & 0xFF)]))
    print("  WRITE_CFG  ", hexs([0x02] + config_bytes(p.config)))
    print("  START      ", "03")
