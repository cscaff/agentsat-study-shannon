import sys, collections, itertools; sys.path.insert(0,'tests'); sys.path.insert(0,'bench/xor')
from xgscan import read; from xgmodel import load_clauses
def setup(name):
    n, cls = read(f'/srv/instances/{name}.cnf.xz'); st, un, _ = load_clauses(n, cls)
    pos = [[l>>1 for l in c] for c in st if len(c) > 2 and not any(l&1 for l in c)]
    G = collections.defaultdict(set)
    for c in st:
        if len(c)==2 and c[0]&1 and c[1]&1: a,b=c[0]>>1,c[1]>>1; G[a].add(b); G[b].add(a)
    used=set(); Q=[]
    for p in pos:
        if not used.intersection(p): Q.append(p); used.update(p)
    return Q, G
def cover(order, G, best=False):
    classes=[]
    for v in order:
        cand=[cl for cl in classes if cl <= G[v]]
        if cand:
            (max(cand, key=len) if best else cand[0]).add(v)
        else: classes.append({v})
    return len(classes)
for name in ['MRB0-023','MRB0-169','MRB0-068','MRB0-074','MRB0-076','MRB1-7aaf3275cbe2','MRB0-040','MRB0-151']:
    Q, G = setup(name)
    seq = [v for q in Q for v in q]
    rr = [q[i] for i in range(max(map(len,Q))) for q in Q if i < len(q)]
    print(name, 'Q', len(Q), 'firstfit', cover(seq,G), 'roundrobin', cover(rr,G), 'rr-best', cover(rr,G,True), 'seq-best', cover(seq,G,True))
