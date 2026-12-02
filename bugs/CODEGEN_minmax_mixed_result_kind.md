# CODEGEN: min/max whose result kind depends on the values (`max(1.5, 2)`)

`max(1.5, 2)` is `2` in CPython: the winning argument is returned as itself, so the result is an
int here. The compiled path answers `2.0`, because a double among the arguments makes the whole
fold a double (the fix for `min(3, 2.5)` in commit b98e94d04). A static double cannot say which
argument won.

Next step: a result whose kind depends on the values needs a tagged result (the same decision as
the mixed-kind parameters): the fold returns the winning word with its kind, and the consumer
reads it by that kind. Probe: `print(max(1.5, 2))`, expected `2`.

## 2026-12-02: the LITERAL case is fixed; the value-dependent case remains

`max(1.5, 2)` / `min(1.5, 2)` / `max(True, 0)` now answer the winning ARGUMENT itself: when every
operand of a multi-argument `min`/`max` is a numeric literal (int, float, bool, or a signed
literal), the fold happens at compile time and the result carries the WINNER's kind — int 2,
float 1.5, bool True. Probe (`print(max(1.5, 2))` -> `2`) passes, and so does
`test_gimple_runner`'s `gimple_min_double_arg_and_int_pow`, which also caught `x = pow(3, 2)`
inferring `double` from libc `pow`'s signature row (`_quick_type` now answers `int64_t` for an
integer base with a non-negative literal exponent, matching `mojo_ipow`).

Still open, and only the design below can close it: a NON-literal operand mix
(`x = 1.5; y = 2; print(max(x, y))`) still promotes the result to double, because a static
`double` cannot say which argument won. The fix is the tagged result this doc describes — the
fold returns the winning word with its kind and the consumer reads it by that kind — which is
the same decision as the mixed-kind parameters in `CODEGEN_pydiff_funcs.md`'s subpart 2.
