"""model/cdcl -J 1 (XG) == tests/xgmodel.py (result, rows, pivots, entries, probes, cycles, stop)
on fuzz CNFs (incl. caps) and the public instances; CDCL conflict counts unchanged by XG."""
import os, subprocess, tempfile, glob, pytest
from xgfuzz import gen, random_caps
from xgmodel import xg, load_clauses

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
CDCL = os.path.join(ROOT, 'model', 'cdcl')
STOP = {'': 0, 'table': 1, 'rows': 2, 'cycles': 3}
OPT = dict(tsize='-H', tfill='-e', maxprobe='-j', maxpiv='-E', cyc_cap='-D', use_units='-u')


def run_c(path, params, extra=()):
    a = [CDCL, '-J', '1', '-N', '4092', '-c', '200']
    for k, v in params.items():
        if v is not None:
            a += [OPT[k], str(int(v))]
    o = subprocess.run(a + list(extra) + [path], capture_output=True, text=True).stdout
    return dict(kv.split('=') for kv in o.split() if '=' in kv)


def compare(n, cls, params, path):
    st, un, empty = load_clauses(n, cls)
    if empty:
        return
    r = xg(n, st, un, **params)
    d = run_c(path, params)
    if d['res'] == 'REJECTED':          # over capacity: XG never runs (hw: same)
        return
    got = (d['res'] == 'UNSAT' and d['info'] == '16', int(d['xg_rows']), int(d['xg_piv']),
           int(d['xg_ent']), int(d['xg_probes']), int(d['xg_cyc']), int(d['xg_stop']))
    exp = (r.unsat, r.rows, r.pivots, r.entries, r.probes, r.cycles, STOP[r.stop])
    assert got == exp, (path, params, got, exp)


def write(n, cls, f):
    f.write(f"p cnf {n} {len(cls)}\n" + ''.join(' '.join(map(str, c)) + ' 0\n' for c in cls))
    f.flush()


@pytest.mark.skipif(not os.path.exists(CDCL), reason="needs model/cdcl")
@pytest.mark.parametrize("block", range(8))
def test_fuzz_c_vs_golden(block):
    for s in range(block * 50, block * 50 + 50):
        n, cls, _ = gen(s)
        with tempfile.NamedTemporaryFile('w', suffix='.cnf') as f:
            write(n, cls, f)
            compare(n, cls, {}, f.name)
            compare(n, cls, random_caps(s), f.name)


@pytest.mark.skipif(not (os.path.exists(CDCL) and os.path.isdir('/srv/instances')), reason="needs instances")
def test_public_c_vs_golden_and_cdcl_unchanged():
    import sys
    sys.path.insert(0, os.path.join(ROOT, 'bench', 'xor'))
    from xgscan import read
    for p in sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(p)
        compare(n, cls, {}, p)
        d0 = subprocess.run([CDCL, '-G', '1', '-N', '4092', '-c', '3000', p], capture_output=True, text=True).stdout
        d1 = subprocess.run([CDCL, '-J', '1', '-G', '1', '-N', '4092', '-c', '3000', p], capture_output=True, text=True).stdout
        g = lambda o: dict(kv.split('=') for kv in o.split() if '=' in kv)
        a, b = g(d0), g(d1)
        if b['res'] != 'UNSAT' or b['info'] != '16':
            assert (a['res'], a['conflicts'], a['decisions'], a['props']) == (b['res'], b['conflicts'], b['decisions'], b['props']), p
