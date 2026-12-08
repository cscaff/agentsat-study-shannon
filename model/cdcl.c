/* Team Shannon C reference model of docs/algorithm.md (v1).
 * Usage: cdcl [options] file.cnf[.xz]
 *   -c N   conflict cap (UNKNOWN when reached)      -C N  estimated-cycle cap
 *   -t     trace: one line per conflict "k <conflicts> <uip lit> <len> <B> <hash>"
 *          and per decision "d <lit>"
 *   -L N luby unit  -R N reduce first  -I N reduce inc  -S N store words  -V N reserve
 *   -P N reduce policy (2 = v1)  -M minimize (v2 proposal, 0 = off)  -G 1 EMA restarts  -N max vars
 * Output: one line of key=value. Exit 0 always; result in "res=".
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#define NIL 0xFFFFu
typedef uint32_t u32; typedef uint64_t u64;

static int TARGET = 0, MODES = 0, SHUFFLE = 0, STABLE_UNIT = 1024, MODE_FIRST = 4096;
static u64 s_tgtcopy, s_xgcyc;
static unsigned char *tgt;
static int LUBY_UNIT = 256, REDUCE_FIRST = 2000, REDUCE_INC = 300, POLICY = 2, MINIMIZE = 0, EMA = 0, TIER2 = 6;
static int last_lbd; static u64 ema_fast, ema_slow;
static u32 STORE_WORDS = 61440, RESERVE = 0, LOAD_SLACK = 1024;
static int MAX_VARS = 4092;
static int trace = 0;
static u64 conflict_cap = ~0ull, cycle_cap = ~0ull;

/* ---- state ---- */
static int nvars, ncls_in;
static u32 *st; static u32 top;               /* clause store */
static u32 *head;                              /* per literal */
static signed char *val;                       /* per var: 0 unassigned, 1 true, -1 false */
static int *level, *trail, *trail_lim, *vprev, *vnext; static u32 *reason;
static unsigned char *phase, *seen, *lvlmark;
static u32 *stamp; static u64 bumped;
static int first_v, last_v, search_v;
static int trail_size, qhead, dlevel;
static int *out, outn, *seen_list, seen_n, *ana_stack;
static long n_learned;                         /* learned clauses in store */

/* original clauses for model check */
static int *orig; static long orign;

/* ---- stats / cost model ---- */
static u64 s_conf, s_dec, s_prop, s_visit, s_keep, s_scan, s_move, s_imply, s_learnlits,
           s_anaclauses, s_analits, s_trailwalk, s_bumps, s_unassign, s_pickwalk, s_reduces,
           s_reduce_words, s_reduce_lits, s_restarts, s_minimized, s_dequeue, s_emerg, s_sls_cyc;
static u64 cyc;

#define HDR(c) st[(c)]
#define LEN(c) (st[(c)] & 0xFFF)
#define LEARNED(c) ((st[(c)] >> 12) & 1)
#define GLUE(c) ((st[(c)] >> 13) & 1)
#define USED(c) ((st[(c)] >> 14) & 1)
#define NEXT(c, s) st[(c) + 1 + (s)]
#define LIT(c, k) st[(c) + 3 + (k)]

static inline int value(int l) { int v = val[l >> 1]; return (l & 1) ? -v : v; }

static void assign(int l, int lvl, u32 r) {
    int v = l >> 1; val[v] = (l & 1) ? -1 : 1; level[v] = lvl; reason[v] = r; trail[trail_size++] = l;
}

/* ---- VMTF ---- */
static void q_unlink(int v) {
    if (vprev[v]) vnext[vprev[v]] = vnext[v]; else first_v = vnext[v];
    if (vnext[v]) vprev[vnext[v]] = vprev[v]; else last_v = vprev[v];
}
static void q_append(int v) {
    vprev[v] = last_v; vnext[v] = 0;
    if (last_v) vnext[last_v] = v; else first_v = v;
    last_v = v;
}
static int bump(int v) {
    q_unlink(v); q_append(v);
    if (bumped >= 0xFFFFFFFFull) return -1;
    stamp[v] = (u32)++bumped; s_bumps++;
    if (!val[v]) search_v = v;
    return 0;
}

static void backtrack(int B) {
    if (dlevel <= B) return;
    int lim = trail_lim[B + 1];
    for (int i = trail_size - 1; i >= lim; i--) {
        int l = trail[i], v = l >> 1;
        phase[v] = !(l & 1); val[v] = 0;
        if (stamp[v] > stamp[search_v]) search_v = v;
        s_unassign++;
    }
    trail_size = lim; qhead = lim; dlevel = B;
}

static void push_watch(u32 c, int s, int l) { NEXT(c, s) = head[l]; head[l] = c; }

/* ---- BCP ---- */
static u32 propagate(void) {
    while (qhead < trail_size) {
        int p = trail[qhead++], f = p ^ 1;
        s_dequeue++;
        u32 *prev = &head[f]; u32 c = head[f];
        while (c != NIL) {
            s_visit++;
            int s = (LIT(c, 0) == (u32)f) ? 0 : 1;
            u32 nxt = NEXT(c, s);
            int o = LIT(c, 1 - s);
            if (value(o) == 1) { s_keep++; prev = &NEXT(c, s); c = nxt; continue; }
            int L = LEN(c), found = 0;
            for (int k = 2; k < L; k++) {
                s_scan++;
                int w = LIT(c, k);
                if (value(w) != -1) {
                    LIT(c, s) = w; LIT(c, k) = f;
                    *prev = nxt;
                    NEXT(c, s) = head[w]; head[w] = c;
                    s_move++; found = 1; break;
                }
            }
            if (found) { c = nxt; continue; }
            if (value(o) == 0) {
                assign(o, dlevel, c); s_imply++; s_prop++;
                prev = &NEXT(c, s); c = nxt; continue;
            }
            return c;
        }
    }
    return NIL;
}

