/* Team Shannon C reference model of docs/algorithm.md (v1).
 * Usage: cdcl [options] file.cnf[.xz]
 *   -c N   conflict cap (UNKNOWN when reached)      -C N  estimated-cycle cap
 *   -t     trace: one line per conflict "k <conflicts> <uip lit> <len> <B> <hash>"
 *          and per decision "d <lit>"
 *   -L N luby unit  -R N reduce first  -I N reduce inc  -S N store words  -V N reserve
 *   -P N reduce policy (0 = v1)  -M minimize (v2 proposal, 0 = off)
 * Output: one line of key=value. Exit 0 always; result in "res=".
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#define NIL 0xFFFFu
typedef uint32_t u32; typedef uint64_t u64;

static int LUBY_UNIT = 256, REDUCE_FIRST = 2000, REDUCE_INC = 300, POLICY = 0, MINIMIZE = 0;
static u32 STORE_WORDS = 65536, RESERVE = 0, LOAD_SLACK = 1024;
static int MAX_VARS = 4095;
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
           s_reduce_words, s_reduce_lits, s_restarts, s_minimized, s_dequeue, s_emerg;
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
    glue_flag = lbd <= 2;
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
    return 2 * s_dequeue            /* read trail lit, read head */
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
         + 6 * s_reduces * (u64)nvars;  /* head clears + rebuild (approx) */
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

static const char *res_name[] = {"UNKNOWN", "SAT", "UNSAT", "REJECTED"};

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
    phase = calloc(N, 1); seen = calloc(N, 1); lvlmark = calloc(N + 1, 1);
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
    trail_size = qhead = dlevel = 0;
    for (int i = 0; i < nunits; i++) {
        int u = units[i];
        if (value(u) == -1) { result = 2; goto done; }
        if (value(u) == 1) continue;
        assign(u, 0, NIL);
    }
    /* VMTF init */
    first_v = last_v = 0; bumped = 0;
    for (int v = 1; v <= nvars; v++) { q_append(v); stamp[v] = (u32)++bumped; }
    search_v = last_v;
    stamp[0] = 0; /* search_v==0 only if nvars==0 */
    {
        u64 restart_count = 0, restart_limit = LUBY_UNIT; u64 lu = 1, lv = 1;
        long learned_since_reduce = 0, reduce_limit = REDUCE_FIRST;
        for (;;) {
            u32 confl = propagate();
            if (confl != NIL) {
                if (dlevel == 0) { result = 2; break; }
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
                    u32 c = top; st[c] = outn | (1u << 12) | ((u32)glue_flag << 13);
                    for (int k = 0; k < outn; k++) LIT(c, k) = out[k];
                    top += outn + 3; n_learned++;
                    push_watch(c, 0, out[0]); push_watch(c, 1, out[1]);
                    learned_since_reduce++;
                    if (!emergency) assign(out[0], bt_level, c);
                }
                s_conf++; restart_count++;
                if (trace) printf("k %llu %d %d %d %08x\n", (unsigned long long)s_conf,
                                  (out[0] & 1) ? -(out[0] >> 1) : (out[0] >> 1), outn, bt_level, learn_hash);
                if (s_conf >= conflict_cap) { result = 0; info = 9; break; }
                if ((s_conf & 255) == 0 && cost() >= cycle_cap) { result = 0; info = 9; break; }
                continue;
            }
            if (restart_count >= restart_limit) {
                backtrack(0); restart_count = 0; s_restarts++;
                if ((lu & (0 - lu)) == lv) { lu++; lv = 1; } else lv *= 2;
                restart_limit = lv * LUBY_UNIT;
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
            int l = 2 * v + (phase[v] ? 0 : 1);
            if (trace) printf("d %d\n", (l & 1) ? -v : v);
            assign(l, dlevel, NIL);
        }
    }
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
    printf("res=%s info=%d conflicts=%llu decisions=%llu props=%llu visits=%llu scans=%llu moves=%llu "
           "restarts=%llu emerg=%llu reduces=%llu learnlits=%llu top=%u est_cycles=%llu est_s50=%.3f\n",
           res_name[result], info, (unsigned long long)s_conf, (unsigned long long)s_dec,
           (unsigned long long)s_prop, (unsigned long long)s_visit, (unsigned long long)s_scan,
           (unsigned long long)s_move, (unsigned long long)s_restarts, (unsigned long long)s_emerg, (unsigned long long)s_reduces,
           (unsigned long long)s_learnlits, top, (unsigned long long)cyc, cyc / 50e6);
    return 0;
}
