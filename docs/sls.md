# SLS prelude (v2 proposal, owner `ref`)

A probSAT local search that runs before CDCL. It can only prove SAT. The C reference is
`sls_run()` in model/cdcl.c (option `-F <SLS_FLIPS>`); hardware must match it exactly
(same flips, same assignment). Motivation (public set, 100M flips): SLS solves 11/70
including MRB0-034/035/036/112 that CDCL v1 does not solve in 200 s, and solves several
random 3-SAT instances 100-1000x faster than CDCL.

## 1. When it runs

After load (CDCL clause store filled with the originals, units remembered) and before
the level-0 unit assignment / VMTF init. It runs iff `SLS_FLIPS > 0` and
`store_top + NL + 3*NC <= STORE_WORDS`, where NC/NL are the number of clauses / literals
after load-time dedupe and tautology removal, units included (len-1 clauses count).
Otherwise it is skipped and CDCL starts as in v1.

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
differently as long as the fit test is unchanged.) Assignment `a[v]` uses the CDCL
`phase[]` bits.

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
if nu == 0: SAT, model = a
else: phase[v] = a[v] for all v; continue with CDCL v1 (units, VMTF init, search)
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

`SLS_FLIPS` (proposed 30M, i.e. ~25 s at 50 MHz worst case) — final value after the
70-instance hybrid run (see bench/).
