"""Emit RTLIL of the solver with debug counters as top-level ports (for Verilator)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from amaranth import Elaboratable, Module, Signal, signed
from amaranth.back import rtlil
from solver import Solver


class Top(Elaboratable):
    def __init__(self, **params):
        self.sv = Solver(**params)
        sv = self.sv
        self.dbg_conflicts = Signal(32)
        self.dbg_decisions = Signal(32)
        self.dbg_props = Signal(32)
        self.dbg_reduces = Signal(16)
        self.ports = [sv.start, sv.abort, sv.nvars, sv.nclauses, sv.nlits, sv.load_valid,
                      sv.load_data, sv.model_addr, sv.idle, sv.load_ready, sv.done,
                      sv.rejected, sv.result, sv.info, sv.model_val, self.dbg_conflicts,
                      self.dbg_decisions, self.dbg_props, self.dbg_reduces]

    def elaborate(self, platform):
        m = Module()
        m.submodules.sv = self.sv
        c = self.sv.core
        m.d.comb += [self.dbg_conflicts.eq(c.conflicts), self.dbg_decisions.eq(c.decisions),
                     self.dbg_props.eq(c.props), self.dbg_reduces.eq(c.reduces)]
        return m


if __name__ == "__main__":
    t = Top()
    open(sys.argv[1], "w").write(rtlil.convert(t, name="top", ports=t.ports))
