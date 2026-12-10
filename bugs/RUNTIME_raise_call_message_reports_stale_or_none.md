# `raise X(<call>)` binds the PREVIOUS exception's text (`None` on a fresh program)

**Status:** open (found 2026-12-09 while pinning the message-less-raise fix;
this is a different producer of the same class of defect — a raise path that
leaves the runtime's message/object slots untouched — not the empty-message
repr defect that fix closed).

## What

A raise whose single message argument is a CALL (`raise ValueError(mk())`)
carries no text, because `_gen_stmt_RaiseStmt`'s message lowering only handles
a `StringLiteral`, an `IdentExpr` and a `BinaryOp` (see the comment above its
`isinstance(msg_arg, (...))` check). Nothing writes the runtime's message and
object slots in that case, so the handler binds whatever the LAST raise left:

```mojo
def mk():
    return "calltext"

def main():
    try:
        raise ValueError("first")
    except ValueError:
        pass
    try:
        raise ValueError(mk())
    except ValueError as e:
        print(repr(str(e)))          # compiled: 'first'    CPython: 'calltext'
        print("[" + str(e) + "]")    # compiled: [first]    CPython: [calltext]
main()
```

and on a fresh program (no previous raise) the object is NULL, which `repr` of
the bound `char *` spells `None`:

```mojo
def main():
    try:
        raise ValueError(mk())
    except ValueError as e:
        print(repr(str(e)))          # compiled: None       CPython: 'calltext'
        print("[" + str(e) + "]")    # compiled: []         CPython: [calltext]
main()
```

Measured 2026-12-09 with the harness this repo's `test_gimple_runner.py` uses
(`compile_mojo_to_gimple_exe` + run, gcc -fgimple):

    first program  stdout: "'first'\n[first]\n"
    second program stdout: "None\n[]\n"

Writing the previous raise's text is worse than an empty message: the handler
reports a plausible but wrong message, so nothing looks broken.

## Expected

`repr(str(e))` and `str(e)` carry the message the raise was given, exactly as
CPython does.

## Next step

Reproduce with a case pinned next to
`test_gimple_runner.py`'s `test_empty_message_exception_str_repr_is_empty_string`
(both shapes above: fresh = None, after a message = the previous text).

Then the fix, in order of preference:

1. **Lower the call message.** `emit_stmts.py`'s raise lowering should evaluate
   any expression that yields a `char *`, not just the three shapes. The
   existing comment records why this was abandoned once: evaluating
   `String.format(...)` / `str(e)` messages reached never-lowered code in
   `std/python/python_object`'s `_get_type_name` call and failed with a gcc
   int-from-pointer error, so the lowering needs its result type checked (and
   the coercion fixed) before it is used as the message. This is the
   CPython-correct answer and the one to land.
2. **Never leave the slots stale.** Minimum forward progress while (1) is
   unsolved: when a message argument is present but cannot be lowered, call
   `mojo_exc_set_empty(type_id)` instead of only `mojo_exc_type_set(type_id)`,
   so `str(e)` is `''` rather than another exception's text. That still drops
   the message and is NOT the fix — the test must keep the CPython expectation
   above and stay red until (1) lands.
