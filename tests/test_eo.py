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
