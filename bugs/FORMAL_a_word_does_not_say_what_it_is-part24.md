# FORMAL: `a == b` reached through a function of the same unit still compares lists by address (part 24)

Split from the part8 fix (commit b7cc04994), which made the equality of
DIRECT calls compare two lists by their elements:
`formal/true_division.py`'s `copies_for_kinds` copies a unit's own function
for the container shape its calls give it, and the calls that hand numbers
keep the original.

## Remaining case

    def g(x, y):
        return f(x, y)

    def f(a, b):
        return a == b

    print(g([1], [1]), g(1, 1))

CPython: `True True`. Both backends: `False True` — the lists are compared by
address. Measured on arm64 and x86_64 after b7cc04994.

## Why it is not fixed

The call of `f` inside `g` hands it `g`'s own parameters, and the inference
joins those over `g`'s calls into no kind (`{box, int}` for each), so no
call of `f` reads as a container call and `copies_for_kinds` copies nothing.
`g` itself is not copied either: the copy gate `_only_compared` refuses a
body that passes a mixed parameter on to a call instead of comparing it —
the gate that keeps a copy's body to the one operation both kinds compile.

The fix has to cascade: `g` copied for the list call, then `f` copied for
the call inside that copy, in a fixpoint over the unit's functions — the
rounds `copies_for_kinds` already loops, but the gate must widen first, and
every callee the widened gate reaches (same-unit only, or a foreign and
builtin callee would take a container it cannot read) joins the cascade.

## Next step

Widen `_only_compared` (formal/true_division.py) to also accept a read of a
mixed parameter as a direct argument — positional or keyword — of a call of
a function of the same unit (`unit.functions`), and let the existing
fixpoint copy the callee in the round after the caller. Keep the refusal
for every other read. Quick test: add case
`list_equality_through_function` to `test_formal_word_said.py` with the
program above, expecting `True True`; the copy cascade also wants a pin
that a callee which does arithmetic on the parameter is NOT copied (its
word lowering must stay what it was).