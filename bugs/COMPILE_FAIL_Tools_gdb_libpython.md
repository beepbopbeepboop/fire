# COMPILE_FAIL: Tools/gdb/libpython.py does not lower (str-keyed `gdb.Value` field access)

**Subject:** `/Users/mrs/net/Python-3.14.6/Tools/gdb/libpython.py` (from a full
Python-3.14.6 source tree, not the `Lib/` sample).

**State:** open for the module as a whole; one root cause of its error family is
fixed and pinned (below). An earlier doc for this bug was deleted on master by
`be4be8722` ("Remove gdb_libpython bug (verified compiles)") **without a passing
test**, and a fresh measurement on 2026-12-08 contradicts that claim
(`docs/gdb-libpython-plan.md` is the plan this doc's Step 2/3 came from).

## Landed (2026-12-08, rescue of `work/bug-mid-compile-fail-tools-gdb_libpython`)

`int(x)` on a local whose declared type is a user struct defining `__int__` is
the dunder protocol, not a pointer-to-integer cast. The coroutine emitter's
`int(x)` branch (`mojo/backend_gimple/cpp_core.py`) already dispatched to the
struct's own `__int__` C method, but it composed the call as
`[receiver, ', '.join(padded)]`, so the ordinary zero-padding case
(`__int__(self)`) emitted a trailing EMPTY argument:

    co_yield (Value___int__(v, ));      // not C++: "expected expression"

The receiver is now followed by the padded list element-by-element
(`[receiver] + list(padded)`), which gives `Value___int__(v)`. Pinned by
`test_generator_struct_int_dispatch_via_cpp_path` in `test_gimple.py`: it
asserts the call text, and compiles the generated `.cpp` with
`g++ -std=c++20 -fsyntax-only`. FAILS before the composition fix (reverted and
re-run), PASSES after; peak 0.1 GB.

**The pin does not run in the gate yet:** the `gimple` job is disabled by
`bugs/gate-gimple.md` (the whole file is red on master for other reasons), so
this regression is only exercised when that job is restored. That is the
gate-gimple lane's work, not this bug's.

## Measured today (2026-12-08, light-worker probe, no imports, no gcc)

`gimple_codegen.compile_to_gimple(src, do_imports=False)` and
`compile_to_gimple_with_cpp(...)` on the real file, peak 0.1 GB:

- **default (stack-switch) backend** still refuses:
  `iteritems: a str-keyed subscript (obj[<str>]) is not supported in a
  compiled generator/coroutine body`.
- **`MOJO_CORO=cpp`** still refuses the same family: `__iter__`,
  `items_from_keys_and_values`, `iter_locals`, `iteritems`.

So the file still does not lower to compiled code on either backend; it falls
back to source interpretation.

## LAND assessment of `work/bug-compile-fail-tools-gdb-libpython-2` (2026-12-09 — decision: ADAPT)

The rescue branch (11 commits; 6745 behind master at assessment time; conflicting
files `mojo/backend_gimple/{cpp_core,emit_calls,module_gen}.py`,
`mojo/middle/{coro,infra_infer}.py`, `test_gimple.py`) was assessed against
today's master by running each of its unique tests on master (probe harness in
`.tmp/`, not committed; memslot 8 GB): **2 of 9 passed on master**.

**Already on master — the branch's commits for these are redundant:**

- cpp-path `int(x)` → `__int__` dispatch (branch `3200c4117` ≈ master
  `a9a5c9457`, improved by `5be1aac2f`'s empty-padding fix; master's pin also
  g++-compiles the generated .cpp).
- The parser bracket-default EOF spin fix (branch `8cf28ac1d`; master's
  `fire_compiler.py` has it).
- memcap/memslot `phys_footprint` (branch `e5588329b`; master's
  `tools/procrun.py` + `test_procrun.py` have it).
- The whole-file verdict the branch's doc-deletion claimed as its outcome:
  master refuses this file honestly on the DEFAULT backend (measured
  2026-12-09: `iteritems: a str-keyed subscript (...)`), so the branch's pin
  `libpython_str_key_fallback_default_backend` PASSES on master without the
  branch. The branch's headline is moot here.

**Superseded by master's different design — the branch's mechanism left out:**

- The branch's compile-time untyped-str-key refusal fixpoint (its coro.py
  `_str_key_subscript_refusal` family): master's stack-switch now lowers an
  untyped subscript through `mojo_word_subscript` (runtime dispatch —
  registered dict + str key is the correct boxed read; any other word raises
  an honest TypeError, matching CPython). Measured: the branch's minimal
  libpython shape (`values = b.field('ma_values')` … `values['values']`)
  COMPILES on master and raises `TypeError` at run, as CPython and the
  interpreter do. The silently-wrong MojoDict-read hazard the refusal stood
  between no longer exists, so the refusal's compile-time design is obsolete.
