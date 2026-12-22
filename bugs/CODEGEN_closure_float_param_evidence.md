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
