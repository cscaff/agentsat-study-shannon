#!/bin/sh
# Build the Verilator model of solver.py into tools/vsim/obj/Vtop (runs inside the mrg docker image).
set -e
D=$(cd "$(dirname "$0")" && pwd)
~/venv/bin/python "$D/gen.py" "$D/top.il"
IMG=ghcr.io/manhattanreasoning/mrg-sandbox@sha256:63d944155353a114e736cc6f73c03c4a6bdce96e38a29a24d24398729aa51fcd
docker run --rm -v "$D":/w -w /w $IMG sh -c \
  "yosys -q -p 'read_rtlil top.il; proc; write_verilog -noattr top.v' && \
   verilator -O3 --cc --exe --build -j 4 -Wno-fatal --top-module top top.v dp16kd_sim.v tb.cpp -o Vtop -Mdir obj 2>&1 | grep -i error | head -20"
