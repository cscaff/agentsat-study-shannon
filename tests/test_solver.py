"""Simulation tests of the CDCL core against tests/hwmodel.py and pysat."""
import random
import pytest
from simhelp import run_solver
from hwmodel import Model
from slsmodel import SLSModel, fits

# Small parameters so restarts, reduce and stamp renumbering happen in short runs.
SMALL_HW = dict(depth=4096, limit=2048, load_slack=256, luby_shift=2, reduce_first=6,
                reduce_inc=2, stamp_bits=7, ema=False)
FULL_MODEL = dict(store_words=53248, max_vars=2047, ema=True)   # Core defaults


def full_model(n, cls):
    """Model params of the full-size Solver: SLS-in-store mode (header fits the SLS)
    runs the CDCL with STORE_WORDS 36864."""
    alt = 0 < n < 512 and len(cls) <= 2048 and sum(map(len, cls)) <= 4096
    return dict(FULL_MODEL, store_words=36864) if alt else FULL_MODEL
SMALL_MODEL = dict(store_words=2048, load_slack=256, restart_base=4, reduce_first=6,
                   reduce_inc=2)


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


def check_sls_win(n, cls, out):
    """SLS answered: model valid, flip count and assignment as the SLS model."""
    assert out["result"] == 1 and fits(n, cls)
    a = set(out["model"])
    assert all(any(l in a for l in c) for c in cls)
    S = SLSModel(n, cls)
    assert S.run() and S.flips == out["flips"]
    assert [v + 1 if S.a[v + 1] else -(v + 1) for v in range(n)] == out["model"]


def check(n, cls, small=False, **kw):
    params = SMALL_HW if small else {}
    out = run_solver(n, cls, params=params, **kw)
    assert not out.get("timeout")
    M = Model(n, cls, **(SMALL_MODEL if small else full_model(n, cls)))
    exp = M.solve()
    if out["sls_won"]:
        assert exp == 1
        check_sls_win(n, cls, out)
        # CDCL counts: same instance with the SLS engine disabled (full store)
        out = run_solver(n, cls, params={**params, "sls": None}, **kw)
        assert not out.get("timeout")
        M = Model(n, cls, **(SMALL_MODEL if small else FULL_MODEL))
        M.solve()
    assert out["result"] == exp
    if exp == 1:
        a = set(out["model"])
        assert all(any(l in a for l in c) for c in cls)
    got = (out["conflicts"], out["decisions"], out["props"], out["reduces"])
    assert got == (M.conflicts, M.decisions, M.props, M.reduces)
    return out


@pytest.mark.parametrize("seed", range(20))
def test_random(seed):
    n, cls = rnd_cnf(seed)
    check(n, cls)


@pytest.mark.parametrize("seed", range(100, 120))
def test_random_small_params(seed):
    n, cls = rnd_cnf(seed, 20, 60)
    check(n, cls, small=True)


def test_trivial():
    assert run_solver(0, [])["result"] == 1
    assert run_solver(3, [[1, -1], [2, 2, -3]])["result"] == 1
    assert run_solver(2, [[1], [-1]])["result"] == 2
    assert run_solver(2, [[1, 2], []])["result"] == 2


def hard3sat(seed, n):
    r = random.Random(seed)
    return n, [[r.choice([-1, 1]) * v for v in r.sample(range(1, n + 1), 3)]
               for _ in range(int(n * 4.26))]


@pytest.mark.parametrize("seed", range(200, 206))
def test_hard3sat_small_params(seed):
    n, cls = hard3sat(seed, 50)
    check(n, cls, small=True, max_cycles=5_000_000)


EMERG_HW = dict(depth=4096, limit=1300, load_slack=200, luby_shift=2, reduce_first=1000,
                reduce_inc=2, stamp_bits=7, ema=False)
EMERG_MODEL = dict(store_words=1300, load_slack=200, restart_base=4, reduce_first=1000,
                   reduce_inc=2)


@pytest.mark.parametrize("seed", [301, 302, 305, 311])
def test_emergency_reduce(seed):
    n, cls = hard3sat(seed, 40)
    out = run_solver(n, cls, params=EMERG_HW, max_cycles=5_000_000)
    M = Model(n, cls, **EMERG_MODEL)
    assert out["result"] == M.solve()
    if out["sls_won"]:
        check_sls_win(n, cls, out)
        out = run_solver(n, cls, params={**EMERG_HW, "sls": None}, max_cycles=5_000_000)
    assert M.emergs > 0
    got = (out["conflicts"], out["decisions"], out["props"], out["reduces"])
    assert got == (M.conflicts, M.decisions, M.props, M.reduces)
    if M.result == 1:
        a = set(out["model"])
        assert all(any(l in a for l in c) for c in cls)


def sat3(seed, n, ratio=4.0):
    r = random.Random(seed)
    return n, [[r.choice([-1, 1]) * v for v in r.sample(range(1, n + 1), 3)]
               for _ in range(int(n * ratio))]


def test_sls_wins():
    # random 3-SAT below threshold: SLS (357 flips) beats CDCL (~56 conflicts so far)
    n, cls = sat3(1, 80)
    out = check(n, cls)
    assert out["result"] == 1
    first = run_solver(n, cls)
    assert first["sls_won"] and first["info"] == 8


def test_max_vars():
    # VAR_BITS 11: var 2047 is the largest; 2048 is rejected (C model -N 2047)
    out = run_solver(2047, [[2047, -1], [1], [-2046, -2047]], max_cycles=200_000)
    assert out["result"] == 1 and 2047 in out["model"] and -2046 in out["model"]
    out = run_solver(2048, [[2048, 1]], max_cycles=200_000)
    assert out["rejected"]


# G1 EMA restarts with low thresholds so that short runs restart (real: 50 / 4096)
EMA_HW = dict(depth=4096, limit=2048, load_slack=256, reduce_first=6, reduce_inc=2,
              stamp_bits=7, ema=True, ema_min_since=3, ema_min_conflicts=8)
EMA_MODEL = dict(store_words=2048, load_slack=256, reduce_first=6, reduce_inc=2, ema=True,
                 ema_min_since=3, ema_min_conflicts=8)


@pytest.mark.parametrize("seed", range(400, 412))
def test_ema_restarts(seed):
    n, cls = hard3sat(seed, 50)
    out = run_solver(n, cls, params={**EMA_HW, "sls": None}, max_cycles=5_000_000)
    M = Model(n, cls, **EMA_MODEL)
    assert out["result"] == M.solve()
    got = (out["conflicts"], out["decisions"], out["props"], out["reduces"])
    assert got == (M.conflicts, M.decisions, M.props, M.reduces)
    if M.result == 1:
        a = set(out["model"])
        assert all(any(l in a for l in c) for c in cls)
