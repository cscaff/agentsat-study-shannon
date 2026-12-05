# Team Shannon CDCL algorithm, v1 (authoritative)

This is the exact, deterministic algorithm that the hardware (solver.py / hw/) and the
C reference model (model/cdcl.c) both implement. Given the same clause stream they must
make the same decisions, learn the same clauses, and report identical counts of
conflicts, decisions and propagations. Anything not fixed here is a bug in this document;
ask `ref`. Changes after hw starts are listed in "Change log" at the end; ideas that would
change v1 behaviour go to "v2 proposals" and are NOT part of v1.

## 1. Parameters and encodings

| name | v1 value | meaning |
|---|---|---|
| MAX_VARS | 4095 | VAR_BITS = 12, variables 1..nvars |
| STORE_WORDS | 65536 | clause store words, 16-bit pointers |
| NIL | 0xFFFF | null clause pointer (no clause can start there: min size 5 words) |
| LOAD_SLACK | 1024 | originals must leave this many free words, else REJECTED |
| LUBY_UNIT | 256 | restart interval = luby(i) * LUBY_UNIT conflicts |
| REDUCE_FIRST | 2000 | learned clauses added before the first reduce |
| REDUCE_INC | 300 | the limit grows by this after each reduce |

Literal: `lit = (var << 1) | neg` (13 bits). `neg(lit) = lit ^ 1`. A DIMACS `+v` is `2v`,
`-v` is `2v+1`. Lits 0 and 1 are unused.

