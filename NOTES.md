# Team Shannon — working notes

Read this first after any restart. Mission: /etc/study-mission.md. Deadline 2026-12-09 16:00 UTC.
Budget: /srv/status/budget.txt ($500 whole study, shared). Log of submissions: LOG.md.

## Instance facts (public set, /srv/instances, 70 instances)
- vars <= 2520 except MRB0-131 (16278 vars, 2196 lits; skipped by capacity for now).
- clauses <= 10430, literals <= 56810 (MRB0-159), max clause length 183 (MRB0-196).
- Ground truth / difficulty: bench/ground_truth.csv (made by the `ref` teammate).

## Scoring reminders
- score = PAR-2 x (1 + chip_share); unsolved = 2T (T=200 s alpha/70 inst, 1000 s final/140 held-out).
- chip_share = 1/4 (LUT/83640 + FF/83640 + BRAM/208 + DSP/156), resources = entry minus SoC
  baseline (/rules sec. 7; reproduces every leaderboard entry to 4 decimals). Ours (entry 4):
  9426 LUT, 1812 FF, 98 BRAM -> 0.1514. Lovelace v3: 6762/1987/54 -> 0.0911.
- Marginal cost at our alpha numbers (PAR-2 332): 1 BRAM = +0.0012 share = +0.40 score;
  1K LUT = +0.0030 = +0.99 score; 1K FF = +0.99 score. One more solved instance = -(400-t)/70
  PAR-2 = ~-6.4 score = ~16 BRAM = ~6.5K LUT. Final round (PAR-2 ~1600): 1 instance =
  ~0.85% of score = only ~8 BRAM (1 BRAM = 0.105% of score in both rounds).
- Wrong UNSAT is fatal. Abort must reset everything incl. RNG.

## Area study (ref, 2026-12-05): store size / max_vars / CDCL options / SLS
C model at 200 s @62.5 MHz (cap 1.25e10 est cycles), 28 ever-solvable instances, rest = 2T;
script bench/store_table.py, data bench/sweeps/store/. Store K = physical words (logical =
K*1024-4096). SLS = dedicated sls.py engine (vars<=511, lits<=4K, ~16 BRAM, +1.5K LUT/+0.8K FF
assumed), adds MRB0-034/035/036. BRAM = store + per-var + SLS. Score = estimate.
| CDCL | store | VAR_BITS | BRAM | CDCL alone | CDCL+SLS |
|---|---|---|---|---|---|
| v1 (= entry 4) | 64K | 12 | 98/114 | 12, 332.6, 383.0 | 15, 316.8, 373.0 |
| v1 | 64K | 11 | 84/100 | 12, 332.6, 377.4 | 15, 316.8, 367.7 |
| G1 | 64K | 11 | 84/100 | 13, 328.5, 372.6 | 16, 312.5, 362.7 |
| M1G1 | 64K | 11 | 84/100 | 13, 328.2, 372.3 | 16, 312.3, 362.5 |
| v1 | 56K | 11 | 76/92 | 12, 336.2, 378.2 | 15, 320.4, 368.8 |
| **G1** | **56K** | **11** | **76/92** | 14, 326.0, 366.7 | **17, 310.0, 356.8** |
| M1G1 | 56K | 11 | 76/92 | 12, 333.0, 374.6 | 15, 316.4, 364.1 |
| v1 | 48K | 11 | 68/84 | 13, 331.0, 369.2 | 16, 315.2, 359.8 |
| G1 | 48K | 11 | 68/84 | 12, 336.4, 375.2 | 15, 320.6, 365.9 |
| v1 | 32K | 11 | 52/68 | 10, 346.0, 379.3 | 13, 330.1, 370.4 |
(cells: solved, PAR-2, score; M1 alone is worse than v1 at 200 s.)
- Systematic effect of the store = FIT (load needs NL+3NC <= logical-1024): 64K rejects 1
  public instance, 56K 5 (+160/169/207/208, none solved by us), 48K 14 (incl. MRB0-196, a
  0 s UNSAT solve for us, and 3 other pysat-solvable UNSATs), 32K 28 (loses 100/195 too).
  Beyond fit, store size is noise: a "lottery" of MRB0-009/049/059/061/195/e234 flips
  per config (+-2 solved); 10 instances are solved by every config.
- max_vars: 2047 (VAR_BITS 11) loses only MRB0-129/171 (2365/2520 vars, never solved by us)
  and saves 14 BRAM; 1023 also loses 100/195/196 (solved) - no.
- Per-var BRAM at VAR_BITS 12 (sum 34 = 98-64, matches the build): head 8192x17 8, vinfo
  4096x14 4, reason 4096x16 4, trail 4096x13 4, stamp 4096x16 4, vprev 3, vnext 3, valB 1,
  valC 1, seen 1, phase 1. At VAR_BITS 11: 20 (each array halves; 1-bit arrays stay 1).
  Packing at 12 bits saves little: trail as 12-bit var only (sign = value) 4->3, stamp 12
  bits 4->3, seen+phase in one memory if ports allow 2->1. Store dominates.
- RECOMMENDATION: CDCL+SLS, store 56K (2 banks x 28K, STORE_WORDS 53248), VAR_BITS 11,
  EMA restarts (-G 1, cheap in HW; M1 only if time: it helps at 1000 s, not at 200 s).
  ~92 BRAM (-6 vs entry 4 while adding SLS), est. score ~357-369 (G1 vs v1; noise +-1 inst).
  Do not go to 48K: it saves 8 more BRAM (~3 score) but loses MRB0-196 (~6.6 score) and 20%
  of instances by fit, which is worse in the final (1 instance = ~8 BRAM there).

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

