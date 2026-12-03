# CODEGEN: corpus programs in `flow/` are WRONG or CRASH (control flow, exceptions, numeric edge cases (big ints, floor mod, augmented assign))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/flow/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `15_try_finally_order.py` | 18 | `outer finally` | `-1` |
| WRONG | `16_nested_try.py` | 6 | `bad pair shape 10` | `zero divisor in 10` |
| WRONG | `17_custom_exception.py` | 4 | `limit: value 101 exceeds 100 101 100` | `limit: 51640312 858595386 0` |
| WRONG | `19_int_floor_mod_negative.py` | 15 | `801` | `185` |
| WRONG | `20_big_ints.py` | 11 | `12157665459056928801` | `-6289078614652622815` |
| WRONG | `23_mixed_int_float.py` | 7 | `True` | `False` |
| WRONG | `24_builtin_numeric.py` | 1 | `3 3.5 0.0 0` | `3 3.5 -0.0 0` |
| WRONG | `25_augmented_assign.py` | 1 | `15` | `15.0` |
| CRASH | `29_dict_comprehension.py` | 3 | `{1: 1, 3: 9}` | `{'1': 1, '3': 9}` |
| CRASH | `31_ternary_in_comprehension.py` | 5 | `[2, 'A', 6]` | `<no line>` |
| WRONG | `33_mixed_type_variable.py` | 3 | `True True` | `False False` |
| WRONG | `36_bool_function_combine.py` | 16 | `True False False` | `1 0 0` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 12 program(s) in this theme still differ (CRASH 2, WRONG 10). The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.

## Status 2026-12-02 (round 2): `**` associativity, unary-minus precedence, negative exponents

Three parser/lowering fixes, all in this theme's numeric edge cases:

- `**` was LEFT-associative: `2 ** 3 ** 2` folded to `(2 ** 3) ** 2` = 64 where Python
  gives `2 ** (3 ** 2)` = 512. The operator loop now parses its right operand at the
  operator's own precedence for `**` only (every other operator keeps `prec + 1`).
- A prefix unary sign bound TIGHTER than `**`: `-2 ** 2` parsed as `(-2) ** 2` = 4 where
  Python gives `-(2 ** 2)` = -4. `_parse_unary` now parses `-`/`+`/`~`'s operand at the
  `**` precedence, which still leaves `-a * b` as `(-a) * b` and `2 ** -1` parseable.
- `2 ** -1` was 0: the integer `**` path (`mojo_ipow`, exact for non-negative exponents)
  took it because only an `IntLiteral` check existed, and the right operand is a
  `UnaryOp('-', ...)`; the compile-time int folder also returned the float 0.5 from a
  function whose contract is int. Both now decline/produce a float `pow`, as Python does.

