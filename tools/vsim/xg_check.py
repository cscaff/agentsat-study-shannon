"""Verilator check of the XG pre-phase against tests/xgref.py (exact result + rows) and
minisat (every XG UNSAT must be a real UNSAT).

usage: python tools/vsim/xg_check.py [--seeds A:B] [--public]   (build first: build.sh)
Fuzz CNFs come from tests/xgfuzz.gen (ref's adversarial fuzzer). Vtop runs with conflict cap 1:
only the XG outcome matters here (CDCL counts are covered by compare.py).
"""
import argparse, glob, lzma, os, subprocess, sys, tempfile
D = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(D))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from xgref import xg
from xgfuzz import gen, sat_solve
IMG = "ghcr.io/manhattanreasoning/mrg-sandbox@sha256:63d944155353a114e736cc6f73c03c4a6bdce96e38a29a24d24398729aa51fcd"
RES = {"1": "disabled", "2": "continue", "3": "unsat", "4": "cap", "0": "notrun"}
ap = argparse.ArgumentParser()
ap.add_argument("--seeds", default="0:200")
ap.add_argument("--public", action="store_true")
a = ap.parse_args()


def read(p):
    n, cls, cur = 0, [], []
    for line in (lzma.open if p.endswith(".xz") else open)(p, "rt"):
        if line[:1] in "c%":
            continue
        if line.startswith("p"):
            n = int(line.split()[2])
            continue
        for t in line.split():
            x = int(t)
            if x == 0:
                cls.append(cur)
                cur = []
            else:
                cur.append(x)
    return n, cls


tmp = tempfile.mkdtemp(prefix="vxg")
cases = {}
s0, s1 = map(int, a.seeds.split(":"))
for s in range(s0, s1):
    n, cls, _ = gen(s)
    cases[f"fz{s}"] = (n, cls, True)
if a.public:
    for p in sorted(glob.glob("/srv/instances/*.cnf.xz")):
        n, cls = read(p)
        if n <= 2047:
            cases[os.path.basename(p).split(".")[0]] = (n, cls, False)
for name, (n, cls, _) in cases.items():
    with open(os.path.join(tmp, name + ".cnf"), "w") as f:
        f.write(f"p cnf {n} {len(cls)}\n" + "".join(" ".join(map(str, c)) + " 0\n" for c in cls))
with open(os.path.join(tmp, "run.sh"), "w") as f:
    f.write("".join(f"echo {nm} $(/w/obj/Vtop /c/{nm}.cnf 100000000000 1)\n" for nm in cases))
out = subprocess.run(["docker", "run", "--rm", "-v", f"{D}:/w", "-v", f"{tmp}:/c", IMG, "sh", "/c/run.sh"],
                     capture_output=True, text=True).stdout
bad = 0
from collections import Counter
cnt = Counter()
for line in out.splitlines():
    nm, *kv = line.split()
    h = dict(x.split("=") for x in kv if "=" in x)
    n, cls, fz = cases[nm]
    exp, rows = xg(n, cls)
    got = RES[h.get("xg_res", "0")]
    ok = True
    if exp == "empty":
        ok = h["res"] == "UNSAT"
    elif h["res"] == "REJECTED":
        ok = True
    elif h.get("sls") == "1" and got == "notrun":
        ok = exp != "unsat"          # SLS answered SAT while XG was still running
    else:
        ok = got == exp and (exp == "disabled" or int(h["xg_rows"]) == rows)
        if got == "unsat":
            ok = ok and h["res"] == "UNSAT" and h["info"] == "16" and (not fz or not sat_solve(n, cls))
    cnt[got] += 1
    if not ok:
        bad += 1
        print("MISMATCH", nm, "hw", h, "ref", exp, rows, flush=True)
    elif not fz:
        print(f"{nm:22s} {got:9s} rows={h.get('xg_rows')} xg_cyc={h.get('xg_cyc')}", flush=True)
print("cases", len(cases), dict(cnt), "mismatches:", bad)
sys.exit(1 if bad else 0)
