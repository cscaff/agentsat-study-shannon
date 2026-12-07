"""Reference model of the hardware XG pre-phase (docs/xor.md; solver.py XG states).

Result: 'unsat', 'continue' or 'disabled' (no room in the store scratch), plus the number
of rows fed to elimination (units + detected XORs). Order- and hash-independent.
"""
from slsmodel import prep


def xg(nvars, clauses, depth=57344, alt_depth=40960, header=None):
    cl = [[(l >> 1) * (-1 if l & 1 else 1) for l in c] for c in prep(clauses)]  # load prep
    if any(len(c) == 0 for c in cl):
        return "empty", 0
    units = [c[0] for c in cl if len(c) == 1]
    stored = [c for c in cl if len(c) >= 2]
    ncl, nl = header if header else (len(clauses), sum(map(len, clauses)))
    alt = 0 < nvars < 512 and ncl <= 2048 and nl <= 4096
    D = alt_depth if alt else depth
    top = sum(len(c) + 3 for c in stored)
    ut = D - 1 - len(units)
    ncand = sum(1 for c in stored if 2 <= len(c) <= 7)
    E = 1 << ncand.bit_length()
    W = (nvars + 16) >> 4
    need = 17 * E + (nvars + 2) * W + nvars + 1
    if nvars == 0 or need > ut + 1 - top:
        return "disabled", 0
    rows = [({abs(u)}, 1 if u > 0 else 0) for u in units]
    groups = {}
    for c in stored:
        k = len(c)
        if k > 7:
            continue
        lits = sorted(c, key=abs)
        s = [1 if l < 0 else 0 for l in lits]
        p = sum(s) & 1
        idx = sum(b << i for i, b in enumerate(s[:k - 1]))
        key = (tuple(abs(l) for l in lits), p)
        g = groups.setdefault(key, set())
        if idx not in g:
            g.add(idx)
            if len(g) == 1 << (k - 1):
                rows.append((set(key[0]), p ^ 1))
    piv = {}
    for i, (vs, r) in enumerate(rows):
        v = 0
        for x in vs:
            v |= 1 << x
        v |= r
        while v >> 1:
            h = v.bit_length() - 1
            if h in piv:
                v ^= piv[h]
            else:
                piv[h] = v
                break
        else:
            if v & 1:
                return "unsat", i + 1
    return "continue", len(rows)
