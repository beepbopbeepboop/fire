# The interpreter has no `String.write` (String-as-Writer) -- compiled path does

`python3 fire.py run` on a program that uses a `String` as a `Writer`
(`s.write("x")`, `s.write_string(...)`) crashes:

    AttributeError: <file>:LINE:COL: 'MojoString' object has no attribute 'write'

The compiled path supports it: `mojo/backend_gimple/emit_methods.py`'s
`_lmc_string_writer` (around line 7319) rewrites `s.write(a, b)` into an
append -- `s = s + str(a) + str(b)` -- gated by `is_string_writer_arg`
(`mojo/backend_gimple/emit_calls.py`, around line 7428: the receiver must be
an `IdentExpr`/`MemberExpr` whose `_quick_type` is `char *`, in a `.mojo`
file). `test_string_writer.py` pins the compiled behaviour and says the
expected lines are real Mojo's, so String-as-Writer is a real language
feature (real Mojo's `String` conforms to `Writer`), not a codegen quirk.

The interpreter has no equivalent. `MojoString` (`myinterpreter.py`, around
line 7487) subclasses `str` and defines only `byte_length`,
`is_ascii_digit`, `is_ascii_printable`, `ascii_rjust/ljust/center`,
`__float__`, `codepoints`, `codepoint_slices` -- no `write`/`write_string`.
`eval_MemberExpr` (`myinterpreter.py`, around line 13320) therefore raises
the AttributeError above (the `hasattr` miss around line 13343).

## Why it is not just "add a method"

A compiled `String` is an immutable `char *`, so `_lmc_string_writer` rewrites
the WRITE AT STATEMENT LEVEL into a rebind of the variable holding it
(`s = s + ...`). The interpreter's `MojoString` is a `str` (immutable), and a
method call receives `self` by value -- a `write` method could not rebind the
caller's variable either. So the interpreter needs the same statement-level
treatment: where a method call on a String receiver is evaluated, `write` /
`write_string` must rebind the receiver expression (`s = s + str(args)...`)
rather than dispatch to a `MojoString` method. `_MojoWriter`
(`myinterpreter.py`, around line 4327) is a writer OBJECT for `write_to`, not
a String method, so it is not a template.

## Repro

    # s_write.mojo
    def main():
        var s = "a"
        s.write("b")
        print(s)

    python3 fire.py run s_write.mojo     # AttributeError: ... no attribute 'write'
    python3 fire.py build s_write.mojo && ./s_write   # prints "ab" (correct)

## Next step

In the interpreter's method-call evaluation for a `MojoString` receiver,
intercept `write` / `write_string` and rebind the receiver expression to
`receiver + str(arg)` for each argument (mirroring `_lmc_string_writer` and
its `is_string_writer_arg` gate), instead of raising. Pin with a
`fire.py run` vs `fire.py build` comparison on the `test_string_writer.py`
corpus.
