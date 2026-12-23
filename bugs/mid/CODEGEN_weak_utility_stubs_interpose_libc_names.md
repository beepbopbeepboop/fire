# CODEGEN: the weak `_util_pairs` utility stubs interpose real libc functions in every compiled program

**Area:** generated-program C preamble — `mojo/backend_gimple/module_gen.py`
(`_gmh_guarded_stub`, emitted by `_gmp_emit_utility_stubs` for every name in
`_util_pairs` that the module does not define/import itself).
**Introduced by:** `46f5d4e359` ("Fix generic instantiation in stdlib dylib
build") — the same commit that broke the stdlib-dylib build (that half is
fixed on `work/fix-gate-linked-list-dunder-reversed`; this half is not).

**Update 2026-12-22 (the gate-modcache fix, `gate: modcache green: weak
utility stubs kept only where named`):** `_drop_unreferenced_unimpl_stubs`
now also prunes these weak DEFINITIONS when nothing else in the module names
them — the keep-iff-named rule the `static` unimpl stubs already used,
extended to the weak class. The symptom and the next step below are UNCHANGED:
a program that CALLS a libc name names it, so that stub is kept and still
interposes. What changed is the surface: a program calling none of these names
now carries no stubs at all. The "68 names on a trivial program" measurement
below predates the pruning — the getpid-calling program there now carries the
getpid stub alone, which is still exactly the bug.

## What was run

1. `gimple_codegen.compile_to_gimple` on a two-line program that calls
   `getpid()`: the generated C carries a weak DEFINITION
   `__attribute__((weak)) int getpid() { mojo_print((char *)"getpid:
   unavailable in compiled mode"); return (int64_t)0; }` (dual-spelled: the
   `(...)` variant under `#else` for gcc, which accepts it as an extension),
   and the program's call site is a bare `getpid(...)` call. The preamble
   emits a stub for EVERY `_util_pairs` name the module does not define —
   measured on a trivial program: 68 names, among them the real libc
   functions `getpid`, `getuid`, `getgid`, `getppid`, `isatty`, `sysconf`.
2. The link-time question, isolated in plain C (`.tmp/weak_getpid.c`,
   gcc-mp-15): an executable that defines a weak `getpid` AND calls it prints
   `getpid: unavailable in compiled modepid=0`. The executable's own weak
   definition satisfies its own references at static link; libSystem's strong
   one is only consulted for symbols the executable leaves UNDEFINED. So the
   stub wins, deterministically.

## What was seen

Every compiled program's TU carries the preamble, so every program now
weak-defines these libc names. A program that calls `getpid()` (or
`isatty()`, `sysconf()`, ...) at runtime gets the stub's behaviour — prints
`"<name>: unavailable in compiled mode"` and returns 0 — instead of the real
libc answer. Before `46f5d4e359` the `_util_pairs` rows were
declaration-only (`_gmh_guarded_stub` returned `#ifndef guard ... decl ...
#endif`), so the call stayed an undefined reference and resolved to libSystem
at link time.

No gate test covers this, which is why the gate stayed mostly green with the
regression in: no test compiles a program that calls `getpid()` and asserts
its value (every `getpid` hit in `test_*.py` is host-side `os.getpid()`, a
C harness, or a ctypes binding — checked 2026-12-22).

## What was expected

`getpid()`/`getuid()`/`getgid()`/`getppid()`/`isatty()`/`sysconf()` — and any
other `_util_pairs` name that is a real libc function — must resolve to libc
in a compiled program. The weak-definition fallback `46f5d4e359` introduced
is correct for genuinely unknown names (`conforms_to`,
`__get_litref_as_mvalue`, `Optional`, ... — the commit's actual target: it
fixes the "declaration-only row defines the shared guard, which suppresses
the unknown-name path's weak definition, leaving a dangling reference" bug,
see the `debug_assert`/`sort`/`Span_unsafe_ptr` row comments in
`_util_pairs`), but wrong for names the system really implements.

## Exact next step

In `mojo/backend_gimple/module_gen.py`, keep the declaration-only form for
the `_util_pairs` names that are real libc functions, and emit the weak
definition for the rest. The tree already has the census:
`gimple_codegen._LIBC_DECLARED` (the set of names whose declarations come
from system headers — `getpid`/`getuid`/`getgid`/`getppid`/`isatty`/`sysconf`
are in it; `hash`/`chr`/`ord` are NOT, and need their own judgement: check
what a bare-name call lowers to before deciding their row). Do NOT key this
off "typed signature vs `(...)`": `conforms_to` has a typed signature
(`_Bool conforms_to(int64_t a, int64_t b);`) and is exactly the kind of name
the weak definition must cover.

Test to add (next to the existing preamble-residue tests, e.g.
`test_imported_global_stub.py`'s): a compiled program that calls `getpid()`
and asserts stdout is a positive integer with no `unavailable in compiled
mode` text; plus a keep-alive assertion that a genuinely unknown name (or
`conforms_to`) still gets the weak DEFINITION, so the `46f5d4e359` fix does
not regress. Both are single-TU `compile_to_gimple` + run cases — no dylib
build needed.