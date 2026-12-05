"""Team Shannon CDCL SAT solver (hardware).

Interface: see the original template notes in docs (start/abort/load/model).
Algorithm: docs/algorithm.md; micro-architecture: NOTES.md (hardware section).
A Python model with exactly the same decisions is tests/hwmodel.py.

Everything is one sequential FSM (`Core`) around block RAMs with a registered
read port (data valid one cycle after the address) and one write port each.
`abort` resets every register of the core (ResetInserter); memories need no
clearing because START initialises all per-variable state and the load
rewrites the clause store.
"""

from amaranth import Cat, C, Const, Elaboratable, Module, Mux, Signal, signed
from amaranth.hdl import ResetInserter
from amaranth.lib.memory import Memory

from store import StoreBank

VB = 12                 # variable index bits (max_vars 4095)
LB = VB + 1             # literal bits: lit = (var << 1) | neg
NVAR = 1 << VB
NLIT = 1 << LB
DEPTH = 65536           # clause store words (18 bit)
AB = 16                 # store address bits
PB = AB + 1             # watch pointer: (clause_addr << 1) | slot
NULL = (1 << PB) - 1    # null watch pointer (no clause starts at 0xFFFF)

LEARNED_BIT = 12
GLUE_BIT = 13
USED_BIT = 14

# info codes (docs/algorithm.md section 10)
INFO_LOAD_OVF = 1
INFO_STORE_FULL = 2
INFO_BAD_VAR = 4


def var(lit):
    return lit[1:LB]


