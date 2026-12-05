"""Estimated alpha score vs clause-store size / max_vars / CDCL options, CDCL + SLS hybrid.
Inputs: bench/sweeps/store/<cfg>_S<words>.csv (run_all.py, --cap-cycles 1.25e10 = 200 s @62.5 MHz,
only the 28 instances any config/SLS ever solved; the rest count as 2T), bench/sls_only_300M.csv.
usage: python3 bench/store_table.py [clock_hz=62.5e6]"""
import csv, os, sys
R = os.path.dirname(os.path.abspath(__file__))
HZ = float(sys.argv[1]) if len(sys.argv) > 1 else 62.5e6
T, N = 200.0, 70
gt = {r['name']: r for r in csv.DictReader(open(f'{R}/ground_truth.csv'))}
def t_of(path):
    return {r['name']: float(r['est_cycles']) / HZ for r in csv.DictReader(open(path))
            if r['res'] in ('SAT', 'UNSAT')}
def sls_fit(n):  # sls.py defaults: vbits=9, nlbits=12, ncbits=11 (raw DIMACS counts, approx.)
    g = gt[n]; return int(g['vars']) <= 511 and int(g['lits']) <= 4096 and int(g['clauses']) <= 2047
SLS = {n: t for n, t in t_of(f'{R}/sls_only_300M.csv').items() if sls_fit(n)}
# BRAM: store = physical words/1024 DP16KD (1Kx18); per-var arrays at VAR_BITS (see NOTES)
PERVAR = {12: 34, 11: 20, 10: 12}
SLS_BRAM, BASE_LUT, BASE_FF = 16, 9426, 1812
SLS_LUT, SLS_FF = 1500, 800          # ASSUMPTION until hw synthesises sls.py
def score(par2, bram, lut, ff):
    share = 0.25 * (lut / 83640 + ff / 83640 + bram / 208); return share, par2 * (1 + share)
print(f"clock {HZ/1e6:g} MHz, T={T:g}s; columns: solved / PAR-2 / est. score")
print(f"{'cfg':5} {'store':>6} {'vbits':>5} {'BRAM':>4} | {'CDCL only':>18} | {'CDCL+SLS':>18}")
for S in (61440, 53248, 45056, 28672):
    phys = S + 4096
    for cfg in ('v1', 'M1', 'G1', 'M1G1'):
        p = f'{R}/sweeps/store/{cfg}_S{S}.csv'
        if not os.path.exists(p): continue
        C = t_of(p)
        for vb in (12, 11, 10):
            out = []
            for hyb in (0, 1):
                tot = 0.0; n = 0
                for name in gt:
                    if int(gt[name]['vars']) >= 1 << vb: tot += 2 * T; continue
                    t = min(C.get(name, 1e9), SLS.get(name, 1e9) if hyb else 1e9)
                    if t <= T: tot += t; n += 1
                    else: tot += 2 * T
                par2 = tot / N
                bram = phys // 1024 + PERVAR[vb] + (SLS_BRAM if hyb else 0)
                sh, sc = score(par2, bram, BASE_LUT + hyb * SLS_LUT, BASE_FF + hyb * SLS_FF)
                out.append(f"{n:2d} {par2:6.1f} {sc:6.1f} ({bram:3d})")
            print(f"{cfg:5} {phys//1024:4d}K  {vb:5d}      | {out[0]} | {out[1]}")
