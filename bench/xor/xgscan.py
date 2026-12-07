"""Run the XG golden model (tests/xgmodel.py) on CNF files; one line per instance.
usage: python3 bench/xor/xgscan.py [key=value params] files..."""
import sys, os, lzma, glob
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tests'))
from xgmodel import xg, load_clauses
def read(p):
    toks = []; n = 0
    for line in (lzma.open if p.endswith('.xz') else open)(p, 'rt'):
        if line.startswith('p'): n = int(line.split()[2]); continue
        if not line.strip() or line[0] in 'c%': continue
        toks.extend(int(t) for t in line.split())
    cls, cur = [], []
    for v in toks:
        if v == 0: cls.append(cur); cur = []
        else: cur.append(v)
    return n, cls
if __name__ == '__main__':
    params = {}; files = []
    for a in sys.argv[1:]:
        if '=' in a: k, v = a.split('='); params[k] = None if v == 'None' else int(v)
        else: files.append(a)
    for f in files or sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(f)
        st, un, _ = load_clauses(n, cls)
        r = xg(n, st, un, **params)
        print(f"{os.path.basename(f).split('.')[0]:18} n={n:5} cls={len(st):5} {'UNSAT' if r.unsat else '-':5} "
              f"stop={r.stop or '-':6} rows={r.rows:4} piv={r.pivots:4} ent={r.entries:5} probes={r.probes:6} "
              f"cyc={r.cycles:8} rowwords={r.words:6}")
