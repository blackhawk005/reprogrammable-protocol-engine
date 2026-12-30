# Flow notes

Physical-flow results. The first sections are for an early flow exercise (a
hardwired UART TX); the programmable engine's results are at the end, with
[CI as the reference](#programmable-engine-in-ci-commit-32faabc). Everything here was
measured, and the limits of each claim are stated.

## Setup

| Item | Value |
|---|---|
| Template | `ttihp-verilog-template` `main`, commit `4b1204a` |
| Support tools | `tt-support-tools` `9d13ff3` |
| PDK / LibreLane | `ihp-sg13cmos5l` / `3.1.0.dev4` |
| Tiles | 8x4 (die area 1,225,260 um^2) |
| Constrained clock | 20 ns (50 MHz) in the first run; **16.6 ns (~60 MHz)** from the second run on (`CLOCK_PERIOD` in `src/config.json`) |
| Runs | CI `gds`/`precheck` on commit `a312962` (20 ns); local hardening at 16.6 ns |

`info.yaml` says `clock_hz: 60000000`, but that field is datasheet metadata only; the flow constraint is `CLOCK_PERIOD` in `src/config.json` (template default 20 ns). It was changed to 16.6 ns for the 60 MHz run below.

## Results (commit a312962, 8x4)

| Check | Result |
|---|---|
| Magic DRC | 0 errors |
| LVS | 0 errors |
| Antenna violating nets | 0 |
| Power grid violations | 0 |
| Setup / hold violations | 0 / 0 in all 3 corners |
| Tiny Tapeout precheck | All 10 checks passed (incl. KLayout SG13CMOS5L DRC) |
| Gate-level simulation | Passed (same 5 cocotb tests as RTL) |

KLayout DRC is disabled inside the hardening flow (`RUN_KLAYOUT_DRC: 0`); it is run by the precheck instead.

## Timing (flow's nominal PVT corners)

| Corner | Setup slack @ 20 ns | Setup slack @ 16.6 ns | Hold slack (both) |
|---|---:|---:|---:|
| slow 1.08 V, 125 C | +13.01 ns | +10.29 ns | +0.67 ns |
| typical 1.20 V, 25 C | +14.03 ns | +11.31 ns | +0.33 ns |
| fast 1.32 V, -40 C | +14.61 ns | +11.89 ns | **+0.13 ns** |

- The 16.6 ns run (local hardening, same RTL, same cell count) has 0 setup and 0 hold violations. A 16.6 ns CI run is pending.
- Hold slack is identical in both runs: hold does not depend on the clock period. It is the thin margin (+0.13 ns, fast corner).
- Worst clock skew (setup): 0.26 ns.
- Pre-silicon, post-route flow results. They do not characterise external pad timing.

## Area and cells

| Item | Value |
|---|---|
| Synthesis chip area (Yosys) | 2,959 um^2 |
| Standard cells after place-and-route | 266, 4,155 um^2 |
| Flip-flops | 26 (state 2, shift 8, bit index 3, cycle counter 10, synchroniser 3) |
| Timing-repair buffers inserted | 67 |
| Utilization of die | 0.34% |
| Total power (flow estimate) | 0.22 mW |

The design uses a tiny fraction of an 8x4 die. Utilization says little about congestion or timing for a larger design.

## Run time

- Local hardening, stock template: 24 min (about 11 min of that in Magic DRC).
- GitHub Actions: `gds` 55 min, `precheck` 26 min, `gl_test` 1 min.

## Follow-ups from the flow exercise

- CI at 16.6 ns: done on Nov 21 (all checks green).
- The cause of the 67 repair buffers was not analysed. That design was replaced by the engine.

## Programmable engine, first hardening (Dec 12, 2026)

Full design (`project.v`, `host_if.v`, `engine.v`, `fifo.v`, `prog_mem.v`) at 8×4 tiles,
`CLOCK_PERIOD` 16.6 ns, local LibreLane run, 28 minutes.

| Metric | Value |
|---|---|
| Standard cells | 7,784 (856 flip-flops) |
| Standard-cell area | 121,795 µm² of 1,208,170 µm² core = 10.1 % |
| Worst setup slack | +4.96 ns, slow corner (1.08 V, 125 °C): slowest path about 11.6 ns |
| Worst hold slack | +0.116 ns, fast corner (1.32 V, −40 °C) |
| Setup / hold / slew / capacitance violations | 0 / 0 / 0 / 0 |
| Magic DRC, LVS, routing DRC, antenna | 0, 0, 0, 0 |
| Latches inferred | 0 |
| Power (estimate, not measured) | about 4 mW |

KLayout DRC was skipped in the local run, as before; the Tiny Tapeout precheck in CI
runs it. The program memory alone was estimated at 3.5 % of the core from synthesis;
the whole design uses 10.1 % after placement and routing, so there is plenty of area
headroom. The hold margin at the fast corner (+0.12 ns) is the tightest number, as it
was for the hardwired UART design.

## Programmable engine in CI (commit 32faabc)

The Tiny Tapeout GDS action (`ttihp27a`) built the same source files (checked
byte for byte against the CI artifact). It uses a newer PDK (ciel `ihp-sg13`
`e73adb4`) and a newer LibreLane than the local run above, so the numbers differ
slightly. **The CI numbers are the reference**, because CI produces the submitted GDS.

| Metric | CI | Local (Dec 12) |
|---|---:|---:|
| Standard cells | 7,435 | 7,784 |
| Flip-flops | 857 | 856 |
| Standard-cell area | 118,479 µm² (9.8 %) | 121,795 µm² (10.1 %) |
| Timing-repair buffers / clock buffers | 1,307 / 129 | not recorded |
| Worst setup slack (slow corner) | +4.10 ns | +4.96 ns |
| Worst hold slack (fast corner) | +0.114 ns | +0.116 ns |
| Setup / hold / slew / cap violations | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Magic DRC, LVS, routing DRC, antenna | 0, 0, 0, 0 | 0, 0, 0, 0 |
| Power (estimate) | 4.0 mW | about 4 mW |
| Gate-level test | pass | 15/15 pass |

The setup margin is 0.9 ns smaller in CI. It is still 25 % of the clock period.
A different tool version changes placement and buffering, so small differences
between runs are expected. They are not a design change.
