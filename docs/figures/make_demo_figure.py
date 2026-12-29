"""Draw docs/figures/demo.svg from the pin levels recorded by the RTL demo test.

    cd test && DEMO_WAVES=/tmp/demo_waves.json make TESTCASE=test_demo_one_chip_three_protocols
    python docs/figures/make_demo_figure.py /tmp/demo_waves.json docs/figures/demo.svg

Every bit label is decoded from the recorded levels, not typed in, so the figure can
only show what the simulated chip actually put on its pins.
"""
import json
import sys

T_NS = 1e9 / 60e6                     # one clock at 60 MHz
W, LEFT, RIGHT = 960, 120, 24
INK, MUTED, GRID, BG = "#1f2328", "#59636e", "#d1d9e0", "#ffffff"
FONT = "font-family='-apple-system,Segoe UI,Helvetica,Arial,sans-serif'"


def load(path):
    d = json.load(open(path))
    lv = bytes.fromhex(d["levels"])
    assert d["cycles"] == list(range(d["cycles"][0], d["cycles"][0] + len(lv))), "gap in record"
    c0 = d["cycles"][0]
    sig = {name: [(v >> bit) & 1 for v in lv] for name, bit in d["pins"].items()}
    marks = [(c - c0, name) for c, name in d["marks"]]
    return sig, marks, len(lv)


def first(xs, i0, pred):
    for i in range(i0, len(xs)):
        if pred(i):
            return i
    raise ValueError("pattern not found")


def rises(x, a, b):
    return [i for i in range(a + 1, b) if x[i - 1] == 0 and x[i] == 1]


class Svg:
    def __init__(self):
        self.out, self.y = [], 0

    def text(self, x, y, s, size=13, fill=INK, anchor="start", weight="normal"):
        s = s.replace("&", "&amp;").replace("<", "&lt;")
        self.out.append(f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' fill='{fill}' "
                        f"text-anchor='{anchor}' font-weight='{weight}' {FONT}>{s}</text>")

    def line(self, x1, y1, x2, y2, stroke=GRID, w=1, dash=""):
        d = f" stroke-dasharray='{dash}'" if dash else ""
        self.out.append(f"<line x1='{x1:.1f}' y1='{y1:.1f}' x2='{x2:.1f}' y2='{y2:.1f}' "
                        f"stroke='{stroke}' stroke-width='{w}'{d}/>")

    def panel(self, title, sub, sig, rows, a, b, labels, notes=()):
        """rows: signal names; labels: (row, cycle, text); notes: (cycle, text) on top."""
        sx = lambda i: LEFT + (i - a) / (b - a) * (W - LEFT - RIGHT)
        self.text(LEFT - 104, self.y + 18, title, 15, weight="600")
        self.text(LEFT - 104, self.y + 36, sub, 12.5, MUTED)
        top = self.y + 58
        for k, name in enumerate(rows):
            y0 = top + k * 46 + 12                  # high level
            y1 = y0 + 20                            # low level
            self.text(LEFT - 12, y1 - 3, name, 12.5, MUTED, "end")
            x = sig[name]
            pts, prev = [], None
            for i in range(a, b):
                yy = y0 if x[i] else y1
                if yy != prev:
                    if prev is not None:
                        pts.append(f"{sx(i):.1f},{prev:.1f}")
                    pts.append(f"{sx(i):.1f},{yy:.1f}")
                    prev = yy
            pts.append(f"{sx(b):.1f},{prev:.1f}")
            self.out.append(f"<polyline points='{' '.join(pts)}' fill='none' stroke='{INK}' "
                            f"stroke-width='2' stroke-linejoin='round'/>")
            for r, c, s in labels:
                if r == name:
                    self.text(sx(c), y0 - 4, s, 11.5, INK, "middle")
        bottom = top + len(rows) * 46 + 6
        for c, s in notes:
            self.line(sx(c), top, sx(c), bottom - 4, MUTED, 1, "3 3")
            self.text(sx(c) + 4, top + 2, s, 11.5, MUTED)
        # time axis in microseconds
        span = (b - a) * T_NS / 1000
        step = next(s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100) if span / s <= 8)
        self.line(LEFT, bottom, W - RIGHT, bottom, GRID)
        t = 0.0
        while t <= span + 1e-9:
            xx = LEFT + t / span * (W - LEFT - RIGHT)
            self.line(xx, bottom, xx, bottom + 4, MUTED)
            self.text(xx, bottom + 16, f"{t:g} µs", 11, MUTED, "middle")
            t += step
        self.y = bottom + 34


