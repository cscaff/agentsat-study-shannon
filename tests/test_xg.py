"""XG pre-phase (docs/xor.md): hardware result == tests/xgref.py on fuzzed XOR-CNFs."""
import random
import pytest
from simhelp import run_solver
from xgref import xg

RES = {1: "disabled", 2: "continue", 3: "unsat"}


def xor_cnf(r, vs, rhs):
    """All 2^(k-1) clauses of x_vs = rhs (clause forbids one assignment of parity != rhs)."""
    k = len(vs)
    out = []
    for a in range(1 << k):
        if bin(a).count("1") & 1 != rhs:
            # forbid assignment a: clause = OR of literals false under a
            out.append([v if not (a >> i) & 1 else -v for i, v in enumerate(vs)])
    return out


def fuzz(seed):
    """XOR systems over a hidden assignment; half get a flipped derived row (inconsistent)."""
    r = random.Random(seed)
    n = r.randint(4, 40)
    a = [None] + [r.randint(0, 1) for _ in range(n)]
    rows = []
    for _ in range(r.randint(1, 10)):
        k = r.randint(2, min(7, n))
        vs = r.sample(range(1, n + 1), k)
        rows.append((set(vs), sum(a[v] for v in vs) & 1))
    if r.random() < 0.8 and len(rows) >= 2:
        sub = r.sample(rows, r.randint(2, min(3, len(rows))))
        vs = set()
        for x, _ in sub:
            vs ^= x
        if 1 <= len(vs) <= 7:
            rows.append((vs, (sum(a[v] for v in vs) & 1) ^ 1))
    cls = []
    for vs, rhs in rows:
        c = xor_cnf(r, sorted(vs), rhs)
        mode = r.random()
        if mode < 0.15 and len(c) > 1:
            c.pop(r.randrange(len(c)))            # incomplete group: must not be detected
        elif mode < 0.3:
            c += [list(x) for x in r.sample(c, min(len(c), 2))]   # duplicates
        cls += c
    for _ in range(r.randint(0, 3 * n)):          # noise satisfied by a (keeps SAT-ness)
        k = r.choice([2, 3, 3, 3, 4, 8])
        c = [r.choice([-1, 1]) * r.randint(1, n) for _ in range(k)]
        v = r.randint(1, n)
        c.append(v if a[v] else -v)
        cls.append(c)
    if r.random() < 0.3:
        v = r.randint(1, n)
        cls.append([v if a[v] else -v])            # a consistent unit
    if r.random() < 0.2:
        cls.append([1, -1, 2])                     # tautology
    for c in cls:
        r.shuffle(c)
    r.shuffle(cls)
    return n, cls


def check(n, cls, small=False):
    params = {"sls": None}
    if small:
        params.update(depth=4096, limit=2048, load_slack=256)
    out = run_solver(n, cls, params=params, max_cycles=3_000_000)
    exp, rows = xg(n, cls, **(dict(depth=4096, alt_depth=4096) if small else {}))
    if exp == "empty" or out["rejected"]:
        return out
    assert RES[out["xg_res"]] == exp, (out["xg_res"], exp)
    if exp != "disabled":
        assert out["xg_rows"] == rows
    if exp == "unsat":
        assert out["result"] == 2 and out["conflicts"] == 0
        from pysat.solvers import Minisat22         # the XG UNSAT must be real
        with Minisat22(bootstrap_with=cls) as s:
            assert not s.solve()
    return out


@pytest.mark.parametrize("seed", range(60))
def test_fuzz(seed):
    check(*fuzz(seed))


@pytest.mark.parametrize("seed", range(100, 112))
def test_fuzz_small_store(seed):
    # 4K-word store: the scratch is often too small -> disabled path
    check(*fuzz(seed), small=True)


def test_basic():
    assert check(3, [[1, 2], [-1, -2], [1, -2], [-1, 2]])["xg_res"] == 3
    # parity chain x1^x2^x3 = 1, x3^x4 = 0, x1^x2^x4 = 0 -> inconsistent
    n, cls = 4, xor_cnf(None, [1, 2, 3], 1) + xor_cnf(None, [3, 4], 0) + xor_cnf(None, [1, 2, 4], 0)
    assert check(n, cls)["xg_res"] == 3
    # consistent system + missing clause
    assert check(4, xor_cnf(None, [1, 2, 3], 1)[:-1] + xor_cnf(None, [1, 2, 3], 0))["xg_res"] == 2
