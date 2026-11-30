# CODEGEN: a `Span[X, o]` PARAMETER annotation is never materialized as a generic struct

Part 5 of `CODEGEN_prelude_sort_is_not_resolved` (see its SPLIT line). Depends on parts 1-4: until the
`Span` binder is correct, materializing it cannot succeed.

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

## Status 2026-11-30 — planning round: the Goal's step is necessary but NOT sufficient; measured blockers and the plan

Parts 1, 2, 3 and 6 are now on master; part 4's fix was already there (its test is now pinned) and its
doc is deleted. That changes one measurement below (the binder works) and nothing else: `_ensure_generic_
struct('Span', ['Int64','MutOrigin'])` still cannot succeed, so the materialization this part prescribes
still has nowhere to land. No test is added here — the named test asserts "no weak `Span_as_ref` stub",
which is false before AND after the prescribed step until the blockers below are cleared, and landing a
known-red test is not a landing.

### Measured on this tree (2026-11-30), reproducing the instance TU

`_insertion_sort` from `std/builtin/sort.mojo`, exactly as `monomorphize.instantiate.build()` builds it
(`extract_fn_source` -> `bind_type_args` -> `monomorphize_source` -> fresh `GimpleGen(module_name='',
no_mangle={mangled})` -> `gen_module`):

1. **The symptom is in the instance TU.** Its C declares
   `void _insertion_sort_1_T_5_Int64_6_origin_9_MutOrigin (Span * span, int64_t cmp_fn)` — the ERASED
   builtin `Span *` — and defines
   `__attribute__((weak)) int64_t Span_as_ref (...) { mojo_print("Span.as_ref: unavailable in compiled
   mode"); return (int64_t)0; }`. The parameter keeps the builtin type and the method call is the honest
   stub, exactly as the doc says.
2. **The binder now completes.** `bind_type_args(Span_tmpl, ['Int64','MutOrigin'])` returns
   `{mut: True, T: Int64, origin: MutOrigin, address_space: GENERIC}` (parts 1-3), and
   `Elaborator().elaborate_generic_struct(span_src, 'Span', ['Int64','MutOrigin'])` SUCCEEDS, producing
   `Span_1_T_5_Int64_18_address_space_7_GENERIC_3_mut_4_True_6_origin_9_MutOrigin` and an object that
   defines `..._as_ref`, `..._unsafe_get`, `..._unsafe_swap_elements` and `..._unsafe_ptr`.
3. **But no registration route accepts the struct.**
   - `emit_resolve._ensure_generic_struct(gen, 'Span', ['Int64','MutOrigin'])` returns `None` even with
     `gen._imported_generic_structs['Span']` set to span.mojo, and records NO failure: it is
     `_register_generic_struct`'s all-or-nothing duplicate-name refusal (`_seen_names`/`_ambiguous`),
     because Span's methods repeat `__init__` (five overloads), `__getitem__`, `__iter__`,
     `__contains__`, `apply`, `binary_search_by`.
   - The in-TU route refuses on the same ground: `elab_intu._protocol_only_overloads(gen, 'Span')` is
     False (that gate admits only `__iter__`/`__next__`/`__has_next__` duplicates) for the same set.
4. **An instance TU does not even know Span's source.** `_instance_import_text` keeps only the imported
   names the body CALLS plainly; `Span` is a type mention, so the interface above returns `''` and
   `gen._imported_generic_structs` is `{}` in the instance TU. A `_param_ctype` hook alone therefore
   finds nothing to materialize — the struct's source path must be threaded in.
5. **The materialized object is not self-contained, and one method is wrong.** `nm -g` on the Span
   instance object shows `U _Span_unsafe_ptr`: the instance's OWN body calls the unqualified builtin
   name (a `Span[Self.T, _]` annotation inside it still erases to the builtin `Span *`), so linking it
   alone does not satisfy the link. Separately, `as_ref` (`span.mojo:671`,
   `return Self._PointerType(to=self._data[unsafe_offset=0])`) is emitted with
   `Self._PointerType` never folded — `comptime _PointerType = Pointer[...]` is a comptime TYPE alias,
   and `comptime_fn.resolve_struct_aliases` folds only int/bool/DType values — so a real `as_ref`
   returns 0 today. **Do not wire dispatch to the materialized Span before that is fixed: a real
   `as_ref` that returns 0 is a silent wrong answer, strictly worse than today's honest stub.**
6. **The layouts are offset-compatible, which decides the approach.** The erased builtin
   `struct Span { int64_t __mojo_type_id; char * _data; int64_t _len; }` and the materialized
   `struct Span_... { int64_t __mojo_type_id; int64_t _data; int64_t _len; }` differ only in `_data`'s
   declared type (same size, same offsets on LP64).

### Decision (recommended: A)

**A. Erased-ABI dispatch.** Keep every `Span[...]` parameter as `Span *` (preserving
`_coerce_span_args`, the caller's `info['params']`, and every existing Span call site), materialize the
instance only to obtain its METHODS, and dispatch `span.as_ref()`/`unsafe_get`/... to the materialized
symbols with a receiver cast. Sound because the layouts are offset-identical (6); narrow, so it is gated
to the erased bases (`Span`/`ImmSpan`/`MutSpan`/`StringSlice`).

**B. Full ABI migration to the mangled struct.** Change the parameter's C type everywhere, mirror the
refinement on the caller, rebuild `_coerce_span_args` over the materialized header, and rewrite every
Span-taking call site in the stdlib. Much larger blast radius for no gain over A.

### Implementation plan (A), in order

1. **Fix the `Self.<comptime TYPE alias>` fold** (`comptime_fn.resolve_struct_aliases`): substitute a
   type-valued alias's own body, with the struct's type args applied, at a `Self.<alias>` reference in a
   type position AND as a constructor callee (`Self._PointerType(to=...)`). Its own test is the gate:
   an instance TU's `as_ref` must not contain `/* ct param or undeclared: Self */`. Until this lands,
   step 4 below would call a real method that returns 0.
2. **`emit_resolve._register_generic_struct`**: for an ERASED base only, replace the all-or-nothing
   duplicate-name refusal with per-method registration — register the methods whose name occurs once
   (the existing `_registered` loop already selects the object's real symbols, which covers `as_ref`,
   `unsafe_get`, `unsafe_swap_elements`, `unsafe_ptr`), skip the ambiguous names exactly as today, and
   record `gen._erased_struct_instances[(base, tuple(args))] = name`. Every non-erased base keeps the
   current refusal byte for byte.
3. **Thread the struct source into the instance TU**: `_param_struct_paths(gen, module_src, g,
   arg_count)` reads the callee's PARAMETER annotations, collects their generic-struct bases, resolves
   each through the callee module's own `from M import Base` lines with
   `gen._find_generic_source(M, base, kind='struct')` (the shape `_register_generic_structs_named` has
   for returns), and passes them as `generic_struct_paths=` through
   `Elaborator.elaborate_generic_call` -> `monomorphize.instantiate`; `build()` does
   `gen._imported_generic_structs.update(generic_struct_paths)`. Names plus source digests must be
   folded into `_nested_extra` so the CAS key covers them (`_sibling_fingerprints` is the model).
4. **`funcs_shared._param_ctype`**: when the annotation is a string containing `[`, call a new
   `GimpleGen._materialize_param_struct_mentions` delegate to `_materialize_generic_struct_mentions`;
   if the text changed, record `gen._erased_receiver_instances[pname] = changed` and KEEP the stateless
   `Span *` ctype (decision A).
5. **`emit_methods._lower_struct_method_call`**: when the receiver's struct name is an erased base and a
   `_erased_receiver_instances` entry exists for it, compose `{instance}_{method}`, use the registered
   signature, and cast argument 0 `({instance} *) <value>`. Every other path, including an unknown
   receiver annotation, keeps the honest stub.
6. **`Span[Self.T, _]` inside the Span instance's own body** (measurement 5's `U _Span_unsafe_ptr`):
   with step 3 threading the struct source, the instance TU materializes its own annotations too, so
   its internal call resolves to `..._unsafe_ptr` instead of the builtin name. Verify with `nm` that
   the object has no undefined `Span_` symbol before wiring dispatch.
