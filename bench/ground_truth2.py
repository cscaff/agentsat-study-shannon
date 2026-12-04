"""Second pass: a second solver (GT_SOLVER, default maplechrono) on instances still UNKNOWN in ground_truth.csv; updates result,
adds cadical_result/cadical_conflicts/cadical_seconds columns. usage: ground_truth2.py LIMIT"""
import sys, os, csv, multiprocessing as mp
sys.path.insert(0, os.path.dirname(__file__))
import ground_truth as g
from pysat.solvers import Solver
import threading, time

def run(name, limit):
    nv, cls = g.parse(f'/srv/instances/{name}.cnf.xz')
    s = Solver(name=os.environ.get('GT_SOLVER', 'maplechrono'), bootstrap_with=cls, use_timer=True)
    t = threading.Timer(limit, s.interrupt); t.start()
    t0 = time.time(); r = s.solve_limited(expect_interrupt=True); dt = time.time() - t0; t.cancel()
    if r is True:
        m = set(s.get_model()); assert all(any(l in m for l in c) for c in cls)
    st = s.accum_stats(); s.delete()
    return name, {True: 'SAT', False: 'UNSAT', None: 'UNKNOWN'}[r], st.get('conflicts', ''), round(dt, 2)

def run2(a): return run(*a)

if __name__ == '__main__':
    limit = float(sys.argv[1]); p = os.path.join(os.path.dirname(__file__), 'ground_truth.csv')
    rows = list(csv.DictReader(open(p)))
    todo = [r['name'] for r in rows if r['result'] == 'UNKNOWN']
    res = {}
    def save():
      for r in rows:
        cr, cc, cs = res.get(r['name'], (r.get('cadical_result', ''), r.get('cadical_conflicts', ''), r.get('cadical_seconds', '')))
        r['cadical_result'], r['cadical_conflicts'], r['cadical_seconds'] = cr, cc, cs
        if r['result'] == 'UNKNOWN' and cr in ('SAT', 'UNSAT'): r['result'] = cr
      with open(p, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    with mp.Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 4) as pool:
        for x in pool.imap_unordered(run2, [(n, limit) for n in todo]):
            res[x[0]] = x[1:]; save(); print(*x, flush=True)
