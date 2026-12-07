"""Detect XOR constraints in a CNF (full 2^(k-1) clause sets) and test GF(2) consistency."""
import sys, lzma, itertools
from collections import defaultdict

def read(path):
    op = lzma.open if path.endswith('.xz') else open
    cls = []
    with op(path, 'rt') as f:
        for line in f:
            if not line.strip() or line[0] in 'cp%': continue
            for t in line.split():
                v = int(t)
                if v == 0:
                    cls.append(cur); cur = []
                else:
                    cur.append(v) if 'cur' in dir() else None
    return cls

def read2(path):
    op = lzma.open if path.endswith('.xz') else open
    toks = []
    with op(path, 'rt') as f:
        for line in f:
            if not line.strip() or line[0] in 'cp%': continue
            toks.extend(int(t) for t in line.split())
    cls, cur = [], []
    for v in toks:
        if v == 0: cls.append(cur); cur = []
        else: cur.append(v)
    return cls

def scan(cls):
    groups = defaultdict(set)
    for i, c in enumerate(cls):
        vs = tuple(sorted(set(abs(l) for l in c)))
        if len(vs) != len(c): continue
        # parity of negations
        neg = sum(1 for l in c if l < 0) & 1
        sig = frozenset(c)
        groups[vs].add((sig, neg, i))
    xors = []; covered = set()
    for vs, items in groups.items():
        k = len(vs)
        for par in (0, 1):
            sel = [it for it in items if it[1] == par]
            sigs = set(it[0] for it in sel)
            if len(sigs) >= (1 << (k - 1)):
                # clause with even #neg forbids assignment ... rhs: XOR of vars = 1 if par even? derive:
                # clause (x1 v x2 ...) with 0 negs forbids all-false => xor != 0 when k odd? use direct:
                # forbidden assignment of clause = negation of literals; all forbidden assignments share
                # parity p = (#positive literals forbidden as False..) -> forbidden have sum = neg count parity
                # so allowed parity = 1 - par... rhs = (par ^ 1)
                xors.append((vs, par ^ 1))
                covered.update(it[2] for it in sel)
    return xors, covered

def gauss(xors, nv):
    rows = []
    for vs, rhs in xors:
        m = 0
        for v in vs: m ^= 1 << v
        rows.append(m | (rhs << 0))  # bit0 = rhs (vars start at 1)
    piv = {}
    for r in rows:
        while r >> 1:
            h = r.bit_length() - 1
            if h in piv: r ^= piv[h]
            else: piv[h] = r; break
        else:
            if r & 1: return 'UNSAT', len(piv)
    return 'CONSISTENT', len(piv)

if __name__ == '__main__':
    for p in sys.argv[1:]:
        cls = read2(p)
        nv = max(abs(l) for c in cls for l in c)
        xors, cov = scan(cls)
        res, rank = gauss(xors, nv) if xors else ('-', 0)
        ks = sorted(set(len(v) for v, _ in xors))
        print(f"{p.split('/')[-1][:18]:18} nv={nv:5} ncl={len(cls):5} xors={len(xors):4} k={ks} covered={len(cov)}/{len(cls)} gauss={res} rank={rank}")