- Tuple relay: master refuses the multi-slot consumer shape honestly
  (`for a, b in relay(...)` over a non-tuple yield arity), and the
  `yield from` relay BUILDS AND RUNS correctly through the C++20 companion
  (prints `3 4`, measured). The branch's stack-switch mechanism assertions
  (`__mgco_relay_start` in a single .ci) are stale; the user-visible behavior
  is fixed on master another way.
- The branch's tuple-print bug doc (a tuple printed via the companion showing
  `[3, 4]` where CPython prints `(3, 4)`): FIXED on master — measured
  2026-12-09, both a relayed tuple and a plain tuple print `(3, 4)`. Not
  carried over.
- The branch's over-refusal guard `generator_dict_local_str_key_still_stackswitch`:
  its expected text (`mojo_dict_get_int`) is stale — master lowers a
  dict-local str-key read through `mojo_dict_subscript_boxed` /
  `mojo_dict_slot_boxed` (measured; the behavior is correct).

**Adapted and landed (this round):** the ORDINARY (non-coroutine) `int(x)` →
`__int__` dispatch (branch `3c7ef6839`), rewritten against master's
restructured `_lnc_int` (`mojo/backend_gimple/emit_calls.py`). The bug is real
on master: measured, `int(v)` on a `__int__`-bearing struct emitted
`mojo_make_int((char *)v)` and the built program raised
`ValueError: invalid literal for int() with base 10: '<struct bytes>'` where
CPython prints the method's value (42). After the fix: `_t1 = Value___int__
(v);` and build-and-run prints `42`. Pinned by
`test_int_dispatch_on_struct_ordinary_path` (build-and-run against CPython's
answer — a text-only pin is how the sibling cpp-path `__getitem__` dispatch
came to be pinned on C++ that g++ rejects).

**Left out — real remaining work, not a rescue merge:**

- Struct-typed generator PARAMETER admission on stack-switch (branch
  `e2fbd607a`) — remaining-work item 2 below. On master the shape falls to
  the companion, where it hit a separate typing defect (a `__getitem__`
  dispatch typed as the str-key `char *` yield slot, g++ "invalid conversion
  from 'int64_t' to 'char*'"; fixed in `mojo/middle/exprtypes.py`'s
  subscript inference, pinned by `generator_struct_param_getitem_dispatch_via_cpp_path`).
  The
  branch's implementation is written against a `coro.py` that moved 6745
  commits; porting it is a re-implementation, wide-blast, and owes the full
  gate — a program of its own, not a merge.
- Tuple-relay propagation (branch `ce482464b` + `54780d6bb`) and the struct
  relay build-and-run (branch's `generator_struct_relay_build_and_run`) —
  remaining-work item 3's family. Same reason; on master the shapes refuse
  honestly (no silent wrongness).
- The branch's `generator_untyped_str_key_subscript_refused_via_stackswitch`:
  expects the compile-time refusal master's runtime dispatch supersedes.

**This doc stays open**: the file still does not compile on either backend
(re-measured 2026-12-09), and remaining-work items 1-4 below are all still
open — item 4's error list now also includes the filed companion dispatch
bug.

## Remaining work (the original plan, carried over)

1. **gdb stub (decision B1):** a compile-time `gdb` stub declaring `Value`
   with `__getitem__(name: String)`, `__int__`, `field(name)`, `dereference`,
   `cast`, `type`, `is_optimized_out`, so the subject is typed and
   `ep['me_key']` lowers as field access instead of being refused as an
   unmodelled mapping lookup. Field RESULT types must be declared on the stub
   (inferring them from the C struct gives every `ep[...]` the int64_t default).
2. **Struct-typed generator PARAMETER admission** on the stack-switch backend
   (`mojo/middle/coro.py` / `cpp_async.py`; wide blast radius — needs the
   integrator's full gate, and `stdlib-dylib` skip counts watched).
3. **Tuple-return slot types** for `_get_entries(keys)` in the coroutine
   emitter.
4. Re-run the `.cpp` error list (`PyObjectPtr` undeclared, `begin`/`end`,
   class-qualified call, `0.pointer()`) after 1-3; each gets its own test.

## Reproduce the refusal (cheap)

```
python3 - <<'PY'
import gimple_codegen
src = open("/Users/mrs/net/Python-3.14.6/Tools/gdb/libpython.py").read()
try:
    gimple_codegen.compile_to_gimple(src, do_imports=False)
except RuntimeError as e:
    print(e)   # ... Unsupported shape(s): iteritems: a str-keyed subscript ...
PY
```
