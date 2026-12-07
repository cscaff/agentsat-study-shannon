"""Compare the Verilator model (Vtop) XG pre-phase with the golden model tests/xgmodel.py.

usage: python tools/vsim/compare_xg.py [--seeds A:B] [--public]
Builds fuzz CNFs (tests/xgfuzz.gen) and/or uses /srv/instances, runs Vtop with conflict cap 1
(only the XG outcome matters), and checks per instance:
  - XG UNSAT (res=UNSAT, info=16) iff the golden model says UNSAT; every XG UNSAT on a fuzz CNF is
    also confirmed by minisat (fatal if not);
  - hw contract (tests/xgmodel.xg_contract): xg_en and, when not UNSAT, xg_rows (if Vtop prints
    them) equal the golden values; xg_cap=1 (cycle cap hit) is reported, not a mismatch.
"""
import argparse, os, subprocess, sys, tempfile, glob, lzma
D = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(D))
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, os.path.join(ROOT, "bench", "xor"))
from xgmodel import xg_contract, load_clauses, store_depth
from xgfuzz import gen, sat_solve
from xgscan import read
IMG = "ghcr.io/manhattanreasoning/mrg-sandbox@sha256:63d944155353a114e736cc6f73c03c4a6bdce96e38a29a24d24398729aa51fcd"
ap = argparse.ArgumentParser()
ap.add_argument("--seeds", default="0:200")
ap.add_argument("--public", action="store_true")
a = ap.parse_args()
tmp = tempfile.mkdtemp(prefix="vxg")
cases = {}
s0, s1 = map(int, a.seeds.split(":"))
for s in range(s0, s1):
    n, cls, _ = gen(s)
    if n <= 60 and len(cls) <= 400:
        cases[f"fz{s}"] = (n, cls, True)
if a.public:
    for p in sorted(glob.glob("/srv/instances/*.cnf.xz")):
        n, cls = read(p)
        cases[os.path.basename(p).split(".")[0]] = (n, cls, False)
for name, (n, cls, _) in cases.items():
    with open(os.path.join(tmp, name + ".cnf"), "w") as f:
        f.write(f"p cnf {n} {len(cls)}\n" + "".join(" ".join(map(str, c)) + " 0\n" for c in cls))
script = " ; ".join(f"echo {nm} $(/w/obj/Vtop /c/{nm}.cnf 100000000000 1)" for nm in cases)
out = subprocess.run(["docker", "run", "--rm", "-v", f"{D}:/w", "-v", f"{tmp}:/c", IMG, "sh", "-c", script],
                     capture_output=True, text=True).stdout
bad = fatal = nun = 0
for line in out.splitlines():
    nm, *kv = line.split()
    h = dict(x.split("=") for x in kv if "=" in x)
    n, cls, fuzz = cases[nm]
    if h.get("res") == "REJECTED":
        continue
    st, un, empty = load_clauses(n, cls)
    if empty:
        continue
    en, rows, unsat = xg_contract(n, st, un, store_depth(n, len(cls), sum(map(len, cls))))
    hw_unsat = h.get("res") == "UNSAT" and h.get("info") == "16"
    diff = {}
    if "xg_en" in h and int(h["xg_en"]) != en:
        diff["xg_en"] = (h["xg_en"], int(en))
    if "xg_rows" in h and en and not unsat and int(h["xg_rows"]) != rows:
        diff["xg_rows"] = (h["xg_rows"], rows)
    if h.get("xg_cap") == "1":
        print(f"CAP {nm}: hw hit the XG cycle cap (golden unsat={unsat})", flush=True)
        unsat = False
    if hw_unsat:
        nun += 1
        if fuzz and sat_solve(n, cls):
            fatal += 1
            print(f"FATAL {nm}: hw XG UNSAT on a SAT formula", flush=True)
    if hw_unsat != unsat or diff:
        bad += 1
        print(f"MISMATCH {nm}: hw_unsat={hw_unsat} golden={unsat} diff={diff}", flush=True)
print(f"cases {len(cases)}  hw XG UNSAT {nun}  mismatches {bad}  FATAL {fatal}")
sys.exit(1 if bad or fatal else 0)
