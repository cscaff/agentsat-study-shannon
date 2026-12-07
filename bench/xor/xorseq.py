"""Hardware-friendly XOR detection: only consecutive clauses with identical var sequence
(after optional sort). Verifies every detected XOR semantically by brute force, then Gauss."""
import sys, itertools
sys.path.insert(0, __import__('os').path.dirname(__file__))
from xorscan import read2, gauss

def detect(cls, sort_lits, kmax=7):
    xors = []
    i = 0; n = len(cls)
    while i < n:
        c = cls[i]
        key = lambda c: tuple(sorted(abs(l) for l in c)) if sort_lits else tuple(abs(l) for l in c)
        vs = key(c); k = len(vs)
        if k < 1 or k > kmax or len(set(vs)) != k:
            i += 1; continue
        masks = [set(), set()]
        j = i
        while j < n and len(cls[j]) == k and key(cls[j]) == vs:
            sgn = {abs(l): (l < 0) for l in cls[j]}
            pat = tuple(sgn[v] for v in vs)
            masks[sum(pat) & 1].add(pat)
            j += 1
        for par in (0, 1):
            if len(masks[par]) == 1 << (k - 1):
                xors.append((vs, par ^ 1))
        i = max(j, i + 1)
    return xors

def verify(cls, xors):
    cs = set(frozenset(c) for c in cls)
    for vs, rhs in xors:
        for a in itertools.product((0, 1), repeat=len(vs)):
            if (sum(a) & 1) != rhs:
                # assignment a must be forbidden by a clause whose literals are all false under a
                cl = frozenset(v if a[t] == 0 else -v for t, v in enumerate(vs))
                if cl not in cs: return False
    return True

if __name__ == '__main__':
    for p in sys.argv[1:]:
        cls = read2(p)
        nv = max(abs(l) for c in cls for l in c)
        out = []
        for s in (False, True):
            x = detect(cls, s)
            ok = verify(cls, x)
            r = gauss(x, nv) if x else ('-', 0)
            out.append(f"sort={int(s)} xors={len(x)} ok={ok} {r[0]}")
        print(f"{p.split('/')[-1][:18]:18}", ' | '.join(out))