7. **Tests, in this order**: step 1's own test; this doc's
   `test_span_parameter_annotation_is_materialized` (the instance C has no weak `Span_as_ref` stub AND
   the parameter is still `Span *`); a unit test that `_lower_struct_method_call` casts the receiver when
   the instance map is present and emits the honest stub when it is absent. The end-to-end `sort(p)`
   run is part 7, not here.

### Quick recipe for the next round (measured, ~2 s per instance)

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

No `fire.py build` and no whole-closure compile is needed. `imports + concrete` is exactly the text
`monomorphize.instantiate.build()` compiles, so the same probe also covers part 6's prelude
(`elaborate._instance_comptime_text`).

### 2026-11-30 addendum — the chain now reaches the link, and the missing symbol is exactly this doc's step 6

Part 7's first blocker was narrowed as an experiment (the statement-position gate in
`emit_stmts._gen_stmt_ExprStmt`; reverted, see part 7's Status). With it, `from std.builtin.sort
import sort; sort(p)` elaborates: the caller's C calls
`sort_4_ArgC_1_1_1_T_3_Int_6_origin_9_MutOrigin_6_stable_5_False (Span *)` after the `List → Span`
coercion, and **9** instantiation objects go on the link line. The link then fails on ONE symbol:

    Undefined symbols for architecture arm64:
      "_Span_unsafe_ptr", referenced from:
          __quicksort_1_T_3_Int_17_do_x005Fsmallsort_5_False_6_origin_9_MutOrigin in 6704e808....o

So the `Span` binder work (parts 1-3) is confirmed end to end, and the remaining gap is this doc's:
the `_quicksort` instance's `span.unsafe_ptr()` call still names the BUILTIN `Span_unsafe_ptr`
(the parameter erases to `Span *`), while the materialized struct defines
`Span_<mangled>_unsafe_ptr`. Step 6 of the plan ("the instance TU materializes its own annotations
too, so its internal call resolves to `..._unsafe_ptr`") is what removes this reference; step 2's
per-method registration is what gives the link a definition to find. Nothing else in the chain is
missing, which shortens the next round: the goal is that this one `U` line disappears.

### 2026-11-30 — step 1 LANDED: the multi-line `comptime` TYPE alias is folded

`mojo/middle/comptime_fn.py` now folds the alias part 5's plan named first:

* `_alias_values` reads a member's `comptime <name> = <value>` to the end of the BALANCED expression,
  so `comptime _PointerType = Pointer[\n Self.T, Self.origin, address_space=Self.address_space \n]`
  is captured whole (it used to be the text `Pointer[`, which `_ALIAS_LINE`'s `(.+)$` stopped at);
* `_type_alias_text` is the TYPE half of `resolve_struct_aliases`: a capital-initial type mention
  that closes at the end of its text is folded to that text with this instance's type arguments
  substituted into its `Self.<param>` mentions
  (`Pointer[Int64, MutOrigin, address_space=GENERIC]`), and the reference is left exactly as written
  when any `Self.<x>` is not a known parameter (no half-substituted type can be emitted). Value-alias
  folding (bool/int/DType) is byte-identical.

Measured on `Span[Int64, MutOrigin]` through the real elaboration path
(`resolve_struct_aliases` → `monomorphize_source` → `gen_module`): `/* ct param or undeclared: Self */`
occurrences **2 → 0**, and `as_ref`'s own body no longer contains one. `as_ref` now returns an
`int64_t *` NULL rather than an `int64_t` 0, i.e. the type is right and what remains is the
constructor (`Pointer[...](to=...)`) lowering — which is part 5's next item, together with steps 2-6
of the plan above (the `U _Span_unsafe_ptr` in the addendum is what step 2 defines and step 6 stops
referencing).

Test `test_gimple.py::test_span_instance_folds_its_type_alias` pins: the whole value captured, the
one-line substituted text, the fold, the honest refusal when only `T` is known, and the instance C's
`as_ref` for the `Self` erasure (fails on all five with the old single-line capture restored).

Verified on this tree: `compile_stdlib.py` 610 passed / 0 failed (0 unexpected, 0 refusals),
`test_gimple.py` 476 passed / 0 failed, `build_stdlib_dylib.py` 249 modules / 0 skips.

### 2026-11-30 — step 2 LANDED: the erased fat-pointer family registers per method

`emit_resolve._register_generic_struct` kept an all-or-nothing refusal for any struct with a repeated
method name, so `Span` — which overloads `__init__` (x5), `__getitem__` (x4), `__iter__`,
`__contains__`, `apply`, `binary_search_by` — could not be registered at all, and the four methods a
`Span *` receiver actually needs (`as_ref`, `unsafe_get`, `unsafe_swap_elements`, `unsafe_ptr`, each
occurring ONCE) had no definition anywhere: the `U _Span_unsafe_ptr` of the addendum above.

The refusal now excludes `gimple_ctypes.ERASED_SPAN_STRUCTS` (`Span`/`ImmSpan`/`MutSpan`/
`StringSlice` — one table, also read by `_mojo_type`'s erasure, because an instance of that family is
`Span *` at every call site and a `{instance} *` receiver is therefore ABI-correct). For those bases
the overloaded names are SKIPPED rather than registered under a guess, and the rest are declared
exactly as before; every non-erased base keeps the refusal byte for byte (measured: `FormatStruct`
and `_Empty` still answer None). The instance is recorded in
`gen._erased_struct_instances[(base, args)] = cname`, which steps 4-6 below read to cast an erased
receiver.

Measured: `_ensure_generic_struct(gen, 'Span', ['Int64','MutOrigin'])` returns the cname (was None),
declares 29 methods with a `{instance} *` receiver — `as_ref`, `unsafe_get`, `unsafe_ptr`,
`unsafe_swap_elements` among them — records the instance, and puts its object on the link line.
(One defect was found and fixed inside this step: `_erased` was computed only on the first
registration of a name, so a second call raised `UnboundLocalError`; compile_stdlib was 593/17 until
it was hoisted.)

Test `test_gimple.py::test_span_instance_registers_its_unambiguous_methods` pins the acceptance, the
receiver type, the externs, the instance record, the link object and the preserved refusal.
Verified: compile_stdlib 610 passed / 0 failed (0 unexpected, 0 refusals), test_gimple 476 passed /
0 failed.

**What remains for the Done-when: steps 3-6.** The instance still names the UNQUALIFIED builtin
`Span_unsafe_ptr` inside its own body (the `Span[Self.T, _]` annotation erases to `Span *` there
too), so a link now finds a definition for the four methods but the reference itself must still move
to the instance symbol — that is step 3 (thread the struct source into the instance TU), step 4
(`_param_ctype` materialization), step 5/6 (receiver cast on an erased `Span *`), plus part 7's gate
change with the in-process carry. Each is independently measurable with the 2-second recipe above.

### 2026-11-30 — steps 3-5 LANDED: the instance sees its Span source and calls the instance's methods

Three pieces, one commit:

* **step 3** `emit_resolve._param_struct_paths` reads the callee's PARAMETER annotations, resolves each
  generic-struct base through the callee module's own file and its own `from M import Base` hops, and
  falls back to a PRELUDE table (`Span` → `std.collections.span`; `Span` has no import line anywhere).
  Threaded as `generic_struct_paths=` through `Elaborator.elaborate_generic_call` →
  `monomorphize.instantiate`, registered on the unit's generator, and folded into the CAS key
  (`generic_structs_v1` + source digests). The lookup deliberately does NOT use
  `gen._find_generic_source`: its per-generator `visited` guard answers None to a second query of the
  same (module, name), and this helper asks once per callee.
* **step 4** `funcs_shared._erased_note_param_instance` (from `_param_ctype`) keeps the erased `Span *`
  C type — decision A, so caller extern and callee definition still agree — and records the
  materialized instance in `gen._erased_receiver_instances[pname]`.
* **step 5** `emit_methods._lower_struct_method_call` composes the instance's symbol for that receiver
  and casts it; the "first C parameter is not `{struct} *` ⇒ static call" heuristic now expects the
  instance pointer (without that it dropped the receiver and padded `0`, measured as
  `Span_..._unsafe_ptr (0)`).

Measured on `_quicksort`'s instance C:
`_t45 = (Span_1_T_..._MutOrigin *)span;` then `_t44 = Span_1_T_..._MutOrigin_unsafe_ptr (_t45);` —
the receiver is cast and the builtin name is no longer CALLED.

### What the link now says (measured, and it is one gap, not several)

Building `sort(p)` with `sort` registered (prelude table injected) gives **10** instantiation objects
and this exact link state:

    Span symbols DEFINED anywhere:   0
    Span symbols UNDEFINED somewhere: _Span_1_T_3_Int_...___new
                                      _Span_1_T_3_Int_..._unsafe_ptr
                                      _Span_unsafe_ptr
    undefined with no definition:     the same three

So the instance's calls are right, and what is missing is the SPAN INSTANCE OBJECT ITSELF on the link
line: `_ensure_generic_struct('Span', [...])` runs inside an INSTANCE TU (from `_param_ctype`), adds
the object to THAT generator's `_link_objects`, and nested-instantiation link objects do not reach the
top-level list (`monomorphize.instantiate` records them in the object's `links` sidecar; the caller
must add them, and for this chain it does not). One `_Span_unsafe_ptr` remains as well — that is the
LOCAL boxed receiver (`var interval = stack.pop(); interval.unsafe_ptr()`, still
`int64_t.unsafe_ptr() stubbed`), which needs the local-proof half of the same dispatch.

**Exact next step:** propagate nested link objects — the top-level caller of a nested instantiation
should union the `links` sidecar of every object it links (the same list `mm.instantiate` already
writes into `_links_data['links']`) so the Span instance reaches the link line; then handle the boxed
local receiver (the same `_erased_receiver_instances` record, keyed by a local whose proven Mojo type
is `Span[...]`, which `emit_resolve._proven_local_types` already computes). Both are measurable with
`nm` on the ten objects above, which is a 2-second check.

Test `test_gimple.py::test_span_parameter_receiver_uses_the_instance_symbol` pins steps 3-5 (path
resolution, the instance record, the receiver cast, the instance symbol; fails at HEAD with "the
`span` parameter did not record its instance").
Verified: compile_stdlib 610 passed / 0 failed (0 unexpected, 0 refusals), test_gimple 476 passed /
0 failed.

### 2026-11-30 (b) — nested link objects now travel; the real path does not reach the hook yet

`monomorphize.instantiate` published its `.links` sidecar only for a template that called a SIBLING
generic, so the dependencies of a unit that materialized a generic STRUCT (this doc's step 4) were
dropped. The sidecar is now recorded whenever the unit produced any link object, read back through
`links_out` for every caller (deduped), and `elaborate_generic_struct` forwards them as
`nested_objects` so `_register_generic_struct` unions them into the caller's `_link_objects`.

Measured on `sort(p)`: the instantiation set grows **10 → 13** objects; `compile_stdlib` 610/0 (0
refusals), `test_gimple` 476/0.

**The remaining gap, measured, is not the link wiring.** In that same program:

* Span symbols DEFINED anywhere: **0**; undefined with no definition:
  `_Span_1_T_3_Int_..._unsafe_ptr`, `...___new`, `_Span_unsafe_ptr`;
* **no** object among the 13 carries a `.links` sidecar, i.e. no instance TU registered a nested
  struct at all;
* instrumenting the two entry points: `Elaborator.elaborate_generic_call` IS reached once for `sort`,
  but `emit_resolve._param_struct_paths` — the argument at emit_resolve's only `el.elaborate_generic_call`
  call site — is never evaluated, and `_ensure_generic_struct('Span', …)` is never called.

So the instantiation of `sort` in that program does not come from the call site that threads
`generic_struct_paths`; until it does, steps 3-5 have nothing to act on in the sort chain (they are
verified on their own criteria by `test_span_parameter_receiver_uses_the_instance_symbol`, which drives
the instance TU directly). **Next step:** find the path that instantiates `sort` (grep the other
`gen._elaborate_generic_call` delegate, and any `Elaborator().elaborate_generic_call` reached from
`_lower_call`'s prelude/bare arms) and give it the same `generic_struct_paths` argument — the same
`_param_struct_paths` helper, no second mechanism.

### 2026-11-30 (c) — links sidecars now travel for every unit; the Span object still is not in the set

`monomorphize.instantiate` published `.links` only for a sibling-calling template and only on a build,
so a cached entry could never distinguish "no dependencies" from "not recorded". Now every build
records the list (empty included), a HIT with no sidecar rebuilds once, and `links_out` /
`nested_objects` carry it to `_register_generic_struct`, which unions a materialized struct's
dependencies into the caller's `_link_objects`.

Measured on `sort(p)`: the 13 instantiation objects now carry `.links` records that chain to the root
(several list 8-12 siblings), and `compile_stdlib` 610/0 · `test_gimple` 476/0 stay green.

**Still not linked: the Span instance object.** The same program still reports 0 Span symbols defined
and three undefined (`..._unsafe_ptr`, `...___new`, `_Span_unsafe_ptr`), and no object in the set
defines any `Span_` symbol. A separate instrumented run did observe
`_ensure_generic_struct('Span', ['Int','MutOrigin'])` returning the instance cname inside that chain,
so the registration runs — the object it appends is not ending up in the `.links` list of the object
whose TU registered it. **Next step (one measurement):** inside `mm.instantiate.build()` for the
`sort` instance, print `gen._link_objects` immediately after `gen_module` and compare it with the
`_links_data['links']` that gets published; the difference says which generator's list the
registration wrote to (a nested `_compile_imported_module` temp_gen shares `_link_objects`, so the
suspect is a registration made during an IMPORTED module's compile of that TU, whose objects the
sidecar of the instantiation does not describe).

### 2026-11-30 (d) — the registration SUCCEEDS and its list grows; the published closure still lacks it

`MOJO_LINKS_DEBUG=1` (a new, inert-unless-set trace inside `mm.instantiate.build()`) plus a probe on
`_ensure_generic_struct` answers (c)'s question:

    BUILD check_bounds_...                     gen=0x108eb5010 nobj=0  links=[]
    BUILD Span_1_T_3_Int_18_address_x005Fspace   gen=0x108eb52b0 nobj=3  links=[32bf8673ad, ac7369b464, 8b3532eba5]
    BUILD _quicksort_1_T_3_Int_17_...            gen=0x108eb6120 nobj=9
    BUILD _sort_1_T_3_Int_17_...                 gen=0x108eb5fd0 nobj=10
    BUILD sort_4_ArgC_1_2_...                    gen=0x108c13a10 nobj=11
    BUILD sort_4_ArgC_1_1_...                    gen=0x108c138c0 nobj=12
    ENSURE-BEFORE gen=0x108c13a10 inst=True nobj=0  args=['Int','MutOrigin']
    ENSURE-AFTER  gen=0x108c13a10 -> Span_1_T_3_Int_... nobj=4

So `_ensure_generic_struct('Span', [...])` runs in the generator of `sort_4_ArgC_1_2_...`
(`0x108c13a10`), takes its link list from 0 to 4, and that unit publishes 11 entries — yet **none of
the 12 objects in the 1-argument `sort` closure defines a single `Span_` symbol**:

    for each of the 12 `.links` entries: nm -g … | T Span: 0
    TOTAL Span defs in the 12-link set: 0

and the Span instance object itself (`Span_1_T_3_Int_18_address…`, built with `nobj=3`) is not among
them. So the object the registration appends is in the list of ONE unit and in no published closure —
the next measurement is on `sort_4_ArgC_1_2_…`'s own `.links` (11 entries with the 4 new ones) to see
whether the Span OBJECT is there and its downstream objects are the ones this program links, and
whether the two `sort` instances' closures are merged by the root at all.

### 2026-11-30 (e) — the Span instance object IS on the link line now; the nm criterion is met for Span

Two fixes closed (d): the `.links` sidecar is published for every unit (a missing sidecar now means
"rebuild once", not "no dependencies"), and `links_out` returns the TRANSITIVE closure, because
nothing else flattens a dependency's own `.links` into the caller's list.

Measured on `sort(p)` (13 objects on the link line), with `nm` read correctly (`addr TYPE name`):

    Span symbols DEFINED: 62   (…_unsafe_ptr, …_as_ref, …___getitem___3b478c, …)
    undefined with no definition: []      ← for Span symbols

so the task's `nm` criterion holds: no undefined `Span_` symbol. (An earlier "0 Span symbols defined"
reading in this session was MY probe's bug — it tested `split()[0] == 'T'`, but `nm` prints
`<addr> T <name>`. The closure was already correct at that point for the Span object; the transitive
expansion fixed the round below it.)

### What the link says now, and it is a different, smaller gap

The link still fails, on five symbols, of which two are Span and three are not:

    _Span_1_T_3_Int_...___new          (an overloaded `__new__`, skipped by step 2's per-method rule)
    _Span_unsafe_ptr                   (the LOCAL boxed receiver: `var interval = stack.pop();
                                        interval.unsafe_ptr()` still lowers to the builtin name)
    _debug_assert, _std_bit_mask_splat_5a67e9, _unsafe_memcpy
                                       (instances the SPAN OBJECT's own body calls; its `.links` has 3
                                        entries and does not name them)

So the remaining work is, in order: (i) key `_erased_receiver_instances` from a local whose proven Mojo
type is `Span[...]` (`emit_resolve._proven_local_types`) — that removes `_Span_unsafe_ptr` and is the
half of this doc's step 5 not yet done; (ii) register the instance's `__new__` for the erased family
(step 2 skips every overloaded name; `__new__` is the one the constructor path composes); (iii) the
Span object's OWN dependency closure (`_debug_assert`, `_std_bit_mask_splat`, `_unsafe_memcpy`), which
is the same `.links` mechanism one level down — the object is built with `nobj=3`, so its own
elaborations during that build were not recorded.

Suites with these changes: `compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals),
`test_gimple` 476 passed / 0 failed.

