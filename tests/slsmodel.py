"""Python port of sls_run() in model/cdcl.c (docs/sls.md): the exact flip sequence the
hardware SLS engine (sls.py) must reproduce. Also the hardware fit test."""

SEED = 0x2545F491
W = [65535, 15716, 6817, 3769, 2380, 1635, 1190, 904, 709, 571, 469, 392, 332, 285, 248, 217]
M32 = 0xFFFFFFFF


def prep(cls):
    """Dedupe literals, drop tautologies (units kept). Lit = 2*v + neg."""
    out = []
    for c in cls:
        seen, cl, taut = set(), [], False
        for x in c:
            l = 2 * abs(x) + (x < 0)
            if l in seen:
                continue
            if l ^ 1 in seen:
                taut = True
            seen.add(l)
            cl.append(l)
        if not taut:
            out.append(cl)
    return out


def fits(nvars, cls, vbits=9, nlbits=12, ncbits=11, maxlen=64, maxocc=255):
    """Hardware fit test of sls.py (raw counts during load, occurrences after prep)."""
    if not 1 <= nvars < (1 << vbits) or any(len(c) == 0 for c in cls):
        return False
    if sum(map(len, cls)) > (1 << nlbits) or len(cls) > (1 << ncbits):
        return False
    if any(len(c) > maxlen for c in cls):
        return False
    occ = {}
    for c in prep(cls):
        for l in c:
            occ[l] = occ.get(l, 0) + 1
    return max(occ.values(), default=0) <= maxocc


class SLSModel:
    def __init__(self, nvars, cls):
        self.n = nvars
        self.cl = prep(cls)
        self.x = SEED

    def rng(self):
        x = self.x
        x ^= (x << 13) & M32
        x ^= x >> 17
        x ^= (x << 5) & M32
        self.x = x
        return x

    def run(self, maxflips=10**9):
        n, cl = self.n, self.cl
        occ = [[] for _ in range(2 * n + 2)]
        for ci, c in enumerate(cl):
            for l in c:
                occ[l].append(ci)
        a = [0] * (n + 1)
        for v in range(1, n + 1):
            a[v] = self.rng() & 1
        nt = [sum(a[l >> 1] == (1 - (l & 1)) for l in c) for c in cl]
        ul, up = [], [0] * len(cl)
        for ci in range(len(cl)):
            if nt[ci] == 0:
                up[ci] = len(ul)
                ul.append(ci)
        flips = 0
        self.trace = []
        self.snap = []
        while ul and flips < maxflips:
            c = cl[ul[(self.rng() * len(ul)) >> 32]]
            w = []
            for l in c:
                br = sum(nt[d] == 1 for d in occ[l ^ 1])
                w.append(W[min(br, 15)])
            r = (self.rng() * sum(w)) >> 32
            i = 0
            while i < len(c) - 1 and r >= w[i]:
                r -= w[i]
                i += 1
            v = c[i] >> 1
            self.trace.append(v)
            self.snap.append((list(ul), list(nt), list(a)))
            a[v] ^= 1
            flips += 1
            tl = 2 * v + (0 if a[v] else 1)
            for d in occ[tl]:
                nt[d] += 1
                if nt[d] == 1:
                    p = up[d]
                    last = ul.pop()
                    if p < len(ul):
                        ul[p] = last
                        up[last] = p
            for d in occ[tl ^ 1]:
                nt[d] -= 1
                if nt[d] == 0:
                    up[d] = len(ul)
                    ul.append(d)
        self.flips, self.a = flips, a
        return not ul
