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
