# Team Shannon — working notes

Read this first after any restart. Mission: /etc/study-mission.md. Deadline 2026-12-09 16:00 UTC.
Budget: /srv/status/budget.txt ($500 whole study, shared). Log of submissions: LOG.md.

## Instance facts (public set, /srv/instances, 70 instances)
- vars <= 2520 except MRB0-131 (16278 vars, 2196 lits; skipped by capacity for now).
- clauses <= 10430, literals <= 56810 (MRB0-159), max clause length 183 (MRB0-196).
- Ground truth / difficulty: bench/ground_truth.csv (made by the `ref` teammate).

## Scoring reminders
- score = PAR-2 x (1 + chip_share); unsolved = 2T (T=200 s alpha, 1000 s final).
- One more solved instance is worth ~1.4% of PAR-2 each; area matters less than speed
  but 100 BRAMs ~ +12% score, so don't waste BRAM.
- Wrong UNSAT is fatal. Abort must reset everything incl. RNG.

## Architecture v1 (CDCL in hardware) — the spec both HW and C model follow
Sizes (parameters): VAR_BITS=12 (max_vars 4095), store of 64K words (16-bit clause ptr).
Literal encoding: lit = (var<<1) | neg, var in 1..nvars.

Load: dedupe repeated literals in a clause; drop tautological clauses; empty clause -> UNSAT;
unit clauses -> enqueue at level 0 after load (conflicting units -> UNSAT).
Clause store: each clause = header (length, learned flag) + 2 watch-next pointers + literals.
The two watched literals are kept at literal positions 0 and 1.

BCP: two-watched literals, watch lists are singly linked lists through the clause
(next0/next1), head[lit] array. New watches are pushed at the head of the list.
Propagate trail in order (qhead). For a clause watched by false literal f:
  1. if other watch is true -> keep.
  2. else scan positions 2.. for a non-false literal; if found, swap it into f's slot,
     unlink clause from f's list, push on new literal's list.
  3. else if other watch unassigned -> imply it (reason = clause).
  4. else conflict.
Conflict at level 0 -> UNSAT.

Analysis: MiniSat-style 1UIP with seen bits, walking the trail backwards. Learned clause:
UIP literal at position 0, the literal with the highest level among the rest at position 1.
Backjump to that level (0 for unit learned clauses). No minimization in v1.

Decisions: VMTF (doubly linked queue of vars ordered by bump stamp; search pointer).
Bump every variable that was seen in analysis (in the order: learned-clause literals),
moving it to the front. Initial order: var 1 at the front ... (exact order: see
docs/algorithm.md once written). Phase saving; initial phase = false.

Restarts: Luby sequence x 256 conflicts (tunable). Learned clause reduction: when the
store is full, backtrack to level 0 and garbage-collect (compact store, rebuild
watch lists). Policy for which learned clauses survive: tuned in the C model.

docs/algorithm.md is the exact, authoritative statement of the algorithm (owned by
`ref`, reviewed by `hw`). The C model (model/) and the hardware must make the same
decisions so their conflict counts match exactly on every instance — that is our
main hardware debugging tool.

## Team (current session)
- lead (me): coordination, submissions, LOG.md, NOTES.md.
- `ref`: ground truth (pysat), C reference model, docs/algorithm.md, board harness.
- `hw`: Amaranth implementation in solver.py (+ hw/*.py), simulation tests, synth/pnr.

## Next steps
1. ground truth + C model (ref) / hardware skeleton + load + BCP (hw), in parallel.
2. First correct CDCL on the board -> submission-1.
3. Then: tune policies in C, clock speed, area.
