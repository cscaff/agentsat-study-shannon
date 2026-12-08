"""Adversarial fuzz for exactly-one rows in XG (tests/eomodel.py) vs minisat.
CLI: python3 tests/eofuzz.py N [start]"""
import random, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eomodel import xg_eo, eo_stage
from xgmodel import load_clauses, store_depth
from xgfuzz import sat_solve, xor_clauses


def gen(seed):
    r = random.Random(seed)
    kind = r.choice(['matching', 'matching', 'eo_mix', 'eo_mix', 'near_miss', 'neg_lit'])
    cls = []
    if kind == 'matching':                        # perfect matching of K_m (odd m -> UNSAT)
        m = r.randint(2, 7)
        e = {}
        for a in range(m):
            for b in range(a + 1, m):
                e[(a, b)] = len(e) + 1
        n = len(e)
        inc = lambda a: [e[(min(a, b), max(a, b))] for b in range(m) if b != a]
        for a in range(m):
            vs = inc(a)
            if vs:
                cls.append(list(vs))
                for i in range(len(vs)):
                    for j in range(i + 1, len(vs)):
                        cls.append([-vs[i], -vs[j]])
    else:
        n = r.randint(3, 40)
        for _ in range(r.randint(1, 10)):          # exactly-one groups
            vs = r.sample(range(1, n + 1), r.randint(1, min(n, 6)))
            cls.append(list(vs))
            for i in range(len(vs)):
                for j in range(i + 1, len(vs)):
                    cls.append([-vs[i], -vs[j]])
        for _ in range(r.randint(0, 6)):           # xor constraints
            vs = r.sample(range(1, n + 1), r.randint(1, min(n, 4)))
            cls += xor_clauses(vs, r.randint(0, 1))
    if kind == 'near_miss':                        # drop one negative binary
        bins = [i for i, c in enumerate(cls) if len(c) == 2 and c[0] < 0 and c[1] < 0]
        if bins:
            cls.pop(r.choice(bins))
    if kind == 'neg_lit':                          # negate one literal of a positive clause
        pos = [i for i, c in enumerate(cls) if len(c) >= 2 and all(x > 0 for x in c)]
        if pos:
            c = cls[r.choice(pos)]
            j = r.randrange(len(c))
            c[j] = -c[j]
    for _ in range(r.randint(0, 6)):               # noise, units, tautologies, dup literals
        k = r.randint(1, 4)
        cls.append([r.choice([-1, 1]) * r.randint(1, n) for _ in range(k)])
    if r.random() < 0.3:
        v = r.randint(1, n)
        cls.append([v, -v])
    for c in cls:
        r.shuffle(c)
        if r.random() < 0.03:
            c.append(c[0])
    r.shuffle(cls)
    perm = list(range(1, n + 1))
    r.shuffle(perm)
    cls = [[perm[abs(x) - 1] * (1 if x > 0 else -1) for x in c] for c in cls]
    if r.random() < 0.5:                          # scrambler-style polarity flips
        fl = [r.random() < 0.5 for _ in range(n + 1)]
        cls = [[-x if fl[abs(x)] else x for x in c] for c in cls]
        kind += '+flip'
    return n, cls, kind


def check(seed):
    n, cls, kind = gen(seed)
    st, un, empty = load_clauses(n, cls)
    if empty:
        return None
    en, neo, unsat = xg_eo(n, st, un, store_depth(n, len(cls), sum(map(len, cls))))
    en2, neo2, unsat2 = eo_stage(n, st, un, store_depth(n, len(cls), sum(map(len, cls))))
    if unsat or unsat2:
        assert sat_solve(n, cls) is False, f"FALSE UNSAT seed={seed} kind={kind}"
    return kind, unsat2


if __name__ == '__main__':
    from collections import Counter
    N = int(sys.argv[1]); s0 = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    c = Counter(check(s) for s in range(s0, s0 + N))
    print(f"seeds {s0}..{s0 + N - 1}: 0 false UNSAT;", dict(c))
