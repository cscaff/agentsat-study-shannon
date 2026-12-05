"""Clause-store bank: 18-bit words, port A read-only, port B read or write.

prim=True (synthesis): built from DP16KD block RAMs in 2Kx9 mode (pairs), with the
block-select mux on the registered high address bits. prim=False: a behavioural
Amaranth Memory (simulation). Read data is valid one cycle after the address.
Port B read data is undefined in a cycle after a write on port B.
"""
from amaranth import Array, Cat, ClockSignal, Const, Elaboratable, Instance, Module, Signal
from amaranth.lib.memory import Memory


class StoreBank(Elaboratable):
    def __init__(self, depth=32768, prim=True):
        assert depth % 2048 == 0
        self.depth = depth
        self.prim = prim
        aw = (depth - 1).bit_length()
        self.a_addr = Signal(aw)
        self.a_data = Signal(18)
        self.b_addr = Signal(aw)
        self.b_we = Signal()
        self.b_wdata = Signal(18)
        self.b_data = Signal(18)

    def elaborate(self, platform):
        m = Module()
        if not self.prim:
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
        nblk = self.depth // 2048
        doa = [Signal(18, name=f"doa{k}") for k in range(nblk)]
        dob = [Signal(18, name=f"dob{k}") for k in range(nblk)]
        for k in range(nblk):
            for h in range(2):
                kw = dict(p_DATA_WIDTH_A=9, p_DATA_WIDTH_B=9, p_REGMODE_A="NOREG",
                          p_REGMODE_B="NOREG", p_RESETMODE="SYNC", p_ASYNC_RESET_RELEASE="SYNC",
                          p_CSDECODE_A="0b000", p_CSDECODE_B="0b000", p_WRITEMODE_A="NORMAL",
                          p_WRITEMODE_B="NORMAL", p_GSR="AUTO",
                          i_CLKA=ClockSignal(), i_CLKB=ClockSignal(), i_CEA=1, i_CEB=1,
                          i_OCEA=1, i_OCEB=1, i_RSTA=0, i_RSTB=0, i_WEA=0,
                          i_WEB=self.b_we & (self.b_addr[11:] == k))
                for p in "AB":
                    for i in range(3):
                        kw[f"i_CS{p}{i}"] = 0
                        kw[f"i_AD{p}{i}"] = 0
                for i in range(11):
                    kw[f"i_ADA{i + 3}"] = self.a_addr[i]
                    kw[f"i_ADB{i + 3}"] = self.b_addr[i]
                for i in range(18):
                    kw[f"i_DIA{i}"] = 0
                    kw[f"i_DIB{i}"] = self.b_wdata[9 * h + i] if i < 9 else 0
                    if i < 9:
                        kw[f"o_DOA{i}"] = doa[k][9 * h + i]
                        kw[f"o_DOB{i}"] = dob[k][9 * h + i]
                m.submodules[f"bram{k}_{h}"] = Instance("DP16KD", **kw)
        sa = Signal(len(self.a_addr) - 11)
        sb = Signal(len(self.b_addr) - 11)
        m.d.sync += [sa.eq(self.a_addr[11:]), sb.eq(self.b_addr[11:])]
        m.d.comb += [self.a_data.eq(Array(doa)[sa]), self.b_data.eq(Array(dob)[sb])]
        return m
