#!/bin/sh
# Formal checks with Yosys + yosys-smtbmc + z3 (SymbiYosys not needed).
# Usage, from design/:  sh formal/run.sh
#   BMC       = no violation within N cycles of reset (bounded)
#   induction = holds in every reachable state (unbounded proof)
#   cover     = the scenario is reachable (rules out a vacuous pass)
set -e
OUT=${OUT:-formal/build}
mkdir -p "$OUT"
SRC="src/project.v src/host_if.v src/engine.v src/fifo.v src/prog_mem.v"

smt() {  # $1 = top, $2 = defines, rest = files
  top=$1; defs=$2; shift 2
  yosys -q -p "read_verilog -formal $defs $*; prep -top $top; flatten; memory_map; opt -fast; \
               async2sync; dffunmap; write_smt2 -wires $OUT/$top.smt2"
}
run() {  # $1 = label, rest = smtbmc args
  label=$1; shift
  printf '%-58s ' "$label"
  yosys-smtbmc -s z3 "$@" | grep -E "Status:" | sed 's/.*Status: //'
}

smt fifo -DFORMAL_FIFO src/fifo.v
run "FIFO = reference queue: induction (unbounded), k=2" -i -t 2 "$OUT/fifo.smt2"
run "FIFO = reference queue: BMC from clear, 12 cycles" -t 12 "$OUT/fifo.smt2"
run "FIFO covers: full, push+pop when full" -c -t 12 "$OUT/fifo.smt2"

smt tt_um_sds_protocol_engine -DFORMAL $SRC
run "top: induction (unbounded), k=2" -i -t 2 "$OUT/tt_um_sds_protocol_engine.smt2"
run "top: BMC from reset, 12 cycles" -t 12 "$OUT/tt_um_sds_protocol_engine.smt2"
run "top cover: a command byte decoded after reset" -c -t 40 "$OUT/tt_um_sds_protocol_engine.smt2"
