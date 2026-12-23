#!/bin/bash
# Sizing for docs/sw-subsystem.md: Verilator on verilog-axi against a hand-written C sketch, same copy workload.
# Usage: direnv exec . bench/sizing/run.sh [rtl|c|transfer] ["N M DW GAP"]   (default all, all RTL configurations; output in rundir/sizing)
# A small simulator's speed varies up to 2x between identical copies of its file (cache placement): six copies are run, best and worst shown.
set -e
R=$(cd "$(dirname "$0")/../.." && pwd); H=$R/bench/sizing; O=$R/rundir/sizing; T=$R/packages/zuspec-rt-core/src/zuspec/rt/core/share
mkdir -p "$O"; cd "$O"
if [ "${1:-rtl}" = rtl ]; then
  while read -r n m dw gap; do d=rtl_${n}_${m}_${dw}_$gap
    verilator --cc --exe --build -j 2 -O3 --x-assign fast --x-initial fast --no-assert -Wno-fatal -Wno-lint -Wno-style --top-module top \
      -GN=$n -GM=$m -GDW=$dw -GGAP=$gap -CFLAGS -O3 -MAKEFLAGS OPT_FAST=-O3 -Mdir $d -y "$R/packages/verilog-axi/rtl" "$H/top.sv" "$H/main.cpp" > $d.log 2>&1
    echo "== RTL N=$n M=$m DW=$dw gap=$gap: worst and best of 6 copies"
    for i in 1 2 3 4 5 6; do cp $d/Vtop $d/copy$i; $d/copy$i 200000 | grep Mcyc | tail -1; rm $d/copy$i; done | sort -n | sed -n '1p;$p'
  done <<< "${2:-$'1 1 32 0\n2 2 32 0\n4 2 32 0\n8 4 32 0\n4 2 64 0\n8 4 32 5000'}"
fi
if [ "${1:-c}" = c ]; then
  while read -r n m w gap k; do x=c_${n}_${m}_${w}_${gap}_$k
    gcc -O3 -w -DN=$n -DM=$m -DW=$w -DGAP=$gap -DK=$k -I"$T/include" "$H/sketch.c" "$T/rt/zsp_alloc.c" "$T/rt/zsp_timebase.c" -o $x
    echo "== C N=$n M=$m $w gap=$gap beats/item=$k"; ./$x $((k == 1 ? 1000000 : 10000000))
  done <<< $'1 1 uint32_t 0 1\n4 2 uint32_t 0 1\n8 4 uint32_t 0 1\n1 1 uint32_t 0 16\n4 2 uint32_t 0 16\n8 4 uint32_t 0 16\n4 2 uint64_t 0 16\n8 4 uint32_t 5000 16'
fi
if [ "${1:-transfer}" = transfer ]; then
  for n in 64 1024 4096 65536; do
    gcc -O3 -w -DLEN=$n -I"$T/include" "$H/transfer.c" "$T/rt/zsp_alloc.c" "$T/rt/zsp_timebase.c" -o t_$n; ./t_$n | tail -1
  done
fi
