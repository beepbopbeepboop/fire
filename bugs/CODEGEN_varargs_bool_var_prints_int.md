# CODEGEN: a bool VARIABLE in a `*args` pack prints as an int, in both packing paths

Found 2026-12-22 while fixing the ctor varargs pack bug (that doc is deleted).
The bool LITERAL spelling is now right in both paths — the ctor packer was
routed through the shared `_append_vararg_element` in
mojo/backend_gimple/emit_calls.py, which boxes a `BoolLiteral` NODE — but the
VARIABLE spelling is still open in BOTH paths.

## Measured (reference GIMPLE backend, `test_gimple_runner.compile_mojo_to_gimple_exe`, CPython is the oracle)

    def f(*args):
        print(args)
    def main():
        b = True
        f(b)
    main()

- CPython: `(True,)`, exit 0.
- Compiled: `(1,)`, exit 0.

The ctor spelling is the same: `class W: def __init__(self, *args): print(args)`
called `W(b)` prints `(1,)`. The literal spellings are right in both paths
(`f(True)` / `W(True)` print `(True,)`) — the appender consults the AST node
and the C type, and neither says "bool" for a variable: its word is a bare 1
and the element goes in through `mojo_list_append_int`.

The boolness IS tracked outside packs, so this is a packer-side gap, not a
language-wide loss: `b = True; print(b)` prints `True`, `xs = [True];
print(xs)` prints `[True]`, and a bool returned from a function prints `True`.

Related but distinct: bugs/CODEGEN_forwarded_tagged_box_lost_at_hop.md is
about a tagged box being UNBOXED at a parameter-forwarding hop. No hop is
involved here — `b` is a local packed directly — and the word is not a box at
all; the bool fact simply never reaches the appender.

## Next step

Find how the non-pack paths keep a bool variable's boolness (the valueinfo
WordFacts marks in mojo/middle/valueinfo.py — the `_word_mark_*` / FLAG_*
family — and whatever `print(b)` and the list-literal packing consult), and
make `_append_vararg_element` box the element (`mojo_box_from_bool` +
`mojo_list_append_word`, kind `'b'`) when the element's VALUE is known to be a
bool, not only when its AST node is a `BoolLiteral`. Check the element READ
side agrees with a `'b'` slot (prints True, reads back as 0/1 for arithmetic).
One fix covers both paths because they share the appender. Regression shape:
the free-function and ctor spellings above beside the literal cases in
test_gir_call_arity_binding.py.