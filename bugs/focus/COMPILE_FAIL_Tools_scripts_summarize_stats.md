# COMPILE_FAIL: Tools/scripts/summarize_stats.py

Source: `Tools/scripts/summarize_stats.py`

The earlier doc (`bugs/hard/` and `bugs/mid/` copies) was deleted on master by
11ce12c18 with the message "closure factory shapes verified", but the real file
still refuses. It is restored here because the bug is open.

## Status (2026-12-15, lane a20n427 — PARTIAL: factory pin PASSES; real file reaches g++ companion compile, 3 emission loci left there)

Branch `work/a20n427-compile-fail-tools-scripts-sum`, tip `5420247b7`
on base `1d8858318` (9 prior loci commits below, `76594ab1c`..`983119bc6`).

- **Factory pin PASSES** (`test_argparse_argumentparser_cross_unit_runs`
  prints `hello`): locus (2) warnings determinism was already fixed
  by `f5fe79a14`; this round's sequence after it: erased-receiver
  word-field `is None` by box kind (`32fab24bb`), instance `__call__`
  dispatch in `mojo_fnptr_call_N` (`1ef064f99`), bound methods not
  classified as strings in heap containers (`e0c6c0b72`), local-copy
  dispatch-read None evidence (`983119bc6`). Each locus pinned in
  `test_gimple.py`.
- **Real file:** staged tree copied from the parked lane's worktree
  (`.tmp/Tools/scripts/summarize_stats.py` + `.tmp/Include/` +
  `.tmp/Python/` + fixture `.tmp/stats1/a.txt`); CPython reference
  runs clean (rc 0). `fire.py build` now gets past the generator
  refusal (`956efe685`: yield sites tag free-function struct results
  via `func_return_types`; .cpp casts spell `bool`) and the
  range-for over a list-returning method call (`5420247b7`) to the
  g++ companion compile, which fails with 6 errors in 2 generator
  bodies (`iter_pre_succ_pairs_tables`, `iter_specialization_tables`),
  measured on the generated `.cpp`:
  1. lambda -> word-param cast: `Table(..., lambda *_: pred_rows)`
     inside a generator body: the lambda lowers to
     `std::function<int64_t(MojoList*)>` and the pad-cast wraps it
     `(int64_t)(std::function...)` — invalid. Needs the word-lambda
     expr (`_cpp_lambda_word_expr`) at constructor/method call args
     whose param ctype is the int64_t word, in
     `_cpp_pad_struct_method_call_args` callers (args are lowered
     to text before padding sees them).
  2. local typing: `opcode_head_stats = head_stats.get_opcode_stats(...)`
     declared `int64_t` (join with the `= None` else arm) but assigned
     `OpcodeStats*` — receiver param erased, method-return typer
     cannot resolve; declaration should join to the struct pointer.
  3. `names &= opcode_head_stats.get_opcode_names()` emitted
     `names = names &= 0` — RHS dropped; `&=` on a MojoList* local in
     a cpp body has no lowering (set-intersection semantics; only
     reached when head_stats is not None).
- **Verification (this round):** `test_gimple.py` direct **526 passed,
  0 failed**; `tools/suite.py stdlib-syntax` exit 0; header scan
  (`rthdrscan`) exit 0 after `--fix` census refix (1119 declarations);
  dylib driver rc 0, 254 modules, 0 skips, export 1351/1352 (sole
  undefined pre-existing `HelpFormatter._iter_indented_subactions`).
  No gate/bootstrap/native/full-check (owner's call).

Remaining, in order: (1) the three .cpp emission loci above;
(2) real-file runtime loci after it links (Counter subscript /
`values()` / `most_common()` per step 5 of the parked plan, Namespace
reads already exercised by the factory pin); (3) Done-when (real
`summarize_stats.py` output == CPython on `.tmp/stats1`, incl.
Counter) -> delete THIS doc + `dangling_doc_refs.py --ratchet` clean
in the same commit.

## Status (2026-12-14, lane a20n422 round 6 — PARTIAL: `**kwargs`-through-bound-value locus (1) fixed + pinned; factory pin this round blocked at load by the warnings locus (2))

Branch `work/a20n422-compile-fail-tools-scripts-sum`, commit
`4ac6e391b` on base `c98a6e732` (which carries `7fcc52487`).

- **Root cause measured:** the parser puts a `**d` spelling in
  `CallExpr.args` as `UnaryOp(op='**')` (never in `node.kwargs`), and
  lowering that node is the operand identity, so
  `_lower_bound_method_call_value` widened the kwargs dict pointer
  into positional slot 0 of `mojo_bound_method_call_kw_N`. Verbatim
  in the real argparse TU (`_ArgumentGroup.__init__`, source line
  1909): `_t46 = (int64_t)kwargs;` then
  `mojo_dict_set_int(_t47, "description", description);`
  `_t49 = mojo_bound_method_call_kw_1 (super_init, _t47, _t46);` —
  the dict pointer occupied the `description` slot and the packed
  dict held only `description`, so `prefix_chars` /
  `argument_default` / `conflict_handler` all missed their by-name
  lookup in the runtime registry core and padded their (absent)
  defaults as `0` — the round-5 `invalid conflict_resolution
  value: 0`. The registration row itself is innocent (measured:
  four names in C-slot order, `_has[] = { 0, 0, 0, 0 }`), and the
  `setdefault` insertions into `kwargs` were already correct.
- **Fix** (`mojo/backend_gimple/emit_methods.py`):
  `_bound_call_args_partition` lowers each argument once in written
  order, returning positional values and the `**` operands apart;
  `_bound_call_kw_dict` merges the spreads into the packed kwargs
  dict (`mojo_dict_copy` the first so the caller's dict is never
  mutated, `mojo_dict_update` each later spread and finally the
  literal pack — the direct-call convention). Both bound-value arms
  share the helpers (`_lower_bound_method_call_value` and its
  maybe-bound twin); the no-spread path is the same
  `_pack_kwargs_dict` call as before. A `*` spread still rides as
  one positional word (recorded residual, unchanged); the
  double-returning decline is unchanged.
- **Pin:** `test_bound_superinit_double_star_kwargs_bind_by_name_runs`
  (explicit-`(object)` hierarchy shaped on argparse: `setdefault`-
  populated `**kwargs`, `super_init(description=..., **kwargs)`,
  the string default `handler="error"` riding the explicit-kwargs
  superinit hop; shape asserts on the generated C plus a single-TU
  linked run vs CPython). Red pre-fix: `kw_1 (super_init, …)`
  shape measured on the base (temp worktree, removed) and in the
  real TU above. Green post-fix.
- **Generated C measured post-fix** (real argparse TU, same hop):
  `_t46 = mojo_dict_copy (kwargs);` …
  `mojo_dict_update (_t46, _t47);`
  `_t49 = mojo_bound_method_call_kw_0 (super_init, _t46);`
- **Factory pin:** NOT observable this round — it now dies at load
  before construction, verbatim `dyld: symbol not found in flat
  namespace '__py_warnings__deprecated_736984'` (the dylib defines
  `__py_warnings__deprecated_ab3516` and undefined-references
  `…_736984`, `nm`-measured). Identical on the pre-fix base this
  round (clean-tree dylib + pin, before the fix above): locus (2)
  manifested in both builds, unlike rounds 2–5. Locus (1)'s runtime
  proof is therefore the synthetic pin + the real-TU C above, not
  the factory pin's next failure.
- **Observed, not chased** (separate direct-ctor arm, candidate
  next locus): `Group(container, title, **kw)` — a `**`-only spread
  into a direct struct constructor whose callee declares
  `**kwargs` — raises `TypeError: Group() missing 1 required
  positional argument: '**kwargs'` in the synthetic, and the
  `*args`+`**kw` forwarding shape binds the forwarded kwargs wrong
  (`handler` falls back to the container default, `description`
  reads as a raw pointer word). Argparse's own forwarding call
  always passes an empty kwargs dict there, so the factory pin
  does not need it today.

Verification (memslot gb8 named jobs; cached builds only, no
`--no-cache`): new pin PASS; probes p21 PASS;
`tools/suite.py stdlib-syntax` exit 0 (peak 4.4 GB); dylib driver
rc 0, 253 modules, 0 `skip` lines, export table 1350/1351 (sole
undefined is the pre-existing
`HelpFormatter._iter_indented_subactions` generator);
`test_gimple.py` direct **505 passed, 1 failed** — the failure is
`flagged_re_compile_is_not_lowered_as_the_bare_pattern` (empty
stdout), proven to be the locus-(2) dyld abort above (standalone
client build aborts at load with the same symbol; identical
pre-fix this round), not this change. The three round-3/4/5
`_run_via_fire` neighbour pins likewise abort at load on the same
symbol this build — environmental, recorded not chased. No
headers changed, so no census, `rt_sigs` regeneration or header
scan. No gate/bootstrap/native/full-check run (owner's call).

Remaining, in order: (1) the warnings signature-hash determinism
locus (2) — now the blocker for observing the factory pin, since
it manifested in both of this round's dylib builds; (2) factory
pin prints `hello`, recording following loci (`add_argument`
dispatch, `parse_args`, Namespace reads) verbatim — expect the
`conflict_handler` locus gone once a loadable dylib exists;
(3) the direct-ctor `**kwargs` forwarding locus observed above;
(4) this doc's Done-when (real `summarize_stats.py` output ==
CPython on the fixture, incl. Counter).

## Status (2026-12-14, lane a20n419 round 5 — PARTIAL: inherited-method value-read locus (1) fixed + pinned; factory pin advances to the `conflict_handler` locus)

Branch `work/a20n419-compile-fail-tools-scripts-sum`, commit
`7fcc52487` on base `1165eb0d5` (which carries `519b2c5ad`).

- **Root cause measured:** the failing shape is a VALUE read, not a
  call — `ArgumentParser.__init__` does
  `add_group = self.add_argument_group`. The direct-call path already
  resolved the defining struct (`_lmc_defining_struct` in
  `_lower_struct_method_call`); the value-read twin in
  `_lower_MemberExpr` keyed only on the receiver's own struct, and it
  failed two ways in generated C (synthetic `Child(Base(object))`
  repro): inside `Child.__init__` the read hit a phantom
  presence-checked `record` FIELD minted into `Child`'s layout by the
  self-reads field pass (`_gmi_collect_self_reads` excludes only the
  struct's OWN method names, and the unmerged subclass has no grafted
  `record`), raising `AttributeError: 'Child' object has no attribute
  'record'`; outside, the gate answered on the phantom `Child_record`
  `func_return_types` key and bound a symbol no TU declares (gcc
  `Child_record undeclared`). The direct call in the same function
  already emitted `Base_record` throughout.
- **Fix:** (a) `emit_exprs._lower_MemberExpr` method-value gate
  resolves `_lmc_defining_struct` and binds the defining struct
  (criteria + `@property` arm read on the defining struct; an
  override still wins, the walk stops at the receiver; unknown
  defining struct keeps the receiver name exactly as before);
  (b) `module_gen._gmp_register_struct_fields` self-reads mint skips
  names defined anywhere in the struct's MRO (the `self`-read twin of
  the existing `_scan_body_for_local_field_access` guard; names the
  subclass ASSIGNS were already fields from the write pass, so
  instance shadowing is preserved); (c) that local-field scan's
  direct-base-only guard widened to the full MRO walk (a grandchild
  read minted the same phantom one level down); (d)
  `emit_methods._lower_bound_method_value`: an inherited `@classmethod`
  read as a value binds `cls` to the receiver's class tag, not the
  defining struct's (erased receivers unchanged).
