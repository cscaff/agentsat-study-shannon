// Verilator testbench: tb <file.cnf> [max_cycles] [max_conflicts]. Prints one key=value line.
#include "Vtop.h"
#include <cstdio>
#include <cstdlib>
#include <vector>
#include <cstring>
static Vtop *t;
static unsigned long long cyc = 0;
static unsigned long long hist[256]; static bool prof = false;
static void tick() { if (prof) hist[t->dbg_state]++; t->clk = 0; t->eval(); t->clk = 1; t->eval(); cyc++; }
int main(int argc, char **argv) {
    FILE *f = fopen(argv[1], "r");
    unsigned long long maxc = argc > 2 ? strtoull(argv[2], 0, 10) : 10000000000ull;
    unsigned maxconf = argc > 3 ? strtoul(argv[3], 0, 10) : 0xffffffffu;
    int nv = 0, nc = 0; std::vector<int> words; std::vector<std::vector<int>> cls; std::vector<int> cur;
    char line[1 << 16];
    while (fgets(line, sizeof line, f)) {
        if (line[0] == 'c' || line[0] == '%') continue;
        if (line[0] == 'p') { sscanf(line, "p cnf %d %d", &nv, &nc); continue; }
        char *p = line, *e;
        for (;;) { long x = strtol(p, &e, 10); if (e == p) break; p = e;
            words.push_back((int)x); if (x == 0) { cls.push_back(cur); cur.clear(); } else cur.push_back((int)x); }
    }
    t = new Vtop;
    t->rst = 1; tick(); tick(); t->rst = 0;
    t->__SYM__abort = 1; tick(); tick(); tick(); t->__SYM__abort = 0; tick();
    t->nvars = nv; t->nclauses = cls.size(); long nl = 0; for (auto &c : cls) nl += c.size(); t->nlits = nl;
    for (int i = 0; i < 4; i++) tick();   // size registers settle (SLS-in-store mode, load_ready)
    for (int w : words) { while (!t->load_ready) tick(); t->load_valid = 1; t->load_data = w; tick(); t->load_valid = 0; }
    tick(); tick();
    t->start = 1; tick(); t->start = 0; prof = getenv("PROFILE") != 0;
    unsigned long long c0 = cyc;
    while (!t->done && !t->rejected && cyc - c0 < maxc && t->dbg_conflicts < maxconf) tick();
    unsigned long long solve = cyc - c0; prof = false;
    if (getenv("PROFILE")) for (int i = 0; i < 256; i++) if (hist[i]) fprintf(stderr, "state %d %llu\n", i, hist[i]);
    const char *res = (!t->done && t->dbg_conflicts >= maxconf) ? "CAP" : t->rejected ? "REJECTED" : !t->done ? "TIMEOUT" : t->result == 1 ? "SAT" : t->result == 2 ? "UNSAT" : "UNKNOWN";
    int ok = -1;
    if (t->done && t->result == 1) {
        std::vector<int> val(nv + 1);
        for (int v = 0; v < nv; v++) { t->model_addr = v; tick(); val[v + 1] = t->model_val; }
        ok = 1;
        for (auto &c : cls) { bool s = false; for (int l : c) if ((l > 0) == (bool)val[abs(l)]) { s = true; break; } if (!s) { ok = 0; break; } }
    }
    printf("res=%s cycles=%llu conflicts=%u decisions=%u props=%u reduces=%u info=%u model_ok=%d sls=%d flips=%u xg_res=%u xg_rows=%u xg_cyc=%u amo_res=%u eo_res=%u\n", res, solve,
           t->dbg_conflicts, t->dbg_decisions, t->dbg_props, t->dbg_reduces, t->info, ok, (int)t->dbg_sls_won, t->dbg_flips,
           (unsigned)t->dbg_xg_res, (unsigned)t->dbg_xg_rows, (unsigned)t->dbg_xg_cyc, (unsigned)t->dbg_amo_res, (unsigned)t->dbg_eo_res);
    return 0;
}
