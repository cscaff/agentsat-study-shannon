"""Ground truth for /srv/instances using pysat minisat22 (60 s limit each)."""
import lzma, sys, time, glob, os, csv, multiprocessing as mp, threading
from pysat.solvers import Solver

def parse(path):
    cls = []; nv = 0
    with lzma.open(path, 'rt') as f:
        cur = []
        for line in f:
            if line[:1] in 'cp%' or not line.strip():
                if line.startswith('p'): nv = int(line.split()[2])
                continue
            for t in line.split():
                v = int(t)
                if v == 0: cls.append(cur); cur = []
                else: cur.append(v)
    return nv, cls

def run(path, limit=60.0):
    name = os.path.basename(path).split('.')[0]
    nv, cls = parse(path)
    lits = sum(len(c) for c in cls); maxlen = max((len(c) for c in cls), default=0)
    s = Solver(name='minisat22', bootstrap_with=cls, use_timer=True)
    t = threading.Timer(limit, s.interrupt); t.start()
    t0 = time.time(); r = s.solve_limited(expect_interrupt=True); dt = time.time() - t0
    t.cancel()
    st = s.accum_stats()
    if r is True:
        m = set(s.get_model())
        assert all(any(l in m for l in c) for c in cls), name
    res = {True: 'SAT', False: 'UNSAT', None: 'UNKNOWN'}[r]
    s.delete()
    return [name, nv, len(cls), lits, maxlen, res, st['conflicts'], round(dt, 3)]

if __name__ == '__main__':
    files = sorted(glob.glob('/srv/instances/*.cnf.xz'))
    with mp.Pool(4) as p: rows = p.map(run, files, chunksize=1)
    with open(os.path.join(os.path.dirname(__file__), 'ground_truth.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['name','vars','clauses','lits','maxlen','result','minisat_conflicts','minisat_seconds'])
        w.writerows(rows)
