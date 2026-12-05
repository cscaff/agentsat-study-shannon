"""Clause-store bank: 18-bit words, ports A and B each read or write.

prim=True (synthesis): built from DP16KD block RAMs in 1Kx18 mode, with the
block-select mux on the registered high address bits. prim=False: a behavioural
Amaranth Memory (simulation). Read data is valid one cycle after the address.
Port B read data is undefined in a cycle after a write on port B.
"""
from amaranth import Array, Cat, ClockSignal, Const, Elaboratable, Instance, Module, Signal
from amaranth.lib.memory import Memory


class StoreBank(Elaboratable):
    def __init__(self, depth=32768, prim=True):
        assert depth % 1024 == 0
        self.depth = depth
        self.prim = prim
        aw = (depth - 1).bit_length()
        self.a_addr = Signal(aw)
        self.a_data = Signal(18)
        self.a_we = Signal()
        self.a_wdata = Signal(18)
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
            wa = mem.write_port()
            m.d.comb += [wa.addr.eq(self.a_addr), wa.data.eq(self.a_wdata), wa.en.eq(self.a_we),
                         ra.addr.eq(self.a_addr), self.a_data.eq(ra.data),
                         rb.addr.eq(self.b_addr), self.b_data.eq(rb.data),
                         w.addr.eq(self.b_addr), w.data.eq(self.b_wdata), w.en.eq(self.b_we)]
            return m
        nblk = self.depth // 1024
        doa = [Signal(18, name=f"doa{k}") for k in range(nblk)]
        dob = [Signal(18, name=f"dob{k}") for k in range(nblk)]
        for k in range(nblk):
            kw = dict(p_DATA_WIDTH_A=18, p_DATA_WIDTH_B=18, p_REGMODE_A="NOREG",
                      p_REGMODE_B="NOREG", p_RESETMODE="SYNC", p_ASYNC_RESET_RELEASE="SYNC",
                      p_CSDECODE_A="0b000", p_CSDECODE_B="0b000", p_WRITEMODE_A="NORMAL",
                      p_WRITEMODE_B="NORMAL", p_GSR="AUTO",
                      i_CLKA=ClockSignal(), i_CLKB=ClockSignal(), i_CEA=1, i_CEB=1,
                      i_OCEA=1, i_OCEB=1, i_RSTA=0, i_RSTB=0,
                      i_WEA=self.a_we & (self.a_addr[10:] == k),
                      i_WEB=self.b_we & (self.b_addr[10:] == k))
            for p in "AB":
                for i in range(3):
                    kw[f"i_CS{p}{i}"] = 0
                kw[f"i_AD{p}0"] = 1          # byte enables (x18 mode)
                kw[f"i_AD{p}1"] = 1
                kw[f"i_AD{p}2"] = 0
                kw[f"i_AD{p}3"] = 0
            for i in range(10):
                kw[f"i_ADA{i + 4}"] = self.a_addr[i]
                kw[f"i_ADB{i + 4}"] = self.b_addr[i]
            for i in range(18):
                kw[f"i_DIA{i}"] = self.a_wdata[i]
                kw[f"i_DIB{i}"] = self.b_wdata[i]
                kw[f"o_DOA{i}"] = doa[k][i]
                kw[f"o_DOB{i}"] = dob[k][i]
            m.submodules[f"bram{k}"] = Instance("DP16KD", **kw)
        sa = Signal(len(self.a_addr) - 10)
        sb = Signal(len(self.b_addr) - 10)
        m.d.sync += [sa.eq(self.a_addr[10:]), sb.eq(self.b_addr[10:])]
        m.d.comb += [self.a_data.eq(Array(doa)[sa]), self.b_data.eq(Array(dob)[sb])]
        return m
