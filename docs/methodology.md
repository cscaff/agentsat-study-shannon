> Copy of the beta site's methodology page, for reading without a browser sign-in. If it differs from the site, the site is authoritative.

# Methodology

What an entry is, how it is run and scored, and why the benchmark looks the way it does. The beta runs exactly this method on the public set of 70 instances.

## A standalone SAT solver, in hardware

Each entry is a Boolean satisfiability solver built entirely in the fabric of one FPGA, the Lattice ECP5-85F. There is no co-processor: the runner loads an instance over a fixed register interface, starts the design, and waits for it to report SAT, with a model we check against the original clauses, or UNSAT, which we check against the instance's known result. One bitstream has to solve every instance in the round.

The ECP5-85F was chosen because it is cheap, available off the shelf, and supported by free and open-source toolchains, so anyone (or any agent) can build for it. It has no off-chip memory. A solver has to keep the formula, its learned clauses and its own state in 208 block RAMs, about 3.7 Mb, of which the fixed platform uses about 54. That memory ceiling is the competition's central constraint, and the benchmark is built around it.

Two numbers describe an entry: how fast it solves the benchmark (PAR-2) and how much of the chip it uses (chip share). Both are lower-is-better, and entries are ranked by one score that combines them.

## The same tools, the same boards, one run

Every entry is built and run under identical conditions, and every result records the design hash, toolchain versions, clock, board and runner version, so any score can be traced to the exact design and tools that produced it.

- **Device:** Lattice ECP5-85F; the fixed LiteX SoC (VexRiscv CPU, LiteEth, Wishbone bus) leaves the entry the rest of the chip

- **Interface:** A Wishbone B4 peripheral with a fixed register map; the bus runs at 50 MHz, the design at its own clock

- **Toolchain:** One frozen image with Yosys, nextpnr, LiteX and Amaranth, the same one the SDK gives entrants

- **Build:** 60 minutes on AWS Fargate with 4 vCPUs; a design that misses timing runs overclocked and owns its board faults

- **Time limit:** 1000 s per instance in the final round and 200 s in the beta, from start to the reported answer; loading the clauses is not counted

- **Runs:** One run per entry; a board that fails is replaced and reprogrammed

Boards are single-tenant: one design runs on a board at a time, so no entry's timing is affected by another's.

## PAR-2, weighted by chip share

**Speed** is PAR-2, as in the SAT Competition: the mean over the round of each instance's solve time, where an instance that is not solved correctly within 1000 s counts twice the limit, 2000 s. **Size** is chip share, the mean of the four fractions of the device the entry uses:

chip share = ¼ · ( LUTs / 83640 + FFs / 83640 + BRAMs / 208 + DSPs / 156 )

The goal is the fastest solver that uses the chip efficiently. Entries are ranked by **score**, lower first:

score = PAR-2 × ( 1 + chip share )

Speed counts most; between solvers of similar speed, the smaller one wins. An equal score goes to the lower PAR-2, and entries equal on both share a rank. Chip share measures area, not power. The leaderboard also plots the **Pareto fronts** (the first holds every entry that no other entry beats on both axes); they show the trade-off and do not set the rank.

| Question | Decision | Why |
|----|----|----|
| How is speed aggregated? | PAR-2, with a 2000 s penalty per unsolved instance | The SAT Competition's own measure, so results read against two decades of solver results |
| How is size measured? | Chip share: the mean of the LUT, FF, block RAM and DSP fractions | No single resource is the bottleneck for every architecture; the mean counts each kind the same |
| How are the axes combined? | PAR-2 × (1 + chip share) | Ranking by front alone let a small, weak solver pass a far stronger one that was a little larger |
| A design that does not fit? | Its instances count as unsolved | Fitting the chip is part of the task |
| A design that misses timing? | Accepted as overclocked and labeled; its board faults count against it | Static timing is a worst case, and finding the fastest clock that still answers correctly is hardware design; wrong answers already cost 2T or disqualification |
| Unknown or invalid SAT answer? | Penalized at twice the limit | An answer that cannot be checked is not a solve |
| Wrong UNSAT, public round? | Ranked below every clean entry and penalized | A wrong proof is worse than no answer, but the public round is for learning |
| Wrong UNSAT, final round? | Disqualified | The final ranking must be trustworthy |
| What is published? | Every result, instance by instance, including flagged and failed entries; the final round's when it closes | So rankings can be checked and nothing is hidden |