class Core(Elaboratable):
    def __init__(self, depth=DEPTH, limit=DEPTH - 4096, load_slack=1024, luby_shift=8,
                 reduce_first=2000, reduce_inc=300, stamp_bits=16, prim=True):
        # depth: physical store words. limit: STORE_WORDS of docs/algorithm.md; the
        # words above it are scratch for the learned clause being built (and hold
        # the unit clauses during load), so depth >= limit + max_vars + 4.
        self.depth = depth
        self.prim = prim        # True: clause store from DP16KD primitives (synthesis)
        self.limit = limit
        self.load_slack = load_slack
        self.luby_shift = luby_shift
        self.reduce_first = reduce_first
        self.reduce_inc = reduce_inc
        self.stamp_bits = stamp_bits
        self.start = Signal()
        self.nvars = Signal(32)
        self.load_valid = Signal()
        self.load_data = Signal(signed(32))
        self.model_addr = Signal(32)
        self.idle = Signal()
        self.load_ready = Signal()
        self.done = Signal()
        self.rejected = Signal()
        self.result = Signal(2)
        self.info = Signal(32)
        self.model_val = Signal()
        # statistics (for tests)
        self.conflicts = Signal(32)
        self.decisions = Signal(32)
        self.props = Signal(32)
        self.state_dbg = Signal(8)
        self.reduces = Signal(16)

    def elaborate(self, platform):
        m = Module()
        D = self.depth

        # ---------------- memories ----------------
        def mem(name, width, depth):
            mm = Memory(shape=width, depth=depth, init=[])
            setattr(m.submodules, name, mm)
            return mm.read_port(), mm.write_port()

        # Clause store: two banks by address parity, so the watch link (c+1+s) and the
        # other watch (c+4-s) -- always of opposite parity -- are read in one cycle, and
        # the replacement scan reads two literals per cycle.
        class _NS:
            pass

        def bank(name):
            bk = StoreBank(D // 2, prim=self.prim)
            setattr(m.submodules, name, bk)
            r, w = _NS(), _NS()
            r.addr, r.data = Signal(AB - 1, name=name + "_ra"), bk.a_data
            r.we, r.wdata = Signal(name=name + "_awe"), Signal(18, name=name + "_awd")
            w.addr, w.data, w.en = (Signal(AB - 1, name=name + "_wa"),
                                    Signal(18, name=name + "_wd"), Signal(name=name + "_we"))
            w.raddr = Signal(AB - 1, name=name + "_rba")     # port B read when not writing
            m.d.comb += [bk.a_addr.eq(r.addr), bk.a_we.eq(r.we), bk.a_wdata.eq(r.wdata),
                         bk.b_addr.eq(Mux(w.en, w.addr, w.raddr)),
                         bk.b_wdata.eq(w.data), bk.b_we.eq(w.en)]
            return r, w, bk

        rE, wE, bankE = bank("store_even")
        rO, wO, bankO = bank("store_odd")
        hd_r, hd_w = mem("head", PB, NLIT)
        vi_r, vi_w = mem("vinfo", 2 + VB, NVAR)    # {level, value, assigned}
        # two extra copies of {value, assigned} for the 2-literal/cycle scan
        vb_r, vb_w = mem("valB", 2, NVAR)
        vc_r, vc_w = mem("valC", 2, NVAR)
        for w in (vb_w, vc_w):
            m.d.comb += [w.addr.eq(vi_w.addr), w.data.eq(vi_w.data[:2]), w.en.eq(vi_w.en)]
        sn_r, sn_w = mem("seen", 1, NVAR)
        ph_r, ph_w = mem("phase", 1, NVAR)
        rs_r, rs_w = mem("reason", AB, NVAR)
        tr_r, tr_w = mem("trail", LB, NVAR)
        pv_r, pv_w = mem("vprev", VB, NVAR)
        nx_r, nx_w = mem("vnext", VB, NVAR)
        SW = self.stamp_bits
        SMAX = (1 << SW) - 1
        sp_r, sp_w = mem("stamp", SW, NVAR)

        class _Port:
            pass
        st_r = _Port()                  # unified single-word read: st_r.addr -> sd
        st_r.addr = Signal(18)
        sa_par = Signal()
        m.d.sync += sa_par.eq(st_r.addr[0])
        m.d.comb += [rE.addr.eq(st_r.addr[1:]), rO.addr.eq(st_r.addr[1:])]
        dE, dO = rE.data, rO.data
        dbE, dbO = bankE.b_data, bankO.b_data
        b_free = Signal()       # no write on either bank's port B this cycle
        m.d.comb += b_free.eq(1)    # reads have priority over the move-write FIFOs
        sd = Mux(sa_par, dO, dE)
        hd = hd_r.data
        vd = vi_r.data
        v_assigned = vd[0]
        v_value = vd[1]
        v_level = vd[2:2 + VB]

        # ---------------- registers ----------------
        nv = Signal(VB)
        m.d.comb += nv.eq(self.nvars[:VB])

        # load
        cstart = Signal(18, init=0)
        wp = Signal(18, init=3)
        ut = Signal(18, init=self.depth - 1)    # unit clauses: stored downwards from the end
        lit_in = Signal(LB)
        scan = Signal(18)
        lpv = Signal()
        dup = Signal()
        taut = Signal()
        ovf = Signal()
        empty = Signal()
        badvar = Signal()
        emerg = Signal()
        moved = Signal()

        # solve
        top = Signal(18)
        c = Signal(AB)
        s = Signal()
        cur = Signal(PB)
        prev = Signal(PB)
        nxt = Signal(PB)
        f = Signal(LB)
        other = Signal(LB)
        ounas = Signal()
        obin = Signal()
        lpar = Signal()
        a2w = Signal(18)
        b2w = Signal(18)
        a2v = Signal()
        b2v = Signal()
        p2pos = Signal(VB + 2)
        j = Signal(VB + 2)
        lend = Signal()
        p45v = Signal()         # positions 4,5 were read on port A in VB
        posv = Signal()         # positions 2,3 of the visited clause were read on port B
        sb = Signal(VB + 2)     # next scan pair position for SC0
        use_reg = Signal()
        bri = Signal(VB + 2)
        nlw = Signal(18)
        nl_v = Signal()
        aproc = Signal()
        ri = Signal(VB + 1)
        w1v = Signal()
        w1idx = Signal(VB + 1)
        w2v = Signal()
        w2idx = Signal(VB + 1)
        w2lit = Signal(LB)
        lastw = Signal(LB)
        firstlit = Signal(LB)
        fin_last = Signal(18)
        fin_first = Signal(18)
        fin_bin = Signal()
        lastlit = Signal(LB)
        ln = Signal(VB)
        i = Signal(VB + 2)
        p1v = Signal()
        p1pos = Signal(VB + 2)
        p2v = Signal()
        p2pos = Signal(VB)
        p2lit = Signal(LB)
        L = Signal(LB)
        lpos = Signal(VB)
        trail_sz = Signal(VB + 1)
        qhead = Signal(VB + 1)
        dl = Signal(VB)
        alit = Signal(LB)

        # analysis
        pathc = Signal(VB + 1)
        lcnt = Signal(VB + 1)
        maxlvl = Signal(VB)
        maxidx = Signal(VB + 1)
        maxlit = Signal(LB)
        buf1 = Signal(LB)
        idx = Signal(VB + 1)
        plit = Signal(LB)
        first = Signal()
        uip = Signal(LB)
        lc = Signal(AB)
        k = Signal(17)

        # vmtf
        vfirst = Signal(VB)
        vlast = Signal(VB)
        search = Signal(VB)
        search_stamp = Signal(SW)
        ctr = Signal(SW)
        bv = Signal(VB)
        rv = Signal(VB)
        dv = Signal(VB)

        # backtrack
        target = Signal(VB)
        bt_ret = Signal(2)
        RET_LEARN, RET_UNIT, RET_RESTART, RET_REDUCE = 0, 1, 2, 3

        # restarts
        since = Signal(32)
        lu = Signal(32, init=1)
        lv = Signal(24, init=1)

        # reduce
        lsr = Signal(32)                    # learned since reduce
        rlimit = Signal(32)
        gc_attach = Signal()
        nl = Signal(16)                     # learned clauses in the store
        nlk = Signal(16)
        li = Signal(16)
        src = Signal(18)
        dst = Signal(18)
        hdr = Signal(18)
        sat = Signal()
        lvl1 = Signal(VB)
        multi = Signal()
        LIM = self.limit

        result = Signal(2)
        info = Signal(32)
        conflicts = self.conflicts
        decisions = self.decisions
        props = self.props

        m.d.comb += [self.result.eq(result), self.info.eq(info)]

        # ---------------- helpers ----------------
        def st_write(addr, data):
            # at most one write per bank (parity) per cycle
            a = Signal(18)
            m.d.comb += a.eq(addr)
            with m.If(a[0]):
                m.d.comb += [wO.addr.eq(a[1:]), wO.data.eq(data), wO.en.eq(1)]
            with m.Else():
                m.d.comb += [wE.addr.eq(a[1:]), wE.data.eq(data), wE.en.eq(1)]

        def st_read2(a0, a1):
            # read two words of opposite parity; returns nothing (data next cycle)
            x0 = Signal(18)
            x1 = Signal(18)
            m.d.comb += [x0.eq(a0), x1.eq(a1)]
            with m.If(x0[0]):
                m.d.comb += [rO.addr.eq(x0[1:]), rE.addr.eq(x1[1:])]
            with m.Else():
                m.d.comb += [rE.addr.eq(x0[1:]), rO.addr.eq(x1[1:])]

        def hd_write(addr, data):
            m.d.comb += [hd_w.addr.eq(addr), hd_w.data.eq(data), hd_w.en.eq(1)]

        def assign(lit, reason, level):
            m.d.comb += [
                vi_w.addr.eq(var(lit)), vi_w.data.eq(Cat(C(1, 1), ~lit[0], level)), vi_w.en.eq(1),
                rs_w.addr.eq(var(lit)), rs_w.data.eq(reason), rs_w.en.eq(1),
                tr_w.addr.eq(trail_sz), tr_w.data.eq(lit), tr_w.en.eq(1),
            ]
            m.d.sync += trail_sz.eq(trail_sz + 1)

        def lit_true(lit):    # uses vd for var(lit) read last cycle
            return v_assigned & (v_value ^ lit[0])

        # Write FIFOs for BCP moves (see do_move): per bank QD slots, pop 1/cycle through
        # port B, push up to 3 per move. An entry flagged qh takes its data from `hd` in the
        # cycle after the move (old head[L], read in the move cycle).
        QD = 6
        queues = []
        for bname, wport in (("E", wE), ("O", wO)):
            q = _NS()
            q.a = [Signal(AB - 1, name=f"q{bname}a{x}") for x in range(QD)]
            q.d = [Signal(18, name=f"q{bname}d{x}") for x in range(QD)]
            q.v = [Signal(name=f"q{bname}v{x}") for x in range(QD)]
            q.h = [Signal(name=f"q{bname}h{x}") for x in range(QD)]
            q.pa = [Signal(AB - 1, name=f"q{bname}pa{x}") for x in range(3)]
            q.pd = [Signal(18, name=f"q{bname}pd{x}") for x in range(3)]
            q.pv = [Signal(name=f"q{bname}pv{x}") for x in range(3)]
            q.ph = [Signal(name=f"q{bname}ph{x}") for x in range(3)]
            q.cnt = Signal(range(QD + 1), name=f"q{bname}cnt")
            m.d.comb += q.cnt.eq(sum(q.v))
            q.wport = wport
            queues.append(q)
        mv_patch = Signal()
        m.d.sync += mv_patch.eq(0)
        breq = Signal()         # port B wanted for a read (positions 2,3) this cycle
        a_drain = Signal()      # port A free for a FIFO write this cycle (state VB)
        for q, rport in zip(queues, (rE, rO)):
            popB = Signal(name=f"popB{len(q.a)}")
            popA = Signal()
            m.d.comb += popB.eq(q.v[0] & ~breq)
            with m.If(popB):
                m.d.comb += [q.wport.addr.eq(q.a[0]), q.wport.data.eq(Mux(q.h[0], hd, q.d[0])),
                             q.wport.en.eq(1)]
            # second write on port A (never two writes to one address in a cycle)
            ia = Mux(popB, 1, 0)
            ea_ = Mux(popB, q.a[1], q.a[0])
            ev_ = Mux(popB, q.v[1] & (q.a[1] != q.a[0]), q.v[0])
            m.d.comb += popA.eq(a_drain & ev_)
            with m.If(popA):
                m.d.comb += [rport.addr.eq(ea_), rport.we.eq(1),
                             rport.wdata.eq(Mux(popB, Mux(q.h[1], hd, q.d[1]),
                                                Mux(q.h[0], hd, q.d[0])))]
            npop = Signal(2)
            m.d.comb += npop.eq(popB + popA)
            pop = npop
            n0 = Signal(range(QD + 1))
            m.d.comb += n0.eq(q.cnt - npop)
            for qi in range(QD):
                def shf(lst):
                    g = lambda j: lst[j] if j < QD else 0
                    return Mux(npop == 2, g(qi + 2), Mux(npop == 1, g(qi + 1), lst[qi]))
                q_na, q_nd, q_nv, q_nh = shf(q.a), shf(q.d), shf(q.v), shf(q.h)
                m.d.sync += [q.a[qi].eq(q_na), q.d[qi].eq(q_nd), q.v[qi].eq(q_nv), q.h[qi].eq(q_nh)]
                with m.If(mv_patch & q_nh):
                    m.d.sync += [q.d[qi].eq(hd), q.h[qi].eq(0)]
                for kq in range(3):
                    with m.If(q.pv[kq] & (n0 + kq == qi)):
                        m.d.sync += [q.a[qi].eq(q.pa[kq]), q.d[qi].eq(q.pd[kq]), q.v[qi].eq(1),
                                     q.h[qi].eq(q.ph[kq])]
        hqa = Signal(LB)
        hqd = Signal(PB)
        hqv = Signal()
        qbusy = Signal()
        qroom = Signal()        # room for one more move (<= 3 entries per bank)
        m.d.comb += [qbusy.eq(queues[0].v[0] | queues[1].v[0] | hqv),
                     qroom.eq((queues[0].cnt <= QD - 3) & (queues[1].cnt <= QD - 3))]
        with m.If(hqv):
            m.d.comb += [hd_w.addr.eq(hqa), hd_w.data.eq(hqd), hd_w.en.eq(1)]
            m.d.sync += hqv.eq(0)

        # prefetch of the next trail literal and its watch-list head (during VB/VC)
        pf_state = Signal(2)
        pf_lit = Signal(LB)
        pf_head = Signal(PB)
        with m.If(pf_state == 2):
            m.d.sync += [pf_head.eq(hd), pf_state.eq(3)]

        start_q = Signal()      # a START that arrives in LD_SCAN/LD_FIN is not lost
        m.d.sync += start_q.eq(start_q | self.start)

        # ---------------- FSM ----------------
        with m.FSM(init="LD_IDLE") as fsm:
            self.fsm = fsm
            # ======== load ========
            with m.State("LD_IDLE"):
                m.d.comb += [self.idle.eq(1), self.load_ready.eq(1)]
                x = self.load_data
                mag = Signal(32)
                m.d.comb += mag.eq(Mux(x[31], -x, x))
                with m.If(self.load_valid):
                    with m.If(x == 0):
                        with m.If(taut):
                            m.d.sync += [wp.eq(cstart + 3), taut.eq(0)]
                        with m.Elif(wp == cstart + 3):
                            m.d.sync += empty.eq(1)
                        with m.Elif(wp == cstart + 4):
                            # unit clause: kept in the unit area (lit_in is its literal)
                            with m.If(ut < LIM):
                                m.d.sync += ovf.eq(1)
                            with m.Else():
                                st_write(ut, lit_in)
                                m.d.sync += ut.eq(ut - 1)
                            m.d.sync += wp.eq(cstart + 3)
                        with m.Else():
                            with m.If(~ovf):
                                st_write(cstart, wp - cstart - 3)
                            m.d.sync += [cstart.eq(wp), wp.eq(wp + 3), fin_last.eq(wp - 1),
                                         fin_first.eq(cstart + 2), fin_bin.eq(wp == cstart + 5)]
                            m.next = "LD_FIN"
                    with m.Else():
                        with m.If((mag > self.nvars) | (mag >= NVAR)):
                            m.d.sync += badvar.eq(1)
                        m.d.sync += [lit_in.eq(Cat(x[31], mag[:VB])), scan.eq(cstart + 3),
                                     lpv.eq(0), dup.eq(0)]
                        m.next = "LD_SCAN"
                with m.Elif(self.start | start_q):
                    m.d.sync += [start_q.eq(0),
                        top.eq(cstart), i.eq(0),
                        vfirst.eq(Mux(nv == 0, 0, 1)), vlast.eq(nv),
                        search.eq(nv), search_stamp.eq(nv), ctr.eq(nv),
                        rlimit.eq(self.reduce_first),
                    ]
                    with m.If(badvar):
                        m.d.sync += info.eq(INFO_BAD_VAR)
                        m.next = "REJECT"
                    with m.Elif(ovf | (cstart > LIM - self.load_slack) | (nv + 2 >= SMAX)
                                | (nv + 4 > D - LIM)):
                        m.d.sync += info.eq(INFO_LOAD_OVF)
                        m.next = "REJECT"
                    with m.Elif(empty):
                        m.d.sync += result.eq(2)
                        m.next = "DONE"
                    with m.Else():
                        m.next = "INIT"

            with m.State("LD_SCAN"):
                m.d.comb += self.idle.eq(1)
                issue = scan < wp
                m.d.comb += st_r.addr.eq(scan)
                with m.If(issue):
                    m.d.sync += scan.eq(scan + 1)
                m.d.sync += lpv.eq(issue)
                with m.If(lpv):
                    with m.If(sd[:LB] == lit_in):
                        m.d.sync += dup.eq(1)
                    with m.If(sd[:LB] == (lit_in ^ 1)):
                        m.d.sync += taut.eq(1)
                with m.If(~issue & ~lpv):
                    with m.If(~dup):
                        m.d.sync += lastw.eq(lit_in)
                        with m.If(wp == cstart + 3):
                            m.d.sync += firstlit.eq(lit_in)
                        with m.If(wp < LIM):
                            st_write(wp, lit_in)
                        with m.Else():
                            m.d.sync += ovf.eq(1)
                        with m.If(~ovf):
                            m.d.sync += wp.eq(wp + 1)
                    m.next = "LD_IDLE"

            with m.State("LD_FIN"):
                # flags: END on the last literal, BIN on both literals of a binary clause
                with m.If(~ovf):
                    st_write(fin_last, Cat(lastw, C(0, 3), fin_bin, C(1, 1)))
                m.next = "LD_FIN2"
            with m.State("LD_FIN2"):
                # position 0 lives at c+2 (layout: hdr, next0, lit0, next1, lit1, lit2..);
                # the load streamed it to c+3, which becomes next1 at attach
                with m.If(~ovf):
                    st_write(fin_first, Cat(firstlit, C(0, 3), fin_bin))
                m.next = "LD_IDLE"

            # ======== init per-variable state ========
            with m.State("INIT"):
                v = i[1:VB + 1]
                hd_write(i, NULL)
                with m.If(~i[0]):
                    m.d.comb += [
                        vi_w.addr.eq(v), vi_w.data.eq(0), vi_w.en.eq(1),
                        sn_w.addr.eq(v), sn_w.data.eq(0), sn_w.en.eq(1),
                        ph_w.addr.eq(v), ph_w.data.eq(0), ph_w.en.eq(1),
                        pv_w.addr.eq(v), pv_w.data.eq(Mux(v == 0, 0, v - 1)), pv_w.en.eq(1),
                        nx_w.addr.eq(v), nx_w.data.eq(Mux(v < nv, v + 1, 0)), nx_w.en.eq(1),
                        sp_w.addr.eq(v), sp_w.data.eq(v), sp_w.en.eq(1),
                    ]
                m.d.sync += i.eq(i + 1)
                with m.If(i == Cat(C(1, 1), nv)):
                    m.d.sync += c.eq(0)
                    m.next = "AT0"

            # ======== attach all clauses (start, and after reduce) ========
            with m.State("AT0"):
                with m.If(c >= top):
                    m.d.sync += [gc_attach.eq(0), emerg.eq(0), k.eq(D - 1)]
                    with m.If(gc_attach & ~emerg):
                        m.next = "DS"
                    with m.Elif(gc_attach):
                        m.next = "PROP"
                    with m.Else():
                        m.next = "UN0"
                with m.Else():
                    m.d.comb += st_r.addr.eq(c)
                    m.next = "AT1"
            with m.State("AT1"):
                m.d.sync += [ln.eq(sd[:VB]), s.eq(0)]
                m.d.comb += st_r.addr.eq(c + 2)
                m.next = "AT2"
            with m.State("AT2"):
                m.d.sync += alit.eq(sd[:LB])
                m.d.comb += hd_r.addr.eq(sd[:LB])
                m.next = "AT3"
            with m.State("AT3"):
                st_write(c + Mux(s, 3, 1), hd)
                hd_write(alit, Cat(s, c))
                with m.If(s == 0):
                    m.d.sync += s.eq(1)
                    m.d.comb += st_r.addr.eq(c + 4)
                    m.next = "AT2"
                with m.Else():
                    m.d.sync += c.eq(c + 3 + ln)
                    m.next = "AT0"
            # ---- unit clauses in load order (store words D-1 downwards) ----
            with m.State("UN0"):
                with m.If(k <= ut):
                    m.next = "PROP"
                with m.Else():
                    m.d.comb += st_r.addr.eq(k)
                    m.next = "UN1"
            with m.State("UN1"):
                m.d.sync += alit.eq(sd[:LB])
                m.d.comb += vi_r.addr.eq(var(sd))
                m.next = "UN2"
            with m.State("UN2"):
                m.d.sync += k.eq(k - 1)
                with m.If(v_assigned):
                    with m.If(~lit_true(alit)):
                        m.d.sync += result.eq(2)
                        m.next = "DONE"
                    with m.Else():
                        m.next = "UN0"
                with m.Else():
                    assign(alit, 0, 0)
                    m.next = "UN0"

            # ======== BCP ========
            # Visit of clause c (slot s) in the watch list of false literal f:
            #   VB: link + other watch arrive (one read per bank); read value of other;
            #       speculatively read positions 2,3.
            #   VC: other true -> keep, next visit starts in the same cycle (2 cycles/visit).
            #       binary -> imply/conflict. else start the 2-literal/cycle scan (SC).
            END_BIT, BIN_BIT = 17, 16

            def list_end(direct=True):
                # watch list of f done: continue with the next trail literal, using the
                # prefetched trail literal and list head when available (directly, if no
                # move writes are pending: the new list may contain a just-moved clause)
                m.d.sync += [qhead.eq(qhead + 1), pf_state.eq(0)]
                with m.If(pf_state == 3):
                    m.d.sync += [f.eq(pf_lit ^ 1), prev.eq(NULL), cur.eq(pf_head)]
                    if direct:
                        with m.If(~qbusy & (pf_head != NULL)):
                            pla = Signal(18)
                            m.d.comb += pla.eq(pf_head[1:] + Mux(pf_head[0], 3, 1))
                            st_read2(pla, pf_head[1:] + Mux(pf_head[0], 2, 4))
                            issue_pos23(pf_head[1:])
                            m.d.sync += [c.eq(pf_head[1:]), s.eq(pf_head[0]), lpar.eq(pla[0]),
                                         posv.eq(b_free)]
                            m.next = "VB"
                        with m.Else():
                            m.next = "P3"
                    else:
                        m.next = "P3"
                with m.Else():
                    m.next = "PROP"

            def issue_pos23(cc):
                # read positions 2 (c+5) and 3 (c+6) on port B; usable iff b_free
                x = Signal(18)
                m.d.comb += [x.eq(cc + 5), breq.eq(1)]
                with m.If(x[0]):
                    m.d.comb += [wO.raddr.eq(x[1:]), wE.raddr.eq((cc + 6)[1:])]
                with m.Else():
                    m.d.comb += [wE.raddr.eq(x[1:]), wO.raddr.eq((cc + 6)[1:])]

            def start_visit(ptr, direct=True):
                p = Signal(PB)
                m.d.comb += p.eq(ptr)
                m.d.sync += [cur.eq(p), c.eq(p[1:]), s.eq(p[0])]
                with m.If(p == NULL):
                    list_end(direct)
                with m.Else():
                    la = Signal(18)
                    m.d.comb += la.eq(p[1:] + Mux(p[0], 3, 1))
                    st_read2(la, p[1:] + Mux(p[0], 2, 4))
                    issue_pos23(p[1:])
                    m.d.sync += [lpar.eq(la[0]), posv.eq(b_free)]
                    m.next = "VB"

            def imply_and_continue():
                assign(other, c, dl)
                m.d.sync += [props.eq(props + 1), prev.eq(cur)]
                start_visit(nxt)

            def nonfalse(vv, w):
                return ~vv[0] | (vv[1] ^ w[0])

            with m.State("PROP"):
                m.d.sync += pf_state.eq(0)
                with m.If(qbusy):
                    pass
                with m.Elif(qhead == trail_sz):
                    m.next = "RC"
                with m.Else():
                    m.d.comb += tr_r.addr.eq(qhead)
                    m.next = "P1"
            with m.State("P1"):
                m.d.sync += [f.eq(tr_r.data ^ 1), prev.eq(NULL)]
                m.d.comb += hd_r.addr.eq(tr_r.data ^ 1)
                m.next = "P2"
            with m.State("P2"):
                m.d.sync += cur.eq(hd)          # registered: no BRAM -> adder -> BRAM path
                m.next = "P3"
            with m.State("P3"):
                with m.If(~qbusy):              # queued writes of a move must land first
                    start_visit(cur)
            def do_move(Lx, lposx, lendx):
                # replacement Lx at position lposx: Lx -> slot s, f -> lposx; c leaves the
                # list of f and is pushed on the list of Lx. All store writes are queued.
                Lq = Signal(LB)
                m.d.comb += Lq.eq(Lx)
                plink = Signal(18)
                m.d.comb += plink.eq(prev[1:] + Mux(prev[0], 3, 1))
                items = [
                    (c + Mux(s, 3, 1), C(0, 18), C(1, 1), 1),     # link: data = old head[L]
                    (c + Mux(s, 4, 2), Lq, C(1, 1), 0),
                    (c + 3 + lposx, Cat(f, C(0, 4), lendx), C(1, 1), 0),
                    (plink, nxt, prev != NULL, 0),
                ]
                isig = []
                for (ad, da, va, hh) in items:
                    sa_ = Signal(18)
                    sd_ = Signal(18)
                    sv_ = Signal()
                    m.d.comb += [sa_.eq(ad), sd_.eq(da), sv_.eq(va)]
                    isig.append((sa_, sd_, sv_, hh))
                for b, q in enumerate(queues):
                    inb = [iv & (ia[0] == b) for (ia, idd, iv, hh) in isig]
                    pos = []
                    acc = C(0, 3)
                    for x in inb:
                        pos.append(acc)
                        acc = acc + x
                    for kk in range(3):
                        for (ia, idd, iv, hh), x, ps in zip(isig, inb, pos):
                            with m.If(x & (ps == kk)):
                                m.d.comb += [q.pa[kk].eq(ia[1:]), q.pd[kk].eq(idd),
                                             q.pv[kk].eq(1), q.ph[kk].eq(hh)]
                m.d.comb += hd_r.addr.eq(Lq)    # old head[L] -> link word (patched next cycle)
                hd_write(Lq, cur)
                m.d.sync += [hqa.eq(f), hqd.eq(nxt), hqv.eq(prev == NULL), mv_patch.eq(1)]

            def sc_decide(cont, norepl=None, found=None):
                fa = a2v & nonfalse(vb_r.data, a2w)
                fb = b2v & nonfalse(vc_r.data, b2w)

                def to_r0(w, ps):
                    m.d.sync += [L.eq(w[:LB]), lpos.eq(ps), lend.eq(w[END_BIT])]
                    m.next = "R0"
                if found is None:
                    found = to_r0
                with m.If(fa):
                    found(a2w, p2pos)
                with m.Elif(fb):
                    found(b2w, p2pos + 1)
                with m.Elif(a2w[END_BIT] | (b2v & b2w[END_BIT])):
                    if norepl is None:
                        m.next = "NOREPL"
                    else:
                        norepl()
                with m.Else():
                    cont()

            with m.State("VB"):
                with m.If((pf_state == 0) & (qhead + 1 < trail_sz)):
                    m.d.comb += tr_r.addr.eq(qhead + 1)
                    m.d.sync += pf_state.eq(1)
                ow = Mux(lpar, dE, dO)
                m.d.sync += [nxt.eq(Mux(lpar, dO, dE)[:PB]), other.eq(ow[:LB]),
                             obin.eq(ow[BIN_BIT])]
                m.d.comb += vi_r.addr.eq(var(ow))
                qne = queues[0].v[0] | queues[1].v[0]
                m.d.comb += a_drain.eq(qne & posv)
                m.d.sync += p45v.eq(~qne)
                with m.If(posv):
                    # positions 2,3 arrived on port B: read their values now, and
                    # positions 4,5 on port A (unless port A drains the write FIFOs)
                    pa = Mux(c[0], dbE, dbO)
                    pb = Mux(c[0], dbO, dbE)
                    m.d.sync += [a2w.eq(pa), b2w.eq(pb), a2v.eq(1), b2v.eq(~pa[END_BIT]),
                                 p2pos.eq(2)]
                    m.d.comb += [vb_r.addr.eq(var(pa)), vc_r.addr.eq(var(pb))]
                    with m.If(~qne):
                        st_read2(c + 7, c + 8)
                with m.Else():
                    st_read2(c + 5, c + 6)
                m.next = "VC"
            with m.State("VC"):
                with m.If(pf_state == 1):
                    m.d.comb += hd_r.addr.eq(tr_r.data ^ 1)
                    m.d.sync += [pf_lit.eq(tr_r.data), pf_state.eq(2)]
                # words of positions 2 (bank ~c0) and 3 (bank c0)
                wa = Mux(c[0], dE, dO)
                wb = Mux(c[0], dO, dE)
                # always prefetch the next visit (addresses from registers only)
                nla = Signal(18)
                m.d.comb += nla.eq(nxt[1:] + Mux(nxt[0], 3, 1))
                st_read2(nla, nxt[1:] + Mux(nxt[0], 2, 4))
                issue_pos23(nxt[1:])
                m.d.comb += [vb_r.addr.eq(var(wa)), vc_r.addr.eq(var(wb))]

                def goto_next():
                    m.d.sync += [prev.eq(cur), cur.eq(nxt), c.eq(nxt[1:]), s.eq(nxt[0]),
                                 lpar.eq(nla[0]), posv.eq(b_free)]
                    with m.If(nxt == NULL):
                        list_end()
                    with m.Else():
                        m.next = "VB"

                with m.If(lit_true(other)):
                    goto_next()
                with m.Elif(obin):
                    with m.If(~v_assigned):
                        assign(other, c, dl)
                        m.d.sync += props.eq(props + 1)
                        goto_next()
                    with m.Else():
                        m.next = "CONFL"
                with m.Elif(posv):
                    # values of positions 2,3 are here already
                    def cont_scan():
                        m.d.sync += ounas.eq(~v_assigned)
                        with m.If(p45v):
                            m.d.sync += [a2w.eq(wa), b2w.eq(wb), b2v.eq(~wa[END_BIT]),
                                         p2pos.eq(4), sb.eq(6)]
                            m.next = "SC0"
                        with m.Else():
                            m.d.sync += sb.eq(4)
                            m.next = "SCX"

                    def norepl_inline():
                        with m.If(~v_assigned):
                            assign(other, c, dl)
                            m.d.sync += props.eq(props + 1)
                            goto_next()
                        with m.Else():
                            m.next = "CONFL"
                    def move_inline(w, ps):
                        # replacement at position 2/3: do the move here if the write
                        # FIFOs have room (else via R0) and continue with nxt
                        with m.If(qroom):
                            do_move(w[:LB], ps, w[END_BIT])
                            m.d.sync += [cur.eq(nxt), c.eq(nxt[1:]), s.eq(nxt[0]),
                                         lpar.eq(nla[0]), posv.eq(b_free)]
                            with m.If(pf_state == 1):
                                m.d.sync += pf_state.eq(0)      # head port used by the move
                            with m.If(nxt == NULL):
                                list_end(direct=False)
                            with m.Else():
                                m.next = "VB"
                        with m.Else():
                            m.d.sync += [L.eq(w[:LB]), lpos.eq(ps), lend.eq(w[END_BIT])]
                            m.next = "R0"
                    sc_decide(cont_scan, norepl_inline, move_inline)
                with m.Else():
                    m.d.sync += [ounas.eq(~v_assigned), a2w.eq(wa), b2w.eq(wb), a2v.eq(1),
                                 b2v.eq(~wa[END_BIT]), p2pos.eq(2), sb.eq(4)]
                    m.next = "SC0"

            with m.State("SC0"):
                st_read2(c + 3 + sb, c + 4 + sb)

                def c0():
                    m.next = "SCW"
                sc_decide(c0)
            with m.State("SCX"):
                st_read2(c + 3 + sb, c + 4 + sb)
                m.next = "SCW"
            with m.State("SCW"):
                w1a = Mux(c[0], dE, dO)
                w1b = Mux(c[0], dO, dE)
                m.d.sync += [a2w.eq(w1a), b2w.eq(w1b), b2v.eq(~w1a[END_BIT]), p2pos.eq(sb),
                             j.eq(sb + 4)]
                m.d.comb += [vb_r.addr.eq(var(w1a)), vc_r.addr.eq(var(w1b))]
                st_read2(c + 5 + sb, c + 6 + sb)
                m.next = "SC"
            with m.State("SC"):
                w1a = Mux(c[0], dE, dO)
                w1b = Mux(c[0], dO, dE)
                m.d.comb += [vb_r.addr.eq(var(w1a)), vc_r.addr.eq(var(w1b))]
                st_read2(c + 3 + j, c + 4 + j)

                def c1():
                    m.d.sync += [a2w.eq(w1a), b2w.eq(w1b), b2v.eq(~w1a[END_BIT]),
                                 p2pos.eq(j - 2), j.eq(j + 2)]
                sc_decide(c1)
            with m.State("NOREPL"):
                with m.If(ounas):
                    imply_and_continue()
                with m.Else():
                    m.next = "CONFL"
            # ---- replacement found: L at position lpos moves to slot s, f to lpos ----
            # All writes of the move are queued here (they drain over the next 1-3 cycles
            # through port B of each bank) and the next visit starts.
            with m.State("R0"):
                with m.If(qroom):
                    do_move(L, lpos, lend)
                    start_visit(nxt, direct=False)

            # ======== conflict analysis ========
            with m.State("CONFL"):
                m.d.sync += pf_state.eq(0)
                with m.If(qbusy):
                    pass
                with m.Elif(dl == 0):
                    m.d.sync += result.eq(2)
                    m.next = "DONE"
                with m.Else():
                    m.d.sync += [conflicts.eq(conflicts + 1), since.eq(since + 1),

                                 pathc.eq(0), lcnt.eq(1), maxlvl.eq(0), maxidx.eq(1),
                                 first.eq(1), idx.eq(trail_sz - 1), multi.eq(0)]
                    m.next = "AN0"
            # Literal loop: AN3 handles literal i (and prefetches literal i+1 plus the
            # var's seen/level/VMTF links), AN4 resolves it and does the first half of
            # the VMTF bump, B2 the second half. ~2 cycles/literal, +1 per bump.
            with m.State("AN0"):
                m.d.comb += st_r.addr.eq(c)
                m.next = "AN1"
            with m.State("AN1"):
                m.d.sync += [ln.eq(sd[:VB]), i.eq(1), use_reg.eq(0)]
                with m.If(sd[LEARNED_BIT]):
                    st_write(c, sd | (1 << USED_BIT))
                m.d.comb += st_r.addr.eq(c + 2)
                m.next = "AN3"
            with m.State("AN3"):
                lw = Mux(use_reg, nlw, sd)
                m.d.sync += [alit.eq(lw[:LB]), aproc.eq(first | (var(lw) != var(plit))),
                             nl_v.eq(i < ln), i.eq(i + 1)]
                m.d.comb += [vi_r.addr.eq(var(lw)), sn_r.addr.eq(var(lw)),
                             pv_r.addr.eq(var(lw)), nx_r.addr.eq(var(lw)),
                             st_r.addr.eq(c + 3 + i)]
                m.next = "AN4"

            def an_dispatch():
                with m.If(nl_v):
                    m.next = "AN3"
                with m.Else():
                    m.d.sync += [ri.eq(idx), w1v.eq(0), w2v.eq(0)]
                    m.next = "AW"

            def stamp_bump(v):
                m.d.comb += [sp_w.addr.eq(v), sp_w.data.eq(ctr + 1), sp_w.en.eq(1)]
                m.d.sync += ctr.eq(ctr + 1)
                with m.If(v == search):
                    m.d.sync += search_stamp.eq(ctr + 1)

            with m.State("AN4"):
                m.d.sync += [nlw.eq(sd), use_reg.eq(1)]
                with m.If(aproc & ~sn_r.data & (v_level != 0)):
                    m.d.comb += [sn_w.addr.eq(var(alit)), sn_w.data.eq(1), sn_w.en.eq(1)]
                    with m.If(v_level == dl):
                        m.d.sync += pathc.eq(pathc + 1)
                    with m.Else():
                        with m.If(top + 3 + lcnt < D):
                            st_write(top + 3 + lcnt, alit)
                        m.d.sync += [lcnt.eq(lcnt + 1), lastlit.eq(alit)]
                        with m.If(v_level > maxlvl):
                            m.d.sync += [maxlvl.eq(v_level), maxidx.eq(lcnt), maxlit.eq(alit)]
                        with m.If(lcnt == 1):
                            m.d.sync += [buf1.eq(alit), lvl1.eq(v_level)]
                        with m.Elif(v_level != lvl1):
                            m.d.sync += multi.eq(1)
                    # VMTF bump (move var to last), first half
                    bvar = var(alit)
                    m.d.sync += bv.eq(bvar)
                    with m.If(bvar == vlast):
                        stamp_bump(bvar)
                        with m.If(ctr + 1 == SMAX):
                            m.next = "RN0"
                        with m.Else():
                            an_dispatch()
                    with m.Else():
                        pd, nd = pv_r.data, nx_r.data
                        with m.If(pd != 0):
                            m.d.comb += [nx_w.addr.eq(pd), nx_w.data.eq(nd), nx_w.en.eq(1)]
                        with m.Else():
                            m.d.sync += vfirst.eq(nd)
                        m.d.comb += [pv_w.addr.eq(nd), pv_w.data.eq(pd), pv_w.en.eq(1)]
                        m.next = "B2"
                with m.Else():
                    an_dispatch()
            with m.State("B2"):
                # next[last] stays stale: the queue is only walked forward up to vlast
                m.d.comb += [pv_w.addr.eq(bv), pv_w.data.eq(vlast), pv_w.en.eq(1),
                             nx_w.addr.eq(vlast), nx_w.data.eq(bv), nx_w.en.eq(1)]
                m.d.sync += vlast.eq(bv)
                stamp_bump(bv)
                with m.If(ctr + 1 == SMAX):
                    m.next = "RN0"
                with m.Else():
                    an_dispatch()
            # ---- stamp renumbering (order preserving), first .. vlast ----
            with m.State("RN0"):
                m.d.sync += [rv.eq(vfirst), k.eq(1)]
                m.next = "RN1"
            with m.State("RN1"):
                m.d.comb += [sp_w.addr.eq(rv), sp_w.data.eq(k), sp_w.en.eq(1),
                             nx_r.addr.eq(rv)]
                with m.If(rv == search):
                    m.d.sync += search_stamp.eq(k)
                m.d.sync += k.eq(k + 1)
                with m.If(rv == vlast):
                    m.d.sync += ctr.eq(k)
                    an_dispatch()
                with m.Else():
                    m.next = "RN2"
            with m.State("RN2"):
                m.d.sync += rv.eq(nx_r.data)
                m.next = "RN1"

            # ---- trail walk to the next seen literal: 1 entry/cycle pipeline ----
            with m.State("AW"):
                m.d.comb += tr_r.addr.eq(ri)
                m.d.sync += [ri.eq(ri - 1), w1v.eq(1), w1idx.eq(ri)]
                # stage 1: trail literal -> seen, reason
                m.d.comb += [sn_r.addr.eq(var(tr_r.data)), rs_r.addr.eq(var(tr_r.data))]
                m.d.sync += [w2v.eq(w1v), w2lit.eq(tr_r.data), w2idx.eq(w1idx)]
                # stage 2
                with m.If(w2v & sn_r.data):
                    m.d.sync += [plit.eq(w2lit), first.eq(0), idx.eq(w2idx - 1),
                                 c.eq(rs_r.data)]
                    m.d.comb += [sn_w.addr.eq(var(w2lit)), sn_w.data.eq(0), sn_w.en.eq(1)]
                    with m.If(pathc == 1):
                        m.d.sync += uip.eq(w2lit ^ 1)
                        m.next = "AF0"
                    with m.Else():
                        m.d.sync += pathc.eq(pathc - 1)
                        m.next = "AN0"

            # ---- finish: write learned clause, clear seen, attach ----
            with m.State("AF0"):
                with m.If(lcnt == 1):
                    m.d.sync += [target.eq(0), bt_ret.eq(RET_UNIT)]
                    m.next = "BT0"
                with m.Else():
                    # does not fit below LIM: emergency reduce (algorithm.md section 4)
                    m.d.sync += emerg.eq(top + 3 + lcnt > LIM)
                    st_write(top + 2, uip)
                    m.next = "AF1"
            with m.State("AF1"):
                st_write(top + 4, maxlit)
                m.next = "AF2"
            with m.State("AF2"):
                st_write(top + 3 + maxidx, buf1)
                m.next = "AF2B"
            with m.State("AF2B"):
                # END flag on the last position (BIN on both if binary)
                is_bin = lcnt == 2
                last = Mux(maxidx == lcnt - 1, buf1, lastlit)
                st_write(top + 2 + lcnt, Cat(last, C(0, 3), is_bin, C(1, 1)))
                m.next = "AF2C"
            with m.State("AF2C"):
                with m.If(lcnt == 2):
                    st_write(top + 2, Cat(uip, C(0, 3), C(1, 1)))
                m.next = "AF3"
            with m.State("AF3"):
                st_write(top, Cat(lcnt[:VB], C(1, 1), ~multi))
                m.d.sync += k.eq(1)
                m.next = "CS0"
            with m.State("CS0"):
                with m.If((k == lcnt) & emerg):
                    m.d.sync += [target.eq(0), bt_ret.eq(RET_REDUCE)]
                    m.next = "BT0"
                with m.Elif(k == lcnt):
                    m.d.comb += hd_r.addr.eq(uip)
                    m.next = "AL1"
                with m.Else():
                    m.d.comb += st_r.addr.eq(top + 3 + k)
                    m.d.sync += k.eq(k + 1)
                    m.next = "CS1"
            with m.State("CS1"):
                m.d.comb += [sn_w.addr.eq(var(sd)), sn_w.data.eq(0), sn_w.en.eq(1)]
                m.next = "CS0"
            with m.State("AL1"):
                st_write(top + 1, hd)
                hd_write(uip, Cat(C(0, 1), top[:AB]))
                m.d.comb += hd_r.addr.eq(maxlit)
                m.next = "AL2"
            with m.State("AL2"):
                st_write(top + 3, hd)
                hd_write(maxlit, Cat(C(1, 1), top[:AB]))
                m.d.sync += [lc.eq(top), top.eq(top + 3 + lcnt), target.eq(maxlvl),
                             bt_ret.eq(RET_LEARN), nl.eq(nl + 1), lsr.eq(lsr + 1)]
                m.next = "BT0"

            # ======== backtrack to `target` ========
            # 1 pop/cycle pipeline: issue trail[bri] -> vinfo/stamp -> check & unassign
            with m.State("BT0"):
                m.d.sync += [bri.eq(trail_sz - 1), w1v.eq(0), w2v.eq(0)]
                with m.If(trail_sz == 0):
                    m.next = "BTDONE"
                with m.Else():
                    m.next = "BTP"
            with m.State("BTP"):
                m.d.comb += tr_r.addr.eq(bri)
                m.d.sync += [bri.eq(bri - 1), w1v.eq(~bri[-1]), w1idx.eq(bri)]
                m.d.comb += [vi_r.addr.eq(var(tr_r.data)), sp_r.addr.eq(var(tr_r.data))]
                m.d.sync += [w2v.eq(w1v), w2lit.eq(tr_r.data), w2idx.eq(w1idx)]
                with m.If(w2v):
                    with m.If(v_level <= target):
                        m.next = "BTDONE"
                    with m.Else():
                        m.d.comb += [vi_w.addr.eq(var(w2lit)), vi_w.data.eq(0), vi_w.en.eq(1),
                                     ph_w.addr.eq(var(w2lit)), ph_w.data.eq(v_value),
                                     ph_w.en.eq(1)]
                        with m.If(sp_r.data > search_stamp):
                            m.d.sync += [search.eq(var(w2lit)), search_stamp.eq(sp_r.data)]
                        m.d.sync += trail_sz.eq(w2idx)
                        with m.If(w2idx == 0):
                            m.next = "BTDONE"
            with m.State("BTDONE"):
                m.d.sync += [qhead.eq(trail_sz), dl.eq(target)]
                with m.Switch(bt_ret):
                    with m.Case(RET_LEARN):
                        assign(uip, lc, target)
                        m.next = "PROP"
                    with m.Case(RET_UNIT):
                        assign(uip, 0, 0)
                        m.next = "PROP"
                    with m.Case(RET_RESTART):
                        m.next = "RDC"
                    with m.Default():
                        m.next = "GC0"

            # ======== restart check ========
            with m.State("RC"):
                with m.If(since >= Cat(C(0, self.luby_shift), lv)):
                    m.d.sync += [since.eq(0), target.eq(0), bt_ret.eq(RET_RESTART)]
                    with m.If((lu & (~lu + 1)) == lv):
                        m.d.sync += [lu.eq(lu + 1), lv.eq(1)]
                    with m.Else():
                        m.d.sync += lv.eq(lv << 1)
                    m.next = "BT0"
                with m.Else():
                    m.next = "RDC"
            with m.State("RDC"):
                with m.If(lsr >= rlimit):
                    m.d.sync += [target.eq(0), bt_ret.eq(RET_REDUCE)]
                    m.next = "BT0"
                with m.Else():
                    m.next = "DS"

            # ======== reduce: compact the store, then rebuild watches ========
            with m.State("GC0"):
                m.d.sync += [src.eq(0), dst.eq(0), li.eq(0), nlk.eq(0), moved.eq(0)]
                m.next = "GH"
            with m.State("GH"):
                with m.If((src >= top) & emerg & ~moved):
                    # emergency: append the pending learned clause (at old top)
                    with m.If(dst + 3 + lcnt > LIM):
                        m.d.sync += [result.eq(0), info.eq(INFO_STORE_FULL)]
                        m.next = "DONE"
                    with m.Else():
                        m.d.sync += [moved.eq(1), ln.eq(lcnt), k.eq(0), p1v.eq(0),
                                     nlk.eq(nlk + 1)]
                        m.next = "GCP"
                with m.Elif(src >= top):
                    m.d.sync += [top.eq(dst), nl.eq(nlk), lsr.eq(emerg),
                                 rlimit.eq(rlimit + self.reduce_inc), i.eq(0),
                                 self.reduces.eq(self.reduces + 1)]
                    m.next = "GZ"
                with m.Else():
                    m.d.comb += st_r.addr.eq(src)
                    m.next = "GH1"
            with m.State("GH1"):
                m.d.sync += [hdr.eq(sd), ln.eq(sd[:VB]), i.eq(0), p1v.eq(0), p2v.eq(0),
                             sat.eq(0)]
                m.next = "GS"
            with m.State("GS"):
                issue = i < ln
                m.d.comb += st_r.addr.eq(Mux(i == 0, src + 2, src + 3 + i))
                with m.If(issue):
                    m.d.sync += i.eq(i + 1)
                m.d.sync += p1v.eq(issue)
                m.d.comb += vi_r.addr.eq(var(sd))
                m.d.sync += [p2v.eq(p1v), p2lit.eq(sd[:LB])]
                with m.If(p2v & lit_true(p2lit)):
                    m.d.sync += sat.eq(1)
                with m.If(~issue & ~p1v & ~p2v):
                    m.next = "GK"
            with m.State("GK"):
                learned = hdr[LEARNED_BIT]
                keep = ~sat & (~learned | (hdr[GLUE_BIT] & hdr[USED_BIT]) | (li >= (nl >> 1)))
                with m.If(learned):
                    m.d.sync += li.eq(li + 1)
                with m.If(keep):
                    with m.If(learned):
                        m.d.sync += nlk.eq(nlk + 1)
                    m.d.sync += [k.eq(0), p1v.eq(0)]
                    m.next = "GCP"
                with m.Else():
                    m.d.sync += src.eq(src + 3 + ln)
                    m.next = "GH"
            with m.State("GCP"):
                issue = k < ln + 3
                m.d.comb += st_r.addr.eq(src + k)
                with m.If(issue):
                    m.d.sync += k.eq(k + 1)
                m.d.sync += [p1v.eq(issue), p1pos.eq(k)]
                with m.If(p1v):
                    with m.If(p1pos == 0):
                        st_write(dst, sd & ~(1 << USED_BIT))
                    with m.Else():
                        st_write(dst + p1pos, sd)
                with m.If(~issue & ~p1v):
                    m.d.sync += [src.eq(src + 3 + ln), dst.eq(dst + 3 + ln)]
                    m.next = "GH"
            with m.State("GZ"):
                hd_write(i, NULL)
                m.d.sync += i.eq(i + 1)
                with m.If(i == Cat(C(1, 1), nv)):
                    m.d.sync += [c.eq(0), gc_attach.eq(1)]
                    m.next = "AT0"

            # ======== decide ========
            with m.State("DS"):
                m.d.sync += dv.eq(search)
                m.next = "D0"
            with m.State("D0"):
                with m.If(dv == 0):
                    m.d.sync += result.eq(1)
                    m.next = "DONE"
                with m.Else():
                    m.d.comb += [vi_r.addr.eq(dv), pv_r.addr.eq(dv), sp_r.addr.eq(dv),
                                 ph_r.addr.eq(dv)]
                    m.next = "D1"
            with m.State("D1"):
                with m.If(v_assigned):
                    m.d.sync += dv.eq(pv_r.data)
                    m.next = "D0"
                with m.Else():
                    m.d.sync += [search.eq(dv), search_stamp.eq(sp_r.data),
                                 decisions.eq(decisions + 1), dl.eq(dl + 1)]
                    assign(Cat(~ph_r.data, dv), 0, dl + 1)
                    m.next = "PROP"

            # ======== results ========
            with m.State("DONE"):
                m.d.comb += [self.done.eq(1), vi_r.addr.eq(self.model_addr[:VB] + 1)]
            with m.State("REJECT"):
                m.d.comb += self.rejected.eq(1)

        m.d.comb += [self.model_val.eq(v_value), self.state_dbg.eq(fsm.state)]
        self.dbg = dict(L=L, f=f, other=other, posv=posv, c=c, lpos=lpos, a2w=a2w, b2w=b2w, s=s, top=top, lcnt=lcnt, maxidx=maxidx, buf1=buf1, maxlit=maxlit, lastlit=lastlit, uip=uip, alit=alit, tr_we=tr_w.en, tr_wd=tr_w.data, rs_wd=rs_w.data)
        return m


class Solver(Elaboratable):
    # Largest instance we can hold (the store may still overflow -> REJECTED).
    max_vars = NVAR - 4      # learned-clause scratch above `limit` holds nvars + 3 words
    max_clauses = 16384
    max_lits = 60000

    def __init__(self, **params):
        # From the shell.
        self.start = Signal()
        self.abort = Signal()
        self.nvars = Signal(32)
        self.nclauses = Signal(32)
        self.nlits = Signal(32)
        self.load_valid = Signal()
        self.load_data = Signal(signed(32))
        self.model_addr = Signal(32)
        # To the shell.
        self.idle = Signal()
        self.load_ready = Signal()
        self.done = Signal()
        self.rejected = Signal()
        self.result = Signal(2)
        self.info = Signal(32)
        self.model_val = Signal()
        self.core = Core(**params)

    def elaborate(self, platform):
        m = Module()
        core = self.core
        m.submodules.core = ResetInserter({"sync": self.abort})(core)
        m.d.comb += [
            core.start.eq(self.start & ~self.abort),
            core.nvars.eq(self.nvars),
            core.load_valid.eq(self.load_valid & ~self.abort),
            core.load_data.eq(self.load_data),
            core.model_addr.eq(self.model_addr),
            self.idle.eq(core.idle),
            self.load_ready.eq(core.load_ready),
            self.done.eq(core.done),
            self.rejected.eq(core.rejected),
            self.result.eq(core.result),
            self.info.eq(core.info),
            self.model_val.eq(core.model_val),
        ]
        return m