### 2026-11-30 (f) — the boxed LOCAL receiver now calls the instance method

`var interval = stack.pop()` from a `List[Span[T, origin]]` is a boxed word, so `interval.unsafe_ptr()`
went through the scalar-receiver stub (`/* int64_t.unsafe_ptr() stubbed */`) and left the builtin
`Span_unsafe_ptr` in the unit's reference set. `emit_methods._erased_span_local_receiver` now reads the
receiver's PROVEN Mojo type (`emit_resolve._proven_local_mojo_type` — the proof `_quicksort`'s own
`List[Span[Int, MutOrigin]](capacity=…)` → `stack.pop()` already provides), materializes that
instance, casts the word to the instance pointer and lowers the call as an ordinary struct-method call
on its cname.

Measured on a fresh `_quicksort` unit: both `unsafe_ptr()` calls target the instance symbol —

    _t44 = Span_1_T_5_Int64_…_unsafe_ptr (_t43);
    _t45 = Span_1_T_5_Int64_…_unsafe_ptr (_t46);

— and no `int64_t.unsafe_ptr() stubbed` remains. `compile_stdlib` 610/0 · `test_gimple` 476/0.

**What the end-to-end link still reports (three items, all named):** `...___new` (an overloaded method
name step 2 deliberately skips; the constructor path composes the unsuffixed symbol), and three
instances the SPAN OBJECT's own body calls — `_debug_assert`, `_std_bit_mask_splat_5a67e9`,
`_unsafe_memcpy` — none of which its three-entry `.links` names, i.e. that unit's own elaborations are
not being recorded. A fresh in-process build of the unit shows the instance symbols, so the remaining
difference is CAS-side: the objects in that run were built before this change.