## Hardware micro-architecture (solver.py, store.py) — owner `hw`
- `Solver` wraps `Core` in `ResetInserter(abort)`: ABORT resets every register. Memories are
  never cleared: START re-initialises per-variable arrays (INIT) and the load rewrites the store.
- Clause store: 2 banks by address parity (store.py, 32K x 18 each, hand-instantiated DP16KD;
  port A read-only, port B write or read). `Solver(prim=False)` = behavioural Memory for pysim.
  Clause at c: c=hdr{len[11:0],learned12,glue13,used14}, c+1 next0, c+2 lit0, c+3 next1,
  c+4 lit1, c+3+q lit q (q>=2). Lit words: bit17 END (last position), bit16 BIN (binary).
  Watch ptr = c<<1|slot, NULL = all ones. Logical limit 61440 (= algorithm.md STORE_WORDS);
  the top 4096 words hold units during load and the learned clause under construction.
- Other memories (1R+1W, yosys-inferred): head 8192x17, vinfo 4096x14 {level,value,assigned}
  + 2 copies valB/valC {value,assigned}, seen/phase 4096x1, reason, trail, vprev/vnext, stamp.
  Full build (pre-SLS, 2b32ab1..83e9934): 98 user DP16KD, 9.7K LUT4, 1.8K FF (yosys).
- SLS (sls.py, docs/sls.md variant A, own memories) runs concurrently with CDCL since 5dfae50.
  Solver feeds it the accepted load words and START; first engine to finish wins. SLS answers
  SAT only (INFO=8 when it answered; MODEL_DATA then comes from the SLS assignment). A CDCL
  give-up (RESULT 0) doesn't end the solve while SLS is searching. ABORT resets both (RNG back
  to the seed). Solver(sls=None) = CDCL alone. Sizes vbits=9 nlbits=12 ncbits=11: nvars<512,
  lits<=4096, clauses<=2048, len<=64, occurrences/literal<=255. Covers 034/035/036/058/062/066/7c20.
  047/052 need nlbits=13 (~+7 BRAM): not worth it (CDCL does them in 12 s / 2.4 s).
  Cost: +16 DP16KD (114 user), +0.8K LUT4 (10.55K), +0.95K FF (2.78K), +16 DPR16X4, 1 MULT18.
  HW SLS ~34 cycles/flip. SLS wins (board, cycles): 034 14.6M, 035 125M, 036 6.09G (121.8 s
  @50 MHz), 058 2.4M, 066 0.28M, 7c20 0.25M. 062: CDCL wins (50M cycles; SLS needs 128M flips).
- Clock 50 MHz since 5db8dcc. With SLS, PnR at 62.5 failed (Fmax 60.5 / 58.8; targets 60/56/58
  gave 56.7/54.8/54.8; nextpnr is noisy and runs that miss take 1.5-2 h). The failing paths are
  CDCL vinfo BRAM -> store BRAM addr/wdata, mostly routing (the extra BRAMs spread placement).
  At a 50 MHz target: Fmax 62.3 (local) and 66.7 (board build).
- BCP (per visited clause): start_visit reads link+other watch (port A, both banks) and
  positions 2,3 (port B, if no write that cycle: `posv`). VB: words arrive, read values.
  VC: decide keep (2 cycles/visit), binary imply, replacement at pos 2/3 -> R0, no
  replacement -> imply/conflict inline, else SC0/SCW/SC (2 lits/cycle). R0 queues all move
  writes (link word data = old head[L] read in R0) into per-bank queues that drain in 1-3
  cycles; PROP/P3/CONFL wait for the queue (qbusy). Next trail literal + its list head are
  prefetched during VB/VC (pf_state).
- Analysis ~2 cycles/literal (AN3/AN4, bump done inline + B2), trail walk AW and backtrack
  BTP pipelined 1 entry/cycle. 16-bit VMTF stamps with order-preserving renumbering.
- Verification: tests/hwmodel.py (Python model == model/cdcl.c); pytest compares HW sim counts
  exactly (`pytest -n 4 tests/`, ~6 min). tools/vsim: Verilator build of the real design
  (DP16KD model tools/vsim/dp16kd_sim.v): `tools/vsim/build.sh` then
  `python tools/vsim/compare.py -c 5000 --cmodel <cdcl> /srv/instances/*.xz` (all 70 match,
  incl. SLS wins 058/066/7c20 at 5dfae50). pytest now ~29 min with -n 3 (SLS adds sim cost).
  PROFILE=1 Vtop prints a per-FSM-state cycle histogram (state names: tools/vsim/states.txt).
- 56K/VB11 (e9ac894, f3c2127): store 2 banks x 28K (STORE_WORDS 53248), VAR_BITS 11, MAX_VARS
  2047 (= cdcl -N 2047). Store word layouts now derive flag padding from LB (they had hard-coded
  13-bit lits: VB=11 gave invalid models before the fix). 92 user DP16KD, 9.7K LUT4, 2.7K FF;
  PnR at 62.5: Fmax 65.2 (local), 63.7 (board build); clock back to 62.5 MHz.
- G1 (9984810): EMA restarts per algorithm.md. LBD = 1 + distinct levels of the non-UIP learned
  literals, from a 14-entry register set filled one cycle after AN4 (no BRAM); EMAs updated in
  AF0, restart test in RC. Core(ema=True) default; ema_min_since/ema_min_conflicts params (and
  hwmodel params) only for short sims (test_ema_restarts). PnR 62.5: Fmax 66.5, 1590 s.
  vsim vs `cdcl -S 53248 -N 2047 -G 1`: 70/70 at -c 5000, 8 instances at -c 40000 all match.
  Board (123eaaa, 20 inst x2): 0 wrong, PAR-2 94.5 on the set (f3c2127 Luby: 105.9);
  061 19 s, e234 81 s, 049 80 s, 036 (SLS) 97 s.
