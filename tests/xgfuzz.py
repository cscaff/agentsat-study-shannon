"""Adversarial generator of XOR-CNFs for XG (docs/xor.md) and the soundness check.

gen(seed) -> (nvars, dimacs clauses, info)
check(seed, **params) -> dict; raises AssertionError on any unsound/inconsistent answer.
CLI: python3 tests/xgfuzz.py N [start]   (runs N seeds, prints a summary)
"""
import random, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xgmodel import xg, load_clauses, reference_unsat, xg_contract


def xor_clauses(vs, rhs):
    """All 2^(k-1) clauses of x_vs = rhs (each forbids one assignment of parity rhs^1)."""
    k = len(vs)
    out = []
    for a in range(1 << k):
        if (bin(a).count('1') & 1) == rhs:
            continue                       # allowed assignment
        # forbid assignment a: clause is true unless x = a
        out.append([(-v if (a >> i) & 1 else v) for i, v in enumerate(vs)])
    return out


def gen(seed):
    r = random.Random(seed)
    n = r.randint(2, 60)
    kmax = r.choice([3, 4, 5, 7, 8])
    nx = r.randint(1, max(1, min(40, 3 * n)))
    assign = [r.randint(0, 1) for _ in range(n + 1)]
    mode = r.choice(['consistent', 'random', 'inconsistent', 'inconsistent'])
    cls, info = [], dict(mode=mode, dropped=0, k8=0)
    rows = []
    for _ in range(nx):
        k = min(n, r.randint(1, kmax))
        vs = r.sample(range(1, n + 1), k)
        if mode == 'consistent':
            rhs = sum(assign[v] for v in vs) & 1
        else:
            rhs = r.randint(0, 1)
        rows.append((vs, rhs))
    if mode == 'inconsistent' and len(rows) >= 2:
        # add the XOR-sum of a random subset with flipped rhs (keeps it short if possible)
        sub = r.sample(rows, r.randint(2, min(4, len(rows))))
        acc = {}
        rhs = 1
        for vs, b in sub:
            rhs ^= b
            for v in vs:
                acc[v] = acc.get(v, 0) ^ 1
        vs = [v for v, b in acc.items() if b]
        if 1 <= len(vs) <= 8:
            rows.append((vs, rhs))
    for vs, rhs in rows:
        cs = xor_clauses(vs, rhs)
        if len(vs) == 8:
            info['k8'] += 1
        if len(cs) > 1 and r.random() < 0.15:          # group missing exactly one clause
            cs.pop(r.randrange(len(cs)))
            info['dropped'] += 1
        if r.random() < 0.1 and len(cs) > 1:            # replace one clause by a duplicate of another
            cs[r.randrange(len(cs))] = list(cs[r.randrange(len(cs))])
            info['dropped'] += 1
        for c in cs:
            r.shuffle(c)
            if r.random() < 0.05:
                c.append(r.choice(c))                   # duplicate literal
            cls.append(c)
            if r.random() < 0.1:
                cls.append(r.sample(c, len(c)))         # duplicate clause (shuffled)
    for _ in range(r.randint(0, 3 * n) if r.random() < 0.6 else 0):  # random 3-SAT noise
        cls.append([r.choice([-1, 1]) * r.randint(1, n) for _ in range(r.randint(1, 4))])
    for _ in range(r.randint(0, 3)):                    # units
        v = r.randint(1, n)
        cls.append([v if r.random() < 0.5 else -v])
    for _ in range(r.randint(0, 3)):                    # tautologies
        v = r.randint(1, n)
        cls.append([v, -v, r.randint(1, n)])
    if r.random() < 0.1:                                # same var set, wrong-parity mix (adversarial)
        k = min(n, r.randint(2, 5))
        vs = r.sample(range(1, n + 1), k)
        for a in r.sample(range(1 << k), 1 << (k - 1)):
            cls.append([(-v if (a >> i) & 1 else v) for i, v in enumerate(vs)])
    r.shuffle(cls)
    return n, cls, info


def sat_solve(n, cls):
    from pysat.solvers import Minisat22
    with Minisat22(bootstrap_with=[c for c in cls]) as s:
        return s.solve()


def check(seed, **params):
    n, cls, info = gen(seed)
    stored, units, empty = load_clauses(n, cls)
    res = xg(n, stored, units, **params)
    en, rows, cu = xg_contract(n, stored, units, 57344)
    if cu:
        assert sat_solve(n, cls) is False, f"FALSE UNSAT (contract) seed={seed}"
        assert reference_unsat(n, cls), f"contract UNSAT but reference not, seed={seed}"
    if not params:
        assert cu == (en and reference_unsat(n, cls)), f"contract != reference, seed={seed}"
    out = dict(unsat=res.unsat, stop=res.stop, rows=res.rows, mode=info['mode'], sat=None)
    if res.unsat:
        out['sat'] = sat_solve(n, cls)
        assert out['sat'] is False, f"FALSE UNSAT seed={seed} params={params}"
        base = cls if params.get('use_units') else [c for c in cls if len(set(c)) >= 2]
        assert reference_unsat(n, base), f"golden UNSAT but reference not, seed={seed}"
    if not params and not res.stop:
        nounit = [c for c in cls if len(set(c)) >= 2]
        assert res.unsat == reference_unsat(n, nounit), f"golden != reference, seed={seed}"
    return out


def random_caps(seed):
    r = random.Random(seed * 7919 + 1)
    return dict(tsize=r.choice([16, 64, 256, 4096]), maxprobe=r.choice([None, 1, 4, 16]),
                maxpiv=r.choice([None, 1, 4, 20]), cyc_cap=r.choice([None, 50, 500, 5000]),
                use_units=r.random() < 0.5)


if __name__ == '__main__':
    N = int(sys.argv[1]); start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    from collections import Counter
    c = Counter()
    for s in range(start, start + N):
        o = check(s)
        c['unsat' if o['unsat'] else 'none'] += 1
        o2 = check(s, **random_caps(s))
        c['caps_unsat' if o2['unsat'] else 'caps_none'] += 1
        if o2['stop']:
            c['caps_stop_' + o2['stop']] += 1
    print(f"seeds {start}..{start + N - 1}: {dict(c)}  (all UNSATs confirmed by minisat, 0 false)")