### 2026-11-30 (g) — `__new__` registered for the erased family; the Span object defines none

`_register_generic_struct` now also registers an erased base's `__new__` when — and only when — the
object's own symbol set contains exactly ONE `{instance}___new`. It is the one overloaded name the
constructor path composes unsuffixed, and the no-guess rule still holds: two symbols stay
unregistered, and every non-erased base keeps the refusal.

Measured, and it does NOT close `_Span_1_T_3_Int_…___new`:

    elaborate_generic_struct(span_src, 'Span', ['Int','MutOrigin']) -> object with 66 symbols
    symbols containing 'new': []

The Span instance object defines **no** `__new__` at all, so the reference cannot be satisfied by
registering it — the fix for that symbol is on the CALLER side (whatever composes
`{instance}___new` for an erased struct must lower the construction through `_alloc_Span` + field init,
the path every other `Span` construction already takes, instead of naming a method the instance does
not define). The reference is not in the `_quicksort` unit's C (`grep ___new` finds only the stub
comment), so it comes from another unit in the chain — the next measurement is `grep ___new` over all
13 objects' sources.

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals), `test_gimple` 476 passed / 0 failed.

### 2026-11-30 (h) — all five remaining references come from the SPAN OBJECT's own TU

`nm` over the 13 linked objects (read as `addr T name` / `U name`) names the object that references
everything still missing:

    42ba1ce314  (T symbols: Span_1_T_3_Int_…___bool__ / ___contains___… — the SPAN INSTANCE object)
        U _Span_unsafe_ptr
        U _Span_1_T_3_Int_…___new
        U _debug_assert
        U _std_bit_mask_splat_5a67e9
        U _unsafe_memcpy
    5225e88aae  (the `sort` instance)  U …_unsafe_subspan, …_unsafe_ptr  (defined by 42ba1ce314)

