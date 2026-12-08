"""Prototype: literal-level EO (polarity-robust). A clause (len >= 2) whose every literal pair
(l1, l2) has a binary clause (-l1 v -l2) is exactly-one over its literals => XOR(vars) =
1 ^ (#negative literals & 1). Rows = units + these; UNSAT iff inconsistent."""
import collections


def eo_lit(nvars, stored, units):
    G = collections.defaultdict(set)
    for c in stored:
        if len(c) == 2:
            a, b = c[0] ^ 1, c[1] ^ 1
            G[a].add(b); G[b].add(a)
    rows = [(1 << (u >> 1)) | (1 - (u & 1)) for u in units]
    for c in stored:
        if len(c) >= 2 and all(c[j] in G[c[i]] for i in range(len(c)) for j in range(i + 1, len(c))):
            r = 1 ^ (sum(l & 1 for l in c) & 1)
            for l in c:
                r ^= 1 << (l >> 1)
            rows.append(r)
    piv = {}
    for r in rows:
        while r >> 1:
            h = r.bit_length() - 1
            if h in piv:
                r ^= piv[h]
            else:
                piv[h] = r
                break
        else:
            if r & 1:
                return True
    return False
