# CODEGEN: a `Span[X, o]` PARAMETER annotation is never materialized as a generic struct

Part 5 of `CODEGEN_prelude_sort_is_not_resolved` (see its SPLIT line). Depends on parts 1-4: until the
`Span` binder is correct, materializing it cannot succeed.

**2026-11-23: the Goal's prescribed next step is NOT sufficient — both materialization routes refuse `Span`,
and a materialized `Span.as_ref` currently returns 0. Read the Status section at the bottom before starting.**

## Goal

`emit_resolve._materialize_generic_struct_mentions` (`emit_resolve.py:4392`) is called for FIELD and RETURN
annotations only (around `emit_resolve.py` 4211 and 4227). A `Span[X, o]` parameter annotation of a helper
instance therefore keeps the builtin `Span` stub, and its method calls (`as_ref`, `unsafe_get`,
`unsafe_swap_elements`, `unsafe_ptr`) become weak no-op stubs. Call the same materialization for parameter
annotations of an instance being emitted, through the same helper, so a `Span[X, o]` parameter gets
`_ensure_generic_struct('Span', [X, o])` exactly as a field would.

## Acceptance

- Compiling a generic function whose parameter is `Span[T, origin]`, instantiated with a proven `Span[Int64, MutOrigin]`,
  emits the materialized `Span` struct's methods (no `Span_as_ref` / `Span_unsafe_get` weak stub in that
  instance's C for a method the stdlib `Span` defines).
- A parameter whose annotation is not a generic-struct mention is unchanged.

## Done when

Add `test_span_parameter_annotation_is_materialized` to `test_gimple.py`: compile a small generic function
with a `Span[T, origin]` parameter instantiated as above, and assert the generated C contains no weak
`Span_as_ref` stub. Then run:

    python3 -m pytest test_gimple.py -k test_span_parameter_annotation_is_materialized -q

It must fail before the change and pass after. (Parts 1-4 must be landed first, or this test fails for their
reason, not this one.)

## Status

