"""Write XG fuzz CNFs (tests/xgfuzz.gen, nvars<=60, clauses<=400) + expected.csv (hw contract).
usage: python3 bench/xor/mkfuzz.py OUTDIR N [start]"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tests'))
from xgfuzz import gen
from xgmodel import xg_contract, load_clauses, store_depth
out, N = sys.argv[1], int(sys.argv[2]); s = int(sys.argv[3]) if len(sys.argv) > 3 else 0
os.makedirs(out, exist_ok=True)
rows = ["name,nvars,nclauses,nlits,D,empty,enabled,rows,unsat"]; k = 0
while k < N:
    n, cls, _ = gen(s); s += 1
    if n > 60 or len(cls) > 400: continue
    st, un, empty = load_clauses(n, cls)
    nl = sum(map(len, cls)); D = store_depth(n, len(cls), nl)
    en, r, u = (False, 0, False) if empty else xg_contract(n, st, un, D)
    name = f"xgfz{s - 1}"
    with open(os.path.join(out, name + ".cnf"), "w") as f:
        f.write(f"p cnf {n} {len(cls)}\n" + "".join(" ".join(map(str, c)) + " 0\n" for c in cls))
    rows.append(f"{name},{n},{len(cls)},{nl},{D},{int(empty)},{int(en)},{r},{int(u)}"); k += 1
open(os.path.join(out, "expected.csv"), "w").write("\n".join(rows) + "\n")
print(f"wrote {N} cases to {out}; unsat {sum(r.endswith(',1') for r in rows[1:])}")
