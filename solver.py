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

from amaranth import Array, Cat, C, Const, Elaboratable, Module, Mux, Signal, signed
from amaranth.hdl import EnableInserter, ResetInserter
from amaranth.lib.memory import Memory

from store import StoreBank

VB = 11                 # variable index bits (max_vars 2047)
LB = VB + 1             # literal bits: lit = (var << 1) | neg
NVAR = 1 << VB
NLIT = 1 << LB
DEPTH = 57344           # clause store words (18 bit): 2 banks x 28K; STORE_WORDS 53248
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
INFO_SLS = 8          # SAT found by the SLS engine (sls.py); RESULT=1
INFO_XG = 16          # UNSAT proved by the XG pre-phase (XOR/GF(2) inconsistency)
INFO_AMO = 32         # UNSAT proved by the AMO pre-phase (pigeonhole counting)
INFO_EO = 64          # UNSAT proved by the EO pre-phase (exactly-one rows, GF(2))


def var(lit):
    return lit[1:LB]


class Core(Elaboratable):
    def __init__(self, depth=DEPTH, limit=DEPTH - 4096, load_slack=1024, luby_shift=8,
                 reduce_first=2000, reduce_inc=300, stamp_bits=16, prim=True, ema=True,
                 ema_min_since=50, ema_min_conflicts=4096, alt_depth=None, alt_limit=None,
                 xg=True, xg_cap=1 << 27, amo=True, eo=True):
        # xg: XOR detection + GF(2) elimination pre-phase (docs/xor.md); UNSAT or continue.
        # alt_depth/alt_limit: second store geometry used while `alt` is high (SLS-in-store
        # mode: the SLS owns the store words [alt_depth, depth), docs/sls.md)
        # ema: EMA restarts (algorithm.md G1, C model -G 1) instead of Luby; the two
        # ema_min_* thresholds are parameters only so that short simulations restart.
        # depth: physical store words. limit: STORE_WORDS of docs/algorithm.md; the
        # words above it are scratch for the learned clause being built (and hold
        # the unit clauses during load), so depth >= limit + max_vars + 4.
        self.depth = depth
        self.prim = prim        # True: clause store from DP16KD primitives (synthesis)
        self.limit = limit
        self.load_slack = load_slack
        self.luby_shift = luby_shift
        self.ema = ema
        self.ema_min_since = ema_min_since
        self.ema_min_conflicts = ema_min_conflicts
        self.alt_depth, self.alt_limit = alt_depth, alt_limit
        self.xg, self.xg_cap = xg, xg_cap
        self.amo = None
        if amo:
            from amo import AMO
            self.amo = AMO(vb=VB)       # pigeonhole pre-phase after XG (docs/amo.md)
        self.amo_res = Signal(3)        # 0 not run, 2 continue, 3 UNSAT (debug)
        self.eo = None
        if eo:
            from eo import EO
            self.eo = EO(vb=VB)         # exactly-one rows + GF(2) pre-phase after AMO
        self.eo_res = Signal(3)
        # XG debug: 0 not run, 1 disabled (no room), 2 continue, 3 UNSAT, 4 cycle cap
        self.xg_res = Signal(3)
        self.xg_cycles = Signal(32)
        self.xg_rows = Signal(16)
        self.alt = Signal()     # input, stable from before the load until abort
        n_ovr = 0 if alt_depth is None else (depth - alt_depth) // 2 // 2048
        assert alt_depth is None or (depth - alt_depth) % 4096 == 0 and \
            alt_depth - alt_limit == depth - limit
        self.banks = {nm: StoreBank(depth // 2, prim=prim, n_ovr=n_ovr)
                      for nm in ("store_even", "store_odd")}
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
            bk = self.banks[name]
            setattr(m.submodules, name, bk)
            r, w = _NS(), _NS()
            r.addr, r.data = Signal(AB - 1, name=name + "_ra"), bk.a_data
            w.addr, w.data, w.en = (Signal(AB - 1, name=name + "_wa"),
                                    Signal(18, name=name + "_wd"), Signal(name=name + "_we"))
            w.raddr = Signal(AB - 1, name=name + "_rba")     # port B read when not writing
            m.d.comb += [bk.a_addr.eq(r.addr), bk.b_addr.eq(Mux(w.en, w.addr, w.raddr)),
                         bk.b_wdata.eq(w.data), bk.b_we.eq(w.en)]
            return r, w, bk

        rE, wE, bankE = bank("store_even")
        rO, wO, bankO = bank("store_odd")
        hd_r, hd_w = mem("head", PB, NLIT)
        # {assigned, value, level, phase}: the saved phase lives in vinfo (phase is only
        # read for unassigned vars; assign writes phase = value, unassign keeps it)
        vi_r, vi_w = mem("vinfo", 3 + VB, NVAR)
        # two extra copies of {value, assigned} for the 2-literal/cycle scan
        vb_r, vb_w = mem("valB", 2, NVAR)
        vc_r, vc_w = mem("valC", 2, NVAR)
        for w in (vb_w, vc_w):
            m.d.comb += [w.addr.eq(vi_w.addr), w.data.eq(vi_w.data[:2]), w.en.eq(vi_w.en)]
        sn_r, sn_w = mem("seen", 1, NVAR)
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
        m.d.comb += b_free.eq(~wE.en & ~wO.en)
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
        ut_init = Signal()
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
        # restart_count: with EMA only `>= ema_min_since` matters -> saturating counter
        since = Signal(32 if not self.ema else range(self.ema_min_since + 1))
        # conflicts > ema_min_conflicts as a sticky flag (the 32-bit `conflicts` is a
        # test/debug statistic only, removed by synthesis)
        conf_cnt = Signal(range(self.ema_min_conflicts + 2))
        conf_big = Signal()
        m.d.comb += conf_big.eq(conf_cnt > self.ema_min_conflicts)
        lu = Signal(32, init=1)
        lv = Signal(24, init=1)

        # reduce
        lsr = Signal(32)                    # learned since reduce
        rlimit = Signal(32)                 # grows by reduce_inc on EVERY reduce incl. emergency (e234: 4123 reduces) -> keep 32 bits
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
        # LBD (G1): distinct levels of the non-UIP learned literals, up to 14 (lbd <= 15),
        # one pipeline stage behind AN4 (level registered, then compared with the set)
        NLV = 14
        lvset = [Signal(VB, name=f"lvset{q_}") for q_ in range(NLV)]
        lvn = Signal(range(NLV + 1))
        lq_v = Signal()
        lq_l = Signal(VB)
        ema_fast = Signal(20)
        ema_slow = Signal(20)
        m.d.sync += lq_v.eq(0)          # (AN4 sets it again)
        lv_hit = Signal()
        m.d.comb += lv_hit.eq(Cat(*[(lvset[q_] == lq_l) & (lvn > q_) for q_ in range(NLV)]).any())
        with m.If(lq_v & ~lv_hit & (lvn < NLV)):
            m.d.sync += lvn.eq(lvn + 1)
            for q_ in range(NLV):
                with m.If(lvn == q_):
                    m.d.sync += lvset[q_].eq(lq_l)
        if self.alt_depth is None:
            LIM = self.limit
        else:
            # registered (alt is stable from the size writes until abort; the load starts
            # many cycles later): keeps the header compare out of the store address paths
            LIM = Signal(18, init=self.limit)
            m.d.sync += LIM.eq(Mux(self.alt, self.alt_limit, self.limit))
            D = Signal(18, init=self.depth)
            m.d.sync += D.eq(Mux(self.alt, self.alt_depth, self.depth))
            for bk in self.banks.values():
                m.d.comb += bk.ovr.eq(self.alt)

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
            lv_ = Signal(VB)
            m.d.comb += lv_.eq(level)
            m.d.comb += [
                vi_w.addr.eq(var(lit)), vi_w.data.eq(Cat(C(1, 1), ~lit[0], lv_, ~lit[0])),
                vi_w.en.eq(1),
                rs_w.addr.eq(var(lit)), rs_w.data.eq(reason), rs_w.en.eq(1),
                tr_w.addr.eq(trail_sz), tr_w.data.eq(lit), tr_w.en.eq(1),
            ]
            m.d.sync += trail_sz.eq(trail_sz + 1)

        def lit_true(lit):    # uses vd for var(lit) read last cycle
            return v_assigned & (v_value ^ lit[0])

        # write queues for the BCP move (see state R0)
        qEa = [Signal(AB - 1, name=f"qEa{x}") for x in range(3)]
        qEd = [Signal(18, name=f"qEd{x}") for x in range(3)]
        qEv = [Signal(name=f"qEv{x}") for x in range(3)]
        qOa = [Signal(AB - 1, name=f"qOa{x}") for x in range(3)]
        qOd = [Signal(18, name=f"qOd{x}") for x in range(3)]
        qOv = [Signal(name=f"qOv{x}") for x in range(3)]
        qEh = [Signal(name=f"qEh{x}") for x in range(3)]
        qOh = [Signal(name=f"qOh{x}") for x in range(3)]
        hqa = Signal(LB)
        hqd = Signal(PB)
        hqv = Signal()
        qbusy = Signal()
        m.d.comb += qbusy.eq(qEv[0] | qOv[0] | hqv)
        for wport, qa, qd, qv, qh in ((wE, qEa, qEd, qEv, qEh), (wO, qOa, qOd, qOv, qOh)):
            with m.If(qv[0]):
                m.d.comb += [wport.addr.eq(qa[0]), wport.data.eq(Mux(qh[0], hd, qd[0])),
                             wport.en.eq(1)]
            m.d.sync += [qa[0].eq(qa[1]), qd[0].eq(qd[1]), qv[0].eq(qv[1]), qh[0].eq(qh[1]),
                         qa[1].eq(qa[2]), qd[1].eq(qd[2]), qv[1].eq(qv[2]), qh[1].eq(qh[2]),
                         qv[2].eq(0)]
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

        # posted learned-literal write from AN4 (see there)
        lw_pend = Signal()
        lw_addr = Signal(18)
        lw_data = Signal(LB)
        m.d.sync += lw_pend.eq(0)
        with m.If(lw_pend):
            st_write(lw_addr, lw_data)

        AFTER_XG = "AMO0" if self.amo is not None else ("EO0" if self.eo is not None else "INIT")
        if self.xg:
            XK = 7
            xc = Signal(18); xlen = Signal(VB + 1); xq = Signal(VB + 1)
            ncand = Signal(16); emask = Signal(16); e17 = Signal(21)
            xW = Signal(8); xS = Signal(21); mcnt = Signal(8)
            xF = Signal(18); xWR = Signal(18); alloc = Signal(18); xa = Signal(18)
            xu = Signal(18)
            sv = [Signal(VB, name=f"xsv{q_}") for q_ in range(XK)]
            sn = [Signal(name=f"xsn{q_}") for q_ in range(XK)]
            sc = Signal(4)
            hid = Signal(16); ea = Signal(18); xj = Signal(4)
            xh = Signal(VB); rw = Signal(8); pa = Signal(18); xt = Signal(16)
            found = Signal(); newh = Signal(VB); x0 = Signal(16); retu = Signal()
            xcyc = Signal(28); xact = Signal()
            moff = Signal(4); coff = Signal(5); vwd = Signal(VB - 4); vbt = Signal(4)
            hw = xh[4:]
            uteff = Signal(18)
            xr = Signal(18)             # store read data latched (sd of the previous cycle):
            m.d.sync += xr.eq(sd)       # every XG read-modify-write uses it (timing)
            # XG store writes are posted one cycle (registered address/data): the store port B
            # mux then sees one extra registered input instead of a dozen XG write sites
            xwe, xwa, xwd = Signal(), Signal(18), Signal(18)
            m.d.sync += xwe.eq(0)
            with m.If(xwe):
                st_write(xwa, xwd)

            def xwrite(addr, data):
                m.d.sync += [xwe.eq(1), xwa.eq(addr), xwd.eq(data)]
            m.d.comb += uteff.eq(Mux(ut > D - 1, D - 1, ut))
            with m.If(xact):
                m.d.sync += xcyc.eq(xcyc + 1)
            xcap = xcyc >= self.xg_cap
            m.d.comb += [self.xg_cycles.eq(xcyc)]

            # parity / pattern of the sorted clause (k = sc)
            kk = sc
            par = Signal()
            m.d.comb += par.eq(Cat(*[sn[q_] & (q_ < kk) for q_ in range(XK)]).xor())
            xidx = Signal(6)
            m.d.comb += xidx.eq(Cat(*[sn[q_] & (q_ + 1 < kk) for q_ in range(6)]))
            rhs = ~par
            # hash of the sorted var tuple
            acc = C(0, 16)
            for q_ in range(XK):
                acc = Cat(acc[11:], acc[:11]) ^ Mux(q_ < kk, sv[q_], 0)
            hsh = Signal(16)
            m.d.comb += hsh.eq(acc ^ kk)
            topv = Signal(VB)
            m.d.comb += topv.eq(Array(sv)[kk - 1])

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
                    if self.alt_depth is not None:
                        # unit area starts below the (mode-dependent) top; the first word
                        # of the stream is never a unit clause's terminator
                        with m.If(~ut_init):
                            m.d.sync += [ut.eq(D - 1), ut_init.eq(1)]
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
                        m.next = "XG0" if self.xg else ("AMO0" if self.amo is not None else "INIT")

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
                    st_write(fin_last, Cat(lastw, C(0, 16 - LB), fin_bin, C(1, 1)))
                m.next = "LD_FIN2"
            with m.State("LD_FIN2"):
                # position 0 lives at c+2 (layout: hdr, next0, lit0, next1, lit1, lit2..);
                # the load streamed it to c+3, which becomes next1 at attach
                with m.If(~ovf):
                    st_write(fin_first, Cat(firstlit, C(0, 16 - LB), fin_bin))
                m.next = "LD_IDLE"

            # ======== init per-variable state ========
            # ======== XG: XOR detection + GF(2) elimination pre-phase (docs/xor.md) ========
            # Scratch = store words [top, ut]: hash table (17 words/entry, E entries), pivot
            # flags F[h] (= pivot row address, 0 = none), work row WR, pivot rows (W words,
            # 16 bits/word, bit 0 = rhs, bit v = var v). Only UNSAT or continue; CDCL state
            # (registers, per-var memories, clause words) is not touched.
            if self.xg:
                def insert(v, n):
                    # sorted insert of (v, n) into sv/sn (k = sc entries, vars distinct)
                    lt = [(sc > q_) & (sv[q_] < v) for q_ in range(XK)]
                    for q_ in range(XK):
                        keep = lt[q_]
                        put = C(1, 1) if q_ == 0 else lt[q_ - 1]
                        with m.If(~keep):
                            with m.If(put):
                                m.d.sync += [sv[q_].eq(v), sn[q_].eq(n)]
                            with m.Else():
                                m.d.sync += [sv[q_].eq(sv[q_ - 1]), sn[q_].eq(sn[q_ - 1])]
                    m.d.sync += sc.eq(sc + 1)

                def xgo(nxt):
                    with m.If(xcap):
                        m.next = "XGIVE"
                    with m.Else():
                        m.next = nxt

                def next_clause():
                    m.d.sync += xc.eq(xc + 3 + xlen)
                    m.next = "XD0"

                with m.State("XG0"):
                    m.d.sync += [xc.eq(0), ncand.eq(0), xcyc.eq(0), xact.eq(1),
                                 self.xg_rows.eq(0)]
                    m.next = "XC0"
                # ---- count candidate clauses (2 <= len <= 7) ----
                with m.State("XC0"):
                    with m.If(xc >= top):
                        m.next = "XE0"
                    with m.Else():
                        m.d.comb += st_r.addr.eq(xc)
                        m.next = "XC1"
                with m.State("XC1"):
                    ln_ = sd[:VB]
                    with m.If((ln_ >= 2) & (ln_ <= XK)):
                        m.d.sync += ncand.eq(ncand + 1)
                    m.d.sync += xc.eq(xc + 3 + ln_)
                    xgo("XC0")
                # ---- sizes and fit test ----
                with m.State("XE0"):
                    eb = Signal(5)
                    for q_ in range(16):
                        with m.If(ncand[q_]):
                            m.d.comb += eb.eq(q_ + 1)
                    ee = C(1, 17) << eb
                    m.d.sync += [emask.eq(ee - 1), e17.eq((ee << 4) + ee),
                                 xW.eq((nv + 16) >> 4), xS.eq(0), mcnt.eq(0)]
                    m.next = "XE1"
                with m.State("XE1"):
                    # xS = (nv + 2) * W by repeated addition (W <= 128)
                    with m.If(mcnt == xW):
                        m.next = "XE2"
                    with m.Else():
                        m.d.sync += [xS.eq(xS + nv + 2), mcnt.eq(mcnt + 1)]
                with m.State("XE2"):
                    need = e17 + xS + nv + 1
                    avail = uteff + 1 - top
                    with m.If((nv == 0) | (need > avail)):
                        m.d.sync += [self.xg_res.eq(1), xact.eq(0)]
                        m.next = AFTER_XG
                    with m.Else():
                        m.d.sync += [xF.eq(top + e17), xWR.eq(top + e17 + nv + 1),
                                     alloc.eq(top + e17 + nv + 1 + xW), xa.eq(top)]
                        m.next = "XZ"
                with m.State("XZ"):
                    xwrite(xa, 0)
                    m.d.sync += xa.eq(xa + 1)
                    with m.If(xa + 1 == xWR):
                        m.d.sync += xu.eq(D - 1)
                        xgo("XU0")
                    with m.Else():
                        xgo("XZ")
                # ---- unit clauses -> rows ----
                with m.State("XU0"):
                    with m.If(xu <= uteff):
                        m.d.sync += xc.eq(0)
                        xgo("XD0")
                    with m.Else():
                        m.d.comb += st_r.addr.eq(xu)
                        m.next = "XU1"
                with m.State("XU1"):
                    m.d.sync += [sv[0].eq(var(sd)), sn[0].eq(sd[0]), sc.eq(1),
                                 xu.eq(xu - 1), retu.eq(1)]
                    m.next = "ROW0"
                # ---- detection pass over the stored clauses ----
                with m.State("XD0"):
                    with m.If(xc >= top):
                        m.d.sync += [self.xg_res.eq(2), xact.eq(0)]
                        m.next = AFTER_XG
                    with m.Else():
                        m.d.comb += st_r.addr.eq(xc)
                        xgo("XD1")
                with m.State("XD1"):
                    ln_ = sd[:VB]
                    m.d.sync += [xlen.eq(ln_), xq.eq(0), sc.eq(0)]
                    with m.If((ln_ >= 2) & (ln_ <= XK)):
                        m.next = "LR0"
                    with m.Else():
                        m.d.sync += xc.eq(xc + 3 + ln_)
                        m.next = "XD0"
                with m.State("LR0"):
                    m.d.comb += st_r.addr.eq(Mux(xq == 0, xc + 2, Mux(xq == 1, xc + 4, xc + 3 + xq)))
                    m.next = "LR1"
                with m.State("LR1"):
                    insert(var(sd), sd[0])
                    m.d.sync += xq.eq(xq + 1)
                    with m.If(xq + 1 == xlen):
                        m.next = "HS0"
                    with m.Else():
                        m.next = "LR0"
                with m.State("HS0"):
                    hm = Signal(16)
                    m.d.comb += hm.eq(hsh & emask)
                    m.d.sync += [hid.eq(hm), ea.eq(top + (hm << 4) + hm),
                                 moff.eq(7 + Cat(xidx[4:6], par)), coff.eq(15 + par)]
                    m.next = "HP0"

                def next_entry():
                    with m.If(hid == emask):
                        m.d.sync += [hid.eq(0), ea.eq(top)]
                    with m.Else():
                        m.d.sync += [hid.eq(hid + 1), ea.eq(ea + 17)]
                    xgo("HP0")

                with m.State("HP0"):
                    m.d.comb += st_r.addr.eq(ea)
                    m.next = "HP1"
                with m.State("HP1"):
                    w0 = Cat(sv[0], kk[:3])
                    with m.If(sd[VB:VB + 3] == 0):
                        m.d.sync += xj.eq(0)
                        m.next = "HI0"
                    with m.Elif(sd[:VB + 3] == w0):
                        m.d.sync += xj.eq(1)
                        m.next = "HC0"
                    with m.Else():
                        next_entry()
                with m.State("HC0"):
                    with m.If(xj == kk):
                        m.next = "MK0"
                    with m.Else():
                        m.d.comb += st_r.addr.eq(ea + xj)
                        m.next = "HC1"
                with m.State("HC1"):
                    with m.If(sd[:VB] == Array(sv)[xj]):
                        m.d.sync += xj.eq(xj + 1)
                        m.next = "HC0"
                    with m.Else():
                        next_entry()
                with m.State("HI0"):
                    xwrite(ea + xj, Mux(xj == 0, Cat(sv[0], kk[:3]), Array(sv)[xj]))
                    m.d.sync += xj.eq(xj + 1)
                    with m.If(xj + 1 == kk):
                        m.next = "MK0"
                with m.State("MK0"):
                    m.d.comb += st_r.addr.eq(ea + moff)
                    m.next = "MK1"
                with m.State("MK1"):
                    m.next = "MK2"
                with m.State("MK2"):
                    bit = Signal(16)
                    m.d.comb += bit.eq(C(1, 16) << xidx[:4])
                    with m.If((xr[:16] & bit) != 0):
                        next_clause()
                    with m.Else():
                        xwrite(ea + moff, xr[:16] | bit)
                        m.next = "CT0"
                with m.State("CT0"):
                    m.d.comb += st_r.addr.eq(ea + coff)
                    m.next = "CT1"
                with m.State("CT1"):
                    m.next = "CT2"
                with m.State("CT2"):
                    cnt1 = Signal(8)
                    m.d.comb += cnt1.eq(xr[:8] + 1)
                    xwrite(ea + coff, cnt1)
                    with m.If(cnt1 == (C(1, 8) << (kk - 1)[:3])):
                        m.d.sync += retu.eq(0)
                        m.next = "ROW0"
                    with m.Else():
                        next_clause()
                # ---- one row: build in WR, then reduce against the pivots ----
                with m.State("ROW0"):
                    m.d.sync += [xh.eq(topv), rw.eq(0), self.xg_rows.eq(self.xg_rows + 1)]
                    m.next = "RC0"
                with m.State("RC0"):
                    xwrite(xWR + rw, 0)
                    m.d.sync += rw.eq(rw + 1)
                    with m.If(rw == hw):
                        m.d.sync += xj.eq(0)
                        m.next = "RSW"
                    with m.Else():
                        xgo("RC0")
                with m.State("RS0"):
                    with m.If(xj == kk):
                        m.d.comb += st_r.addr.eq(xWR)
                        m.next = "RR1"
                    with m.Else():
                        m.d.comb += st_r.addr.eq(xWR + vwd)
                        m.next = "RS1"
                with m.State("RS1"):
                    m.next = "RS2"
                with m.State("RS2"):
                    xwrite(xWR + vwd, xr[:16] | (C(1, 16) << vbt))
                    m.d.sync += xj.eq(xj + 1)
                    m.next = "RSW"
                with m.State("RSW"):
                    # posted write of RC0/RS2 lands (RS0 may read it); var word/bit registered
                    vj = Array(sv)[xj]
                    m.d.sync += [vwd.eq(vj[4:]), vbt.eq(vj[:4])]
                    m.next = "RS0"
                with m.State("RR1"):
                    m.next = "RR2"
                with m.State("RR2"):
                    xwrite(xWR, xr[:16] | rhs)
                    m.next = "RED0"
                with m.State("RED0"):
                    m.d.comb += st_r.addr.eq(xF + xh)
                    xgo("RED1")
                with m.State("RED1"):
                    with m.If(sd[:16] == 0):
                        m.d.sync += rw.eq(0)
                        m.next = "CP0"
                    with m.Else():
                        m.d.sync += [pa.eq(sd[:16]), rw.eq(hw), found.eq(0), newh.eq(0)]
                        m.next = "X0"
                with m.State("CP0"):
                    m.d.comb += st_r.addr.eq(xWR + rw)
                    m.next = "CP1"
                with m.State("CP1"):
                    m.next = "CP2"
                with m.State("CP2"):
                    xwrite(alloc + rw, xr[:16])
                    m.d.sync += rw.eq(rw + 1)
                    with m.If(rw == hw):
                        m.next = "CPF"
                    with m.Else():
                        m.next = "CP0"
                with m.State("CPF"):
                    xwrite(xF + xh, alloc)
                    m.d.sync += alloc.eq(alloc + xW)
                    m.next = "ROWDONE"
                with m.State("X0"):
                    m.d.comb += st_r.addr.eq(xWR + rw)
                    xgo("X1")
                with m.State("X1"):
                    m.d.sync += xt.eq(sd[:16])
                    m.d.comb += st_r.addr.eq(pa + rw)
                    m.next = "X2"
                with m.State("X2"):
                    m.next = "X3"
                with m.State("X3"):
                    xx = Signal(16)
                    m.d.comb += xx.eq(xt ^ xr[:16])
                    xwrite(xWR + rw, xx)
                    msb = Signal(4)
                    for q_ in range(16):
                        with m.If(xx[q_]):
                            m.d.comb += msb.eq(q_)
                    with m.If(~found & (xx != 0)):
                        m.d.sync += [found.eq(1), newh.eq(Cat(msb, rw)[:VB])]
                    with m.If(rw == 0):
                        m.d.sync += x0.eq(xx)
                        m.next = "XF"
                    with m.Else():
                        m.d.sync += rw.eq(rw - 1)
                        m.next = "X0"
                with m.State("XF"):
                    with m.If(found & (newh != 0)):
                        m.d.sync += xh.eq(newh)
                        m.next = "RED0"
                    with m.Elif(x0[0]):
                        m.d.sync += [result.eq(2), info.eq(INFO_XG), self.xg_res.eq(3),
                                     xact.eq(0)]
                        m.next = "DONE"
                    with m.Else():
                        m.next = "ROWDONE"
                with m.State("ROWDONE"):
                    with m.If(retu):
                        xgo("XU0")
                    with m.Else():
                        next_clause()
                with m.State("XGIVE"):
                    m.d.sync += [self.xg_res.eq(4), xact.eq(0)]
                    m.next = AFTER_XG

            def pre_stage(mod, st0, st1, nxt, info_code, res_sig, extra=()):
                # A pre-phase module (amo.py / eo.py interface) computes its next store
                # address from the word just read (combinationally). To keep that out of the
                # store paths it runs at 1/3 rate behind registers: enabled cycle t ->
                # address/write registered -> store at t+1 -> read data registered at t+2 ->
                # the module's next enabled cycle t+3 sees it.
                en_ = Signal(name=f"{st0}_en")
                m.submodules[st0.lower()] = EnableInserter({"sync": en_})(mod)
                ph = Signal(2, name=f"{st0}_ph")
                ra, wa, wd, we, rd = (Signal(18, name=f"{st0}_ra"), Signal(18, name=f"{st0}_wa"),
                                      Signal(18, name=f"{st0}_wd"), Signal(name=f"{st0}_we"),
                                      Signal(18, name=f"{st0}_rd"))
                m.d.comb += [mod.nvars.eq(nv), mod.top.eq(top),
                             mod.ut.eq(Mux(ut > D - 1, D - 1, ut)), mod.rd_data.eq(rd)]
                m.d.comb += list(extra)
                with m.State(st0):
                    m.d.comb += [mod.start.eq(1), en_.eq(1)]
                    m.d.sync += ph.eq(1)
                    m.next = st1
                with m.State(st1):
                    m.d.comb += en_.eq(ph == 0)
                    m.d.sync += ph.eq(Mux(ph == 2, 0, ph + 1))
                    with m.If(ph == 0):
                        m.d.sync += [ra.eq(mod.rd_addr), wa.eq(mod.wr_addr),
                                     wd.eq(mod.wr_data), we.eq(mod.wr_en)]
                    with m.Else():
                        m.d.sync += we.eq(0)
                    with m.If(ph == 1):
                        m.d.comb += st_r.addr.eq(ra)
                        with m.If(we):
                            st_write(wa, wd)
                    with m.If(ph == 2):
                        m.d.sync += rd.eq(sd)
                    with m.If((ph == 0) & mod.done):
                        with m.If(mod.unsat):
                            m.d.sync += [result.eq(2), info.eq(info_code), res_sig.eq(3)]
                            m.next = "DONE"
                        with m.Else():
                            m.d.sync += res_sig.eq(2)
                            m.next = nxt

            AFTER_AMO = "EO0" if self.eo is not None else "INIT"
            if self.amo is not None:
                pre_stage(self.amo, "AMO0", "AMO1", AFTER_AMO, INFO_AMO, self.amo_res)
            if self.eo is not None:
                pre_stage(self.eo, "EO0", "EO1", "INIT", INFO_EO, self.eo_res,
                          extra=[self.eo.dtop.eq(D - 1)])
            with m.State("INIT"):
                v = i[1:VB + 1]
                hd_write(i, NULL)
                with m.If(~i[0]):
                    m.d.comb += [
                        vi_w.addr.eq(v), vi_w.data.eq(0), vi_w.en.eq(1),
                        sn_w.addr.eq(v), sn_w.data.eq(0), sn_w.en.eq(1),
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

            def list_end():
                # watch list of f done: continue with the next trail literal, using the
                # prefetched trail literal and list head when available
                m.d.sync += [qhead.eq(qhead + 1), pf_state.eq(0)]
                with m.If(pf_state == 3):
                    m.d.sync += [f.eq(pf_lit ^ 1), prev.eq(NULL), cur.eq(pf_head)]
                    m.next = "P3"
                with m.Else():
                    m.next = "PROP"

            def issue_pos23(cc):
                # read positions 2 (c+5) and 3 (c+6) on port B; usable iff b_free
                x = Signal(18)
                m.d.comb += x.eq(cc + 5)
                with m.If(x[0]):
                    m.d.comb += [wO.raddr.eq(x[1:]), wE.raddr.eq((cc + 6)[1:])]
                with m.Else():
                    m.d.comb += [wE.raddr.eq(x[1:]), wO.raddr.eq((cc + 6)[1:])]

            def start_visit(ptr):
                p = Signal(PB)
                m.d.comb += p.eq(ptr)
                m.d.sync += [cur.eq(p), c.eq(p[1:]), s.eq(p[0])]
                with m.If(p == NULL):
                    list_end()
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
            def sc_decide(cont, norepl=None):
                fa = a2v & nonfalse(vb_r.data, a2w)
                fb = b2v & nonfalse(vc_r.data, b2w)
                with m.If(fa):
                    m.d.sync += [L.eq(a2w[:LB]), lpos.eq(p2pos), lend.eq(a2w[END_BIT])]
                    m.next = "R0"
                with m.Elif(fb):
                    m.d.sync += [L.eq(b2w[:LB]), lpos.eq(p2pos + 1), lend.eq(b2w[END_BIT])]
                    m.next = "R0"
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
                with m.If(posv):
                    # positions 2,3 arrived on port B: read their values now, and
                    # positions 4,5 on port A
                    pa = Mux(c[0], dbE, dbO)
                    pb = Mux(c[0], dbO, dbE)
                    m.d.sync += [a2w.eq(pa), b2w.eq(pb), a2v.eq(1), b2v.eq(~pa[END_BIT]),
                                 p2pos.eq(2)]
                    m.d.comb += [vb_r.addr.eq(var(pa)), vc_r.addr.eq(var(pb))]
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
                        m.d.sync += [a2w.eq(wa), b2w.eq(wb), b2v.eq(~wa[END_BIT]), p2pos.eq(4),
                                     sb.eq(6), ounas.eq(~v_assigned)]
                        m.next = "SC0"

                    def norepl_inline():
                        with m.If(~v_assigned):
                            assign(other, c, dl)
                            m.d.sync += props.eq(props + 1)
                            goto_next()
                        with m.Else():
                            m.next = "CONFL"
                    sc_decide(cont_scan, norepl_inline)
                with m.Else():
                    m.d.sync += [ounas.eq(~v_assigned), a2w.eq(wa), b2w.eq(wb), a2v.eq(1),
                                 b2v.eq(~wa[END_BIT]), p2pos.eq(2), sb.eq(4)]
                    m.next = "SC0"

            with m.State("SC0"):
                st_read2(c + 3 + sb, c + 4 + sb)

                def c0():
                    m.next = "SCW"
                sc_decide(c0)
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
                plink = Signal(18)
                m.d.comb += plink.eq(prev[1:] + Mux(prev[0], 3, 1))
                items = [
                    (c + Mux(s, 3, 1), C(0, 18), C(1, 1)),     # data = old head[L], see qh
                    (c + Mux(s, 4, 2), L, C(1, 1)),
                    (c + 3 + lpos, Cat(f, C(0, END_BIT - LB), lend), C(1, 1)),
                    (plink, nxt, prev != NULL),
                ]
                isig = []
                for (ad, da, va) in items:
                    sa_ = Signal(18)
                    sd_ = Signal(18)
                    sv_ = Signal()
                    m.d.comb += [sa_.eq(ad), sd_.eq(da), sv_.eq(va)]
                    isig.append((sa_, sd_, sv_))
                for b, (wport, qa, qd, qv, qh) in enumerate(((wE, qEa, qEd, qEv, qEh),
                                                              (wO, qOa, qOd, qOv, qOh))):
                    inb = [iv & (ia[0] == b) for (ia, idd, iv) in isig]
                    pos = []
                    acc = C(0, 3)
                    for x in inb:
                        pos.append(acc)
                        acc = acc + x
                    for kk in range(3):
                        ea = Signal(AB - 1, name=f"ea{b}{kk}")
                        ed = Signal(18, name=f"ed{b}{kk}")
                        ev = Signal(name=f"ev{b}{kk}")
                        eh = Signal(name=f"eh{b}{kk}")
                        for n_, ((ia, idd, iv), x, ps) in enumerate(zip(isig, inb, pos)):
                            with m.If(x & (ps == kk)):
                                m.d.comb += [ea.eq(ia[1:]), ed.eq(idd), ev.eq(1), eh.eq(n_ == 0)]
                        # everything is queued; the link word (old head[L], read in this
                        # cycle) is first in its bank, so it drains next cycle when hd holds it
                        m.d.sync += [qa[kk].eq(ea), qd[kk].eq(ed), qv[kk].eq(ev), qh[kk].eq(eh)]
                m.d.comb += hd_r.addr.eq(L)     # old head[L] -> link word (drains next cycle)
                hd_write(L, cur)
                m.d.sync += [hqa.eq(f), hqd.eq(nxt), hqv.eq(prev == NULL)]
                start_visit(nxt)

            # ======== conflict analysis ========
            with m.State("CONFL"):
                m.d.sync += pf_state.eq(0)
                with m.If(qbusy):
                    pass
                with m.Elif(dl == 0):
                    m.d.sync += result.eq(2)
                    m.next = "DONE"
                with m.Else():
                    with m.If(~conf_big):
                        m.d.sync += conf_cnt.eq(conf_cnt + 1)
                    if self.ema:
                        with m.If(since != self.ema_min_since):
                            m.d.sync += since.eq(since + 1)
                    else:
                        m.d.sync += since.eq(since + 1)
                    m.d.sync += [conflicts.eq(conflicts + 1),

                                 pathc.eq(0), lcnt.eq(1), maxlvl.eq(0), maxidx.eq(1),
                                 first.eq(1), idx.eq(trail_sz - 1), multi.eq(0), lvn.eq(0)]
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
                        # posted to the next cycle (AN3/B2/AW/RN0 never write the store):
                        # keeps the vinfo read -> store port B path out of one cycle
                        with m.If(top + 3 + lcnt < D):
                            m.d.sync += [lw_pend.eq(1), lw_addr.eq(top + 3 + lcnt),
                                         lw_data.eq(alit)]
                        m.d.sync += [lcnt.eq(lcnt + 1), lastlit.eq(alit), lq_v.eq(1),
                                     lq_l.eq(v_level)]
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
                # EMA update (once per conflict; lbd = 1 + distinct other levels, <= 15)
                lbd = Signal(4)
                m.d.comb += lbd.eq(lvn + 1)
                m.d.sync += [ema_fast.eq(ema_fast + Cat(C(0, 11), lbd) - ema_fast[5:]),
                             ema_slow.eq(ema_slow + Cat(C(0, 4), lbd) - ema_slow[12:])]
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
                st_write(top + 2 + lcnt, Cat(last, C(0, 16 - LB), is_bin, C(1, 1)))
                m.next = "AF2C"
            with m.State("AF2C"):
                with m.If(lcnt == 2):
                    st_write(top + 2, Cat(uip, C(0, 16 - LB), C(1, 1)))
                m.next = "AF3"
            with m.State("AF3"):
                st_write(top, Cat(lcnt[:VB], C(0, LEARNED_BIT - VB), C(1, 1), ~multi))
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
                        m.d.comb += [vi_w.addr.eq(var(w2lit)), vi_w.en.eq(1),
                                     vi_w.data.eq(Cat(C(0, 2 + VB), v_value))]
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
                if self.ema:
                    rs_go = ((since >= self.ema_min_since) & conf_big
                             & (Cat(C(0, 2), ema_fast) > ema_slow + Cat(C(0, 2), ema_slow)))
                else:
                    rs_go = since >= Cat(C(0, self.luby_shift), lv)
                with m.If(rs_go):
                    m.d.sync += [since.eq(0), target.eq(0), bt_ret.eq(RET_RESTART)]
                    if not self.ema:            # Luby state only exists without EMA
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
                    m.d.comb += [vi_r.addr.eq(dv), pv_r.addr.eq(dv), sp_r.addr.eq(dv)]
                    m.next = "D1"
            with m.State("D1"):
                with m.If(v_assigned):
                    m.d.sync += dv.eq(pv_r.data)
                    m.next = "D0"
                with m.Else():
                    m.d.sync += [search.eq(dv), search_stamp.eq(sp_r.data),
                                 decisions.eq(decisions + 1), dl.eq(dl + 1)]
                    assign(Cat(~vd[2 + VB], dv), 0, dl + 1)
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
    """CDCL core + concurrent probSAT engine (docs/sls.md variant A, dedicated memory).

    Both engines see the same load stream and start together; the first to finish wins
    (SLS only ever reports SAT). A CDCL give-up (DONE, RESULT 0) does not end the solve
    while SLS is still searching. `abort` resets both (SLS RNG back to its seed).
    sls=None disables the SLS engine (CDCL exactly as before).

    SLS in the store (full-size store only): when the header (NVARS < 2^vbits, NCLAUSES <=
    2^ncbits, NLITS <= 2^nlbits) says the instance may fit the SLS, `alt` mode is used:
    the CDCL runs with STORE_WORDS 36864 (store words [0, 40960)) and the SLS memories
    CLS/OCC/CST/CI/UL/UP live in the top 8 store pairs (16 DP16KD); VAR/OVAR stay separate.
    Otherwise the SLS does not run and the CDCL has the whole store (STORE_WORDS 53248).
    """
    ALT_DEPTH = 40960
    ALT_LIMIT = 36864
    SLS_EXT = ("cls", "occ", "cst", "ci", "ul", "up")
    # Largest instance we can hold (the store may still overflow -> REJECTED).
    # vars 1..NVAR-1 (C model -N 2047); the learned-clause scratch above `limit` (4096 words)
    # holds nvars + 3 words
    max_vars = NVAR - 1
    max_clauses = 16384
    max_lits = 60000

    def __init__(self, sls=dict(vbits=9, nlbits=12, ncbits=11), **params):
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
        # SLS memories in the store only with the full-size store (tests with small stores
        # keep the SLS's own memories)
        self.shared = sls is not None and params.get("depth", DEPTH) == DEPTH
        if self.shared:
            params = dict(alt_depth=self.ALT_DEPTH, alt_limit=self.ALT_LIMIT, **params)
        self.core = Core(**params)
        self.sls = None
        if sls is not None:
            from sls import SLS
            self.sls_params = dict(sls)
            self.sls = SLS(**sls, **(dict(ext_mems=self.SLS_EXT) if self.shared else {}))
        self.sls_won = Signal()     # debug/tests: the SLS engine produced the answer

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
        ]
        if self.sls is None or not self.shared:
            m.d.comb += self.load_ready.eq(core.load_ready)
        if self.sls is None:
            m.d.comb += [
                self.done.eq(core.done),
                self.rejected.eq(core.rejected),
                self.result.eq(core.result),
                self.info.eq(core.info),
                self.model_val.eq(core.model_val),
            ]
            return m
        sls = self.sls
        m.submodules.sls = ResetInserter({"sync": self.abort})(sls)
        # CDCL finished: an answer, a rejection, or a give-up while SLS can't help.
        core_fin = Signal()
        won_q = Signal()
        m.d.comb += core_fin.eq(core.rejected | (core.done & ((core.result != 0) | ~sls.fit)))
        m.d.comb += self.sls_won.eq(won_q | (sls.found & ~core_fin))
        with m.If(self.abort):
            m.d.sync += won_q.eq(0)
        with m.Elif(self.sls_won):
            m.d.sync += won_q.eq(1)
        en = C(1, 1)
        if self.shared:
            sp = self.sls_params
            # alt is registered (and the core registers LIM/D from it), keeping the header
            # compare out of the store address paths; the load waits until both stages have
            # settled (`settled`, via load_ready)
            alt_c, alt, alt2 = Signal(), Signal(), Signal()
            m.d.comb += alt_c.eq((self.nvars != 0) & (self.nvars < (1 << sp.get("vbits", 9)))
                                 & (self.nclauses <= (1 << sp.get("ncbits", 11)))
                                 & (self.nlits <= (1 << sp.get("nlbits", 12))))
            m.d.sync += [alt.eq(alt_c), alt2.eq(alt)]
            m.d.comb += [core.alt.eq(alt),
                         self.load_ready.eq(core.load_ready & (alt_c == alt) & (alt == alt2))]
            en = alt
            self._wire_shared(m, sls, core)
        m.d.comb += [
            sls.start.eq(self.start & ~self.abort & en),
            sls.nvars.eq(self.nvars),
            # the core only takes a word while load_ready (the shell holds it otherwise)
            sls.load_valid.eq(self.load_valid & core.load_ready & ~self.abort & en),
            sls.load_data.eq(self.load_data),
            sls.model_addr.eq(self.model_addr),
            sls.stop.eq(core_fin & ~self.sls_won),   # (stop would freeze the model port)
            self.done.eq(self.sls_won | (core_fin & core.done)),
            self.rejected.eq(core.rejected & ~self.sls_won),
            self.result.eq(Mux(self.sls_won, 1, core.result)),
            self.info.eq(Mux(self.sls_won, INFO_SLS, core.info)),
            self.model_val.eq(Mux(self.sls_won, sls.model_val, core.model_val)),
        ]
        return m

    def _wire_shared(self, m, sls, core):
        """SLS memories -> top store pairs (4 per bank). 4K memories use 2 pairs."""
        bE, bO = core.banks["store_even"], core.banks["store_odd"]
        layout = {"cls": [(bE, 0), (bE, 1)], "cst": [(bE, 2)], "ci": [(bE, 3)],
                  "occ": [(bO, 0), (bO, 1)], "ul": [(bO, 2)], "up": [(bO, 3)]}
        for name, pairs in layout.items():
            r, w, width, depth = sls.ports[name]
            assert depth == 2048 * len(pairs)
            if len(pairs) == 1:
                (bk, j), = pairs
                m.d.comb += [bk.oa_addr[j].eq(r.addr), r.data.eq(bk.oa_data[j][:width]),
                             bk.ob_addr[j].eq(w.addr), bk.ob_we[j].eq(w.en),
                             bk.ob_wdata[j].eq(w.data)]
            else:
                sel = Signal(name=f"{name}_rsel")
                m.d.sync += sel.eq(r.addr[11])
                (bk, j0), (_, j1) = pairs
                m.d.comb += r.data.eq(Mux(sel, bk.oa_data[j1], bk.oa_data[j0])[:width])
                for hi, j in ((0, j0), (1, j1)):
                    m.d.comb += [bk.oa_addr[j].eq(r.addr[:11]), bk.ob_addr[j].eq(w.addr[:11]),
                                 bk.ob_we[j].eq(w.en & (w.addr[11] == hi)),
                                 bk.ob_wdata[j].eq(w.data)]