/* ---- analysis ---- */
static int glue_flag, bt_level;
static u32 learn_hash;

static int lit_redundant(int l);

static int analyze(u32 confl) {
    outn = 1; seen_n = 0;
    int pathC = 0, p = -1, idx = trail_size - 1; u32 c = confl;
    for (;;) {
        s_anaclauses++;
        if (LEARNED(c)) HDR(c) |= 1u << 14;
        int L = LEN(c);
        for (int k = 0; k < L; k++) {
            int q = LIT(c, k); s_analits++;
            if (p >= 0 && q == p) continue;
            int v = q >> 1;
            if (!seen[v] && level[v] > 0) {
                seen[v] = 1; seen_list[seen_n++] = v;
                if (level[v] == dlevel) pathC++; else out[outn++] = q;
            }
        }
        while (!seen[trail[idx] >> 1]) { idx--; s_trailwalk++; }
        p = trail[idx]; idx--; s_trailwalk++;
        c = reason[p >> 1];
        pathC--;
        if (pathC == 0) break;
    }
    out[0] = p ^ 1;
    /* optional minimization (v2 proposal): MiniSat recursive, using seen marks */
    int seen_n0 = seen_n;
    if (MINIMIZE && outn > 1) {
        int j = 1;
        for (int i = 1; i < outn; i++) {
            int l = out[i];
            if (reason[l >> 1] == NIL || !lit_redundant(l)) out[j++] = l;
            else s_minimized++;
        }
        outn = j;
    }
    /* position 1 = first literal of max level */
    if (outn > 1) {
        int mi = 1;
        for (int i = 2; i < outn; i++) if (level[out[i] >> 1] > level[out[mi] >> 1]) mi = i;
        int t = out[1]; out[1] = out[mi]; out[mi] = t;
        bt_level = level[out[1] >> 1];
    } else bt_level = 0;
    /* LBD */
    int lbd = 0;
    for (int i = 0; i < outn; i++) { int lv = level[out[i] >> 1]; if (!lvlmark[lv]) { lvlmark[lv] = 1; lbd++; } }
    for (int i = 0; i < outn; i++) lvlmark[level[out[i] >> 1]] = 0;
    glue_flag = lbd <= 2; last_lbd = lbd > 15 ? 15 : lbd;
    /* bump in seen order, then clear seen */
    for (int i = 0; i < seen_n0; i++) if (bump(seen_list[i]) < 0) return -1;
    for (int i = 0; i < seen_n; i++) seen[seen_list[i]] = 0;
    s_learnlits += outn;
    u32 h = 2166136261u;
    for (int i = 0; i < outn; i++) h = (h ^ (u32)out[i]) * 16777619u;
    learn_hash = h;
    return 0;
}

/* MiniSat-style redundancy check (only used with -M); seen marks extra vars, cleared via seen_list */
static int lit_redundant(int l0) {
    int sp = 0, top0 = seen_n;
    ana_stack[sp++] = l0;
    while (sp) {
        int l = ana_stack[--sp]; u32 c = reason[l >> 1];
        int L = LEN(c);
        for (int k = 0; k < L; k++) {
            int q = LIT(c, k); int v = q >> 1; s_analits++;
            if (v == (l >> 1)) continue;
            if (!seen[v] && level[v] > 0) {
                if (reason[v] != NIL) { seen[v] = 1; seen_list[seen_n++] = v; ana_stack[sp++] = q; }
                else { for (int i = top0; i < seen_n; i++) seen[seen_list[i]] = 0; seen_n = top0; return 0; }
            }
        }
    }
    return 1;
}

/* ---- reduce ---- */
static void reduce(void) {
    s_reduces++;
    long n = n_learned, i = 0, kept_l = 0;
    u32 src = 0, dst = 0;
    while (src < top) {
        int L = LEN(src); int learned = LEARNED(src);
        int sat = 0;
        for (int k = 0; k < L; k++) { s_reduce_lits++; if (value(LIT(src, k)) == 1) { sat = 1; break; } }
        int keep;
        if (learned) {
            if (POLICY == 0) keep = !sat && (GLUE(src) || USED(src) || i >= n / 2);
            else if (POLICY == 1) keep = !sat && (GLUE(src) || i >= n / 2);
            else if (POLICY == 2) keep = !sat && ((GLUE(src) && USED(src)) || i >= n / 2);
            else if (POLICY == 4) keep = !sat && i >= n / 2;
            else if (POLICY == 5) { int lb = (HDR(src) >> 15) & 15;
                keep = !sat && (lb <= 2 || (lb <= TIER2 && USED(src)) || i >= n / 2); }
            else /* 3 */ keep = !sat && (GLUE(src) || (USED(src) && i >= n / 4) || i >= n / 2);
            i++;
        } else keep = !sat;
        if (keep) {
            s_reduce_words += L + 3;
            if (dst != src) memmove(&st[dst], &st[src], (L + 3) * sizeof(u32));
            st[dst] &= ~(1u << 14);
            if (learned) kept_l++;
            dst += L + 3;
        }
        src += L + 3;
    }
    top = dst; n_learned = kept_l;
    for (int l = 0; l < 2 * (nvars + 1); l++) head[l] = NIL;
    for (u32 c = 0; c < top; c += LEN(c) + 3) { push_watch(c, 0, LIT(c, 0)); push_watch(c, 1, LIT(c, 1)); }
}