- **Pin:** `test_inherited_method_value_read_on_subclass_runs`
  (explicit-`(object)` hierarchy; value read positional + kwargs and
  direct call inside `__init__`, inherited `@property` read,
  grandchild MRO depth two, override wins, outside value/direct
  reads; CPython-differential). Red pre-fix per shape above; green
  post-fix.
- **Generated C measured** (synthetic TU): `Child` loses the phantom
  `record` field and its presence arm; `_funcptr_Base_record` is bound
  in both `Child___init__` and `main`; `_mojo_getattr_Child` answers
  `record` with `(Base *)obj` cast.
- **Factory pin advanced.** `test_argparse_argumentparser_cross_unit_runs`
  no longer fails with `AttributeError: ... 'add_argument_group'`:
  construction now resolves and CALLS `_ActionsContainer.add_argument_group`,
  builds the `_ArgumentGroup`, and enters its `__init__`. First failure
  is now verbatim `ValueError: invalid conflict_resolution value: 0`,
  frames `argparse__ActionsContainer__get_handler` <-
  `argparse__ActionsContainer___init__` <-
  `mojo_bound_method_call_kw_1` <- `argparse__ArgumentGroup___init__`
  <- `argparse__ActionsContainer_add_argument_group` <-
  `mojo_bound_method_call_1` <- `argparse_ArgumentParser___init__` <-
  `mojo_bound_method_call_kw` <- client `main`: the
  `update('conflict_handler', container.conflict_handler)` +
  `super_init(description=..., **kwargs)` hop delivers `0` (an int)
  where `'error'` belongs. Not chased this round (scope was locus (1)).
  The warnings dyld abort again did not manifest in this round's builds.

Verification (memslot gb8 named jobs; cached builds only, no
`--no-cache`): new pin PASS (with the round-3 and round-4 pins,
3 passed); `test_gimple.py` direct **506 passed, 0 failed**;
`tools/suite.py stdlib-syntax` exit 0 (peak 4.4 GB); dylib driver
rc 0, 253 modules, 0 `skip` lines, export table 1350/1351 (sole
undefined is the pre-existing
`HelpFormatter._iter_indented_subactions` generator); the driver's
six generic-instance "not emitted" notes are as at the parent commit.
Full factory + probes files: 61 passed, 7 failed — the factory pin
above, the pre-existing p9 probes failure, and five C++-coroutine-path
/gettext failures verified IDENTICAL on base `1165eb0d5` in a temp
worktree (removed) — pre-existing, not this change. No headers
changed, so no census, `rt_sigs` regeneration or header scan. No
gate/bootstrap/native/full-check run (owner's call).

Remaining, in order: (1) the `conflict_handler` kwargs-dict bound-call
locus above (`_ArgumentGroup.__init__` -> `_ActionsContainer.__init__`
delivering `0`); (2) the warnings signature-hash determinism locus
(latent, order-dependent — not reproduced in this round's builds);
(3) factory pin prints `hello`, recording following loci
(`add_argument` dispatch, `parse_args`, Namespace reads) verbatim;
(4) this doc's Done-when (real `summarize_stats.py` output ==
CPython on the fixture, incl. Counter).

## Status (2026-12-14, lane a20n416 round 4 — PARTIAL: `basename` locus (1) fixed + pinned; factory pin advances to the `add_argument_group` locus)

Branch `work/a20n416-compile-fail-tools-scripts-sum`, commit
`519b2c5ad` on base `84aabc315` (which carries `36937d0cb`).

- **Root cause measured:** the value read and the call read of the
  same receiver canonicalised differently. `_os.path` (argparse's
  `import os as _os`) already canonicalised to the `os.path` module
  marker in `emit_exprs`, but the `os.path.*` CALL block in
  `emit_methods._lmc_dotted_receiver` keyed on the bare spelling
  `os`, so `_os.path.basename(arg0)` fell through to a dynamic
  `_mojo_dispatch_getattr(<marker 0>, "basename")` -- measured
  verbatim in the argparse TU's generated C at lines 1970/1973/1974
  (`0 /* os.path module marker */`, then dispatch-getattr on it),
  raising `AttributeError: basename` at run time.
- **Fix** (`mojo/backend_gimple/emit_methods.py`,
  `_lmc_dotted_receiver`): resolve the inner identifier through
  `imported_symbols[alias]['module']` -- the `_canon_mod` pattern
  `_lmc_name_receiver` already uses for `import re as _re` -- and
  gate the whole `os.path.*` block on the canonical name. The bare
  `os` spelling is unchanged (its canonical name is itself).
- **Pin:** `test_os_path_calls_through_import_alias_run`
  (`import os as _os`; basename/dirname/join/splitext[0] calls,
  CPython-differential). Red pre-fix: `AttributeError: basename`
  via `_mojo_dispatch_getattr` in the client binary. Green post-fix.
- **Generated C measured** (argparse TU): all three
  `_os.path.basename` sites in `_prog_name` now emit real helpers
  (`int64_t_basename` at 1970/1973, `mojo_os_path_basename_w` at
  1974); the `"basename"` dispatch string is gone from the function.
- **Factory pin advanced.** `test_argparse_argumentparser_cross_unit_runs`
  no longer fails with `AttributeError: basename`: construction now
  gets past `_prog_name`. First failure is now verbatim
  `AttributeError: 'ArgumentParser' object has no attribute
  'add_argument_group'`, frames `argparse_ArgumentParser___init__`
  <- `mojo_bound_method_call_kw` <- client `main`: a typed
  `self.<method>` call inside `ArgumentParser.__init__` to a method
  defined on the (merge-incomplete) `_ActionsContainer` base. Not
  chased this round (scope was locus (1)). The round-2/3 warnings
  dyld abort again did not manifest in this round's builds.

Verification (memslot gb8 named jobs; cached builds only, no
`--no-cache`): new pin PASS; `test_gimple.py` direct **506 passed,
0 failed**; `tools/suite.py stdlib-syntax` exit 0 (peak 4.4 GB);
dylib driver rc 0, 253 modules, 0 `skip` lines, export table
1350/1351 (sole undefined is the pre-existing
`HelpFormatter._iter_indented_subactions` generator); the driver's
six generic-instance "not emitted" notes are as at the parent
commit. No headers changed, so no census, `rt_sigs` regeneration or
header scan. No gate/bootstrap/native/full-check run (owner's call).

Remaining, in order: (1) the `add_argument_group` inherited
typed-call locus above; (2) the warnings signature-hash determinism
locus (latent, order-dependent -- not reproduced in this round's
builds); (3) factory pin prints `hello`, recording following loci
(`add_argument` dispatch, `parse_args`, Namespace reads) verbatim;
(4) this doc's Done-when (real `summarize_stats.py` output ==
CPython on the fixture, incl. Counter).

## Status (2026-12-14, lane a20n411 round 3 — PARTIAL: inherited-getattr locus (1) fixed + pinned; factory pin advances to the `basename` locus)

Branch `work/a20n411-compile-fail-tools-scripts-sum`, commit
`36937d0cb` on base `20818320a` (which carries `da62971c9`).

- **Root cause measured:** `_merge_struct_inheritance` never grafts
  argparse's hierarchy. `_ActionsContainer(object)` and
  `_AttributeHolder(object)` have base `object`, which has no
  StructDef and is not in the merge's terminal-builtin list, so the
  merge marks itself incomplete and aborts; the incompleteness then
  propagates to `_ArgumentGroup(_ActionsContainer)` and
  `ArgumentParser(_AttributeHolder, _ActionsContainer)` (probe over
  the parsed host argparse: all four structs `merged=False` after
  the merge, `ArgumentParser` keeping only its 33 own methods).
  Field layout still prefixes the bases' fields (`struct_field_types`
  walks bases separately), so only the method graft -- and with it
  the `_mojo_getattr_ArgumentParser` arms -- was missing.
- **Fix** (`mojo/backend_gimple/module_gen.py`,
  `_emit_reflection_dispatch`): after a struct's own method arms,
  walk `_struct_bases` nearest-first and borrow each defining
  struct's arm symbol with the receiver cast to that struct, under
  the own arms' two guards (prototype-only skip, declared-in-TU
  check). Names the subclass already answers -- fields, its own
  method/property/decorated arms, and every name in its own
  `.methods` (a generator method has no arm and must not be
  shadowed by a same-named base method) -- win first; a borrowed
  `@classmethod` still binds the receiver class's tag. A fieldless
  struct kept alive only by inherited arms now joins the tag tables
  (`_getattr_inh_only`). Merged hierarchies are unchanged: their
  grafted `Sub___m` arms seed the seen set.
