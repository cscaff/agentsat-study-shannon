"""Simulation helpers: drive solver.Solver directly (no Wishbone)."""
from amaranth.sim import Simulator
from solver import Solver


def run_solver(nvars, clauses, params={}, max_cycles=2_000_000, abort_first=False):
    dut = Solver(**{'prim': False, **params})
    out = {}

    async def tb(ctx):
        if abort_first:
            ctx.set(dut.abort, 1)
            await ctx.tick().repeat(3)
            ctx.set(dut.abort, 0)
        await ctx.tick()
        ctx.set(dut.nvars, nvars)
        ctx.set(dut.nclauses, len(clauses))
        ctx.set(dut.nlits, sum(len(c) for c in clauses))
        words = [w for cl in clauses for w in list(cl) + [0]]
        for w in words:
            while not ctx.get(dut.load_ready):
                await ctx.tick()
            ctx.set(dut.load_valid, 1)
            ctx.set(dut.load_data, w)
            await ctx.tick()
            ctx.set(dut.load_valid, 0)
        ctx.set(dut.start, 1)
        await ctx.tick()
        ctx.set(dut.start, 0)
        cyc = 0
        while not (ctx.get(dut.done) or ctx.get(dut.rejected)):
            await ctx.tick()
            cyc += 1
            if cyc >= max_cycles:
                out["timeout"] = True
                return
        out["cycles"] = cyc
        out["rejected"] = ctx.get(dut.rejected)
        out["result"] = ctx.get(dut.result)
        out["info"] = ctx.get(dut.info)
        out["conflicts"] = ctx.get(dut.core.conflicts)
        out["decisions"] = ctx.get(dut.core.decisions)
        out["props"] = ctx.get(dut.core.props)
        out["reduces"] = ctx.get(dut.core.reduces)
        out["sls_won"] = ctx.get(dut.sls_won)
        out["xg_res"] = ctx.get(dut.core.xg_res)
        out["xg_rows"] = ctx.get(dut.core.xg_rows)
        out["xg_cycles"] = ctx.get(dut.core.xg_cycles)
        out["amo_res"] = ctx.get(dut.core.amo_res)
        out["eo_res"] = ctx.get(dut.core.eo_res)
        out["flips"] = ctx.get(dut.sls.flips) if dut.sls is not None else 0
        model = []
        if out["result"] == 1:
            for v in range(nvars):
                ctx.set(dut.model_addr, v)
                await ctx.tick()
                model.append(v + 1 if ctx.get(dut.model_val) else -(v + 1))
        out["model"] = model

    sim = Simulator(dut)
    sim.add_clock(1e-8)
    sim.add_testbench(tb)
    sim.run()
    return out
