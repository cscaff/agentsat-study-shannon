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

## Hardware micro-architecture (solver.py) — owner `hw`
- `Solver` wraps `Core` in `ResetInserter(abort)`: ABORT resets every register (FSM -> LD_IDLE,
  idle=1 next cycle). Memories are never cleared: START re-initialises all per-variable arrays
  (INIT, 2n+2 cycles) and the load rewrites the store, so runs are reproducible.
- Memories (1 sync read + 1 write port each, registered read = data next cycle):
  store 65536x18 (64 BRAM; clause = hdr{len[11:0],learned12,glue13,used14}, next0, next1,
  lits; logical limit 61440 = algorithm.md STORE_WORDS, the top 4096 words hold unit clauses
  during load (downwards from 65535) and the learned clause under construction),
  head 8192x17 (watch ptr = clause<<1|slot, NULL = all ones), vinfo 4096x14 {level,value,assigned},
  seen/phase 4096x1, reason 4096x16, trail 4096x13, vprev/vnext 4096x12, stamp 4096x16.
  Total 96 DP16KD (yosys stat), ~3.8K LUT4, ~1.4K FF. PnR Fmax ~65 MHz (clock 50 MHz).
- One FSM. Load: LD_IDLE/LD_SCAN (dedupe/tautology by rescanning the clause, ~len cycles
  per literal, load is untimed). START: INIT -> AT* (attach all clauses, ~8 cycles/clause)
  -> UN* (units) -> PROP. BCP per visited clause: VISIT,V1-V4 (~6 cycles) + SCAN (1 lit/cycle,
  3-stage pipeline) + REPL R1-R3 (4 cycles) or NOREPL (imply). Analysis: AN* ~3 cycles/lit,
  bump B0-B3 ~4 cycles (done immediately when a var gets seen; same order as spec), trail walk
  AW* 3 cycles/entry; AF*/CS*/AL* write/attach the learned clause; BT* backtrack 3 cycles/pop.
  RC restart check (Luby), RDC periodic reduce, GC* compaction (+emergency path), GZ clears
  heads then reuses AT*. DS/D0/D1 VMTF decision. 16-bit stamps with order-preserving
  renumbering (RN*) = identical behaviour to the C model's 32-bit stamps.
- Tests: tests/hwmodel.py = Python model of algorithm.md (matches model/cdcl.c exactly);
  tests/test_solver.py compares HW sim counts (conflicts/decisions/props/reduces) with it,
  with small parameters (Core(depth, limit, load_slack, luby_shift, reduce_first, reduce_inc,
  stamp_bits)) to exercise restarts, reduce, emergency reduce, renumbering.
  tests/test_entry.py: Wishbone-level abort + second instance. Run: `pytest -n 4 tests/`
  (~8 min; pysim does ~1.5K cycles/s, so only small CNFs).
- Board run 2026-12-04 (commit 7980b8d, 50 MHz, tools/board_run.py): 10/10 correct on
  MRB0-196,102,100,083,066,062,061,058,MRB1-7c20 (+052 UNKNOWN at 60 s limit, 159 REJECTED).
  HW cycles ~1.3x model/cdcl est_cycles (e.g. MRB0-062 137.7M vs 102.4M).

## Team (current session)
- lead (me): coordination, submissions, LOG.md, NOTES.md.
- `ref`: ground truth (pysat), C reference model, docs/algorithm.md, board harness.
- `hw`: Amaranth implementation in solver.py (+ hw/*.py), simulation tests, synth/pnr.

## Next steps (updated 2026-12-04 23:10)
- Entry 4 (2b32ab1): rank 2, 12 solved, PAR-2 332.2, chip_share 0.151 (BRAM ~98 dominates).
  Leader Team-Lovelace: 10 solved, share 0.085, score 374.7.
- Priorities: (1) CDCL+SLS hybrid per docs/sls.md (+4 instances in the C model);
  (2) cut chip_share (BRAM: clause store size vs instances lost — ref quantifies);
  clock speed matters little now (all solved instances < 35 s).
- LEAD DECISIONS 2026-12-05 02:20: no more cycle/Fmax work (solved instances already take seconds;
  83e9934 added 3.4K LUT for ~0 PAR-2 gain - not submitted). Order: SLS hybrid (docs/sls.md) ->
  store 49152 words + pack per-var arrays (keep max_vars 4095) -> trim LUT/FF.
- Teammates tend to go idle waiting on background jobs: nudge them if budget stalls.