- **Pin:** `test_inherited_handler_methods_dispatch_through_subclass_getattr`
  (explicit-`(object)` hierarchy, dynamic `_handle_*` getattr inside
  the base plus an erased-receiver getattr, CPython-differential).
  Red pre-fix: `AttributeError: _handle_error` falling through
  `_mojo_getattr_Child`. Green post-fix.
- **Generated C measured** (argparse TU): `_mojo_getattr_ArgumentParser`
  bound arms 33 -> 45; `_get_handler`, `_handle_conflict_error` and
  `_handle_conflict_resolve` now answer with the
  `argparse__ActionsContainer_*` symbols and an
  `(_ActionsContainer *)obj` receiver cast.
- **Factory pin advanced.** `test_argparse_argumentparser_cross_unit_runs`
  no longer fails with `invalid conflict_resolution value: 'error'`.
  First failure is now verbatim `AttributeError: basename`, frames
  `argparse__prog_name` <- `argparse_ArgumentParser___init__` <-
  `mojo_bound_method_call_kw` <- client `main`: `_prog_name` reads
  `_os.path.basename(arg0)` (host argparse line 1970), so the next
  locus is the `os.path` module-object getattr from inside the home
  TU. Not chased this round (scope was locus (1)).

Verification (memslot gb8 named jobs; cached builds only, no
`--no-cache`): new pin PASS; `test_gimple.py` direct **506 passed,
0 failed**; `tools/suite.py stdlib-syntax` exit 0; dylib driver
rc 0, 253 modules, 0 `skip` lines, export table 1350/1351 (sole
undefined is the pre-existing `HelpFormatter._iter_indented_subactions`
generator); header scan 102/0 (no headers changed, so no census or
`rt_sigs` regeneration); probes file p21 ok with the sole
pre-existing p9 failure. The driver's six generic-instance
"not emitted" notes are identical at the parent commit (measured
in a temp worktree, removed). No gate/bootstrap/native/full-check
run (owner's call).

Remaining, in order: (1) the `basename` locus above; (2) the
warnings signature-hash determinism locus (latent, order-dependent --
not reproduced in this round's builds); (3) factory pin prints
`hello`, recording following loci (`add_argument` dispatch,
`parse_args`, Namespace reads) verbatim; (4) this doc's Done-when
(real `summarize_stats.py` output == CPython on the fixture, incl.
Counter).

## Status (2026-12-14, lane a20n407 round 2 — PARTIAL: the a20n399 regression in `test_gimple.py` is fixed; factory pin advances to an inherited-getattr locus)

Branch `work/a20n407-compile-fail-tools-scripts-sum` (base `e8cc867c2`,
on `c23ea6f50`/`d7ff88511`). The parent-measured regression
(`test_gimple.py` 503/1, `flagged_re_compile_is_not_lowered_as_the_bare_pattern`
printing nothing) is root-caused and fixed at its generating locus —
NOT the `_overload_suffix` tiering, the kwargs arm or the registry
defaults (all three candidates measured innocent):

- **Locus:** the a20n399 definer registration constructor takes the
  ADDRESS of every row's method symbol. For a prototype-only method —
  one whose definition-site body was refused in the defining TU and so
  is declared there but never defined (`FastDiv.__rtruediv__`: its
  `mulhi` overload reads a type-parameter-dependent field) — that is an
  eager data reference to an undefined symbol, and every binary linking
  the stdlib dylib aborted at dyld load
  (`symbol not found in flat namespace
  '_std_utils_fast_div_FastDiv___rtruediv__'`, measured in the fresh
  dylib's `nm -u` and in `__mojo_register_method_sigs_std_utils_fast_div`'s
  literal-pool load). The new emitter was the fourth symbol-address
  emitter and the only one missing the `_prototype_only_syms` skip the
  other three already make (class tables, classattr reader, reflection
  getattr arms in `module_gen.py`).
- **Fix:** `_gmp_method_sig_row` declines a row whose csym is in
  `_prototype_only_syms` (declines list in its docstring updated in the
  same edit). Emitted siblings keep their rows (FastDiv still registers
  `__init__`/`__rdiv__`/`__rmod__`/`__divmod__`/`write_to`).
- **Pin:** `test_method_sig_registration_never_names_a_prototype_only_symbol`
  in `test_gimple.py` (over the real `std/utils/fast_div.mojo` unit:
  every registration-named symbol has a definition in the same emitted
  C, and at least one row exists).

Verification (memslot gb8 named jobs; cached builds only, no
`--no-cache`): `test_gimple.py` direct **505 passed, 0 failed** (the
504/0 baseline plus the new pin; `flagged_re_compile...` PASS);
`tools/suite.py stdlib-syntax` exit 0; dylib driver rc 0, 0 `skip`
lines, 253 modules, export table 1350/1351 (sole undefined is the
pre-existing `HelpFormatter._iter_indented_subactions` generator);
header scan 102/0 (no headers changed); probes file 31 passed with the
sole pre-existing p9 failure (documented excluded in the a20n399
entry). No gate/bootstrap/native/full-check run (owner's call).

Factory pin `test_argparse_argumentparser_cross_unit_runs`: the
client binary now LOADS and ArgumentParser construction binds the
correct `conflict_handler='error'` default. The a20n399-recorded
`__py_warnings__deprecated_736984` dyld abort did not manifest in this
round's fresh builds (the rebuilt dylib defines
`__py_warnings__deprecated_ab3516` with no `736984` reference); that
tier-determinism mechanism is untouched by this fix and remains
sequenced below. First failure is now verbatim
`ValueError: invalid conflict_resolution value: 'error'` raised in
`_ActionsContainer._get_handler` — its
`getattr(self, '_handle_conflict_' + self.conflict_handler)` misses:
`_mojo_getattr_ArgumentParser` carries no arms for the inherited
`_get_handler`/`_handle_conflict_error`/`_handle_conflict_resolve`
(those arms exist in `_mojo_getattr__ActionsContainer`), so dynamic-tag
dispatch on an `ArgumentParser` instance falls through. This locus was
masked in round 12 behind the `''` value and is the next step.

Remaining, in order: (1) the inherited-method getattr-arms locus
above; (2) the warnings signature-hash determinism locus (latent,
order-dependent — not reproduced in this round's builds);
(3) factory pin prints `hello`, recording following loci
(`add_argument` dispatch, `parse_args`, Namespace reads) verbatim;
(4) this doc's Done-when (real `summarize_stats.py` output ==
CPython on the fixture, incl. Counter).

## Status (2026-12-14, lane a20n399 — PARTIAL: closing-sequence steps 1–3 landed + pin p21 green; factory pin now blocked at the next locus, a pre-existing warnings signature-hash determinism defect)

Branch `work/a20n399-compile-fail-tools-scripts-sum` (base
`bcae9294a`). Steps 1–3 of the round-12 closing sequence landed:

- **Runtime bound-method signature registry** (`runtime/fire_runtime.{c,h}`):
  `mojo_method_sig_register` (open-addressing table keyed by fn, names
  COPIED at registration — the emitted name arrays are constructor-local,
  a borrowed pointer crashed the first synthetic run in `_dict_lookup`) +
  `mojo_bound_method_call_kw` core (positional, then kw-dict by name via
  `mojo_dict_contains`/`mojo_dict_get_boxed`, then registered default,
  else 0; 1..25 arity switch) + inline `..._kw_0..8` wrappers. Bound arms
  of `mojo_fnptr_call_kw_N` and `mojo_maybe_bound_call_kw_N` rerouted
  through them; unregistered callees call positional-only exactly as
  before. `mojo/middle/rt_sigs.py` regenerated via
  `tools/gen_rt_sigs.py` only; header census via the sanctioned
  `test_runtime_header_scan.py --fix` (fire_runtime.h 1112 -> 1114, total
  1232 -> 1234 in the files it owns); `doc/ABI.md` citations and
  `test_formal_doc_truth.py` CITATION_LINES re-pointed +50 for the
  insertion. `_KNOWN_SIGS` gained the `mojo_bound_method_call_kw_0..8`
  rows (the header scan's arity-family check).
- **Definer registration emission** (`module_gen._gmp_method_sig_row` /
  `_gmp_emit_method_sig_registration`, beside the fnptr-defaults
  constructor): struct methods registered by csym with parameter names in
  C-slot order excluding the receiver and a bare `*`, default words via
  `_gmp_fnptr_default_word` boxing plus the `HelpFormatter` TU-struct tag
  and empty `parents=[]` `mojo_list_new()` spellings. Declines: named
  `*args`/`**kwargs`, >24 params, generator/async definers
  (`_generator_method_api` key + plain row's `_generator_api`/
  `_async_value_api` checks), `@staticmethod`, float-typed defaulted
  params, non-literal defaults — and `__new__` (no plain prototype;
  `test_gimple.py`'s bytes-subclass cases caught this omission, fixed).
  Verified in generated C for real argparse: `_ActionsContainer___init__`
  (4 names, no defaults) and `ArgumentParser___init__` (15 names;
  `mojo_box_none()` x6, `mojo_list_new()`, HelpFormatter tag,
  `"-"`, `"error"`, bool boxes).
- **Kwargs arm** (`emit_methods._lower_bound_method_call_value`): kwargs
  present (non-double return) -> pack via `gen._pack_kwargs_dict` (the
  `_lower_maybe_bound_call` pattern) + `mojo_bound_method_call_kw_N`;
  no-kwargs and double paths byte-identical to before. Hop A needed no
  emit change (already emits the kw helper).
- **Pin p21** (`test_p21_bound_method_kwargs_bind_by_name_through_registry`
  in the lazy-undefined-refs probes): synthetic superinit-value +
  stored-bound-kwargs shapes (shape + single-TU linked run ==
  CPython: `A B defc 7 C2 9 X Y P Q`), real argparse registration rows,
  GREEN.

Verification (memslot gb8 named jobs; driver cached): `tools/suite.py
stdlib-syntax` exit 0; dylib driver (cached) rc 0, 0 `skip` lines, 253
modules, export table 1350/1351 (sole undefined is the pre-existing
`HelpFormatter._iter_indented_subactions` generator); header scan 102/0;
doc truth 463/0; `test_gimple.py` direct **503 passed, 1 failed** (below).
No gate/bootstrap/native/full-check run (owner's call).

Factory pin `test_argparse_argumentparser_cross_unit_runs`: the round-12
verbatim `ValueError: invalid conflict_resolution value: ''` is GONE —
ArgumentParser construction and the superinit hop now bind correctly.
First failure is now at client load:
`dyld: symbol not found in flat namespace '__py_warnings__deprecated_736984'`
(also what `test_gimple.py`'s one failure,
`flagged_re_compile_is_not_lowered_as_the_bare_pattern`, hits via its
fire-built client). **Proven pre-existing, not this change and not a
CAS defect:** on a fresh compile at base `bcae9294a`, `warnings.py`
compiled first-in-process references `__py_warnings__deprecated_736984`
while `_py_warnings` defines `__py_warnings__deprecated_ab3516`;
compiling `_py_warnings` first in the same process makes `warnings`
reference `_ab3516` (both probes were cache misses — fresh codegen
itself diverges by in-process state, the `_overload_suffix` tiering in
`emit_funcs._func_csym_impl`: importer-side signature analysis vs the
definer's own inference). Same key can therefore carry different bytes
from different process states; that is a codegen-determinism locus to
fix there (home-registration/importer signature tiers), not a
`cas.py` wrong-bytes bug — no same-key/wrong-bytes demonstration
against the fingerprint was found, and the cached builds verify.
Recorded per owner directive 2026-12-14: `--no-cache` is never to be
used without proving a cas.py bug — one pre-directive attempt this
round (failed on the instance modules) is noted here; every build
since ran the default cached path.

Remaining, in order: (1) the warnings signature-hash determinism locus
above; (2) factory pin prints `hello`, recording following loci
(`add_argument` dispatch, `parse_args`, Namespace reads) verbatim;
(3) this doc's Done-when (real `summarize_stats.py` output == CPython
on the fixture, incl. Counter) — ArgumentParser construction alone
does not close it. LAND step 7 belongs to its holder's lane
(`bugs/focus/LAND-codegen-stdlib-dylib-typing-literal.md`, not edited here)
and follows the factory pin independent of (3).

## Status (2026-12-14, lane a20n398-land-codegen-stdlib-dylib-typi, round 12 — PLANNING: locus claimed here; two-hop root cause measured; closing sequence recorded)

This stem is now ALSO claimed by lane `a20n398-land-codegen-stdlib-dylib-typi`
(branch `work/a20n398-land-codegen-stdlib-dylib-typi`, 24 h), the lane that
holds the LAND typing-literal docs whose step 7 this construction gates.
No code landed this round; the full closing sequence is recorded in the
LAND doc's round-12 Status (`bugs/focus/LAND-codegen-stdlib-dylib-typing-literal.md`)
and is summarized here so this doc stands alone.

Fresh measurement (memslot gb8, linked binary, existing pin
`test_argparse_argumentparser_cross_unit_runs`): first failure verbatim is
`Unhandled exception: ValueError: invalid conflict_resolution value: ''`,
frames `argparse__ActionsContainer__get_handler` <-
`argparse__ActionsContainer___init__` <- `mojo_bound_method_call_0` <-
`argparse_ArgumentParser___init__` <- `mojo_bound_method_call_0` <-
`mojo_maybe_bound_call_kw_0` (client) <- `_gimple_main`.

Root cause, refined beyond this doc's earlier "cross-unit bound-call
kwargs marshaling" note — there are TWO hops, and fixing only the
cross-unit one still fails at the second:

1. Cross-unit (client -> `ArgumentParser.__init__`): the marker-module
   construction arm in `emit_methods` binds `__init__` via the dispatcher
   and emits `mojo_maybe_bound_call_kw_0(bound, kw_dict)` with zero
   positional args. The bound arm in `runtime/fire_runtime.h` drops the
   dict and calls `fn(self)`; the callee takes self + 15 params, so every
   parameter is register garbage. Round 11's fnptr-defaults registry does
   not apply (plain functions only, ≤8 params, no parameter names, bound
   arms deliberately unpadded).
2. Same-TU (`ArgumentParser.__init__` -> `superinit(...)` ->
   `_ActionsContainer.__init__`): `_lower_super_value` binds the base
   method correctly, but `_lower_bound_method_call_value` in
   `emit_methods` lowers only `node.args` — generated C is
   `mojo_bound_method_call_0(superinit)` with all four keyword values
   unevaluated. `_ActionsContainer.__init__` (self + 4 required params,
   no defaults) therefore stores garbage in `conflict_handler`, and its
   own `_get_handler()` raises the `''` above.

Closing sequence (in order, each measured): (1) runtime bound-method
signature registry in `runtime/fire_runtime.{c,h}` — table keyed by fn
(names/defaults/has-default up to 24 params excl. receiver),
`mojo_bound_method_call_kw` core (positional, then kw-dict by name, then
registered default), bound arms of `mojo_fnptr_call_kw_N` /
`mojo_maybe_bound_call_kw_N` rerouted through it with unregistered-fn
fallback unchanged; `rt_sigs` regenerated via `tools/gen_rt_sigs.py`,
header census via the sanctioned `--fix`. (2) Definer registration
emission in `module_gen.py` beside the fnptr-defaults constructor:
struct methods registered by csym with the `_gmp_fnptr_default_word`
spellings/boxing, plus TU-struct class tags (`formatter_class=
HelpFormatter`) and empty list/dict literals (`parents=[]`); declines
for variadic/generator/async/>24/float-typed/non-literal defaults.
(3) `emit_methods._lower_bound_method_call_value`: kwargs present ->
pack dict + emit `mojo_bound_method_call_kw_N`; no-kwargs path
byte-identical. Hop 1 needs no emit change (already emits the kw
helper). (4) Pin p21 (synthetic superinit-value + stored-bound-kw
shapes run vs CPython; real argparse registration rows), then the
existing factory pin must print `hello`; record following loci
(`add_argument` dispatch, `parse_args`, Namespace reads) verbatim.
(5) Verification: stdlib-syntax exit 0 / 0 unexpected, dylib rebuild
0 skips, `test_gimple.py` 504/0, header scan 102/0, doc truth 463/0,
probes p10–p21 excl. pre-existing p9. (6) This doc is deleted ONLY
when its own Done-when lands (real `summarize_stats.py` output ==
CPython on the fixture, Status steps 4–5 below incl. Counter);
ArgumentParser construction alone does not close it. The LAND docs'
step 7 follows the factory pin going green, independent of that.

## Status (2026-12-13, resume round a20n91 — PARTIAL: dylib loads, argparse compiled in; t6 dies on cross-unit `__init__` kwargs defaults)

Branch `work/a20n91-compile-fail-tools-scripts-sum`: doc moved back from
`bugs/xhard/` in `c6e2f1fa6`; code in `fbd90085e`.

Fresh state (supersedes the ADDENDUM below): a fresh memslot dylib build
(252 modules, exit 0) now contains argparse (75 `ArgumentParser` symbols;
the TU's only hard gcc errors were the undeclared
`_mojo_cb_…__expand_help_colorize` trampolines — see closures item below;
the int-conversion family is demoted by the `.py` job flags as round 7
measured). `_typing_Literal` is gone. Undefined-diff vs the round-6
dylib: 12 new symbols, all lazy-call dep-init/funcptr family
(`_dataclasses_init`, `_typing_init`, `_gettext_init`,
`__py_warnings_init`, `_difflib_get_close_matches_*`,
`_shutil_get_terminal_size_*`, bare `__get_handler` poly refs,
`__py_warnings_warn/_deprecated` hashed variants) — hello-world LINKED
against the dylib now LOADS and prints, so none is an eager data reloc.
Export table: 2453/2455, undefined `HelpFormatter._iter_indented_subactions`
(a generator method — library-mode generator refusal, recorded residual)
and `py_tokenize`.

Landed this round (each measured at its locus):

- **`__dataclass_fields__` registration** (the `_typing_Literal`
  successor defect in `bugs/focus/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md`):
  per-dataclass builder `_mojo_dataclass_fields_<S>` (cached dict,
  name→name-string values per the existing `dataclasses.fields()`
  fake-Field precedent), seeded into the minted slot by `_init_<S>`,
  answered in `_mojo_getattr_<S>` for erased receivers, inlined in the
  classattr reader for class/`cls` reads, and the known-class read
  (`Arg.__dataclass_fields__`, previously compile-time stub 0) routed to
  `mojo_class_getattr`. Field keys are the CPython dataclass fields
  (decorated bases recursively + own annotated declarations by merged
  position; verified `_name_to_value` does NOT leak in). Single-TU probe
  (typed/erased/cls reads + `no_colors()` construction) matches CPython
  exactly. Residuals: dict values are name strings (`.name` on a value
  misses); undecorated subclass of a dataclass gets no own arm
  (inherited dict only via `_class_lookup` bases walk);
  `is` identity between class-read (fresh dict) and instance-seeded
  (singleton) differs.
- **Class-value construction** (`cls(**state)`, `type(self)(…)`):
  dc-construct-by-tag registry (runtime) + per-dataclass builders
  registered by the home TU; `mojo_dyn_call` and every
  `mojo_fnptr_call_N`/`mojo_fnptr_call_kw_N` inline consult it for
  tag-range words before calling the word as a function pointer
  (previously: signal at the tag address). Unknown kwargs are ignored
  (CPython raises TypeError) — recorded residual.
- **Classmethod binding through an instance**: typed call, bound-value
  and reflection bound arms now prepend/bind the class TAG instead of
  the instance pointer for real `@classmethod`s (`_colorize`'s
  `default_theme.no_colors()` received the instance as `cls` and called
  it as a function — SIGBUS at load).
- **`sys.modules` / `sys.warnoptions`** runtime singletons + module-arm
  interceptions (the `_warnings` toplevel blockers), plus weak runtime
  definitions for the three dangling `_py_warnings_*` entry points
  warnings.py calls directly (`_set_module`, `_processoptions`,
  `_setup_defaults` — `_py_warnings` is a C module with no source TU).
  After these, `_colorize` AND `_warnings` toplevels complete at load.
- **argparse reflection inclusion**: the library-unit alloc widening now
  also seeds `_struct_allocs_needed` BEFORE the reflection forward-decls
  pass computes its cache, so never-constructed-in-TU structs
  (ArgumentParser) get `_mojo_getattr_<S>` + dispatch cases (method arms
  record in the prototype walk regardless).
- **`re.sub` callback scan**: `_find_re_sub_callbacks` now walks every
  AST node (`_walk_ast`) instead of statement-value calls only, so the
  nested `self._apply_text_markup(_re.sub(fmt, colorize, …))` shape
  (argparse.py:760, all 5 formatter classes) sets the flag and the
  prelude declares the `_mojo_cb_` static handles.
- **super()**: call arm accepts explicit `super(Type, self)` /
  `super(Type)` (argparse.py:1559 shape); value-position
  `super(ArgumentParser, self).__init__` binds the resolved base method
  (`_lower_super_value`) with the derived-presence fixup applied at bind
  time (the `_lmc_super_call` fixup's twin; timing deviation recorded
  there). Without the fixup, derived reads of base-assigned fields
  (`conflict_handler`) raised AttributeError.

Current blocker (exact next step): t6 (`argparse.ArgumentParser(
description="x")` via the marker arm) now ALLOCATES, enters
`ArgumentParser.__init__`, runs `superinit(...)` into
`_ActionsContainer.__init__`, and dies in `ArgumentParser._get_handler`:
`ValueError: invalid conflict_resolution value: ''` — the
`conflict_handler='error'` default arrives as `''` through the
cross-unit bound-call kwargs marshaling (`mojo_maybe_bound_call_kw_0` →
dispatcher-selected `__init__` overload). Next: trace the generated
call + the callee's default padding for the cross-unit overload
(bound-call kwargs binding vs overload-signature defaults), fix at
that locus, then `add_argument`/`parse_args`/Namespace reads, then the
real-file gates (staged tree `.tmp/Tools/scripts/` +
`.tmp/Include/` + `.tmp/Python/` + `.tmp/stats1/` from rounds 1–6;
CPython reference runs the original `Tools/scripts/summarize_stats.py`).

Also recorded, not fixed: dataclass `__post_init__` is NEVER called by
the generated constructor (verified in generated C; `_colorize`'s
`_name_to_value` therefore unset — load does not need it today);
`field(default_factory=…)` dataclass construction crashes in
single-TU mode identically on the pre-round tree (verified baseline);
dynamic-template positional `%` formatting (`fmt % arg` with
non-literal LHS) lowers to `mojo_str_cat` — only literal templates and
dict RHS have real lowerings (the round-7 gettext pin exposes exactly
this; plain literal `%` works).

Tests: `test_stdlib_dylib_lazy_undefined_refs_probes.py` **14 passed**
(p10 extended with builder/seeding/reader/construct assertions).
Factory suite: **23 passed, 10 failed** — counter/os.name/missing-attr
pins now pass against the loadable dylib; the 4 `_run_program` failures
(nested-factory padding, keysview, augassign, trim) fail IDENTICALLY on
a pristine `c6e2f1fa6` worktree (pre-existing, not this round);
`test_argparse_argumentparser_cross_unit_runs` fails at the
conflict_handler locus above; `test_gettext_percent_format_identity_runs`
fails on the dynamic-`%` gap above. `tools/suite.py stdlib` exit 0
(stdlib-syntax passed, peak 4.4 GB under `MEMLIMIT_GB=8`; stdlib-dylib
DISABLED by `bugs/gate-stdlib-dylib.md` as before). No gate/bootstrap/
native run (owner's call). Counter `values()/total()/most_common()`
(PARKED step 5) untouched this round.

## Status (2026-12-13 — PARKED by owner directive; cold-resume state)

Claim `a20-compile-fail-tools-scripts-summari` (NOT released) on branch
`work/a20-compile-fail-tools-scripts-summari`, worktree
`work/a20-compile-fail-tools-scripts-summari`.
This doc was moved to `bugs/xhard/` by the park commit (its own commit,
after checkpoint `ffedede62`); on resume it may need moving back before
any deletion/ratchet work. Nothing else was touched for the park (no
README/index/citation/registry edits).

Commits per round (tip first):

- `ffedede62` round 7 CHECKPOINT (parked, unverified end-to-end):
  argparse-into-monolithic-dylib source/test changes below.
- `511416538` round 6: alloc-by-tag registry + home registration
  emission; Counter tagged construction; `os.name`; `Path.parents`;
  entry `__file__` via argv0. Real file then passed module init, died at
  `argparse.ArgumentParser(...)`.
- `3bf1b6208` round 5: trim slot typing landed (round 4); Counter
  allocation locus root-caused (doc only).
- `5fecb0416` round 4: histogram trim slot typing (`_elem_tuple_slots`).
- `02e7f8519` round 3: pre_succ unit g++ gates.
- `89ebeb55e` round 2: attribute-stored escaping generators lowered;
  both repro shapes run CPython-identical.
- `312b10a23` round 1: histogram-factory blocker closed (helper
  param/return ctypes widening, None/True/False defaults, trampoline
  casts, literal-default coro lifting).

What rounds 1-6 landed (detail in the Status sections below): the real
file text-compiles whole, g++ clean, links clean; module init passes
(`os.name`, `Path.parents`, `SOURCE_DIR`); trim reads the right slot;
Counter construction is tagged and `len()` dispatches home.

What round 7 changed in source (`ffedede62`, measured item-by-item):

- **Root cause, measured:** argparse was *excluded from the module
  list* — `build_stdlib_dylib.stdlib_modules()` walked only `.mojo`
  under `STDLIB_PATH/std` (249). nm on the round-6 rebuild showed zero
  argparse symbols (only `*_argparse_env` bench names).
  `CPYTHON_DYLIB_MODULES = ('argparse', '_colorize', 'warnings')` in
  `build_stdlib_dylib.py` appends host-CPython `Lib/<name>.py` files
  (anchors: `imports.cpython_lib_root` over HERE/STDLIB_PATH/CWD, then
  `sysconfig` stdlib — the gate's python3.15 Lib today).
- **Standalone-compile blockers fixed at their loci:**
  - gettext `_()` typed `int64_t` made every `_(...) % args` a hard gcc
    error (`invalid operands to binary %`): identity lowering for the
    gettext family in `emit_calls.py` (bare) / `emit_methods.py`
    (qualified), `'gettext'` in `_COMPILE_TIME_CALL_MODULES`
    (`mojo/middle/types.py`), origin recorded in the new
    `GimpleGen._gettext_alias_fns` at both unresolved-import sites
    (`mojo/middle/module_shared.py` `_register_sym` bail,
    `module_gen.py` Phase-0 fallback; shared into temp_gens in
    `emit_resolve.py`). Snippet-verified: 0 `gettext_gettext` extern
    refs; a `_locally_binds_name` gate bug (True for the import itself)
    was found and removed.
  - 3.15's `@property def _decolor(self)` returning a callable, called
    as `self._decolor(x)`: direct getter dispatch = 63 arity errors.
    `_lower_method_call` now reads the property then calls the value
    (`mojo_maybe_bound_call_N`), ≥1-arg calls only. Snippet-verified.
  - Alias-blind `re` arms: `_re.compile`/`_re.sub` missed
    `module_name == 're'` and became undefined externs
    (`_re_compile_2dbb98`, `_re_sub`). `_canon_mod` resolution in
    emit_methods + matching `is_re_sub_callback` alias fix in
    `mojo/middle/closures.py` (the latter was rebuild #3's
    `_mojo_cb_...__expand_help_colorize undeclared` skip).
  - 23 int-conversion sites (inference-default int64 vs pointer, bits
    preserved): `-Wno-error=int-conversion
    -Wno-error=incompatible-pointer-types` scoped to `.py` compiles in
    `_compile_module_job` only (`.mojo` flags/CAS keys untouched).
    Measured: `-std=gnu17` does NOT demote under `-fgimple`; the
    `-Wno-error=` pair does (39 errors → only the gettext family).
  - Allocator widening (`module_gen.py` ~28821): library units
    (`not emit_entry_points`) emit `_alloc_` + alloc-by-tag registration
    for EVERY struct they define. `ArgumentParser` is never constructed
    inside argparse's own TU (class-value construction), so it
    registered nothing (`__mojo_reg_alloc_ArgumentParser` absent in
    rebuild #2 nm; siblings `ArgumentError`/`_ArgumentGroup` present).
  - Weak dep-init prelude (`emit_funcs.py`): sibling-resolved dep
    inits (`_gettext_init`, undefined in this link) are now
    `__attribute__((weak))` + guarded, instead of a load-time dyld abort.
  - Client guard (`emit_resolve._is_cpython_dylib_member_path`):
    `_inline_bare_import_struct` skips Lib-member modules (no TU
    double-definition vs the dylib); FromImport spelling deliberately
    untouched (status quo inline attempt).
- **Members measured:** `_colorize` and `warnings` standalone TUs
  gcc-clean (rc=0, 0 errors). `difflib` was tried and REMOVED:
  generator refusal in library mode (`GENFAIL`, 9 generator functions).
- **New pins (unrun at park):**
  `test_argparse_argumentparser_cross_unit_runs`,
  `test_gettext_percent_format_identity_runs` in
  `test_regress_codegen_generator_closure_factory.py`.

Measured evidence at park (nothing below was re-verified after
`ffedede62`):

- Rebuild #2 (250 modules, argparse only): built, argparse SKIPPED on
  the 63 `_decolor` arity errors; on-disk dylib then load-BROKEN
  (prog3: `dyld: symbol not found '__colorize_decolor_d719e0'` —
  data-referenced externs bind eagerly). Undefined-diff vs round-6
  dylib (`.tmp/libmojostdlib.round6.bak`): exactly 13 new symbols —
  `__colorize_{can_colorize,decolor,get_theme}`,
  `__py_warnings{_warn,_deprecated}`, `_difflib_get_close_matches`,
  `_shutil_get_terminal_size`, `_gettext_init`, `_re_compile_2dbb98`,
  `_re_sub`, bare `__{ActionsContainer,ArgumentGroup,ArgumentParser}__get_handler`.
- Rebuild #3 (widening + re-alias, pre-closures-fix): argparse SKIPPED
  on `_mojo_cb_...__expand_help_colorize undeclared` (5 sites, all
  line 760 `_re.sub(fmt_spec, colorize, ...)`); 249 `.mojo` modules
  built with widened allocators. THIS is the dylib currently on disk
  (`build/libmojostdlib.arm64.dylib`, 2026-12-13 10:15, gitignored).
- Rebuild #4 (members + weak dep-init + closures fix): relaunched
  after a daemon kill during its first queue wait; at park moment it
  was STILL QUEUED in memslot (pid 97837+, `dylib_rebuild7e.txt` =
  waiting line only). NOT completed, NOT verified.
- Tests: factory suite last full run round 6 = 31 passed (this round's
  2 new pins unrun). Neighbours 8/8 round 6. `tools/suite.py stdlib`
  round 6: stdlib-syntax PASSED (retry after one RESOURCE cap);
  stdlib-dylib DISABLED by `bugs/gate-stdlib-dylib.md` (do not touch
  that registration; this lane only makes content present). Round 7
  ran NO suite verification (parked mid-rebuild).

Exact remaining steps on resume, in order:

1. **Finish rebuild #4** (check `dylib_rebuild7e.txt`;
   if dead, relaunch: `python3 tools/memslot.py --gb 24 --minutes 230
   --label a20-compile-fail-tools-scripts-summari -- python3
   build_stdlib_dylib.py -j 4`). Expect 252 modules, 0 skips. nm:
   `__mojo_reg_alloc_ArgumentParser` + `_alloc_ArgumentParser` present;
   undefined-diff vs `.tmp/libmojostdlib.round6.bak` — expected
   residuals are lazy-call-only (`_difflib_get_close_matches_*`,
   `_shutil_get_terminal_size_*`, bare `__get_handler` poly refs);
   any DATA-referenced undefined = load abort, fix by adding its TU
   or weakening at its emission site.
2. **Load test:** `.tmp/cx/prog3` must LOAD (its known cross-unit
   subscript segfault after printing `2` is the separate round-6
   blocker, acceptable to still see).
3. **Minimal argparse run:** build `.tmp/cx/t6.py` (`fire.py build`)
   and run vs CPython (`hello`); then the 2 new factory pins.
   Watch: Construction (`get_handler` poly dispatch at __init__),
   `add_argument` kwargs binding, Namespace attribute reads.
4. **Real file gate-by-gate** (`.tmp/summarize_stats.py` build; staged
   tree `.tmp/Tools/scripts/` + `.tmp/Include/cpython/pystats.h` +
   `.tmp/Python/specialize.c`; fixture `.tmp/stats1/a.txt`; CPython
   reference MUST run the original path
   `Tools/scripts/summarize_stats.py`).
   Expected next sites after construction: `add_argument(type=str,
   nargs="*"/"?", default=[DEFAULT_DIR])`, `parse_args()` on sys.argv,
   `args.inputs`/`args.json_output` reads, then Counter usage in
   Stats/output paths.
5. **Counter.values()/total()/most_common()** (bounded secondary):
   crashes inside home `Counter.values()` on the stubbed
   `_DictEntryIter` instantiation; native in-TU Counter also wrong
   there. Locus is generic-STRUCT instantiation:
   `build_stdlib_dylib._generic_instance_requests` covers only generic
   free functions. Different mechanism from argparse selection —
   fix only if a cheap shared locus appears, else record precisely.
   Cross-unit subscript (`c["x"]` segfault in
   `mojo_dict_subscript_boxed`) and isinstance are separate known
   round-6 blockers.
6. **Verification:** factory suite (33 pins), neighbour 8 suite jobs,
   `python3 tools/suite.py stdlib` (syntax exit 0; dylib DISABLED
   noted honestly). Full close bar unchanged: real-file output ==
   CPython on the fixture → delete THIS doc (from `bugs/xhard/`) +
   `python3 tools/dangling_doc_refs.py --ratchet` clean in same commit.

Unverified caveats at park: rebuild #4 state (queued, pid may be
dead); on-disk dylib is rebuild #3's (argparse absent); gettext /
property / re-alias arms snippet-verified only, never run inside a
real argparse TU against a completed build; 3.15-vs-3.14.6 argparse
semantics assumed equivalent for the used shapes (sysconfig anchor
selects the running interpreter's Lib — 3.15 here — not the 3.14.6
checkout); `__get_handler` poly undefineds and `_shutil_*` untested
at runtime; no round-7 test-suite run of any kind.

## Status (2026-12-12, sixth round — PARTIAL: alloc-by-tag + os.name landed; run dies at argparse, a dylib-content gap)

Landed this round:

- Runtime alloc-by-tag registry (`mojo_register_struct_alloc` /
  `mojo_struct_alloc_by_tag`) and home-TU registration emission for every
  emitted struct allocator (`module_gen._gmp_emit_struct_accessors`,
  constructor per struct). Importing-TU allocation in
  `_lower_imported_struct_ctor` and the `collections.Counter` arm
  (`_lower_counter_ctor`): allocate the tagged home struct, store the
  dict argument at the measured `_data` word offset (2, from the dylib
  `Counter___len__` disassembly `ldr x0,[x0,#0x10]`), or dyn-dispatch
  `__init__` for other shapes; unregistered tags keep the old stub
  answer exactly. Verified with a rebuilt dylib (`build_stdlib_dylib.py`,
  249 modules): `Counter` construction is now tagged, `len(c)` dispatches
  to the home `__len__` and reads the stored `_data` (2 and 0 -- pinned in
  `test_counter_tagged_construction_and_len_cross_unit_runs`).
  `total()`/`most_common()` reach the home implementations but crash
  inside the dylib's own `Counter.values()` (`_DictEntryIter`
  instantiation stubbed in the dylib build; a native in-TU Counter
  program also answers wrong there) -- a pre-existing dylib-build
  defect, not dispatch.
- `os.name`: entry added to `_BUILTIN_MODULE_CONSTANTS` (the table every
  cross-unit module-constant read already composes through), and
  `Path.parents` on the char* path representation (`mojo_path_parents`
  runtime helper + the `.parents` member arm): module init now passes
  both (`print(os.name)` and the parents repros match CPython; pinned).
  Entry-module `__file__` now reads `mojo_argv0()` (argv[0] as invoked)
  instead of the `"<bootstrap>"` sentinel -- imported modules keep the
  sentinel the self-hosted compiler detects compiled mode by.
- Marker-arm module-class construction (`argparse.ArgumentParser(...)`
  shape): tagged alloc-by-tag attempt with dyn `__init__` (kwarg twins),
  falling through to the existing module-not-compiled raise only when no
  home allocation is registered. `gen._lower_imported_struct_ctor`'s
  gate also routes `Counter` through the dict-store path.

Real file stages now: refusal **none** -> g++ **clean** -> link **clean**
-> run: passes module init (os.name, Path.parents, SOURCE_DIR), dies in
`main()` at `argparse.ArgumentParser(...)` -- "module 'argparse' is not
compiled into this binary": argparse is not in the rebuilt dylib at all
(no symbols, no registration), so no allocation path can reach it. That
is the gate-stdlib-dylib content gap (its step is DISABLED by its own
doc), not a summarize_stats-shaped defect. Next step there: get
argparse (and the `_DictEntryIter` instantiation Counter.values needs)
actually compiled into the dylib, after which this file's construction
and method calls dispatch through the paths landed here.

Tests: factory suite **31 passed** (Counter len pin instead of
total/most_common, os.name pin, missing-attr AttributeError guard pin).
Neighbours 8/8 suite jobs pass. `tools/suite.py stdlib`: stdlib-syntax
PASSED (wrapped attempt RESOURCE-capped at the job's own ceiling under
load, passed on retry); stdlib-dylib DISABLED by its doc as before.
The dylib in `build/` was rebuilt locally to verify (gitignored, not
committed); the registration emission must land with a gate dylib
rebuild to take effect there.

## Status (2026-12-12, fifth round — PARTIAL: allocation locus root-caused; fix needs dylib-visible alloc registration)

Trim typing (round-4 item 1) is fixed and pinned. Item 2 (cross-unit
dispatch) is root-caused to the allocation side, measured this round:

- `Counter({...})` in an importing TU lowers to a bare dict literal
  (`mojo_dict_new` + sets, measured in the generated C): the ctor gate
  at `emit_calls.py` (`func_return_types.get(fname) == f'{fname} *'`)
  routes to `_lower_imported_struct_ctor`, a stub that answers its first
  argument unchanged -- the dict. No `_alloc_Counter`, no `__init__`
  call, no type tag, no `_data` wrapper struct. The home TU's
  `_alloc_Counter`/`__init_Counter` are TU-local symbols in the dylib
  (`t`, not exported; only the hashed `__init__` overloads are `T`), and
  the importing TU has no layout for Counter in `struct_field_types`
  (dylib modules are opaque there), so it cannot synthesize the
  allocation either. That is why the receiver arrives at every
  dispatcher as a plain `MojoDict` (tag reads 0) and `total` misses in
  the ordinary path too (verified: `c.total()` in a plain program).
- Exact next step: (a) runtime alloc-by-tag registry
  (`mojo_register_struct_alloc(tag, fn)` + `mojo_struct_alloc_by_tag`)
  in `runtime/fire_runtime.{c,h}`; (b) home-TU emission registering
  `_alloc_<S>` for `_dict_subclass_structs` (module_gen struct emission)
  so the dylib exports the registration; (c) `_lower_imported_struct_ctor`
  allocates via the registry when the class is a registered
  dict-subclass, stores the dict argument at offset 8 (`_data`, the
  synthesized first field after the type-id header), and calls the home
  `__init__` extern selected through `_struct_method_signatures`.
  Needs a dylib rebuild (stdlib-dylib is DISABLED by its own doc --
  coordinate there). `os.name` is the sibling gap: module-variable
  reads have no cross-unit path at all (no module-global lookup in the
  runtime); do not widen miss semantics to chase it.

Tests: factory suite 28 passed (trim pin added). Neighbours 8/8.
stdlib-syntax PASSED (one load RESOURCE cap, passed on retry);
stdlib-dylib DISABLED as before.

## Status (2026-12-12, fourth round — PARTIAL: trim typing fixed; runtime blocked by the cross-unit dispatch gap)

Landed this round:

- Histogram trim typing (the round-1 finding, now fixed at its locus):
  a list of tuples built by appends records its elements' per-slot types
  (`_elem_tuple_slots`, agree-or-drop on disagreement, in the append and
  refine arms), subscript reads propagate them onto the element temp
  (`_tuple_slot_types`), and the scalar-word subscript then routes
  through `_ls_list`'s per-slot arm. `rows[start][1] == 0` now reads slot
  1 through the int accessor; the plain trim repro prints
  `[('<= 2', 3, 3)]` matching CPython (new pin
  `test_list_of_tuples_inner_slot_typed_by_slot_not_joined`).

Root-caused but NOT fixed (pre-existing, ordinary-path verified):

- Cross-unit attribute dispatch. Measured with a runtime probe in
  `mojo_getattr_any`: 515 dispatchers register, the lookup for
  `Counter.total` reaches the loop with the receiver word pointing at a
  plain `MojoDict` (used=2, cap=8 -- Counter instances constructed from
  another TU materialize as dicts with no type tag), so no tag-based
  dispatcher can identify it and every lookup misses. The in-unit
  `_mojo_dispatch_getattr` miss path likewise never consults other
  units, which is why `print(os.name)` raises `AttributeError: name` in
  any compiled program (module-variable reads have no cross-unit path
  at all). A depth-guarded fallback from the in-unit miss path to
  `mojo_getattr_any` was implemented, measured (both repros still miss:
  os has no dispatcher arm for module variables, Counter has no tag to
  match), and reverted as no-benefit risk. Next step: make imported
  dict-subclass construction allocate the tagged subclass struct
  (`__alloc_Counter` + `__init__` through the imported-class registry
  instead of the dict-base allocation), and/or give the runtime a
  cross-unit module-global read; then `Counter.total/most_common` and
  `os.name` resolve through the existing dispatchers.
- The compiled binary currently dies at module init on that same
  `os.name` read (`if os.name == "nt"` at summarize_stats top level),
  before any section runs -- so CPython-identical end-to-end output
  waits on the item above, not on anything generator-shaped.

Tests: factory suite **28 passed** (trim pin added). Neighbour suite
jobs pass (8/8 incl. `nested-async-generic`). `tools/suite.py stdlib`:
stdlib-syntax PASSED (one wrapped attempt RESOURCE-capped at the job's
own 4 GB ceiling under fleet load; passed on retry); stdlib-dylib
DISABLED by its own doc, as before.

## Status (2026-12-12, third round — PARTIAL: real file builds and links; runtime blocked by two pre-existing cross-unit gaps)

Measured: `python3 fire.py build .tmp/summarize_stats.py` now exits 0 --
text compile, g++ and link all clean, no refusals. The three round-2 g++
sites are fixed:

- KeysView range-for: dict-view annotations (`KeysView`/`ValuesView`/
  `ItemsView`, bare or qualified) resolve to `MojoList *` in
  `mojo/middle/infra_infer.py` (views materialize as lists here), struct
  method calls returning containers now type through
  `_infer_simple_expr_ctype` (`mojo/middle/exprtypes.py`), and a method
  call returning `MojoList *` as a `for` iterable takes the cached-local
  indexed loop in `_cpp_for_stmt` instead of a range-for over a pointer.
- `lambda *_:` Table arg: the padder heap-wraps the lambda's
  `std::function` behind a `mojo_vararg_fn_new` trampoline (the word a
  C-unit caller dispatches), and enum-member defaults pad through the
  coroutine body's own enum-read lowering instead of the C-unit
  unavailable-callable stub temp (`_t2` undeclared). Tuple-target
  comprehensions over list-returning calls unpack per slot
  (`_cpp_for_stmt` list-call arm + comprehension slot renaming), and
  `&=` on a set/list local lowers to `mojo_set_intersection` (+
  `mojo_set_to_list` back-conversion for list locals). Word locals bound
  from struct-method calls on untyped/struct receivers are recorded as
  object-word locals, so their later method calls dispatch dynamically
  instead of stubbing to 0.

What still blocks CPython-identical RUNNING (both verified pre-existing
on the ordinary C-unit path, independent of generators):

1. Cross-unit attribute dispatch: `collections.Counter` methods
   (`total`/`most_common`) raise `AttributeError` at run time even in a
   plain non-generator program (`c.total()` on a word receiver). The
   dylib's `_mojo_getattr_Counter` has the arms, 515 dispatchers register,
   yet `mojo_getattr_any` misses with the receiver's tag reading 0 (its
   first word is neither a type tag nor a box -- Counter's runtime
   representation across units is not the tagged struct the dispatcher
   expects). The in-unit `_mojo_dispatch_getattr` miss path also never
   consults other units, so `os.name` fails the same way in any compiled
   program (`print(os.name)` repro). A depth-guarded fallback to
   `mojo_getattr_any` was tried and reverted: it changed no measured
   outcome (both still miss) while widening miss semantics for every
   program. Next step: identify Counter's cross-unit representation
   (dict-erased subclass?) and teach the lookup/dispatcher to recognize
   it, or provide the module-global cross-unit read `os.name` needs.
2. The round-1 histogram trim bug (`rows[start][1] == 0` typed as a
   string read over `list[tuple]`), still present, still ordinary-path.

Tests: `test_regress_codegen_generator_closure_factory.py` **27 passed**
(new round-3 pins: `test_keysview_method_range_for_in_generator_runs`,
`test_lambda_starargs_table_arg_and_enum_default_runs` (via `fire.py`
link-mode build), `test_augassign_intersection_on_word_receiver_runs` --
all build-and-run against CPython). Neighbour suite jobs pass
(`coro-nested-capture`, `nested-async-generic`,
`reg-nested-generator-for-in-coroutine`, `imported-generator-alias-binding`,
`closure-return-extern`, `imported-default-padding`,
`closure-symbol-identity`); the yield-from negative case and the
str/bool-capture escape cases fail identically on the round-1 commit
(verified on clean worktrees). `tools/suite.py stdlib`: stdlib-syntax
PASSED (one RESOURCE-capped attempt under fleet load, passed on retry);
stdlib-dylib DISABLED by its own doc, as before.

## Status (2026-12-12, second round — PARTIAL: both part_iter shapes compile and run; real file now fails only in the pre_succ unit's C++)

Measured with `MOJO_DEBUG=1 python3 fire.py build .tmp/summarize_stats.py`:
the module now **text-compiles whole** (no refusal), reaches g++, and
g++ rejects exactly three sites, all in `iter_pre_succ_pairs_tables`' unit
(gen.cpp lines 362/372 in the measured build):

1. `for opcode in opcode_stats.get_opcode_names():` lowers to a range-for
   over an `int64_t` -- `get_opcode_names -> KeysView[str]` resolves to the
   word in the C unit, so the extern says `int64_t`. Next step: resolve
   dict-view annotations (`KeysView`/`ItemsView`/`ValuesView`) to their
   materialized container type in `_resolve_type` (`mojo/middle/types.py`)
   and check the view iteration lowering against CPython.
2. `Table(cols, lambda *_: pred_rows)` in that unit: the lambda is emitted
   as `((std::function<int64_t(MojoList *)>)(lambda))` and the ctor-arg
   padder casts it to the `int64_t` slot -- an invalid C++ cast; and the
   `JoinMode.CHANGE` enum temps (`_t2`/`_t4`) are referenced inside the
   nested ctor lambdas without a declaration in scope. Next step: word
   lambdas (`*args`) passed into word slots must heap-wrap the
   `std::function` (the factory `_clo` pattern in
   `_try_compile_closure_factory`) instead of casting it, and enum-member
   temps must be hoisted to the coroutine frame scope.
   Even past g++, that unit is semantically stubbed today
   (`Counter.total()`/`most_common()` on opaque locals answer 0/empty),
   so CPython-matching output for the pre/succ section needs the
   `collections.Counter` return typing (`get_predecessors -> Counter[str]`
   also resolves to `int64_t`) -- same `_resolve_type` neighbourhood as (1).

`iter_optimization_tables` (mixed gate + its own unit) and `iter_parts`
(capture) are clean: no refusal, no g++ error in their units.

What landed this round (the shared root: generator values stored in
instance attributes), each gate measured with a minimal repro first:

- Escaping lowering (`mojo/middle/coro.py`): inner generators are now
  collected at any block depth in the owner's own scope
  (`_collect_scoped_inner_gens`; trampoline replaces the def in its
  containing statement list; the rebound check walks every level of the
  def's path), and a capture-free generator that ESCAPES as a value now
  moves too (trampoline for all escaping candidates). This is what closed
  `iter_parts` in the real file.
- Consumer scan (`_struct_tagged_consumers_ok`): moved-name references
  inside the trampoline are plumbing; bare value references (moved or
  nested) that flow constructor-arg -> `__init__` param -> `self.<attr>`
  are accepted when every read of that attribute is a `for`-loop member
  call. A `list()` consumer of the same stored generator still refuses
  (new test).
- Closure values (`emit_exprs._closure_value`): a variadic nested def
  takes the `MojoVarargFn` wrap with or without an env (`has_env` 0/1);
  a capture-free trampoline previously answered as a bare funcptr whose
  (list, dict) signature positional calls cannot fill.
- Runtime signatures (`cpp_async._cpp_generator_sig_lines`): struct-pointer
  yields register vkind 0, so `mojo_gen_call_with` finds a signature for
  struct-yielding moved generators (previously TypeError at run time).
- Member calls on word receivers (`emit_methods._lower_method_call`): a
  plain int-word receiver now takes the runtime-kind split
  (`_lmc_dyn_object_call` dispatch vs ordinary lowering), excluding
  module-alias receivers whose specialized arms lower arguments themselves
  (`asyncio.run` -- a regression there was caught and fixed by gating).
  Previously `obj.part_iter(...)` on a word receiver was echo-stubbed
  (arguments dropped, receiver answered unchanged).
- Box transparency (`runtime/fire_runtime.c`, `module_gen` dispatchers):
  `_mojo_struct_type_tag` and `_mojo_is_struct_word` follow kind-'o' boxes,
  and every generated `_mojo_dispatch_*` unboxes `obj` on entry, so a
  tagged struct word matches `case Section():` and reads fields through
  the real instance in the C unit (previously cast the box header).
- C++ emission nits found by g++ on the real file: `_Bool`->`bool` in
  `_cpp_pad_struct_method_call_args` casts; trusted function return types
  at yield sites (a `yield helper()` returning a struct now tags `obj:`);
  struct-pointer call returns in `_cpp_assign_cast_type` (word locals get
  the reinterpret cast); preamble typedef BFS seeded from struct-method
  refs' receiver+return structs (`OpcodeStats` was used undeclared).

Tests: `test_regress_codegen_generator_closure_factory.py` **24 passed**
(new: `test_iter_parts_list_branch_stored_generator_runs`,
`test_mixed_struct_generator_stored_on_section_runs` -- both build, link,
run, and match CPython; `test_mixed_stored_generator_list_consumer_still_refused`).
Neighbour suite jobs pass (`coro-nested-capture`, `nested-async-generic`
-- after the module-alias gating fix above --,
`reg-nested-generator-for-in-coroutine`, `imported-generator-alias-binding`,
`closure-return-extern`, `imported-default-padding`,
`closure-symbol-identity`); `reg-nested-generator-yield-from-in-coroutine`'s
negative case and `test_nested_generator_str_capture.py`'s escape case fail
identically on the round-1 commit (verified on clean worktrees, pre-existing).
`tools/suite.py stdlib`: stdlib-syntax PASSED (348s under load, peak 4.0 GB);
stdlib-dylib DISABLED as before.

## Status (2026-12-12 — PARTIAL: histogram factory blocker closed; two part_iter blockers remain)

Measured with `MOJO_DEBUG=1 python3 fire.py build .tmp/summarize_stats.py`
(source copied from `Tools/scripts/`): the build
still exits 1 naming `iter_optimization_tables, iter_parts`, but the reasons
changed. The 2026-12-09 blocker (1) is gone -- there is no longer an
`unresolved callee 'calc_histogram_table(...)'`. What remains:

1. `iter_optimization_tables`: `yields instances of two different structs,
   which is only compiled when every consumer is a for loop over this
   generator`. It yields `Table` and `Section`; `_struct_tagged_consumers_ok`
   (`mojo/middle/coro.py`) accepts a tagged-word slot only when every
   `IdentExpr` reference to the generator name is a for-iterable call. Its
   only reference is the bare value in `Section(..., iter_optimization_tables)`,
   stored as `part_iter` and consumed at line 1444 by
   `for part in obj.part_iter(base_stats, head_stats)` (then recursed into
   `output_markdown`'s `match`). Next step: generator functions as
   first-class values in instance attributes -- resolve the member-call
   consumer to this generator's tagged API (`base`/`struct_tags`), or lower
   the escaping-through-constructor shape in `_lower_escaping_generators`.
   Relaxing the consumer scan alone would be unsound: the member-call loop
   would read the tag box as a struct pointer.
2. `iter_parts` (in `Section.__init__`, inside the `isinstance(part_iter,
   list)` block): `reads enclosing-scope variable(s) part_iter`. It is
   stored as `self.part_iter = iter_parts` and later called via
   `obj.part_iter(...)`, so `_compile_nested_generator_closures`
   (direct-statement + directly-called-by-name only) cannot claim it.
   Next step: thread the capture (`part_iter: MojoList *` is already in
   `_GENERATOR_PARAM_CTYPES`) through the attribute-stored call -- the
   same mechanism as (1): the member-call start dispatch must supply the
   captured list snapshot taken when `Section.__init__` ran.

What landed this round (blocker (1) from 2026-12-09, measured gate by gate):

- `mojo/middle/coro.py`: `_lift_capture_free_nested_scopes` excluded ANY
  `param_defaults`; its docstring said non-literal defaults. Literal
  defaults now lift (`_is_literal_default`, incl. the parser's
  `IdentExpr('None')` spelling for `= None`, measured). Mutable
  (`b=[]`) and enclosing-name (`b=x`) defaults still stay nested and
  refuse on the cpp path, as before. `calc_histogram_table` now lifts to
  `__lift_optimization_section_calc_histogram_table_<hash>`; the
  generator call with `den` omitted pads `_mj_w(0)` (verified in a
  linked repro whose closure is invoked at run time).
- `mojo/backend_gimple/cpp_async.py`: `_infer_helper_param_ctypes` gated
  every parameter to `_HELPER_SCALAR_CTYPES`, so `calc(stats: Stats)`
  measured `ann='Stats *'`, no call sites, no usage type -> refused.
  `_supported_helper_ctype` now admits scalar/container, known-struct
  pointers and `std::function<...>` for parameters and returns. The
  factory trampoline now casts word args to the typed pointer parameters
  and boxes a pointer result (`(Stats *)(intptr_t)_a0`,
  `(int64_t)(intptr_t)(...)`); before, g++ rejected the raw int64_t call.
- `mojo/backend_gimple/cpp_core.py`: `_cpp_immutable_constant_default`
  accepts the `IdentExpr` None/True/False spellings the ordinary lowerer
  reads as constants (the `den` default node measured as
  `IdentExpr(name='None')`, not a `NoneLiteral`).
- `mojo/middle/coro.py` + `cpp_core.py`: lifted closure factories are
  recorded in `_LIFTED_CLOSURE_FACTORIES`; a call-of-call on one
  (`f(1)(2)` in a generator body) dispatches through
  `mojo_fnptr_call_N` instead of emitting `(MojoBoundMethod *)(args)`,
  which g++ rejects. Measured before: `expression cannot be used as a
  function` on the lifted call.

Tests: `test_regress_codegen_generator_closure_factory.py` 21 passed,
including new `test_stats_param_factory_with_none_default_compiles_and_runs`
(the summarize shape: `Stats` closure param, `str | None = None` default,
omitted + explicit calls, closure invoked -- output matches CPython) and
updated padded-default tests (a literal-default helper/factory now lifts;
the keyword-argument helper now compiles via lifting and binds `b=3`,
verified by running it). Targeted suite jobs (`coro-nested-capture`,
`nested-async-generic`, `reg-nested-generator-for-in-coroutine`,
`imported-generator-alias-binding`, `closure-return-extern`,
`imported-default-padding`, `closure-symbol-identity`) pass;
`reg-nested-generator-yield-from-in-coroutine` fails on its
negative-shape refusal TEXT and fails identically on the base commit
without this change (pre-existing message drift, verified by running
that case on a clean cf4aa5a36 worktree), as does
`test_nested_generator_str_capture.py`'s escape case. `tools/suite.py
stdlib`: stdlib-syntax PASSED (115s, peak 2.2 GB); stdlib-dylib is
DISABLED on this tree (`bugs/gate-stdlib-dylib.md` open), so no dylib
skip count could be taken.

Separate pre-existing bug found while verifying (not this doc's blocker,
but it stands between "builds" and "output matches CPython"): the compiled
histogram trim loop never trims. `rows[start][1] == 0` over
`rows: Rows = list[tuple]` of `(str, Count, Ratio)` is typed as a string
read (`mojo_list_get_str` + `mojo_cstr_cmp_word`) in the C unit, so a
zero count never compares equal. Reproduces with no generator and no
factory at all (ordinary compilation of the same body), so it is a
heterogeneous-tuple element-typing bug in the C unit, independent of the
part_iter work above.

## Status (2026-12-09 — PARTIAL: factory shape compiles; the real file still refuses)

Measured on master with a one-module build, `MOJO_DEBUG=1 python3 fire.py build
summarize_stats.py` under `tools/memslot.py --gb 8`. The build exits 1 with
`cannot compile module: function(s) iter_optimization_tables, iter_parts`.

What is fixed:

- The closure-factory shape `Table(..., calc_hist(k, d), ...)` inside a
  generator compiles (`test_regress_codegen_generator_closure_factory.py`).
- A nested generator's struct construction now reflects in the C unit. Before
  this round, `s.tables[0].title` raised AttributeError at run time (see
  `test_nested_generator_struct_is_reflected_in_c_unit`).
- The `callable_ctype` helper is on master (`mojo/middle/types.py`).

What still refuses, one blocker per generator:

1. `iter_optimization_tables` (and `iter_specialization_tables`,
   `iter_pre_succ_pairs_tables`): `a call to unresolved callee
   'calc_histogram_table(...)'`. The factory's closure is annotated
   `calc(stats: Stats) -> Rows`, so the closure-factory gate in
   `mojo/backend_gimple/cpp_async.py` (`_try_compile_closure_factory`, the
   `params_C` and return-ctype checks near lines 1568 and 1592) refuses any
   non-int64 parameter or return. The callable value is still
   `_CPP_CALLABLE_CTYPE` / `_CPP_CALLABLE_CTYPE_1ARG` (int64 only).
   Next step: widen those two gates to pointer-shaped params and returns, use
   `callable_ctype(...)` (already on master) for the factory's value slot, and
   route the call-site dispatch in `cpp_core.py` through the same signature.
   Measure with the one-module build before and after.
2. `iter_parts`: `a nested generator that reads enclosing-scope variable(s)
   part_iter; the coroutine path has no capture model for a generator defined
   inside another function`. This is a separate gap (generator closures over
   enclosing locals). Not started.
3. The stack-switch lowering also reports `param 'base_stats' type 'Stats'
   (v0 scalar-only)` for the three nested `iter_*` generators. It is a fallback
   reason, not the refusal itself, and it needs the same typed-param work as (1).

Verification commands for the next round:

    python3 test_regress_codegen_generator_closure_factory.py
    cd <scratch dir> && MOJO_DEBUG=1 python3 <worktree>/tools/memslot.py --gb 8 -- python3 <worktree>/fire.py build <worktree>/.tmp/summarize_stats.py

The real file must build, and its output must match CPython before this doc is
deleted.


## ADDENDUM 2026-12-13 (post-park, parent-recorded)

Rebuild #4 finished after the park report: `argparse` was **still skipped at gcc**, and the load test failed on a missing `_typing_Literal` symbol. That supersedes the PARKED section's "rebuild #4 pending" note and belongs at the front of this task's resume queue. No files were changed in response.
