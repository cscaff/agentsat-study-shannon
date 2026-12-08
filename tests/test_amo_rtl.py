"""Simulation of amo.py against tests/amomodel.py (enabled, |Q|, classes, unsat) on a store
image with the post-load layout; scratch pre-filled with garbage; writes outside [top, ut] fail."""
import random, os, pytest
from amaranth.sim import Simulator
from amo import AMO
from amomodel import amo
from amofuzz import gen
from xgmodel import load_clauses, store_depth

LB = 12


def store_image(n, stored, units, D, r):
    mem = [r.randrange(1 << 18) for _ in range(D)]
    c = 0
    for cl in stored:
        L = len(cl)
        mem[c] = L
        for q, lit in enumerate(cl):
            word = lit | ((L == 2) << 16) | ((q == L - 1) << 17)
            mem[c + 2 if q == 0 else c + 4 if q == 1 else c + 3 + q] = word
        mem[c + 3] = cl[0]
        c += L + 3
    top = c
    ut = D - 1 - len(units)
    for i, u in enumerate(units):
        mem[D - 1 - i] = u
    return mem, top, ut


def run(n, stored, units, D, seed=0, max_cycles=3_000_000):
    r = random.Random(seed)
    mem, top, ut = store_image(n, stored, units, D, r)
    ref = list(mem)
    dut = AMO()
    out = {}

    async def tb(ctx):
        ctx.set(dut.nvars, n); ctx.set(dut.top, top); ctx.set(dut.ut, ut)
        ctx.set(dut.start, 1)
        await ctx.tick()
        ctx.set(dut.start, 0)
        cyc = 0
        while True:
            a = ctx.get(dut.rd_addr)
            we = ctx.get(dut.wr_en)
            wa, wd = ctx.get(dut.wr_addr), ctx.get(dut.wr_data)
            done = ctx.get(dut.done)
            if done and cyc > 2:
                break
            await ctx.tick()
            cyc += 1
            assert cyc < max_cycles
            if we:
                assert top <= wa <= ut, (wa, top, ut)
                mem[wa] = wd
            ctx.set(dut.rd_data, mem[a % len(mem)])
        out.update(en=ctx.get(dut.en), q=ctx.get(dut.q), ncls=ctx.get(dut.ncls),
                   unsat=ctx.get(dut.unsat), cap=ctx.get(dut.capped), cycles=cyc,
                   att=ctx.get(dut.attempts))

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
    g = amo(n, st, un, D)
    o = run(n, st, un, D, seed)
    exp = (g.enabled, g.q if g.enabled else 0, g.classes if g.enabled else 0, g.unsat)
    got = (bool(o['en']), o['q'], o['ncls'], bool(o['unsat']))
    assert got == exp, (got, exp, g)
    if g.enabled and g.q >= 2:
        assert o['att'] == g.attempts, (o['att'], g.attempts)
    return o


@pytest.mark.parametrize("seed", range(40))
def test_fuzz(seed):
    n, cls, _ = gen(seed)
    check(n, cls, D=8192, seed=seed)


def test_disabled_tight():
    n, cls, _ = gen(3)
    st, un, _ = load_clauses(n, cls)
    from amomodel import amo_need
    top = sum(len(c) + 3 for c in st)
    need = amo_need(n, top)
    for D in (top + need + len(un), top + need + len(un) - 1):
        check(n, cls, D=D)


@pytest.mark.skipif(not os.path.isdir('/srv/instances'), reason="needs instances")
@pytest.mark.parametrize("name", ['MRB0-068', 'MRB0-074', 'MRB0-076', 'MRB1-7aaf3275cbe2', 'MRB0-023', 'MRB0-009'])
def test_public(name):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'bench', 'xor'))
    from xgscan import read
    n, cls = read(f'/srv/instances/{name}.cnf.xz')
    o = check(n, cls)
    print(name, o)
