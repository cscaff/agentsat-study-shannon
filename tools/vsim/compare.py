"""Compare the Verilator model of solver.py with model/cdcl on CNF instances.

usage: python tools/vsim/compare.py [-c CONFLICT_CAP] files...   (build first: tools/vsim/build.sh)
Prints per instance: result, cycles, and whether conflicts/decisions/props match the C model.
"""
import argparse, lzma, os, subprocess, sys, tempfile
D = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(D))
IMG = "ghcr.io/manhattanreasoning/mrg-sandbox@sha256:63d944155353a114e736cc6f73c03c4a6bdce96e38a29a24d24398729aa51fcd"
ap = argparse.ArgumentParser()
ap.add_argument("-c", type=int, default=0)
ap.add_argument("--cmodel", default=os.path.join(ROOT, "model", "cdcl"))
ap.add_argument("files", nargs="+")
a = ap.parse_args()
tmp = tempfile.mkdtemp(prefix="vsim")
names = []
for f in a.files:
    n = os.path.basename(f).split(".")[0]
    op = lzma.open if f.endswith(".xz") else open
    with op(f, "rt") as i, open(os.path.join(tmp, n + ".cnf"), "w") as o:
        o.write(i.read())
    names.append(n)
cap = str(a.c) if a.c else "4294967295"
script = " ; ".join(f"echo {n} $(/w/obj/Vtop /c/{n}.cnf 100000000000 {cap})" for n in names)
out = subprocess.run(["docker", "run", "--rm", "-v", f"{D}:/w", "-v", f"{tmp}:/c", IMG, "sh", "-c", script],
                     capture_output=True, text=True).stdout
bad = 0
for line in out.splitlines():
    n, *kv = line.split()
    h = dict(x.split("=") for x in kv)
    copt = ["-S", "61440"] + (["-c", str(a.c)] if a.c else [])
    co = subprocess.run([a.cmodel] + copt + [os.path.join(tmp, n + ".cnf")], capture_output=True, text=True).stdout
    c = dict(x.split("=") for x in co.split() if "=" in x)
    same = all(h[k] == c[k] for k in ("conflicts", "decisions", "props"))
    hres = h["res"].replace("CAP", "UNKNOWN")
    same = same and hres == c["res"]
    bad += not same
    print(f"{n:22s} {h['res']:8s} cycles={h['cycles']:>12s} est={c.get('est_cycles','?'):>12s} model_ok={h['model_ok']} "
          + ("MATCH" if same else f"MISMATCH hw={h} c={c}"), flush=True)
print("mismatches:", bad)
sys.exit(1 if bad else 0)
