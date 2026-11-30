# CODEGEN: `None` passed to a function parameter is not `None` in the callee

A parameter bound from a call argument `None` does not compare equal to `None` in
the compiled body. Two spellings disagree with CPython, on master (80f4ebe4c,
2026-11-15), on both the ordinary GIMPLE path and the C++-coroutine path's
shared call lowering.

## Reproduction

```python
def a(x):
    print("unann is None:", x is None)
    print("unann == None:", x == None)


def b(x: str):
    print("str is None:", x is None)
    print("str == None:", x == None)


a(None)
b(None)
```

Run with `python3 tools/memslot.py --gb 8 --label none-param -- python3 <file>` and
with CPython:

| line | CPython | compiled |
|---|---|---|
| `unann is None:` | `True` | `True` |
| `unann == None:` | `True` | **`False`** |
| `str is None:` | `True` | **`False`** |
| `str == None:` | `True` | **`False`** |

A second probe shows the str-annotated case is not merely a comparison gap: the
callee receives something that is not the None value at all. `return x` from
`def f(x: str)` called with `None`, rendered by `repr`, prints `0` where CPython
prints `None`.

## Why it matters (real measurement)

`Tools/c-analyzer/c_common/scriptutil.py`'s `normalize_selection(selected: str,
*, possible=None)` opens with `if selected in (None, True, False): return
selected`. Called as `normalize_selection(None)`, the membership test is False in
the compiled binary, so execution falls into `elif isinstance(selected, str)`
(a type test that is true for every value of the str type) and returns a
`frozenset([<word>])`; printing the API's result produced `4383444896` (the set
pointer) where CPython prints `None`. (That refusal, a `_Bool` return arm in a `char *`
function, no longer applies: the module builds, and the function's arms are boxed as a tagged
word. The UNANNOTATED spelling of the same body — the difference this doc last
pointed at — is now the tagged word, pinned by
`test_untyped_parameter_word_kind_not_recovered` in `test_gimple_runner.py`.

## What is already there

`mojo_unbox_plain` (landed earlier as item 2 of the `GATE_red_recover-land_2026-11-02`
bootstrap-recovery work) is supposed to turn a None box into the plain word at
user-function call sites. That lands `is None` for the unannotated parameter but
leaves `== None` wrong, and the str-annotated parameter is not unboxed at all (or
is coerced to the string `"0"` — see `_default_expr_to_pair`'s note that a 0 passed
to a `char *` parameter becomes `mojo_cstr_or_int_str(0)`, i.e. the one-character
string `"0"`, which is exactly what `repr` printed).

## Next step

1. Decide the representation: an argument `None` is the null word `0` for every
   parameter slot (pointer or word), and the callee's `is None` / `== None` must
   treat it as None. The str coercion must not turn a null word into `"0"` at a
   user-function call site (`mojo_cstr_or_int_str` belongs to `print`/`str`,
   not to argument passing).
2. Then make `==`/`!=` against `None` (and `in` a tuple containing `None`) agree
   with `is None` for both boxed and plain words.
3. Regression: a compiled-vs-CPython test next to the ordinary codegen tests
   (`test_gimple.py`) over the four lines in the table, plus `f(None)` returning
   `None` from a `str`-annotated parameter.

## Status 2026-11-19: the four table lines are fixed; one residual remains

Landed (no representation change: the integer 0 and None stay different values):

- `emit_infra._emit_call`: a literal `None` argument passed to a `char *` parameter is the NULL
  pointer, not `mojo_word_cstr_value(0)` (the string `"0"`). It needs the call's argument nodes,
  so the statement-call site in `emit_stmts` (`b(None)` with the result discarded) now passes
  `node.value.args` as `_call_expr` already did.
- `emit_exprs._lbt_none_eq`: `x == None` / `x != None` on an UNANNOTATED parameter (a word of
  unknown kind, `gen._cur_untyped_params`) tests the null word, exactly as `x is None` does,
  instead of folding to a constant. An annotated int still folds (`0 == None` stays False).
- Test: `test_gimple_runner.py::test_none_argument_is_none_in_the_callee` compares the doc's
  four lines, `!=`, the empty string, `"0"`, `c(0)`, `c(5)` and `0 == None` against CPython.
- Checked: all 640 `test_gimple_runner.py` cases passed on this change (the six the reverted attempt
  broke included), `test_gimple.py` passes, `compile_stdlib.py` 610/0 unexpected,
  `build_stdlib_dylib.py` 0 skips.

## Status 2026-11-20: repr of a None str value is `None`; the unannotated-word residual remains

Landed: `repr` of a statically `char *` value renders a NULL as `None`, as CPython does.

- `runtime/fire_runtime.c` / `fire_runtime.h`: new `mojo_repr_str_or_none(char *)`, NULL -> `strdup("None")`,
  otherwise `mojo_repr_str`. Plain `mojo_repr_str` is unchanged, so every other caller keeps NULL-as-`''`.
- Registered beside `mojo_repr_str` in `mojo/middle/rt_sigs.py`, `gimple_codegen.py`'s table and
  `emit_infra.py`'s `_FRESH_STRING_RETURNS` and malloc-unconditional lists.
- Codegen sites switched: `emit_resolve.py` (the `rat == 'char *'` arm of the repr resolver) and the five
  `mojo_repr_str((char *)(...))` sites in `cpp_core.py` (the C++-coroutine path's f-string, `repr()` and
  list/tuple element reprs). `module_gen.py`'s generated dataclass/struct walkers already tested NULL -> None
  for `char *` fields and are unchanged.
- Measured against CPython (`repr(c(None))`, `repr(g(None))` with `def g(x: str = "")`, `repr(r(None))` in a
  `str`-annotated function): compiled now prints `None`, `None`, and `repr("")`, `repr(0)`, `0 == None`,
  `"" == None` are unchanged.
- Regression: `test_gimple_runner.py::test_none_argument_is_none_in_the_callee` gained
  `def r(x: str): return x` and `print(repr(r(None)), r(None), repr(r("")), repr(r("0")))`.
- Generated-C effect, measured: with `#line` directives stripped, `myinterpreter.py`, `fire.py` and
  `gimple_codegen.py` emit identical C before and after. In `fire_compiler.py` exactly 15 call sites change, all
  `{x!r}` inside `SyntaxError` messages of token values. The `.ast`/`.tok` dumps are not affected: they go through
  `repr(ast)`, whose dataclass fields are already NULL-tested in `module_gen.py`.