**2026-11-23 — planning round: the next step as written cannot work; measured blockers, a design decision,
and the implementation plan.** No code was landed, and no test was added: the named test cannot pass on this
tree (parts 2-3 are other lanes' claims) AND could not pass even with parts 1-4, because *both* existing
materialization routes refuse `Span`. A red test does not land, so the doc stays open with the plan below.

### Measurements (all reproduced on this tree, 2026-11-23)

1. **The symptom is real and is in the instance TU.** Building
   `std/builtin/sort.mojo`'s `_insertion_sort[Int64, MutOrigin]` exactly as
   `monomorphize.instantiate.build()` does (`extract_fn_source` → `bind_type_args` →
   `monomorphize_source` → fresh `GimpleGen(module_name='', no_mangle={mangled})` →
   `gen_module`) emits the parameter as `Span *` and:
   - `_insertion_sort` C contains
     `__attribute__((weak)) int64_t Span_as_ref (...) { mojo_print("Span.as_ref: unavailable in compiled mode"); return 0; }`
   - `_quicksort_partition_left` / `_quicksort_partition_right` likewise contain
     `Span_unsafe_get` and `Span_unsafe_swap_elements` weak stubs.
   (`_sort3` emits none — it does not call a `Span` method directly.)
2. **The struct itself DOES elaborate.** `elaborate.Elaborator().elaborate_generic_struct(span_src,
   'Span', ['True','Int64','MutOrigin','GENERIC'])` succeeds and the object it builds defines
   `..._as_ref`, `..._unsafe_get`, `..._unsafe_swap_elements`, `..._unsafe_ptr` under unique names.
3. **But neither registration route will accept it.**
   - `emit_resolve._ensure_generic_struct(gen, 'Span', [...])` returns `None` even with the full 4-arg
     binding and `gen._imported_generic_structs['Span']` set: `_register_generic_struct`
     (`emit_resolve.py:4753`) refuses ANY struct whose `info['methods']` repeats a name —
     Span's are `__contains__`, `__getitem__`, `__init__`, `__iter__`, `apply`, `binary_search_by`
     (measured). Its own comment says a caller composes only the unsuffixed name, so the refusal is
     deliberately all-or-nothing.
   - The in-TU route refuses on the same ground: `elab_intu._protocol_only_overloads(gen,'Span')` is
     `False` because that gate admits only `__iter__`/`__next__`/`__has_next__` duplicates
     (`elab_intu.py:993-1023`; Span's set is printed above). So the doc's prescribed
     `_ensure_generic_struct('Span', …)` cannot succeed today by either mechanism.
4. **An instance TU does not even know Span's source.** `elaborate._instance_import_text` keeps only
   names the instance body CALLS PLAIN (`name(`); `Span` appears only as a type mention, so
   `gen._imported_generic_structs` in the instance TU is EMPTY (measured on both `_insertion_sort`
   and a two-module fixture). A `_param_ctype` hook alone therefore finds nothing to materialize;
   the struct source path must be threaded into the instance TU.
5. **The materialized `Span` methods are not all correct.** `as_ref`
   (`span.mojo:671`, `return Self._PointerType(to=self._data[unsafe_offset=0])`) is emitted as
   `_t2 = (int64_t)0; /* ct param or undeclared: Self */ … _PointerType() stubbed … return 0`.
   `unsafe_get`/`unsafe_ptr` are correct. Root cause and next step are filed as
   `bugs/CODEGEN_self_comptime_type_alias_not_folded.md`. **Part 5 must not wire dispatch to the
   materialized Span before that lands**: calling a real `as_ref` that returns 0 is a silent wrong
   answer, strictly worse than today's honest stub.
6. **Layouts are convertible, which decides the approach.** Generated C has the erased builtin
   `struct Span { int64_t __mojo_type_id; char * _data; int64_t _len; }` (pre-seeded by
   `module_gen.py:15729`) and the materialized instance `struct Span_… { int64_t __mojo_type_id;
   int64_t _data; int64_t _len; }` — identical size/offsets on LP64; only the declared type of
   `_data` differs (`char *` vs `int64_t`, same 8 bytes).
7. **Upstream parts, measured on this tree.** Part 1 has landed
   (`type_param_defaults` → `{'address_space': '.GENERIC'}`). Parts 2 and 3 have NOT:
   `_default_type_arg('.GENERIC')` → `None` and `bind_type_args(tmpl, ['Int64','MutOrigin'])` →
   `None`. Those two are prerequisites of the 2-argument `Span[T, origin]` spelling in every route.
   Part 4 was NOT needed for the 4-argument elaboration above (it succeeds without it); it may still
   matter once the 2-argument path is live.

### Decision needed (one of two; recommendation: A)

**A. Erased-ABI dispatch (recommended).** Keep every `Span[...]` parameter's C type as `Span *`
(preserving `_coerce_span_args`, the caller's `info['params']`, and every existing Span call site),
materialize the instance only to obtain its METHODS, and dispatch `span.as_ref()`/`unsafe_get`/… to
the materialized symbols with a receiver cast. Sound for Span specifically because the layouts are
offset-identical (measurement 6); not general, so it is gated to the erased bases
(`Span`/`ImmSpan`/`MutSpan`/`StringSlice`).

**B. Full ABI migration to the mangled struct.** Change the parameter's C type to
`Span_… *` in the instance TU, mirror the refinement on the caller (`info['params']`), and rebuild
`_coerce_span_args` to construct the materialized header. This needs registration (A's change), a
caller-side materialization in ordinary (non-instance) TUs, `_data`'s declared type fixed, and it
rewrites every Span-taking call site in the stdlib — a much larger blast radius for no gain over A.

### Implementation plan (A), in order

1. Land `bugs/CODEGEN_self_comptime_type_alias_not_folded.md` (type-valued `Self.<alias>` fold). Its
   test is the gate for this step; part 5 must not ship before it.
2. `emit_resolve._register_generic_struct`: for the erased bases only, replace the all-or-nothing
   duplicate-name refusal with per-method registration — register the methods whose name occurs once
   (the existing `_registered` loop already selects the object's real symbols, which covers
   `as_ref`, `unsafe_get`, `unsafe_swap_elements`, `unsafe_ptr`), skip ambiguous names exactly as
   today, and record `gen._erased_struct_instances[(base, tuple(args))] = name`. Every non-erased base
   keeps the current refusal byte for byte.
3. Thread the struct source into the instance TU: a new
   `emit_resolve._param_struct_paths(gen, module_src, g, arg_count)` that reads the callee's
   PARAMETER annotations, collects their generic-struct bases, and resolves each through the callee
   module's own `from M import Base` lines with `gen._find_generic_source(M, base, kind='struct')`
   (the import-scanning shape `_register_generic_structs_named` already has for returns). Pass it as
   `generic_struct_paths=` through `Elaborator.elaborate_generic_call` →
   `monomorphize.instantiate`; `build()` does
   `gen._imported_generic_structs.update(generic_struct_paths)`, and the names + source digests must
   be folded into `_nested_extra` so the CAS key covers them (same reasoning as `_sibling_fingerprints`).
4. `gimple_codegen.GimpleGen`: add the delegate `_materialize_param_struct_mentions(self, ann)` →
   `emit_resolve._materialize_generic_struct_mentions(self, ann)`.
5. `mojo/middle/funcs_shared._param_ctype`: when `isinstance(ptype, str) and '[' in ptype`, call the
   delegate; if the text changed, record `gen._erased_receiver_instances[pname] = changed` and KEEP
   the stateless `Span *` ctype (A). Do not change the C type.
6. `emit_methods._lower_struct_method_call` (~9071): when the receiver's struct name is an erased
   base and the receiver value carries an entry from step 5, compose `{instance}_{method}`, use the
   registered signature, and cast argument 0 `({instance} *) <value>`. Leave every other path
   (including an unknown receiver annotation) exactly as it is, so the honest stub remains the
   fallback.
7. Tests, in this order:
   - step 1's `test_self_comptime_type_alias_in_a_method_body_is_folded`;
   - this doc's `test_span_parameter_annotation_is_materialized` (instance C has no weak
     `Span_as_ref`/`Span_unsafe_get` stub for a method the stdlib `Span` defines, and the parameter
     is still `Span *`);
   - a unit test that `_lower_struct_method_call` casts the receiver when the instance map is
     present and emits the honest stub when it is absent;
   - the end-to-end `sort(p)` run belongs to part 7, not here.

### Why no test was added in this round

The named test asserts "no weak `Span_as_ref` stub", which is false both before AND after step 5-6
unless step 2 accepts Span; and step 2 is gated on step 1 (otherwise `as_ref` returns 0). With parts
2-3 still unlanded, `Span[T, origin]` cannot even bind. Landing a known-red test would break the
suite for every other lane, so the order above is the deliverable of this round.

### How the next round builds the instance TU in a quick test (measured recipe)

No `fire.py build` and no whole-closure compile is needed; this is the same code path
`monomorphize.instantiate.build()` runs, and it takes ~1-2 s per instance:

    src = open('<stdlib>/std/builtin/sort.mojo').read()
    tmpl = elaborate.extract_fn_source(src, '_insertion_sort', arg_count=2)
    targs = elaborate.bind_type_args(tmpl, ['Int64', 'MutOrigin'])
    mangled, concrete = monomorphize.monomorphize_source(tmpl, targs)
    imports = elaborate._instance_import_text(src, concrete)
    gen = GimpleGen(emit_entry_points=False, module_name='', no_mangle={mangled})
    gen._current_filename = 'probe_sort.mojo'
    gen._is_elaborated_instantiation = True
    c = gen.gen_module(Parser(py_tokenize(imports + concrete))
                       .with_filename('probe_sort.mojo').parse_module())

Then assert on `c` (`__attribute__((weak)) int64_t Span_as_ref` absent, etc.). For a two-module
fixture, write both files under a `tempfile.TemporaryDirectory()` and pass the absolute source path
as `_current_filename` so `_find_generic_source` can resolve the sibling module.
