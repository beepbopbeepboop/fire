# CODEGEN: a double through a callable PARAMETER prints a box pointer; a double spread through it is refused

Found 2026-12-22 while fixing `CODEGEN_fnptr_spread_double_slot_crash` (fixed in the commit
"CODEGEN: a double through an untyped lambda is a box word"). That fix covers a lambda bound
to a local, whose callee is known at the call site. A lambda passed IN as a parameter is not.

## Measured (reference GIMPLE backend, `fire.py build`, run)

```python
def apply(g, x):
    return g(x)

def spread(g, xs):
    return g(*xs)

def main():
    print(apply(lambda a: a * 2, 2.5))
    print(spread(lambda a, b: a + b, [1.5, 2.5]))
main()
```

- CPython: `5.0`, then `4.0`.
- On the pre-fix commit (5aa54c27f) AND on the fix (501b48c30), identical:
  - line 1 prints a decimal that is a heap box address (`8600333008` on the fix tree,
    `8668850912` on the pre-fix tree), exit 0. A silently wrong answer.
  - line 2 is refused: `TypeError: a float argument cannot be passed through a dynamic call
    to a function value that is not a compiled generator` (exit 1). Loud, not silent.

The fix does not touch either case: `g` is a parameter, so `_lower_LambdaExpr`'s
`_word_params` stamp is not visible at the call site (`_called_lambda_node` returns None),
and `g(x)` passes `x` as an int64 word.

## Read (not yet confirmed)

- Line 1: the double reaches the lambda as a box word (the callee's word arithmetic answers
  `a * 2` as a double box). The call's result is then narrowed as an integer word, so the box
  pointer is printed as a decimal. The result type of an unknown callable is `int64_t`.
  `CODEGEN_forwarded_tagged_box_lost_at_hop` may be the same root if `x`'s box is unboxed
  at the `g(x)` hop; unmeasured.
- Line 2: `mojo_dyn_call` refuses a double for any callee it cannot name as a word-parameter
  lambda, which is the correct loud refusal for an unknown callee.

## Exact next steps

1. Measure which of the two readings holds for line 1: print `type(x)`-style evidence inside
   `apply` (a `print(x)` before `g(x)`), and check whether `g`'s lifted lambda receives a box
   (`mojo_is_boxed`) or an unboxed word.
2. If the box reaches the lambda: narrow the result of a value call whose callee is unknown by
   the runtime's box kind (`mojo_repr_boxed` / `mojo_box_word`), not by the `int64_t` return
   assumption. Test: line 1 prints `5.0`.
3. Line 2 (spread through a callable parameter) needs a per-callee parameter-class record, since
   the callee is not known at the spread site. The record is a runtime signature registry for
   function values, which does not exist yet (`mojo_gen_sig_register` covers generators only).
   Until then the refusal stays; it is correct.

## Done when

`apply(lambda a: a * 2, 2.5)` prints `5.0` and `spread(lambda a, b: a + b, [1.5, 2.5])` prints
`4.0` through `fire.py build`, matching CPython. Pin both in a new `test_*.py` beside
`test_codegen_fnptr_spread_double.py`.