- The `make bootstrap` byte-compare has NOT been run here (agent policy). The owner should run it once to confirm
  stage1 == stage2 == stage3 with this change.

Still open: an UNANNOTATED parameter (or a copy of one) holding None answers `repr` / `str` with `0`:
`def u(x): return x` then `repr(u(None))` prints `0` (CPython `None`), and `y = x` inside a `str`-annotated
function does the same. The word is the null word, and an unknown-kind word cannot say `repr` is `None`
rather than `0`. Closing this needs the distinct None word the reverted attempt got wrong (decision in item 1
above); `== None` and `in` on the integer 0 must stay False. Unrelated to this entry's repr fix.

Also still open: an unannotated parameter holding the integer 0 answers `x is None` True (the word is 0),
where CPython says False. Same cause as the entry above.

## Status 2026-11-30: re-measured — 10 of the 11 doc lines now match CPython; ONE residual, with the exact diagnosis

The doc's four table lines, both residual notes above, `repr` of a `str`-annotated and an
unannotated None, `in (None, True, False)`, `0 == None` and `"" == None` were all measured on this
tree against CPython in one program (`test_gimple_runner.py::test_none_argument_is_none_in_the_callee`
covers the table; the probe below covers the rest). Every one now matches:

| line | CPython | compiled |
|---|---|---|
| `a(None)`: `x is None` / `x == None` (unannotated) | True / True | True / True |
| `b(None)`: `x is None` / `x == None` (`x: str`) | True / True | True / True |
| `repr(r(None))` (`x: str`) | `None` | `None` |
| `repr(u(None))` (unannotated, returns `x`) | `None` | `None` |
| `e(None)`, `e(0)`, `e(5)` for `x in (None, True, False)` | True, True, False | True, True, False |
| `0 == None`, `"" == None` | False | False |
| `v(0)`: `x is None` / `x == None` | False / False | False / False |

The library text above is stale on the two "still open" notes: `a(None)` already passes the None BOX
(`mojo_box_none()`), an untyped parameter's `is None`/`== None` already ask `mojo_word_is_none` (not
the zero word), and `v(0)` is False. Those landed with the word-kind work
(`valueinfo.FLAG_MAYBE_NONE`, `_lbt_boxed_none_compare`, `_box_param_call_args`), whose own
docstrings now supersede "the unannotated spelling is the tagged word" here.

### The one residual, measured and diagnosed

    def u(x):
        return x
    print(u(None) is None)      # CPython True, compiled False

Generated C: `_t19 = u_9f63a2(mojo_box_none()); _t20 = _t19 == 0;` — the value IS the shared None
box (its `repr` already renders `None`), but the caller's `is None` used the ZERO test, because
`_lbt_boxed_none_compare`'s gate requires a word that is known to be boxed (`_word_is_tagged`,
`mixed`, or `FLAG_MAYBE_NONE`) and a plain call result carries none of those marks. So the fix is not
a representation change at all — it is one mark on one call result.

### Exact next step (narrow; no ABI change)

1. `module_gen._gmp_collect_boxed_return_names._one`: an arm that is a bare `IdentExpr` naming one of
   the function's own UNANNOTATED parameters is a slot that can hold the None box (the call site
   boxes a literal `None` for such a slot — `_box_param_call_args`), so record the function in a NEW
   `gen._ret_may_be_none` set (NOT `_ret_may_hold_mixed`: that one marks the result TAGGED, which
   changes repr/arithmetic/list-store dispatch for every pass-through function — a blast radius that
   buys nothing here). Pass the function's own parameter list into `_one` (it currently receives only
   `va_names`).
2. `emit_exprs.lower_expr`'s CallExpr arm, beside the `_ret_may_hold_mixed` marks: when the result is
   a word, the callee is a bare name in `gen._ret_may_be_none`, and it is not already tagged, call
   `gen._word_mark_maybe_none(_rv)`. That flag's own contract is "only the None question asks the
   box", which is exactly the scope wanted.
3. Test: extend `test_gimple_runner.py::test_none_argument_is_none_in_the_callee` with
   `print(u(None) is None, u(0) is None, u(5) is None)` against CPython (`True False False`); it
   fails at HEAD on the first value only.
4. Watch these, because they are what a word-kind change breaks: `test_gimple_runner.py` (640 cases;
   the six the reverted attempt broke were in this area), `test_gimple.py`, `compile_stdlib.py`
   (`skip <module>:` and unexpected counts must not move), and the `interporacle` bucket
   (`test_interp_oracle.py`), which is the only test comparing this engine against CPython on the
   same text.
