# CODEGEN: a classmethod called through the class name gets no param evidence (and no spread expansion)

**Status (2026-12-11, GIR part2-part2 round 9): the SPREAD half is fixed; the evidence half is open.**
`A.m(*[1.5, 2.5])` through the class name no longer hands the list to the first parameter:
`_lmc_unbound_class_receiver` now expands static spreads (`_method_call_args`), pinned by
`static_method_literal_spread` / `classmethod_literal_spread` in `test_gir_spread_static_literal_args.py`.
What remains: the float argument is still truncated (`3` for `A.m(1.5, 2.5)`), because the param-evidence
collectors do not resolve a bare class name to its struct (the "Cause" and "Next step" below).

Found 2026-12-11 while probing `GIR_selfhost_worklist-part2-part2` round 6
(reference GIMPLE backend: `test_gimple_runner.compile_mojo_to_gimple_exe`,
gcc `-fgimple`, run output vs CPython on the same text).

```python
class A:
    @classmethod
    def m(cls, a, b):
        print(a + b)

def main():
    A.m(1.5, 2.5)          # ordinary spelling
main()
```

- CPython prints `4.0`; the compiled program prints `3` -- `a`/`b` are
  typed `int64_t`, so the doubles truncate at the call.
- The literal-spread spelling is wrong differently:
  `A.m(*[1.5, 2.5])` prints `[1.5, 2.5]` -- the list itself reaches the
  first parameter, i.e. the through-class dispatch expands no static
  spread either (the instance-receiver fallback in `emit_methods` is not
  on this path).
- Controls that DO work: `o.m(...)` / `self.m(...)` on an instance, both
  spellings, float and tagged (`True`/`None`) elements.

Cause, by reading: the method param-evidence collectors resolve the
receiver only as `self` (the caller's own struct), a local typed
`<Struct> *`, a `self.<field>`, or a constructor call (`Box().m(...)`) --
`module_gen._collect_method_scalar_obs`, its mirror elem/dict-val observer
(the `_mcall` loop in `gen_module_impl`), and
`emit_infra._pv_resolve_callee`. A bare class
name (`A.m`) is an `IdentExpr` naming a struct: no collector treats it as
the owning struct, so no call-site evidence ever reaches `A_m`'s
parameters, and they fall to the `int64_t` default. Runtime-arity spreads
through the class (`A.m(*xs)`) print the list repr too, same dispatch gap.

Next step: in those three receiver resolutions, an `IdentExpr` whose name
is a struct of this module resolves to that struct when the member is a
classmethod/staticmethod there (mirroring the ctor-call receiver arm), and
make the through-class call dispatch run the same static-spread expansion
the instance path runs (`emit_methods`' `expand_static_star_call_args`
fallback). Regression shapes: `A.m(1.5, 2.5)`, `A.m(*[1.5, 2.5])`,
`A.m(*[True, None])`, compiled and run against CPython (extend
`test_gir_spread_static_literal_args.py`'s PROGRAMS, or a classmethod
sibling test).
