"""Run our design on a real board over the register map (docs/register_map_v1.md).

    BR_INSTANCES="MRB0-062,MRB0-083" BR_LIMIT=200 mrg run tools/board_run.py --solve-cycle-counter
    # then ALWAYS: mrg reset

Env vars:
  BR_INSTANCES  comma list of names / globs under /srv/instances (default: all), or @file
  BR_LIMIT      per-instance limit in seconds of design-clock cycles (default 200)
  BR_OUT        optional CSV output path
  BR_REPEAT     solve each instance this many times (cycle-count reproducibility check)
The design is ../design.py; the clock comes from info.yaml (clock_hz).
Holds one board for the whole run; release with `mrg reset` afterwards.
"""
import csv, glob, lzma, os, re, sys, time
import manhattan_reasoning_gym as mrg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLOCK = int(re.search(r'clock_hz:\s*(\d+)', open(os.path.join(ROOT, 'info.yaml')).read()).group(1))

# byte addresses (word * 4)
CTRL, STATUS, RESULT, NVARS, NCLAUSES, NLITS, LOAD, MODEL = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C
MAGIC, VERSION, MAXV, MAXC, MAXL, INFO, WINDOW = 0x20, 0x24, 0x30, 0x34, 0x38, 0x3C, 0x400
CHUNK = 480

DESIGN = os.environ.get("BR_DESIGN", os.path.join(ROOT, "design.py"))
app = mrg.cloud.App("shannon_board_run", design=DESIGN,
                    sys_clk_freq=CLOCK, solve_cycle_counter=True)


def parse(path):
    nv, cls, cur = 0, [], []
    op = lzma.open if path.endswith('.xz') else open
    with op(path, 'rt') as f:
        for line in f:
            if line[:1] in 'c%' or not line.strip():
                continue
            if line[:1] == 'p':
                nv = int(line.split()[2]); continue
            for t in line.split():
                v = int(t)
                if v == 0: cls.append(cur); cur = []
                else: cur.append(v)
    return nv, cls


def ground_truth():
    p = os.path.join(ROOT, 'bench', 'ground_truth.csv')
    return {r['name']: r['result'] for r in csv.DictReader(open(p))} if os.path.exists(p) else {}


def wait_idle(timeout=1.0):
    t0 = time.time()
    while app.read(STATUS) & 7:
        if time.time() - t0 > timeout:
            return False
    return True


def solve(nv, cls, limit_s):
    app.write(CTRL, 2)                               # ABORT
    if not wait_idle():
        return 'ABORT_STUCK', 0, None, None
    nlits = sum(len(c) for c in cls)
    app.write(NVARS, nv); app.write(NCLAUSES, len(cls)); app.write(NLITS, nlits)
    words = []
    for c in cls:
        words += [x & 0xFFFFFFFF for x in c]; words.append(0)
    for i in range(0, len(words), CHUNK):
        app.write(LOAD, words[i:i + CHUNK], fixed_address=True)
    app.write(CTRL, 1)                               # START
    hz = app.design_clock_hz or CLOCK
    limit_cycles = int(limit_s * hz)
    t0 = time.time()
    while True:
        st = app.read(STATUS)
        if st & 0b110:
            break
        if app.solve_cycles() >= limit_cycles:
            app.write(CTRL, 2)
            return 'TIMEOUT', app.solve_cycles(), None, time.time() - t0
    cyc = app.solve_cycles()
    if st & 4:
        return 'REJECTED', cyc, app.read(INFO), None
    res = app.read(RESULT)
    if res == 1:
        model = []
        while len(model) < nv:
            n = min(256, nv - len(model))
            r = app.read(WINDOW, count=n)
            model += r if isinstance(r, list) else [r]
        model = [m - (1 << 32) if m & 0x80000000 else m for m in model]
        ok = all(abs(m) == i + 1 for i, m in enumerate(model))
        s = set(model)
        ok = ok and all(any(l in s for l in c) for c in cls)
        return ('SAT' if ok else 'BAD_MODEL'), cyc, app.read(INFO), None   # INFO 8: SLS answered
    if res == 2:
        return 'UNSAT', cyc, None, None
    if res == 0:
        return 'UNKNOWN', cyc, app.read(INFO), None
    return f'BAD_RESULT_{res}', cyc, None, None


@app.local_entrypoint()
def main():
    spec = os.environ.get('BR_INSTANCES', '*')
    if spec.startswith('@'):
        spec = ','.join(l.strip() for l in open(spec[1:]) if l.strip())
    files = []
    for s in spec.split(','):
        files += sorted(glob.glob(s if '/' in s else f'/srv/instances/{s}*.cnf*'))
    limit = float(os.environ.get('BR_LIMIT', '200'))
    repeat = int(os.environ.get('BR_REPEAT', '1'))
    gt = ground_truth()
    hz = app.design_clock_hz or CLOCK
    print(f"magic={app.read(MAGIC):#x} version={app.read(VERSION)} clock={hz} "
          f"counter={app.has_solve_cycle_counter} cap=({app.read(MAXV)},{app.read(MAXC)},{app.read(MAXL)})")
    maxv, maxc, maxl = app.read(MAXV), app.read(MAXC), app.read(MAXL)
    rows = []
    for f in files:
        name = os.path.basename(f).split('.')[0]
        nv, cls = parse(f)
        nl = sum(len(c) for c in cls)
        for _ in range(repeat):
            if nv > maxv or len(cls) > maxc or nl > maxl:
                r = ('SKIPPED', 0, None, None)
            else:
                r = solve(nv, cls, limit)
            res, cyc, info, _ = r
            g = gt.get(name, '?')
            flag = ''
            if res in ('SAT', 'UNSAT') and g in ('SAT', 'UNSAT') and res != g: flag = 'WRONG!'
            if res.startswith('BAD') or res == 'ABORT_STUCK': flag = 'ERROR!'
            row = [name, res, cyc, f'{cyc / hz:.3f}', info if info is not None else '', g, flag]
            rows.append(row)
            print('%-22s %-9s %14s %10s %6s %-8s %s' % tuple(row), flush=True)
    app.write(CTRL, 2)
    solved = [r for r in rows if r[1] in ('SAT', 'UNSAT') and not r[6]]
    par2 = (sum(float(r[3]) for r in solved) + 2 * limit * (len(rows) - len(solved))) / max(1, len(rows))
    print(f"solved {len(solved)}/{len(rows)}  wrong {sum(1 for r in rows if r[6])}  PAR-2 {par2:.1f}")
    out = os.environ.get('BR_OUT')
    if out:
        with open(out, 'w', newline='') as fo:
            w = csv.writer(fo); w.writerow(['name', 'result', 'cycles', 'seconds', 'info', 'gt', 'flag']); w.writerows(rows)
