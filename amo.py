"""AMO pre-phase: pigeonhole counting over the clause store (docs/amo.md). UNSAT-only.

Exact RTL of tests/amomodel.py (enabled, |Q|, classes, unsat), incl. polarity normalisation
(FL scratch region after CLS: nvars+1 words). Runs after load (and after XG),
reads the post-load store layout and uses the free store words [top, ut] as scratch, which it
re-initialises itself. Never reads and writes in the same cycle.

Ports: start (pulse), nvars, top, ut (last free word, inclusive);
       rd_addr -> rd_data (store word, one cycle later); wr_addr/wr_data/wr_en;
       done (held until the next start), unsat, en, q, ncls, cap (debug).
"""
from amaranth import Cat, C, Elaboratable, Module, Mux, Signal

QMAX = 64


class AMO(Elaboratable):
    def __init__(self, vb=11, cap=1 << 27):
        self.VB, self.cap = vb, cap
        self.start = Signal()
        self.nvars = Signal(vb + 1)
        self.top = Signal(18)
        self.ut = Signal(18)
        self.rd_addr = Signal(18)
        self.rd_data = Signal(18)
        self.wr_addr = Signal(18)
        self.wr_data = Signal(18)
        self.wr_en = Signal()
        self.done = Signal()
        self.unsat = Signal()
        self.en = Signal()
        self.q = Signal(range(QMAX + 1))
        self.ncls = Signal(range(QMAX + 1))
        self.capped = Signal()
        self.attempts = Signal(4)

    def elaborate(self, platform):
        m = Module()
        VB = self.VB
        LB = VB + 1
        nv = Signal(VB + 1)
        top = Signal(18)
        ut = Signal(18)
        Wn = Signal(8)
        sh = Signal(3)
        A0, G0, QA0, K0, FL0, SZ0, END = (Signal(19, name=n_) for n_ in ("A0", "G0", "QA0", "K0", "FL0", "SZ0", "END"))
        p = Signal(18)
        c = Signal(18)
        L = Signal(12)
        k = Signal(12)
        x = Signal(VB)
        y = Signal(VB)
        v = Signal(VB)
        w = Signal(8)
        ra = Signal(18)
        bits = Signal(16)
        mw = Signal(16)
        xneg = Signal()
        yneg = Signal()
        cneg = Signal()
        hit = Signal(QMAX)
        nq = self.q
        ncl = self.ncls
        j = Signal(range(QMAX + 1))
        qi = Signal(range(QMAX + 1))
        cyc = Signal(28)
        lmax = Signal(12)
        t = Signal(4)
        off = Signal(12)
        r = Signal(13)
        best = Signal(range(QMAX + 1))
        bestsz = Signal(12)
        hasbest = Signal()
        run = Signal()

        rd = self.rd_data
        rlit = rd[:LB]
        rneg = rd[0]
        rvar = rd[1:LB]

        def pos(kk):
            return Mux(kk == 0, c + 2, Mux(kk == 1, c + 4, c + 3 + kk))

        def read(a):
            m.d.comb += self.rd_addr.eq(a)

        def write(a, d):
            m.d.comb += [self.wr_addr.eq(a), self.wr_data.eq(d), self.wr_en.eq(1)]

        def bit(n):
            return (C(1, 16) << n[:4])[:16]

        # lowest set bit of `bits`
        low = Signal(4)
        for i_ in reversed(range(16)):
            with m.If(bits[i_]):
                m.d.comb += low.eq(i_)
        qmask = Signal(QMAX)
        m.d.comb += qmask.eq(Cat(*[nq > i_ for i_ in range(QMAX)]))
        Wn_c = Signal(8)
        m.d.comb += Wn_c.eq((nv + 16) >> 4)
        sh_c = Signal(3)
        for s_ in reversed(range(8)):
            with m.If(Wn_c <= (1 << s_)):
                m.d.comb += sh_c.eq(s_)

        with m.If(run):
            m.d.sync += cyc.eq(cyc + 1)

        with m.FSM(init="IDLE"):
            def go(state):
                with m.If(cyc >= self.cap):
                    m.d.sync += [self.capped.eq(1), run.eq(0)]
                    m.next = "DONE"
                with m.Else():
                    m.next = state

            with m.State("IDLE"):
                with m.If(self.start):
                    m.d.sync += [nv.eq(self.nvars), top.eq(self.top), ut.eq(self.ut)]
                    m.next = "CFG0"
            with m.State("DONE"):
                m.d.comb += self.done.eq(1)
                with m.If(self.start):
                    m.d.sync += [nv.eq(self.nvars), top.eq(self.top), ut.eq(self.ut)]
                    m.next = "CFG0"
            with m.State("CFG0"):
                m.d.sync += [Wn.eq(Wn_c), sh.eq(sh_c), A0.eq(top), cyc.eq(0), run.eq(1),
                             self.unsat.eq(0), self.en.eq(0), self.capped.eq(0),
                             nq.eq(0), ncl.eq(0), hit.eq(0), lmax.eq(0)]
                m.next = "CFG1"
            with m.State("CFG1"):
                m.d.sync += G0.eq(A0 + ((nv + 1) << sh))
                m.next = "CFG2"
            with m.State("CFG2"):
                m.d.sync += QA0.eq(G0 + nv + 1)
                m.next = "CFG3"
            with m.State("CFG3"):
                m.d.sync += K0.eq(QA0 + QMAX)
                m.next = "CFG4"
            with m.State("CFG4"):
                m.d.sync += FL0.eq(K0 + (C(QMAX, 8) << sh))
                m.next = "CFG4B"
            with m.State("CFG4B"):
                m.d.sync += SZ0.eq(FL0 + nv + 1)
                m.next = "CFG4C"
            with m.State("CFG4C"):
                m.d.sync += END.eq(SZ0 + QMAX)
                m.next = "CFG5"
            with m.State("CFG5"):
                with m.If((nv == 0) | (END > ut + 1)):
                    m.d.sync += run.eq(0)
                    m.next = "DONE"
                with m.Else():
                    m.d.sync += [self.en.eq(1), p.eq(A0)]
                    m.next = "CLR"

            # 1. clear ADJ and GID, then FL
            with m.State("CLR"):
                write(p, 0)
                m.d.sync += p.eq(p + 1)
                with m.If(p + 1 == QA0):
                    m.d.sync += p.eq(FL0)
                    go("CLRF")
            with m.State("CLRF"):
                write(p, 0)
                m.d.sync += p.eq(p + 1)
                with m.If(p + 1 == END):
                    m.d.sync += c.eq(0)
                    go("F_H")

            # 1b. polarity normalisation: FL[v] = sign of v's last occurrence in a clause of len >= 3
            #     (store order); every literal sign read below is XORed with FL[var] (a consistent
            #     renaming of variables: preserves SAT/UNSAT)
            with m.State("F_H"):
                read(c)
                with m.If(c >= top):
                    m.d.sync += c.eq(0)
                    go("B_H")
                with m.Else():
                    go("F_H2")
            with m.State("F_H2"):
                m.d.sync += [L.eq(rd[:12]), k.eq(0)]
                with m.If(rd[:12] < 3):
                    m.d.sync += c.eq(c + rd[:12] + 3)
                    go("F_H")
                with m.Else():
                    go("F_L")
            with m.State("F_L"):
                read(pos(k))
                go("F_L2")
            with m.State("F_L2"):
                write(FL0 + rvar, rneg)
                with m.If(k + 1 == L):
                    m.d.sync += c.eq(c + L + 3)
                    go("F_H")
                with m.Else():
                    m.d.sync += k.eq(k + 1)
                    go("F_L")

            # 2. ADJ from all-negative binary clauses
            with m.State("B_H"):
                read(c)
                with m.If(c >= top):
                    m.d.sync += c.eq(0)
                    go("C_H")
                with m.Else():
                    go("B_H2")
            with m.State("B_H2"):
                with m.If(rd[:12] == 2):
                    read(c + 2)
                    go("B_A")
                with m.Else():
                    m.d.sync += c.eq(c + rd[:12] + 3)
                    go("B_H")
            with m.State("B_A"):
                read(FL0 + rvar)
                m.d.sync += [x.eq(rvar), xneg.eq(rneg)]
                go("B_AF")
            with m.State("B_AF"):
                read(c + 4)
                m.d.sync += xneg.eq(xneg ^ rd[0])
                go("B_B0")
            with m.State("B_B0"):
                read(FL0 + rvar)
                m.d.sync += [y.eq(rvar), yneg.eq(rneg)]
                go("B_B")
            with m.State("B_B"):
                with m.If(xneg & (yneg ^ rd[0])):
                    m.d.sync += ra.eq(A0 + (x << sh) + y[4:])
                    read(A0 + (x << sh) + y[4:])
                    go("B_W1")
                with m.Else():
                    m.d.sync += c.eq(c + 5)
                    go("B_H")
            with m.State("B_W1"):
                write(ra, rd[:16] | bit(y))
                m.d.sync += ra.eq(A0 + (y << sh) + x[4:])
                go("B_R2")
            with m.State("B_R2"):
                read(ra)
                go("B_W2")
            with m.State("B_W2"):
                write(ra, rd[:16] | bit(x))
                m.d.sync += c.eq(c + 5)
                go("B_H")

            # 3. greedy Q in store order
            with m.State("C_H"):
                read(c)
                with m.If((c >= top) | (nq == QMAX)):
                    go("D0")
                with m.Else():
                    go("C_H2")
            with m.State("C_H2"):
                m.d.sync += [L.eq(rd[:12]), k.eq(0)]
                with m.If(rd[:12] < 3):
                    m.d.sync += c.eq(c + rd[:12] + 3)
                    go("C_H")
                with m.Else():
                    go("C_L")
            with m.State("C_L"):
                read(pos(k))
                go("C_L2")
            with m.State("C_L2"):
                read(FL0 + rvar)
                m.d.sync += [v.eq(rvar), cneg.eq(rneg)]
                go("C_LF")
            with m.State("C_LF"):
                read(G0 + v)
                with m.If(cneg ^ rd[0]):
                    m.d.sync += c.eq(c + L + 3)
                    go("C_H")
                with m.Else():
                    go("C_L3")
            with m.State("C_L3"):
                with m.If(rd[:16] != 0):
                    m.d.sync += c.eq(c + L + 3)
                    go("C_H")
                with m.Elif(k + 1 == L):
                    m.d.sync += [k.eq(0), hit.eq(0)]
                    go("C_V")
                with m.Else():
                    m.d.sync += k.eq(k + 1)
                    go("C_L")
            with m.State("C_V"):
                read(pos(k))
                go("C_V2")
            with m.State("C_V2"):
                m.d.sync += [v.eq(rvar), w.eq(0)]
                go("C_W")
            with m.State("C_W"):
                read(A0 + (v << sh) + w)
                go("C_W2")
            with m.State("C_W2"):
                m.d.sync += bits.eq(rd[:16])
                go("C_B")
            with m.State("C_B"):
                with m.If(bits == 0):
                    with m.If(w + 1 == Wn):
                        with m.If(k + 1 == L):
                            go("C_ACC")
                        with m.Else():
                            m.d.sync += k.eq(k + 1)
                            go("C_V")
                    with m.Else():
                        m.d.sync += w.eq(w + 1)
                        go("C_W")
                with m.Else():
                    read(G0 + Cat(low, w))
                    m.d.sync += bits.eq(bits & (bits - 1))
                    go("C_B2")
            with m.State("C_B2"):
                g = rd[:7]
                gm1 = Signal(6)
                m.d.comb += gm1.eq(g - 1)
                with m.If(g != 0):
                    m.d.sync += hit.eq(hit | (C(1, QMAX) << gm1)[:QMAX])
                go("C_B")
            with m.State("C_ACC"):
                with m.If(hit == qmask):
                    write(QA0 + nq, c)
                    m.d.sync += k.eq(0)
                    go("C_G")
                with m.Else():
                    m.d.sync += c.eq(c + L + 3)
                    go("C_H")
            with m.State("C_G"):
                read(pos(k))
                go("C_G2")
            with m.State("C_G2"):
                write(G0 + rvar, nq + 1)
                with m.If(k + 1 == L):
                    m.d.sync += [nq.eq(nq + 1), c.eq(c + L + 3)]
                    with m.If(L > lmax):
                        m.d.sync += lmax.eq(L)
                    go("C_H")
                with m.Else():
                    m.d.sync += k.eq(k + 1)
                    go("C_G")

            # 4. (Fix B) up to 8 cover attempts; attempt t, position k, clause qi: literal index
            #    (k + t*(qi+1)) mod len; best-fit = largest all-adjacent class (ties: lowest j);
            #    class sizes in SZ. An attempt fails when a new class would reach |Q|.
            with m.State("D0"):
                with m.If(nq < 2):
                    m.d.sync += run.eq(0)
                    m.next = "DONE"
                with m.Else():
                    m.d.sync += t.eq(0)
                    go("D_ATT")
            with m.State("D_ATT"):
                m.d.sync += [ncl.eq(0), qi.eq(0), k.eq(0), off.eq(t), self.attempts.eq(t + 1)]
                go("D_Q")
            with m.State("D_Q"):
                read(QA0 + qi)
                with m.If(qi == nq):
                    with m.If(k + 1 >= lmax):
                        m.d.sync += [self.unsat.eq(1), run.eq(0)]
                        m.next = "DONE"
                    with m.Else():
                        m.d.sync += [qi.eq(0), k.eq(k + 1), off.eq(t)]
                        go("D_Q")
                with m.Else():
                    go("D_Q2")
            with m.State("D_Q2"):
                read(rd)
                m.d.sync += c.eq(rd)
                go("D_Q3")
            with m.State("D_Q3"):
                m.d.sync += L.eq(rd[:12])
                with m.If(k < rd[:12]):
                    m.d.sync += r.eq(k + off)
                    go("D_MOD")
                with m.Else():
                    m.d.sync += [qi.eq(qi + 1), off.eq(off + t)]
                    go("D_Q")
            with m.State("D_MOD"):
                with m.If(r >= L):
                    m.d.sync += r.eq(r - L)
                    go("D_MOD")
                with m.Else():
                    go("D_V")
            with m.State("D_V"):
                read(pos(r))
                go("D_V2")
            with m.State("D_V2"):
                m.d.sync += [v.eq(rvar), j.eq(0), hasbest.eq(0)]
                go("D_J")
            with m.State("D_J"):
                m.d.sync += w.eq(0)
                with m.If(j == ncl):
                    with m.If(hasbest):
                        m.d.sync += ra.eq(K0 + (best << sh) + v[4:])
                        go("D_SR")
                    with m.Elif(ncl + 1 >= nq):
                        with m.If(t == 7):
                            m.d.sync += [ncl.eq(ncl + 1), run.eq(0)]
                            m.next = "DONE"
                        with m.Else():
                            m.d.sync += t.eq(t + 1)
                            go("D_ATT")
                    with m.Else():
                        go("D_N")
                with m.Else():
                    go("D_M")
            with m.State("D_M"):
                read(K0 + (j << sh) + w)
                go("D_M2")
            with m.State("D_M2"):
                read(A0 + (v << sh) + w)
                m.d.sync += mw.eq(rd[:16])
                go("D_M3")
            with m.State("D_M3"):
                with m.If((mw & ~rd[:16]) != 0):
                    m.d.sync += j.eq(j + 1)
                    go("D_J")
                with m.Elif(w + 1 == Wn):
                    read(SZ0 + j)
                    go("D_SZ")
                with m.Else():
                    m.d.sync += w.eq(w + 1)
                    go("D_M")
            with m.State("D_SZ"):
                with m.If(~hasbest | (rd[:12] > bestsz)):
                    m.d.sync += [best.eq(j), bestsz.eq(rd[:12]), hasbest.eq(1)]
                m.d.sync += j.eq(j + 1)
                go("D_J")
            with m.State("D_SR"):
                read(ra)
                go("D_S")
            with m.State("D_S"):
                write(ra, rd[:16] | bit(v))
                go("D_SZR")
            with m.State("D_SZR"):
                read(SZ0 + best)
                go("D_SZW")
            with m.State("D_SZW"):
                write(SZ0 + best, rd[:12] + 1)
                go("D_NEXT")
            with m.State("D_N"):
                write(K0 + (ncl << sh) + w, Mux(w == v[4:], bit(v), 0))
                m.d.sync += w.eq(w + 1)
                with m.If(w + 1 == Wn):
                    go("D_NSZ")
            with m.State("D_NSZ"):
                write(SZ0 + ncl, 1)
                m.d.sync += ncl.eq(ncl + 1)
                go("D_NEXT")
            with m.State("D_NEXT"):
                m.d.sync += [qi.eq(qi + 1), off.eq(off + t)]
                go("D_Q")
        return m
