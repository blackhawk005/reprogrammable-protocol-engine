# Reproducing the results

Every result in this repository can be rerun from a fresh checkout with open-source
tools. The steps go from fastest (seconds) to slowest (about half an hour).

## Tool versions used

| Tool | Version | Needed for |
|---|---|---|
| Python | 3.11 | everything below |
| pytest, cocotb | 8.4.2, 2.0.1 (`test/requirements.txt`) | model and RTL tests |
| Icarus Verilog | 13.0 | RTL and gate-level tests |
| Yosys (with `yosys-smtbmc`) | 0.71 | formal checks, synthesis |
| Z3 | 5.1.0 | formal checks |
| Verilator | 5.054 | lint only (optional) |
| LibreLane | 3.1.0.dev4 | hardening |
| tt-support-tools | `9d13ff3` | hardening |
| PDK | `ihp-sg13cmos5l` (ciel `ihp-sg13` `89d42ee`) | hardening, gate-level tests |
| Tiny Tapeout GDS action | `ttihp27a` (`.github/workflows/gds.yaml`) | CI hardening and precheck |

The local hardening run used these versions. CI uses whatever the Tiny Tapeout GDS
action `ttihp27a` pins: a newer PDK (ciel `ihp-sg13` `e73adb4`) and a newer
LibreLane. The published physical numbers come from CI. A local run with the versions
above gives slightly different numbers (see the [flow notes](flow-notes.md)); every
check still passes.

## 1. Model tests (about 2 seconds)

From the repository root:

```sh
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r test/requirements.txt
python -m pytest model/tests -q            # expect: 65 passed
```

Assemble a program and print its listing and the host frames that load it:

```sh
python model/asm.py model/programs/uart_tx.pasm
```

## 2. RTL tests (about 2 minutes)

Needs Icarus Verilog on `PATH` and the virtual environment from step 1.

```sh
cd test
make                                        # expect: TESTS=17 PASS=17 FAIL=0
python -m cocotb_tools.check_results results.xml
```

The demonstration on its own, with a readable log:

```sh
make COCOTB_TEST_FILTER=test_demo_one_chip_three_protocols
```

The log should show the same chip loaded three times over the host port with no
hardware reset in between: the UART terminal decodes `b'Hello'`, the SPI target
exchanges three bytes, and the I²C memory stores and returns `0xde 0xad`.

Longer random soak (reproducible: the seed fixes every program and input):

```sh
RAND_SEED=7 RAND_PROGRAMS=100 COCOTB_TEST_FILTER=test_random_programs make
```

## 3. Formal checks (a few seconds)

Needs `yosys`, `yosys-smtbmc` and `z3` on `PATH`. From the repository root:

```sh
sh formal/run.sh                            # expect: every line PASSED
```

## 4. Hardening (about 30 minutes)

This follows the [Tiny Tapeout local hardening guide](https://tinytapeout.com/guides/local-hardening/).
It needs Docker (LibreLane runs its tools in a container) and about 8 GB of memory
available to Docker.

```sh
git clone https://github.com/TinyTapeout/tt-support-tools tt
git -C tt checkout 9d13ff3
pip install -r tt/requirements.txt librelane==3.1.0.dev4
export PDK_ROOT=$HOME/pdk PDK=ihp-sg13cmos5l LIBRELANE_TAG=3.1.0.dev4
./tt/tt_tool.py --create-user-config --pdk $PDK
./tt/tt_tool.py --pdk $PDK --harden
```

The flow is constrained at 16.6 ns (`CLOCK_PERIOD` in `src/config.json`). The
[flow notes](flow-notes.md) list the expected numbers: no setup or hold
violations, Magic DRC, LVS and antenna all zero, and about 10 % utilization. Expect
small differences from the CI numbers if your tool versions differ.

## 5. Gate-level tests (about 2 minutes after hardening)

Copy the routed netlist from the run directory. `PDK_ROOT` must now be the folder that
directly contains `ihp-sg13cmos5l/`; with the ciel layout from step 4 that is one
version folder deeper:

```sh
cp runs/wokwi/final/nl/tt_um_sds_protocol_engine.nl.v test/gate_level_netlist.v
export PDK_ROOT=$(echo $HOME/pdk/ciel/ihp-sg13/versions/*)
cd test && make clean && make GATES=yes     # expect: TESTS=17 PASS=16 SKIP=1 (random)
```

Use the `nl` netlist. The `pnl` netlist has power ports that `tb.v` does not connect.
The gate-level run is functional (no timing delays) and checks pins only. Timing is
covered by static timing analysis in the hardening flow.

## 6. CI

Every push runs the same RTL tests and the model tests (`test` workflow), and the full
GDS flow, Tiny Tapeout precheck and gate-level test (`gds` workflow).

## Demo figure

`docs/figures/demo.svg` is drawn from the pin levels of the RTL demo test. Recording is
off unless `DEMO_WAVES` names an output file:

```sh
cd test && DEMO_WAVES=/tmp/demo_waves.json make TESTCASE=test_demo_one_chip_three_protocols
cd .. && python docs/figures/make_demo_figure.py /tmp/demo_waves.json docs/figures/demo.svg
# prints: docs/figures/demo.svg: UART 'H', SPI 9F/C1, I2C addr A0 ACK
```

The script decodes every bit label from the recorded levels. `docs/figures/architecture.svg`
is drawn by hand.