So `_quicksort` and `sort` are fine; the five undefined symbols are the SPAN OBJECT calling:

* `unsafe_ptr` on a receiver it still types as the BUILTIN `Span` (`Self`-relative annotations such as
  `Span[Self.T, _]` inside its own methods — the same erased-receiver dispatch, one level in, where the
  PROOF is `Self.T`-relative rather than a concrete local);
* its own `__new__`, which its TU never emits (checked: 66 symbols, none named `new`) — a construction
  inside a `Span` method must take the `_alloc_Span` + field-init path;
* three siblings — `_debug_assert`, `_std_bit_mask_splat_5a67e9`, `_unsafe_memcpy` — whose instances its
  three-entry `.links` does not name (so its own elaborations during that build were not recorded).

That is the whole remaining list for the sort chain, and each item is the *same mechanism already
landed* applied inside a struct instance's own TU rather than a call site: (i) the erased-receiver
dispatch needs the `Self`-relative proof, (ii) the constructor path must not name `__new__` for an
erased struct, (iii) the instance's own sibling elaborations must reach its `.links`.

### 2026-11-30 (i) — including bracketed generic names in the unit's imports: measured, regressed, reverted

The Span object's `splat[dtype](...)` is a **bracketed** call to an imported generic, and
`elaborate._instance_import_text` deliberately keeps only PLAIN calls (`name(`), so the unit never
registered `splat` and emitted `extern int64_t std_bit_mask_splat_5a67e9 (_Bool);  /* from
std.bit.mask */` with no object behind it — one of the five undefined symbols of (h).

Adding bracketed names to that keep-set does what it says: the Span object's own link list grows
**3 → 9 objects** (and the whole program's 13 → 19). But it regresses the stdlib sweep:

    compile_stdlib.py  PASSED: 609  FAILED: 1 (0 expected, 1 unexpected), 4 refusals
      std/simd.mojo  → SIMD[exp.dtype, self.length] instance:
                       error: failed to infer parameter 'dtype' of 'bitcast'

i.e. exactly the hazard the original docstring named — importing a generic definition changes how a
bracketed call resolves, and inside a still-generic body (`bitcast[dtype=…]` with `Self`-relative
arguments) the newly-registered call elaborates where it previously stubbed, and refuses.

So the inclusion must be NARROWED rather than dropped: keep a bracketed name only when every bracket
argument its call sites spell is CONCRETE (no `Self.`/unbound identifier). That would admit
`splat[Self.dtype]`… no — it would exclude it too, which is the tension: `splat`'s own argument is
`Self`-relative in span.mojo and concrete by the time the instance exists. The honest next step is to
decide that per-call: register the generic in the unit ONLY when the call site's own bracket text, after
the struct's type-argument substitution, is concrete — which `_instance_import_text` cannot see (it
scans the pre-substitution body) and `_register_imported_generics` can (it runs on the SUBSTITUTED
source). Move the decision there.

The change is reverted: compile_stdlib 610 passed / 0 failed (0 unexpected, 0 refusals), 0 refusals.

### 2026-11-30 (j) — the real cause of `_std_bit_mask_splat_5a67e9`: the instance's imported MODULE is never compiled

The narrowing this round was supposed to implement turns out not to be the issue: the call is not
bracketed at all in the substituted source. `span.mojo` writes `splat(value < needle)` and
monomorphization leaves it plain, so `splat` IS in `_instance_import_text`'s plain set, the import line
IS in the unit, and the unit binds the call to the imported module's own symbol — emitted as

    extern int64_t std_bit_mask_splat_5a67e9 (_Bool);  /* from std.bit.mask */

The definition is missing because **nothing compiles `std.bit.mask`**: the only importer is
`span.mojo`, whose code exists nowhere but inside the Span instance's TU, and the ROOT translation
unit does not inline it (verified: the root's C contains no non-`extern` line mentioning
`std_bit_mask_splat`). The same holds for the other three (`_debug_assert`, `_unsafe_memcpy`,
`_is_gpu`/`_is_apple_gpu`/`_std_sys__build_is_debug_build` that appear once more objects are linked).

So the remaining item is one feature, not a patch: **an isolated instance TU's imported modules must be
compiled and linked**. The pieces are in place — `build_stdlib_dylib._compile_one_object(src, path,
name, workdir, gcc, …)` already compiles one module to an object, and the standalone spelling it
produces is exactly the one the instance calls (`std_bit_mask_splat_5a67e9`, i.e.
`{module}_{fn}_{hash}`), so a caller-side wiring of "for each module named in the unit's import text,
obtain its object (CAS-keyed like every other object) and append it to `_link_objects`" should close
`_std_bit_mask_splat_5a67e9`, `_debug_assert` and `_unsafe_memcpy` at once. The open questions a round
must answer before landing it: where the memo lives (per compile, keyed on module + compiler
fingerprint), whether the codegen may import build tooling (layering), and what `compile_stdlib`'s
in-process path does with such a request (it must not spawn a compiler per module in the sweep).

That is the next round's plan. This round's negative results (bracketed-name inclusion regressing
`std/simd`, and the plain-call diagnosis above) are what make it the right one.

### 2026-11-30 (k) — the obvious shortcut for (j) measured: `do_imports=True` on an instance TU does not work

Before building the feature, the cheap alternative was measured: build the Span instance TU with
`GimpleGen(do_imports=True, …)` so its own narrowed import text (`from std.bit.mask import splat`,
`from std.memory import …`) inlines the modules whose symbols it calls.

It does not work, and the reason is structural: the inline pass follows the imported modules' OWN
imports, so the instance TU pulls the stdlib closure (std.sys.intrinsics, .atomic, .static_tuple,
.variant, std._gpu.primitives.id, …) and refuses on the first bracketed generic call it meets —

    # ERROR: compiling imported module 'std.sys.intrinsics': cannot compile in-process:
      a bracketed call expect[...]() needs the generic instantiated, which the single-unit
      path does not do; link mode (fire build) does

i.e. exactly the in-process limitation the root's own import path already answers with a refusal. The
probe ran past 5 minutes and had not finished, which also rules it out for the 610-file sweep.

So (j)'s feature stands as written: compile ONLY the modules the unit names and obtains their objects
(CAS-memoised, keyed by module + compiler fingerprint), never the transitive closure — the narrowed
import text is already the right candidate list, and `build_stdlib_dylib._compile_one_object` is the
existing tool that produces the matching `{module}_{fn}_{hash}` spelling. The layering question that
round must answer first is whether that tool moves into a neutral module (it currently lives in the
build tooling, which the codegen must not import).

### 2026-11-30 (l) — LANDED: an instance TU links its imported modules' objects (one symbol resolved)

