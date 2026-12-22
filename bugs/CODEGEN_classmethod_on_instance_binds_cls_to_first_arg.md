# CODEGEN: a @classmethod called on an INSTANCE binds its first explicit argument to `cls`

Found 2026-12-11 while probing `GIR_selfhost_worklist-part2-part2` round 10 (reference GIMPLE
backend: `test_gimple_runner.compile_mojo_to_gimple_exe`, gcc `-fgimple`, run output vs CPython on
the same text). NOT a spread bug: the ordinary, unspread spelling is wrong the same way.

```python
class A:
    @classmethod
    def m(cls, a, b):
        print(a, b)

def main():
    A().m(1, 2)        # ordinary spelling
main()
```

- CPython prints `1 2`; the compiled program prints `2 0`. The first argument is taken as `cls`,
  so `a` gets `2` and `b` is never bound (zero-padded, where CPython would take `cls` from the
  receiver).
- Same with a variable receiver: `o = A(); o.m(1, 2)` -> `2 0`.
- With a spread, `A().m(*[1, 2])` -> `2 0` (the literal arm expands correctly; the callee binds
  wrong), and `o.m(*xs)` for `xs = [1, 2]` -> `0 0` (runtime arity, part 1's family).
- Controls that are CORRECT: a `@staticmethod` through an instance (`o.m(*[1, 2])` prints `3`,
  as CPython does), and a classmethod through the class name (`A.m(*[1, 2])` prints `1 2`, as CPython; its
  float-evidence truncation is `CODEGEN_classmethod_through_class_param_evidence.md`).

Measured this round (reference backend, compile + run vs CPython on the same text):
`classmethod_inst_ordinary` DIFF (`2 0` vs `1 2`), `classmethod_var_spread` DIFF (`0 0` vs `1 2`),
`classmethod_via_instance` (`A().m(*[1, 2])`) DIFF (`2 0` vs `1 2`).

Where to look (not read in depth yet): the instance-receiver method dispatch in
`mojo/backend_gimple/emit_methods.py` (`_lower_method_call`, ~line 5655) must omit the receiver
for a classmethod and pass the class as `cls`; the instance path appears to pass the first
explicit argument into the `cls` slot instead. `gen._classmethod_names` is the existing set of
classmethod mangled names.

Next step: 1) confirm the receiver/arg shift in the generated C (`fire.py` dump of `A().m(1, 2)`
vs `A.m(1, 2)`, which is correct); 2) make the instance-receiver classmethod call lower exactly
like the class-name call (the receiver is the class, not an argument); 3) regression: the three
shapes above compiled and run against CPython, added to `test_gir_spread_static_literal_args.py`
(`PROGRAMS`), each failing before the fix.
