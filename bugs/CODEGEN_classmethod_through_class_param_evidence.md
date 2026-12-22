# CODEGEN: a classmethod called through the class name gets no param evidence (and no spread expansion)

**Status (2026-12-22): the FLOAT evidence half is fixed; the TAGGED half is open.**

Landed 2026-12-22 (root cause, as the 2026-12-11 "Cause" below described):
- `mojo/middle/calls_shared.py::ident_receiver_struct` is the one receiver rule
  for an `IdentExpr` method receiver: `self`, a typed local `<Struct> *`, or a bare
  struct name (`A.m`) when the name has no typed local. The three param-evidence
  receiver resolutions now call it (`module_gen._collect_method_scalar_obs`, the
  `_mcall` observer in `gen_module_impl`, `emit_infra._pv_resolve_callee`), replacing
  three copies of the same arm.
- Those two `module_gen` collectors now read a static spread's ELEMENTS
  (`expand_static_star_call_args(call.args)`), so `A.m(*[1.5, 2.5])` contributes
  float evidence instead of the spread node.
- Pinned by `test_class_name_call_gets_param_evidence` in
  `test_gir_spread_static_literal_args.py` (`static_float_args`,
  `classmethod_float_args`, `classmethod_float_spread`). All three printed `3` /
  the list before the fix and match CPython after it. The same change also fixed
  `method_float_spread` and `self_method_float_spread` in that file's
  `test_each_program_matches_cpython`.

What remains (still open, the doc stays):
- TAGGED literals through a method/constructor call print the raw bit pattern:
  `A.m(True, None)` prints `1 0` (CPython `True None`), `A.m(*[True, None])` the same.
  Measured 2026-12-22 on this tree: `o.m(True, None)` (instance, plain) and a free
  `m(True, None)` are CORRECT, so the evidence and boxing work for them; the
  class-name plain form, the instance spread form (`method_tagged_spread`), and the
  constructor spread form (`ctor_tagged_spread`, `imported_ctor_tagged_spread`) are not.
  The class-name case now has the right callee evidence (the `_pv` tagged bit is
  recorded under `A_m`), so the gap is call-site: `_lmc_unbound_class_receiver`
  (`emit_methods.py`, `actual_args = [gen.lower_expr(a) ...]`) does not box a tagged
  literal the way the instance path does. Next step: find where the instance path
  boxes a tagged literal argument (`_lower_struct_method_call`, `emit_methods.py`)
  and route the class-name lowering through the same argument boxing, then extend
  `CLASS_NAME_EVIDENCE_PROGRAMS` with `classmethod_tagged_plain` (`A.m(True, None)`)
  and `classmethod_tagged_spread` (`A.m(*[True, None])`).
- Separate from this doc, same test file, unchanged by this fix (fail on master):
  `ctor_float_spread` / `imported_ctor_float_spread` (`C(*[1.5, 2.5])` prints `3`),
  `method_bound_var_spread`, `method_bound_var_two_spreads`,
  `maybe_bound_method_var_spread`, `literal_into_kwargs_callee`,
  `imported_str_element_evidence`. Not filed here; they are other mechanisms.

## Done when

`python3 -m unittest test_gir_spread_static_literal_args.StaticStarSpreadIsPositional.test_class_name_call_gets_param_evidence`
passes with `classmethod_tagged_plain` and `classmethod_tagged_spread` added to
`CLASS_NAME_EVIDENCE_PROGRAMS`. Delete this doc in the commit where that passes.

---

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

- CPython prints `4.0`; the compiled program printed `3` -- `a`/`b` were
  typed `int64_t`, so the doubles truncated at the call.
- The literal-spread spelling was wrong differently:
  `A.m(*[1.5, 2.5])` printed `[1.5, 2.5]` -- the list itself reached the
  first parameter, i.e. the through-class dispatch expanded no static
  spread either (the instance-receiver fallback in `emit_methods` is not
  on this path). The 2026-12-11 round fixed this dispatch half.
- Controls that DO work: `o.m(...)` / `self.m(...)` on an instance, both
  spellings, float elements.

Cause (confirmed 2026-12-22): the method param-evidence collectors resolved the
receiver only as `self`, a local typed `<Struct> *`, a `self.<field>`, or a
constructor call. A bare class name (`A.m`) is an `IdentExpr` naming a struct,
and no collector treated it as the owning struct, so no call-site evidence reached
`A_m`'s parameters, which fell to the `int64_t` default. Fixed for the float shapes
as described in Status above.