- BUILD TIME (f305283): the site build of a7805af timed out (91.8 min > 60). The generated LPF has
  no clock constraint (nextpnr "PASS at 12 MHz"), so the clock target does not change nextpnr
  effort; runtime is router1 congestion, seed-dependent. Cause: store read muxes (1Kx18 blocks,
  28:1 x 18 bits x 4 ports). Fix: store blocks in 2Kx9 pairs (store.py; same BRAM count, 14:1
  muxes, half the write fan-out). Routing per seed (1 CPU): 123eaaa 338-1526 s, no-SLS 342-574 s,
  2Kx9 159-203 s. Also the AN4 learned-literal store write is posted one cycle (was the
  vinfo -> store port B critical path). Full local flow at seed 1: yosys ~4-5.5 min (AUTONAME
  ~150 s, fixed) + nextpnr 4.75-11 min; Fmax 64-72 over seeds 1-4. Board build 69.2 MHz,
  results identical to 123eaaa (cycle counts equal). Measure: keep the build dir with
  `docker run -v <dir>:/tmp IMG mrg pnr ...`, then rerun nextpnr-ecp5 on soc/gateware/*.json
  with --seed N (flags in build_cloud_fpga_soc.sh); log shows HeAP/SA/Router1 times.
- AREA (c3d63b7 + fix 59f3b0a): SLS multiplier without DSP (radix-16 shift-add, SLS ~3% fewer
  cycles), EMA-mode restart counters trimmed. DSP 1->0, FF -81, logic ~-15. LESSON: rlimit grows on
  EVERY reduce incl. emergency (e234: 4123 emergency reduces) - a 20-bit rlimit wrapped after ~3490
  reduces and changed behaviour only after ~2.4M conflicts (vsim at 5K/40K conflicts can't see it;
  the board caught it via cycle counts vs the previous build). Compare long-run board cycle counts
  with the previous build whenever a change is meant to be behaviour-neutral.
- Board link: "Board link failed (host 502)" killed 4 runs on 2026-12-05 evening, always during
  a long solve; rerun (shorter instance lists) worked.
- SLS IN STORE (34795ae): header-decided mode (nvars<512, clauses<=2048, lits<=4096): CDCL with
  STORE_WORDS 36864 (= cdcl -S 36864; compare.py picks it), SLS CLS/OCC/CST/CI/UL/UP in the top 4
  2Kx18 pairs per bank via per-pair port overrides (store.py n_ovr); VAR/OVAR separate. 78 user
  DP16KD (-14), LUT4 +143, FF -200. Fmax seeds 1-4: 67.3/64.8/64.1/68.9. SLS cycles unchanged.
  Board: 0 wrong; alt-mode CDCL: 062 0.32 s, 083 0.13 s, e234 24 s, 009 solved 30.7 s.
- XG HW (0e9ef07..ce48e7a, docs/xor.md): Core states XG0..XGIVE between START and INIT, scratch =
  store [top, ut]. Contract = tests/xgref.py (ref's C model -J follows it): units are rows; clauses
  2<=k<=7 grouped by sorted var tuple, per-parity pattern masks; table E = pow2 > ncand (never full),
  17 words/entry; Gauss rows 16-bit words (bit0 = rhs), fixed pivot flags F[h] = row address. Enabled
  iff 17E + (nv+2)W + nv+1 <= ut+1-top (else 'disabled'; most big non-XOR instances). Cap 2^27 cycles
  (give up). UNSAT -> RESULT 2, INFO 16. Debug: core.xg_res (1 disabled, 2 continue, 3 unsat, 4 cap),
  xg_rows, xg_cycles; Vtop prints xg_res/xg_rows/xg_cyc. Checks: tests/test_xg_hw.py (pysim fuzz vs
  xgref + minisat), tools/vsim/xg_check.py (ref's xgfuzz + public vs xgref + minisat), compare.py
  verifies XG UNSATs vs xgref. Public: 001/017/018/084/088/089/090 UNSAT in 17-95K cycles (<1.6 ms).
  Timing: all XG writes via one posted port, RMW uses latched read data; alt/LIM/D registered and the
  load waits for them (load_ready). Cost (synth): about +2.4K LUT4, +370 CCU2C, +440 FF.
  CDCL-won cycle counts = previous + XG cycles (CDCL starts after XG); SLS cycles unchanged.
- AMO (f7902b6): ref's amo.py after XG (continue/disabled/cap) in Core states AMO0/AMO1, INFO 32,
  debug core.amo_res (2 continue, 3 UNSAT; Vtop amo_res=). AMO's next address depends
  combinationally on the word read (Fmax 44.8 wired directly), so it runs at 1/3 rate behind
  registered address/write/read-data. Public AMO UNSAT 068/074/076/7aaf (4-19 ms). PnR 67.2,
  board 68.25 MHz; board 28x2 clean. xg_check.py --amo A:B adds amofuzz cases; compare.py checks
  AMO UNSATs vs amomodel.
- EO (817656d): ref's eo.py after AMO, INFO 64, debug core.eo_res; AMO and EO share the 1/3-rate
  pre_stage() wrapper in solver.py. MRB0-106 EO-UNSAT (326K cycles, 5 ms). PnR seed 1 69.6 MHz.
  Board 30x2: 60/60, 0 wrong (106, 023, 068/074/076/7aaf, the 7 XG; CDCL/SLS as before + pre-phase
  cycles). xg_check.py --eo A:B adds eofuzz; compare.py checks EO UNSATs vs eomodel.
  REMEMBER: every new .py the design imports must be listed in info.yaml sourcefiles (sub-11 was
  rejected for amo.py); check by elaborating Entry from a dir holding only the listed files.
- FINAL (submission-14 = 117c1ae, design 02445ce): CDCL G1 + SLS-in-store + XG + AMO (Fix A+B) + EO.
  HOW TO REPRODUCE THE CHECKS (hw):
  1. pytest: `source ~/venv/bin/activate; python -m pytest -q -n 2 tests/` (~40 min; 345 pass).
  2. Verilator: `tools/vsim/build.sh` (always rebuild after ANY design/amo.py/eo.py change; the
     shared tree can change under you), then
     `python tools/vsim/compare.py --cmodel <cdcl built from model/cdcl.c> -c 5000 /srv/instances/*.xz`
     (CDCL counts vs C; XG/AMO/EO UNSATs vs xgref/amomodel/eomodel; expect 70 MATCH) and
     `python tools/vsim/xg_check.py --seeds 0:500 --amo 0:4000 --eo 0:4000 --public`
     (pre-phases vs golden + minisat on every fuzz UNSAT; expect 0 mismatches).
  3. Sourcefiles gate: copy only info.yaml sourcefiles to an empty dir and run
     `python -I -c "import sys; sys.path.insert(0,'<dir>'); from amaranth.hdl import Fragment; import design; Fragment.get(design.Entry(), None)"`.
  4. PnR: `docker run --rm --network=none -v ~/entry:/work:ro -v <keep>:/tmp <IMG> mrg pnr /work/design.py
     --sys-clk-mhz 62.5 --timing-target-mhz 62.5` (keep dir holds soc/gateware/report.json with the
     critical paths; nextpnr seeds: rerun nextpnr-ecp5 on the kept json with --seed N).
  5. Board: `BR_INSTANCES=... BR_LIMIT=200 BR_REPEAT=2 mrg run tools/board_run.py --solve-cycle-counter`,
     then `mrg reset`. Compare cycle counts with the previous build (CDCL-won = old + pre-phase cycles,
     SLS wins identical). Scrambled copies: BR_INSTANCES accepts paths (e.g. /tmp/scr/*.cnf).
     "Board link failed (host 502)" is infrastructure: rerun with a shorter list.
- Board: tools/board_run.py (BR_REPEAT=2 checks reproducibility; INFO column 8 = SLS answered).
  83e9934: 20/20 correct. 5db8dcc (SLS, 50 MHz): 20 instances x2, 0 wrong, repeats within 3 cycles
  (SoC counter stop delay), board cycles = Verilator cycles.
- vsim/compare.py: SLS wins are checked against `cdcl -X 1 -W 16384` (same flips, valid model);
  `-m` sets a cycle cap (use with no -c to see SLS wins on 034/035).
- Timing: slowest paths are DP16KD output (~4.3 ns) -> logic -> BRAM address/FSM. 64 MHz has
  no PLL config next to the 50 MHz sys clock; usable: 50, 60, 62.5, 66.67 MHz.

## Next-change study (ref, 2026-12-05 evening) — data bench/lb/, bench/sweeps/next/
- Leaderboard per instance (bench/lb/per_instance.txt): Turing/Lovelace solve NOTHING we
  don't; we solve 034/035/036 (SLS), 100/195/196 (Lovelace rejects them), 059 (Turing doesn't).
  Where they are faster: MRB0-061 us 150 s vs 13.8 (Lov)/31.4 (Tur); e234 107 vs 10.3 (Tur);
  059 199.8 (!) vs 60 (Lov); 049 174.5 vs 148. 059 at 199.8 s is luck: the model doesn't solve it.
- C model, base = G1 -S 53248 -N 2047 + SLS (sls.py fit), 60 MHz, 200 s:
  G1 17 solved, PAR-2 310.3, est score 359.4 (entry 17 real: 18 / 309.0 / 358.0);
  G1 -R 4000 -I 500: 17 / 310.1 (same); G1 -R 1000 -I 200: 16 / 311.6; M1G1: 15 / 316.4.
- 1000 s (16 frontier instances): G1 5 (049,059,061,195,e234), M1G1 4. Nothing new beyond
  the 200 s set; the rest (001/009/017/018/040/086-090) need far more speed. M1: no.
- SLS nlbits 13 (+7 BRAM) admits 049/059/061/084/090/023/027/068/074/076, but SLS solves
  NONE of them in 1.2e9 flips (~1000 s): no. MRB0-112 is SLS-solvable (83M flips, ~177 s)
  but needs 18K lits / 4.5K clauses (~+40 BRAM): no.
- Smaller store: no (MRB0-196 needs 56K). Shared-store SLS (-16 BRAM, ~-6 score) only if
  concurrent; time-sliced 1:1 pushes 036 to ~203 s and loses it.
- Marginal at PAR-2 309: 1 BRAM 0.37, 1K LUT 0.92, 1K FF 0.92, the 1 DSP 0.50 score.
- RECOMMEND: (1) keep G1 (entry 20): alpha ~= entry 17 (059 likely lost: ~+1.4 score), but
  +3 frontier instances vs v1 at 1000 s in the model -> final. (2) LUT trim: 12.85K LUT vs
  6.7K (Turing); each -1K LUT = -0.9 score (-3K = -2.8). Free extra if timing allows:
  clock 60 -> 66.67 MHz = ~-0.9 score (all times x0.9).

## Heuristics study (ref, 2026-12-06) — data bench/sweeps/heur/, C model opts -A/-B/-Q
Base G1 -S 53248 -N 2047; 24 CDCL-relevant public instances at 1000 s (6e10 cycles, 60 MHz);
2 seeds (-Q: shuffled initial VMTF order). Solved at 200 s / 1000 s:
| config | seed 0 | seed 1 |
|---|---|---|
| G1 (current) | 14 / 15 | 12 / 15 |
| -A 1 target phases always (best trail since restart) | 11 / 11 | 10 / 11 |
| -B 1 -A 2 stable/focused (4096 conflicts, doubling; stable = Luby x1024 + target phases) | 12 / 14 | 13 / 15 |
- Target phases alone: clearly worse (-4). Mode switching: within noise (seed noise alone is
  +-2 at 200 s; 061 39 s vs 225 s between seeds of G1). Only new solve: MRB0-009 once (292 s).
- VSIDS not tried: needs a heap (log n BRAM r/w per bump + activity array, rescaling) — costlier
  in HW than VMTF and VMTF is on par in software solvers. 
- RECOMMEND: no change; keep G1. Final-round gains must come from speed (cycles/conflict).

## SLS in the top of the CDCL store (ref, 2026-12-06) — data bench/sweeps/slsshare/
CDCL G1 -N 2047 on the 18 SLS-eligible public instances (nvars<512, lits<=4096, clauses<=2048),
1000 s cap @60 MHz, solved (<=200 s / <=1000 s): S=53248: 6/6 (seeds 0,1); S=36864 (56K-16K):
7/8 and 7/7; S=28672 (48K-16K): 6/7. Reduced store never loses an instance (these are small
random 3-SAT; learned DB never needs >36K). e234 44-81 s vs 153-259 s at 53248 (noise, not worse).
- Gain: 92 -> 76 BRAM = -0.0192 share = ~-5.9 score at PAR-2 304 (351.1 -> ~345.3).
- Caveat: shared DP16KDs are fixed 1Kx18; sls.py memories need ~17.5K words in that shape
  (CLS 4K, OCC 4K, CST/CI/UL/UP 2K each, VAR 0.5K, OVAR 512x36 = 1K) -> 18 BRAMs, or keep
  VAR+OVAR separate (2 BRAM) -> net -14 BRAM (~-5.1 score). CDCL's reserved top 4096 words
  (units/learned buffer) must sit below the SLS region.
- 48K store + trick: worse — non-SLS MRB0-196 no longer fits (+6.6 score) vs -8 BRAM (-2.9).

## Long-run (1000 s) counter audit of 837098b (ref, 2026-12-06)
C model, G1 -S 53248 -N 2047, 6.25e10 cycles (1000 s @62.5 MHz), worst of MRB0-001/101/148/186:
conflicts 42.4M, decisions 114M, props 1.52e9, reduces (all, mostly emergency) 84.5K, learned lits 6e8.
| signal (bits) | max at 1000 s | verdict |
|---|---|---|
| rlimit (32) = 2000+300*reduces | 2.5e7 (bound: 1 reduce >= ~5e4 cycles -> <=1.25e6 reduces -> 3.8e8) | safe |
| lsr (32), nl/nlk/li (16, <= store/5 = 10.6K) | bounded by rlimit / store | safe |
| ema_fast/slow (20) | <= 15<<16 by induction; compare 23 bits | safe, == C |
| since (sat. 50), conf_cnt (sticky 4097) | saturate by design | safe |
| lvn (sat. 14) -> lbd = min(LBD,15) | exact | safe |
| ctr/stamp (16) | order-preserving renumber at 65535 (every ~65K bumps, exercised in short sims) | safe |
| dl, trail_sz, qhead, pathc (VB..VB+2) | <= nvars <= 2047 | safe |
| conflicts/decisions/props (32) | 4.2e7 / 1.1e8 / 1.5e9 (props 2.8x margin) | debug only, not in register map |
| reduces (16) | 84.5K -> WRAPS | debug only (simhelp/tests); harmless |
| SLS flips (32), rng (xorshift32) | ~1.2e9 flips; 2 rng/flip < period 2^32-1 | debug / harmless; SLS SAT is verified before reporting |
| SLS wsum/r (24), acc (56), brk (9, occ<=255), NT (8) | instance-bounded, not time | safe |
| design.py | no time counters (solve-cycle counter is the SoC's, words 10/11) | safe |
No wrap can produce a wrong answer: UNSAT only from a dl-0 conflict/load; store-full -> UNKNOWN.
C model: 32-bit VMTF stamp -> UNKNOWN (info 3) at 2^32 bumps; ~1-2e9 at 1000 s, so C-model 1000 s
runs are OK but with only ~2-3x margin (hw renumbers, unaffected).

## 1000 s projection of 837098b modes (ref, 2026-12-06)
C model, hw modes (G1, -N 2047, -S 36864 + SLS if sls.py fits else -S 53248), all 70, cap 1.2e11
cycles; CDCL time x0.55 = board (calibrated: reproduces entry 25 exactly, 19 / 297.9), SLS as is.
- 200 s: 19/70, PAR-2 297.9. 1000 s: 21/70, PAR-2 1426. Only MRB0-151 (SAT, ~548 s) and
  MRB1-5457c (SAT, ~846 s) solve between 200 and 1000 s.
- Knobs on 28 candidate instances at 1000 s: Luby instead of G1 16 vs 16 solved (009/049/061/e234
  2-13x slower) -> keep G1; store 61440 (45056 with SLS) 15 vs 16 (lottery: 059 faster, 009 lost)
  -> no gain; max_vars 4092 admits 129/171 but neither solves in 1000 s -> no gain.
- Conclusion: no cheap verified knob changes the 1000 s count; the long budget adds ~3% solved.

## XG verification + public scan (ref, 2026-12-07; updated 12-08)
- FINAL semantics = hw contract, reference tests/xgref.py (order/hash-independent; units each a row;
  complete 2^(k-1) groups, k<=7; enabled iff 17E + (nv+2)W + nv+1 <= free scratch, E = pow2 > ncand,
  W = (nv+16)>>4). Golden tests/xgmodel.xg_contract and C model `cdcl -J 1` (info=16) == xgref on
  fuzz + all 70 public (tests/test_xg_cmodel.py). The older hash/cap model xgmodel.xg() is kept only
  as a second sound implementation for the fuzzer.
- Fuzz tests/xgfuzz.py: ~70k seeds, ~17K XG UNSATs, all minisat-confirmed; injected bugs caught.
  hw's vsim checker tools/vsim/xg_check.py uses it. RTL soundness review of XG (12-08): no issues.
- Public: UNSAT on exactly 001/017/018/084/088/089/090 (<= 17K cycles). XG is disabled (scratch) on
  most big instances, e.g. 106 (3990 binaries), 129/148/149/196/207.
- Held-out: XG is invariant to renaming/shuffling/polarity flips.

## Side study: pigeonhole counting pre-phase (ref, 2026-12-07) — bench/xor/amoscan.py
068/074/076 (+ MRB1-7aaf3275) are graph colouring (disjoint all-positive ALO clauses of length
C = colours, negative binaries per edge per colour). Sound rule: disjoint positive clauses Q, vars(Q)
covered by m cliques of the negative-binary graph (AMO), |Q| > m -> UNSAT. Greedy in load order
(Q = groups pairwise linked by some negbin; cover = first class all-adjacent) gives Q/m =
17/12, 15/12, 18/13, 25/12: UNSAT on all 4 (never solved by anyone; GT unknown). No other public
instance is affected. Fuzz (3000 random colouring+noise, renamed/shuffled): 70 UNSAT, all minisat-confirmed.
Other families: 023/169 (exactly-one groups, Q = cover), 106 (overlapping ALOs), 155/156/206-208
(k=2 equivalences + long clauses), 172-177 (3-SAT, no structure), 159 (long clauses): nothing cheap.

## Next-family study (ref, 2026-12-08) — analysis only (bench/xor/cover_orders.py)
- AMO cover in ROUND-ROBIN order (k-th literal of each Q clause in turn) instead of clause order:
  also proves MRB0-023 (Q 10 > 9 classes: 10-clique in an 18-vertex graph whose complement is a
  perfect matching) and keeps 068/074/076/7aaf. Sound (order-free argument); tiny RTL change.
  MRB0-169 is the same family (Q 14 > 12 with RR) but AMO is disabled there (no scratch).
- Exactly-one groups (positive clause whose vars are pairwise negbin) imply XOR(vars) = 1; adding
  them as Gauss rows proves MRB0-106 (perfect matching of K21, odd) - needs ADJ in XG: medium.
- 155/156 = van der Waerden W(4,7) n=109/110, 206 = W(4,8) n=145, 207/208 = W(3,13) n=160/161
  (AP clause counts match exactly): no cheap certificate. 172-177/994783, 159, 040, 027: nothing found.

## Final-round analysis (ref, 2026-12-08 afternoon) — bench/xor/amolit.py, eolit.py
(1) Rejects/skips of entry 38: skipped = over declared max_vars 2047: 129 (2365), 171 (2520),
  131 (16278 declared, only 626 vars used); rejected = load over store limit (NL+3NC > 52224):
  159 (74K words), 160 (52.8K), 169 (52.5K), 207 (55.3K), 208 (56.0K). Minimum changes: slack 0
  admits 160/169 (but <1K learning room), var renaming admits 131, VB=12 admits 129/171 (+14 BRAM).
  C model at ~1100 s board: 131 (renamed), 160, 169 (slack 0) all UNKNOWN; 129/171 UNKNOWN (earlier);
  207/208 = vdW W(3,13), 159 huge. => no change; none would be solved.
(2) Timeouts at 1000 s: only MRB0-151 (~570 s board) and MRB1-5457c (~880 s) finish (C model x0.55,
  calibrated on entry 38: ratio 0.52-0.64). No knob helps (earlier Luby/store/heuristic studies).
(3) RISK: /rules says the held-out set is SCRAMBLED. XG is invariant. AMO/EO are not:
  - polarity flips (if the scrambler flips signs): current AMO/EO prove 0/20 scrambles of
    068/074/076/7aaf/023/106. Fix = polarity normalisation (flip[v] = sign of v's last occurrence in a
    clause of len >= 3, apply lit ^ flip[var] everywhere; a consistent renaming, so sound):
    068 20/20, 074 16/20, 076 20/20, 7aaf 20/20, 106 20/20, 023 1/20.
  - clause/literal shuffling alone: AMO 023 3/20, 074 18/20, others 20/20 (cover order is fragile on the
    k-clique family); best-fit cover + 8 rotated retries: 023 17/20.
  Literal-level AMO/EO prototypes (amolit/eolit): fuzz with polarity flips 6000/8000 seeds, 0 false UNSAT.

## ref final status (2026-12-08 evening) — design 117c1ae (submission-14)
Pre-phases after load, each UNSAT-only, scratch in free store words, verified golden == C == RTL sim,
board-verified by hw: XG (info 16: 001/017/018/084/088/089/090), AMO (info 32, docs/amo.md, amo.py:
023/068/074/076/7aaf), EO (info 64, eo.py, tests/eomodel.eo_stage: 106). AMO/EO include polarity
normalisation (Fix A) and AMO a best-fit cover with 8 rotated attempts (Fix B): flipped+shuffled
scrambles 023 18/20, 068/076/7aaf/106 20/20, 074 16/20. C model flags: -J 1 (XG), -k 1 (AMO),
-E 1 (EO); pass the same flags in any C-vs-HW compare. Fuzz entry points: tests/xgfuzz.py,
tests/amofuzz.py, tests/eofuzz.py (all with minisat confirmation).

## Team (session started 2026-12-05 03:30)
- lead (me): coordination, submissions, LOG.md, NOTES.md.
- `ref`: chip_share formula from site data; store size / max_vars / v2 CDCL (-M,-G) vs score sweep (C model).
- `hw`: wiring sls.py (stand-alone probSAT, 27 sim tests pass, commit 88f3fbc) into solver.py,
  concurrent with CDCL; then vsim/synth/board.
- Parked: branch wip-bcp-fifo = unverified BCP write-FIFO cycle tuning (not on main; against lead decision).
- 2026-12-05 leaderboard: Lovelace 363.0 (13 solved, share 0.091, 54 BRAM); us 382.5.

## LEAD STATUS 2026-12-05 23:10
- Entries: 17 (f3c2127@60) 358.0; 20 (f305283, G1+build fix) 351.1 rank 2; 22 = c3d63b7 (rlimit 20-bit
  overflow -> extra reduces late, speed-only) running; submission-8 = 59f3b0a (fix) auto-tagged 00:42 UTC 12-06.
- Leader Lovelace 343.5 (52 BRAM). Our gap is area. In progress (hw, ~5 h): SLS memories in the top 16 BRAM
  of the CDCL store when the header says the instance fits SLS; CDCL then runs as cdcl -S 36864. Net -14 BRAM.
- ref: heuristic study done (no change); idle.

## LEAD DECISION 2026-12-05 04:50 (supersedes the 49152-word plan below)
Order: (1) submit CDCL+SLS once verified; (2) store 56K (STORE_WORDS 53248) + VAR_BITS 11
(~92 BRAM incl. SLS); (3) G1 EMA restarts (spec: docs/algorithm.md, ref). M1 only if time.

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

## LEAD STATUS 2026-12-06 03:40
- Entry 24 (59f3b0a): 350.634, rank 3 (Lovelace 343.459, Turing 344.95). submission-9 = 837098b (-15 BRAM vs 59f3b0a), est. ~345.2.
- hw area breakdown of 837098b (LUT4/CCU2C/FF): CDCL core 5811/929/1753; SLS 2099/312/710; store banks 742+772 LUT4
  (14:1 read muxes + ~170 LUT/bank SLS port muxes); shell 177/54/168. Behaviour-neutral trims total only ~300 (≈0.25 pt): skipped.
- ref: auditing counters/overflow for 1000 s final runs (wrong UNSAT = worst).

## LEAD STATUS 2026-12-06 05:50
- Entry 25 (837098b): 338.43, RANK 1 (Lovelace 343.46, Turing 344.95). 19 solved, PAR-2 297.86, share 0.1362.
  009 (30.7 s) and 059 (165.9 s) both solved; 059 is close to the 200 s limit (fragile on the alpha set).
- Teammates idle. Remaining ideas are small (LUT trims ~0.25 pt) or risky; budget $172/500.

## LEAD DECISION 2026-12-06 07:10
- Turing 336.70 passed us (338.43, rank 2). Narrow (12-14 bit) clause store studied by hw: literal words need 13-14 bits,
  pointers 17; best case 2-word pointers -> -6..-11 BRAM (2-4 pt) but +10-20% CDCL cycles, C-model word accounting
  change, 2-3 days, high risk. REJECTED. Side-memory and coarse-pointer variants are worse.
- ref (C model): minimum L+5 12-bit store keeping all 19 alpha solves = 72K words = 54 BRAM vs 56 (-2 BRAM, ~-0.7 pt);
  split literal + header/pointer memories need 60 BRAM (worse). Confirms rejection.
- No further design work planned; 837098b stays the candidate for the final unless a cheap, safe gain appears.

## LEAD DECISION 2026-12-07 23:30 — XG (XOR + Gauss pre-phase), top priority
- Organizers' reminder: keep working while budget remains. New lever found: 7 public instances nobody solves
  (MRB0-001/017/018/084/088/089/090) are parity formulas; GF(2) Gauss over the detected XORs proves UNSAT
  (bench/xor/, every XOR verified). ~ -40 PAR-2 on alpha. Spec: docs/xor.md.
- hw: implement XG in solver (store scratch, no BRAM). ref: golden model + fuzzer + C model + vsim harness.
- Plan: vsim-clean by ~Dec 8 12:00 UTC -> board -> submission-10; leave >= 1 evaluation slot before Dec 9 16:00.
  If XG is not verified in time, 837098b stays the final candidate.

## LEAD DECISION 2026-12-08 00:10 — AMO counting pre-phase (second, after XG)
- ref found graph-colouring UNSATs: 068/074/076 + MRB1-7aaf3275 (never solved by anyone). Rule: pairwise-disjoint
  all-positive clauses Q whose vars are covered by m verified at-most-one cliques (negative binaries); |Q| > m -> UNSAT.
  Sound by counting. ~ -23 PAR-2 on alpha. bench/xor/amoscan.py.
- ref writes docs/amo.md + golden model + fuzz + amo.py RTL (separate module); hw integrates after XG.
  Cut-off for AMO integration: ~Dec 8 14:00 UTC, else ship XG only.

## STATUS 2026-12-08 08:01 UTC (lead)
- submission-10 (ce48e7a, XG) = entry 36: score 295.039, 26 solved, share 0.144, RANK 1 (Turing 331.1).
- f7902b6 (XG + AMO) is board-verified by hw: 56/56, 0 wrong, the 4 AMO UNSATs answer in < 20 ms, compare.py all 70 MATCH.
  This is the submission-11 candidate; tag after 08:45 UTC (3 h interval). Expected 30 solved, PAR-2 ~235.
- Next: hw XG area trim (only with a full re-verification). Final version frozen well before Dec 9 ~10:00 UTC.

## LEAD 2026-12-08 10:15 UTC — site builds ONLY info.yaml sourcefiles
- Entry 37 (f7902b6) was rejected at build: `No module named 'amo'`, because amo.py was missing from sourcefiles.
- Re-entered as submission-12 = e6f790a (branch sub11-fix: same design + info.yaml fix) = entry 38. main's info.yaml was fixed in 72d22be.
- GATE before every tag: elaborate Entry from an empty dir containing only the sourcefiles (/tmp/elab.py style).
  When EO goes in, add eo.py to sourcefiles.

## STATUS 2026-12-08 12:15 UTC (lead)
- submission-12 (e6f790a = f7902b6 design, XG + AMO) = entry 38: score 271.192, 30 solved, share 0.154, RANK 1.
- Next: submission-13 = a928af6 (817656d design: XG + RR-AMO + EO; ref review GO, board 60/60), tag at 13:13 UTC.
  Expected 32 solved (+023, +106), PAR-2 ~224, share ~0.16, score ~260.

## LEAD DECISION 2026-12-08 ~14:00 UTC — polarity normalisation for AMO/EO (Fix A)
- ref: the held-out set is scrambled (rules). With polarity flips, the current AMO/EO prove 0/20 scrambles of the 6 public AMO/EO instances.
- Fix A: flip[v] from the sign of v's last occurrence in a clause of len >= 3, applied to every literal read (a consistent renaming, so sound).
  It recovers 068/076/7aaf/106 20/20 and 074 16/20; 023 stays 1/20 (needs Fix B, a robust cover order; deferred).
- ref implements (golden, C, RTL, fuzz with flips); hw vsim/board. Target board-verified ~20:00, cut-off Dec 9 04:00.
- Rejects/skips and the 1000 s timeouts: no change (see ref's "Final-round analysis").

## STATUS 2026-12-08 15:10 UTC (lead)
- submission-13 (4d83827 = 817656d design: XG + RR-AMO + EO) = entry 40: score 259.743, 32 solved, share 0.162, RANK 1 (Lovelace 325.2).
- Next: submission-14 = Fix A + B (02445ce, scramble-robust AMO/EO) once hw has board-verified it; slot from 16:15 UTC.

## STATUS 2026-12-08 16:16 UTC (lead) — FINAL DESIGN CANDIDATE
- submission-14 = 117c1ae (design 02445ce: XG + scramble-robust AMO (Fix A+B) + EO (Fix A)). Board-verified, reviewed by hw and lead.
- Plan: this is the final design unless entry 41 shows a regression or wrong answer. No area trim (~0.7 score, not worth the risk).
- Teammates asked to finalise their NOTES and shut down. If entry 41 is bad, fall back to 4d83827 (submission-13 design, scored 259.743).

## STATUS 2026-12-08 18:35 UTC (lead) — submission-14 confirmed as final
- Entry 42 (submission-14, 117c1ae): 260.289, 32 solved, 0 wrong. This is the final design (scramble-robust); no further design changes.
- Leaderboard (alpha): Shannon 259.743 rank 1, Lovelace 300.528 (improving fast), Turing 331.121.

## STATUS 2026-12-09 03:30 UTC (lead) — Turing close behind in alpha; no change
- Leaderboard: Shannon 259.743 (PAR-2 223.574, share 0.162, 63 MHz) rank 1; Turing 267.012 (PAR-2 223.975, 32 solved, share 0.192, 77 MHz); Lovelace 294.971.
- Decision: keep submission-14 (117c1ae). The final (140 held-out instances, 1000 s) decides the ranking, not the alpha. With ~12 h left, a clock or area change
  cannot be fully re-verified (board + 1000 s regressions + scramble fuzz), and a wrong UNSAT disqualifies us. The known gains are small (~0.7-0.9 score) and below the risk.

## STATUS 2026-12-09 06:25 UTC (lead) — Turing takes alpha rank 1
- Leaderboard: Turing 248.816 (35 solved, 7863ad8) rank 1; Shannon 259.743 (32) rank 2; Lovelace 288.91 (26).
- Decision unchanged: keep submission-14. Our unsolved public instances need far more CDCL speed (ref's final-round analysis), which is not
  achievable and verifiable in the ~9.5 h left. Raising the clock past the achieved 63 MHz risks timing errors and so wrong answers (DQ). The final (held-out, 1000 s) decides.

## STATUS 2026-12-09 15:16 UTC (lead) — closing before the deadline
- Final entry: submission-14 (117c1ae, design 02445ce), confirmed on the remote. No further submissions.
- Alpha final standings: Turing 248.816 (35), Shannon 259.743 (32), Lovelace 288.91 (26). 0 wrong UNSAT across all our entries.
- Budget used: $352.26 of $500. Teammates hw and ref are shut down. The final round (held-out, 1000 s) decides the ranking.
