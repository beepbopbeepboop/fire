# CODEGEN: a float-possible slot that is ALSO tagged gets its float box de-boxed by the tagged param's re-box (`mojo_box_int` of a 'd' box truncates)

Found 2026-12-22 while landing `CODEGEN_closure_grounding_subset` (fixed; that
doc is deleted). The TOP-LEVEL half of the same family, deliberately not
absorbed by that fix: the closure pass now yields its may-hold-float row to
the tagged evidence (see step 3 below), but the free-function path and the
generator-start path pair the two boxers unconditionally and the float box
does not survive the second one.

## Measured (reference GIMPLE backend, run vs CPython; both DIFF)

```python
def g(a):
    print(a)
g(1.5)
g(True)
```
- CPython `1.5\nTrue`; compiled `1\nTrue`. The float call's box is de-boxed
  to the truncated integer before the call.

```python
def g(a):
    print(a)
g(1.5)
g(2)
g(True)
```
- CPython `1.5\n2\nTrue`; compiled `1\n2\nTrue` (same de-box; the int and the
  bool are fine).

## The two boxers, and the order that breaks them

Both facts are recorded for the same slot, by two passes that do not consult
each other:

- Pass 1.3d (`module_gen._gmp_scalar_params_from_observations`): the bool
  literal is observed as `int64_t` beside the `double`
  (`module_gen.py`'s `_scalar_obs` collector records an IntLiteral/BoolLiteral/
  NoneLiteral as `int64_t`), so `len(types) > 1` and the slot stays the plain
  word: `gen._int64_may_hold_float['g'] = {'a'}`. Measured on the first
  program above.
- `infra_infer.callsite_tagged_literal_params`: the `True` LITERAL at a call
  site tags the parameter: `gen._callsite_tagged_params['g'] = {'a'}` ->
  `gen._param_box_names['g'] = {'a'}`. Measured too.

At the call site every entry point pairs the boxers FLOAT FIRST
(`_lower_named_call`, the statement-level call path,
`emit_calls._box_generator_start_args`):

1. `_box_float_call_args` (emit_infra.py) boxes the `double` argument:
   `_t1 = mojo_box_from_double (1.5)`.
2. `_box_param_call_args` then boxes the same slot's arguments by kind (the
   parameter is tagged): for the pair that is NOW `('int64_t', <box temp>)`
   with a `FloatLiteral` node, the explicit-argument arm calls
   `box_word_value(gen, FloatLiteral, 'int64_t', box_temp)`. Its int-word arm
   has the right guard -- "a value that already IS a box ... is never re-boxed:
   `mojo_box_int` on a float box would truncate it" -- but the guard reads
   `gen._word_may_be_box(v) or gen._word_is_tagged(v)` (emit_infra.py:8837),
   and the temp `_box_float_call_args` built via `gen._rt_call` carries
   neither fact. So the guard misses and emits `_t2 = mojo_box_int (_t1)`.
3. The runtime's `mojo_box_int` on a 'd' box answers the truncated integer
   (`runtime/fire_runtime.c`: `if (bx->kind == 'd') return (int64_t)
   mojo_box_double(v);`).

Generated C for the first program (measured):

```c
_t1 = mojo_box_from_double (1.5);
_t2 = mojo_box_int (_t1);
g_9f63a2 (_t2);
```

The body is correct (`mojo_repr_boxed` on the word answers both kinds); the
call site destroyed the box. Exit 0, plausible wrong value.

## Why the closure path does not have this bug (yet)

`module_gen._gmi_closure_call_site_param_evidence` (the fix landed with
`CODEGEN_closure_grounding_subset`) registers the lifted name's
`_int64_may_hold_float` row ONLY when no bool/None literal reaches the slot:
the TAGGED mechanism owns a bool/None-tagged slot and its `box_word_value`
boxes a double argument by kind itself (`is_double(vtype)` arm), so the two
boxers never run on the same pair. Measured: the nested
`def main(): def g(a): print(a); g(1.5); g(True); main()` prints `1.5\nTrue`
(correct), and `g(1.5); g(2); g(True)` prints `1.5\n2\nTrue` (correct).

## Next step

Make the float boxer's output recognizable to the param boxer, so
`box_word_value`'s existing never-re-box guard fires. Two candidate shapes,
decide by measurement:

1. Mark the temp `_box_float_call_args` builds (`gen._rt_call('int64_t',
   'mojo_box_from_double', ...)`) with the box fact -- whichever of
   `_word_bind_box` / `_word_mark_tagged` / `_word_may_be_box` the guard at
   emit_infra.py:8837 and `_emit_call`'s unbox gate (emit_infra.py:4290,
   `mojo_unbox_plain` for may-be-box words NOT in `_tagged_call_arg_vals`)
   read consistently. CAUTION: `_emit_call` UNBOXES a may-be-box word passed
   to a user function unless it is in `_tagged_call_arg_vals` or
   `_keep_tagged_arg` says keep -- marking the wrong fact could make the
   plain may-hold-float call (no tagged parameter, the shape that works
   today) unbox its own float. The mark must say "this IS a box" to
   `box_word_value` without making `_emit_call` treat it as a box to flatten.
2. Or give `_box_param_call_args` the per-call list of pairs
   `_box_float_call_args` already boxed (a set of temp names threaded beside
   `_tagged_call_arg_vals`, which `_box_param_call_args` RESETS at its head --
   emit_infra.py:14340 -- so it cannot carry the fact as-is), and skip the
   re-box for exactly those pairs.

Either way the fix belongs in the SHARED pair (emit_infra), not per entry
point: `_lower_named_call`, the statement-level path and
`_box_generator_start_args` all pair the boxers in the same order, and a
generator with a float-possible AND tagged parameter hits the same de-box.

Verification: the two programs above (each DIFF before, CPython-identical
after), plus the working shapes that must not change -- top-level
`g(1.5); g(2)` (may-hold-float alone, prints `1.5\n2`) and the closure
shapes in `test_gir_closure_grounding_contradiction.py`.

## Done when

Both measured programs print what CPython prints, the plain may-hold-float
shape (`g(1.5); g(2)`, no bool/None call) still prints `1.5\n2`, and the
closure contradiction suite stays green.