# SUITE: `test_gimple_module_passes.py` is red — `gen_module_impl` is over its line ratchet

Found 2026-12-11 in `work-9922`. The doc's original measurement (8447 lines
against an 8441 ratchet) is stale: the parent kept growing after that, with
inline code, and the ratchet has not moved (it may only shrink).

## Status (2026-12-22)

Measured at the start of this round, `python3 test_gimple_module_passes.py`:

    FAIL: gen_module_impl is 9467 lines, over the 8421-line ratchet
    FAIL: _gmp_emit_str_pool_globals: signature is not ... / not called exactly once
    FAIL: _gmp_from_import_accessor_extras / _gmp_module_object_accessors /
          _gmp_own_function_accessor_arms: called 2 times from gen_module_impl
    FAIL: 5 movable pass(es) left in gen_module_impl ('191 lines can be moved')
    37 pass(es) pinned, gen_module_impl 9467/8421 lines, 7 failure(s)

Landed this round (real code change, the test is still red):

- `_gmp_emit_str_pool_globals` pin removed. The function was deleted by
  `4f76c0391`, and its pin row was stale. Nothing else changed for it.
- Five statements moved whole out of `gen_module_impl` with
  `tools/extract_arm.py --phase`, each pinned in a new `ROUND_2026_12_22`:
  `_gmp_emit_virtual_dispatch_prototypes`, `_gmp_resolve_bridge_groups`,
  `_gmp_collect_function_copy_graph`, `_gmp_register_method_return_inference`,
  `_gmp_seed_constant_bindings_from_stmts`. (The tool's own
  listing now reports no movable statement at `--list-phases ... 25`.)
- Parent is now **9281 lines**, still **860 over** the 8421 ratchet.
  `PARENT_LINES` was NOT changed (raising it is forbidden; it stays 8421).

Still red, and why:

1. **Two-site calls (a rule conflict, needs a decision).**
   `_gmp_module_object_accessors`, `_gmp_from_import_accessor_extras` and
   `_gmp_own_function_accessor_arms` are each called from two EXCLUSIVE sites:
   the `if _mo_obj_name:` arm inside the globals block (which extends
   `globals_struct_lines`, inserted at the globals position), and the no-globals
   tail `if _mo_obj_name and not _mo_acc_emitted:` (which inserts at
   `_module_globals_insert_idx`). The test requires one call site per pass.
   Options:
   - (a) Consolidate: emit the module-object block from one call site. The two
     sites differ in insertion point and in `globals_list` / `safe_name` vs
     `[]` / `_mo_obj_safe`, so this changes where lines land and must be
     checked byte-identical (`tools/c_oracle.py check`), which is too heavy
     for a light round. **Recommended**, since CLAUDE.md asks for one
     implementation, not two.
   - (b) Relax the test to "defined once; called from at most one site per
     exclusive branch". Cheaper, but it encodes the duplication as accepted.
2. **860 lines still inline.** `--list-phases` refuses the remaining
   statements for these reasons, each of which needs a hand refactor, not the
   tool: `binds name(s) read later` (e.g. `param_ctypes`, `_gg_sigs`,
   `base`/`cpp_text`/`value_ctype`, `parts`, `_util_pairs`, `_mo_acc_emitted`),
   `calls nested function(s)` (`_note_arg_kind`, `_spread_slot_nodes`,
   `_static_arg_elems`, `_flatten_resolved_conditionals`,
   `_phase17_infer_global_type`, `_note_struct_cand`, ...), and
   `reads name(s) not bound on every path`. Each needs the bound names returned
   (or the nested def lifted with its free variables passed), then pinned.
