"""Run model/cdcl on all instances in parallel; compare with bench/ground_truth.csv.
usage: run_all.py [--cap-cycles N] [--jobs 4] [--out file.csv] -- extra cdcl args"""
import sys, os, glob, csv, subprocess, argparse
from concurrent.futures import ThreadPoolExecutor
ap = argparse.ArgumentParser(); ap.add_argument('--cap-cycles', type=float, default=1e10)
ap.add_argument('--jobs', type=int, default=4); ap.add_argument('--out', default=None)
ap.add_argument('--timeout', type=float, default=900); ap.add_argument('--only', default='')
ap.add_argument('extra', nargs='*')
a = ap.parse_args()
root = os.path.dirname(os.path.abspath(__file__))
gt = {}
gtp = os.path.join(root, '..', 'bench', 'ground_truth.csv')
if os.path.exists(gtp):
    for r in csv.DictReader(open(gtp)): gt[r['name']] = r['result']
files = sorted(glob.glob('/srv/instances/*.cnf.xz'))
if a.only: files = [f for f in files if any(o in f for o in a.only.split(','))]
def run(f):
    name = os.path.basename(f).split('.')[0]
    try:
        o = subprocess.run([os.path.join(root, 'cdcl'), '-C', str(int(a.cap_cycles))] + a.extra + [f],
                           capture_output=True, text=True, timeout=a.timeout).stdout
    except subprocess.TimeoutExpired:
        o = 'res=TIMEOUT'
    d = dict(kv.split('=') for kv in o.split() if '=' in kv); d['name'] = name
    d['model_error'] = 'MODEL_ERROR' in o
    return d
with ThreadPoolExecutor(a.jobs) as ex: rows = list(ex.map(run, files))
solved = 0; bad = 0; tot_s = 0.0
for d in rows:
    r = d.get('res'); g = gt.get(d['name'], '?')
    ok = r in ('SAT', 'UNSAT')
    if ok: solved += 1; tot_s += float(d['est_s50'])
    if d['model_error'] or (ok and g in ('SAT', 'UNSAT') and r != g): bad += 1; print('WRONG', d['name'], r, g)
par2 = (tot_s + (len(rows) - solved) * 400) / len(rows)
print(f"solved {solved}/{len(rows)} wrong {bad} est_par2_50MHz {par2:.1f}")
if a.out:
    keys = ['name', 'res', 'info', 'conflicts', 'decisions', 'props', 'visits', 'est_cycles', 'est_s50']
    with open(a.out, 'w', newline='') as fo:
        w = csv.writer(fo); w.writerow(keys + ['gt'])
        for d in rows: w.writerow([d.get(k, '') for k in keys] + [gt.get(d['name'], '?')])