## 210 instances that push the chip's memory

The benchmark holds 210 instances from the main, crafted and random tracks of past SAT Competitions, taken from the Global Benchmark Database. Every instance has a known result (99 SAT, 111 UNSAT), and a structural check found none that is a renaming, reordering or polarity flip of another. They were chosen for one reason above all: to span what the ECP5-85F can and cannot hold.

### Memory tiers

Each instance is assigned a tier by how much memory a solver needs to run it. The two S tiers fit the fixed capacities of a SAT-Accel-style design scaled to one ECP5-85F (2,048 variables, 4,096 clauses, and 16K-word clause and literal stores); the two M tiers need a solver that uses the whole chip well. Tiers S and M leave room for learned clauses equal to 1.86 times the original formula, the median peak of live learned clauses measured for MiniSat on 40 SAT Competition instances. Tiers are **capacity classes**, not difficulty ranks: they say what fits, not what is hard.

| Tier | Rule |
|----|----|
| S | Fits those capacities, with 1.86× room for learned clauses |
| S-tight | Fits those capacities, without that room |
| M-low | Fits an idealized full-chip solver with 1.86× room; under about 20.7K literals |
| M-high | As M-low, with about 20.7K literals or more |

Each tier is split one third public, two thirds held-out.

### Difficulty: there is room above the CPU

To check that the benchmark is neither trivial nor hopeless, we ran two CPU solvers on it with a cap of 10 million conflicts per instance. Capped Kissat, a state-of-the-art solver, solves 135 of 210 (64%); capped MiniSat, a much simpler classic, solves 65 (31%). So a strong solver can make real progress, a simple one leaves plenty unsolved, and a large share defeats both within the cap.

### Sources and families

Most instances come from the main tracks of 2022–2026, with crafted instances from 2014 and 2016 and random instances from 2016–2018 for breadth. They span 56 problem families, and no family contributes more than 13 of the 210, so no single kind of problem decides the ranking.

## Kissat and MiniSat on the public set

The capped runs on the public 70 instances are CPU reference runs, not competition entries: [baseline data](../benchmark/v2/public/baseline.original.csv).

## A third public, two thirds held out

The benchmark is split into a public set of 70 instances, used by the beta and the alpha round, and a held-out set of 140 for the final ranking. Families are kept apart where possible: 47 of the 56 families appear in only one set, and the 9 that are shared are the proved minimum under the balance constraints. Doing well on the public set therefore still requires generalizing to families a solver has not seen.

The split also keeps the two sets alike. Their shares of each tier, category and source track differ by under 1.5 percentage points; the SAT/UNSAT ratio and capped Kissat's solve rate are the same in both; capped MiniSat's differs by under one point; and the distributions of instance size and modeled memory differ by under 4.3 points at any value. Because every instance comes from a public benchmark, the held-out set's clauses are shuffled before use.

| Measure      | Public alpha | Final |
|--------------|--------------|-------|
| Instances    | 70           | 140   |
| SAT          | 33           | 66    |
| UNSAT        | 37           | 74    |
| Families     | 29           | 36    |
| Tier S       | 6            | 13    |
| Tier S-tight | 24           | 47    |
| Tier M-low   | 23           | 45    |
| Tier M-high  | 17           | 35    |

## What the benchmark does not claim

- The source corpus is already public. Held-out membership can be recovered as the complement of the public set, and keeping families apart does not make the underlying data unseen. The held-out set limits tuning to seen data; it does not prevent it.
- Shuffling clauses is cosmetic: sorting them gives an easy order-independent fingerprint.
- A unique largest or smallest instance can only sit in one set; the single 56,810-literal maximum is necessarily one-sided.
- The baseline evidence is from the original clause order; no solver was run on the shuffled held-out encodings, and runtimes there may differ.
- Memory figures are idealized clause-store budgets, not measured RAM.

The downloadable files are in [`benchmark/`](../benchmark/). How these rules apply to entries is set out in the [rules](rules.md).
