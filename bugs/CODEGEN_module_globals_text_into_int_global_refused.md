# CODEGEN: `globals()[k] = v` refuses a text value for an int module global

Found 2026-12-08 while fixing the module-globals-compiled gate bug (fixed by a60a8f773, in the
same round; this gap is what that fix did not reach).

## What runs, what is seen

    N = 1
    d = {"N": "s"}
    for k in d:
        globals()[k] = k
    print(N)

- CPython: prints `N` (the name is rebound to the text `'N'`).
- Compiled (`python3 fire.py build`): the binary raises
  `NotImplementedError: globals()[name] = value: this compiled module has no
  assignable global field for that name`. The refusal is loud, not a wrong
  answer, so this is a missing feature, not a miscompile.

## Why

`lower_module_globals_setitem` (mojo/backend_gimple/emit_infra.py) writes each
module global through a chain of `key == name` arms. `_mg_arm_guard` gives an
`int`-typed field the `'int-word'` guard for any integer-typed value, and that
guard takes the arm only when the value is NOT text (`mojo_word_is_text`). A
text value (a kind-`'p'` box from a `char *` slot) is therefore never written
into an `int` field, which is the correct refusal, because a `char *` cannot be
stored in an `int64_t` without corrupting it. The gap is that CPython does not
refuse: it rebinds the name to a value of a different type.

## Expected

The compiled module rebinds `N` to the string, so `print(N)` prints `N`. That
needs the global's storage to change type, which the globals struct does not do
(each global is a single typed C field). The honest next step is a per-global
tagged slot for module globals that are ever rebound through `globals()`, or a
compile-time check that rejects the program with a clear message at build time
instead of at run time.

## Next step

1. Decide: (a) tagged-word storage for `globals()`-rebound module globals, or
   (b) reject at build time (`fire.py build` diagnostic naming the store) when
   the value's kind cannot match the field's kind statically.
2. Either way, add a case to `test_module_globals_compiled.py` beside the
   existing `for op in ...: globals()[op] = op` idiom.

## Done when

`test_module_globals_compiled.py` covers the text-into-int store, and the
compiled binary either prints the same as CPython (a) or fails to BUILD with a
diagnostic (b), never at run time.
