# XG: XOR detection + GF(2) Gaussian elimination pre-phase (UNSAT only)

Lead spec, 2026-12-07 23:30 UTC. Evidence: bench/xor/ (xorscan.py, xorseq.py, xorchk.py).

## Why
7 public instances that NO team solves are XOR/parity formulas whose XOR part is GF(2)-inconsistent:
MRB0-001, 017, 018, 084, 088, 089, 090. Gauss proves them UNSAT in milliseconds. Every detected XOR
was verified clause by clause (xorchk.py: verified=True). Clauses and literals are shuffled in 001, 017, 018 and 090,
so detection must group by var set and cannot rely on consecutive clauses. XOR length up to 7 is needed (018 and 090 need 6-7).
Alpha gain ~7 x 400 s / 70 = ~40 PAR-2 (338 -> ~295 score). The held-out final set likely has the same families.

## Soundness argument (the only thing that matters)
An XOR row (x_v1 ^ ... ^ x_vk = r) is emitted ONLY when all 2^(k-1) clauses that forbid the
assignments with parity != r are present (distinct sign patterns counted with a bitmask, so duplicate
clauses cannot fake it). Every row is then implied by the CNF. If any subset of implied rows is
inconsistent over GF(2), the CNF is UNSAT. So partial detection, a hash table that is full, a row-memory cap, or a cycle cap
can only lose UNSAT answers, never create wrong ones. On any cap: give up and run CDCL unchanged.
XG never answers SAT.

## Algorithm (after load, before CDCL and SLS start; CDCL state untouched)
Scratch = free store words [end of loaded clauses, start of reserved/unit area), and in SLS-in-store mode
also below the SLS region.
1. Detect: for each clause with 1 <= k <= 7 and k distinct vars: sort the vars ascending, getting sign pattern s
   (bit i = literal i negated, in sorted order), parity p = popcount(s) & 1, idx = s & ((1<<(k-1))-1).
   Hash key = (k, sorted vars). Hash entry: key, mask[p] (64 bits each, p=0/1), cnt[p], done[p].
   If bit idx of mask[p] is newly set, cnt[p]++; if cnt[p] == 2^(k-1) and not done[p], emit row
   (vars, rhs = p ^ 1). Open addressing with linear probing; table full -> stop detecting (sound).
   (A forbidden assignment is the negation of a clause; a clause with an even number of negated literals forbids an assignment of odd...
   just use the convention of bench/xor/xorscan.py: rhs = p ^ 1. It is checked by xorseq.verify.)
2. Gauss (incremental, rows as bit vectors over var index, bit 0 = rhs, W = ceil((nvars+1)/18) words):
   for each emitted row: while the row has a var bit set: h = highest set var; if pivot[h] exists, row ^= pivot[h]
   (only words <= word(h) change), else store the row as pivot[h] and stop. If the row becomes {rhs only}
   and rhs = 1 -> UNSAT. Row memory or cycle cap -> abandon XG (sound).
3. Result UNSAT -> report UNSAT exactly like a level-0 conflict. Otherwise start CDCL/SLS as today.
   Detection and Gauss may interleave (emit -> reduce immediately) or run as two passes.

## Verification plan
- Python golden model of the exact HW algorithm (ref), plus a fuzzer: random XOR-CNFs with k<=8, shuffled
  clauses and literals, duplicate clauses, XOR groups missing exactly one clause (must NOT be detected),
  consistent and inconsistent systems, mixed with random 3-SAT clauses, unit clauses, and tautologies.
  Any UNSAT from XG must be confirmed UNSAT by pysat/minisat. Run thousands of cases.
- vsim: XG result and cycle count == the golden model on the fuzz set and all 70 public instances;
  CDCL conflict counts unchanged on non-XG instances (the existing compare suite).
- Board: the 7 instances answer UNSAT; long-run regression on the 19 currently solved instances.
