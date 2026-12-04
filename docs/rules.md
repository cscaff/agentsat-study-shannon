> Exact copy of the rules the competition site serves at `/rules`. If it differs from the site, the site is authoritative.
>
> **Beta:** the per-instance limit is 200 s, and a team may enter again 3 hours after its last entry.

# AgentSAT Competition Rules, v1

**Status:** draft for review. This is version 1 of the rules. It goes with version 1 of the [register map](register_map_v1.md); the page, the template, the register map and the runner all use the same version number. Items marked **TBD** are not decided yet and are listed in section 12.

## 1. Overview

The Field Programmable Satisfiability Competition (AgentSAT) asks teams to design a SAT solver that runs entirely in the fabric of a Lattice ECP5-85F FPGA. An entry is a hardware design alone. It carries no host code. A competition runner, supplied by the organizers, parses each DIMACS instance, loads the clauses into the design through the competition-standard register map, starts the solve, and waits for the design to report SAT or UNSAT or for the time limit to pass. It then reads back any satisfying assignment and checks it against the original clauses.

Entries are ranked only on how they solve. Separately, teams may enter a judged Methods Award, which rewards how a design was built (section 9).

## 2. Teams and registration

- Participants register on the competition site, form a team, and link their repositories.
- Each participant belongs to one team. Teams are tracked by GitHub account.
- Eligibility beyond this: **TBD**.

## 3. Entries and submission

### 3.1 Entry contents

- An entry is a repository in the style of Tiny Tapeout. An `info.yaml` names the top module and lists the source files, and the organizers build every entry with the same fixed script. A template repository is provided.
- Entries are written in **Verilog or Amaranth**.
- Entries are **stand-alone solvers**. Software-hardware co-design is not allowed.
- Each entry includes a **method disclosure** (section 3.2). It may also include a methods paper (section 9).
- Entries may build on existing solvers if they cite the original work.

### 3.2 `info.yaml`

```yaml
yaml_version: 1
project:
  title: ...
  author: ...
  description: ...
  language: verilog | amaranth
  clock_hz: 100000000        # the design clock, in Hz
  include_dirs: [rtl/include]   # optional; relative paths
  disclosure:
    method: hand | ai-assisted | agent-generated
    models: [...]            # required unless method is "hand"
    harness: ...             # required if method is "agent-generated"
  methods_paper: docs/paper.pdf   # optional; enters the Methods Award
username:
  top_module: ...            # only needed when more than one module matches
  sourcefiles: [rtl/top.v, rtl/mem.v]
```

- `include_dirs` paths are relative to the repository root and may use only letters, digits, `_`, `.`, `/` and `-`.
- The build finds the top module as the one module whose ports match the register-map module contract exactly. `top_module` is needed only to choose between several that match.
- **Memory initialization files are not supported in v1.** An entry that reads a data file at build time (for example Verilog `$readmemh`) will fail to build. Initial values go in the source: `initial` blocks in Verilog, or `Memory(init=...)` in Amaranth.

### 3.3 Submission process

- A submission is a repository URL plus a commit SHA. Each submission gets a **receipt** with the SHA and a timestamp.
- A team registers its public repository once. Pushing a tag that starts with `submission-` submits the commit the tag points to, and the site enters it, subject to the limits below. A tag is read once; to submit again, push a new tag.
- **Waiting entries:** while a team's entry is waiting to be evaluated, a newer submission replaces its commit. The entry keeps its place in the queue and counts once against the limits. If several new tags are seen at once, the one with the highest number is kept.
- **Early check:** a waiting entry is validated and checked for fit when it arrives, and rejected then if it fails.
- A GitHub Action syncs the template repository with the site and runs a quick flight check that the interface is accepted.
- **Entries:** at most one per day per team. **Updates:** unlimited before the submission deadline.
- Submissions after the deadline are rejected; entries submitted before it are still evaluated. A tag counts from when the site sees it, which can be about a minute after it is pushed. The deadline is **TBD**.
- Before an entry is built, it is validated: `info.yaml` must match the schema, the source files must exist, and the method disclosure must be present. A malformed entry is rejected with a reason.

## 4. Technical requirements

### 4.1 Hardware

Entries run on Lattice ECP5-85F boards (LFE5UM5G-85F). Each board has a fixed LiteX SoC with a VexRiscv CPU, a LiteEth network stack and a Wishbone bus. The SoC uses 5,348 of 83,640 LUTs, 2,718 of 83,640 FFs, about 54 of 208 block RAMs (the firmware ROM included), 4 of 156 DSPs and 1 of 4 PLLs. An entry gets the rest:

| Resource | Chip total | Left to an entry |
|---|---|---|
| LUTs | 83,640 | 78,292 |
| FFs | 83,640 | 80,922 |
| Block RAMs | 208 | about 154 |
| DSPs | 156 | 152 |
| PLLs | 4 | 3 |

The entry is a Wishbone B4 peripheral with a 2 KB register window (512 32-bit words). The SoC control plane runs at a fixed 50 MHz. The entry runs in its own clock domain at the frequency it declares in `info.yaml`, generated by the SoC's PLL. Boards are single-tenant: one design runs on a board at a time.

### 4.2 Toolchain

Builds and the runner use one Docker image, frozen for the competition as `COMP_Image` and provided by the SDK. It contains Yosys 0.66 and nextpnr 0.10 (the oss-cad-suite release of 18 June 2026), LiteX and Amaranth. The image digest and the LiteX and Amaranth versions are **TBD** and will be pinned before launch. Builds run on AWS Fargate (x86-64, 4 vCPUs, 30 GB), up to seven at a time.

### 4.3 What a design must do

- Fit on the ECP5-85F alongside the SoC.
- Build with the frozen toolchain within **60 minutes** (this may change after the trial run).
- Choose its own clock. **One bitstream must solve every instance.**
- **Overclocking is allowed.** A design that misses timing at its declared clock is accepted and runs at that clock, labeled *overclocked* on the leaderboard and entry pages with the clock it ran at. It is scored like any other entry, so a wrong answer costs what it always does: an invalid answer or model scores 2T, and a wrong UNSAT is flagged in the public round and disqualifying in the final. Every board fault during an overclocked entry's run counts against the entry: the board is reset (re-flashed with the same build) and the instance counts as a time-out, never as a platform failure.
- Implement the competition register map v1 exactly (see `register_map_v1.md`), including **abort**: a smoke test starts a solve, aborts it, and checks that the board returns to idle and solves a further instance, with no rebuild, so the runner can move past unsolved instances.

### 4.4 Pre-flight check

The competition site runs a pre-flight check on a submission, in the evaluation image, and reports pass or fail for: build, timing (a miss is reported, and the entry goes ahead overclocked), fit alongside the SoC, register-map conformance, the abort smoke test, and correct answers.

- The register-map checks use small built-in CNFs, including one SAT and one UNSAT instance.
- An end-to-end check runs **one random SAT and one random UNSAT instance** from the public set.
- How often a team may run pre-flight is **TBD** (see section 12).

## 5. Running and measurement

- **Boards:** seven ECP5-85F boards. **One entry runs on one board**, and up to seven entries run at once. All seven boards are reserved for the final round.
- **Beta:** an entry runs on two boards at once, each with its own build of the same source, and up to two entries run at once. An entry may be submitted every 3 hours.
- **Build:** every run on hardware uses a bitstream built from the entry's submitted source with the frozen toolchain. The nextpnr seed is **TBD**. Each build records the design hash, commit SHA, toolchain digest and versions, the clock achieved by the PLL, the board ID and the runner version.
- **Time limit:** each instance has a limit of **T = 200 s** in the alpha round and **T = 1,000 s** in the final round (section 8). Time is measured by the SoC from the start of the solve to the moment the design reports SAT, UNSAT or rejection. It is cycles divided by the achieved design clock. Loading the clauses is not counted. If the cycle counter reads zero, the host's clock is never used in its place; it is treated as a board fault. A design that reaches the limit is aborted and the runner moves to the next instance.
- **Runs:** each entry gets one run.
- **Instances:** the held-out set is scrambled. The run order is **TBD**.
- **Capacity:** the runner skips an instance that exceeds the design's declared capacity. It counts as unsolved.
- **Board faults:** after any fault the runner reprograms the board and runs a known-good self-test of the SoC. If the self-test fails, the fault was the platform's, and the instance is rerun on a replacement board (at most three attempts). If it passes, the fault was the entry's (for example a hang, or abort not returning to idle), and the instance counts as a time-out. For an overclocked entry (section 4.3) every fault is the entry's, without a self-test.
- **Recorded per instance:** status, cycle count and time, and the design's resource use. Every result also records the design hash, toolchain versions, clock, board ID and runner version, so any result can be traced to the exact design and tools that produced it.
- **Access and limits:** a team may update its submission as often as it likes before the deadline, but only **one entry per team per UTC day** is evaluated (section 3.3). The 1,000 free credits are part of a participant's access to the platform itself: they come with the GitHub-linked platform account and cover that participant's own development builds there. The competition site does not meter or spend them. Through the site, entrants can run the pre-flight check and compete on the public set. They cannot run the held-out set before the final round.

