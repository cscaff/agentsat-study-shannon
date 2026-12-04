# SLS engine alongside CDCL (v2 proposal, owner `ref`)

A probSAT local search that runs alongside CDCL (concurrently, or time-sliced with it). It can only prove SAT. The C reference is
`sls_run()` in model/cdcl.c (option `-F <SLS_FLIPS>`); hardware must match it exactly
(same flips, same assignment). Motivation (public set, 100M flips): SLS solves 11/70
including MRB0-034/035/036/112 that CDCL v1 does not solve in 200 s, and solves several
random 3-SAT instances 100-1000x faster than CDCL.

## 1. When it runs (revised after the hybrid experiments)

Measured: a fixed SLS prelude followed by CDCL is a bad trade (a 10M-flip prelude misses
MRB0-036/112, which need 15-60M flips depending on the seed, and a 100M prelude costs
every CDCL-only instance ~60 s). Seeding CDCL phases with the SLS assignment made CDCL
slower (MRB0-061: 2.8 s -> 75 s), so there is NO phase handoff.

Design: after load, if `store_top + NL + 3*NC <= STORE_WORDS` (NC/NL = clauses /
literals after load-time dedupe and tautology removal, units included), the SLS region
`[STORE_WORDS - (NL + 3*NC), STORE_WORDS)` is reserved and CDCL runs exactly as v1 but
with `STORE_WORDS_cdcl = STORE_WORDS - (NL + 3*NC)` (emergency reduce threshold).
Both engines then run until either finishes: CDCL with SAT/UNSAT, or SLS with SAT
(nu == 0). There is no flip limit. The two engines share no state, so each one's
trajectory (CDCL conflicts/decisions/props; SLS flips) is independent of how they are
interleaved: concurrently on separate memory ports, or time-sliced (e.g. alternate
every 2^16 cycles by the design's own cycle counter — fine for determinism since
the slicing is a fixed function of cycles). Only the finish time depends on it.
If the SLS region does not fit, CDCL runs alone exactly as v1.

Variant A (dedicated SLS memory, e.g. 16K x 18-bit words + 2K-entry ocstart ~ 18 BRAM):
fit test `2*NL + 2*NC <= 16384 and nvars <= 1023` (CLS + OCC + packed NT|UP + UL);
CDCL is then exactly v1 (store untouched). Covers all public random 3-SAT instances.
C model: `cdcl -X 1 -W 16384 -F N`.

Estimated public-set results (est cycles @50 MHz, 200 s; bench/hybrid.py):

| design | solved | PAR-2 |
|---|---|---|
| CDCL v1 alone | 12/70 | 332.9 |
| shared store, time-sliced 1:1 (no extra BRAM) | 14/70 | 322.1 |
| shared store, concurrent (needs a free store port) | 15/70 | 317.0 |
| variant A dedicated memory, concurrent (~18 BRAM) | 15/70 | 317.0 |

SLS adds MRB0-034/035/036 (unsolved by CDCL) and makes 047/052/058/7c20 near-instant.
MRB0-112 (SLS-solvable, ~36M flips) needs 2NL+2NC = 45K words: out of reach.
Recommendation: shared store + concurrent if a store port is free, else time-sliced.

C model: `cdcl -Y 1` = CDCL with the reduced store; `cdcl -X 1 -F N` = SLS alone with
a flip cap (est cycles reported); combine offline (bench/hybrid.py).

## 2. Memory (no extra BRAM)

Everything lives in the free part of the CDCL clause store, `[store_top, STORE_WORDS)`,
which CDCL does not use until it learns its first clause:

| region | words | contents |
|---|---|---|
| CLS | NL (+NC) | clause literals in clause order (hw may reuse the original store: lits are at c+3.., the clause index -> address table is NC words) |
| OCC | NL | occurrence lists: for each literal l, the indices of clauses containing l, ascending clause index; `ocstart[l]` per literal (2*(nvars+1) entries, can use the CDCL `head[]` memory) |
| NT  | NC | number of true literals per clause |
| UL/UP | 2*NC | unsat-clause list and position of each clause in it |

(The 3*NC in the fit test covers NT/UL/UP or the clause address table; hw may pack
differently as long as the fit test is unchanged.) Assignment `a[v]` is a separate nvars-bit array (not the CDCL phases).

Clause indices are 0..NC-1 in load order of the clauses that survive dedupe/tautology
removal (units included). Literal order within a clause is the load order after dedupe
(same as the CDCL store before any watch swap).

## 3. RNG

xorshift32: `x ^= x << 13; x ^= x >> 17; x ^= x << 5` (32-bit), returns the new x.
Seed `0x2545F491` at every START (so ABORT -> fixed seed). It advances only inside the
SLS prelude.

## 4. Algorithm

```
for v = 1..nvars: a[v] = rng() & 1                  # one call per var, in order
for c in 0..NC-1: NT[c] = #true lits; if NT[c]==0: UP[c]=nu; UL[nu++]=c
flips = 0
while nu > 0 and flips < SLS_FLIPS:
   c = UL[(rng() * nu) >> 32]                        # 32x32->64 multiply, high word
   sum = 0
   for k in 0..len(c)-1:                             # clause literal order
      x = lit_k(c) (false now); t = neg(x) (true now)
      br = #{ d in OCC[t] : NT[d] == 1 }
      w_k = W[min(br,15)]; sum += w_k
   r = (rng() * sum) >> 32
   i = 0; while i < len-1 and r >= w_i: r -= w_i; i += 1
   v = var(lit_i(c)); a[v] ^= 1; flips += 1
   for d in OCC[new true lit of v] (ascending): if NT[d]++ == 0: remove d from UL
       (remove: p = UP[d]; UL[p] = UL[--nu]; UP[UL[p]] = p)
   for d in OCC[new false lit of v] (ascending): if --NT[d] == 0: UP[d]=nu; UL[nu++]=d
if nu == 0: SAT, model = a   (flip cap exists only in the C model)
```

W (poly break, cb = 2.06, `round(65535*(1+b)^-2.06)`):
`65535,15716,6817,3769,2380,1635,1190,904,709,571,469,392,332,285,248,217`.

Note the second `rng()` call happens per flip even if len(c)==1.

## 5. Cost

On-the-fly break counting: per flip ~ 4 + sum over the clause's literals of
(1 + |OCC[true lit]|) + |OCC[v+]| + |OCC[v-]| memory reads. For random 3-SAT at ratio 4.26,
|OCC| ~ 6.4, so ~45 accesses per flip; with one store port ~ 45 cycles/flip, ~1.1M
flips/s at 50 MHz. Hardware may speed this up (both BRAM ports, caching break counts
per variable incrementally) as long as the result is identical.

## 6. Parameters

None besides the slicing ratio (proposed 1:1 if time-sliced).