/* ---- cost model: estimated cycles, ~1 access per memory per cycle ---- */
static u64 cost(void) {
    return s_tgtcopy + 2 * s_dequeue            /* read trail lit, read head */
         + 4 * s_visit              /* header/next, lit0, lit1, value of other (pipelined) */
         + 1 * s_scan               /* read lit + value (pipelined) */
         + 4 * s_move               /* 2 lit writes, unlink write, head r/w + next write */
         + 2 * s_imply              /* assign: val/level/reason + trail write */
         + 3 * s_anaclauses         /* header + used write + reason lookup */
         + 1 * s_analits            /* lit read, seen/level read pipelined */
         + 1 * s_trailwalk
         + 4 * s_bumps
         + 2 * s_unassign
         + 1 * s_pickwalk + 3 * s_dec
         + 3 * s_conf + 2 * s_learnlits /* learned clause: store write + watch push + LBD */
         + 2 * s_reduce_words + s_reduce_lits + 0 /* copy + sat check */
         + 6 * s_reduces * (u64)nvars + s_sls_cyc + s_xgcyc;  /* head clears + rebuild (approx) */
}

/* ---- input ---- */
static FILE *open_input(const char *fn, int *ispipe) {
    size_t n = strlen(fn);
    if (n > 3 && !strcmp(fn + n - 3, ".xz")) {
        char cmd[4096]; snprintf(cmd, sizeof cmd, "xzcat '%s'", fn);
        *ispipe = 1; return popen(cmd, "r");
    }
    *ispipe = 0; return fopen(fn, "r");
}


/* ---- v2 proposal: probSAT prelude (docs/sls.md) ---- */
static u64 SLS_FLIPS = 0, s_sls_flips; static u64 SLS_WORDS = 0; static int SLS_NOSEED = 0, SLS_DRY = 0, SLS_ONLY = 0; static int sls_ran;
static u32 rng_state;
static inline u32 rng32(void) { u32 x = rng_state; x ^= x << 13; x ^= x >> 17; x ^= x << 5; return rng_state = x; }
static const u32 SLS_W[16] = {65535,15716,6817,3769,2380,1635,1190,904,709,571,469,392,332,285,248,217};
/* returns 1 if all clauses satisfied (val[] := assignment), else seeds phase[] */
static int sls_run(void) {
    int N = nvars + 1, L2 = 2 * N;
    int *cs = malloc(sizeof(int) * (ncls_in + 2)), *cl = malloc(sizeof(int) * (orign + 1)), nc = 0; long nl = 0;
    unsigned char *mk = calloc(L2, 1);
    cs[0] = 0;
    for (long i = 0; i < orign;) {
        long st0 = nl; int taut = 0;
        for (; orig[i]; i++) { int x = orig[i]; int l = x > 0 ? 2 * x : -2 * x + 1;
            if (mk[l]) continue; if (mk[l ^ 1]) taut = 1; mk[l] = 1; cl[nl++] = l; }
        i++;
        for (long k = st0; k < nl; k++) mk[cl[k]] = 0;
        if (taut) nl = st0; else cs[++nc] = nl;
    }
    if (SLS_WORDS ? (2 * nl + 2 * (u64)nc > SLS_WORDS || nvars > 1023) : (top + nl + 3 * (u64)nc > STORE_WORDS)) { free(cs); free(cl); free(mk); return 0; }
    if (SLS_DRY) { STORE_WORDS -= nl + 3 * nc; free(cs); free(cl); free(mk); return 0; }
    sls_ran = 1;
    int *oc = calloc(L2 + 1, sizeof(int)), *occ = malloc(sizeof(int) * (nl + 1)), *op = malloc(sizeof(int) * (L2 + 1));
    for (long k = 0; k < nl; k++) oc[cl[k] + 1]++;
    for (int l = 0; l < L2; l++) oc[l + 1] += oc[l];
    memcpy(op, oc, sizeof(int) * (L2 + 1));
    for (int c = 0; c < nc; c++) for (int k = cs[c]; k < cs[c + 1]; k++) occ[op[cl[k]]++] = c;
    unsigned char *a = calloc(N, 1); int *nt = calloc(nc, sizeof(int)), *ul = malloc(sizeof(int) * nc), *up = malloc(sizeof(int) * nc), nu = 0;
    for (int v = 1; v <= nvars; v++) a[v] = rng32() & 1;
    s_sls_cyc += 2 * nvars + 2 * nl;
    #define LTRUE(l) (a[(l) >> 1] == !((l) & 1))
    for (int c = 0; c < nc; c++) { for (int k = cs[c]; k < cs[c + 1]; k++) if (LTRUE(cl[k])) nt[c]++;
        if (!nt[c]) { up[c] = nu; ul[nu++] = c; } }
    u32 w[4096]; int cand[4096];
    while (nu && s_sls_flips < SLS_FLIPS) {
        int c = ul[((u64)rng32() * (u32)nu) >> 32]; u32 sum = 0; int n = 0;
        s_sls_cyc += 2;
        for (int k = cs[c]; k < cs[c + 1]; k++) {
            int l = cl[k] ^ 1; int br = 0;               /* l = the currently true literal of var */
            for (int j = oc[l]; j < oc[l + 1]; j++) { s_sls_cyc++; if (nt[occ[j]] == 1) br++; }
            s_sls_cyc += 1;
            cand[n] = cl[k] >> 1; w[n] = SLS_W[br > 15 ? 15 : br]; sum += w[n]; n++;
        }
        u32 r = (u32)(((u64)rng32() * sum) >> 32); int i = 0;
        while (i < n - 1 && r >= w[i]) { r -= w[i]; i++; }
        int v = cand[i]; a[v] ^= 1; s_sls_flips++;
        int tl = 2 * v + (a[v] ? 0 : 1), fl = tl ^ 1;
        for (int j = oc[tl]; j < oc[tl + 1]; j++) { int d = occ[j]; s_sls_cyc++; if (nt[d]++ == 0) { int p = up[d]; ul[p] = ul[--nu]; up[ul[p]] = p; } }
        for (int j = oc[fl]; j < oc[fl + 1]; j++) { int d = occ[j]; s_sls_cyc++; if (--nt[d] == 0) { up[d] = nu; ul[nu++] = d; } }
        s_sls_cyc += 2;
    }
    int sat = nu == 0;
    for (int v = 1; v <= nvars; v++) { if (sat) val[v] = a[v] ? 1 : -1; if (!SLS_NOSEED) phase[v] = a[v]; }
    free(cs); free(cl); free(mk); free(oc); free(occ); free(op); free(a); free(nt); free(ul); free(up);
    return sat;
}

