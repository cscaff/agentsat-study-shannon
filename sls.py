"""probSAT local search engine (docs/sls.md), stand-alone, own memories.

Runs concurrently with the CDCL core; can only report SAT. Exact flip sequence of
sls_run() in model/cdcl.c (Python port: tests/slsmodel.py), except that breaks are
cached per variable (brk[v] = #clauses with exactly one true literal, that of v; each
clause keeps NT and crit = XOR of its true vars), which gives identical break values.

Interface: load stream (load_valid/load_data, before start), start, nvars, `stop`
(freeze; use when the other engine finished), found (SAT, verified), model port
(model_addr 0-based var -> model_val next cycle, valid while found).
If the instance does not fit, the engine stays idle forever (fit=0 after start).

Memories (default vbits=9, nlbits=12, ncbits=11): CLS 4Kx11, OCC 4Kx11, CST 2Kx12,
CI 2Kx17, UL 2Kx11, UP 2Kx11, VAR 512x12 {brk, a, mk}, OVAR 512x36, WBUF 64x14 (LUT).
Abort = ResetInserter outside; memories are re-initialised after every START.
"""
from amaranth import Array, EnableInserter, C, Cat, Elaboratable, Module, Mux, Signal, signed
from amaranth.lib.memory import Memory

SEED = 0x2545F491
WTAB = [65535, 15716, 6817, 3769, 2380, 1635, 1190, 904, 709, 571, 469, 392, 332, 285,
        248, 217]


def xs32(x):
    x = x ^ (x << 13)[:32]
    x = x ^ (x >> 17)
    return x ^ (x << 5)[:32]


class _P:
    pass


