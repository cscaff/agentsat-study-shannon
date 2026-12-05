"""Python behavioural model of the hardware CDCL (same decisions as solver.py).

Used by the simulation tests to check conflict/decision counts exactly.
The authoritative spec is docs/algorithm.md; this mirrors the hardware.
"""

LEN_MASK = 0xFFF
LEARNED = 1 << 12
GLUE = 1 << 13
USED = 1 << 14


class Model:
    def __init__(self, nvars, clauses, store_words=61440, load_slack=1024, restart_base=256,
                 reduce_first=2000, reduce_inc=300, ema=False, max_vars=4095,
                 ema_min_since=50, ema_min_conflicts=4096):
        # ema: EMA restarts (docs/algorithm.md v2, C model -G 1) instead of Luby.
        # max_vars: nvars above it -> rejected (C model -N; VAR_BITS 11 -> 2047).
        self.n = n = nvars
        self.ema = ema
        self.ema_min_since, self.ema_min_conflicts = ema_min_since, ema_min_conflicts  # (hw tests)
        self.store = [0] * (store_words + nvars + 4)
        self.depth = store_words
        self.reduce_first, self.reduce_inc = reduce_first, reduce_inc
        self.restart_base = restart_base
        self.reduces = 0
        self.trace = False
        self.emergs = 0
        self.moves = None
        self.result = None
        self.conflicts = self.decisions = self.props = 0
        # ---- load (dedupe, tautology, empty) ----
        top = 0
        self.units = []
        self.empty = False
        for cl in clauses:
            lits = []
            taut = False
            for x in cl:
                lit = (abs(x) << 1) | (x < 0)
                if lit in lits:
                    continue
                if lit ^ 1 in lits:
                    taut = True
                lits.append(lit)
            if taut:
                continue
            if not lits:
                self.empty = True
                continue
            if len(lits) == 1:
                self.units.append(lits[0])
                continue
            self.store[top] = len(lits)
            for i, l in enumerate(lits):
                self.store[top + 3 + i] = l
            top += 3 + len(lits)
        self.top = top
        self.rejected = top > store_words - load_slack or nvars > max_vars

    # value of literal: None unassigned, True/False
    def lval(self, lit):
        v = self.val[lit >> 1]
        if v is None:
            return None
        return v ^ bool(lit & 1)

    def assign(self, lit, reason):
        v = lit >> 1
        self.val[v] = not (lit & 1)
        self.level[v] = self.dl
        self.reason[v] = reason
        self.trail.append(lit)

    def attach_all(self):
        n = self.n
        self.head = [-1] * (2 * n + 2)
        c = 0
        st = self.store
        while c < self.top:
            ln = st[c] & LEN_MASK
            if False:
                lit = st[c + 3]
                lv = self.lval(lit)
                if lv is False:
                    return False
                if lv is None:
                    self.assign(lit, 0)
            else:
                for s in (0, 1):
                    lit = st[c + 3 + s]
                    st[c + 1 + s] = self.head[lit]
                    self.head[lit] = (c << 1) | s
            c += 3 + ln
        return True

    def bump(self, v):
        if v != self.last:
            p, nx = self.prev[v], self.next[v]
            if p:
                self.next[p] = nx
            else:
                self.first = nx
            self.prev[nx] = p
            self.prev[v] = self.last
            self.next[v] = 0
            self.next[self.last] = v
            self.last = v
        self.stamp_ctr += 1
        self.stamp[v] = self.stamp_ctr

    def backtrack(self, lvl):
        while self.trail and self.level[self.trail[-1] >> 1] > lvl:
            lit = self.trail.pop()
            v = lit >> 1
            self.phase[v] = self.val[v]
            self.val[v] = None
            if self.stamp[v] > self.stamp[self.search]:
                self.search = v
        self.dl = lvl
        self.qhead = len(self.trail)

    def bcp(self):
        st = self.store
        while self.qhead < len(self.trail):
            f = self.trail[self.qhead] ^ 1
            prev = None
            cur = self.head[f]
            while cur != -1:
                c, s = cur >> 1, cur & 1
                nxt = st[c + 1 + s]
                other = st[c + 3 + (1 - s)]
                ov = self.lval(other)
                if ov is True:
                    prev = cur
                    cur = nxt
                    continue
                ln = st[c] & LEN_MASK
                found = False
                for i in range(2, ln):
                    L = st[c + 3 + i]
                    if self.lval(L) is not False:
                        if self.moves is not None:
                            self.moves.append(('M', L, f, i, [st[c + 3 + q] for q in range(ln)], s))
                        st[c + 3 + s] = L
                        st[c + 3 + i] = f
                        if prev is None:
                            self.head[f] = nxt
                        else:
                            st[(prev >> 1) + 1 + (prev & 1)] = nxt
                        st[c + 1 + s] = self.head[L]
                        self.head[L] = cur
                        found = True
                        break
                if found:
                    cur = nxt
                    continue
                if ov is None:
                    self.assign(other, c)
                    self.props += 1
                    prev = cur
                    cur = nxt
                    continue
                return c
            self.qhead += 1
        return None

    def analyze(self, confl):
        st = self.store
        seen = self.seen
        learned = [None]
        seen_list = []
        maxlvl, maxi = -1, 0
        pathc = 0
        idx = len(self.trail) - 1
        c = confl
        p = None
        while True:
            if st[c] & LEARNED:
                st[c] |= USED
            ln = st[c] & LEN_MASK
            for i in range(ln):
                lit = st[c + 3 + i]
                v = lit >> 1
                if p is not None and lit == p:
                    continue
                if not seen[v] and self.level[v] > 0:
                    seen[v] = True
                    seen_list.append(v)
                    if self.level[v] == self.dl:
                        pathc += 1
                    else:
                        learned.append(lit)
                        if self.level[v] > maxlvl:
                            maxlvl, maxi = self.level[v], len(learned) - 1
            while not seen[self.trail[idx] >> 1]:
                idx -= 1
            p = self.trail[idx]
            idx -= 1
            c = self.reason[p >> 1]
            pathc -= 1
            if pathc == 0:
                break
        learned[0] = p ^ 1
        for v in seen_list:
            seen[v] = False
        for v in seen_list:
            self.bump(v)
        lbd = len({self.level[l >> 1] for l in learned})
        if len(learned) > 1:
            learned[1], learned[maxi] = learned[maxi], learned[1]
            return learned, maxlvl, lbd
        return learned, 0, lbd

    def lit_true(self, lit):
        return self.lval(lit) is True

    def reduce(self):
        st = self.store
        n = self.nlearned
        i = 0
        dst = 0
        src = 0
        nl = 0
        while src < self.top:
            h = st[src]
            ln = h & LEN_MASK
            sat = any(self.lit_true(st[src + 3 + k]) for k in range(ln))
            if h & LEARNED:
                keep = not sat and bool(((h & GLUE) and (h & USED)) or i >= n // 2)
                i += 1
                nl += keep
            else:
                keep = not sat
            if keep:
                st[dst:dst + ln + 3] = st[src:src + ln + 3]
                st[dst] &= ~USED
                dst += ln + 3
            src += ln + 3
        if self.trace:
            print("R", self.top, dst, n, nl)
        self.top = dst
        self.nlearned = nl
        self.reduces += 1
        assert self.attach_all()

    def solve(self, max_conflicts=None):
        n = self.n
        if self.rejected:
            self.result = -1
            return -1
        if self.empty:
            self.result = 2
            return 2
        self.val = [None] * (n + 1)
        self.level = [0] * (n + 1)
        self.reason = [0] * (n + 1)
        self.phase = [False] * (n + 1)
        self.seen = [False] * (n + 1)
        self.trail = []
        self.qhead = 0
        self.dl = 0
        self.prev = [0] * (n + 2)
        self.next = [0] * (n + 2)
        self.stamp = [0] * (n + 1)
        for v in range(1, n + 1):
            self.prev[v] = v - 1
            self.next[v] = v + 1 if v < n else 0
            self.stamp[v] = v
        self.first, self.last = (1 if n else 0), n
        self.search = n
        self.stamp_ctr = n
        self.nlearned = 0
        self.attach_all()
        for u in self.units:
            lv = self.lval(u)
            if lv is False:
                self.result = 2
                return 2
            if lv is None:
                self.assign(u, 0)
        lu, lv = 1, 1
        since = 0
        ema_fast = ema_slow = 0
        lsr, rlimit = 0, self.reduce_first
        while True:
            confl = self.bcp()
            if confl is not None:
                if self.dl == 0:
                    self.result = 2
                    return 2
                self.conflicts += 1
                since += 1
                learned, bj, lbd = self.analyze(confl)
                if len(learned) > 1:
                    c = self.top
                    emerg = c + 3 + len(learned) > self.depth
                    if emerg:
                        self.emergs += 1
                        self.backtrack(bj)
                        self.backtrack(0)
                        self.reduce()
                        lsr = 0
                        rlimit += self.reduce_inc
                        c = self.top
                        if c + 3 + len(learned) > self.depth:
                            self.result = 0
                            return 0
                    self.store[c] = len(learned) | LEARNED | (GLUE if lbd <= 2 else 0)
                    for i, l in enumerate(learned):
                        self.store[c + 3 + i] = l
                    for s in (0, 1):
                        lit = learned[s]
                        self.store[c + 1 + s] = self.head[lit]
                        self.head[lit] = (c << 1) | s
                    self.top = c + 3 + len(learned)
                    self.nlearned += 1
                    lsr += 1
                    if not emerg:
                        self.backtrack(bj)
                        self.assign(learned[0], c)
                else:
                    self.backtrack(0)
                    self.assign(learned[0], 0)
                x = min(lbd, 15) << 16
                ema_fast += (x >> 5) - (ema_fast >> 5)
                ema_slow += (x >> 12) - (ema_slow >> 12)
                if self.trace:
                    u = learned[0]
                    print("k", self.conflicts, -(u >> 1) if u & 1 else u >> 1, len(learned), bj)
                if max_conflicts is not None and self.conflicts >= max_conflicts:
                    self.result = 0
                    return 0
                continue
            if (since >= self.ema_min_since and self.conflicts > self.ema_min_conflicts and ema_fast * 4 > ema_slow * 5) if self.ema \
                    else since >= self.restart_base * lv:
                self.backtrack(0)
                since = 0
                if (lu & -lu) == lv:
                    lu += 1
                    lv = 1
                else:
                    lv *= 2
            if lsr >= rlimit:
                self.backtrack(0)
                self.reduce()
                lsr = 0
                rlimit += self.reduce_inc
            v = self.search
            while v and self.val[v] is not None:
                v = self.prev[v]
            if not v:
                self.result = 1
                return 1
            self.search = v
            self.decisions += 1
            if self.trace:
                print("d", v if self.phase[v] else -v)
            self.dl += 1
            self.assign((v << 1) | (not self.phase[v]), 0)

    def model(self):
        return [v if self.val[v] else -v for v in range(1, self.n + 1)]
