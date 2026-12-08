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
        self.dbg_state = Signal(8)
        self.dbg_sls_won = Signal()
        self.dbg_flips = Signal(32)
        self.dbg_xg_res = Signal(3)
        self.dbg_xg_rows = Signal(16)
        self.dbg_xg_cyc = Signal(32)
        self.dbg_amo_res = Signal(3)
        self.dbg_eo_res = Signal(3)
        self.ports = [sv.start, sv.abort, sv.nvars, sv.nclauses, sv.nlits, sv.load_valid,
                      sv.load_data, sv.model_addr, sv.idle, sv.load_ready, sv.done,
                      sv.rejected, sv.result, sv.info, sv.model_val, self.dbg_conflicts,
                      self.dbg_decisions, self.dbg_props, self.dbg_reduces, self.dbg_state,
                      self.dbg_sls_won, self.dbg_flips,
                      self.dbg_xg_res, self.dbg_xg_rows, self.dbg_xg_cyc, self.dbg_amo_res, self.dbg_eo_res]

    def elaborate(self, platform):
        m = Module()
        m.submodules.sv = self.sv
        c = self.sv.core
        m.d.comb += [self.dbg_conflicts.eq(c.conflicts), self.dbg_decisions.eq(c.decisions),
                     self.dbg_props.eq(c.props), self.dbg_reduces.eq(c.reduces),
                     self.dbg_state.eq(c.state_dbg), self.dbg_sls_won.eq(self.sv.sls_won)]
        m.d.comb += [self.dbg_xg_res.eq(c.xg_res), self.dbg_xg_rows.eq(c.xg_rows),
                     self.dbg_xg_cyc.eq(c.xg_cycles), self.dbg_amo_res.eq(c.amo_res),
                     self.dbg_eo_res.eq(c.eo_res)]
        if self.sv.sls is not None:
            m.d.comb += self.dbg_flips.eq(self.sv.sls.flips)
        return m


if __name__ == "__main__":
    t = Top()
    open(sys.argv[1], "w").write(rtlil.convert(t, name="top", ports=t.ports))
    with open(os.path.join(os.path.dirname(sys.argv[1]), "states.txt"), "w") as f:
        for name, code in t.sv.core.fsm.encoding.items():
            f.write(f"{code} {name}\n")
