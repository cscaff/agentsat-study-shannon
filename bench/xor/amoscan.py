"""Pigeonhole counting pre-phase candidate (ALO/AMO cover), UNSAT-only.
Sound rule: if Q is a set of pairwise var-disjoint all-positive clauses (each needs >= 1 true var)
and vars(Q) is covered by m cliques of the negative-binary graph (each clique: at most 1 true var),
then |Q| > m => UNSAT. Greedy, order-based (cheap in HW):
  Q: scan long all-positive clauses in load order; group graph H: g~h iff some (-a v -b) with a in g,
     b in h; take g if adjacent (in H) to all already taken.
  cover: for vars of Q in order, put v into the first class whose members are ALL negbin-adjacent
     to v, else open a new class.
usage: python3 bench/xor/amoscan.py files..."""
import sys, os, collections, glob
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tests'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xgmodel import load_clauses
from xgscan import read


def amo_unsat(n, st):
    alo = [sorted(set(l >> 1 for l in c)) for c in st if len(c) > 2 and not any(l & 1 for l in c)]
    G = collections.defaultdict(set)
    for c in st:
        if len(c) == 2 and (c[0] & 1) and (c[1] & 1):
            a, b = c[0] >> 1, c[1] >> 1
            G[a].add(b); G[b].add(a)
    owner = {}
    for j, a in enumerate(alo):
        for v in a:
            owner.setdefault(v, []).append(j)
    H = collections.defaultdict(set)
    for a in G:
        for b in G[a]:
            for ga in owner.get(a, ()):
                for gb in owner.get(b, ()):
                    if ga != gb:
                        H[ga].add(gb)
    Q, used = [], set()
    for j, a in enumerate(alo):
        if all(j in H[q] for q in Q) and not used.intersection(a):
            Q.append(j); used.update(a)
    classes = []
    for q in Q:
        for v in alo[q]:
            for cl in classes:
                if all(w in G[v] for w in cl):
                    cl.append(v); break
            else:
                classes.append([v])
    return len(Q) > len(classes), len(Q), len(classes)


if __name__ == '__main__':
    for f in sys.argv[1:] or sorted(glob.glob('/srv/instances/*.cnf.xz')):
        n, cls = read(f)
        st, un, _ = load_clauses(n, cls)
        u, q, m = amo_unsat(n, st)
        if q > 1:
            print(f"{os.path.basename(f).split('.')[0]:18} Q={q:4} cover={m:4} {'UNSAT' if u else '-'}")
