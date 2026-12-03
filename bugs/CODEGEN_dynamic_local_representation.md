# CODEGEN: one Python local spanning int and float is one C variable

Status: open. Measured 2026-12-03 as `flow/25_augmented_assign` (first diff
line 1: `15` vs `15.0`) and the remaining half of `flow/33_mixed_type_variable`
(first diff line 6: `['now text', 1]` vs `[4309989504, 1]`).

## Measured state

    n = 10
    n += 5
    print(n)      # CPython 15   compiled 15.0   (line 1)

    x = "now text"
    x = [x, 1]
    print(x)      # CPython ['now text', 1]   compiled [4309989504, 1]

Both are ONE Python local whose *type* changes over its lifetime. The backend
types each local once (`_inferred_var_types`, `_decl_type` and the
`_actual_types` refinement) and emits one C variable, so a later `n /= 2`
promotes `n` to `double` for the whole function and the earlier integer value
prints as `15.0`; a local that held a string and then a list literal stores the
pointer in an `int64_t` slot that the literal records as an int.

`flow/33`'s FIRST line (`type(a) == int` / `type(b) == str`) is already fixed
by the runtime type-name comparison (`51d7257a9`); only the local-rebinding
shape above is left.

## The representation this needs

A local that is assigned values of more than one Python kind must become the
*word of unknown kind* — the representation the codegen already has for an
untyped parameter, a mixed-return function's result and a heterogeneous list
slot: an `int64_t` holding a plain int, or a tagged box (`'v'` int, `'b'`
bool, `'d'` double, `'p'` str, `'n'` None, `'l'` container). Every consumer of
such a word already dispatches by kind (`_word_mark_dyn` /
`_word_mark_boxed`; `mojo_add_words`, `mojo_cstr_or_int_str`,
`mojo_truthy_word`, `mojo_word_eq`).

The missing piece is the classification: `module_gen`'s observation pass
computes one C type per local, and `infra_infer._untyped_param_mixed_kinds`
already answers the same question for PARAMETERS from their body's use. The
same rule, applied to a local whose ASSIGNMENTS disagree in kind, makes the
local a word.

## Implementation plan

1. `mojo/middle/infra_infer.py`: `local_mixed_kinds(gen, name, body)` — collect
   the kind of every assignment to `name` (the existing
   `_param_value_binding_kind` already does one assignment; the new function
   folds all of them) plus the kinds implied by its uses
   (`isinstance`, a str-only method, a subscript, `for` over it). Answer
   `'value'`/`'scalar'`/None exactly as the parameter twin does.
2. `module_gen._inferred_var_types`'s reconcile pass: a local the rule flags is
   declared `int64_t` and every assignment to it goes through
   `box_mixed_store` (`emit_stmts`' store path already boxes for a
   box-holding local — the local must simply be in `_mixed_scalar_locals`/
   `_mixed_value_locals`, which the rule populates).
3. `emit_stmts`: the assignment path marks the local `_word_mark_dyn` (and the
   narrower `_word_mark_boxed`), so reads dispatch. This is what the parameter
   path already does (`_box_param_call_args` + `_word_mark_boxed`).
4. Consumers to check, with a test each:
   - `print`/f-string/repr on the local (already dyn-aware);
   - arithmetic (`n += 5`, `n /= 2`): must go through `mojo_add_words` /
     `mojo_float_arith_select`, not plain C arithmetic — that dispatch exists
     for parameters today and is keyed on the dyn mark;
   - a list literal storing the local (`[x, 1]`): must use
     `mojo_list_append_word` + a kinds row (the "word of unknown kind" arm of
     `_lower_list_literal`, which `flow/33` misses because the local is not
     marked);
   - a comparison/`in`/index: `mojo_word_eq`, the per-slot readers.

## Tests

- `python3 tools/pydiff.py tools/pydiff_corpus/flow/25_augmented_assign.py tools/pydiff_corpus/flow/33_mixed_type_variable.py --show` — both OK.
- New runner cases: a local rebound int→str→list→None→float (print each);
  `n = 10; n += 5; n /= 2; print(n)`; a local rebound to a bool and an int and
  used in `isinstance`.
- `compile_stdlib.py` / `build_stdlib_dylib.py` / `gimplerunner`: the
  compiler's own locals are the bulk of the closure, and this rule must not
  flag a local that is genuinely one kind (the conservative direction is
  "leave it as it is": the rule only fires on PROVEN disagreement).

## Blast radius, honestly

This is the same machinery the parameter rule already uses, applied to locals;
the risk is a local the rule over-flags and that then takes a box where a
concrete C type was load-bearing (a struct pointer, a function pointer). The
parameter twin's container/reference exclusions are the template, and the
`.ast`/self-host chain is the check.
