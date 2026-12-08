"""Adversarial generator for the AMO pre-phase (docs/amo.md) + soundness check vs minisat.
CLI: python3 tests/amofuzz.py N [start]"""
import random, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from amomodel import amo
from xgmodel import load_clauses, store_depth
from xgfuzz import sat_solve


def gen(seed):
    r = random.Random(seed)
    V, C = r.randint(2, 9), r.randint(1, 6)
    n = V * C + r.randint(0, 6)
    var = lambda v, c: v * C + c + 1
    cls, kind = [], r.choice(['colour', 'colour', 'miss_pair', 'share_var', 'neg_lit', 'php', 'joker', 'joker', 'kclique', 'kclique'])
    p = r.choice([1.0, 1.0, 0.9, 0.7])
    for v in range(V):
        cls.append([var(v, c) for c in range(C)])
    for u in range(V):
        for v in range(u + 1, V):
            if r.random() < p:
                for c in range(C):
                    cls.append([-var(u, c), -var(v, c)])
    if kind == 'kclique':             # k-clique encoding (023 family): positions x vertices
        K, M = r.randint(2, 6), r.randint(2, 9)
        n = K * M + r.randint(0, 3)
        var = lambda i, u: i * M + u + 1
        nonedge = {(a, b) for a in range(M) for b in range(a + 1, M) if r.random() < 0.3}
        cls = [[var(i, u) for u in range(M)] for i in range(K)]
        for i in range(K):
            for u in range(M):
                for u2 in range(u + 1, M):
                    if r.random() < 0.9:
                        cls.append([-var(i, u), -var(i, u2)])
        for i in range(K):
            for j in range(i + 1, K):
                for u in range(M):
                    for u2 in range(M):
                        if u == u2 or (min(u, u2), max(u, u2)) in nonedge:
                            cls.append([-var(i, u), -var(j, u2)])
    elif kind == 'miss_pair':           # drop one binary (clique missing one pair)
        bins = [i for i, c in enumerate(cls) if len(c) == 2]
        if bins:
            cls.pop(r.choice(bins))
    elif kind == 'share_var':         # two ALO clauses share a variable
        a, b = r.sample(range(V), 2) if V >= 2 else (0, 0)
        cls[b].append(cls[a][0])
    elif kind == 'neg_lit':           # one ALO literal negated
        g = r.randrange(V)
        j = r.randrange(len(cls[g]))
        cls[g][j] = -cls[g][j]
    elif kind == 'joker':             # a fresh var in two groups, adjacent to many others
        j = V * C + 1
        n = max(n, j)
        a, b = r.sample(range(V), 2)
        cls[a].append(j); cls[b].append(j)
        q = r.random()
        for v in range(V):
            for c in range(C):
                if v not in (a, b) and r.random() < q:
                    cls.append([-j, -var(v, c)])
    elif kind == 'php':               # extra AMO inside groups (exactly-one), harmless
        for v in range(V):
            for c1 in range(C):
                for c2 in range(c1 + 1, C):
                    if r.random() < 0.5:
                        cls.append([-var(v, c1), -var(v, c2)])
    for _ in range(r.randint(0, 8)):  # noise
        cls.append([r.choice([-1, 1]) * r.randint(1, n) for _ in range(r.randint(1, 4))])
    for _ in range(r.randint(0, 2)):  # positive noise clauses (become Q candidates)
        cls.append([r.randint(1, n) for _ in range(r.randint(3, 5))])
    for c in cls:
        r.shuffle(c)
        if r.random() < 0.03:
            c.append(c[0])            # duplicate literal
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
    res = amo(n, st, un, store_depth(n, len(cls), sum(map(len, cls))))
    if res.unsat:
        assert sat_solve(n, cls) is False, f"FALSE UNSAT seed={seed} kind={kind}"
    return res, kind


if __name__ == '__main__':
    from collections import Counter
    N = int(sys.argv[1]); s0 = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    c = Counter()
    for s in range(s0, s0 + N):
        o = check(s)
        if o:
            c[(o[1], 'UNSAT' if o[0].unsat else o[0].stop or 'cont')] += 1
    print(f"seeds {s0}..{s0 + N - 1}: 0 false UNSAT;", dict(sorted(c.items())))
