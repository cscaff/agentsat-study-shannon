/* probSAT-style stochastic local search experiment (not part of v1).
 * Usage: sls [-f maxflips] [-s seed] [-b cb*100] file.cnf[.xz]
 * Break computed on the fly (hardware-friendly: walk occurrence list of the literal
 * that would become false, count clauses with numTrue==1). Prints flips and est cycles.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <math.h>
typedef uint64_t u64;
static u64 rs = 88172645463325252ull;
static inline u64 rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return rs; }

int main(int argc, char **argv) {
    u64 maxflips = 100000000ull; double cb = 2.06; int poly = 1; const char *fn = 0;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "-f")) maxflips = atoll(argv[++i]);
        else if (!strcmp(argv[i], "-s")) rs = atoll(argv[++i]) * 2654435761ull + 1;
        else if (!strcmp(argv[i], "-b")) cb = atof(argv[++i]);
        else if (!strcmp(argv[i], "-e")) poly = 0;
        else fn = argv[i];
    }
    char cmd[4096]; snprintf(cmd, sizeof cmd, "xzcat -f '%s'", fn);
    FILE *f = popen(cmd, "r");
    int nv = 0, nc = 0; char line[1 << 16];
    int *lits = 0; long nl = 0, cap = 0; int *cstart = 0; int ci = 0;
    while (fgets(line, sizeof line, f)) {
        if (line[0] == 'c') continue;
        if (line[0] == 'p') { sscanf(line, "p cnf %d %d", &nv, &nc); cstart = malloc((nc + 2) * sizeof(int)); cstart[0] = 0; continue; }
        char *s = line, *e;
        for (;;) { long x = strtol(s, &e, 10); if (e == s) break; s = e;
            if (x == 0) { cstart[++ci] = nl; continue; }
            if (nl >= cap) { cap = cap ? 2 * cap : 1 << 16; lits = realloc(lits, cap * sizeof(int)); }
            lits[nl++] = (int)x; }
    }
    pclose(f); nc = ci;
    /* occurrence lists per literal index (2v / 2v+1) */
    int L2 = 2 * (nv + 1); int *ocnt = calloc(L2 + 1, sizeof(int));
    #define LI(x) ((x) > 0 ? 2 * (x) : -2 * (x) + 1)
    for (long i = 0; i < nl; i++) ocnt[LI(lits[i]) + 1]++;
    for (int i = 0; i < L2; i++) ocnt[i + 1] += ocnt[i];
    int *occ = malloc(nl * sizeof(int)); int *opos = calloc(L2 + 1, sizeof(int)); memcpy(opos, ocnt, (L2 + 1) * sizeof(int));
    for (int c = 0; c < nc; c++) for (int k = cstart[c]; k < cstart[c + 1]; k++) occ[opos[LI(lits[k])]++] = c;
    char *a = calloc(nv + 1, 1); int *ntrue = calloc(nc, sizeof(int));
    int *ul = malloc(nc * sizeof(int)), *upos = malloc(nc * sizeof(int)), nu = 0;
    for (int v = 1; v <= nv; v++) a[v] = rnd() & 1;
    for (int c = 0; c < nc; c++) { for (int k = cstart[c]; k < cstart[c + 1]; k++) { int x = lits[k]; if ((x > 0) == a[abs(x)]) ntrue[c]++; }
        if (!ntrue[c]) { upos[c] = nu; ul[nu++] = c; } }
    double probs[64]; for (int b = 0; b < 64; b++) probs[b] = poly ? pow(1.0 + b, -cb) : pow(cb, -b);
    u64 flips = 0, cost = 0; double pr[256]; int cand[256];
    while (nu && flips < maxflips) {
        int c = ul[rnd() % nu]; int n = 0; double sum = 0;
        for (int k = cstart[c]; k < cstart[c + 1]; k++) {
            int x = lits[k], v = abs(x); /* x false now; flipping v makes lit -x... the true lit of v is -x */
            int tl = LI(-x); int br = 0;
            for (int j = ocnt[tl]; j < ocnt[tl + 1]; j++) { cost++; if (ntrue[occ[j]] == 1) br++; }
            cand[n] = v; pr[n] = probs[br < 63 ? br : 63]; sum += pr[n]; n++; cost += 2;
        }
        double r = (rnd() >> 11) * (1.0 / 9007199254740992.0) * sum; int i = 0;
        while (i < n - 1 && r >= pr[i]) { r -= pr[i]; i++; }
        int v = cand[i]; a[v] ^= 1; flips++;
        int nt = a[v] ? 2 * v : 2 * v + 1, nf = nt ^ 1;
        for (int j = ocnt[nt]; j < ocnt[nt + 1]; j++) { int d = occ[j]; cost++; if (ntrue[d]++ == 0) { int p = upos[d]; ul[p] = ul[--nu]; upos[ul[p]] = p; } }
        for (int j = ocnt[nf]; j < ocnt[nf + 1]; j++) { int d = occ[j]; cost++; if (--ntrue[d] == 0) { upos[d] = nu; ul[nu++] = d; } }
        cost += 4;
    }
    if (!nu) { for (int c = 0; c < nc; c++) { int ok = 0; for (int k = cstart[c]; k < cstart[c + 1]; k++) { int x = lits[k]; if ((x > 0) == a[abs(x)]) ok = 1; } if (!ok) { printf("BUG\n"); return 1; } } }
    printf("res=%s flips=%llu est_cycles=%llu est_s50=%.3f\n", nu ? "UNKNOWN" : "SAT", (unsigned long long)flips, (unsigned long long)cost, cost / 50e6);
    return 0;
}
