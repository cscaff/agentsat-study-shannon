import sys
sys.path.insert(0, __import__('os').path.dirname(__file__))
from xorscan import read2, scan, gauss
from xorseq import verify
for p in sys.argv[1:]:
    cls = read2(p); nv = max(abs(l) for c in cls for l in c)
    x, _ = scan(cls)
    out = [f"verified={verify(cls, x)}"]
    for kmax in (3, 4, 5, 7):
        xs = [t for t in x if len(t[0]) <= kmax]
        out.append(f"k<={kmax}:{gauss(xs, nv)[0] if xs else '-'}")
    nonunit = [c for c in cls if len(c) > 1]
    print(p.split('/')[-1][:10], nv, len(cls), ' '.join(out))
