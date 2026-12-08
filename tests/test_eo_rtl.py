"""Simulation of eo.py against tests/eomodel.eo_stage (enabled, unsat, EO rows when not UNSAT)."""
import random, os, pytest
from amaranth.sim import Simulator
from eo import EO
from eomodel import eo_stage
from eofuzz import gen
from xgmodel import load_clauses, store_depth
from test_amo_rtl import store_image


def run(n, stored, units, D, seed=0, max_cycles=5_000_000):
    r = random.Random(seed)
    mem, top, ut = store_image(n, stored, units, D, r)
    ref = list(mem)
    dut = EO()
    out = {}

    async def tb(ctx):
        ctx.set(dut.nvars, n); ctx.set(dut.top, top); ctx.set(dut.ut, ut); ctx.set(dut.dtop, D - 1)
        ctx.set(dut.start, 1)
        await ctx.tick()
        ctx.set(dut.start, 0)
        cyc = 0
        while True:
            a = ctx.get(dut.rd_addr)
            we = ctx.get(dut.wr_en)
            wa, wd = ctx.get(dut.wr_addr), ctx.get(dut.wr_data)
            if ctx.get(dut.done) and cyc > 2:
                break
            await ctx.tick()
            cyc += 1
            assert cyc < max_cycles
            if we:
                assert top <= wa <= ut, (wa, top, ut)
                mem[wa] = wd
            ctx.set(dut.rd_data, mem[a % len(mem)])
        out.update(en=ctx.get(dut.en), rows=ctx.get(dut.rows), unsat=ctx.get(dut.unsat),
                   cap=ctx.get(dut.capped), cycles=cyc)

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(tb)
    sim.run()
    assert mem[:top] == ref[:top] and mem[ut + 1:] == ref[ut + 1:]
    return out


def check(n, cls, D=None, seed=0):
    st, un, empty = load_clauses(n, cls)
    if empty:
        return None
    D = D or store_depth(n, len(cls), sum(map(len, cls)))
    en, neo, unsat = eo_stage(n, st, un, D)
    o = run(n, st, un, D, seed)
    assert (bool(o['en']), bool(o['unsat'])) == (en, unsat), (o, en, neo, unsat)
    if en and not unsat:
        assert o['rows'] == neo, (o, neo)
    return o


@pytest.mark.parametrize("seed", range(60))
def test_fuzz(seed):
    n, cls, _ = gen(seed)
    check(n, cls, D=8192, seed=seed)


def test_enable_boundary():
    from eomodel import eo_stage as es
    n, cls, _ = gen(5)
    st, un, _ = load_clauses(n, cls)
    top = sum(len(c) + 3 for c in st)
    D = top + len(un) + 1
    while not es(n, st, un, D)[0]:
        D += 1
    for d in (D - 1, D):
        check(n, cls, D=d)


@pytest.mark.skipif(not os.path.isdir('/srv/instances'), reason="needs instances")
@pytest.mark.parametrize("name", ['MRB0-106', 'MRB0-023', 'MRB0-001', 'MRB0-084'])
def test_public(name):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'bench', 'xor'))
    from xgscan import read
    n, cls = read(f'/srv/instances/{name}.cnf.xz')
    o = check(n, cls)
    print(name, o)