static const char *res_name[] = {"UNKNOWN", "SAT", "UNSAT", "REJECTED"};


/* ---- XG: XOR detection + incremental GF(2) Gauss pre-phase (docs/xor.md, golden model
 * tests/xgmodel.py; must match it exactly incl. cycles). UNSAT-only; caps only lose answers. */
static int XG = 0, XG_TSIZE = 4096, XG_TFILL = -1, XG_MAXPROBE = 0, XG_MAXPIV = 0, XG_UNITS = 0,
           XG_KMAX = 7, XG_WBITS = 18;
static long long XG_CAP = 0;
static int s_xgen, nunits_out; static u64 s_xgrows2, s_xgrows, s_xgpiv, s_xgent, s_xgprobes; static int s_xgstop;
static int xg_run(int nunits_, const int *units_) {
    int T = XG_TSIZE, tfill = XG_TFILL >= 0 ? XG_TFILL : T - 1;
    int W = (nvars + 1 + XG_WBITS - 1) / XG_WBITS, nw = (nvars + 1 + 63) / 64;
    int *tk = calloc(T, sizeof(int)); int *tv = malloc((size_t)T * 7 * sizeof(int));
    u64 *tm = calloc((size_t)T * 2, sizeof(u64)); int *tc = calloc((size_t)T * 2, sizeof(int));
    unsigned char *td = calloc((size_t)T * 2, 1);
    int *pv = malloc((nvars + 1) * sizeof(int)); for (int v = 0; v <= nvars; v++) pv[v] = -1;
    int npiv = 0, cap = nvars + 1; u64 *pool = malloc((size_t)cap * nw * sizeof(u64));
    u64 *row = malloc(nw * sizeof(u64));
    int nent = 0, stop = 0, unsat = 0;          /* stop: 1 table, 2 rows, 3 cycles */
    u64 cyc = 0;
    u32 c = 0; int ui = 0;
    for (;;) {
        int L, lits[64];
        if (c < top) { L = LEN(c); if (L <= 64) for (int k = 0; k < L; k++) lits[k] = LIT(c, k); c += L + 3; }
        else if (XG_UNITS && ui < nunits_) { L = 1; lits[0] = units_[ui++]; }
        else break;
        if (stop) break;
        if (XG_CAP && cyc >= (u64)XG_CAP) { stop = 3; break; }
        cyc += 1;
        if (L > XG_KMAX) continue;
        cyc += L;
        /* sort by var (insertion sort) */
        for (int i = 1; i < L; i++) { int x = lits[i], j = i; while (j > 0 && (lits[j-1] >> 1) > (x >> 1)) { lits[j] = lits[j-1]; j--; } lits[j] = x; }
        int dup = 0; for (int i = 1; i < L; i++) if ((lits[i] >> 1) == (lits[i-1] >> 1)) dup = 1;
        if (dup) continue;
        u32 sg = 0; for (int i = 0; i < L; i++) sg |= (u32)(lits[i] & 1) << i;
        int p = __builtin_popcount(sg) & 1; int idx = sg & ((1u << (L - 1)) - 1);
        u32 h = L; for (int i = 0; i < L; i++) h = ((h << 5) ^ (h >> 9) ^ (u32)(lits[i] >> 1)) & 0x3FFF;
        h &= T - 1;
        int probes = 0, e = -1;
        for (;;) {
            probes++; s_xgprobes++; cyc += 1;
            if (!tk[h]) {
                if (nent >= tfill) { stop = 1; break; }
                tk[h] = L; for (int i = 0; i < L; i++) tv[h * 7 + i] = lits[i] >> 1; nent++; e = h; break;
            }
            if (tk[h] == L) { int same = 1; for (int i = 0; i < L; i++) if (tv[h * 7 + i] != (lits[i] >> 1)) same = 0; if (same) { e = h; break; } }
            if (XG_MAXPROBE && probes >= XG_MAXPROBE) { stop = 1; break; }
            h = (h + 1) & (T - 1);
        }
        if (stop) break;
        if (!((tm[e * 2 + p] >> idx) & 1)) {
            tm[e * 2 + p] |= 1ull << idx; tc[e * 2 + p]++;
            if (tc[e * 2 + p] == (1 << (L - 1)) && !td[e * 2 + p]) {
                td[e * 2 + p] = 1; s_xgrows++; if (L >= 2) s_xgrows2++;
                memset(row, 0, nw * sizeof(u64)); row[0] = p ^ 1;
                for (int i = 0; i < L; i++) { int v = lits[i] >> 1; row[v >> 6] ^= 1ull << (v & 63); }
                for (;;) {     /* Gauss */
                    int hb = -1;
                    for (int w = nw - 1; w >= 0 && hb < 0; w--) { u64 x = w ? row[w] : (row[0] & ~1ull); if (x) hb = w * 64 + 63 - __builtin_clzll(x); }
                    if (hb < 0) { if (row[0] & 1) unsat = 1; break; }
                    cyc += 1;
                    if (pv[hb] >= 0) { u64 *q = pool + (size_t)pv[hb] * nw; for (int w = 0; w < nw; w++) row[w] ^= q[w]; cyc += hb / XG_WBITS + 1; }
                    else {
                        if (XG_MAXPIV && npiv >= XG_MAXPIV) { stop = 2; break; }
                        pv[hb] = npiv; memcpy(pool + (size_t)npiv * nw, row, nw * sizeof(u64)); npiv++; cyc += W; break;
                    }
                }
                if (unsat) break;
            }
        }
    }
    s_xgcyc = cyc; s_xgpiv = npiv; s_xgent = nent; s_xgstop = stop;
    free(tk); free(tv); free(tm); free(tc); free(td); free(pv); free(pool); free(row);
    return unsat;
}


