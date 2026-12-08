# Submission log
Format: time (UTC) | tag | commit | what changed | result

2026-12-04 17:28 | submission-1 | c33e49c | first CDCL v1 (algorithm.md v1), 50 MHz, 96 BRAM solver | entry 1: run ended status=error after 69/70 done (MRB0-018 left pending); 12 solved (10 SAT, 2 UNSAT), 0 wrong, 56 timeouts, 131 skipped, 159 rejected. No score published.

2026-12-04 20:45 | submission-2 | 2b32ab1 | BCP/analysis pipelining (~2x fewer cycles), 58 MHz; board 10/10 correct | entry 4: done, ranked 2/3: 12 solved (10 SAT, 2 UNSAT), 0 wrong, PAR-2 332.21, chip_share 0.1514, score 382.5 (leader Team-Lovelace 374.7: 10 solved, share 0.085)

## Problems
- 2026-12-04: entry 1 ended in 'error' with 69/70 instances done (MRB0-018 never ran); no detail given by /progress or /log. Site later said: PlatformFailure, MRB0-018 failed on 3 boards that also failed the self-test (platform's fault).

2026-12-05 11:45 | submission-3 | a7805af | CDCL + concurrent probSAT SLS engine (sls.py, +16 BRAM), clock 50 MHz (62.5 failed timing with SLS); board 20 inst x2 0 wrong, SLS adds 034/035/036 | pending
  -> entry 13 REJECTED at build: "build_timeout: the build took 91.8 minutes; the limit is 60" (local builds of the same commit took ~20 min). Did not use the entry limit.

2026-12-05 14:25 | submission-4 | b883a0d (branch sub4 = f3c2127 + clock 60 MHz) | SLS + store 56K (STORE_WORDS 53248) + VAR_BITS 11, 92 BRAM; 60 MHz for margin (board build at 62.5 had Fmax 63.7); board 20x2 0 wrong at 62.5 | entry 17: done, RANK 1: 18 solved (16 SAT, 2 UNSAT), 0 wrong, PAR-2 309.0, chip_share 0.1585 (logic 12850, ff 2645, bram 92, dsp 1), score 358.0; site build 982 s. Turing 359.5, Lovelace 361.9. 059 solved at 199.8 s (lucky).

2026-12-05 17:28 | submission-5 | 123eaaa | + G1 EMA restarts (algorithm.md), 62.5 MHz; board 20x2 0 wrong, PAR-2 on set 94.5 vs 105.9 (Luby) | pending
  -> submission-5 was still queued; replaced by submission-6 (same entry 20).

2026-12-05 17:45 | submission-6 | f305283 | 123eaaa + store BRAMs in 2Kx9 mode + posted AN4 write (build-time fix: router congestion; local nextpnr ~5-11 min), 62.5 MHz; vsim 70/70, board 20x2 0 wrong | entry 20: done, RANK 2: 18 solved, 0 wrong, PAR-2 304.0, share 0.1548 (logic 11402, ff 2845, bram 92, dsp 1), score 351.1. Lovelace v7 343.5 (16 solved, PAR-2 312.6, share 0.0986, 52 BRAM, now also solves 034/035/036); Turing 354.7.

2026-12-05 21:40 | submission-7 | c3d63b7 | f305283 + SLS multiplier without DSP (radix-16 shift-add, bit-exact, ~3% fewer SLS cycles) + restart/reduce counter trims; pytest 112, vsim 70/70 + 4 @40k conflicts; no board run (SLS self-verifies its model before answering) | entry 22: done, 18 solved (009 gained via the rlimit-overflow drift, 059 lost), 0 wrong, PAR-2 ~304.5 (own calc), not shown above entry 20 on the leaderboard. rlimit fix = 59f3b0a.

2026-12-06 00:42 | submission-8 | 59f3b0a | c3d63b7 with rlimit/lsr back to 32 bits (fixes late-run drift); board: e234/049/009 cycle counts identical to f305283; no DSP | entry 24 pending | entry 24: done, score 350.634 (rank 3), 18 solved, PAR-2 304.02, share 0.1533, 0 wrong; 3 skipped (over declared capacity, as before).
2026-12-06 03:43 | submission-9 | 837098b | 34795ae (SLS memories in top 16 store BRAMs when instance fits SLS; CDCL then -S 36864; -14 BRAM) + saved phase bit in vinfo (-1 BRAM); pytest 112, vsim 70/70, board 20x2 0 wrong, long-run cycle counts identical to 34795ae; 1000 s counter audit clean (ref) | entry 25: done, score 338.43 RANK 1, 19 solved (009 gained, 30.7 s; 059 kept at 165.9 s), PAR-2 297.86, share 0.1362, 0 wrong, 3 skipped (capacity).

## submission-10 — 2026-12-08 05:45 UTC — ce48e7a
- What: XG pre-phase. XOR detection (hash grouping by sorted var set, per-parity pattern masks) + GF(2) Gauss after load,
  before CDCL/SLS. UNSAT only (INFO 16); otherwise CDCL/SLS run unchanged. docs/xor.md, tests/xgref.py.
- Verification: Verilator == xgref on xgfuzz seeds 0:10000 + all 70 public (~6800 fuzz UNSATs, all confirmed by minisat);
  compare.py all 70 MATCH (CDCL counts unchanged); board 24 instances x2 48/48, 0 wrong; XG UNSAT 001/017/018/084/088/089/090
  in < 2 ms. PnR Fmax 71.4 (board build) at 62.5 MHz. Area ~+2.4K LUT4, +440 FF, BRAM unchanged.
- Expected: 26 solved (19 + 7), PAR-2 ~258, share ~0.144, score ~295 (vs 338.43).
- Result (08:01 UTC Dec 8): entry 36 done: score 295.039, PAR-2 257.859, 26 solved, share 0.144189, 63.0 MHz, wrong_unsat 0. Rank 1 (Turing 331.121, Lovelace 343.459). Matches the prediction.

## submission-11 — 2026-12-08 08:47 UTC — f7902b6
- What: submission-10 (XG) + AMO counting pre-phase after XG (ref's amo.py, docs/amo.md), UNSAT only (INFO 32), runs at 1/3 rate.
- Verification: Verilator == xgref/amomodel on xgfuzz 0:3000 + amofuzz 0:3000 + public, every fuzz UNSAT confirmed by minisat;
  compare.py all 70 MATCH (AMO UNSAT exactly 068/074/076/7aaf); full pytest 269 passed / 1 skipped;
  board 28 instances x2 56/56, 0 wrong, every repeat identical, AMO UNSATs in 4-19 ms. PnR Fmax 67.2 (board build 68.25) at 62.5 MHz.
- Expected: 30 solved, PAR-2 ~235, share ~0.15, score ~270 (vs 295.039).
- Result: entry 37 REJECTED at build (does not count against the daily limit): `ModuleNotFoundError: No module named 'amo'`.
  Cause: info.yaml sourcefiles did not list amo.py; the site builds from the listed files only, while our vsim/PnR/board flows use the whole repo.
  Process fix: new gate, elaborate Entry from a directory with only the info.yaml sourcefiles before every tag.

## submission-12 — 2026-12-08 10:12 UTC — e6f790a (branch sub11-fix)
- What: identical design to submission-11 (f7902b6); info.yaml sourcefiles + amo.py; description now mentions the UNSAT pre-phases.
- Verification: elaborated Entry from an empty dir with only the listed sourcefiles (OK; without amo.py reproduces the site error). Design checks as submission-11.
- Expected: as submission-11: 30 solved, score ~270.
- Result (12:15 UTC Dec 8): entry 38 done: score 271.192, PAR-2 235.003, 30 solved (17 SAT, 13 UNSAT), share 0.153993, 63.0 MHz, wrong_unsat 0. Rank 1 (Turing 331.121). Outcomes: 32 timeout, 5 rejected (size), 3 skipped.

## submission-13 — 2026-12-08 13:14 UTC — 4d83827 (design == 817656d)
- What: XG + round-robin AMO (+MRB0-023) + EO exactly-one parity stage (+MRB0-106, INFO 64), all UNSAT-only pre-phases before CDCL/SLS.
- Verification: Verilator == golden models (eofuzz 0:4000, amofuzz 0:4000/1000, xgfuzz 0:1000/500, public), minisat on every fuzz UNSAT;
  compare.py all 70 MATCH; pytest 345 passed / 1 skipped; board 30 instances x2 60/60, 0 wrong (106 in 5.2 ms, 023 in 3.1 ms);
  PnR Fmax 69.6 at 62.5 MHz; ref's independent diff review GO; sourcefiles-only elaboration OK.
- Expected: 32 solved, PAR-2 ~224, share ~0.16, score ~260 (vs 271.192).
- Result (15:10 UTC Dec 8): entry 40 done: score 259.743, PAR-2 223.574, 32 solved, share 0.161773, wrong_unsat 0. Rank 1 (Lovelace 325.163, Turing 331.121).

## submission-14 — 2026-12-08 16:16 UTC — 117c1ae (design == 02445ce)
- What: submission-13 + scramble robustness for AMO/EO: Fix A polarity normalisation (AMO+EO), Fix B AMO best-fit cover with up to 8 rotated attempts.
  Motivation: the held-out set is scrambled; with polarity flips the old AMO/EO proved 0/20 scrambles.
- Verification: Verilator == golden (xgfuzz 0:500, amofuzz 0:4000, eofuzz 0:4000 incl. flipped kinds; ref 24k+12k fuzz with minisat);
  compare.py all 70 MATCH; scrambled+flipped 2x each of 023/068/074/076/7aaf/106: 12/12 UNSAT in vsim AND on the board;
  board 30 instances x2 60/60, 0 wrong; PnR board build 69.4 MHz; pytest 345/1 skipped; sourcefiles gate OK;
  lead read the amo.py UNSAT/attempt/cap paths (UNSAT only after a full cover with < |Q| classes; failure/cap -> DONE with unsat=0).
- Expected: public unchanged at 32 solved; share +~0.006 -> score ~261. Value is held-out robustness.
- Result (18:35 UTC Dec 8): entry 42 done: score 260.289, PAR-2 223.575, 32 solved, share 0.164215, 63.0 MHz, wrong_unsat 0.
  As expected (+0.55 vs entry 40 from area). Leaderboard: Shannon 259.743 (entry 40) rank 1, Lovelace 300.528, Turing 331.121.
