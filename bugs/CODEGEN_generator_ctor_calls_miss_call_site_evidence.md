# CODEGEN: a generator construction call contributes NOTHING to the call-site evidence passes — its float/bool arguments reach the body raw-cast

Found 2026-12-23 while fixing the float-box de-boxed-by-tagged-param bug
(that doc is deleted with its fix; the fix lives in the SHARED pair,
`emit_infra._box_float_call_args` records its temps in
`gen._float_boxed_call_vals` and `_box_param_call_args` consumes and skips
the re-box). That doc's rationale predicted "a generator with a
float-possible AND tagged parameter hits the same de-box" — measurement
below shows the generator-start path fails EARLIER than the pairing: the
evidence itself never reaches the generator's name, so NEITHER boxer fires
and the float is plain-cast at the construction site. This is a distinct
defect (missing evidence collection), not the pairing order that was fixed.

## Measured (reference GIMPLE backend, run vs CPython; all three DIFF)

```python
def g(a):
    print(a)
    yield 0
it = g(1.5)
next(it)
it = g(True)
next(it)
```
- CPython `1.5\nTrue`; compiled `1\n1`. (The bool prints `1` too: no
  boxing happens on EITHER call.)

```python
# same body, g(1.5); g(2); g(True)
```
- CPython `1.5\n2\nTrue`; compiled `1\n2\n1`.

```python
# same body, g(1.5); g(2) — the PLAIN may-hold-float shape, no bool
```
- CPython `1.5\n2`; compiled `1\n2`. Measured AFTER the pairing fix above
  landed: unchanged, so the pairing fix does not reach this path.

Generated C for the first program (measured):

```c
_t2 = (int64_t)1.5;          /* plain cast — no mojo_box_from_double anywhere */
_t1 = __mgco_g_start (_t2);
```

Instrumented run (monkeypatched `_gmp_scalar_params_from_observations` and
`_box_float_call_args`, same tree):

```
GMP fn_by_name=['__mgco_g_body']
GMP scalar_obs={}
GMP row after={}
BOX_FLOAT callee='g' row=None pairs=[('double', '1.5')]
BOX_FLOAT callee='g' row=None pairs=[('int', '2')]
```

So: the observation pass sees NO scalar evidence for any call of `g`
(`scalar_obs` is empty), the may-hold-float row is never registered, and
the float boxer is CALLED with `callee='g'` but finds no row — it boxes
nothing.

## Why: the generator's def is replaced before the evidence passes run

`mojo/middle/coro.py`'s pre-pass (run in `gimple_codegen._run_pipeline`
right after `ast_rewriter.rewrite`, i.e. BEFORE `gen_module_impl`) replaces
`g` in the module statement list with `__mgco_g_body` — the original bare
name is gone from `stmts`/`all_functions` by the time:

- `_gmp_collect_free_params` (module_gen.py, called at ~28389) builds
  `_free_params` from `all_functions` — `g` is not there;
- `_fn_by_name` is built (~28525-28528) from the same list — `g` is not
  there, only `__mgco_g_body`;
- the per-argument observation walk (~29017-29037) skips any callee not in
  `_free_params` (`if callee not in _free_params: continue`) — the
  construction calls contribute nothing;
- `_gmp_scalar_params_from_observations` (~19886) requires
  `callee in _fn_by_name` (~19897) — it could not register the row even if
  the observation existed.

The EMISSION side does keep the original def: `coro._GEN_DEFS` (coro.py
~2910, refilled per module by `_register_generator_defs`/
`_index_generator_defs`, ~3028-3037/3063) maps the generator's SOURCE name
to its original FunctionDef, and `_box_generator_start_args` gets
`api['func_node']` that way — which is why body-contradiction tagging
(`param_boxed_names(gen, func_node, ...)`) works for generators. But no
CALL-SITE evidence (the `_scalar_obs` walk, Pass 1.3d's
`_int64_may_hold_float` row, the bool/None literal tagging) ever sees a
generator construction call: measured above, `g(True)` prints `1`, so the
construction call's literals tag nothing either.

## Test-shape constraints (measured; matters for the regression programs)

A generator whose YIELD exposes the float-possible slot cannot be built at
all — the yield-slot scanner refuses both spellings:
- `yield a` (a is the float-possible param): "a compiled generator has ONE
  fixed C value-slot, so this cannot be represented without silently
  truncating a float to int64_t or printing a string as its address."
- bare `yield` / `yield None`: "a None yield ... has no value slot the
  C++ coroutine path can carry (it would print 0); refused."

`yield 0` (constant value slot) compiles and reaches the gap — the three
programs above use it. Whether the yield-slot refusal is the right policy
for `yield a` is a separate question this doc does not answer.

## Next step

Make the evidence passes see the generator's source name. `module_gen.py`
already imports the registry (`import mojo.middle.coro as gimple_gen_coro`,
line 49), and `gimple_gen_coro._GEN_DEFS` maps the module's top-level
generator source names to their original FunctionDefs (params included).
Two candidate shapes, decide by measurement:

1. Fold `_GEN_DEFS` entries into `_free_params` (and `_fn_by_name`) before
   the observation walk runs, so `g(1.5); g(2)` is observed like any free
   function's call and Pass 1.3d registers
   `_int64_may_hold_float['g'] = {'a'}`; the existing machinery then takes
   it from there — `_box_generator_start_args` pairs the boxers FLOAT
   FIRST, and the shared-pair fix (this tree) already keeps the float box
   through a tagged re-box, so the emission side needs no further work.
2. Extend the observation walk's callee resolution (~29022-29037) and
   `_gmp_scalar_params_from_observations`'s membership (~19897) to accept
   generator names via `_GEN_DEFS` directly, without touching the two
   tables.

CAUTION: `_GEN_DEFS` is per-MODULE (cleared and refilled by
`_register_generator_defs`, coro.py ~3067-3070 — a stale entry is another
module's generator). Read it for the module being compiled, and key any
row by the SOURCE name `g`: that is the key `_box_generator_start_args`
passes to `_box_float_call_args` (measured: `BOX_FLOAT callee='g'`), while
the body-side tables key by `__mgco_g_body`. Also check the bool/None
tagging path (`infra_infer.callsite_tagged_literal_params` /
`_param_box_names`) for the same visibility: measured, `g(True)`'s literal
boxes nothing today, and shape 1 only fixes the row if the tagging pass
reads the same resolved name.

Verification: the three programs above (each DIFF before, CPython-identical
after — the plain `g(1.5); g(2)` shape is part of the set: it must go from
`1\n2` to `1.5\n2`), plus the generator suites
(`test_gimple_generator_runner.py`-based jobs) and
`test_gir_closure_grounding_contradiction.py` staying green.

## Done when

The three measured programs print what CPython prints (including the plain
may-hold-float generator shape, which must STOP printing `1\n2`), and the
generator and closure-contradiction suites stay green.