/* ---- AMO: pigeonhole counting pre-phase (docs/amo.md, golden tests/amomodel.py). UNSAT-only. */
static int s_amoatt; static int AMO = 0, s_amoen, s_amoq, s_amocls, s_amostop;
static int amo_run(int nunits_) {
    enum { QMAX = 64 };
    long Wn = (nvars + 16) >> 4, D = (long)STORE_WORDS + 4096, ut = D - 1 - nunits_;
    long S = 1; while (S < Wn) S <<= 1;
    long need = (long)(nvars + 1) * S + (nvars + 1) + QMAX + QMAX * S + (nvars + 1) + QMAX;   /* + FL + SZ */
    s_amoen = nvars >= 1 && need <= ut + 1 - (long)top;
    if (!s_amoen) { s_amostop = 1; return 0; }
    int nw = (nvars + 1 + 63) / 64;
    u64 *adj = calloc((size_t)(nvars + 1) * nw, sizeof(u64));
    int *gid = calloc(nvars + 1, sizeof(int));
    unsigned char *fl = calloc(nvars + 1, 1);     /* polarity normalisation (docs/amo.md) */
    for (u32 c = 0; c < top; c += LEN(c) + 3) if (LEN(c) >= 3) for (int k = 0; k < (int)LEN(c); k++) fl[LIT(c, k) >> 1] = LIT(c, k) & 1;
    #define NLIT(c, k) (LIT(c, k) ^ fl[LIT(c, k) >> 1])
    for (u32 c = 0; c < top; c += LEN(c) + 3)
        if (LEN(c) == 2 && (NLIT(c, 0) & 1) && (NLIT(c, 1) & 1)) {
            int a = LIT(c, 0) >> 1, b = LIT(c, 1) >> 1;
            adj[(size_t)a * nw + (b >> 6)] |= 1ull << (b & 63); adj[(size_t)b * nw + (a >> 6)] |= 1ull << (a & 63);
        }
    u32 qa[QMAX]; int nq = 0;
    for (u32 c = 0; c < top && nq < QMAX; c += LEN(c) + 3) {
        int L = LEN(c), ok = L >= 3;
        for (int k = 0; k < L && ok; k++) if (NLIT(c, k) & 1) ok = 0;
        if (!ok) continue;
        for (int k = 0; k < L && ok; k++) if (gid[LIT(c, k) >> 1]) ok = 0;
        if (!ok) continue;
        u64 hit = 0;
        for (int k = 0; k < L; k++) { int v = LIT(c, k) >> 1;
            for (int b = 1; b <= nvars; b++) if (gid[b] && ((adj[(size_t)v * nw + (b >> 6)] >> (b & 63)) & 1)) hit |= 1ull << (gid[b] - 1); }
        u64 want = nq == 64 ? ~0ull : (1ull << nq) - 1;
        if (hit != want) continue;
        qa[nq++] = c; for (int k = 0; k < L; k++) gid[LIT(c, k) >> 1] = nq;
    }
    s_amoq = nq; int unsat = 0;
    if (nq < 2) s_amostop = 2;
    else {
        u64 *cls = calloc((size_t)QMAX * nw, sizeof(u64)); int ncl = 0, sz[QMAX], done_ok = 0;
        int lmax = 0; for (int i = 0; i < nq; i++) if ((int)LEN(qa[i]) > lmax) lmax = LEN(qa[i]);
        for (int t = 0; t < 8 && !done_ok; t++) {      /* Fix B: rotated attempts, best-fit */
            s_amoatt = t + 1; ncl = 0; int failed = 0;
            memset(cls, 0, (size_t)QMAX * nw * sizeof(u64));
            for (int k = 0; k < lmax && !failed; k++)
              for (int i = 0; i < nq && !failed; i++) { u32 c = qa[i]; int L = LEN(c);
                if (k >= L) continue;
                int v = LIT(c, (k + t * (i + 1)) % L) >> 1, best = -1;
                for (int j = 0; j < ncl; j++) { int sub = 1;
                    for (int w = 0; w < nw; w++) if (cls[(size_t)j * nw + w] & ~adj[(size_t)v * nw + w]) { sub = 0; break; }
                    if (sub && (best < 0 || sz[j] > sz[best])) best = j; }
                if (best >= 0) { cls[(size_t)best * nw + (v >> 6)] |= 1ull << (v & 63); sz[best]++; }
                else if (ncl + 1 >= nq) failed = 1;
                else { cls[(size_t)ncl * nw + (v >> 6)] |= 1ull << (v & 63); sz[ncl] = 1; ncl++; }
              }
            if (!failed) done_ok = 1; else ncl++;
        }
        s_amocls = ncl; if (!done_ok) s_amostop = 3; else unsat = 1;
        free(cls);
    }
    free(adj); free(gid); free(fl);
    #undef NLIT
    return unsat;
}


