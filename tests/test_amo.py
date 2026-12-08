"""AMO pre-phase: golden soundness fuzz vs minisat; model/cdcl -k 1 == golden (fuzz + public);
CDCL counts unchanged when AMO doesn't answer."""
import os, subprocess, tempfile, glob, pytest
from amofuzz import gen, check
from amomodel import amo
from xgmodel import load_clauses, store_depth

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
CDCL = os.path.join(ROOT, 'model', 'cdcl')
STOP = {'': 0, 'disabled': 1, 'small': 2, 'cover': 3}
kv = lambda o: dict(x.split('=') for x in o.split() if '=' in x)


@pytest.mark.parametrize("block", range(6))
def test_fuzz_sound(block):
    for s in range(block * 100, block * 100 + 100):
        check(s)


def cmp_c(n, cls, path):
    st, un, empty = load_clauses(n, cls)
    if empty:
        return None
    D = store_depth(n, len(cls), sum(map(len, cls)))
    d = kv(subprocess.run([CDCL, '-k', '1', '-N', '4092', '-c', '50', '-S', str(D - 4096), path],
                          capture_output=True, text=True).stdout)
    if d['res'] == 'REJECTED':
        return None
    r = amo(n, st, un, D)
    got = (d['amo_en'] == '1', int(d['amo_q']), int(d['amo_cls']), int(d['amo_stop']),
           d['res'] == 'UNSAT' and d['info'] == '32')
    exp = (r.enabled, r.q, r.classes, STOP[r.stop], r.unsat)
    assert got == exp, (path, got, exp)
    return r


@pytest.mark.skipif(not os.path.exists(CDCL), reason="needs model/cdcl")
@pytest.mark.parametrize("block", range(4))
def test_fuzz_c_vs_golden(block):
    for s in range(block * 100, block * 100 + 100):
        n, cls, _ = gen(s)
        with tempfile.NamedTemporaryFile('w', suffix='.cnf') as f:
            f.write(f"p cnf {n} {len(cls)}\n" + ''.join(' '.join(map(str, c)) + ' 0\n' for c in cls))
            f.flush()
            cmp_c(n, cls, f.name)


@pytest.mark.skipif(not (os.path.exists(CDCL) and os.path.isdir('/srv/instances')), reason="needs instances")
def test_public():
    import sys
    sys.path.insert(0, os.path.join(ROOT, 'bench', 'xor'))
    from xgscan import read
    un = []
    for p in sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(p)
        r = cmp_c(n, cls, p)
        if r and r.unsat:
            un.append(os.path.basename(p).split('.')[0])
        D = store_depth(n, len(cls), sum(map(len, cls)))
        S = ['-S', str(D - 4096), '-G', '1', '-N', '2047', '-c', '2000', p]
        a = kv(subprocess.run([CDCL] + S, capture_output=True, text=True).stdout)
        b = kv(subprocess.run([CDCL, '-k', '1'] + S, capture_output=True, text=True).stdout)
        if not (b['res'] == 'UNSAT' and b['info'] == '32'):
            assert [a[k] for k in ('res', 'conflicts', 'decisions')] == [b[k] for k in ('res', 'conflicts', 'decisions')], p
    assert un == ['MRB0-023', 'MRB0-068', 'MRB0-074', 'MRB0-076', 'MRB1-7aaf3275cbe2']
