# The runtime garbage collector

Quick knowledge transfer for fixing a collector bug. Assumes you know what mark-sweep is.

## What and why

The compiled runtime used to never free, so the self-hosted compiler (`stage2/mojo --dump-full fire.py`)
needed hundreds of GB for ~10 GB of live data (the fresh-operand free census (commit history, 2026-12-08)).
Our collector is **conservative, non-moving mark-sweep on top of libc `malloc`**, **always on**: every C
translation unit that includes `fire_alloc_census.h` defines `MOJO_GC` unless it says `-DMOJO_NO_GC` (or is the
allocation census build), and at run time collection happens unless `MOJO_GC=0` is in the environment
(`MOJO_GC_STRESS=n` overrides `MOJO_GC=0`). With the default 256 MB first threshold a small program never actually
collects; use `MOJO_GC_MB` or `MOJO_GC_STRESS` to exercise it. Values here are untyped `int64_t` words, so it needs no type information: any
word equal to (or pointing into) a tracked block is a reference. A false positive keeps garbage; it never
frees live data.

Code: `runtime/fire_gc.inc` (collector, included by `fire_runtime.c`), redirect macros in
`runtime/fire_alloc_census.h`, weak-table registrations in `fire_runtime.c` (`_pr_*`, `_kinds_*`), coroutine
roots in `fire_coro.c`. Every `malloc/calloc/realloc/free/strdup/strndup` from a C unit goes to a block table
(address -> size, flags). Collection runs inside an allocation once bytes-since-last reach
`max(MOJO_GC_MB, MOJO_GC_FACTOR x live bytes)` (factor default 2: a collection costs time proportional to the live heap, and on the full self-compile 72% of the wall clock was collecting at factor 1). The first threshold is 256 MB (it was 1024): the threshold counts requested bytes, not the block table, malloc rounding or the kinds rows of dead lists, so for small blocks the footprint is several times it; self-hosted `--dump` of `mojo/middle/comptime.py` peaked at 5.8 GB with 1024 and 3.2 GB with 256, in the same CPU time.

## Roots

Machine stack + registers (`setjmp` + `__builtin_unwind_init`, then `[frame address, stack base)` where the base is
`pthread_get_stackaddr_np` on macOS, `pthread_getattr_np` on Linux); `__DATA`/`__DATA_DIRTY` of every dyld image
except `/usr/lib/` and `/System/` (macOS only; Linux relies on `mojo_gc_add_root`); every word is read with
ASan instrumentation off (`_GC_SCANNER`); ranges from `mojo_gc_add_root` (every coroutine
stack; a collection that starts on one bounds the parked main stack with `mojo_coro_outer_sp()`, or frees
nothing if unknown). Interior pointers (`block + 8` is how the kinds buffer is held) resolve through an
address-sorted copy of the table built once per collection.

**Memory the collector cannot see is not scanned**: `fopen`/`getline`/C++ `new`/libraries/`mmap`. A tracked
block referenced only from there is freed. Don't keep the only reference to a runtime value in C++ memory
(`mojo_gc_disable_forever()` exists for that; nothing calls it today, including the async runtime).
Fresh `malloc`/`calloc` blocks are zero-filled (`MOJO_GC_ZERO=0` skips it) because compiled code reads
never-written bytes that were only ever fresh zero pages before blocks were recycled. `strdup`/`strndup` blocks
are `NOSCAN` (never scanned for references).

## Weak tables (easy to get wrong)

Address sets (`_PtrReg` registries) and the per-list kinds rows (`_reg_kinds`) name blocks without owning
them. If scanned they would keep everything alive, so:

- allocate their storage **raw**: `(calloc)(...)`/`(free)(...)` (the parentheses suppress the redirect macro);
- register `mojo_gc_register_weak(mark, sweep)`. `mark()` runs to a fixpoint after root marking: a table whose
  rows own payload marks it for every row whose key is alive (`mojo_gc_mark_ptr`). `sweep()` runs once before
  freeing: drop entries whose key is dead (`mojo_gc_ptr_dead`; untracked keys such as stack lists are never dead).
