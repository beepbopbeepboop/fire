# CODEGEN: an unannotated parameter of a NESTED def takes its type from the use, not the float argument

Found 2026-12-11 while probing `GIR_selfhost_worklist-part2-part2` round 10 (reference GIMPLE
backend: `test_gimple_runner.compile_mojo_to_gimple_exe`, gcc `-fgimple`, run output vs CPython on
the same text). NOT a spread bug: the ordinary, unspread spelling is wrong the same way.

```python
def main():
    def g(a, b):
        return a + b
    print(g(1.5, 2.5))      # ordinary spelling
main()
```

- CPython prints `4.0`; the compiled program prints `3`: `a` and `b` are typed `int64_t`, so the
  doubles truncate at the call.
- The spread spelling `print(g(*[1.5, 2.5]))` prints `3` too, the same wrong result (measured
  DIFF in the same probe).
- A TOP-LEVEL (module-level) unannotated def with a float call is correct: `fstring_float_spread`
  in `test_gir_spread_static_literal_args.py` (`g(*[1.5, 2.5])` -> `4.0`). The defect is specific
  to a def nested in another function. Measured only for the nested form above.

Not root-read. The module-level evidence collectors (`module_gen`, `_gmi_*`, `_xg_*`) feed the
module-level and cross-module callees; the nested-def callee needs its own call-site evidence
source. Start with the closure call-site observer `_gmi_closure_call_site_param_evidence`
(named in `test_gir_spread_static_literal_args.py`'s header as the str-vs-container path) and
check whether it sees nested defs at all.

Next step: 1) dump the generated C for the nested form and the module-level form side by side to
confirm `g`'s parameter types are `int64_t` in the nested case; 2) make the nested def's
parameters take the float call-site evidence the module-level def takes (the same
`_gmi_*` observer, reached for a nested def); 3) regression: the nested float program above, plus
its tagged sibling `g(True, None)` (CPython `True None`), compiled and run against CPython, added to
`test_gir_spread_static_literal_args.py` (`PROGRAMS`), each failing before the fix.

## Done when

`test_gir_spread_static_literal_args.py` (`PROGRAMS`) passes the nested float programs
`nested_float_arg` and `nested_float_spread` (both fail on master; `4.0` expected, not `3`) AND a
nested tagged program `nested_tagged_arg` (`g(True, None)` nested in `main()`, CPython `True None`)
is added and passes. The doc is deleted in the commit where all three pass.

## Status

- 2026-12-22, PARTIAL FIX (float half landed). Root cause, read from the code: the closure
  call-site observer `module_gen._gmi_closure_call_site_param_evidence` classified each argument with
  `_gmi_literal_ctype`, which answers only for string/container literals, so a `FloatLiteral` gave no
  evidence even though the observer's own final filter accepts `double`. The nested `g` was lifted as
  `int64_t work_11755_x_main_g (int64_t a, int64_t b)` and called as `(int64_t)1.5`.
  Landed: `_gmi_closure_literal_ctype` (a float literal is `double`, else the old classifier), and the
  observer reads the static-spread ELEMENTS via `calls_shared.expand_static_star_call_args`, so the
  spelling `g(*[1.5, 2.5])` is grounded too. Tests `nested_float_arg` and `nested_float_spread` added.
  Verified: `python3 -m unittest test_gir_spread_static_literal_args` before/after: the only change in
  the failure set is those two cases going from FAIL to pass; 13 other failures are unchanged on the
  base tree (not caused by this change, not investigated here).
- STILL OPEN: the tagged sibling `g(True, None)` nested in `main()` prints `1 0` (CPython `True None`).
  Traced mechanism, for the next round:
  1. A top-level def gets its tagged word from `infra_infer.callsite_tagged_literal_params`, which
     walks `defs` keyed by BARE name from `all_functions` only. Nested defs are not in that table.
  2. The call is boxed by `emit_infra._box_param_call_args` (reached from `emit_calls` line ~1603
     for ordinary calls, with `boxed_names` from `infra_infer.param_boxed_names`). The closure call
     path `emit_calls._lower_closure_call` (line ~13916) does NOT call `_box_param_call_args`, so the
     literal reaches the lifted `work_..._g` as the raw word `(int64_t)1`.
  3. The lifted body then reads `a` as a plain int64_t, so `print(a)` shows `1`.
  Next step: (a) make `callsite_tagged_literal_params` (or a closure twin keyed by the lifted name)
  record bool/None literal call sites for nested defs; (b) have `_lower_closure_call` box its
  arguments by `param_boxed_names` of the nested `FunctionDef` (the same pattern as
  `_box_generator_start_args`'s `boxed_names` argument); (c) confirm the lifted body reads the tagged
  word. Then add `nested_tagged_arg` and delete this doc.
