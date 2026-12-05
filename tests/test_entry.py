"""Register-map level tests of the real solver (Wishbone, abort, second instance)."""
from amaranth.sim import Simulator
from solver import Solver
from design import Entry, R_CTRL, R_STATUS, R_RESULT, R_NVARS, R_NCLAUSES, R_NLITS, R_LOAD
from test_register_map import wb, s32
from test_solver import hard3sat

START, ABORT = 1, 2


async def load(ctx, dut, n, cls):
    await wb(ctx, dut, R_NVARS, True, n)
    await wb(ctx, dut, R_NCLAUSES, True, len(cls))
    await wb(ctx, dut, R_NLITS, True, sum(map(len, cls)))
    for cl in cls:
        for x in list(cl) + [0]:
            await wb(ctx, dut, R_LOAD, True, x)


async def solve(ctx, dut, n, cls, limit=3_000_000):
    await load(ctx, dut, n, cls)
    await wb(ctx, dut, R_CTRL, True, START)
    for _ in range(limit):
        st = await wb(ctx, dut, R_STATUS)
        if st & 6:
            break
    res = await wb(ctx, dut, R_RESULT)
    model = []
    if res == 1:
        for k in range(n):
            model.append(s32(await wb(ctx, dut, 256 + (k % 256))))
        assert await wb(ctx, dut, 7) == 0
    return st, res, model


def test_abort_and_second_instance():
    dut = Entry(solver_cls=lambda: Solver(prim=False))
    n1, c1 = hard3sat(7, 60)
    n2, c2 = 5, [[1, 2], [-1, 3], [-3, -2], [4, 5, -1], [-4]]
    n3, c3 = 3, [[1, 2], [-1, 2], [1, -2], [-1, -2]]

    async def tb(ctx):
        st = await wb(ctx, dut, R_STATUS)
        assert st == 0
        await load(ctx, dut, n1, c1)
        await wb(ctx, dut, R_CTRL, True, START)
        for _ in range(300):
            await ctx.tick()
        assert await wb(ctx, dut, R_STATUS) == 1          # busy
        await wb(ctx, dut, R_CTRL, True, ABORT)
        for t in range(1000):
            if await wb(ctx, dut, R_STATUS) == 0:
                break
        assert t < 100
        assert await wb(ctx, dut, R_RESULT) == 0
        st, res, model = await solve(ctx, dut, n2, c2)
        assert (st, res) == (2, 1), await wb(ctx, dut, 15)
        a = set(model)
        assert sorted(map(abs, model)) == list(range(1, n2 + 1))
        assert all(any(l in a for l in c) for c in c2)
        await wb(ctx, dut, R_CTRL, True, ABORT)
        while await wb(ctx, dut, R_STATUS) != 0:
            pass
        st, res, model = await solve(ctx, dut, n3, c3)
        assert (st, res) == (2, 2)

    sim = Simulator(dut)
    sim.add_clock(1e-8)
    sim.add_testbench(tb)
    sim.run()


def test_sls_win_abort_reproducible():
    """SLS answers via MODEL_DATA; an ABORT mid-search resets it (same cycles/model)."""
    from test_solver import sat3
    from slsmodel import SLSModel
    dut = Entry(solver_cls=lambda: Solver(prim=False))
    n, cls = sat3(1, 80)
    S = SLSModel(n, cls)
    assert S.run()
    exp = [v if S.a[v] else -v for v in range(1, n + 1)]
    runs = []

    async def tb(ctx):
        await load(ctx, dut, n, cls)
        await wb(ctx, dut, R_CTRL, True, START)
        for _ in range(5000):
            await ctx.tick()
        assert await wb(ctx, dut, R_STATUS) == 1
        for _ in range(2):
            await wb(ctx, dut, R_CTRL, True, ABORT)
            while await wb(ctx, dut, R_STATUS) != 0:
                pass
            await load(ctx, dut, n, cls)
            await wb(ctx, dut, R_CTRL, True, START)
            polls = 0
            while not (await wb(ctx, dut, R_STATUS)) & 6:
                polls += 1
            res, info = await wb(ctx, dut, R_RESULT), await wb(ctx, dut, 15)
            model = [s32(await wb(ctx, dut, 256 + k)) for k in range(n)]
            runs.append((res, info, polls, model))

    sim = Simulator(dut)
    sim.add_clock(1e-8)
    sim.add_testbench(tb)
    sim.run()
    assert runs[0] == runs[1]
    res, info, polls, model = runs[0]
    assert (res, info) == (1, 8) and model == exp
