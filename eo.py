"""EO pre-phase: exactly-one rows + GF(2) Gauss over the clause store (tests/eomodel.eo_stage).
UNSAT-only. Same pattern as amo.py.

An all-positive stored clause (len >= 2) whose every pair (a, b) has a stored binary (-a v -b)
is exactly-one => XOR(vars) = 1. Rows = units (each, from the unit area [ut+1, dtop]) + EO rows;
UNSAT iff the system is inconsistent. Scratch [top, ut] (re-initialised here):
  ADJ (nvars+1) x S | F nvars+1 (pivot row address per var, 0 = none) | WR W | pivots (nvars+1) x W
  | FL nvars+1 (polarity normalisation flags)
  W = (nvars+16)>>4 sixteen-bit words, S = pow2 >= W.  ENABLED iff nvars >= 1 and
  (nvars+1)*S + (nvars+2)*W + nvars+1 + nvars+1 <= ut + 1 - top.  Never reads and writes in the same cycle.

Ports: start (pulse), nvars, top, ut, dtop (= D-1, last unit word);
       rd_addr -> rd_data (one cycle later); wr_addr/wr_data/wr_en;
       done (held until the next start), unsat, en, rows (EO rows found), capped.
"""
from amaranth import Cat, C, Elaboratable, Module, Mux, Signal