`flow/19_int_floor_mod_negative.py` now differs only at line 15, `3 ** 40 % 1000`, which
is the same 64-bit overflow class as `flow/20_big_ints.py` (Python's unbounded integers)
and is not part of these fixes.

## 2026-12-02 round: 29 OK -> 36 OK

Closed `15_try_finally_order`, `16_nested_try`, `17_custom_exception`,
`24_builtin_numeric`, `36_bool_function_combine`, and later `40_bool_ops_in_loop`
and `23_mixed_int_float`. Corpus: **40 programs, 36 OK / 4 WRONG**. Whole-corpus
pydiff had no program regress; `compile_stdlib.py` 610/610, 0 unexpected, and
`build_stdlib_dylib.py` 0 skips before and after.

- `15`: an early `return` in an `except` HANDLER now runs the `finally` first —
  the handler body is emitted inside an `EmitFrame` with its own `bb_finally`
  landing pad, the mechanism the try body already used.
- `16`: `a, b = <iterable>` of the wrong length raises CPython's ValueError from
  the unpack itself (`mojo_raise_unpack_error`, all three spellings, both
  counts) instead of reading a garbage slot.
- `24`: `abs(-0.0)` goes through `mojo_abs_double` (fabs) instead of the
  `x < 0 ? -x : x` fold; `divmod` on floats uses `mojo_divmod_double` (a 2-tuple
  with a 'd' kinds row); `pow`'s integer path accepts a constant-folded
  non-negative exponent; `min`/`max` of two lists folds with `mojo_list_cmp`.
- `36`: a local bound to a bool is visible as `_Bool` to later statements in
  `_infer_local_var_types`, and bool ARITHMETIC widens to `int64_t`
  (`True + False` is 1; `&`/`|`/`^` keep bool).
- `17`: a field-bearing user exception class is raised as a real INSTANCE
  (`mojo_exc_obj_set`), so `except LimitError as e: e.value` reads the field;
  `Exception.__init__(self, msg)` records the message and `print(e)` of a
  struct-bound handler name prints it; `raise e` on a bound instance sets
  type/object instead of re-raising a stale tag (that shape SIGSEGV'd).
- `40`: an `and`/`or` WORD operand asks the runtime for its truth: the static
  marks cannot see a loop-carried box (`best = best or item` kept the first
  falsy value because `w != 0` read the box's address as true).
- `23`: `sum()` over a list whose element kind is a runtime fact goes through
  `mojo_sum_word` (each slot added by its own kind, the answer a word), and a
  read-side box beside a FLOATING operator is read with `mojo_box_double`
  instead of being cast (`average([2.5, 0])` printed 2e18).

Remaining four: `19`, `20` arbitrary-precision integers (only values above 2^63
differ), `25`, `33` (and `23`'s other rows) the dynamic SCALAR kind — a value
whose Python type is a run-time fact (`n = 10 … n /= 2` joins the local to
`double`; `x = [x, 1]` after `x` was a str) — the same tagged-scalar
representation `containers/05` needed, and `29` the int-key/str-key dict domain.

## 2026-12-03: 36 OK / 4 WRONG

- `35` (`print(read_flags())` printed `1`): a `-> bool` body whose arm was a
  boxed word marked the function `_ret_boxed_word_funcs`, but the declared C
  return type coerces the arm to `_Bool`, so the caller's `mojo_repr_boxed`
  read the boolean as a box address. The mark now requires the DECLARED return
  type to be the word as well.
- Remaining: `19`/`20` are arbitrary precision, `25` is one C variable holding
  both an int and a float over its lifetime, `33` is `type(a) == int` for a
  value whose static type is the ambiguous word.

- `33` (partial): `type(a) == int` / `type(b) == str` for a mixed-return word
  now ask the value's runtime type name. `_type_obj_static_name` had answered
  'int' for the ambiguous `int64_t` word (its own docstring says it must not),
  which folded `type(b) == str` to a compile-time False; it names only the
  plain `int` C type now, and a word operand falls to a runtime comparison
  (`_mojo_type_name_word` + `mojo_cstr_cmp`) using the word the `type()` arm
  records beside the tag. The row's next line — one local rebound through
  int/str/list/None/float, whose list literal then stores the string as an int
  slot — is the dynamic-variable representation.

## 2026-12-03 (final): the remaining rows are two design projects, now specified

Corpus `flow/`: **36 OK / 4 WRONG** (`19`, `20`, `25`, `33`).

- `19`/`20` are arbitrary-precision integers: `3 ** 40 % 1000` printed 185 for
  CPython's 801 (an int64 wrap). The representation, the runtime entry points,
  the coercion sites and the staged landing plan are written in
  `CODEGEN_arbitrary_precision.md`; it is a project (the compiler's own
  arithmetic is the hot path) and it needs the representation decision the doc
  states.
- `25`/`33` are the dynamic-LOCAL representation: one local assigned values of
  different Python kinds gets one C type, so `n = 10; n += 5` prints `15.0`
  once a later `n /= 2` promotes `n`, and `x = [x, 1]` stores the string
  pointer in an int slot. `CODEGEN_dynamic_local_representation.md` has the
  rule (the local twin of the parameter rule already in `infra_infer`), the
  five consumers to check, and the tests.

### 2026-12-03 (final): `25` and `33` closed — the dynamic LOCAL now keeps its kinds

Corpus `flow/`: **40 programs, 38 OK / 2 WRONG** (`19`, `20` — the bignum pair).

- `25` (`n = 10; n += 5` printed 15.0): `mixed_scalar_locals` now scans
  `AugAssignStmt`, so a local rebound by an operator joins the RESULT kind —
  `n /= 2` makes `n` the `int64_t` box. The augmented store into a box-holding
  local goes through `box_mixed_store` (a double result was C-cast into the
  slot: `y += 0.5` printed 13), the augmented bool mark is re-recorded from
  the result (`flag = True; flag += 1` printed True for 2), and a returned
  box-holding word with a float return type is de-boxed with `mojo_box_double`
  (`print(g())` for `x = 9; x /= 2; return x` printed 4.3e9). `lst += [9]` is
  now Python's IN-PLACE `list.__iadd__` (`mojo_list_extend`), so
  `alias = lst; alias += [9]` grows `lst` and `lst is alias` is True.
- `33` (`x = [x, 1]` printed the string's address): an `'o'` (kind-unknown)
  list slot now renders by the VALUE's own kind (`mojo_repr_word`) instead of
  declining to the int spelling, so a string stored through a dynamic local
  prints as text. The `type(a) == int` / `type(b) == str` half was already
  fixed by the runtime type-name comparison.
