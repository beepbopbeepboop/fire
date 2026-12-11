# Cross-module method calls: a method of an imported struct is never freed

Part 7 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc, its item "(a)".

## Goal

The static-method free added in Status 2026-12-09e (`_free_fresh_args_of_static_method_call` in
`mojo/backend_gimple/emit_methods.py`) reads `gen._analysis_structs[struct][method]`. A method of a struct defined in
ANOTHER module (imported) is not in this compile unit's `_analysis_structs`, so its fresh arguments are never freed.
Make the callee's escape summary available across the module boundary, by one of the existing mechanisms (the module's
analysis is already computed for imported functions if the importer records it; reuse that path rather than adding a
second convention). When the imported method's summary is unavailable, keep today's behaviour exactly (no free).

Measure first: write two modules, one defining `struct Counter` with a method `m(self, s: String)` that only reads `s`,
and one that imports it and calls `c.m(s[1:4])`, and look at the generated C for the un-freed slice.

## Acceptance

- The importing module frees the slice once after `c.m(...)` for a non-escaping method.
- A method in the imported module that stores its argument keeps it (no free).
- A method whose summary is unknown is not freed (behaviour unchanged).

## Done when

Test (new): `test_cross_module_method_nonescaping.py` in the repo root, which writes its two modules into a scratch
directory under `.tmp/` and builds them with the existing linked-run harness.
Command: `python3 test_cross_module_method_nonescaping.py`
Red before the change on the non-escaping case; green after. The escaping and unknown-summary cases are green before and after.

Pins that must stay green: `test_call_arg_nonescaping_frees.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