## 6. Correctness

- **SAT:** the model is checked against the original clauses.
- **UNSAT:** every instance has a known result, and a UNSAT answer is accepted if the instance is UNSAT. No proofs are required.
- **Wrong UNSAT:** in the final round the entry is **disqualified**. In the alpha round the entry is ranked below all clean solvers, and the instance is penalized at 2T.
- **Unknown or invalid SAT:** an unknown result, or a SAT answer whose model is invalid, is penalized at 2T.
- **Give-ups and instances that do not fit:** these are unsolved, not wrong.

## 7. Scoring and ranking

Entries are scored on two axes, both lower-is-better.

**Latency.** PAR-2, as in the SAT Competition, averaged over the benchmark instances: the solve time for a solved instance, and 2T for any other, where T is the round's time limit (section 5).

**Resources.** `chip_share`, the mean of the fractions of the chip's resources the entry uses:

```
chip_share = 1/4 * ( LUTs/83,640 + FFs/83,640 + BRAMs/208 + DSPs/156 )
```

The counts come from the nextpnr utilization report for the entry alone, excluding the SoC.

**Ranking.** The goal is the fastest solver that uses the chip efficiently. Entries are ranked by one score, lower is better:

```
score = PAR-2 * (1 + chip_share)
```

Speed counts most; between solvers of similar speed, the smaller one wins. An equal score goes to the lower PAR-2; entries equal on both share a rank. The leaderboard also shows the Pareto fronts of PAR-2 against `chip_share` (the first front holds every entry that no other entry beats on both, the second those left after removing the first, and so on); they do not set the rank. There is **one overall ranking**. The final ranking uses the held-out instances only.

## 8. Rounds and timeline

- **Alpha round:** entries run on the public set (70 instances) with a live leaderboard. The per-instance time limit is T = 200 s. The alpha round gives no results beyond 200 s: testing a design on longer runs, up to the final's 1,000 s, is the team's responsibility.
- **Final round:** entries run on the held-out set (140 instances) with a per-instance limit of T = 1,000 s, and this round decides the ranking. The final results also report how many instances each entry solved within shorter limits, from the same run; these counts do not affect the ranking. The public and held-out sets keep families together and keep similar ratios of tiers, SAT/UNSAT and difficulty.
- **Dates:** registration opens, alpha round, submission deadline and results are all **TBD**.

## 9. Methods Award

- **Eligibility:** AI-built entries only. The paper must accompany a valid final entry.
- **Format:** an optional paper of at most 10 pages, excluding citations and appendix, on a novel approach to designing the solver with AI-generated or AI-assisted tooling.
- **Prize:** Best Methods Paper Award.
- **Judging:** by lab members. Each category below is scored 0 to 5.

| Category | What it scores |
|---|---|
| Result | The entry's final-round outcome, calculated by a published formula rather than by judges |
| Agent contribution | What the method adds over a stock agent, ideally shown by removing parts of it (an ablation) |
| Hardware insight | How real synthesis and board feedback were used and what they taught |
| Generality | Whether it applies beyond SAT or beyond this chip |
| Explanation | Why the method works, not only what it did |
| Reproducibility | Whether others can rerun it: prompts, seeds, logs, plus token, build and board-hour costs |

## 10. Prizes

First, second and third place awards for high scores, and the Best Methods Paper Award. Prize amounts and sponsors: **TBD**.

## 11. Release and disclosure

- Entries are released: participants make their repository public at submission.
- All results are published, including the per-instance table, the Pareto front plot and the resource report for each entry. The final round's results are published when the round closes; its instances stay held out until then.
- Bitstreams are released.
- Results are archived with a DOI.
- Every entry carries a method disclosure (section 3.2).

## 12. Open items

| Item | Section |
|---|---|
| Eligibility rules | 2 |
| Submission deadline, round dates, registration opening and results date | 3.3, 8 |
| `COMP_Image` digest, and LiteX and Amaranth pins | 4.2 |
| nextpnr seed for reproducible rebuilds | 5 |
| How resource numbers are made repeatable: the same design gives LUT counts 17% apart between runs, even with a fixed seed. Options: median of several builds, LUTs from synthesis, or neither (see `platform_requirements.md` section 6, item 8) | 7 |
| Run order of the held-out instances | 5 |
| How often a team may run pre-flight | 4.4 |
| Prize amounts and sponsors | 10 |
| Contact and organizers | n/a |

## 13. Changes

The rules are versioned. Changes after launch are published in a public changelog.