3. **Annotations of the five new passes need checking.** The parent declares
   `_calls`, `_rets`, `_copies`, `_params`, `_fn_by_name`, `_nested_lifted`,
   `_bridge_*`, `_seed_bad`, `_seeded_here` and `stmts`/`all_structs_for_methods`
   partly by annotation, partly by construction. `_vdh`, `_boxed_word_types`
   and `all_structs_for_methods` were annotated from how the parent builds them
   (`getattr(...) or {}`, a set literal, a list concatenation). Per the test's
   header, check each against `python3 fire.py --dump mojo/backend_gimple/module_gen.py`
   (the C types of the declarations), under memslot.

Not verified here: byte-identical generated C for the five moves. The tool
guarantees the moved statement is the same syntax tree, but the annotations
decide the self-hosted C types, so the `c_oracle` check is still owed.

## Status (2026-12-22, round 2): two-site calls resolved by option (a)

Landed: the module-object accessor block is now emitted from ONE call site in
`gen_module_impl`. The three helpers (`_gmp_from_import_accessor_extras`,
`_gmp_own_function_accessor_arms`, `_gmp_module_object_accessors`) are computed
once, just after `_mo_acc_emitted = False`, into `_mo_lines`. The globals block
splices `_mo_lines` at the position it always used (`extend` into
`globals_struct_lines`, then `_mo_acc_emitted = True`), and the no-globals
tail inserts the same `_mo_lines` at `_module_globals_insert_idx`. `globals_list`
is now computed unconditionally (`_unique_module_globals([])` is `[]`), so the
helpers see the same list the old second site passed as `[]`.
`safe_name == _mo_obj_safe` whenever `_mo_obj_name` is set, so the one spelling
is equivalent.

Verification (quick, not the byte-oracle):
- `python3 test_gimple_module_passes.py`: the three "called 2 times" failures
  are gone; now 1 failure, `gen_module_impl 9283/8421`.
- `fire --dump` of two sample modules (`.tmp/cmp`, a with-globals module and a
  no-globals one) against a `git archive HEAD` copy: `.ci` byte-identical.
- `test_dylib_no_globals_module_object.py` (3/3) and
  `test_instance_module_object_links_sidecar.py` (4/4) pass.
- NOT done: `tools/c_oracle.py check` byte-identity over the corpus for the
  globals-with-module-object shape. The samples above do not emit the
  `_mojo_moduleattr_*` accessors, so that shape is only covered by the two
  tests above, not by the byte compare. The integrator's stdlib compile is the
  first real check.

Still open: the 860 lines (the test's "over the ratchet" failure). The
`--list-phases` output after this round (every statement is a refusal):

    23903 48 binds _imp_stmts          27545 231 calls _note_arg_kind, ...
    24271 70 binds stmts               28717 212 calls _note_struct_cand
    24362 102 binds stmts              30471 155 calls _phase17_*
    25516 98 binds _changed            30997 318 calls _flatten_resolved_conditionals
    25743 209 binds _gg_sigs, param_ctypes   31350 230 binds parts
    25953 157 binds param_ctypes       31628 94 binds _util_pairs
    26646 152 binds param_ctypes       32101 129 reads _tm (not on every path)
    29188..29641 (7 statements, ~430 lines) read base/cpp_text/param_ctypes/value_ctype
                  not bound on every path, and bind them again later
    32327 139 binds _mo_acc_emitted, parts

Each needs a hand refactor (return the bound names, or lift the nested
function with its free variables passed), then `extract_arm.py --phase`, then a
pin row in `ROUND_*`. Largest single wins first: 30997 (318), 27545 (231),
25743 (209), 28717 (212).

## Next step

1. Work the remaining lines (list above): pick statements whose blockers are
   "binds read later" or "nested function", return/lift the needed names,
   extract, pin.
2. Run `python3 fire.py --dump mojo/backend_gimple/module_gen.py` and check the
   C types of the five `ROUND_2026_12_22` annotations (see the test header).
3. Re-run `python3 test_gimple_module_passes.py` until it is green; only then
   delete this doc (`git rm`, then `python3 tools/dangling_doc_refs.py --ratchet`).