def main(src, dst):
    sig, marks, n = load(src)
    svg = Svg()
    at = {name: c for c, name in marks}

    # ---- whole-run timeline
    svg.text(16, 24, "One chip, three protocols, no hardware reset (RTL simulation, 60 MHz)",
             16, weight="600")
    bar_y, bx = 40, lambda c: LEFT + c / n * (W - LEFT - RIGHT)
    names = {"uart_tx": "UART", "spi_mode0": "SPI", "i2c_ctrl": "I²C"}
    edges = [c for c, _ in marks] + [n]
    svg.text(LEFT - 12, bar_y + 15, "program", 12.5, MUTED, "end")
    for (c, name), e in zip(marks, edges[1:]):
        svg.out.append(f"<rect x='{bx(c) + 1:.1f}' y='{bar_y}' width='{bx(e) - bx(c) - 2:.1f}' "
                       f"height='22' rx='4' fill='#eef1f4' stroke='{GRID}'/>")
        svg.text((bx(c) + bx(e)) / 2, bar_y + 15, names[name], 12.5, INK, "middle", "600")
        svg.line(bx(c), bar_y - 6, bx(c), bar_y + 28, INK, 1.5)
    svg.text(LEFT, bar_y + 42, "Each black tick: host sends HALT, SOFT_RESET, WRITE_PROG, "
             "WRITE_CFG, START over its SPI port.", 11.5, MUTED)
    svg.text(W - RIGHT, bar_y + 42, f"{n * T_NS / 1e6:.2f} ms", 11.5, MUTED, "end")
    svg.y = bar_y + 62

    # ---- UART: first character after the UART program starts
    tx = sig["P0 UART TX"]
    s0 = first(tx, at["uart_tx"] + 1, lambda i: tx[i - 1] == 1 and tx[i] == 0)
    bit = 60e6 / 115200
    vals = [tx[int(s0 + (k + 0.5) * bit)] for k in range(10)]
    ch = sum(v << k for k, v in enumerate(vals[1:9]))
    lab = [("P0 UART TX", s0 + (k + 0.5) * bit, s) for k, s in
           enumerate(["start"] + [str(v) for v in vals[1:9]] + ["stop"])]
    svg.panel("UART TX", f"115,200 baud: '{chr(ch)}' = 0x{ch:02X}, LSB first", sig,
              ["P0 UART TX"], int(s0 - bit / 2), int(s0 + 10.5 * bit), lab)

    # ---- SPI: first byte
    cs, sck = sig["P5 CS_N"], sig["P2 SCLK"]
    c0 = first(cs, at["spi_mode0"] + 1, lambda i: cs[i - 1] == 1 and cs[i] == 0)
    c1 = first(cs, c0, lambda i: cs[i] == 1)
    r = rises(sck, c0, c1)
    mo = [sig["P3 MOSI"][i] for i in r]
    mi = [sig["P4 MISO"][i] for i in r]
    byte = lambda bs: sum(v << (7 - k) for k, v in enumerate(bs))
    lab = [(row, i, str(v)) for row, bs in (("P3 MOSI", mo), ("P4 MISO", mi))
           for i, v in zip(r, bs)]
    pad = (c1 - c0) // 12
    svg.panel("SPI", f"mode 0, 5 MHz: sends 0x{byte(mo):02X}, receives 0x{byte(mi):02X}, MSB first",
              sig, ["P5 CS_N", "P2 SCLK", "P3 MOSI", "P4 MISO"], c0 - pad, c1 + pad, lab)

    # ---- I2C: START + address byte + ACK
    scl, sda = sig["P6 SCL"], sig["P7 SDA"]
    st = first(sda, at["i2c_ctrl"] + 1, lambda i: sda[i - 1] == 1 and sda[i] == 0 and scl[i])
    r = rises(scl, st, n)[:9]
    end = first(scl, r[8], lambda i: scl[i] == 0)
    v = [sda[i] for i in r]
    lab = [("P7 SDA", i, str(b)) for i, b in zip(r[:8], v[:8])]
    lab.append(("P7 SDA", r[8], "ACK" if v[8] == 0 else "NACK"))
    addr = byte(v[:8])
    pad = (end - st) // 14
    svg.panel("I²C", f"400 kHz, open drain: START, address 0x{addr >> 1:02X} + "
              f"{'read' if addr & 1 else 'write'}, target ACKs", sig, ["P6 SCL", "P7 SDA"],
              st - pad, end + pad, lab, [(st, "START")])

    h = svg.y + 4
    head = (f"<svg xmlns='http://www.w3.org/2000/svg' width='{W}' height='{h:.0f}' "
            f"viewBox='0 0 {W} {h:.0f}' role='img' aria-label='Waveforms of the protocol "
            f"engine sending UART, SPI and I2C from one chip'>"
            f"<rect width='100%' height='100%' fill='{BG}'/>")
    open(dst, "w").write(head + "".join(svg.out) + "</svg>\n")
    print(f"{dst}: UART '{chr(ch)}', SPI {byte(mo):02X}/{byte(mi):02X}, I2C addr {addr:02X} "
          f"{'ACK' if v[8] == 0 else 'NACK'}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
