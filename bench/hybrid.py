"""Combine CDCL (-Y 1) and SLS-only (-X 1) run_all CSVs into hybrid estimates.
usage: hybrid.py cdcl.csv sls.csv [limit_s=200]"""
import csv, sys
lim = float(sys.argv[3]) if len(sys.argv) > 3 else 200.0
def load(p):
    return {r['name']: (float(r['est_s50']) if r['res'] in ('SAT', 'UNSAT') else float('inf'), r['res'])
            for r in csv.DictReader(open(p))}
C, S = load(sys.argv[1]), load(sys.argv[2])
for mode, k in (('concurrent', 1.0), ('time-sliced 1:1', 2.0)):
    tot = 0.0; n = 0; names = []
    for name in C:
        t = k * min(C[name][0], S.get(name, (float('inf'),))[0])
        if t <= lim: tot += t; n += 1; names.append(name)
        else: tot += 2 * lim
    print(f"{mode}: solved {n}/{len(C)} PAR-2 {tot/len(C):.1f}")
print("SLS-only solved:", sorted(n for n in S if S[n][0] <= lim))
print("CDCL solved:", sorted(n for n in C if C[n][0] <= lim))
