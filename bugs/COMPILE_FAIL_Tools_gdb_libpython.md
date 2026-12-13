# COMPILE_FAIL: Tools/gdb/libpython.py does not lower (str-keyed `gdb.Value` field access)

**Subject:** `/Users/mrs/net/Python-3.14.6/Tools/gdb/libpython.py` (from a full
Python-3.14.6 source tree, not the `Lib/` sample).

**State:** open for the CPP backend only. On the DEFAULT (stack-switch)
backend the whole file now compiles (2026-12-12, below: the doc's reproduce
snippet succeeds and the generated C is gcc-clean), so it no longer falls
back to source interpretation there. `MOJO_CORO=cpp` still refuses the
str-keyed-subscript / classmethod-through-class family. An earlier doc for
this bug was deleted on master by `be4be8722` ("Remove gdb_libpython bug
(verified compiles)") **without a passing test**, and a fresh measurement on
2026-12-08 contradicts that claim (`docs/gdb-libpython-plan.md` is the plan
this doc's Step 2/3 came from).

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

## Landed 2026-12-12 (partial fix: tuple-relay slot typing, default backend)

ROOT CAUSE on the default backend was not the str-keyed subscript itself
(the stack-switch backend lowers an untyped subscript through
`mojo_word_subscript`, and every other generator in this file was already
admitted). `PyDictObjectPtr.iteritems` also yields `item`, relaying tuples
from `items_from_keys_and_values` through `for item in ...: yield item`,
beside its own `yield (pyop_key, pyop_value)` sites. The relayed `item`
had no static kind (`_sibling_gen_kind` deliberately answers None for a
tuple sibling, since its caller wants a scalar slot kind), so the yield
read as a mixed tuple/non-tuple yield, `iteritems` was stack-switch-
ineligible, and it fell to the C++ companion, which refuses its
`values['values']` / `ep['me_key']` subscripts and its
`PyObjectPtr.from_pyobject_ptr(...)` classmethod calls.

The fix, all in `mojo/middle/coro.py`:

- A single-target loop over a tuple-yielding top-level sibling binds the
  target as a `('tuple', slots)` env marker carrying the sibling's
  per-slot kinds (`_static_env`); `_yield_kind` answers `'tuple'` for it
  and `_generator_tuple_shapes` expands a `yield <item>` site to the
  sibling's shape, so the relayed generator's tuple slots unify with its
  tuple-literal sites (and with the sibling's own slots, which is what
  the consumer unpacks). Plain copies (`y = item; yield y`) carry the
  marker (in-walk case plus a post-pass, since the assignment walk runs
  before the for-loop bindings exist).
- The pipeline pre-pass `_yields_provably_nontuple` no longer proves a
  relay-only generator non-tuple: a yield of a name bound by a
  single-target loop over a tuple-yielding sibling (or a copy of one)
  defers to codegen, which now types it. A genuinely non-tuple generator
  under a multi-slot target is still refused by name.
- `_GEN_SLOT_KINDS` hygiene: the memo is now cleared per module
  (`_register_generator_defs` and the cpp-path table resets) and again
  at `_register_generator_value_kinds`. It was never cleared, and a
  sibling's slot kinds memoized during the call-site scan — before that
  sibling's parameter kinds exist — are holes where the finished env
  knows `char *` slots; a relay typed from those holes mismatched the
  sibling's own slots and segfaulted its consumer (measured:
  `helper(values)` over a string list relayed through a second
  generator crashed before this clear, prints correctly after).

Measured 2026-12-12 (memslot 8 GB, peak 0.2 GB):

- **Default backend: the whole file compiles.** The doc's reproduce
  snippet (`compile_to_gimple(src, do_imports=False)`) succeeds —
  1,101,404 chars of C — and `gcc -fgimple -fsyntax-only` against
  `runtime/` accepts it with 0 errors.
- **CPP backend (`MOJO_CORO=cpp`): still refuses**, now listing
  `__iter__`, `items_from_keys_and_values`, `iter_locals`, `iteritems`
  (str-keyed subscripts; `items_from_keys_and_values` also the
  classmethod-through-class call). Unchanged from 2026-12-08.
- Build-and-run (compiled vs CPython's answer, via
  `test_gimple_generator_runner._build_generator_program`): relay-only,
  relay-beside-literal, relay-copy-local, relay float slot, relay
  3-slot, relay None slot, relay nested-tuple slot, relay of a
  string-list-parameter sibling, and a libpython-shaped
  `int(values)` + `values[k]` + helper-relay program — all print
  CPython's output. Still honestly refused: a genuinely non-tuple
  generator under a multi-slot target, and mixed tuple/int yields.
- Pinned by four new cases in `test_gimple_generator_runner.py`:
  `gen_tuple_relay_single_target_beside_literal`,
  `gen_tuple_relay_single_target_only`, `gen_tuple_relay_copy_local`,
  `gen_tuple_relay_str_list_param` (build-and-run). They pass; the file's
  suite job (`gimplegenerators`) remains DISABLED by
  `bugs/gate-gimplegenerators.md` for unrelated pre-existing reds, so
  they are exercised only when that lane restores the job — same caveat
  as the 2026-12-08 pin above.
- Verification: cold-CAS `compile_stdlib.py` (GMOJO_HOME pointed at a
  fresh dir, 0 hits): `PASSED: 610, FAILED: 0 (0 expected, 0 unexpected)`
  — U=0, no skip-count change to report (`stdlib-dylib` is DISABLED by
  `bugs/gate-stdlib-dylib.md`; the suite's own `stdlib-syntax` run was
  RESOURCE-capped at its 4 GB ceiling under fleet load, hence the direct
  cold run). `test_regression_str_key_subscript.py` passes. Neighbouring
  shapes re-run build-and-run: scalar sibling relays (int/str/float
  chain), `yield from` tuple relay, multi-target `for a, b in helper()`
  relay — all still correct.

Known boundary of the landed fix (honest refusals, no silent wrong code):
the relay binding covers a bare-name call to a top-level sibling
generator only. A method relay (`for item in self.helper(): yield item`)
and a higher-order-parameter tuple relay still refuse — neither shape is
in this file (its sibling is the top-level
`items_from_keys_and_values`).

## Remaining work (the original plan, carried over; narrowed 2026-12-12)

CPP-backend remainder only — items 2 and 3 below are DONE for the
stack-switch backend by the 2026-12-12 landing above (item 2's struct
parameters never arise in this file on that backend; item 3's
tuple-return slots are the relay shapes typed there):

1. **gdb stub (decision B1):** a compile-time `gdb` stub declaring `Value`
   with `__getitem__(name: String)`, `__int__`, `field(name)`,
   `dereference`, `cast`, `type`, `is_optimized_out`, so the subject is typed and
   `ep['me_key']` lowers as field access instead of being refused as an
   unmodelled mapping lookup. Field RESULT types must be declared on the
   stub (inferring them from the C struct gives every `ep[...]` the int64_t default).
   (CPP backend; the default backend lowers these subscripts through
   `mojo_word_subscript`.)
2. ~~**Struct-typed generator PARAMETER admission** on the stack-switch backend~~
   — done/not needed for this file, see above.
3. ~~**Tuple-return slot types** for `_get_entries(keys)` in the coroutine emitter.~~
   — done for stack-switch by the 2026-12-12 relay typing, see above.
4. Re-run the `.cpp` error list (`PyObjectPtr` undeclared, `begin`/`end`,
   class-qualified call, `0.pointer()`) after 1-3; each gets its own test.
   (CPP backend. The classmethod-through-class refusal in
   `items_from_keys_and_values` belongs to this list.)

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
