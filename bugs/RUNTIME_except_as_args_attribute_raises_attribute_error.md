# `except ... as e: e.args` raises `AttributeError` on the compiled path

**Status:** open (found 2026-12-09 while fixing the stale/None
raise-call-message bug whose regression test now sits in
`test_gimple_runner.py`; that fix is unrelated — this reproduces with a
plain literal message, no call involved).

## What

`e.args` on a handler-bound exception is routed to the generic dynamic
attribute dispatch on the bound `char *`, which miss-raises instead of
recovering the args list the raise stored in the exception-text header
(`mojo_exc_text_new` / `mojo_exc_args` in `runtime/fire_runtime.c`):

```mojo
def main():
    try:
        raise ValueError("littext")
    except ValueError as e:
        print("before")
        print(e.args[0])
        print("after")
main()
```

Compiled (via `test_gimple_runner.compile_mojo_to_gimple_exe`):
stdout `before\n`, exit 1, stderr ends with a traceback through
`mojo_raise_attribute_error` called from `mojo_obj_getattr` /
`_mojo_dispatch_getattr`. CPython prints `before\nlittext\nafter\n`, exit 0.

## Why

The handler binds `e` as `char *` (the message text, with the args list in
the header before it), and `_lower_MemberExpr`
(`mojo/backend_gimple/emit_exprs.py`) has a special arm for `ex.value` on
an except-as name (`mojo_exc_value_get`) but no arm for `ex.args`, so
`.args` falls through to `_mojo_dispatch_getattr` on a string pointer.
`mojo_exc_args(void *obj)` already exists in the runtime and is registered
in `mojo/middle/rt_sigs.py` (`'MojoList *', 'void *'`), but nothing emits
a call to it. Note `test_exception_object_attributes_regression.py` claims
this area ("exception objects carry args/value") but only asserts header
strings in files — it never executes `e.args`, which is why it is green
while the compiled program above dies.

## Next step

Add the `.args` arm next to the `.value` arm in `_lower_MemberExpr`:
for a bare identifier in `gen._except_as_names` (the same syntactic test
`_is_except_as_member_target` makes), answer
`gen._call_expr('MojoList *', 'mojo_exc_args', [('void *', ov)])`.
Pin it with a `test_gimple_matches_cpython` case in
`test_gimple_runner.py` next to `test_empty_message_exception_str_repr_is_empty_string`
covering `print(e.args)`, `print(e.args[0])` and `len(e.args)` for both a
literal-fed and a call-fed raise, and replace the string-asserting
`test_exception_object_attributes_regression.py` cases with the executing
ones (or delete that file's bogus cases once the executing test exists).