class SLS(Elaboratable):
    def __init__(self, vbits=9, nlbits=12, ncbits=11, maxlen=64, ext_mems=()):
        self.VB, self.NLB, self.NCB, self.MAXLEN = vbits, nlbits, ncbits, maxlen
        self.ext_mems = set(ext_mems)   # memories provided from outside (see mem())
        self.ports = {}                 # name -> (read, write, width, depth) for those
        LB, NL, NC = vbits + 1, 1 << nlbits, 1 << ncbits
        shapes = dict(cls=(LB + 1, NL), occ=(ncbits, NL), cst=(nlbits, NC), ci=(8 + vbits, NC),
                      ul=(ncbits, NC), up=(ncbits, NC))
        for name in self.ext_mems:
            width, depth = shapes[name]
            r, w = _P(), _P()
            r.addr = Signal(range(depth), name=f"{name}_ra")
            r.data = Signal(width, name=f"{name}_rd")
            w.addr = Signal(range(depth), name=f"{name}_wa")
            w.data = Signal(width, name=f"{name}_wd")
            w.en = Signal(name=f"{name}_we")
            self.ports[name] = (r, w, width, depth)
        self.start = Signal()
        self.stop = Signal()
        self.nvars = Signal(32)
        self.load_valid = Signal()
        self.load_data = Signal(signed(32))
        self.model_addr = Signal(32)
        self.found = Signal()
        self.model_val = Signal()
        self.fit = Signal()         # 1 while the engine is (or will be) searching
        self.bug = Signal()         # nu reached 0 but verification failed (never expected)
        self.flips = Signal(32)
        self.at_pick = Signal()
        self.flip_var = Signal(16)   # last flipped variable (debug)
        self.state_dbg = Signal(8)

    def elaborate(self, platform):
        m = Module()
        VB, NLB, NCB, MAXLEN = self.VB, self.NLB, self.NCB, self.MAXLEN
        LB = VB + 1
        self.mems = {}
        NL, NC, NV = 1 << NLB, 1 << NCB, 1 << VB
        OB = 8                      # occurrence count bits per literal (max 255)
        BB = OB + 1                 # brk bits
        NTB = 8

        def mem(name, width, depth):
            if name in self.ext_mems:
                # external memory (pairs at the top of the CDCL store, wired by Solver)
                r, w, wd, dp = self.ports[name]
                assert (wd, dp) == (width, depth)
                return r, w
            mm = Memory(shape=width, depth=depth, init=[])
            m.submodules[name] = mm
            self.mems[name] = mm
            return mm.read_port(), mm.write_port()

        cls_r, cls_w = mem("cls", LB + 1, NL)       # lit | END<<LB
        occ_r, occ_w = mem("occ", NCB, NL)
        cst_r, cst_w = mem("cst", NLB, NC)
        ci_r, ci_w = mem("ci", NTB + VB, NC)        # nt | crit<<NTB
        ul_r, ul_w = mem("ul", NCB, NC)
        up_r, up_w = mem("up", NCB, NC)
        var_r, var_w = mem("var", BB + 3, NV)       # brk | a<<BB | mkp<<BB+1 | mkn<<BB+2
        ovar_r, ovar_w = mem("ovar", NLB + 3 * OB, NV)  # base | npos | nneg | fc
        wb = Memory(shape=4 + LB, depth=MAXLEN, init=[])
        m.submodules.wbuf = wb
        wb_r, wb_w = wb.read_port(domain="comb"), wb.write_port()
        Wrom = Array([C(w, 16) for w in WTAB])

        def vfield(d):
            return d[:BB], d[BB], d[BB + 1], d[BB + 2]

        def ofield(d):
            return d[:NLB], d[NLB:NLB + OB], d[NLB + OB:NLB + 2 * OB], d[NLB + 2 * OB:]

        rng = Signal(32, init=SEED)
        nvars = Signal(VB)
        m.d.comb += nvars.eq(self.nvars[:VB])

        # ---------------- load (before START) ----------------
        lwp = Signal(NLB + 1)
        lclen = Signal(range(MAXLEN + 2))
        lncl = Signal(NCB + 1)
        last_lit = Signal(LB)
        nofit = Signal()
        empty = Signal()
        started = Signal()
        x = self.load_data
        neg = x < 0
        mag = Signal(32)
        m.d.comb += mag.eq(Mux(neg, -x, x))
        with m.If(self.load_valid & ~started):
            with m.If(x == 0):
                with m.If(lclen == 0):
                    m.d.sync += empty.eq(1)
                with m.Else():
                    m.d.comb += [cls_w.addr.eq(lwp - 1), cls_w.data.eq(Cat(last_lit, 1)),
                                 cls_w.en.eq(1)]
                    with m.If(lncl == NC):
                        m.d.sync += nofit.eq(1)
                    with m.Else():
                        m.d.sync += lncl.eq(lncl + 1)
                m.d.sync += lclen.eq(0)
            with m.Else():
                with m.If((mag > self.nvars) | (lwp == NL) | (lclen == MAXLEN)):
                    m.d.sync += nofit.eq(1)
                with m.Else():
                    lit = Cat(neg, mag[:VB])
                    m.d.comb += [cls_w.addr.eq(lwp), cls_w.data.eq(lit), cls_w.en.eq(1)]
                    m.d.sync += [lwp.eq(lwp + 1), lclen.eq(lclen + 1), last_lit.eq(lit)]

        # ---------------- working registers ----------------
        iv = Signal(VB + 1)
        rp = Signal(NLB + 1)
        wp2 = Signal(NLB + 1)
        cs = Signal(NLB + 1)
        k = Signal(NLB + 1)
        nc = Signal(NCB + 1)
        cidx = Signal(NCB + 1)
        taut = Signal()
        rlit = Signal(LB)
        rend = Signal()
        run = Signal(NLB + 1)
        sweep = Signal()
        nt = Signal(NTB)
        crit = Signal(VB)
        bvar = Signal(VB)
        nu = self.nu = Signal(NCB + 1)
        sat = Signal()
        rvar, rneg = rlit[1:], rlit[0]

        # multiplier (no DSP): acc = A * B (B < 2^24), MSB-first radix 16 from the highest
        # nonzero nibble of B: acc = (acc << 4) + A * nibble, one nibble per cycle.
        # result = acc >> 32; mdone is high the cycle after the last step.
        mA, mB = Signal(32), Signal(24)
        mk = Signal(3)
        mbusy, mdone = Signal(), Signal()
        acc = Signal(56)
        mres = acc[32:]
        mgo, mgoA, mgoB = Signal(), Signal(32), Signal(24)
        nib = mB.word_select(mk, 4)
        pp = Signal(36)
        m.d.comb += pp.eq(Mux(nib[0], mA, 0) + Mux(nib[1], mA << 1, 0)
                          + Mux(nib[2], mA << 2, 0) + Mux(nib[3], mA << 3, 0))
        m.d.sync += mdone.eq(0)
        with m.If(mbusy):
            m.d.sync += [acc.eq((acc << 4)[:56] + pp), mk.eq(mk - 1)]
            with m.If(mk == 0):
                m.d.sync += [mbusy.eq(0), mdone.eq(1)]
        with m.If(mgo):
            top = Signal(3)
            for q_ in range(6):
                with m.If(mgoB[4 * q_:4 * q_ + 4] != 0):
                    m.d.comb += top.eq(q_)
            m.d.sync += [mA.eq(mgoA), mB.eq(mgoB), mk.eq(top), mbusy.eq(1), acc.eq(0)]

        # clause-read pipeline (CH)
        ka = Signal(NLB + 1)
        issuing, bvalid, cvalid, cend = Signal(), Signal(), Signal(), Signal()
        clit = Signal(LB)
        nlen = Signal(range(MAXLEN + 1))
        wsum = Signal(24)
        # selection
        r = Signal(24)
        si = Signal(range(MAXLEN + 1))
        chosen = Signal(LB)
        # walk pipeline
        fv = Signal(VB)
        j = Signal(NLB + 1)
        jend, fstart, fend = Signal(NLB + 1), Signal(NLB + 1), Signal(NLB + 1)
        seg = Signal()          # 0: t segment (lit became true), 1: f segment
        v1, s1, v2, s2, v3 = Signal(), Signal(), Signal(), Signal(), Signal()
        d2 = Signal(NCB)
        ula1 = Signal(NCB)
        prev_rem = Signal()
        prev_p, prev_last = Signal(NCB), Signal(NCB)
        b3 = Signal(VB)
        dlt3 = Signal()         # 1: +1, 0: -1
        w3v, w3b, w3d = Signal(), Signal(VB), Signal(BB + 3)

        m.d.sync += [v1.eq(0), v2.eq(0), v3.eq(0), prev_rem.eq(0), w3v.eq(0)]

        with m.FSM() as fsm:
            with m.State("LOAD"):
                with m.If(self.start):
                    m.d.sync += [started.eq(1), rng.eq(SEED), iv.eq(0)]
                    bad = (nofit | empty | (lclen != 0) | (lwp == 0) | (self.nvars == 0)
                           | (self.nvars >= NV))
                    with m.If(bad):
                        m.next = "DEAD"
                    with m.Else():
                        m.d.sync += self.fit.eq(1)
                        m.next = "ZERO"
            with m.State("DEAD"):
                m.d.sync += self.fit.eq(0)
            with m.State("BUG"):
                m.d.sync += [self.fit.eq(0), self.bug.eq(1)]

            # ---- zero VAR/OVAR for vars 0..nvars ----
            with m.State("ZERO"):
                m.d.comb += [var_w.addr.eq(iv), var_w.data.eq(0), var_w.en.eq(1),
                             ovar_w.addr.eq(iv), ovar_w.data.eq(0), ovar_w.en.eq(1)]
                m.d.sync += iv.eq(iv + 1)
                with m.If(iv == nvars):
                    m.d.sync += [rp.eq(0), wp2.eq(0), cs.eq(0), nc.eq(0), taut.eq(0)]
                    m.next = "MARK0"

            # ---- dedupe / tautology removal, compaction in place ----
            with m.State("MARK0"):
                m.d.comb += cls_r.addr.eq(rp)
                m.next = "MARK1"
            with m.State("MARK1"):
                m.d.sync += [rlit.eq(cls_r.data[:LB]), rend.eq(cls_r.data[LB])]
                m.d.comb += var_r.addr.eq(cls_r.data[1:LB])
                m.next = "MARK2"
            with m.State("MARK2"):
                _, _, mkp, mkn = vfield(var_r.data)
                same = Mux(rneg, mkn, mkp)
                other = Mux(rneg, mkp, mkn)
                with m.If(other):
                    m.d.sync += taut.eq(1)
                with m.If(~same):
                    m.d.comb += [cls_w.addr.eq(wp2), cls_w.data.eq(rlit), cls_w.en.eq(1),
                                 var_w.addr.eq(rvar), var_w.en.eq(1),
                                 var_w.data.eq(var_r.data | Mux(rneg, 1 << (BB + 2),
                                                                1 << (BB + 1)))]
                    m.d.sync += wp2.eq(wp2 + 1)
                m.d.sync += rp.eq(rp + 1)
                with m.If(rend):
                    m.d.sync += k.eq(cs)
                    m.next = "CL0"
                with m.Else():
                    m.next = "MARK0"
            with m.State("CL0"):
                m.d.comb += cls_r.addr.eq(k)
                m.next = "CL1"
            with m.State("CL1"):
                m.d.sync += rlit.eq(cls_r.data[:LB])
                m.d.comb += [var_w.addr.eq(cls_r.data[1:LB]), var_w.data.eq(0), var_w.en.eq(1),
                             ovar_r.addr.eq(cls_r.data[1:LB])]
                m.next = "CL2"
            with m.State("CL2"):
                base, npos, nneg, fc = ofield(ovar_r.data)
                cnt = Mux(rneg, nneg, npos)
                with m.If(~taut):
                    with m.If(cnt == (1 << OB) - 1):
                        m.d.sync += nofit.eq(1)
                    m.d.comb += [ovar_w.addr.eq(rvar), ovar_w.en.eq(1),
                                 ovar_w.data.eq(Cat(base, Mux(rneg, npos, npos + 1)[:OB],
                                                    Mux(rneg, nneg + 1, nneg)[:OB], fc))]
                    with m.If(k + 1 == wp2):
                        m.d.comb += [cls_w.addr.eq(k), cls_w.data.eq(Cat(rlit, 1)),
                                     cls_w.en.eq(1)]
                m.d.sync += k.eq(k + 1)
                with m.If(k + 1 == wp2):
                    m.next = "CLEND"
                with m.Else():
                    m.next = "CL0"
            with m.State("CLEND"):
                with m.If(taut):
                    m.d.sync += wp2.eq(cs)
                with m.Else():
                    m.d.comb += [cst_w.addr.eq(nc), cst_w.data.eq(cs), cst_w.en.eq(1)]
                    m.d.sync += [nc.eq(nc + 1), cs.eq(wp2)]
                m.d.sync += [taut.eq(0), iv.eq(1), run.eq(0)]
                with m.If(nofit):
                    m.next = "DEAD"
                with m.Elif(rp == lwp):
                    m.next = "PFX0"
                with m.Else():
                    m.next = "MARK0"

            # ---- occurrence list bases ----
            with m.State("PFX0"):
                m.d.comb += ovar_r.addr.eq(iv)
                m.next = "PFX1"
            with m.State("PFX1"):
                base, npos, nneg, fc = ofield(ovar_r.data)
                m.d.comb += [ovar_w.addr.eq(iv), ovar_w.en.eq(1),
                             ovar_w.data.eq(Cat(run[:NLB], npos, nneg, C(0, OB)))]
                m.d.sync += [run.eq(run + npos + nneg), iv.eq(iv + 1)]
                with m.If(iv == nvars):
                    m.d.sync += [sweep.eq(0), k.eq(0), cidx.eq(0)]
                    m.next = "FILL0"
                with m.Else():
                    m.next = "PFX0"

            # ---- fill OCC: sweep 0 positive lits, sweep 1 negative (fc continues) ----
            def fill_next(endb):
                m.d.sync += [k.eq(k + 1), cidx.eq(cidx + endb)]
                with m.If(k + 1 == wp2):
                    m.d.sync += [k.eq(0), cidx.eq(0), sweep.eq(1), iv.eq(1)]
                    m.next = "FILL0"
                    with m.If(sweep):
                        m.next = "RINIT"
                with m.Else():
                    m.next = "FILL0"

            with m.State("FILL0"):
                m.d.comb += cls_r.addr.eq(k)
                m.next = "FILL1"
            with m.State("FILL1"):
                m.d.sync += [rlit.eq(cls_r.data[:LB]), rend.eq(cls_r.data[LB])]
                m.d.comb += ovar_r.addr.eq(cls_r.data[1:LB])
                with m.If(cls_r.data[0] == sweep):
                    m.next = "FILL2"
                with m.Else():
                    fill_next(cls_r.data[LB])
            with m.State("FILL2"):
                base, npos, nneg, fc = ofield(ovar_r.data)
                m.d.comb += [occ_w.addr.eq(base + fc), occ_w.data.eq(cidx), occ_w.en.eq(1),
                             ovar_w.addr.eq(rvar), ovar_w.en.eq(1),
                             ovar_w.data.eq(Cat(base, npos, nneg, (fc + 1)[:OB]))]
                fill_next(rend)

            # ---- random assignment, brk = 0 ----
            with m.State("RINIT"):
                rn = xs32(rng)
                m.d.sync += [rng.eq(rn), iv.eq(iv + 1)]
                m.d.comb += [var_w.addr.eq(iv), var_w.en.eq(1),
                             var_w.data.eq(Cat(C(0, BB), rn[0]))]
                with m.If(iv == nvars):
                    m.d.sync += [k.eq(0), cidx.eq(0), nt.eq(0), crit.eq(0), nu.eq(0)]
                    m.next = "CI0"

            # ---- NT/crit per clause, UL, brk ----
            with m.State("CI0"):
                m.d.comb += cls_r.addr.eq(k)
                m.next = "CI1"
            with m.State("CI1"):
                m.d.sync += [rlit.eq(cls_r.data[:LB]), rend.eq(cls_r.data[LB])]
                m.d.comb += var_r.addr.eq(cls_r.data[1:LB])
                m.next = "CI2"
            with m.State("CI2"):
                _, av, _, _ = vfield(var_r.data)
                tr = av != rneg
                nt2 = nt + tr
                crit2 = crit ^ Mux(tr, rvar, 0)
                m.d.sync += [nt.eq(nt2), crit.eq(crit2), k.eq(k + 1)]
                m.next = "CINX"
                with m.If(rend):
                    m.d.comb += [ci_w.addr.eq(cidx), ci_w.data.eq(Cat(nt2[:NTB], crit2)), ci_w.en.eq(1)]
                    m.d.sync += [nt.eq(0), crit.eq(0), cidx.eq(cidx + 1), bvar.eq(crit2)]
                    with m.If(nt2 == 0):
                        m.d.comb += [ul_w.addr.eq(nu), ul_w.data.eq(cidx), ul_w.en.eq(1),
                                     up_w.addr.eq(cidx), up_w.data.eq(nu), up_w.en.eq(1)]
                        m.d.sync += nu.eq(nu + 1)
                    with m.If(nt2 == 1):
                        m.next = "CIB0"
            with m.State("CIB0"):
                m.d.comb += var_r.addr.eq(bvar)
                m.next = "CIB1"
            with m.State("CIB1"):
                m.d.comb += [var_w.addr.eq(bvar), var_w.en.eq(1),
                             var_w.data.eq(Cat((var_r.data[:BB] + 1)[:BB], var_r.data[BB:]))]
                m.next = "CINX"
            with m.State("CINX"):
                with m.If(k == wp2):
                    m.next = "PICK0"
                    with m.If(nu == 0):
                        m.d.sync += [k.eq(0), sat.eq(0)]
                        m.next = "VER0"
                with m.Else():
                    m.next = "CI0"

            # ---- search ----
            with m.State("PICK0"):
                rn = xs32(rng)
                m.d.sync += rng.eq(rn)
                m.d.comb += [mgo.eq(1), mgoA.eq(rn), mgoB.eq(nu)]
                m.next = "PICK1"
            with m.State("PICK1"):
                with m.If(mdone):
                    m.d.comb += ul_r.addr.eq(mres)
                    m.next = "PICK2"
            with m.State("PICK2"):
                m.d.comb += cst_r.addr.eq(ul_r.data)
                m.next = "PICK3"
            with m.State("PICK3"):
                m.d.comb += cls_r.addr.eq(cst_r.data)
                m.d.sync += [ka.eq(cst_r.data + 1), issuing.eq(1), bvalid.eq(1),
                             cvalid.eq(0), nlen.eq(0), wsum.eq(0)]
                m.next = "CH"
            with m.State("CH"):
                # stage B: literal arrives -> read brk of its var
                bend = bvalid & cls_r.data[LB]
                iss = issuing & ~bend
                with m.If(iss):
                    m.d.comb += cls_r.addr.eq(ka)
                    m.d.sync += ka.eq(ka + 1)
                m.d.sync += [issuing.eq(iss), bvalid.eq(iss), cvalid.eq(bvalid),
                             clit.eq(cls_r.data[:LB]), cend.eq(bend)]
                m.d.comb += var_r.addr.eq(cls_r.data[1:LB])
                # stage C: brk -> weight
                brk = var_r.data[:BB]
                widx = Mux(brk > 15, 15, brk[:4])
                wsum2 = wsum + Wrom[widx]
                with m.If(cvalid):
                    m.d.comb += [wb_w.addr.eq(nlen), wb_w.data.eq(Cat(widx, clit)),
                                 wb_w.en.eq(1)]
                    m.d.sync += [nlen.eq(nlen + 1), wsum.eq(wsum2)]
                    with m.If(cend):
                        rn = xs32(rng)
                        m.d.sync += [rng.eq(rn), issuing.eq(0), bvalid.eq(0), cvalid.eq(0)]
                        m.d.comb += [mgo.eq(1), mgoA.eq(rn), mgoB.eq(wsum2)]
                        m.next = "SEL0"
            with m.State("SEL0"):
                with m.If(mdone):
                    m.d.sync += [r.eq(mres), si.eq(0)]
                    m.next = "SEL"
            with m.State("SEL"):
                m.d.comb += wb_r.addr.eq(si)
                wi = Wrom[wb_r.data[:4]]
                with m.If((si + 1 < nlen) & (r >= wi)):
                    m.d.sync += [r.eq(r - wi), si.eq(si + 1)]
                with m.Else():
                    m.d.sync += chosen.eq(wb_r.data[4:])
                    m.next = "FLIP0"
            with m.State("FLIP0"):
                m.d.comb += [ovar_r.addr.eq(chosen[1:]), var_r.addr.eq(chosen[1:])]
                m.next = "FLIP1"
            with m.State("FLIP1"):
                base, npos, nneg, fc = ofield(ovar_r.data)
                cneg = chosen[0]
                m.d.comb += [var_w.addr.eq(chosen[1:]), var_w.en.eq(1),
                             var_w.data.eq(Cat(var_r.data[:BB], ~cneg, var_r.data[BB + 1:]))]
                pend = base + npos
                nend = pend + nneg
                m.d.sync += [fv.eq(chosen[1:]), seg.eq(0), self.flips.eq(self.flips + 1),
                             j.eq(Mux(cneg, pend, base)), jend.eq(Mux(cneg, nend, pend)),
                             fstart.eq(Mux(cneg, base, pend)), fend.eq(Mux(cneg, pend, nend))]
                m.next = "WALK"
            with m.State("WALK"):
                # W0: issue OCC reads over the t segment, then the f segment
                w0 = j < jend
                with m.If(w0):
                    m.d.comb += occ_r.addr.eq(j)
                    m.d.sync += [j.eq(j + 1), v1.eq(1), s1.eq(seg)]
                with m.Elif(~seg):
                    m.d.sync += [seg.eq(1), j.eq(fstart), jend.eq(fend)]
                # W2: update clause d2 (CI data), UL/UP, brk op
                cnt, ccrit = ci_r.data[:NTB], ci_r.data[NTB:]
                rem = v2 & ~s2 & (cnt == 0)
                add = v2 & s2 & (cnt == 1)
                p = Mux(prev_rem & (d2 == prev_last), prev_p, up_r.data)
                lastd = Mux(prev_rem & (prev_p == ula1), prev_last, ul_r.data)
                nu_n = Signal(NCB + 1)
                m.d.comb += nu_n.eq(nu - rem + add)
                m.d.sync += nu.eq(nu_n)
                with m.If(v2):
                    m.d.comb += [ci_w.addr.eq(d2), ci_w.en.eq(1),
                                 ci_w.data.eq(Cat(Mux(s2, cnt - 1, cnt + 1)[:NTB], ccrit ^ fv))]
                with m.If(rem):
                    m.d.comb += [ul_w.addr.eq(p), ul_w.data.eq(lastd), ul_w.en.eq(1),
                                 up_w.addr.eq(lastd), up_w.data.eq(p), up_w.en.eq(1)]
                    m.d.sync += [prev_rem.eq(1), prev_p.eq(p), prev_last.eq(lastd)]
                with m.If(add):
                    m.d.comb += [ul_w.addr.eq(nu), ul_w.data.eq(d2), ul_w.en.eq(1),
                                 up_w.addr.eq(d2), up_w.data.eq(nu), up_w.en.eq(1)]
                # brk ops: t: nt0->(v,+1), nt1->(crit,-1); f: nt1->(v,-1), nt2->(crit^v,+1)
                bop = v2 & (cnt <= 2) & ~(~s2 & (cnt == 2)) & ~(s2 & (cnt == 0))
                btarget = Mux(s2, Mux(cnt == 1, fv, ccrit ^ fv), Mux(cnt == 0, fv, ccrit))
                with m.If(bop):
                    m.d.comb += var_r.addr.eq(btarget)
                    m.d.sync += [v3.eq(1), b3.eq(btarget),
                                 dlt3.eq(Mux(s2, cnt == 2, cnt == 0))]
                # W1: d -> CI, UP, UL reads
                d = occ_r.data
                m.d.comb += [ci_r.addr.eq(d), up_r.addr.eq(d), ul_r.addr.eq(nu_n - 1)]
                m.d.sync += [v2.eq(v1), s2.eq(s1), d2.eq(d), ula1.eq(nu_n - 1)]
                with m.If(~w0 & seg & ~v1 & ~v2):
                    with m.If(nu_n == 0):
                        m.d.sync += [k.eq(0), sat.eq(0)]
                        m.next = "VER0"
                    with m.Else():
                        m.next = "PICK0"

            # ---- verify the assignment against every clause ----
            with m.State("VER0"):
                m.d.comb += cls_r.addr.eq(k)
                m.next = "VER1"
            with m.State("VER1"):
                m.d.sync += [rlit.eq(cls_r.data[:LB]), rend.eq(cls_r.data[LB])]
                m.d.comb += var_r.addr.eq(cls_r.data[1:LB])
                m.next = "VER2"
            with m.State("VER2"):
                tr = var_r.data[BB] != rneg
                m.d.sync += [sat.eq(sat | tr), k.eq(k + 1)]
                m.next = "VER0"
                with m.If(rend):
                    m.d.sync += sat.eq(0)
                    with m.If(~(sat | tr)):
                        m.next = "BUG"
                    with m.Elif(k + 1 == wp2):
                        m.next = "FOUND"
            with m.State("FOUND"):
                m.d.comb += [self.found.eq(1),
                             var_r.addr.eq(self.model_addr[:VB] + 1)]

        # W3: brk read-modify-write (runs on into PICK0), forwarding from the previous write
        old = Mux(w3v & (w3b == b3), w3d, var_r.data)
        newd = Signal(BB + 3)
        m.d.comb += newd.eq(Cat(Mux(dlt3, old[:BB] + 1, old[:BB] - 1)[:BB], old[BB:]))
        with m.If(v3):
            m.d.comb += [var_w.addr.eq(b3), var_w.data.eq(newd), var_w.en.eq(1)]
            m.d.sync += [w3v.eq(1), w3b.eq(b3), w3d.eq(newd)]

        m.d.comb += [self.model_val.eq(var_r.data[BB]), self.state_dbg.eq(fsm.state), self.flip_var.eq(fv),
                     self.at_pick.eq(fsm.ongoing("PICK0"))]
        return EnableInserter({"sync": ~self.stop})(m)
