"""AMO pre-phase golden model (docs/amo.md): pigeonhole counting over the clause store.
UNSAT-only. amo(nvars, stored, units, D) -> AMOResult(enabled, q, classes, unsat, stop)

stored: clauses in store order after load prep (len >= 2, lit = var<<1 | neg), as
xgmodel.load_clauses returns. D: physical store depth (xgmodel.store_depth).
"""
from dataclasses import dataclass

QMAX = 64
ATTEMPTS = 8


@dataclass
class AMOResult:
    enabled: bool = False
    q: int = 0            # |Q|
    classes: int = 0      # AMO classes opened (at the end or when stopped)
    unsat: bool = False
    stop: str = ""        # "", "disabled", "small" (|Q| < 2), "cover" (every attempt reached |Q|)
    attempts: int = 0     # cover attempts used


def amo_need(nvars, top):
    """scratch words: ADJ rows and CLS rows have a power-of-two stride S >= Wn = (nvars+16)>>4."""
    Wn = (nvars + 16) >> 4
    S = 1
    while S < Wn:
        S <<= 1
    return (nvars + 1) * S + (nvars + 1) + QMAX + QMAX * S + (nvars + 1) + QMAX   # ... + FL + SZ


def flips(nvars, stored):
    """FL[v] = sign of v's last occurrence (store order, literal order) in a clause of len >= 3."""
    fl = [0] * (nvars + 1)
    for c in stored:
        if len(c) >= 3:
            for l in c:
                fl[l >> 1] = l & 1
    return fl


def normalise(nvars, stored):
    """Polarity normalisation: lit ^ FL[var] (a consistent per-variable renaming: SAT/UNSAT kept)."""
    fl = flips(nvars, stored)
    return [[l ^ fl[l >> 1] for l in c] for c in stored]


def amo(nvars, stored, units, D):
    R = AMOResult()
    top = sum(len(c) + 3 for c in stored)
    ut = D - 1 - len(units)
    if nvars < 1 or amo_need(nvars, top) > ut + 1 - top:
        R.stop = "disabled"
        return R
    R.enabled = True
    stored = normalise(nvars, stored)
    # B: adjacency of all-negative binary clauses
    adj = [set() for _ in range(nvars + 1)]
    for c in stored:
        if len(c) == 2 and (c[0] & 1) and (c[1] & 1):
            a, b = c[0] >> 1, c[1] >> 1
            adj[a].add(b)
            adj[b].add(a)
    # C: greedy Q in store order
    gid = [0] * (nvars + 1)
    Q = []
    for c in stored:
        if len(c) < 3 or any(l & 1 for l in c):
            continue
        if len(Q) >= QMAX:
            break
        vs = [l >> 1 for l in c]
        if any(gid[v] for v in vs):
            continue
        hit = 0
        for v in vs:
            for b in adj[v]:
                if gid[b]:
                    hit |= 1 << (gid[b] - 1)
        if hit != (1 << len(Q)) - 1:
            continue
        Q.append(vs)
        for v in vs:
            gid[v] = len(Q)
    R.q = len(Q)
    if len(Q) < 2:
        R.stop = "small"
        return R
    # D (Fix B): up to ATTEMPTS greedy clique covers. Attempt t visits literal position k = 0..Lmax-1,
    # and for each Q clause q (index qi, in Q order) with len(q) > k the literal at index
    # (k + t*(qi+1)) mod len(q). BEST-FIT: v joins the largest class (ties: lowest index) whose
    # members are all adjacent to v; if none, a new class, unless #classes+1 >= |Q| (attempt fails).
    # UNSAT as soon as an attempt finishes (then #classes < |Q|).
    lmax = max(len(x) for x in Q)
    for t in range(ATTEMPTS):
        R.attempts = t + 1
        classes = []
        failed = False
        for k in range(lmax):
            for qi, vs in enumerate(Q):
                if k >= len(vs):
                    continue
                v = vs[(k + t * (qi + 1)) % len(vs)]
                best = None
                for cl in classes:
                    if cl <= adj[v] and (best is None or len(cl) > len(best)):
                        best = cl
                if best is not None:
                    best.add(v)
                elif len(classes) + 1 >= len(Q):
                    failed = True
                    break
                else:
                    classes.append({v})
            if failed:
                break
        if not failed:
            R.classes = len(classes)
            R.unsat = True
            return R
        R.classes = len(classes) + 1
    R.stop = "cover"
    return R
