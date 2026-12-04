"""Simulation tests of the CDCL core against tests/hwmodel.py and pysat."""
import random
import pytest
from simhelp import run_solver
from hwmodel import Model


def rnd_cnf(seed, nmin=3, nmax=40):
    r = random.Random(seed)
    n = r.randint(nmin, nmax)
    m = int(n * r.uniform(3.8, 4.6))
    cls = []
    for _ in range(m):
        k = 3 if r.random() < 0.85 else r.randint(1, 6)
        cls.append([r.choice([-1, 1]) * r.randint(1, n) for _ in range(k)])
    if r.random() < 0.1:
        cls.append([])
    return n, cls


def check(n, cls, **kw):
    out = run_solver(n, cls, **kw)
    assert not out.get("timeout")
    M = Model(n, cls)
    exp = M.solve()
    assert out["result"] == exp
    if exp == 1:
        a = set(out["model"])
        assert all(any(l in a for l in c) for c in cls)
    assert (out["conflicts"], out["decisions"]) == (M.conflicts, M.decisions)
    return out


@pytest.mark.parametrize("seed", range(40))
def test_random(seed):
    n, cls = rnd_cnf(seed)
    check(n, cls)


def test_trivial():
    assert run_solver(0, [])["result"] == 1
    assert run_solver(3, [[1, -1], [2, 2, -3]])["result"] == 1
    assert run_solver(2, [[1], [-1]])["result"] == 2
    assert run_solver(2, [[1, 2], []])["result"] == 2
