"""Prototype: literal-level AMO (polarity-robust) with best-fit cover and rotated retries.
Adjacency between LITERALS: l1 ~ l2 iff a binary clause (-l1 v -l2) exists. Q = clauses (len>=3,
any polarity), var-disjoint, greedy in store order, adjacent (some literal pair) to every Q clause.
Cover: literals of Q (rotated round-robin order, attempt t), best-fit (largest class whose
members are all adjacent). Sound: each Q clause needs >= 1 true literal; a class holds <= 1 true
literal; occurrence counting as in docs/amo.md."""
import collections


def amo_lit(nvars, stored, attempts=8, positive_only=False):
    global qlit
    qlit = set()
    G = collections.defaultdict(set)
    for c in stored:
        if len(c) == 2:
            a, b = c[0] ^ 1, c[1] ^ 1          # (x v y) => (-x) and (-y) are not both true
            G[a].add(b); G[b].add(a)
    gid = {}; Q = []
    for c in stored:
        if len(c) < 3 or (positive_only and any(l & 1 for l in c)):
            continue
        if any((l >> 1) in gid for l in c):
            continue
        # adjacency to a Q clause: some literal of c adjacent to some literal of q
        hits = {gid[b >> 1] for l in c for b in G[l] if (b >> 1) in gid and b in qlit}
        if hits != set(range(len(Q))):
            continue
        Q.append(list(c))
        for l in c:
            gid[l >> 1] = len(Q) - 1
            qlit.add(l)
    if len(Q) < 2:
        return False, len(Q), 0
    lm = max(map(len, Q)); best = None
    for t in range(attempts):
        order = [q[(k + t * (qi + 1)) % len(q)] for k in range(lm) for qi, q in enumerate(Q) if k < len(q)]
        classes = []
        for l in order:
            cand = [cl for cl in classes if cl <= G[l]]
            if cand:
                max(cand, key=len).add(l)
            else:
                classes.append({l})
        best = len(classes) if best is None else min(best, len(classes))
        if len(classes) < len(Q):
            return True, len(Q), len(classes)
    return False, len(Q), best


qlit = set()
