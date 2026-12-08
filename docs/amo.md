# AMO: pigeonhole-counting pre-phase (UNSAT only) — spec (ref, 2026-12-08)

Golden model: tests/amomodel.py (amo(), exact result/|Q|/classes). Fuzz: tests/amofuzz.py.
Public: UNSAT on MRB0-068/074/076 and MRB1-7aaf3275 (graph colouring, never solved by anyone).

## Soundness
Q = set of all-positive clauses (each needs >= 1 true var). Classes = sets of vars, each a clique
of all-negative binary clauses (at most 1 true var per class). Every occurrence of a var of a Q
clause is put in a class (a var cannot be in the same class twice: no (-v v -v) clause). Then
sum over Q of (#true vars in q) = sum over classes of (#true members, with multiplicity) <= #classes,
and it must be >= |Q|. So |Q| > #classes => UNSAT. (Disjointness of Q is not needed for soundness
but is required by the greedy below; the H-adjacency test is only a heuristic.)

## Algorithm (after XG unless XG proved UNSAT; before INIT; CDCL state untouched). C model: cdcl -k 1
Scratch = store words [top, ut] (same as XG). Wn = (nvars+16)>>4 sixteen-bit words, QMAX = 64.
S = smallest power of two >= Wn (row stride). Layout from top: ADJ (nvars+1) x S | GID nvars+1 |
QA QMAX | CLS QMAX x S. ENABLED iff nvars >= 1 and (nvars+1)*S + (nvars+1) + QMAX + QMAX*S <= ut + 1 - top. Otherwise skip (continue).
1. Clear ADJ and GID.
2. ADJ: for every stored clause of length 2 with both literals negative (-a v -b): set bit b of
   row a and bit a of row b.
3. Q (greedy, store order): for every stored clause c with len >= 3 and all literals positive,
   while |Q| < QMAX: reject if any var has GID != 0; hit = OR over its vars v, over set bits b of
   ADJ[v] with GID[b] != 0, of 1 << (GID[b]-1); accept iff hit == (1<<|Q|)-1 (adjacent to every
   Q clause): QA[|Q|] = c, GID[v] = |Q|+1 for its vars, |Q| += 1.
4. If |Q| < 2: continue. Cover, ROUND-ROBIN order (2026-12-08, adds MRB0-023): for literal position
   k = 0 .. Lmax-1 (Lmax = longest Q clause), for q in QA order with len(q) > k, v = literal k of q
   (pos 0 at c+2, pos 1 at c+4, pos k>=2 at c+3+k): v joins the first class (creation order) whose member
   set M satisfies M subset ADJ[v] (word-wise CLS[c][w] & ~ADJ[v][w] == 0); else, if #classes+1
   >= |Q|: stop, continue; else open a new class {v}.
5. Done without stopping: |Q| > #classes -> UNSAT (result 2, INFO_AMO = 32).
Cycle cap 2^27 -> continue. ABORT resets the FSM; scratch is always re-initialised (1.).
