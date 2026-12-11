# GIR self-host worklist part 2 part 3 part 1: `None`/`False`/`True` slots lose their kind through a tuple spread

Split from `bugs/hard/GIR_selfhost_worklist-part2-part3.md` (hard), which owns the tuple-slot spread arm
of `lower_call_args` (`mojo/backend_gimple/emit_calls.py`: the slots branch at 13335-13346,
`_annotated_call_slots` fallback at 13341, `gen._tuple_elem_value(...)` per slot at 13344; the slot
reader is `_tuple_elem_value` in `mojo/middle/loops_shared.py:41`). That parent is at a class the pool
cannot serve. This part takes ONE measured defect of the arm on the REFERENCE path, with a cheap,
run-reproducible test. The parent's self-hosted-binary comparison stays with the parent.

## Goal

A `None`, `False` or `True` element of a spread tuple must reach the callee as the value CPython
passes, not as the integer word `0`/`1`:

    def f(a, b):
        print(a, b)

    print(f(*(None, False)))          # CPython: None False
    print(f(*(True, 3)))              # CPython: True 3

and the same two values through a function-local tuple variable:

    def h():
        t = (None, False)
        return f(*t)

The DIRECT calls `f(None, False)` / `f(True, 3)` already print CPython's output, on the same compiled
path, so this is a same-shape divergence and not a language restriction.

## Measured (2026-12-11, this worktree)

`python3 tools/pydiff.py <file>` (compiles through the gimple backend with gcc, runs the program,
compares stdout and exit code with CPython):

- `print(f(*(None, False)))` — WRONG: CPython `None False`, compiled `0 0`.
- `print(f(*(True, 3)))` — WRONG: CPython `True 3`, compiled `1 3`.
- both shapes through a function-local tuple variable — WRONG the same way.
- CONTROL `f(None, False)`, `f(True, 3)` — OK (compiled prints `None False`, `True 3`).
- CONTROL the same programs through `python3 fire.py run` — OK: the defect is codegen-only.

Emitted C for `print(f(*(None, False)))` (`fire.py --dump-full`), the whole loss is visible in five
lines:

    _t2 = mojo_box_none ();
    mojo_list_append_word (_t1, _t2);       /* slot 0 is the shared None box */
    ...
    _t6 = mojo_list_get_boxed (_t1, _t5);   /* the arm's element pair 0: a BOXED word */
    _t9 = mojo_unbox_plain (_t6);           /* the call's word coercion flattens it */
    f_2dbb98 (_t9, _t10);                   /* callee sees 0 */

For the bool twin the loss starts one step earlier: `True` is appended as
`mojo_list_append_int (_t1, 1)` with no bool slot kind, so even the boxed read hands back an integer
box, and `mojo_unbox_plain` then yields `1`. The direct call keeps the kind because
`_box_param_call_args` (`mojo/backend_gimple/emit_infra.py:12888`) maps each argument pair onto its
parameter's NODE and calls `geninf.box_word_value` (the `_by_slot` build at 12976-12986); it
deliberately SKIPS a `*`/`**` spread node, so a spread element pair is never mapped to a slot and
reaches the coercion as a bare boxed word. The fnptr twin of the same boxing is
`emit_calls.py:13058-13078`.

## Acceptance

- The two literal shapes and the two local-variable shapes print CPython's stdout with CPython's exit
  code on the compiled path.
- The direct-call controls still print CPython's stdout (a fix that boxes/unboxes differently for
  direct arguments is a regression, not a fix).
- Reference (`python3 fire.py run`) output is unchanged.
- The doc records which side was changed: the tuple literal's bool slot kind, the example arm's
  element-pair marking, or the call's word coercion — measured, not guessed.

## Done when

`python3 test_gir_tuple_spread_none_bool.py` passes. The test already exists; it writes the four
programs plus the direct-call control into `.tmp/`, runs each through `tools/pydiff.py`'s
`run_child` (compile with gcc, run, compare with CPython) and fails today on the two spread groups
with the exact outputs above. It needs no self-hosted binary (`~4 s`, one gcc run per program), so it
is inside the gate's fast tier.

## Notes

- Do not touch the other spread arms: list-literal spreads are part 2 of the parent's split
  (`bugs/GIR_selfhost_worklist-part2-part2.md`), unknown-arity `*x` is part 1, the `**` family is
  part 4 (both at `bugs/mid/`).
- The statement-position twin of these shapes (`f(*(None, False))` as a BARE statement) takes a
  different lowering and is part 3 of this split; fix the expression path here and check the sibling
  test before extending the claim.
- The module-scope tuple variable twin is part 4 of this split.
- Reuse the existing mechanism: `_keep_none_unbox_vals` / `mojo_unbox_keep_none` is how a destructured
  `None` slot already survives (`mojo/middle/loops_shared.py:102-107`, `stmts_shared.py:343-355`), and
  `_box_param_call_args`'s `box_word_value` + `gen._tagged_call_arg_vals` is how a direct literal
  argument keeps it (`emit_infra.py:12888`, 13030-13067). Do not add a second slot reader beside
  `_tuple_elem_value`.
- Line numbers are 2026-12-11's. Read the code at the named function, not at the number.