Per-variable arrays (index var, 1..nvars): `val` (2 bits: unassigned / true / false, or
store the assigned literal's sign), `level` (12 bits), `reason` (16-bit clause ptr or NIL),
`phase` (1 bit, saved polarity, 1 = true), `seen` (1 bit), VMTF `prev`, `next` (12 bits,
0 = none), `stamp` (32 bits). Per literal: `head[lit]` (16-bit clause ptr, NIL = empty).
Trail: `trail[0..nvars-1]` (literals), `trail_lim[level]` (trail index where a level
starts), `qhead` (propagation pointer). Learned-clause buffer: up to nvars literals.

## 2. Clause store layout

A clause of length L >= 2 at address c occupies L+3 consecutive words:

| word | contents |
|---|---|
| c+0 | header: bits 11..0 = L, bit 12 = learned, bit 13 = glue (LBD <= 2), bit 14 = used |
| c+1 | next0: next clause in the watch list of lit at position 0 (NIL = end) |
| c+2 | next1: next clause in the watch list of lit at position 1 |
| c+3+k | literal at position k, k = 0..L-1 |

The two watched literals are always at positions 0 and 1. Clauses are appended at
`store_top` (starts at 0) in order: original clauses in load order, then learned clauses
in the order they are learned. Reduce (section 9) compacts the store and keeps that
relative order. Unit clauses are never stored.

## 3. Load

For each clause from the stream, in stream order:

1. Remove repeated literals, keeping the first occurrence (literal order otherwise
   unchanged). If the clause contains both `x` and `-x`, drop the whole clause.
2. Empty clause (L=0 after step 1; only possible if NCLAUSES lists an empty clause) ->
   result UNSAT (after the stream is consumed).
3. L = 1: remember the literal in a unit list (stream order); not stored.
4. L >= 2: if `store_top + L + 3 > STORE_WORDS - LOAD_SLACK` -> REJECTED. Otherwise append it
   with header learned=0, glue=0, used=0, and push it on the watch lists: first
   `push(lit[0], slot 0)`, then `push(lit[1], slot 1)`.

`push(lit, slot)`: `next_slot(c) = head[lit]; head[lit] = c` (push at head).

If nvars > MAX_VARS -> REJECTED.

After the stream: for each unit literal u in unit-list order: if u is false -> UNSAT; if u
is true -> skip; else assign u at level 0 with reason NIL (append to trail). Then VMTF is
initialised (section 7) and the search starts (section 4).

(The hardware may do the unit assignment while streaming; the order on the trail must be
the unit-list order.)

## 4. Main loop

```
conflicts = 0; restart_count = 0; luby state (u,v) = (1,1); restart_limit = 1*LUBY_UNIT
learned_since_reduce = 0; reduce_limit = REDUCE_FIRST
loop:
  confl = propagate()                      # section 5
  if confl != NIL:
     if decision_level == 0: return UNSAT
     analyze(confl)                         # section 6: learned clause C, backjump level B,
                                            # also bumps (section 7)
     backtrack(B)                           # section 8
     if len(C) == 1: assign C[0] at level 0, reason NIL
     else:
        if store_top + len(C) + 3 > STORE_WORDS:          # emergency reduce
           backtrack(0); reduce(); learned_since_reduce = 0; reduce_limit += REDUCE_INC
           if store_top + len(C) + 3 > STORE_WORDS: return UNKNOWN (INFO = 2)
           c = store(C); learned_since_reduce += 1        # NOT assigned: all its lits are
                                                          # unassigned now (level 0 lits never
                                                          # enter a learned clause)
        else:
           c = store(C); learned_since_reduce += 1; assign C[0] at level B with reason c
        # store(C): append with learned=1, glue=(LBD<=2), used=0; push(C[0], slot 0) then
        # push(C[1], slot 1)
     conflicts += 1; restart_count += 1
     continue
  # no conflict, propagation complete
  if restart_count >= restart_limit:
     backtrack(0); restart_count = 0; advance luby; restart_limit = v * LUBY_UNIT
  if learned_since_reduce >= reduce_limit:
     backtrack(0); reduce()                 # section 9
     learned_since_reduce = 0; reduce_limit += REDUCE_INC
  v = pick_branch()                          # section 7
  if v == none: return SAT                   # all variables assigned
  decision_level += 1; trail_lim[decision_level] = trail size
  assign (phase[v] ? +v : -v) at the new level, reason NIL
```

The emergency reduce happens right after backtrack(B); it is legal because level 0 was
fully propagated before the first decision of the current search, so the section-9
precondition holds. Note the order in the emergency case: backtrack(B) (bumps already
done in analyze), then backtrack(0), reduce, store.

Luby advance (Knuth's reluctant doubling): `if (u & -u) == v: u += 1; v = 1 else v = 2*v`.
The sequence of v is 1,1,2,1,1,2,4,1,1,2,1,1,2,4,8,...; the first interval uses v=1.

`assign(lit, lvl, reason)`: `val[var]` := lit's polarity, `level[var] = lvl`,
`reason[var] = reason`, `trail[trail_size++] = lit`. The phase is NOT updated here
(it is saved on unassignment, section 8).

## 5. Propagation (BCP)

```
propagate():
  while qhead < trail_size:
    p = trail[qhead++]; f = neg(p)          # f just became false
    prev = &head[f]; c = head[f]
    while c != NIL:
      s = (lit0(c) == f) ? 0 : 1            # slot in which c watches f
      nxt = next_s(c)
      o = lit_{1-s}(c)                       # other watch
      if value(o) == TRUE: prev = &next_s(c); c = nxt; continue          # (1) keep
      for k = 2 .. L-1:                      # (2) look for a replacement, in order
        if value(lit_k(c)) != FALSE:
          w = lit_k(c)
          lit_s(c) = w; lit_k(c) = f         # swap into slot s
          *prev = nxt                        # unlink c from f's list (prev unchanged)
          next_s(c) = head[w]; head[w] = c   # push at head of w's list
          c = nxt; goto next_clause
      if value(o) == UNASSIGNED:             # (3) unit: imply o
        assign(o, decision_level, c)         # appended to the trail immediately
        prev = &next_s(c); c = nxt; continue
      return c                               # (4) conflict: stop BCP at once
  return NIL
```

Notes:
- Lists are traversed in list order (head first). A clause found to be unit is implied at
  once; its literal is appended to the trail and will be propagated after the current
  literal's list is finished (FIFO by trail order).
- On conflict, BCP stops immediately; qhead is left as is (backtrack resets it).
- `value(lit)` uses the current assignment, including assignments made earlier in the same
  list walk.
- The first non-false literal at positions 2.. is taken, whether true or unassigned.

## 6. Conflict analysis (1UIP, no minimization in v1)

```
analyze(confl):
  out = [UNDEF]                              # position 0 reserved for the UIP
  pathC = 0; p = UNDEF; idx = trail_size - 1; c = confl
  seen_list = []                             # variables in the order they get seen=1
  loop:
    if learned(c): set used(c) = 1
    for k = 0 .. L(c)-1:                     # all positions in order
      q = lit_k(c)
      if p != UNDEF and q == p: continue     # skip the implied literal of a reason
      v = var(q)
      if not seen[v] and level[v] > 0:
        seen[v] = 1; seen_list.append(v)
        if level[v] == decision_level: pathC += 1
        else: out.append(q)
    while not seen[var(trail[idx])]: idx -= 1
    p = trail[idx]; idx -= 1
    c = reason[var(p)]
    pathC -= 1
    if pathC == 0: break
  out[0] = neg(p)
```

- `seen` stays set on resolved variables until the end; all seen bits are cleared at the
  end by walking `seen_list`.
- Position 1: among `out[1..]`, the first literal (lowest index) with the maximum level is
  swapped with `out[1]`. Backjump level `B = level(out[1])`, or 0 if `len(out) == 1`.
  All other literal positions stay in the order they were appended.
- LBD = number of distinct `level` values over all literals of `out` (out[0] counts at
  decision_level). Only `glue = (LBD <= 2)` is stored. (Hardware: any exact method, e.g. a
  per-level mark bit set in one pass and cleared in a second pass over `out`.)
- Bump: after `out` is complete and before backtracking, bump every variable in
  `seen_list` in `seen_list` order (section 7). This includes the UIP variable and all
  current-level variables that were resolved away.

## 7. Decisions: VMTF

A doubly linked queue over all variables 1..nvars with `prev`/`next` (0 = none),
`first`, `last`, a per-variable `stamp` and a global 32-bit counter `bumped`.
`search` is a variable; invariant: every variable after `search` (towards `last`) is
assigned.

- Init: for v = 1 .. nvars in order: append v at the end, `stamp[v] = ++bumped`. Then
  `search = last` (= nvars). So the first decision is on the highest-numbered
  unassigned variable.
- `bump(v)`: unlink v; append it at the end (`last = v`); `stamp[v] = ++bumped`
  (done even if v already is `last`). If v is unassigned: `search = v`. If `bumped` would
  exceed 2^32-1: give up, result UNKNOWN (INFO = 3).
- `pick_branch()`: `v = search; while v != 0 and assigned(v): v = prev[v]`. If v == 0:
  none (SAT). Else `search = v` and return v.
- On unassign of v (section 8): `if stamp[v] > stamp[search]: search = v`.
- Decision polarity: `phase[v]` (initially 0 = false for all variables).

## 8. Backtrack

```
backtrack(B):
  if decision_level <= B: return
  for i = trail_size-1 down to trail_lim[B+1]:      # newest first
    v = var(trail[i]); phase[v] = polarity of trail[i]; val[v] = unassigned
    if stamp[v] > stamp[search]: search = v
  trail_size = trail_lim[B+1]; qhead = trail_size; decision_level = B
```

(`reason` and `level` of unassigned variables are don't-care.)

## 9. Reduce (learned clause garbage collection)

Done only at decision level 0 with propagation complete and no conflict (so every clause
with a false watched literal is satisfied at level 0, and every unsatisfied clause has
both watches unassigned).

```
reduce():
  n = number of learned clauses currently in the store
  i = 0                                      # index among learned clauses, address order
  dst = 0
  for each clause c in address order (src = 0 .. store_top):
     sat = any literal of c is TRUE          # all assignments are level 0 here
     if learned(c):
        keep = not sat and ((glue(c) and used(c)) or i >= n/2)   # n/2 rounded down
        i += 1
     else:
        keep = not sat
     if keep: copy c to dst (header with used cleared to 0, literal order unchanged),
              dst += L+3
  store_top = dst
  head[all lits] = NIL
  for each clause c in new address order: push(lit0, slot 0); push(lit1, slot 1)
```

After reduce, watch lists hold clauses in reverse address order (newest first).
The `used` bit is cleared on every kept clause. Original clauses satisfied at level 0 are
deleted too. Reasons of level-0 variables are never read again (analysis skips level 0),
so deleting them is safe.

So every reduce deletes at least the older half of the learned clauses, except glue
clauses that were used (in analysis) since the previous reduce.

## 10. Results

- SAT: model = `val` of every variable 1..nvars (all are assigned).
- UNSAT: conflict at level 0, empty clause, or contradicting units at load.
- UNKNOWN (DONE, RESULT 0): INFO 2 = store full, INFO 3 = stamp overflow.
- REJECTED: nvars > MAX_VARS or the original clauses do not fit (INFO 1).

## Change log

- 2026-12-04 (before hw implemented reduce): RESERVE removed (it could livelock: reduce
  at every decision without freeing space). Load limit is now STORE_WORDS - LOAD_SLACK.
  Reduce triggers: periodic (learned_since_reduce >= reduce_limit, at a no-conflict
  point) and emergency (learned clause does not fit). Keep rule is now
  `not sat and ((glue and used) or i >= n/2)` (was `glue or used or i >= n/2`, which
  filled the store).

## v2 proposals

(not part of v1)

- SLS engine alongside CDCL: docs/sls.md (approved, +2..3 public instances).
- CDCL knobs measured on the 17 solvable public instances at 5e9 est cycles, all within
  +-1 instance of v1 (noise): recursive minimization (-M 1), Luby unit 128/512,
  reduce 1000+200k / 4000+500k, pure halving (-P 4), LBD tiers (-P 5), Glucose EMA
  restarts (-G 1, solved MRB0-049 5x faster but not better overall). Seeding phases from
  SLS made CDCL slower. No CDCL change recommended; the hard public instances (random
  3-SAT UNSAT near threshold, crafted small UNSAT) need raw speed (clock, BCP pipelining).
  (Superseded at the 1000 s budget: see below.)

### v2 CDCL proposal: minimization + EMA restarts (recommended, measured)

Measured with the C model (`-M 1 -G 1`):

| config | public 70 @1e10 (200 s) | 14 frontier instances @5e10 (1000 s) |
|---|---|---|
| v1 | 12 solved, PAR-2 332.9 | 2 |
| -M 1 (minimize) | 12, 336.1 | 5 |
| -G 1 (EMA restarts) | 13, 329.1 | 4 |
| -M 1 -G 1 | 13, 328.8 | 4 (incl. MRB0-009 at 29 s) |
| -P 5 (LBD tiers) | - | 1 (worse) |

Frontier set: MRB0-001,009,017,018,040,049,059,086,088,089,090,195, MRB1-e234,814.
Variance between configs is large (single instances flip), but minimization and EMA
restarts both help at the long (final-round) budget and don't hurt at 200 s.

**Minimization** (after the 1UIP loop, before choosing position 1 / LBD / bump):
`seen` still marks every variable marked during analysis (incl. resolved current-level
ones, which is sound: they are implied by the learned clause's negation).
```
seen_n0 = len(seen_list)              # bump only seen_list[0 .. seen_n0-1] afterwards
j = 1
for i = 1 .. len(out)-1:               # in order
   l = out[i]
   if reason[var(l)] == NIL or not redundant(l): out[j++] = l
out = out[0..j-1]
redundant(l0):                          # DFS with an explicit stack
   top0 = len(seen_list); stack = [l0]
   while stack: l = pop()
      c = reason[var(l)]
      for k = 0 .. L(c)-1: q = lit_k(c); v = var(q)
         if v == var(l): continue
         if not seen[v] and level[v] > 0:
            if reason[v] != NIL: seen[v] = 1; seen_list.append(v); push(q)
            else: clear seen of seen_list[top0..]; truncate seen_list to top0; return false
   return true
```
(No abstract-level pruning. Variables marked by a successful `redundant` stay seen and
are cleared at the end with the rest, but are NOT bumped.) Stack depth <= nvars.

**EMA restarts** — ADOPTED for the next entry (lead 2026-12-05) together with
STORE_WORDS 53248 (56K physical store) and VAR_BITS 11 (MAX_VARS 2047). Exact spec:

State (cleared at START, i.e. reset by ABORT like everything else):
`ema_fast`, `ema_slow`: unsigned 20-bit, start 0. `restart_count` as in v1 (16 bits are
enough only if saturating; use >= 20 bits or saturate at 2^16-1 — only `>= 50` is tested).
`conflicts` as in v1 (only `> 4096` is tested: a sticky flag set when conflicts reaches 4097
is equivalent). The Luby state is not used (the C model still advances it on restarts,
which has no effect).

Update point: in the section-4 main loop, at `conflicts += 1; restart_count += 1` (i.e.
after the learned clause is stored/assigned, also after an emergency reduce, also for
unit learned clauses), with `lbd = min(LBD, 15)` (4 bits; LBD as in section 6, computed
before backtracking, out[0] counted at the conflict level; a unit has LBD 1):
```
x = lbd << 16                                    # 20 bits
ema_fast = ema_fast + (x >> 5)  - (ema_fast >> 5)     # logical shifts on unsigned values,
ema_slow = ema_slow + (x >> 12) - (ema_slow >> 12)    # truncating; never underflows
```
(`ema >> k <= x >> k` is not guaranteed, but `ema + (x>>k) - (ema>>k)` stays in
[0, 15<<16] by induction, so 20 bits suffice and the subtraction never goes negative.)
Restart test — replaces `restart_count >= restart_limit`, at the same no-conflict point
(before the reduce test, which is unchanged):
```
if restart_count >= 50 and conflicts > 4096 and ema_fast * 4 > ema_slow * 5:
    backtrack(0); restart_count = 0
```
(`ema*4`, `ema*5` < 2^23, i.e. compare `{ema_fast,00}` with `ema_slow + {ema_slow,00}`.)
Reduce (periodic and emergency) does not touch the EMAs, `restart_count` or `conflicts`;
an emergency reduce's backtrack(0) does not reset `restart_count`.
Reference: C model `model/cdcl -G 1 -S 53248 -N 2047`; Python `tests/hwmodel.py`
`Model(..., ema=True, store_words=53248, max_vars=2047)`.

