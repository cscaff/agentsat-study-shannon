"""Exactly-one rows (tests/eomodel.py): soundness fuzz vs minisat; public: only MRB0-106."""
import os, glob, pytest
from eofuzz import check
from eomodel import eo_stage
from xgmodel import load_clauses, store_depth


@pytest.mark.parametrize("block", range(5))
def test_fuzz(block):
    for s in range(block * 200, block * 200 + 200):
        check(s)


@pytest.mark.skipif(not os.path.isdir('/srv/instances'), reason="needs instances")
def test_public():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'bench', 'xor'))
    from xgscan import read
    un = []
    for p in sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(p)
        st, u, _ = load_clauses(n, cls)
        if eo_stage(n, st, u, store_depth(n, len(cls), sum(map(len, cls))))[2]:
            un.append(os.path.basename(p).split('.')[0])
    assert un == ['MRB0-106']


import subprocess, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
CDCL = os.path.join(ROOT, 'model', 'cdcl')
kv = lambda o: dict(x.split('=') for x in o.split() if '=' in x)


def cmp_c(n, cls, path):
    st, un, empty = load_clauses(n, cls)
    if empty:
        return None
    D = store_depth(n, len(cls), sum(map(len, cls)))
    d = kv(subprocess.run([CDCL, '-E', '1', '-N', '4092', '-c', '50', '-S', str(D - 4096), path],
                          capture_output=True, text=True).stdout)
    if d['res'] == 'REJECTED':
        return None
    en, neo, unsat = eo_stage(n, st, un, D)
    assert (d['eo_en'] == '1', d['res'] == 'UNSAT' and d['info'] == '64') == (en, unsat), (path, d, en, unsat)
    if en and not unsat:
        assert int(d['eo_rows']) == neo
    return unsat


@pytest.mark.skipif(not os.path.exists(CDCL), reason="needs model/cdcl")
@pytest.mark.parametrize("block", range(4))
def test_fuzz_c_vs_golden(block):
    from eofuzz import gen
    for s in range(block * 100, block * 100 + 100):
        n, cls, _ = gen(s)
        with tempfile.NamedTemporaryFile('w', suffix='.cnf') as f:
            f.write(f"p cnf {n} {len(cls)}\n" + ''.join(' '.join(map(str, c)) + ' 0\n' for c in cls))
            f.flush()
            cmp_c(n, cls, f.name)


@pytest.mark.skipif(not (os.path.exists(CDCL) and os.path.isdir('/srv/instances')), reason="needs instances")
def test_public_c():
    import sys
    sys.path.insert(0, os.path.join(ROOT, 'bench', 'xor'))
    from xgscan import read
    un = []
    for p in sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(p)
        if cmp_c(n, cls, p):
            un.append(os.path.basename(p).split('.')[0])
        D = store_depth(n, len(cls), sum(map(len, cls)))
        S = ['-S', str(D - 4096), '-G', '1', '-N', '2047', '-c', '2000', p]
        a = kv(subprocess.run([CDCL] + S, capture_output=True, text=True).stdout)
        b = kv(subprocess.run([CDCL, '-E', '1'] + S, capture_output=True, text=True).stdout)
        if not (b['res'] == 'UNSAT' and b['info'] == '64'):
            assert [a[k] for k in ('res', 'conflicts', 'decisions')] == [b[k] for k in ('res', 'conflicts', 'decisions')], p
    assert un == ['MRB0-106']