/* ---- EO: exactly-one rows + GF(2) Gauss (golden tests/eomodel.eo_stage). UNSAT-only. */
static int EOS = 0, s_eoen, s_eorows;
static int eo_run(int nunits_, const int *units_) {
    long W = (nvars + 16) >> 4, S = 1; while (S < W) S <<= 1;
    long D = (long)STORE_WORDS + 4096, ut = D - 1 - nunits_;
    s_eoen = nvars >= 1 && (long)(nvars + 1) * S + (long)(nvars + 2) * W + nvars + 1 + (nvars + 1) <= ut + 1 - (long)top;
    if (!s_eoen) return 0;
    int nw = (nvars + 1 + 63) / 64;
    u64 *adj = calloc((size_t)(nvars + 1) * nw, sizeof(u64));
    unsigned char *fl = calloc(nvars + 1, 1);
    for (u32 c = 0; c < top; c += LEN(c) + 3) if (LEN(c) >= 3) for (int k = 0; k < (int)LEN(c); k++) fl[LIT(c, k) >> 1] = LIT(c, k) & 1;
    #define NLIT(c, k) (LIT(c, k) ^ fl[LIT(c, k) >> 1])
    for (u32 c = 0; c < top; c += LEN(c) + 3)
        if (LEN(c) == 2 && (NLIT(c, 0) & 1) && (NLIT(c, 1) & 1)) {
            int a = LIT(c, 0) >> 1, b = LIT(c, 1) >> 1;
            adj[(size_t)a * nw + (b >> 6)] |= 1ull << (b & 63); adj[(size_t)b * nw + (a >> 6)] |= 1ull << (a & 63);
        }
    u64 *pool = malloc((size_t)(nvars + 2) * nw * sizeof(u64)); int *pv = malloc((nvars + 1) * sizeof(int));
    for (int v = 0; v <= nvars; v++) pv[v] = -1;
    int npiv = 0, unsat = 0; u64 *row = malloc(nw * sizeof(u64));
    /* returns 1 on 0 = 1 */
    #define EO_REDUCE() do { for (;;) { int hb = -1; \
        for (int w = nw - 1; w >= 0 && hb < 0; w--) { u64 x_ = w ? row[w] : (row[0] & ~1ull); if (x_) hb = w * 64 + 63 - __builtin_clzll(x_); } \
        if (hb < 0) { if (row[0] & 1) unsat = 1; break; } \
        if (pv[hb] >= 0) { u64 *q_ = pool + (size_t)pv[hb] * nw; for (int w = 0; w < nw; w++) row[w] ^= q_[w]; } \
        else { pv[hb] = npiv; memcpy(pool + (size_t)npiv * nw, row, nw * sizeof(u64)); npiv++; break; } } } while (0)
    for (int i = 0; i < nunits_ && !unsat; i++) {
        int l = units_[i] ^ fl[units_[i] >> 1], v = l >> 1; memset(row, 0, nw * sizeof(u64));
        row[v >> 6] |= 1ull << (v & 63); row[0] |= (u64)(1 - (l & 1)); EO_REDUCE();
    }
    s_eorows = 0;
    for (u32 c = 0; c < top && !unsat; c += LEN(c) + 3) {
        int L = LEN(c), ok = L >= 2;
        for (int k = 0; k < L && ok; k++) if (NLIT(c, k) & 1) ok = 0;
        for (int a = 0; a < L && ok; a++) for (int b = a + 1; b < L && ok; b++) {
            int va = LIT(c, a) >> 1, vb = LIT(c, b) >> 1;
            if (!((adj[(size_t)va * nw + (vb >> 6)] >> (vb & 63)) & 1)) ok = 0; }
        if (!ok) continue;
        s_eorows++; memset(row, 0, nw * sizeof(u64)); row[0] = 1;
        for (int k = 0; k < L; k++) { int v = LIT(c, k) >> 1; row[v >> 6] |= 1ull << (v & 63); }
        EO_REDUCE();
    }
    #undef EO_REDUCE
    free(adj); free(pool); free(pv); free(row); free(fl);
    #undef NLIT
    return unsat;
}