- **A sweep must not move or free storage a caller may be holding.** `_list_word_push` holds a `_KindRow *`
  across a `malloc`, so kinds sweeping tombstones rows in place (`_KINDS_TOMB`); `_kinds_grow` compacts.

The default (ordinary redirected allocation) is safe; weak is an opt-in optimisation.

## Environment

`MOJO_GC=0` off · `MOJO_GC_MB=n` first threshold (default 256) · `MOJO_GC_FACTOR=n` (default 2) · `MOJO_GC_STRESS=n` collect every nth
allocation · `MOJO_GC_STATS=1` per-collection line · `MOJO_GC_DEBUG=1` list every freed block · `MOJO_GC_POISON=1` fill dead blocks with 0xDD and keep them (a premature free faults at its first use, with the user's backtrace) ·
`MOJO_GC_ZERO=0` skip zero-fill ·
`-DMOJO_NO_GC` build a unit without the redirect. Knobs are read once, at the first tracked allocation.

## Debugging: small programs, not the self-compile

If the collector is wrong in the large it is wrong in the small.

1. `python3 tools/gc_stress.py -N 1` (also `-N 17`): builds each program in `tools/pydiff_corpus` once, runs it
   with `MOJO_GC=0` (the baseline) and with `MOJO_GC_STRESS=N`, requires identical stdout and exit code; a
   program whose baseline does not build or exit cleanly is skipped. Flags: `-N`, `-j`, `--keep` (executables
   under `build/gc_stress/`), `--only SUBSTR`, `--limit K`, and any dir/file arguments. Exit 0 only if nothing diverged.
2. Reduce by hand: `python3 fire.py build t.py -o t; MOJO_GC_STRESS=1 ./t`.
3. `MOJO_GC_STRESS=1 lldb -b -o run -o 'bt 14' ./t`. A runtime function crashing on a stale pointer means a
   reference form the collector doesn't see: interior pointer, raw/C++ memory, a registry row.
4. `MOJO_GC_DEBUG=1` shows what was freed (first bytes identify the object kind).
5. Add a case to `test_runtime_gc.py` (C program that includes `fire_runtime.c`) for every fix.
6. Real check: `stage2/mojo --dump <small file>` with `MOJO_GC_MB=4 MOJO_GC_STATS=1`; rebuild stage 2 with
   `python3 tools/suite.py bootstrap-stage1-transitive bootstrap-stage2-cc` under `tools/memcap.py` (~7 min).

Pitfalls:

- The runtime is also compiled into `build/libmojostdlib.<arch>.dylib`: rerun `build_stdlib_dylib.py` after
  editing `runtime/`. The cache key is `cas.py::_RUNTIME_SOURCES`; add any new runtime file the runtime includes
  (it once missed `fire_gc.inc` and served a stale dylib).
- Address-dependent programs diverge under stress without being collector bugs. Known: `sorted(...,
  key=lambda p: p[0])` with an erased string key compares key addresses
  (`tools/pydiff_corpus/funcs/40_sort_stable_multikey.py`).
- Stale stack values retain garbage: assertions on "freed exactly N" need slack.

## Cost and limits

A collection that cannot bound the machine stack (running on a coroutine stack with no known outer sp) frees nothing.
A collection is O(live heap) plus an O(n log n) sort for interior lookups (~1.5 s at 18M objects). Not done:
per-page interior index, `NOSCAN` at more allocation sites (only `strdup`/`strndup` today), generational
treatment of long-lived AST data. Limits: conservative (no compaction); interior pointers only within
`[ptr, ptr+size)`; single-threaded; macOS only (dyld image walk, `pthread_get_stackaddr_np`); standalone
coroutine tests get weak libc fallbacks (`MOJO_GC_WEAK_FALLBACK`) and so never collect; `strdup` is
redirected only inside `fire_runtime.c`.

## Per-module build as the debugging loop (2026-12-10)

Debug a self-host divergence on ONE module, not the closure: `fire.py dylib <file.py>` compiles a
single module in seconds (CAS-cached) and shows its own gcc errors. All 90 closure modules build
this way; run them six at a time, never through the serial `fire.py dylib <all files>`.
