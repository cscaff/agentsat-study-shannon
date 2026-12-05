"""tests/hwmodel.py == model/cdcl (counts) for the next-entry CDCL configuration:
EMA restarts (-G 1), STORE_WORDS 53248, MAX_VARS 2047. Pure model test (no HW sim).
Uses /srv/instances (skipped if absent) and the compiled model/cdcl."""
import lzma, os, subprocess
import pytest
from hwmodel import Model

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
CDCL = os.path.join(ROOT, 'model', 'cdcl')
INST = '/srv/instances'
CAP = 6000            # > 4096 so EMA restarts actually fire
CASES = ['MRB0-034', 'MRB0-047', 'MRB0-052', 'MRB0-058', 'MRB0-062', 'MRB0-066', 'MRB0-083',
         'MRB0-100', 'MRB0-196', 'MRB1-7c20b454847c', 'MRB0-171']
G1 = dict(ema=True, store_words=53248, max_vars=2047)


def read_cnf(path):
    n, cls, cur = 0, [], []
    for line in lzma.open(path, 'rt'):
        if line[:1] in 'cp%' or not line.strip():
            if line.startswith('p'):
                n = int(line.split()[2])
            continue
        for t in line.split():
            x = int(t)
            if x == 0:
                cls.append(cur); cur = []
            else:
                cur.append(x)
    return n, cls


@pytest.mark.skipif(not (os.path.exists(CDCL) and os.path.isdir(INST)), reason="needs model/cdcl and instances")
@pytest.mark.parametrize("name", CASES)
def test_g1_counts(name):
    path = f'{INST}/{name}.cnf.xz'
    n, cls = read_cnf(path)
    M = Model(n, cls, **G1)
    r = M.solve(max_conflicts=CAP)
    o = subprocess.run([CDCL, '-G', '1', '-S', '53248', '-N', '2047', '-c', str(CAP), path],
                       capture_output=True, text=True).stdout
    d = dict(kv.split('=') for kv in o.split() if '=' in kv)
    res = {'SAT': 1, 'UNSAT': 2, 'UNKNOWN': 0, 'REJECTED': -1}[d['res']]
    assert r == res
    if res >= 0:
        assert (M.conflicts, M.decisions, M.props, M.reduces, M.emergs) == \
            (int(d['conflicts']), int(d['decisions']), int(d['props']), int(d['reduces']),
             int(d['emerg']))