class EO(Elaboratable):
    def __init__(self, vb=11, cap=1 << 27):
        self.VB, self.cap = vb, cap
        self.start = Signal()
        self.nvars = Signal(vb + 1)
        self.top = Signal(18)
        self.ut = Signal(18)
        self.dtop = Signal(18)
        self.rd_addr = Signal(18)
        self.rd_data = Signal(18)
        self.wr_addr = Signal(18)
        self.wr_data = Signal(18)
        self.wr_en = Signal()
        self.done = Signal()
        self.unsat = Signal()
        self.en = Signal()
        self.rows = Signal(16)
        self.capped = Signal()

    def elaborate(self, platform):
        m = Module()
        VB = self.VB
        LB = VB + 1
        nv = Signal(VB + 1)
        top = Signal(18)
        ut = Signal(18)
        dtop = Signal(18)
        W = Signal(8)
        sh = Signal(3)
        A0, F0, WR0, FL0, END = (Signal(20, name=n_) for n_ in ("A0", "F0", "WR0", "FL0", "END"))
        mc = Signal(8)
        alloc = Signal(18)
        p = Signal(18)
        c = Signal(18)
        L = Signal(12)
        i = Signal(12)
        jj = Signal(12)
        x = Signal(VB)
        y = Signal(VB)
        vi = Signal(VB)
        xh = Signal(VB)
        newh = Signal(VB)
        found = Signal()
        x0 = Signal(16)
        xt = Signal(16)
        rw = Signal(8)
        ra = Signal(18)
        pa = Signal(18)
        u = Signal(18)
        retu = Signal()
        xneg = Signal()
        yneg = Signal()
        cneg = Signal()
        k = Signal(12)
        cyc = Signal(28)
        run = Signal()

        rd = self.rd_data
        rneg = rd[0]
        rvar = rd[1:LB]
        hw = xh[4:]

        def pos(kk):
            return Mux(kk == 0, c + 2, Mux(kk == 1, c + 4, c + 3 + kk))

        def read(a):
            m.d.comb += self.rd_addr.eq(a)

        def write(a, d):
            m.d.comb += [self.wr_addr.eq(a), self.wr_data.eq(d), self.wr_en.eq(1)]

        def bit(n):
            return (C(1, 16) << n[:4])[:16]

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

            def latch():
                m.d.sync += [nv.eq(self.nvars), top.eq(self.top), ut.eq(self.ut),
                             dtop.eq(self.dtop)]
                m.next = "CFG0"

            with m.State("IDLE"):
                with m.If(self.start):
                    latch()
            with m.State("DONE"):
                m.d.comb += self.done.eq(1)
                with m.If(self.start):
                    latch()
            with m.State("CFG0"):
                m.d.sync += [W.eq(Wn_c), sh.eq(sh_c), A0.eq(top), cyc.eq(0), run.eq(1),
                             self.unsat.eq(0), self.en.eq(0), self.capped.eq(0),
                             self.rows.eq(0), mc.eq(0)]
                m.next = "CFG1"
            with m.State("CFG1"):
                m.d.sync += F0.eq(A0 + ((nv + 1) << sh))
                m.next = "CFG2"
            with m.State("CFG2"):
                m.d.sync += [WR0.eq(F0 + nv + 1), END.eq(F0 + nv + 1)]
                m.next = "CFG3"
            with m.State("CFG3"):
                # END = WR0 + (nv+2)*W by repeated addition, then FL (nv+1 words)
                with m.If(mc == W):
                    m.d.sync += [FL0.eq(END), END.eq(END + nv + 1)]
                    m.next = "CFG4"
                with m.Else():
                    m.d.sync += [END.eq(END + nv + 2), mc.eq(mc + 1)]
            with m.State("CFG4"):
                with m.If((nv == 0) | (END > ut + 1)):
                    m.d.sync += run.eq(0)
                    m.next = "DONE"
                with m.Else():
                    m.d.sync += [self.en.eq(1), p.eq(A0), alloc.eq(WR0 + W)]
                    m.next = "CLR"

            # clear ADJ and F
            with m.State("CLR"):
                write(p, 0)
                m.d.sync += p.eq(p + 1)
                with m.If(p + 1 == WR0):
                    m.d.sync += p.eq(FL0)
                    go("CLRF")
            with m.State("CLRF"):
                write(p, 0)
                m.d.sync += p.eq(p + 1)
                with m.If(p + 1 == END):
                    m.d.sync += c.eq(0)
                    go("F_H")

            # polarity normalisation (as amo.py): FL[v] = sign of v's last occurrence in a clause
            # of len >= 3; every literal sign read below (binaries, positivity, units) ^= FL[var]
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
                read(Mux(k == 0, c + 2, Mux(k == 1, c + 4, c + 3 + k)))
                go("F_L2")
            with m.State("F_L2"):
                write(FL0 + rvar, rneg)
                with m.If(k + 1 == L):
                    m.d.sync += c.eq(c + L + 3)
                    go("F_H")
                with m.Else():
                    m.d.sync += k.eq(k + 1)
                    go("F_L")

            # ADJ from all-negative binary clauses
            with m.State("B_H"):
                read(c)
                with m.If(c >= top):
                    m.d.sync += u.eq(dtop)
                    go("U0")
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

            # unit rows (unit area dtop down to ut+1)
            with m.State("U0"):
                read(u)
                with m.If(u <= ut):
                    m.d.sync += c.eq(0)
                    go("E_H")
                with m.Else():
                    go("U1")
            with m.State("U1"):
                # row {var} with rhs = 1 for +v (sign normalised by FL)
                read(FL0 + rvar)
                m.d.sync += [vi.eq(rvar), xneg.eq(rneg), xh.eq(rvar), u.eq(u - 1),
                             retu.eq(0), rw.eq(0)]
                go("U1F")
            with m.State("U1F"):
                m.d.sync += xneg.eq(xneg ^ rd[0])
                go("UR0")
            with m.State("UR0"):
                # clear WR[0..W-1], then set the var bit and rhs
                write(WR0 + rw, Mux(rw == vi[4:], bit(vi), 0) | Mux(rw == 0, ~xneg, 0))
                m.d.sync += rw.eq(rw + 1)
                with m.If(rw + 1 == W):
                    go("RED0")

            # EO detection over stored clauses
            with m.State("E_H"):
                read(c)
                with m.If(c >= top):
                    m.d.sync += run.eq(0)
                    m.next = "DONE"
                with m.Else():
                    go("E_H2")
            with m.State("E_H2"):
                m.d.sync += [L.eq(rd[:12]), i.eq(0)]
                with m.If(rd[:12] < 2):
                    m.d.sync += c.eq(c + rd[:12] + 3)
                    go("E_H")
                with m.Else():
                    go("E_P")
            # all literals positive?
            with m.State("E_P"):
                read(pos(i))
                go("E_P2")
            with m.State("E_P2"):
                read(FL0 + rvar)
                m.d.sync += cneg.eq(rneg)
                go("E_PF")
            with m.State("E_PF"):
                with m.If(cneg ^ rd[0]):
                    m.d.sync += c.eq(c + L + 3)
                    go("E_H")
                with m.Elif(i + 1 == L):
                    m.d.sync += i.eq(0)
                    go("E_I")
                with m.Else():
                    m.d.sync += i.eq(i + 1)
                    go("E_P")
            # every pair i < j adjacent?
            with m.State("E_I"):
                with m.If(i + 1 == L):
                    m.d.sync += [i.eq(0), rw.eq(0), xh.eq(0)]
                    go("E_C")                       # EO: build the row
                with m.Else():
                    read(pos(i))
                    m.d.sync += jj.eq(i + 1)
                    go("E_I2")
            with m.State("E_I2"):
                m.d.sync += vi.eq(rvar)
                go("E_J")
            with m.State("E_J"):
                read(pos(jj))
                go("E_J2")
            with m.State("E_J2"):
                read(A0 + (vi << sh) + rvar[4:])
                m.d.sync += y.eq(rvar)
                go("E_J3")
            with m.State("E_J3"):
                with m.If((rd[:16] & bit(y)) == 0):
                    m.d.sync += c.eq(c + L + 3)
                    go("E_H")
                with m.Elif(jj + 1 == L):
                    m.d.sync += i.eq(i + 1)
                    go("E_I")
                with m.Else():
                    m.d.sync += jj.eq(jj + 1)
                    go("E_J")
            # build the row: clear WR (rhs = 1), then set each var bit (RMW), track max var
            with m.State("E_C"):
                write(WR0 + rw, Mux(rw == 0, 1, 0))
                m.d.sync += rw.eq(rw + 1)
                with m.If(rw + 1 == W):
                    go("E_S")
            with m.State("E_S"):
                read(pos(i))
                go("E_S2")
            with m.State("E_S2"):
                read(WR0 + rvar[4:])
                m.d.sync += y.eq(rvar)
                with m.If(rvar > xh):
                    m.d.sync += xh.eq(rvar)
                go("E_S3")
            with m.State("E_S3"):
                write(WR0 + y[4:], rd[:16] | bit(y))
                with m.If(i + 1 == L):
                    m.d.sync += [retu.eq(1), self.rows.eq(self.rows + 1)]
                    go("RED0")
                with m.Else():
                    m.d.sync += i.eq(i + 1)
                    go("E_S")

            # ---- Gauss: reduce WR against the pivots (highest var xh) ----
            with m.State("RED0"):
                read(F0 + xh)
                go("RED1")
            with m.State("RED1"):
                with m.If(rd[:16] == 0):
                    m.d.sync += rw.eq(0)
                    go("CP0")
                with m.Else():
                    m.d.sync += [pa.eq(rd[:16]), rw.eq(hw), found.eq(0), newh.eq(0)]
                    go("X0")
            with m.State("CP0"):
                read(WR0 + rw)
                go("CP1")
            with m.State("CP1"):
                write(alloc + rw, rd[:16])
                m.d.sync += rw.eq(rw + 1)
                with m.If(rw == hw):
                    go("CPF")
                with m.Else():
                    go("CP0")
            with m.State("CPF"):
                write(F0 + xh, alloc)
                m.d.sync += alloc.eq(alloc + W)
                go("RDONE")
            with m.State("X0"):
                read(WR0 + rw)
                go("X1")
            with m.State("X1"):
                read(pa + rw)
                m.d.sync += xt.eq(rd[:16])
                go("X2")
            with m.State("X2"):
                xx = Signal(16)
                m.d.comb += xx.eq(xt ^ rd[:16])
                write(WR0 + rw, xx)
                msb = Signal(4)
                for q_ in range(16):
                    with m.If(xx[q_]):
                        m.d.comb += msb.eq(q_)
                with m.If(~found & (xx != 0)):
                    m.d.sync += [found.eq(1), newh.eq(Cat(msb, rw)[:VB])]
                with m.If(rw == 0):
                    m.d.sync += x0.eq(xx)
                    go("XF")
                with m.Else():
                    m.d.sync += rw.eq(rw - 1)
                    go("X0")
            with m.State("XF"):
                with m.If(found & (newh != 0)):
                    m.d.sync += xh.eq(newh)
                    go("RED0")
                with m.Elif(x0[0]):
                    m.d.sync += [self.unsat.eq(1), run.eq(0)]
                    m.next = "DONE"
                with m.Else():
                    go("RDONE")
            with m.State("RDONE"):
                with m.If(retu):
                    m.d.sync += c.eq(c + L + 3)
                    go("E_H")
                with m.Else():
                    go("U0")
        return m