int main(int argc, char **argv) {
    const char *fn = NULL;
    for (int i = 1; i < argc; i++) {
        if (argv[i][0] == '-' && argv[i][1] && i + 1 < argc && argv[i][1] != 't') {
            char o = argv[i][1]; long long x = atoll(argv[++i]);
            switch (o) {
            case 'c': conflict_cap = x; break; case 'C': cycle_cap = x; break;
            case 'L': LUBY_UNIT = x; break; case 'R': REDUCE_FIRST = x; break;
            case 'I': REDUCE_INC = x; break; case 'S': STORE_WORDS = x; break;
            case 'V': RESERVE = x; break; case 'P': POLICY = x; break; case 'M': MINIMIZE = x; break;
            case 'G': EMA = x; break; case 'F': SLS_FLIPS = x; break; case 'Z': SLS_NOSEED = x; break; case 'X': SLS_ONLY = x; break; case 'Y': SLS_DRY = x; break; case 'W': SLS_WORDS = x; break; case 'T': TIER2 = x; break; case 'N': MAX_VARS = x; break; case 'J': XG = x; break; case 'k': AMO = x; break; case 'E': EOS = x; break; case 'A': TARGET = x; break; case 'B': MODES = x; break; case 'Q': SHUFFLE = x; break; case 'U': STABLE_UNIT = x; break; case 'K': MODE_FIRST = x; break;
            default: fprintf(stderr, "bad option %s\n", argv[i - 1]); return 2;
            }
        } else if (!strcmp(argv[i], "-t")) trace = 1;
        else fn = argv[i];
    }
    if (!fn) { fprintf(stderr, "usage: cdcl [opts] file\n"); return 2; }
    int ispipe; FILE *f = open_input(fn, &ispipe);
    if (!f) { perror(fn); return 2; }
    /* parse */
    int ch; long cap = 1 << 16; orig = malloc(cap * sizeof(int)); orign = 0;
    nvars = -1; ncls_in = 0;
    char line[1 << 16];
    while (fgets(line, sizeof line, f)) {
        if (line[0] == 'c') continue;
        if (line[0] == 'p') { sscanf(line, "p cnf %d %d", &nvars, &ncls_in); continue; }
        if (line[0] == '%') break;
        char *s = line, *e;
        for (;;) {
            long x = strtol(s, &e, 10); if (e == s) break; s = e;
            if (orign + 1 >= cap) { cap *= 2; orig = realloc(orig, cap * sizeof(int)); }
            orig[orign++] = (int)x;
        }
    }
    (void)ch;
    if (ispipe) pclose(f); else fclose(f);
    int result = 0, info = 0;
    if (nvars > MAX_VARS) { result = 3; info = 1; goto done; }
    int N = nvars + 1;
    st = calloc(STORE_WORDS + 8, sizeof(u32)); head = malloc(2 * N * sizeof(u32));
    val = calloc(N, 1); level = calloc(N, sizeof(int)); reason = calloc(N, sizeof(u32));
    trail = calloc(N, sizeof(int)); trail_lim = calloc(N + 1, sizeof(int));
    vprev = calloc(N, sizeof(int)); vnext = calloc(N, sizeof(int)); stamp = calloc(N, sizeof(u32));
    tgt = calloc(N, 1); phase = calloc(N, 1); seen = calloc(N, 1); lvlmark = calloc(N + 1, 1);
    out = calloc(N + 1, sizeof(int)); seen_list = calloc(N + 1, sizeof(int)); ana_stack = calloc(N + 1, sizeof(int));
    int *units = malloc((ncls_in + 1) * sizeof(int)), nunits = 0, empty = 0;
    int *cl = malloc((N + 1) * sizeof(int) * 2); unsigned char *mark = calloc(2 * N, 1);
    for (int l = 0; l < 2 * N; l++) head[l] = NIL;
    top = 0;
    /* load */
    {
        long i = 0;
        while (i < orign) {
            int L = 0, taut = 0;
            for (; orig[i] != 0; i++) {
                int x = orig[i]; int l = x > 0 ? 2 * x : -2 * x + 1;
                if (mark[l]) continue;
                if (mark[l ^ 1]) taut = 1;
                mark[l] = 1; cl[L++] = l;
            }
            i++;
            for (int k = 0; k < L; k++) mark[cl[k]] = 0;
            if (taut) continue;
            if (L == 0) { empty = 1; continue; }
            if (L == 1) { units[nunits++] = cl[0]; continue; }
            if (top + L + 3 > STORE_WORDS - LOAD_SLACK) { result = 3; info = 1; goto done; }
            u32 c = top; st[c] = L; for (int k = 0; k < L; k++) LIT(c, k) = cl[k];
            top += L + 3;
            push_watch(c, 0, cl[0]); push_watch(c, 1, cl[1]);
        }
    }
    if (empty) { result = 2; goto done; }
    if (XG) {   /* hw contract: enabled iff the scratch fits (docs/xor.md), units are rows */
        long ncand = 0; for (u32 c = 0; c < top; c += LEN(c) + 3) if (LEN(c) <= 7) ncand++;
        long E = 1; while (E <= ncand) E <<= 1;
        long W = (nvars + 16) >> 4, D = (long)STORE_WORDS + 4096, ut = D - 1 - nunits;   /* == tests/xgref.py */
        nunits_out = nunits;
        s_xgen = nvars >= 1 && 17 * E + (long)(nvars + 2) * W + (nvars + 1) <= ut + 1 - (long)top;
        if (s_xgen) {
            long t = 1; while (t <= ncand + nunits) t <<= 1;
            XG_TSIZE = (int)t; XG_TFILL = (int)t; XG_MAXPROBE = 0; XG_MAXPIV = 0; XG_CAP = 0; XG_UNITS = 1;
            if (xg_run(nunits, units)) { result = 2; info = 16; goto done; }
        }
    }
    if (AMO && amo_run(nunits)) { result = 2; info = 32; goto done; }
    if (EOS && eo_run(nunits, units)) { result = 2; info = 64; goto done; }
    rng_state = 0x2545F491u;
    if (SLS_DRY) sls_run();
    else if (SLS_FLIPS && sls_run()) { result = 1; goto check; }
    if (SLS_ONLY) { result = 0; goto done; }
    trail_size = qhead = dlevel = 0;
    for (int i = 0; i < nunits; i++) {
        int u = units[i];
        if (value(u) == -1) { result = 2; goto done; }
        if (value(u) == 1) continue;
        assign(u, 0, NIL);
    }
    /* VMTF init */
    first_v = last_v = 0; bumped = 0;
    if (SHUFFLE) {   /* experiment only: permuted initial VMTF order */
        int *perm = malloc((nvars + 1) * sizeof(int)); u32 x = 0x9E3779B9u * (u32)SHUFFLE;
        for (int v = 1; v <= nvars; v++) perm[v] = v;
        for (int v = nvars; v > 1; v--) { x ^= x << 13; x ^= x >> 17; x ^= x << 5; int j = 1 + x % v; int t = perm[v]; perm[v] = perm[j]; perm[j] = t; }
        for (int i = 1; i <= nvars; i++) { q_append(perm[i]); stamp[perm[i]] = (u32)++bumped; }
        free(perm);
    } else
    for (int v = 1; v <= nvars; v++) { q_append(v); stamp[v] = (u32)++bumped; }
    search_v = last_v;
    stamp[0] = 0; /* search_v==0 only if nvars==0 */
    {
        u64 restart_count = 0, restart_limit = LUBY_UNIT; u64 lu = 1, lv = 1;
        long learned_since_reduce = 0, reduce_limit = REDUCE_FIRST;
        int stable = 0; u64 mode_start = 0, mode_len = MODE_FIRST; int tgt_best = 0;
        for (;;) {
            u32 confl = propagate();
            if (confl != NIL) {
                if (dlevel == 0) { result = 2; break; }
                if (TARGET && (TARGET == 1 || stable) && trail_lim[dlevel] > tgt_best) {
                    tgt_best = trail_lim[dlevel];
                    for (int i = 0; i < tgt_best; i++) tgt[trail[i] >> 1] = !(trail[i] & 1);
                    s_tgtcopy += tgt_best;
                }
                if (analyze(confl) < 0) { result = 0; info = 3; break; }
                backtrack(bt_level);
                if (outn == 1) assign(out[0], 0, NIL);
                else {
                    int emergency = 0;
                    if (top + outn + 3 > STORE_WORDS) {     /* store full: reduce now */
                        backtrack(0); reduce(); s_emerg++; emergency = 1;
                        learned_since_reduce = 0; reduce_limit += REDUCE_INC;
                        if (top + outn + 3 > STORE_WORDS) { result = 0; info = 2; break; }
                    }
                    u32 c = top; st[c] = outn | (1u << 12) | ((u32)glue_flag << 13) | ((u32)last_lbd << 15);
                    for (int k = 0; k < outn; k++) LIT(c, k) = out[k];
                    top += outn + 3; n_learned++;
                    push_watch(c, 0, out[0]); push_watch(c, 1, out[1]);
                    learned_since_reduce++;
                    if (!emergency) assign(out[0], bt_level, c);
                }
                s_conf++; restart_count++;
                { u64 x = (u64)last_lbd << 16; ema_fast += (x >> 5) - (ema_fast >> 5); ema_slow += (x >> 12) - (ema_slow >> 12); }
                if (trace) printf("k %llu %d %d %d %08x\n", (unsigned long long)s_conf,
                                  (out[0] & 1) ? -(out[0] >> 1) : (out[0] >> 1), outn, bt_level, learn_hash);
                if (s_conf >= conflict_cap) { result = 0; info = 9; break; }
                if ((s_conf & 255) == 0 && cost() >= cycle_cap) { result = 0; info = 9; break; }
                continue;
            }
            if (MODES && s_conf - mode_start >= mode_len) {   /* focused <-> stable */
                stable = !stable; mode_start = s_conf; if (!stable) mode_len *= 2;
                backtrack(0); restart_count = 0; s_restarts++; tgt_best = 0;
                lu = lv = 1; restart_limit = STABLE_UNIT;
            } else
            if ((EMA && !stable) ? (restart_count >= 50 && s_conf > 4096 && ema_fast * 4 > ema_slow * 5) : restart_count >= restart_limit) {
                backtrack(0); restart_count = 0; s_restarts++; if (TARGET != 3) tgt_best = 0;
                if ((lu & (0 - lu)) == lv) { lu++; lv = 1; } else lv *= 2;
                restart_limit = lv * (stable ? STABLE_UNIT : LUBY_UNIT);
            }
            if (learned_since_reduce >= reduce_limit || (RESERVE && top > STORE_WORDS - RESERVE && learned_since_reduce > 0)) {
                backtrack(0); reduce();
                learned_since_reduce = 0; reduce_limit += REDUCE_INC;
            }
            int v = search_v;
            while (v && val[v]) { v = vprev[v]; s_pickwalk++; }
            if (!v) { result = 1; break; }
            search_v = v;
            s_dec++; dlevel++; trail_lim[dlevel] = trail_size;
            int l = 2 * v + (((TARGET && (TARGET != 2 || stable)) ? tgt[v] : phase[v]) ? 0 : 1);
            if (trace) printf("d %d\n", (l & 1) ? -v : v);
            assign(l, dlevel, NIL);
        }
    }
check:
    if (result == 1) {
        /* verify model against the original clauses */
        long i = 0; int ok = 1;
        while (i < orign) {
            int sat = 0;
            for (; orig[i]; i++) { int x = orig[i]; int v = x > 0 ? x : -x; if ((x > 0) == (val[v] == 1)) sat = 1; }
            i++; if (!sat) ok = 0;
        }
        for (int v = 1; v <= nvars; v++) if (!val[v]) ok = 0;
        if (!ok) { printf("MODEL_ERROR "); }
    }
done:
    cyc = cost();
    if (EOS) printf("eo_en=%d eo_rows=%d ", s_eoen, s_eorows);
    if (AMO) printf("amo_en=%d amo_q=%d amo_cls=%d amo_stop=%d amo_att=%d ", s_amoen, s_amoq, s_amocls, s_amostop, s_amoatt);
    if (XG) printf("xg_en=%d xg_cyc=%llu xg_rows=%llu xg_piv=%llu xg_ent=%llu xg_probes=%llu xg_stop=%d ", s_xgen, (unsigned long long)s_xgcyc, (unsigned long long)(s_xgen ? s_xgrows2 + nunits_out : 0), (unsigned long long)s_xgpiv, (unsigned long long)s_xgent, (unsigned long long)s_xgprobes, s_xgstop);
    printf("res=%s info=%d conflicts=%llu decisions=%llu props=%llu visits=%llu scans=%llu moves=%llu "
           "sls_flips=%llu restarts=%llu emerg=%llu reduces=%llu learnlits=%llu top=%u est_cycles=%llu est_s50=%.3f\n",
           res_name[result], info, (unsigned long long)s_conf, (unsigned long long)s_dec,
           (unsigned long long)s_prop, (unsigned long long)s_visit, (unsigned long long)s_scan,
           (unsigned long long)s_move, (unsigned long long)s_sls_flips, (unsigned long long)s_restarts, (unsigned long long)s_emerg, (unsigned long long)s_reduces,
           (unsigned long long)s_learnlits, top, (unsigned long long)cyc, cyc / 50e6);
    return 0;
}
