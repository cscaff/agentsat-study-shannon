"""XG + exactly-one rows (proposal (2), 2026-12-08). Golden model, result level.

An all-positive stored clause (len >= 2) whose every pair of vars has a stored binary clause
(-a v -b) is EXACTLY-ONE, so XOR(vars) = 1 is implied. Rows = XG rows (units each + complete XOR
groups, tests/xgref.py) + these EO rows. UNSAT iff enabled and the system is inconsistent.
Load prep guarantees distinct vars and no tautologies in stored clauses; units are rows already.

Proposed as a SEPARATE stage after XG (continue or disabled) and before/with AMO (it can reuse
AMO's ADJ matrix): rows = units (each) + EO rows only (XG's XOR table may be disabled, e.g. MRB0-106
has 3990 binaries -> E = 4096 -> XG disabled). ENABLED iff ADJ + Gauss fit the scratch:
(nvars+1)*S + (nvars+2)*W + nvars+1 <= ut + 1 - top, W = (nvars+16)>>4, S = pow2 >= W.
xg_eo() (XG rows + EO rows together) is kept for reference.
Polarity normalisation (docs/amo.md): signs are read as lit ^ FL[var] (consistent renaming, sound);
FL adds nvars+1 scratch words.
"""
from xgmodel import xg_enabled


def eo_rows(stored):
    neg = set()
    for c in stored:
        if len(c) == 2 and (c[0] & 1) and (c[1] & 1):
            neg.add((min(c[0] >> 1, c[1] >> 1), max(c[0] >> 1, c[1] >> 1)))
    rows = []
    for c in stored:
        if len(c) < 2 or any(l & 1 for l in c):
            continue
        vs = [l >> 1 for l in c]
        if all((min(a, b), max(a, b)) in neg for i, a in enumerate(vs) for b in vs[i + 1:]):
            rows.append((tuple(vs), 1))
    return rows


def eo_need(nvars, stored, units):
    ncand = sum(1 for c in stored if 2 <= len(c) <= 7)
    E = 1 << ncand.bit_length()
    W = (nvars + 16) >> 4
    S = 1
    while S < W:
        S <<= 1
    return 17 * E + (nvars + 2) * W + nvars + 1 + (nvars + 1) * S


def xg_eo(nvars, stored, units, D):
    """-> (enabled, n_eo_rows, unsat)"""
    top = sum(len(c) + 3 for c in stored)
    ut = D - 1 - len(units)
    en = xg_enabled(nvars, stored, units, D) and eo_need(nvars, stored, units) <= ut + 1 - top
    if not en:
        return False, 0, False
    rows = [((u >> 1,), 1 - (u & 1)) for u in units]
    groups = {}
    for c in stored:
        k = len(c)
        if not 2 <= k <= 7:
            continue
        sl = sorted(c, key=lambda l: l >> 1)
        vs = tuple(l >> 1 for l in sl)
        sg = sum((l & 1) << i for i, l in enumerate(sl))
        p = bin(sg).count('1') & 1
        groups.setdefault((vs, p), set()).add(sg & ((1 << (k - 1)) - 1))
    for (vs, p), ix in groups.items():
        if len(ix) == 1 << (len(vs) - 1):
            rows.append((vs, p ^ 1))
    eo = eo_rows(stored)
    rows += eo
    piv = {}
    for vs, rhs in rows:
        r = rhs
        for v in vs:
            r ^= 1 << v
        while r >> 1:
            h = r.bit_length() - 1
            if h in piv:
                r ^= piv[h]
            else:
                piv[h] = r
                break
        else:
            if r & 1:
                return True, len(eo), True
    return True, len(eo), False


def eo_stage(nvars, stored, units, D):
    """Separate EO stage -> (enabled, n_eo_rows, unsat); rows = units + EO rows."""
    top = sum(len(c) + 3 for c in stored)
    ut = D - 1 - len(units)
    W = (nvars + 16) >> 4
    S = 1
    while S < W:
        S <<= 1
    if nvars < 1 or (nvars + 1) * S + (nvars + 2) * W + nvars + 1 + (nvars + 1) > ut + 1 - top:
        return False, 0, False                       # ... + FL (nvars+1 words)
    from amomodel import flips
    fl = flips(nvars, stored)                        # polarity normalisation (renaming)
    stored = [[l ^ fl[l >> 1] for l in c] for c in stored]
    units = [u ^ fl[u >> 1] for u in units]
    eo = eo_rows(stored)
    rows = [((u >> 1,), 1 - (u & 1)) for u in units] + eo
    piv = {}
    for vs, rhs in rows:
        r = rhs
        for v in vs:
            r ^= 1 << v
        while r >> 1:
            h = r.bit_length() - 1
            if h in piv:
                r ^= piv[h]
            else:
                piv[h] = r
                break
        else:
            if r & 1:
                return True, len(eo), True
    return True, len(eo), False
