"""Clause-store bank: 18-bit words, port A read-only, port B read or write.

prim=True (synthesis): built from DP16KD block RAMs in 2Kx9 mode (pairs), with the
block-select mux on the registered high address bits. prim=False: behavioural Amaranth
Memories (simulation; one 2Kx18 memory per pair when overrides are used). Read data is
valid one cycle after the address. Port B read data is undefined in a cycle after a
write on port B.

Overrides (n_ovr > 0): the top n_ovr pairs (2K x 18 each) can be taken over by another
engine (the SLS, docs/sls.md "SLS in the top of the store") while `ovr` is high: pair j's
port A is driven by oa_addr[j] (read, data on oa_data[j]) and port B by ob_addr[j] /
ob_we[j] / ob_wdata[j] (write only). The owner of the bank must not access those
addresses while `ovr` is high.
"""
from amaranth import Array, Cat, ClockSignal, Elaboratable, Instance, Module, Mux, Signal
from amaranth.lib.memory import Memory

PAIR = 2048


class StoreBank(Elaboratable):
    def __init__(self, depth=32768, prim=True, n_ovr=0):
        assert depth % PAIR == 0 and n_ovr <= depth // PAIR
        self.depth = depth
        self.prim = prim
        self.n_ovr = n_ovr
        aw = (depth - 1).bit_length()
        self.a_addr = Signal(aw)
        self.a_data = Signal(18)
        self.b_addr = Signal(aw)
        self.b_we = Signal()
        self.b_wdata = Signal(18)
        self.b_data = Signal(18)
        self.ovr = Signal()
        self.oa_addr = [Signal(11, name=f"oa_addr{j}") for j in range(n_ovr)]
        self.oa_data = [Signal(18, name=f"oa_data{j}") for j in range(n_ovr)]
        self.ob_addr = [Signal(11, name=f"ob_addr{j}") for j in range(n_ovr)]
        self.ob_we = [Signal(name=f"ob_we{j}") for j in range(n_ovr)]
        self.ob_wdata = [Signal(18, name=f"ob_wdata{j}") for j in range(n_ovr)]

    def elaborate(self, platform):
        m = Module()
        if not self.prim and self.n_ovr == 0:
            m.submodules.mem = mem = Memory(shape=18, depth=self.depth, init=[])
            ra = mem.read_port()
            rb = mem.read_port()
            w = mem.write_port()
            m.d.comb += [ra.addr.eq(self.a_addr), self.a_data.eq(ra.data),
                         rb.addr.eq(self.b_addr), self.b_data.eq(rb.data),
                         w.addr.eq(self.b_addr), w.data.eq(self.b_wdata), w.en.eq(self.b_we)]
            return m
        # 2Kx9 mode: each 2K row is two blocks (bits 0-8, 9-17), so the read mux is
        # depth/2048-way (half the wires of 1Kx18 rows) and each write-data bit fans out
        # to half as many blocks; same block count.
        nblk = self.depth // PAIR
        first_ovr = nblk - self.n_ovr
        doa = [Signal(18, name=f"doa{k}") for k in range(nblk)]
        dob = [Signal(18, name=f"dob{k}") for k in range(nblk)]
        for k in range(nblk):
            # per-pair port signals (overridden for the top pairs while `ovr`)
            pa = Signal(11, name=f"pa{k}")
            pb = Signal(11, name=f"pb{k}")
            pwe = Signal(name=f"pwe{k}")
            pwd = Signal(18, name=f"pwd{k}")
            own_we = self.b_we & (self.b_addr[11:] == k)
            if k >= first_ovr:
                j = k - first_ovr
                m.d.comb += [pa.eq(Mux(self.ovr, self.oa_addr[j], self.a_addr[:11])),
                             pb.eq(Mux(self.ovr, self.ob_addr[j], self.b_addr[:11])),
                             pwe.eq(Mux(self.ovr, self.ob_we[j], own_we)),
                             pwd.eq(Mux(self.ovr, self.ob_wdata[j], self.b_wdata)),
                             self.oa_data[j].eq(doa[k])]
            else:
                m.d.comb += [pa.eq(self.a_addr[:11]), pb.eq(self.b_addr[:11]),
                             pwe.eq(own_we), pwd.eq(self.b_wdata)]
            if not self.prim:
                mem = Memory(shape=18, depth=PAIR, init=[])
                m.submodules[f"pair{k}"] = mem
                ra, rb, w = mem.read_port(), mem.read_port(), mem.write_port()
                m.d.comb += [ra.addr.eq(pa), doa[k].eq(ra.data), rb.addr.eq(pb),
                             dob[k].eq(rb.data), w.addr.eq(pb), w.data.eq(pwd),
                             w.en.eq(pwe)]
                continue
            for h in range(2):
                kw = dict(p_DATA_WIDTH_A=9, p_DATA_WIDTH_B=9, p_REGMODE_A="NOREG",
                          p_REGMODE_B="NOREG", p_RESETMODE="SYNC", p_ASYNC_RESET_RELEASE="SYNC",
                          p_CSDECODE_A="0b000", p_CSDECODE_B="0b000", p_WRITEMODE_A="NORMAL",
                          p_WRITEMODE_B="NORMAL", p_GSR="AUTO",
                          i_CLKA=ClockSignal(), i_CLKB=ClockSignal(), i_CEA=1, i_CEB=1,
                          i_OCEA=1, i_OCEB=1, i_RSTA=0, i_RSTB=0, i_WEA=0, i_WEB=pwe)
                for p in "AB":
                    for i in range(3):
                        kw[f"i_CS{p}{i}"] = 0
                        kw[f"i_AD{p}{i}"] = 0
                for i in range(11):
                    kw[f"i_ADA{i + 3}"] = pa[i]
                    kw[f"i_ADB{i + 3}"] = pb[i]
                for i in range(18):
                    kw[f"i_DIA{i}"] = 0
                    kw[f"i_DIB{i}"] = pwd[9 * h + i] if i < 9 else 0
                    if i < 9:
                        kw[f"o_DOA{i}"] = doa[k][9 * h + i]
                        kw[f"o_DOB{i}"] = dob[k][9 * h + i]
                m.submodules[f"bram{k}_{h}"] = Instance("DP16KD", **kw)
        sa = Signal(len(self.a_addr) - 11)
        sb = Signal(len(self.b_addr) - 11)
        m.d.sync += [sa.eq(self.a_addr[11:]), sb.eq(self.b_addr[11:])]
        m.d.comb += [self.a_data.eq(Array(doa)[sa]), self.b_data.eq(Array(dob)[sb])]
        return m