`monomorphize` now has `_instance_import_modules` (the modules the unit's narrowed import text names)
and `_instance_module_object` (that module compiled STANDALONE into a CAS object, keyed by module path
+ compiler fingerprint, memoised in-process). `build()` appends those objects to `gen._link_objects`
**before** the `.links` sidecar is serialized, so they travel to the caller like any other dependency.
`build_stdlib_dylib` is imported INSIDE the builder — it imports `gimple_codegen`, which imports this
module — so the layering question `(j)` raised is answered by a deferred import rather than a move.

Measured: the program's object set grows **13 → 16** and `_std_bit_mask_splat_5a67e9` is **resolved**
(it was the first of the five). To see it, `build()` must actually run: the fingerprint only changes
when the compiler's own sources change, so an all-hit run replays the old sidecar — the measured
`BUILD Span… nobj=6 links=[…, 436d190020, 84c7be6395, b23de5c7ea]` is the proof that the three module
objects are in the list.

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.

**Four references remain, all from one object:**

| symbol | why it is still missing |
|---|---|
| `_Span_1_T_3_Int_…___new` | a construction inside a `Span` method composes `{instance}___new`, and the Span object defines no `__new__` (66 symbols, none named `new`). Must lower through `_alloc_Span` + field init. |
| `_Span_unsafe_ptr` | a `Self`-relative erased receiver (`Span[Self.T, _]`) inside the Span object's own methods — the same dispatch as the boxed local, with a `Self`-relative proof. |
| `_debug_assert`, `_unsafe_memcpy` | the unit calls them under ITS spelling, but the standalone module object emits them under the MODULE's (`_std_builtin_debug_assert__debug_assert_msg_37bd8e`, and `std.memory`'s object defines no `unsafe_memcpy` at all — it is a template emitted on demand). Fix direction: pass `no_mangle=(the exact symbols the unit references,)` to `compile_module_to_c` for that module, which is the option that exists for exactly this caller-spelling case. |

### 2026-11-30 (m) — `_unsafe_memcpy`'s real cause: a generic call with only KEYWORD arguments declines, and the fallback drops them

The `no_mangle` idea of `(l)` cannot fix this one, and the reason is a separate, hand-measured defect.
span.mojo's call is

    unsafe_memcpy(dest=self._data.unsafe_bitcast[U](), src=copy_from._data, count=len(self))

`unsafe_memcpy` is GENERIC (`std/memory/memory.mojo:250`, `def unsafe_memcpy[`), it IS registered in
the unit (`from std.memory import unsafe_memcpy` + `def unsafe_memcpy[` matches the generic
registration), and yet the unit emits

    extern int64_t unsafe_memcpy (...);   /* from std.memory */
    unsafe_memcpy ();

