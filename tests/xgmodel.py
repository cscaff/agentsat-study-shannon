"""XG golden model: XOR detection + incremental GF(2) Gauss pre-phase (docs/xor.md).

Exact model of the hardware algorithm (hash, probing, caps, emit order, cycle counts); vsim and
model/cdcl must give the same result, rows, pivots and cycles. UNSAT-only: XG never answers SAT.

xg(nvars, clauses, **params) -> XGResult
  clauses: the STORED clauses in store order, i.e. after load dedupe / tautology removal, units
  removed (hwmodel.load_clauses gives exactly that), each a list of literals (lit = var<<1 | neg).
"""
from dataclasses import dataclass, field

DEFAULTS = dict(
    kmax=7,            # longest clause considered (mask = 2^(kmax-1) bits per parity)
    tsize=4096,        # hash table entries (power of two)
    tfill=None,        # max entries inserted before "table full" (None -> tsize - 1)
    maxprobe=None,     # max probes per lookup before "table full" (None -> unlimited)
    maxpiv=None,       # max stored pivot rows (row memory) (None -> unlimited)
    cyc_cap=None,      # cycle cap, checked before each clause (None -> unlimited)
    wbits=18,          # Gauss row word width
    use_units=False,   # feed unit clauses (k=1) to detection
)


@dataclass
class XGResult:
    unsat: bool = False
    stop: str = ""             # "", "table", "rows", "cycles" (why XG gave up early)
    rows: int = 0              # emitted XOR rows
    pivots: int = 0
    entries: int = 0           # hash entries used
    probes: int = 0
    cycles: int = 0
    words: int = 0             # Gauss row-memory words used (pivots * W)
    emitted: list = field(default_factory=list)   # (vars tuple, rhs) in emit order


def xg_hash(k, vs, tsize):
    h = k
    for v in vs:
        h = ((h << 5) ^ (h >> 9) ^ v) & 0x3FFF
    return h & (tsize - 1)


def load_clauses(nvars, dimacs):
    """Load processing exactly as hwmodel/cdcl: dedupe literals, drop tautologies; returns
    (stored clauses (len >= 2), units, empty_clause_seen)."""
    stored, units, empty = [], [], False
    for cl in dimacs:
        lits, taut = [], False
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
            empty = True
        elif len(lits) == 1:
            units.append(lits[0])
        else:
            stored.append(lits)
    return stored, units, empty


