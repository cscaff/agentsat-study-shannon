"""Simulation tests of sls.py against tests/slsmodel.py (exact flip counts + models)."""
import random
import pytest
from amaranth.sim import Simulator
from sls import SLS
from slsmodel import SLSModel, fits


def run_sls(n, cls, max_cycles=200000, params={}):
    dut = SLS(**params)
    out = {}

    async def bench(ctx):
        ctx.set(dut.nvars, n)
        for c in cls:
            for x in c + [0]:
                ctx.set(dut.load_valid, 1)
                ctx.set(dut.load_data, x)
                await ctx.tick()
        ctx.set(dut.load_valid, 0)
        ctx.set(dut.start, 1)
        await ctx.tick()
        ctx.set(dut.start, 0)
        cyc = 0
        while not ctx.get(dut.found) and cyc < max_cycles:
            if cyc > 4 and not ctx.get(dut.fit):
                break
            await ctx.tick()
            cyc += 1
        out.update(found=ctx.get(dut.found), fit=ctx.get(dut.fit), bug=ctx.get(dut.bug),
                   flips=ctx.get(dut.flips), cycles=cyc)
        if out["found"]:
            mdl = []
            for v in range(n):
                ctx.set(dut.model_addr, v)
                await ctx.tick()
                await ctx.tick()
                mdl.append(ctx.get(dut.model_val))
            out["model"] = mdl

    sim = Simulator(dut)
    sim.add_clock(1e-8)
    sim.add_testbench(bench)
    sim.run()
    return out


def rnd_cnf(seed, nmin=5, nmax=40, ratio=(3.0, 4.2)):
    r = random.Random(seed)
    n = r.randint(nmin, nmax)
    m = int(n * r.uniform(*ratio))
    cls = []
    for _ in range(m):
        k = 3 if r.random() < 0.8 else r.randint(1, 6)
        cls.append([r.choice([-1, 1]) * r.randint(1, n) for _ in range(k)])
    return n, cls


def check(n, cls, max_cycles=200000):
    out = run_sls(n, cls, max_cycles)
    assert not out["bug"]
    if not fits(n, cls):
        assert not out["found"] and not out["fit"]
        return out
    M = SLSModel(n, cls)
    if out["found"]:
        assert M.run() and M.flips == out["flips"]
        assert out["model"] == M.a[1:]
        assert all(any((x > 0) == out["model"][abs(x) - 1] for x in c) for c in cls)
    else:
        M.run(out["flips"])
        assert M.flips == out["flips"]
    return out


@pytest.mark.parametrize("seed", range(24))
def test_random(seed):
    n, cls = rnd_cnf(seed)
    check(n, cls)


def test_units_dups_tauts():
    cls = [[1], [2, 2, -3], [4, -4, 5], [-1, 3, 2, 3], [5, 6], [-6, -5, 2], [7, 7], [-7, 8, -8]]
    out = check(8, cls)
    assert out["found"]


def test_nofit():
    assert not run_sls(600, [[1, 2]])["found"]          # too many vars
    assert not run_sls(3, [[1, 2], []])["found"]        # empty clause
    out = run_sls(3, [[1, 2, 3]] * 300)                 # occurrence count > 255
    assert not out["found"] and not out["fit"]


def test_unsat_stays_silent():
    cls = [[1, 2], [-1, 2], [1, -2], [-1, -2]]
    out = run_sls(2, cls, max_cycles=5000)
    assert not out["found"] and out["fit"] and out["flips"] > 50
    M = SLSModel(2, cls)
    M.run(out["flips"])
