# CODEGEN: an imported unannotated callee called with float literals loses their type

Found 2026-12-11 re-measuring the two round-6 non-shape controls of
`GIR_selfhost_worklist-part2-part2` on that branch's tree (reference GIMPLE
backend: `test_gimple_runner.compile_mojo_to_gimple_exe` /
`test_gir_spread_static_literal_args.compile_two_files`, gcc `-fgimple`, run
output vs CPython on the same text). The parent doc scoped this OUT of its
literal-spread arm on purpose: the spread spellings below are wrong in BOTH
spellings, so the spread expansion is not the cause — this is the cross-module
parameter-evidence channel.

## Measured (2026-12-11, this branch; CPython is the oracle)

`xdefn.py`: `def g(a, b): return a + b` and `class A: def m(self, a, b): return a + b`
(unannotated parameters in both). Caller module imports from it:

| shape | CPython | compiled | verdict |
|---|---|---|---|
| A1 `from xdefn import g` ... `print(g(1.5, 2.5))` | `4.0` | `3` | WRONG (free fn, ordinary) |
| A2 `from xdefn import g` ... `print(g(*[1.5, 2.5]))` | `4.0` | `3` | WRONG (free fn, spread) |
| A3 `from xdefn import A` ... `print(o.m(1.5, 2.5))` | `4.0` | `3.0` | WRONG (method, ordinary) |
| A4 `from xdefn import A` ... `print(o.m(*[1.5, 2.5]))` | `4.0` | `3.0` | WRONG (method, spread) |
| A5 control: same-module `g(1.5, 2.5)` | `4.0` | `4.0` | ok |
| A6 control: same-module `o.m(1.5, 2.5)` | `4.0` | `4.0` | ok |
| A7 control: imported `show(*[True, None])` (tagged) | `True None` | `True None` | ok |

All exit 0. A1/A2's `3` is `int64_t` truncation (1+2). A3/A4's `3.0` is a
DIFFERENT mismatch: the method's definition side is `double`-typed but the call
site converted the literals to integers before passing (1.0 + 2.0), i.e.
call-site conversion and definition disagree — the exact disagreement point is
unmeasured (reading, not measurement).

## Cause, by reading (line numbers on the 2026-12-11 tree)

- The same-module float evidence lives in `_gmh_arg_scalar_type`
  (`mojo/backend_gimple/module_gen.py:12934`), whose `FloatLiteral -> 'double'`
  arm (`:12971`) feeds the Pass 1.3d/1.3e unanimity contracts — that is why
  A5/A6 work.
- The CROSS-MODULE scalar-hint channel is `_xg_record_scalar_args`
  (`module_gen.py:11956`), which classifies each argument with
  `_gmi_arg_literal_ctype` (`:207`) -> `_gmi_literal_ctype` (`:162`). That
  classifier answers ONLY for container/string literals (StringLiteral/Tstring
  -> `char *`/`MojoBytes *`, List/Set/Dict -> the container pointer); a bare
  `FloatLiteral` (or Int/Bool) gets `None`, so no hint is ever recorded and the
  imported function's unannotated parameters keep the `int64_t` default: A1/A2.
- The float classification exists one function away: `_xg_homog_elem`
  (`:11899`) answers `double` for a FloatLiteral ELEMENT of a collection hint.
  The scalar-argument channel simply has no twin of it.
- Tagged (bool/None) literals cross the module boundary through a different
  channel (`infra_infer._tag_literal_call_args`, `mojo/middle/infra_infer.py:2326`),
  which is why A7 works — the float gap is not "cross-module evidence is
  missing", it is "the cross-module scalar channel has no float arm".
- The hint consumer (`module_gen.py:16532-16605`) applies a recorded hint only
  when the parameter's current type is an int word or None (`:16583`), so a
  recorded `double` would land; the gap is upstream of it.
- A3/A4 (methods): the definition side resolves `double` for the inlined
  imported struct's method (Pass 1.3e, `module_gen.py:22653+`), but the call
  site's argument conversion still used an integer type — a call-site/
  definition disagreement; where the call-site lookup for a `Struct_method`
  callee reads its param ctype is the first thing to measure.

## Next step

1. Give the cross-module scalar channel the same-module float answer: either
   classify `FloatLiteral -> 'double'` in `_gmi_literal_ctype` (check what the
   `:162` docstring's "unambiguous container/string" scope was protecting —
   the str-vs-container settle at `:16585` only consumes `char *`, and the
   `:16583` gate only consumes int-word-or-None, so a `double` hint should be
   inert there) or have `_xg_record_scalar_args` consult a scalar classifier
   like `_gmh_arg_scalar_type` for non-container arguments. Keep the unanimity
   rule (disagreeing call sites record None).
2. For the method facet, find where a `receiver.method(...)` call site picks
   the parameter ctype for its argument conversions and make it read the same
   Pass 1.3e-resolved `Struct_method` entry the definition emits.
