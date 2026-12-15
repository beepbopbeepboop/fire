# CODEGEN: dict-keyed bytes %-template prints garbage (str dict formatter)

Found 2026-12-15 while probing the edges of the bytes `%c` fix
(`CODEGEN_bytes_percent_c_operand_misread`, fixed by routing positional
bytes `%c` through `mojo_percent_c_bytes{,_word}`).

## What was run

Compiled programs (`test_percent_c_static_width._gimple_stdout_bytes`)
against CPython:

| program | CPython | compiled |
|---|---|---|
| `print(b"%(x)c" % {b"x": b"a"})` | `b"b'a'\n"` | garbage bytes |
| `print(b"%(x)c" % {b"x": 65})` | `b"b'A'\n"` | garbage bytes |
| `print(b"%(x)s" % {b"x": b"a"})` | `b"b'a'\n"` | garbage bytes |
| `print(b"%(x)d" % {b"x": 65})` | `b"b'65'\n"` | garbage bytes |
| `print("%(x)s" % {"x": "a"})` | `a` (str form) | matches |

Every dict-keyed BYTES template is affected, not only `%c`: the compiled
output is raw garbage (uninitialised-looking pointer bytes), i.e. the
result value has the wrong representation entirely, not a wrong byte.

## Root cause

`mojo/backend_gimple/emit_exprs.py::_lower_percent`: a `DictExpr` RHS (and
the `dict(...)` call / dict-typed RHS shapes) is dispatched to
`_lower_percent_dict` BEFORE the bytes-literal branch, regardless of the
template's type. `_lower_percent_dict` lowers to the str runtime formatter
`mojo_str_format_dict`, which returns a `char *` and applies str `%`
semantics (UTF-8 `%c`, `%s` of a str, ...). A bytes template therefore gets
a `char *` result where every consumer expects a `MojoBytes *`, and the
two representations are reinterpreted as each other.

## Expected

CPython parity for dict-keyed bytes templates, e.g.
`b"%(x)c" % {b"x": b"a"} == b"a"`, `b"%(x)s" % {b"x": b"a"} == b"a"`,
including the bytes-key lookup (`KeyError: b'x'` on a miss) and bytes
`%c`'s error contract.

## Next step

Give the bytes spelling a dict path of its own: in `_lower_percent`,
dispatch a bytes template with a dict RHS to a bytes dict formatter
(length-aware runtime renderer returning `MojoBytes *`, reusing the
bytes `%c` helpers for the `c` conversion) instead of
`_lower_percent_dict`. Quick test: the four rows above plus a missing-key
case, compiled-vs-CPython bytes comparison in
`test_percent_c_static_width.py` (its `_gimple_stdout_bytes` /
`_cpython_stdout_bytes` helpers). Positional bytes `%c` is unaffected and
already fixed; do not regress it.
