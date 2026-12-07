"""model/cdcl -J 1 (XG, hw contract) == tests/xgmodel.xg_contract on fuzz CNFs and the public set:
enabled, UNSAT, and (when not UNSAT) the number of rows; CDCL counts unchanged when XG doesn't answer."""
import os, subprocess, tempfile, glob, random, pytest
from xgfuzz import gen
from xgmodel import xg_contract, load_clauses, store_depth, xg_enabled

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
CDCL = os.path.join(ROOT, 'model', 'cdcl')


def kv(o):
    return dict(x.split('=') for x in o.split() if '=' in x)


def compare(n, cls, path, D):
    st, un, empty = load_clauses(n, cls)
    if empty:
        return None
    d = kv(subprocess.run([CDCL, '-J', '1', '-N', '4092', '-c', '200', '-S', str(D - 4096), path],
                          capture_output=True, text=True).stdout)
    if d['res'] == 'REJECTED':
        return None
    en, rows, unsat = xg_contract(n, st, un, D)
    got = (d['xg_en'] == '1', d['res'] == 'UNSAT' and d['info'] == '16')
    assert got == (en, unsat), (path, D, got, (en, unsat))
    if en and not unsat:
        assert int(d['xg_rows']) == rows, (path, D, d['xg_rows'], rows)
    return en, unsat


def write(n, cls, f):
    f.write(f"p cnf {n} {len(cls)}\n" + ''.join(' '.join(map(str, c)) + ' 0\n' for c in cls))
    f.flush()


def fuzz_D(n, cls, s):
    """header rule for half the seeds; otherwise a D near the enable threshold (both sides)."""
    r = random.Random(s)
    if r.random() < 0.5:
        return store_depth(n, len(cls), sum(map(len, cls)))
    st, un, _ = load_clauses(n, cls)
    top = sum(len(c) + 3 for c in st)
    lo = top + 1024 + 4096 + 8
    for D in range(lo, lo + 200000, 64):   # smallest D (step 64) that enables
        if xg_enabled(n, st, un, D):
            break
    return max(lo, D + r.choice([-64, -1, 0, 1, 64]))


@pytest.mark.skipif(not os.path.exists(CDCL), reason="needs model/cdcl")
@pytest.mark.parametrize("block", range(8))
def test_fuzz_c_vs_golden(block):
    for s in range(block * 50, block * 50 + 50):
        n, cls, _ = gen(s)
        with tempfile.NamedTemporaryFile('w', suffix='.cnf') as f:
            write(n, cls, f)
            compare(n, cls, f.name, fuzz_D(n, cls, s))


@pytest.mark.skipif(not (os.path.exists(CDCL) and os.path.isdir('/srv/instances')), reason="needs instances")
def test_public_c_vs_golden_and_cdcl_unchanged():
    import sys
    sys.path.insert(0, os.path.join(ROOT, 'bench', 'xor'))
    from xgscan import read
    nun = 0
    for p in sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(p)
        D = store_depth(n, len(cls), sum(map(len, cls)))
        r = compare(n, cls, p, D)
        nun += bool(r and r[1])
        S = ['-S', str(D - 4096), '-G', '1', '-N', '2047', '-c', '3000', p]
        a = kv(subprocess.run([CDCL] + S, capture_output=True, text=True).stdout)
        b = kv(subprocess.run([CDCL, '-J', '1'] + S, capture_output=True, text=True).stdout)
        if not (b['res'] == 'UNSAT' and b['info'] == '16'):
            assert [a[k] for k in ('res', 'conflicts', 'decisions', 'props')] == \
                   [b[k] for k in ('res', 'conflicts', 'decisions', 'props')], p
    assert nun == 7


@pytest.mark.skipif(not os.path.exists(CDCL), reason="needs model/cdcl")
@pytest.mark.parametrize("seed", range(6))
def test_enable_boundary(seed):
    """C and golden agree exactly at the enable threshold (D*-1 disabled, D* enabled)."""
    r = random.Random(seed)
    n = r.randint(20, 300)
    cls = [[r.choice([-1, 1]) * r.randint(1, n) for _ in range(r.randint(1, 8))] for _ in range(r.randint(300, 1500))]
    st, un, empty = load_clauses(n, cls)
    if empty:
        return
    top = sum(len(c) + 3 for c in st)
    lo = top + 1024 + 4096
    D = lo
    while not xg_enabled(n, st, un, D):
        D += 1
    assert D > lo, "threshold not above the load limit; enlarge the case"
    with tempfile.NamedTemporaryFile('w', suffix='.cnf') as f:
        write(n, cls, f)
        for d, want in ((D - 1, False), (D, True)):
            o = kv(subprocess.run([CDCL, '-J', '1', '-N', '4092', '-c', '10', '-S', str(d - 4096), f.name],
                                  capture_output=True, text=True).stdout)
            assert (o['xg_en'] == '1') == want, (seed, d, o)