i.e. the call lowered to a **variadic extern with zero arguments**: the inferred-generic path declines
(every argument is a keyword argument, and `_lower_call`'s inference reads `node.args`), and the
fallback that takes over drops `node.kwargs` entirely. That is why no module object can satisfy it —
the symbol it references is a bare `unsafe_memcpy` prototype, not `std.memory`'s generic instance.

Two fixes are therefore needed for this symbol, in this order:

1. **the fallback must not silently call with no arguments** — a declined generic call with keyword
   arguments should pass them (positions resolved against the callee's parameter names) or refuse;
   calling `f()` where the source says `f(a=1, b=2)` is a silent miscompile regardless of linkage;
2. only then can the instance be elaborated (or the module object's symbol match), which is what
   `(l)`'s `no_mangle` would then serve.

This is a distinct bug from the sort chain and is written up here because it is the third of the four
remaining symbols; the other two (`...___new`, `_Span_unsafe_ptr`) keep the mechanisms (l) recorded.

### 2026-11-30 (n) — LANDED: an all-keyword call no longer loses its arguments

The `(m)` defect is fixed, in both call paths: a call whose arguments are all keywords to a callee whose
parameter list the unit does not know used to be emitted with **no arguments at all**.

* `_lower_named_call` (value position): after the default/kwarg padding arm, `if kwarg_dict and not
  arg_pairs: arg_pairs = list(kwarg_dict.values())`.
* `_gen_stmt_ExprStmt` (the statement-level twin, which is the path span.mojo's `unsafe_memcpy(…)`
  actually takes): the same arm, in the same place.

Measured, on a fresh Span instance unit:

    before:  unsafe_memcpy ();
    after:   unsafe_memcpy (_t9, _t10, _t11);

The values are passed in the order WRITTEN; a call written out of the callee's declaration order then
fails visibly at gcc rather than silently passing nothing, which is the direction this codebase takes
for a call it cannot bind (`_lnc_pad_args`'s own comment records the same choice for `memcpy`).

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.
`_unsafe_memcpy` is still an undefined extern (std.memory's standalone object emits no such symbol —
it is a template emitted on demand), so the next thing for that one is to elaborate
`unsafe_memcpy[…]` in the unit, which its keyword arguments now make possible to bind.

### 2026-11-30 (o) — LANDED: `_debug_assert` resolves (the `_util_pairs` row removed)

The `_util_pairs` row `('debug_assert', 'void debug_assert(...);')` declared the name, which DEFINES
the shared `_MOJO_STUB_debug_assert` guard and therefore suppressed the weak "unavailable in compiled
mode" DEFINITION the unknown-name path emits for the same name. The call site then bound to a
declaration nothing defines — inside an isolated instance unit that is a link failure.

The row is removed (with that reasoning in its place, the same defect and fix the parent doc records
for `sort`'s row). Measured on a fresh Span instance unit:

    #ifndef _MOJO_STUB_debug_assert
    #define _MOJO_STUB_debug_assert
    __attribute__((weak)) int64_t debug_assert (...) { mojo_print("debug_assert: unavailable in compiled mode"); … }
    debug_assert (_t2, _t7, a);
    debug_assert (_t8, _t13, b);

and the program's link set drops `_debug_assert`:

    link rc 1, objects 16, remaining undefined:
      _Span_1_T_3_Int_…___new, _Span_unsafe_ptr, _unsafe_memcpy

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.

Note the consequence: the weak definition PRINTS when called, so if the sort chain reaches one of these
`debug_assert` calls the acceptance run would show the message. A real (strong) definition wins over a
weak one, so this cannot mask a later implementation; and the alternative — a dangling declaration —
is a build failure.

### 2026-11-30 (p) — LANDED: the statement-position gate is narrowed, but only where an instance can be carried

The `ExprStmt` fast path refused to elaborate an imported generic because
`gen._locally_binds_name` answers True for a name this module's own `from M import f` brought in
(`_own_imported_func_home`). The gate now tests a REAL shadow (a local/param of the body, this
module's own top-level def, a module-level global value) and adds `_carry`:

    _carry = gen.link_imports or gen._is_elaborated_instantiation

`_carry` is what keeps the single-unit in-process path out of it: that path cannot deliver an instance
object, and routing its statement calls here was measured (part 7's first experiment) to turn six
stdlib modules red with gcc errors in the elaborated call's text.

Measured effect: `_elaborate_generic_call` is now reached for std.memory's
`unsafe_memcpy(dest=…, src=…, count=…)` inside the Span instance unit

    ATTEMPT unsafe_memcpy kwargs=['dest','src','count'] args=0 registered=True
       -> None                      ← it declines, and the reason is inference

`unsafe_memcpy[T: AnyType](*, dest: MutPointer[T, _], src: Pointer[T, _], count: Int)` cannot bind `T`
from erased C pointer types: `infer_type_args(tmpl, ['int64_t *','char *','int64_t'], None)` answers
None, because `_unify_param_ann` needs a PROVEN Mojo pointer type (`Pointer[X]`) and the unit has only
`char *`/`int64_t *`. So this symbol needs the `Pointer[…]` proof for an argument built by
`.unsafe_bitcast[U]()` — a distinct inference item, recorded here.

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.
The sort program still reports the same three undefined symbols; the gate is no longer one of its
blockers (`sort(p)` now reaches elaboration in link mode, which is where part 7 needs it).

### 2026-11-30 (q) — the `Self` and `_`-wildcard receivers now dispatch to the instance (direct TU: 3 → 0 builtin calls)

Two receiver spellings were still composing the builtin `Span_unsafe_ptr` inside the Span instance
unit, both because the erased-instance record was only made for a CONCRETE mention:

* `Self` in a method (`__copyinit__(out self, *, rhs: Self)`, `__moveinit__`): `_param_ctype` resolves
  it to the builtin `Span *`, and the call on `rhs` composed `Span_unsafe_ptr (rhs)`.
* `Span[Self.T, _]` after substitution (`other: Span[Int, _]`): the `_` wildcard failed the
  concreteness test, so nothing was recorded.

`funcs_shared._erased_note_param_instance` now handles both: a `Self`-typed parameter (or one whose
mention carries a `_` wildcard) inside a method of an erased fat-pointer instance records the
ENCLOSING instance (`gen._current_struct_name`) as the receiver's instance. Measured on the
`Span[Int, MutOrigin]` unit built in-process:

    builtin `Span_unsafe_ptr (...)` calls:  []          (was 3: rhs, move_from, move_from)
    instance `…_unsafe_ptr (...)` calls:    12

The end-to-end program still lists `_Span_unsafe_ptr` from one object, so at least one more spelling
exists (its TU has 67 defined symbols; the caller's own methods are the remaining candidates — a
`@staticmethod` or a nested def, where `_current_struct_name` is not the enclosing struct).

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.

### 2026-11-30 (r) — LANDED: `_Span_unsafe_ptr` resolves; the cause was the declaration-only row

The localisation this round asked for came out differently than expected, and the measurement is the
point: the Span instance unit's C contains **no call** to `Span_unsafe_ptr` at all (9 occurrences, all
inside two stub blocks), yet the object referenced it. The reason is the `_util_pairs` row
`('Span_unsafe_ptr', 'int64_t Span_unsafe_ptr(...);')`: it is emitted FIRST, DEFINES the shared
`_MOJO_STUB_Span_unsafe_ptr` guard, and the weak "unavailable in compiled mode" DEFINITION later in the
same unit is `#ifndef`-skipped — the exact defect fixed twice already (`sort`, `debug_assert`).

Row removed (reason recorded in its place). Measured, `sort(p)`'s link set:

    before:  _Span_1_T_3_Int_…___new, _Span_unsafe_ptr, _unsafe_memcpy
    after:   _Span_1_T_3_Int_…___new,                 _unsafe_memcpy

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.

Two symbols remain, both with their mechanism already named: `…___new` (a construction inside a `Span`
method must take `_alloc_Span` + field init) and `_unsafe_memcpy` (its `T` cannot bind from erased C
pointer types; needs the `Pointer[…]` proof for `.unsafe_bitcast[U]()`).

### 2026-11-30 (s) — LANDED: `…___new` is gone; a `Self(...)` in an erased instance constructs inline

`_lower_self_ctor` handled `Self(...)` two ways: inline construction for an in-TU materialized struct
(`_intu_structs`), and otherwise a call to `{sname}___new` plus a stub declaration. An ELABORATED
INSTANCE has neither — std's `Span` object defines no `__new__` at all (66 symbols, none named `new`) —
so `Self()` inside a `Span` method left `_Span_1_T_3_Int_…___new` undefined at link.

The inline branch now also covers an erased fat-pointer instance whose `{sname}___new` this unit will
not emit: allocation (`_alloc_<instance>`) plus the `__init__` overload the real argument types select,
exactly as a call site does. Deliberately narrow — `gimple_ctypes.ERASED_SPAN_STRUCTS` only. The first
cut omitted that restriction and took `compile_stdlib` to **609/1** with four refusals in
`std/simd.mojo` (`SIMD[exp.dtype, self.length]`: "invalid conversion in gimple call"), which is why the
family check is load-bearing.

Measured, `sort(p)`'s link set:

    before:  _Span_1_T_3_Int_…___new, _unsafe_memcpy   (link rc 1)
    after:                            _unsafe_memcpy   (link rc 1)

`compile_one std/simd.mojo` RC 0; `compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals);
`test_gimple` 476 passed / 0 failed.

One symbol left: `_unsafe_memcpy`, whose `T` cannot bind from erased C pointer types
(`infer_type_args → None`); it needs the `Pointer[…]` proof for `.unsafe_bitcast[U]()`. After that,
part 7's registration and done-when.

### 2026-11-30 (t) — LANDED: the link CLOSES. `sort(p)` builds and runs (no undefined symbol)

The last reference was `_unsafe_memcpy`, and its cause is not inference on a `Pointer[…]` proof: the
call sits in `unsafe_init_copy_from[U: Copyable]`, a METHOD-LEVEL generic of the struct, so `U` is
unbound in the struct's own instance unit and **no instance can exist there**. The
imported-symbol extern it bound to was therefore a name nothing defines.

`_lower_named_call` now answers that shape honestly: a name this unit registered as an imported
GENERIC, in an ISOLATED INSTANCE unit, that has no recorded definition
(`fname_raw in gen._imported_generics and fname_raw not in gen.func_return_types and
gen._is_elaborated_instantiation`) is lowered through `_lnc_unknown`'s weak "unavailable in compiled
mode" definition — which a real definition still overrides — with its arguments lowered for their side
effects first.

Measured, `sort(p)` with `sort` registered:

    link rc: 0                     ← was 1 for every run of this thread
    stdout:  'Span.as_ref: unavailable in compiled mode3\n'   |

So the whole chain now LINKS and RUNS. What it prints is the honest stub message for `Span.as_ref`
(and the value `3`, i.e. the sort did not reorder) — the functional half of part 5 is a *dispatch*
gap now, not a link gap: some caller still composes the builtin `Span_as_ref`, which is the same
question `(q)` answered for `unsafe_ptr`, one spelling further.

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.

### 2026-11-30 (u) — the `Span_as_ref` stub is in `_insertion_sort`'s object, and that object is a cached one

Localised, with the same `nm`-then-C step that closed `unsafe_ptr`:

    c9b292ddc2  T: _Span_as_ref (W), _insertion_sort_1_T_3_Int_6_origin_9_MutOrigin, …

i.e. the stub is DEFINED and CALLED inside the `_insertion_sort[Int, MutOrigin]` instance object.

Building that unit freshly, in process, with the same `generic_struct_paths` the real path supplies:

    gsp: {'Span': 'span.mojo'}
    builtin calls: []
    instance calls: ['_t2 = Span_1_T_3_Int_…_as_ref (…)']
    erased map: {'span': 'Span_1_T_3_Int_…'}

So the dispatch DOES handle this receiver (`span`, a `Span[T, origin]` parameter). The object in the
program is therefore a CACHE HIT from before those changes: instrumenting
`_erased_note_param_instance` across the whole program compile printed NOTHING — no Span-typed
parameter was processed at all, which is only possible if no instance was rebuilt in that run.

**Next measurement (one command):** force the chain to rebuild — the instantiation key folds
`compiler_fingerprint()`, so touch any file in `_COMPILER_SOURCES` (or run after the next source
change) and rerun `sort(p)`; then `_erased_note_param_instance` must print for `span`, the object must
carry the instance `as_ref` call, and the program must print `1` with no stub message. Until then the
end-to-end output of `(t)` (`Span.as_ref: unavailable …3`) describes a stale object, not the current
codegen.

### 2026-11-30 (v) — the ROOT's `sort` elaboration does not go through the `generic_struct_paths` argument

Two measurements pin the remaining stub better than (u) did:

* forced rebuild (`MOJO_GEMM_FUSE=1`, which is folded into `compiler_fingerprint()`, so every
  instantiation key changes) and the program still prints
  `Span.as_ref: unavailable in compiled mode3`;
* the ROOT's C does call the real instance
  (`sort_4_ArgC_1_1_1_T_3_Int_6_origin_9_MutOrigin_6_stable_5_False (_t16);`, 16 objects), so `sort` IS
  elaborated;
* but instrumenting `emit_resolve._param_struct_paths` over the whole compile prints **nothing** — it
  is never evaluated, so the call site it belongs to
  (`emit_resolve._elaborate_generic_call`'s `el.elaborate_generic_call(…, generic_struct_paths=…)`) is
  NOT the path that elaborates the root's `sort(p)`. The instances therefore get no
  `generic_struct_paths`, `Span` is unregistered in `_insertion_sort`'s TU, and `span.as_ref()` composes
  the builtin name there — which is exactly the object (u) localised.

So the remaining work is: find the ROOT acceptance path that elaborates a prelude generic
(`sort` is registered through `_PRELUDE_GENERICS` → `_register_imported_generics` → some arm of
`_lower_call`) and give it the same `generic_struct_paths=_param_struct_paths(...)` argument. The
helper and the plumbing already exist and are verified (a unit built in process with that argument
emits the instance `as_ref` call and no builtin one); only this second call site is missing.

### 2026-11-30 (w) — measured which instantiations actually receive `generic_struct_paths`

Instrumenting `mm.instantiate` itself (the one place that sees the VALUE) over a forced-rebuild run:

    INST sort_4_ArgC_1_2_1_T_3_Int_…        gsp={'Span': 'span.mojo'}
    INST _sort_1_T_3_Int_…                 gsp={'Span': 'span.mojo'}
    INST _quicksort_1_T_3_Int_…            gsp={'Span': 'span.mojo'}
    INST _insertion_sort_1_T_3_Int_…       gsp={}          ← the object that carries the stub
    INST _quicksort_partition_left/right   gsp={}
    34 × Span_1_T_3_Int_…                  gsp={}          (struct instances; (j) covers their modules)

So the plumbing works for the units elaborated from the ROOT, and is EMPTY for the units elaborated
from INSIDE an instance TU (a sibling call: `sort`'/`_sort`'s bodies calling `_insertion_sort`). The
`_param_struct_paths` argument at that call site evidently returns `{}` before its base loop — the next
measurement is a print inside `_param_struct_paths` for that call (template found? base list? prelude
lookup?), because the same helper answers `{'Span': …}` when called by hand with the same
`(module_src, '_insertion_sort', 2)`.

A context-free prelude fallback (resolving `std.collections.span` through `module_loader.STDLIB_PATH`
rather than the gen's parse cache) was tried for this and measured to change nothing — `gsp` stayed
`{}` — so it was reverted rather than kept as unverified code.

### 2026-11-30 (x) — LANDED: the inferred path dropped `generic_struct_paths`; the stub message is gone

Root cause, found by instrumenting `Elaborator.elaborate_generic_call`:

    EGC _insertion_sort gsp=None                       ← the unit that carried the stub
    EGC sort           gsp={'Span': …}
    EGC _quicksort     gsp={'Span': …}

`Elaborator.elaborate_generic_call_inferred` (the INFERRED path — a bare call, like
`_insertion_sort(interval, cmp_fn)` inside the sort instance's TU) has its own signature and did not
accept `generic_struct_paths`, so it called `elaborate_generic_call` without it. Every inferred generic
instance therefore got none, while a bracketed one got them.

Both fixed: the parameter is threaded through `elaborate_generic_call_inferred`, and
`emit_resolve`'s inferred call site passes `_param_struct_paths(...)` like the explicit one.

Measured, `sort(p)` with `sort` registered:

    before:  stdout 'Span.as_ref: unavailable in compiled mode3\n'
    after:   stdout '3\n'          ← link rc 0, NO stub message

So the chain now runs entirely on real code. What remains is functional and different in kind: the sort
does not REORDER (`p[0]` is still `3`), so the acceptance (`1`) is not met yet — the next measurement is
whether `_quicksort`/`_insertion_sort` mutated the span's `_data` (the list's own storage) or a copy,
and whether the comparator the 1-argument `sort` supplies is a real binding.

`compile_stdlib` 610 passed / 0 failed (0 unexpected, 0 refusals); `test_gimple` 476 passed / 0 failed.

### 2026-11-30 (y) — the chain now runs with no stub and does NOTHING; the next question is the comparator/loop

Follow-up measurement to (x), printing all three elements:

    stdout: '3 1 2\n'                link rc 0      (before: '3\n' plus the stub message)

So the sort instance and its helpers are real code now (no "unavailable" message anywhere), the span
header reaches them with the list's own storage, and the result is byte-identical to the input: not
mutated, not reordered. Two candidate causes, both measurable next:

1. the 1-argument `sort(span)` supplies a default comparator (`Some[def(T, T) -> Bool]`) whose binding
   is a null function pointer, so every comparison answers 0 and no swap is ever taken;
2. `len(span)`/`insertion_sort_threshold` inside the instance makes the loop body dead (`len` read from
   a header whose `_len` is 0, or the threshold branch taken).

The first thing to check is the emitted call to the comparator inside `_insertion_sort`'s C (is it a
function-pointer call through a non-null value?) and the span's `_len` at entry.

### 2026-11-30 (z) — the sort is a no-op because `Pointer[T]`'s methods are SILENT stubs

The instruction's first check answers it. `_insertion_sort`'s emitted body (fresh unit, gsp supplied):

    _t2 = Span_…_as_ref (_t3);                  ← real instance method
    _t4 = (int64_t)_t2;
    _t5 = int64_t_as_unsafe_any_origin (_t4);
    array = _t5;
    _t6 = span->_len;   size = _t6;             ← the length is right (3)
    …
    _t12 = _t10;  /* int64_t.unsafe_offset() stubbed */
    _t13 = _t12;  /* int64_t.unsafe_take_pointee() stubbed */
    value = _t13;

So `len(span)` is correct and the comparator is not the problem: `array` is a `Pointer[T]` **erased to an
`int64_t` word** (`Pointer` is in `gimple_ctypes.ERASED_WORD_STRUCTS`), and every method the sort needs
on it — `unsafe_offset`, `unsafe_take_pointee`, `unsafe_write`, `unsafe_ptr` — is one of the codegen's
SILENT stubs (the `/* … stubbed */` comment form, not the weak "unavailable" definition), so each call
answers the receiver itself and **no memory is ever read or written**.

That is why the run is byte-identical (`3 1 2`) with no message anywhere.

This is a distinct feature, not a defect in the chain this doc has been fixing: a `Pointer[T]`'s runtime
API (offset arithmetic, load, store) on the erased word. It needs the element size, which the CALLER can
prove (`Pointer[Int]` → 8) but the erased word cannot carry, so it belongs with the same "erased-ABI
dispatch" decision part 5 already made for `Span` — one receiver family further
(`doc/POLICY` aside, this is exactly the "features larger than Span/List" the parent doc's stop
condition named).

Everything else on the sort path is now real: the link closes, every Span method is the instance's own,
no stub message is printed, and `compile_stdlib` 610/0 · `test_gimple` 476/0 hold.