3. Regression shapes: A1-A4 must print `4.0` compiled-vs-CPython; controls
   A5-A7 (same-module float, imported tagged) must stay identical. A sibling
   of `XMOD_EVIDENCE_PROGRAMS` in `test_gir_spread_static_literal_args.py`, or
   a new `test_*` file registered per the estate rules, both work.

## Done when

A1-A4 print CPython's `4.0` under the named test above, the A5-A7 controls
still pass, and this doc's deletion happens in that same commit (with
`python3 tools/dangling_doc_refs.py --ratchet`).

## Status (2026-12-22): free-function facet fixed; imported METHOD facet still open

Partial fix landed (A1/A2 and the spread arm). The doc is NOT deleted: Done
when (A1-A4) is not met.

Landed:
- `mojo/backend_gimple/module_gen.py`: `_gmi_literal_ctype` and
  `_gmi_arg_literal_ctype` take an opt-in `float_scalar` flag (a bare
  `FloatLiteral` answers `double`). Only the cross-module recorder
  `_xg_record_scalar_args` passes it, so the other callers are unchanged.
- The same recorder expands static `*` spreads with
  `calls_shared.expand_static_star_call_args` and stops at a runtime-arity
  spread (later argument positions are unknown past it).
- Regression: `test_gir_spread_static_literal_args.py::StaticStarSpreadIsPositional::test_imported_callee_gets_float_literal_evidence`
  (`imported_float_literals`, `imported_float_spread`). On HEAD both print
  `3` for CPython's `4.0`; on this change both print `4.0`.
- Side effect in the same file: `imported_str_element_evidence` (the spread
  arm of `test_imported_callee_gets_spread_element_evidence`) also passes now.

Corrections to the 2026-12-11 reading (measured today):
- The imported method's DEFINITION is `int64_t xdefn_A_m (A *, int64_t, int64_t)`,
  not `double`. The call site converts `(int64_t)1.5` to match it. Both agree
  and both are wrong; the defect is the missing hint, not a call-site/definition
  disagreement.
- Pass 1.3e DOES observe the call. Traced: the receiver `o` resolves to `A *`,
  `_method_scalar_ann['A']['m']` is found, and `_apply_method_scalar_obs` writes
  `_inferred_param_types['A_m']` = `double` for `a` and `b`.
- The refinement never reaches the emitted definition. The definition's
  parameter read is `emit_funcs.py` ~7373-7395 (`method_full_name` = bare
  `A_m`, `func_param_types[bare]`). `_gmp_refresh_signature_ctypes`
  (module_gen.py ~21542) writes that slot only for overloaded methods or
  `_intu_structs` (elaborated generics); a plain imported struct is neither.
  Making that write unconditional did NOT flip A3 (experiment, reverted). So
  the module-qualified symbol `xdefn_A_m` and its forward declaration
  (line ~1504 of the emitted C) read a separate, stale entry. Which table that
  is is NOT yet measured.
- Same-module `A.m` works (emits `double`), so the defect is imported-only.

Baseline for `test_gir_spread_static_literal_args.py`: HEAD has 15 failing
subtests, this change has 12. The 3 removed are the free-function float pair
and `imported_str_element_evidence`. The 12 remaining are on HEAD too:
`literal_into_kwargs_callee`, `method_float_spread`, `method_tagged_spread`,
`self_method_float_spread`, `ctor_float_spread`, `ctor_tagged_spread`,
`method_bound_var_spread`, `method_bound_var_two_spreads`,
`maybe_bound_method_var_spread`, `imported_ctor_float_spread`,
`imported_ctor_tagged_spread`, `imported_tagged_literals`. The tagged ones
belong to the tagged-literal channel (`infra_infer._tag_literal_call_args`),
not this bug; the float-method ones are this bug's method facet.

## Next step (method facet, A3/A4)

1. Find which table the module-qualified method symbol (`xdefn_A_m`, from
   `_struct_method_qualifier` / `_struct_method_csym`) reads for its parameter
   ctypes and its forward declaration, in `emit_funcs.py` and `emit_methods.py`
   (`emit_methods.py` ~4149 reads `func_param_types[mangled]` then the bare key).
   Confirm with a trace of the definition's and the forward declaration's reads.
2. Make the Pass 1.3e `double` land in that table, so the definition prototype
   and the call-site conversion both read `double`. Keep the unanimity rule.
3. Add `o.m(1.5, 2.5)` and `o.m(*[1.5, 2.5])` (`class A` with
   `def m(self, a, b)`) to `XMOD_FLOAT_PROGRAMS`, with `class A` added to
   `XMOD_FLOAT_DEFN`. They must print `4.0` under the same test. Then the
   doc's Done-when holds and the doc is deleted with `dangling_doc_refs.py --ratchet`.
4. Open question for step 2: the recorder keeps only float-literal sites. A
   parameter called with both an int and a float literal records `double` from
   the float sites alone, so the int call site converts to a double. Decide
   whether int literals should record `int64_t` so unanimity can detect the mix
   (currently deliberately out of scope).
