# CODEGEN: struct repr shims copy the user `__repr__` result and leak a fresh one

Status: partial fix landed by LAND of the rescued gimplerunner-21 branch
(`work/fix-rescue-suite-gimplerunner-21-failing`, 2026-12-09): the crash fix
and its pinning tests are on master; the leak below is open.

## What landed

A struct's generated repr shims (`_mojo_repr_<S>` and `_mojo_elem_repr_<S>`,
emitted by `_emit_reflection_dispatch` in `mojo/backend_gimple/module_gen.py`)
passed the user `__repr__` return straight through. The container walkers
(`_mojo_repr_dict`, `_mojo_repr_list`, the pair walkers) free every string a
shim returns, so a `__repr__` that returns a string LITERAL (`return "R<a>"`,
a static `_slit_N`) was freed and aborted: `pointer being freed was not
allocated`, exit 134. The single-value `print(R())` never frees, so it passed.

The shims now return `strdup(<user __repr__>(...))`, which gives the walkers
the owned string they assume. Measured after the change:

    print([R(), R()])               -> [R<a>, R<a>]          (was exit 134)
    print({"k": R()})               -> {'k': R<a>}           (was exit 134)
    print({b"k": R(), b"p": Q()})   -> {b'k': R<a>, b'p': Q<b>}  (was exit 134)

Pinned by `test_bytes_keyed_dict_second_struct_repr` in `test_gimple_runner.py`.

## Residual: the copy leaks when the user `__repr__` returns a fresh string

The copy is correct for a literal and for a field, but when `__repr__` returns
a string it ALLOCATED (an f-string, a concatenation, a call that returns a
fresh string), the original allocation is never freed. That is one leaked
string per element repr inside a container. NOT measured yet; it follows from
the shape of the copy. The first step is a repro:
`__repr__` returning `f"R<{self.x}>"`, printed as a list of 100000 elements,
with RSS measured before and after.

The root cause is that the walkers' contract (every shim result is owned) and
the user `__repr__` return convention (ownership unspecified: literal, field
or fresh) disagree. `ownership_destruct.analyze_returns_fresh` only proves
freshness for container DISPLAYS, and returned call results are deliberately
not accepted, so there is no existing fact to free on.

## Next step (pick one, then measure)

1. Make `__repr__` return owned memory on the callee side: at the `return` in a
   `__repr__` body, `strdup` unless the returned temp is in
   `gen._fresh_str_tmps` (emit_stmts `_gen_stmt_ReturnStmt`). Then the shims
   pass the result through, and the single-value print path must free its
   result, or it leaks one string per print of a struct.
2. Keep the copy and free the callee's fresh result by proof: only when the
   body's every return is an f-string or a concatenation of fresh parts.

Option 1 is the production-quality one. Either way, add a test that fails
before the fix on the RSS measurement, not only on stdout.
