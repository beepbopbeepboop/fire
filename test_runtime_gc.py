#!/usr/bin/env python3
"""The conservative collector (runtime/fire_gc.inc; on by default, MOJO_GC=0 / -DMOJO_NO_GC off).

Each case is a small C program that includes fire_runtime.c, built with the default (collector on). What is checked is the contract that makes collecting safe, not its speed:

  - an unreachable block is freed and a reachable one never is (stack, global, heap chain, a
    block reachable only through another block);
  - a cycle is freed;
  - a NOSCAN block (strdup) does not keep what its bytes look like they point at alive;
  - realloc and free keep the table consistent (a freed-then-reused address is not stale);
  - collection stress: a linked structure is built while a collection runs on every 7th
    allocation, and every node is still intact at the end;
  - the threshold is NET heap growth (a freed block is credited back), so allocate-then-free churn
    never collects while real growth still does;
  - with MOJO_GC=0 nothing is ever freed by the collector.
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import run_captured  # noqa: E402
RUNTIME_DIR = os.path.join(HERE, 'runtime')

PRELUDE = ('#include "fire_runtime.c"\n'
           'size_t mojo_gc_collect_now(void);\n'
           'size_t mojo_gc_tracked_blocks(void);\n')

KEPT = r'''
typedef struct Node { struct Node *next; long v; } Node;
static Node *g_keep;
static Node *mk(long v, Node *next) { Node *n = malloc(sizeof *n); n->v = v; n->next = next; return n; }
int main(void) {
    size_t base = mojo_gc_collect_now();
    g_keep = mk(1, mk(2, mk(3, 0)));              /* reachable through a global, three deep */
    Node *onstack = mk(10, 0);                    /* reachable through a local */
    for (int i = 0; i < 1000; i++) mk(i, 0);      /* garbage */
    size_t before = mojo_gc_tracked_blocks();
    size_t after = mojo_gc_collect_now();
    if (before - after < 990) { printf("FAIL freed only %zu\n", before - after); return 1; }
    if (after < base + 4 || after > base + 6) { printf("FAIL kept %zu, want 4\n", after - base); return 1; }
    if (g_keep->next->next->v != 3 || onstack->v != 10) { printf("FAIL contents\n"); return 1; }
    printf("OK\n");
    return 0;
}
'''

CYCLE = r'''
typedef struct Node { struct Node *a, *b; } Node;
static Node *g_root;
static void make_cycle(void) {
    Node *x = malloc(sizeof(Node)), *y = malloc(sizeof(Node));
    x->a = y; y->a = x; x->b = y->b = 0;
}
int main(void) {
    size_t base = mojo_gc_collect_now();
    make_cycle();
    g_root = malloc(sizeof(Node));
    g_root->a = malloc(sizeof(Node));
    g_root->a->a = malloc(sizeof(Node));
    g_root->a->a->a = g_root->a->a->b = g_root->a->b = g_root->b = 0;
    size_t after = mojo_gc_collect_now();
    if (after < base + 3 || after > base + 6) { printf("FAIL kept %zu, want 3 (+ stale-stack slack)\n", after - base); return 1; }
    printf("OK\n");
    return 0;
}
'''

NOSCAN = r'''
static char *g_holders[200];
__attribute__((noinline)) static void make_holders(void) {
    for (int i = 0; i < 200; i++) {
        void **victim = malloc(64);
        char *holder = strdup("0123456789abcdef0123456789abcdef");
        memcpy(holder, &victim, sizeof victim);   /* the text now looks like a pointer to victim */
        g_holders[i] = holder;
    }
}
int main(void) {
    size_t base = mojo_gc_collect_now();
    make_holders();
    size_t after = mojo_gc_collect_now();
    /* 200 strdup blocks stay (reachable from the global). Were their bytes scanned, 200 victims would too. */
    if (after < base + 200 || after > base + 203) { printf("FAIL kept %zu, want 200..203\n", after - base); return 1; }
    printf("OK %zu\n", after - base);
    return 0;
}
'''

REALLOC = r'''
int main(void) {
    size_t base = mojo_gc_collect_now();
    char *a = malloc(8);
    for (int i = 1; i <= 200; i++) { a = realloc(a, 8 + i * 64); memset(a, i, 8 + i * 64); }
    char *b = malloc(100); free(b);
    char *c = malloc(100); memset(c, 7, 100);     /* may reuse b's address */
    size_t after = mojo_gc_collect_now();
    if (after != base + 2) { printf("FAIL tracked %zu, want 2\n", after - base); return 1; }
    if (a[8] != (char)200 || c[99] != 7) { printf("FAIL contents\n"); return 1; }
    free(a); free(c);
    if (mojo_gc_collect_now() != base) { printf("FAIL leaked after free\n"); return 1; }
    printf("OK\n");
    return 0;
}
'''

INTERIOR = r'''
static char *g_inner;
__attribute__((noinline)) static void make(void) {
    char *blk = malloc(64);
    memcpy(blk, "interior", 9);
    g_inner = blk + 8;                            /* the only reference points INTO the block */
}
int main(void) {
    size_t base = mojo_gc_collect_now();
    make();
    for (int i = 0; i < 100; i++) (void)malloc(32);
    size_t after = mojo_gc_collect_now();
    if (after < base + 1 || after > base + 4) { printf("FAIL kept %zu\n", after - base); return 1; }
    if (memcmp(g_inner - 8, "interior", 9) != 0) { printf("FAIL block was freed\n"); return 1; }
    g_inner = 0;
    printf("OK\n");
    return 0;
}
'''

STRESS = r'''
typedef struct Node { struct Node *next; char *name; long v; } Node;
static Node *head;
int main(void) {
    char buf[32];
    for (long i = 0; i < 4000; i++) {
        Node *n = malloc(sizeof *n);
        snprintf(buf, sizeof buf, "node-%ld", i);
        n->name = strdup(buf);
        n->v = i;
        n->next = head;
        head = n;
        if (i % 3 == 0) { char *junk = malloc(1 + (i % 50)); junk[0] = 1; }
    }
    long count = 0;
    for (Node *n = head; n; n = n->next) {
        snprintf(buf, sizeof buf, "node-%ld", n->v);
        if (strcmp(buf, n->name) != 0 || n->v != 3999 - count) { printf("FAIL at %ld\n", count); return 1; }
        count++;
    }
    if (count != 4000) { printf("FAIL count %ld\n", count); return 1; }
    printf("OK\n");
    return 0;
}
'''

OFF = r'''
int main(void) {
    size_t base = mojo_gc_tracked_blocks();
    for (int i = 0; i < 1000; i++) (void)malloc(16);
    mojo_gc_collect_now();
    size_t after = mojo_gc_tracked_blocks();
    if (after - base < 1000) { printf("FAIL collected with the collector off (%zu)\n", after - base); return 1; }
    printf("OK\n");
    return 0;
}
'''

CHURN = r'''
static void *g_held[64];
int main(void) {
    mojo_gc_collect_now();
    unsigned long long base = _gc_ncollect;
    for (int i = 0; i < 200; i++) { void *p = malloc(1 << 20); free(p); }
    if (_gc_ncollect != base) {
        printf("FAIL %llu collections for allocate-then-free churn\n", _gc_ncollect - base);
        return 1;
    }
    /* net growth still triggers a collection */
    for (int i = 0; i < 64; i++) g_held[i] = malloc(1 << 20);
    if (_gc_ncollect == base) { printf("FAIL no collection for 64 MB of net growth\n"); return 1; }
    printf("OK\n");
    return 0;
}
'''

KINDS = r'''
int main(void) {
    for (int i = 0; i < 400000; i++) {             /* one short-lived described list each */
        MojoList *l = mojo_list_new();
        mojo_list_append_str(l, "x");
        if (i % 2000 == 1999) mojo_gc_collect_now();
    }
    if (_reg_kinds.cap > (1u << 15)) {
        printf("FAIL kinds table has %llu rows for ~2000 live lists\n", (unsigned long long)_reg_kinds.cap);
        return 1;
    }
    printf("OK\n");
    return 0;
}
'''

CASES = [
    ('the kinds table is sized by the live lists, not by every list that ever had a row', {'MOJO_GC': '1'}, KINDS),
    ('unreachable freed, reachable kept', {'MOJO_GC': '1'}, KEPT),
    ('a cycle is freed; a block reachable only through a block is kept', {'MOJO_GC': '1'}, CYCLE),
    ('strdup blocks are not scanned', {'MOJO_GC': '1'}, NOSCAN),
    ('a pointer into the middle of a block keeps the block', {'MOJO_GC': '1'}, INTERIOR),
    ('realloc and free keep the table consistent', {'MOJO_GC': '1'}, REALLOC),
    ('stress: collect on every 7th allocation while a list is built and walked',
     {'MOJO_GC_STRESS': '7'}, STRESS),
    ('with MOJO_GC=0 nothing is collected', {'MOJO_GC': '0'}, OFF),
    ('the threshold counts net growth: allocate-then-free churn does not collect',
     {'MOJO_GC': '1', 'MOJO_GC_MB': '16'}, CHURN),
]

SITES = r'''
static void *kept[1000];
__attribute__((noinline)) static void make_kept(void) {
    for (int i = 0; i < 1000; i++) kept[i] = mojo_gc_malloc(4096);
}
int main(void) {
    make_kept();
    mojo_gc_collect_now();
    printf("OK\\n");
    return 0;
}
'''


def run_case(body, env, td, want_err=None):
    src = os.path.join(td, 'c.c')
    exe = os.path.join(td, 'c')
    with open(src, 'w') as f:
        f.write(PRELUDE + body)
    b = subprocess.run(['cc', '-O0', '-I', RUNTIME_DIR, src, '-o', exe, '-lm'],
                       capture_output=True, text=True)
    if b.returncode != 0:
        return 'build failed: ' + b.stderr[-800:]
    e = dict(os.environ)
    for k in ('MOJO_GC', 'MOJO_GC_STRESS', 'MOJO_GC_MB', 'MOJO_GC_STATS', 'MOJO_GC_SITES'):
        e.pop(k, None)
    e.update(env)
    r = run_captured([exe],  text=True, env=e)
    if r.returncode != 0 or not r.stdout.startswith('OK'):
        return 'exit %d: %s %s' % (r.returncode, r.stdout.strip()[:300], r.stderr.strip()[-300:])
    if want_err and not re.search(want_err, r.stderr):
        return 'stderr does not match %r: %s' % (want_err, r.stderr.strip()[-300:])
    return None


def main():
    fails = []
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as td:
        for name, env, body in CASES:
            err = run_case(body, env, td)
            print(('FAIL  ' if err else 'ok    ') + name + ('\n      ' + err if err else ''))
            if err:
                fails.append(name)
        name = 'MOJO_GC_SITES names the call chain holding the live bytes'
        err = run_case(SITES, {'MOJO_GC': '1', 'MOJO_GC_STATS': '1', 'MOJO_GC_SITES': '3'}, td,
                       r'mojo-gc site 3\.9 MB 1000 objs:.*make_kept')
        print(('FAIL  ' if err else 'ok    ') + name + ('\n      ' + err if err else ''))
        if err:
            fails.append(name)
    total = len(CASES) + 1
    print('%d/%d passed' % (total - len(fails), total))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