def xg(nvars, clauses, units=(), **params):
    P = dict(DEFAULTS, **params)
    kmax, tsize = P['kmax'], P['tsize']
    tfill = P['tfill'] if P['tfill'] is not None else tsize - 1
    W = (nvars + 1 + P['wbits'] - 1) // P['wbits']
    R = XGResult()
    table = {}        # slot -> [k, vs, mask0, mask1, cnt0, cnt1, done0, done1]
    pivot = {}        # var -> row (python int, bit0 = rhs, bit v = var v)
    stop = None

    def cyc(n):
        R.cycles += n

    def gauss(row):
        """Reduce `row`; store as pivot or detect 0 = 1. Returns True on UNSAT."""
        nonlocal stop
        while row >> 1:
            h = row.bit_length() - 1
            cyc(1)                                   # find highest var
            if h in pivot:
                row ^= pivot[h]
                cyc(h // P['wbits'] + 1)             # xor words 0..word(h)
            else:
                if P['maxpiv'] is not None and len(pivot) >= P['maxpiv']:
                    stop = "rows"
                    return False
                pivot[h] = row
                cyc(W)                               # store the row
                return False
        return bool(row & 1)

    feed = list(clauses)
    if P['use_units']:
        feed = feed + [[u] for u in units]
    for lits in feed:            # caps are checked only here (table/rows stop at once)
        if stop:
            break
        if P['cyc_cap'] is not None and R.cycles >= P['cyc_cap']:
            stop = "cycles"
            break
        cyc(1)
        k = len(lits)
        if k > kmax:
            continue
        cyc(k)                                       # read + sort literals
        sl = sorted(lits, key=lambda l: l >> 1)
        vs = tuple(l >> 1 for l in sl)
        if len(set(vs)) != k:
            continue                                 # cannot happen after load processing
        s = 0
        for i, l in enumerate(sl):
            s |= (l & 1) << i
        p = bin(s).count('1') & 1
        idx = s & ((1 << (k - 1)) - 1)
        h = xg_hash(k, vs, tsize)
        probes = 0
        while True:
            probes += 1
            R.probes += 1
            cyc(1)
            e = table.get(h)
            if e is None:
                if len(table) >= tfill:
                    stop = "table"
                    break
                e = table[h] = [k, vs, 0, 0, 0, 0, False, False]
                break
            if e[0] == k and e[1] == vs:
                break
            if P['maxprobe'] is not None and probes >= P['maxprobe']:
                stop = "table"
                break
            h = (h + 1) & (tsize - 1)
        if stop:
            break
        if not (e[2 + p] >> idx) & 1:
            e[2 + p] |= 1 << idx
            e[4 + p] += 1
            if e[4 + p] == 1 << (k - 1) and not e[6 + p]:
                e[6 + p] = True
                rhs = p ^ 1
                R.rows += 1
                R.emitted.append((vs, rhs))
                row = rhs
                for v in vs:
                    row ^= 1 << v
                if gauss(row):
                    R.unsat = True
                    break
    R.stop = stop or ""
    R.entries = len(table)
    R.pivots = len(pivot)
    R.words = R.pivots * W
    return R


def reference_unsat(nvars, dimacs):
    """Independent, cap-free reference (different code path): full XOR detection over distinct
    clauses grouped by var set, then Gauss. True if the implied XOR system is inconsistent."""
    groups = {}
    for c in dimacs:
        vs = tuple(sorted(set(abs(x) for x in c)))
        if len(vs) != len(set(c)) or not c:
            continue                                  # tautology / empty
        k = len(vs)
        if k > 7:
            continue
        neg = sum(1 for x in set(c) if x < 0) & 1
        groups.setdefault((vs, neg), set()).add(frozenset(c))
    rows = []
    for (vs, neg), sigs in groups.items():
        if len(sigs) == 1 << (len(vs) - 1):
            r = neg ^ 1
            for v in vs:
                r ^= 1 << v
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


# ---------------------------------------------------------------------------------------------
# HW CONTRACT (agreed with hw 2026-12-07; supersedes the hash/cap model above for vsim/C compare):
# order-independent full detection, units as rows, ENABLED from the scratch budget, no caps.

def store_depth(nvars, ncls_hdr, nlits_raw):
    """D (physical store words) by the SLS-in-store header rule."""
    return 40960 if (nvars < 512 and ncls_hdr <= 2048 and nlits_raw <= 4096) else 57344


def xg_enabled(nvars, stored, units, D):
    """hw (solver.py 0e9ef07, tests/xgref.py): E = next pow2 > ncand, 17-word entries,
    16-bit row words W = (nvars+16)>>4."""
    ncand = sum(1 for c in stored if 2 <= len(c) <= 7)
    E = 1 << ncand.bit_length()
    W = (nvars + 16) >> 4
    top = sum(len(c) + 3 for c in stored)
    ut = D - 1 - len(units)
    need = 17 * E + (nvars + 2) * W + nvars + 1
    return nvars >= 1 and need <= ut + 1 - top


def xg_contract(nvars, stored, units, D):
    """-> (enabled, rows, unsat). rows = units (each) + complete XOR groups; == tests/xgref.py."""
    en = xg_enabled(nvars, stored, units, D)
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
    rows = [((u >> 1,), 1 - (u & 1)) for u in units]          # every unit is a row
    for (vs, p), idxs in groups.items():
        if len(idxs) == 1 << (len(vs) - 1):
            rows.append((vs, p ^ 1))
    piv = {}
    unsat = False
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
                unsat = True
    return en, len(rows), (en and unsat)
