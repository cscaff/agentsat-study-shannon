"""XG golden model (tests/xgmodel.py): soundness fuzz against minisat + reference; public UNSATs."""
import os, pytest
from xgfuzz import check, random_caps
from xgmodel import xg, load_clauses


@pytest.mark.parametrize("block", range(10))
def test_fuzz(block):
    for s in range(block * 100, block * 100 + 100):
        check(s)
        check(s, **random_caps(s))


@pytest.mark.skipif(not os.path.isdir('/srv/instances'), reason="needs instances")
def test_public_unsat_set():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'bench', 'xor'))
    from xgscan import read
    for name in ['MRB0-001', 'MRB0-017', 'MRB0-018', 'MRB0-084', 'MRB0-088', 'MRB0-089', 'MRB0-090']:
        n, cls = read(f'/srv/instances/{name}.cnf.xz')
        st, un, _ = load_clauses(n, cls)
        assert xg(n, st, un).unsat, name
