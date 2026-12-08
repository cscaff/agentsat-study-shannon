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
ap.add_argument("-m", type=int, default=100000000000, help="cycle cap")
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
script = " ; ".join(f"echo {n} $(/w/obj/Vtop /c/{n}.cnf {a.m} {cap})" for n in names)
out = subprocess.run(["docker", "run", "--rm", "-v", f"{D}:/w", "-v", f"{tmp}:/c", IMG, "sh", "-c", script],
                     capture_output=True, text=True).stdout
bad = 0
for line in out.splitlines():
    n, *kv = line.split()
    h = dict(x.split("=") for x in kv)
    if h.get("eo_res") == "3":
        # EO pre-phase proved UNSAT: must agree with tests/eomodel.eo_stage
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from eomodel import eo_stage
        from xgmodel import load_clauses, store_depth
        nv_, cls_, cur_ = 0, [], []
        for ln in open(os.path.join(tmp, n + ".cnf")):
            if ln.startswith("p"):
                nv_ = int(ln.split()[2])
            elif ln[:1] not in "c%":
                for t_ in ln.split():
                    x_ = int(t_)
                    if x_ == 0:
                        cls_.append(cur_); cur_ = []
                    else:
                        cur_.append(x_)
        st_, un_, _ = load_clauses(nv_, cls_)
        r_ = eo_stage(nv_, st_, un_, store_depth(nv_, len(cls_), sum(map(len, cls_))))
        same = h["res"] == "UNSAT" and h["info"] == "64" and r_[2]
        bad += not same
        print(f"{n:22s} EO-UNSAT cycles={h['cycles']:>12s} eo_rows={r_[1]} "
              + ("MATCH" if same else f"MISMATCH hw={h}"), flush=True)
        continue
    if h.get("amo_res") == "3":
        # AMO pre-phase proved UNSAT: must agree with tests/amomodel.py
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from amomodel import amo
        from xgmodel import load_clauses, store_depth
        nv_, cls_, cur_ = 0, [], []
        for ln in open(os.path.join(tmp, n + ".cnf")):
            if ln.startswith("p"):
                nv_ = int(ln.split()[2])
            elif ln[:1] not in "c%":
                for t_ in ln.split():
                    x_ = int(t_)
                    if x_ == 0:
                        cls_.append(cur_); cur_ = []
                    else:
                        cur_.append(x_)
        st_, un_, _ = load_clauses(nv_, cls_)
        r_ = amo(nv_, st_, un_, store_depth(nv_, len(cls_), sum(map(len, cls_))))
        same = h["res"] == "UNSAT" and h["info"] == "32" and r_.unsat
        bad += not same
        print(f"{n:22s} AMO-UNSAT cycles={h['cycles']:>12s} q={r_.q} classes={r_.classes} "
              + ("MATCH" if same else f"MISMATCH hw={h}"), flush=True)
        continue
    if h.get("xg_res") == "3":
        # XG pre-phase proved UNSAT: must agree with tests/xgref.py (CDCL never ran)
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from xgref import xg
        nv_, cls_, cur_ = 0, [], []
        for ln in open(os.path.join(tmp, n + ".cnf")):
            if ln.startswith("p"):
                nv_ = int(ln.split()[2])
            elif ln[:1] not in "c%":
                for t_ in ln.split():
                    x_ = int(t_)
                    if x_ == 0:
                        cls_.append(cur_); cur_ = []
                    else:
                        cur_.append(x_)
        exp = xg(nv_, cls_)
        same = h["res"] == "UNSAT" and exp == ("unsat", int(h["xg_rows"]))
        bad += not same
        print(f"{n:22s} XG-UNSAT cycles={h['cycles']:>12s} rows={h['xg_rows']} "
              + ("MATCH" if same else f"MISMATCH hw={h} ref={exp}"), flush=True)
        continue
    if h.get("sls") == "1":
        # SLS answered: same flip count as the C model's SLS alone (-X 1), valid model
        fl = int(h["flips"])
        co = subprocess.run([a.cmodel, "-X", "1", "-W", "16384", "-F", str(fl + 1000), os.path.join(tmp, n + ".cnf")],
                            capture_output=True, text=True).stdout
        c = dict(x.split("=") for x in co.split() if "=" in x)
        same = c.get("res") == "SAT" and c.get("sls_flips") == str(fl) and h["model_ok"] == "1" and h["res"] == "SAT"
        bad += not same
        print(f"{n:22s} SLS-SAT  cycles={h['cycles']:>12s} flips={fl} conflicts_so_far={h['conflicts']} model_ok={h['model_ok']} "
              + ("MATCH" if same else f"MISMATCH hw={h} c={c}"), flush=True)
        continue
    # SLS-in-store mode (header fits the SLS): CDCL runs with STORE_WORDS 36864
    nv = ncl = nlit = 0
    for ln in open(os.path.join(tmp, n + ".cnf")):
        if ln.startswith("p"):
            nv = int(ln.split()[2])
        elif ln[:1] not in "c%":
            xs = ln.split()
            ncl += xs.count("0")
            nlit += sum(1 for x in xs if x != "0")
    alt = 0 < nv < 512 and ncl <= 2048 and nlit <= 4096
    copt = ["-S", "36864" if alt else "53248", "-N", "2047", "-G", "1"] + (["-c", str(a.c)] if a.c else [])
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
