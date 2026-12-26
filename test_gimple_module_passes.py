#!/usr/bin/env python3
"""Passes of `gen_module_impl` are their own functions.

`tools/extract_arm.py --phase` moves one WHOLE top-level statement of a
function that is a sequence of passes into a top-level function that returns
nothing, and leaves a call in its place (the GIR plan, "Stage 6, passes of
`gen_module_impl`").  The tool refuses a statement that returns, that binds a
name the parent or one of its nested functions reads afterwards, or that calls
a nested function, and it checks that the moved statement is the same syntax
tree.

This pins the state of that split, the way `test_gimple_arms_extracted.py`
pins the arm split:

  * every `_gmp_*` function `gen_module_impl` calls is a top-level function
    called exactly ONCE, which is what makes it a pass rather than a helper;
  * the passes this round extracted still have the parameter annotations they
    were extracted with.  An annotation is not cosmetic: it is what the
    self-hosted compiler types the parameter from, so dropping one silently
    changes that function's C.  These rows were verified against the C types
    the parent's locals had in the compiler's own output (`fire.py --dump
    mojo/backend_gimple/module_gen.py`); a later round appends its own rows;
  * `gen_module_impl`'s own length, which may only shrink;
  * that `tools/extract_arm.py --list-phases` has nothing left to offer, i.e.
    every statement remaining in the parent is the tool's own refusal.

A pass inlined back into the parent, an annotation dropped, or a new pass
written inline makes this test fail.  The byte-identical-C half of the
verification is `tools/c_oracle.py check` over `tools/pydiff_corpus`, which is
too slow to run here.

    python3 test_gimple_module_passes.py
"""
import ast
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(ROOT, 'mojo', 'backend_gimple', 'module_gen.py')

# (function, signature as spelled in the file, without `def`/`-> None:`;
# a third item is another return type).
# Each one is a pass of `gen_module_impl` extracted by `extract_arm.py
# --phase`; the annotation is the C type the local had in the parent's own
# compiled output (`int64_t` is the empty annotation).
ROUND_2026_11_21 = [
    ('_gmp_preseed_ast_struct_tables', 'self, _pseed_claimed: bool'),
    ('_gmp_release_compile_tables', 'self, imported_stmts: list'),
    ('_gmp_emit_device_sidecar',
     'self, _device_kernels_meta: dict, _device_parts: list[str], '
     '_mg_introspected, parts: list[str]'),
    ('_gmp_emit_str_pool_registration', 'self, parts: list[str]'),
    ('_gmp_forward_selfhost_syms', 'self, _is_selfhost_file: bool, parts: list[str]'),
    ('_gmp_emit_generator_typedef', 'self, parts: list[str]'),
    ('_gmp_emit_imported_toplevel_decls',
     'self, all_modules_to_declare: dict, our_mod: str, parts: list[str]'),
    ('_gmp_emit_entry_point',
     'self, stmts: list, func_parts: list[str], has_toplevel_code: bool'),
    ('_gmp_emit_toplevel_function',
     'self, func_parts: list[str], has_toplevel_code: bool, toplevel_stmts: list'),
    ('_gmp_fix_global_call_slot_types', 'self, stmts: list'),
    ('_gmp_fix_funcparam_ptr_types', 'self, func_defs: list'),
    ('_gmp_infer_global_var_types_early', 'self, _early_gvt_items: list'),
]

# Same day, the rest of the movable statements: with these 14 gone
# `--list-phases` has nothing left to offer and every remaining refusal is the
# tool's own verdict (a pass that returns, binds a name read later, or calls a
# nested function).  `_gg_stmts` is deliberately unannotated: in the parent it
# is an erased word (`int64_t` in the compiler's own output), and the
# self-hosted compiler types an unannotated parameter the same way.
ROUND_2026_11_21B = [
    ('_gmp_harvest_module_type_aliases', 'self, stmts: list'),
    ('_gmp_record_threaded_comptime_params', 'self, stmts: list, _gsrc: str'),
    ('_gmp_register_global_literal_types', 'self, stmts: list, _mod_name: str'),
    ('_gmp_register_gimplegen_class_attrs',
     'self, stmts: list, _gg_stmts, imported_stmts: list'),
    ('_gmp_register_bytes_subclass_payloads',
     'self, _bytes_subclass: set[str], all_struct_defs: list'),
    ('_gmp_collect_ctor_init_params',
     'self, _ctor_init_methods: dict, _ctor_init_params: dict, all_struct_defs: list'),
    ('_gmp_infer_struct_method_return_types', 'self, all_structs_for_methods: list'),
    ('_gmp_refresh_signature_ctypes', 'self, stmts: list, imported_stmts: list'),
    ('_gmp_retract_isinstance_param_elem_types',
     'self, _fn_by_name: dict, _struct_names_here: set[str]'),
    ('_gmp_collect_nested_lift_candidates',
     'self, _gmi_def: list, _gmi_lift: list, _gmi_own: list, _gmi_pn: list, '
     '_gmi_scopes: list, _gmi_src: list'),
    ('_gmp_collect_nested_str_call_args',
     'self, _gmi_lift: list, _gmi_own: list, _gmi_pn: list, _gmi_rec: dict, '
     '_gmi_scopes: list, _gmi_src: list'),
    ('_gmp_collect_nested_call_shapes',
     'self, _calls: dict, _copies: dict, _fn_by_name: dict, _gmi_def: list, '
     '_gmi_lift: list, _gmi_pn: list, _gmi_src: list, _nested_lifted: dict, '
     '_params: dict, _rets: dict'),
    ('_gmp_propagate_generator_returns', 'self, _ret_changed: bool, _ret_defs: list'),
]

# 2026-11-23: the two blocks `4e2efdfee` added to `gen_module_impl`, moved out
# whole with `--phase`. Each reads only `self` and/or `parts` and binds nothing.
ROUND_2026_11_23 = [
    ('_gmp_emit_str_pool_forward_decl', 'self, parts: list[str]'),
    ('_gmp_publish_definer_pts', 'self'),
]

# 2026-12-10: the owning-unit / per-module class-attribute readers, which the
# parent called from two sites (`_gmp_class_attr_reader_arms` twice), are one
# reader emitter called once; the method-slot collection is its own pass. Then
# the largest movable statements `extract_arm.py --phase` offered, moved whole.
ROUND_2026_12_10 = [
    ('_gmp_collect_method_reader_entries', 'self, all_struct_defs: list, method_entries: list'),
    ('_gmp_emit_classattr_reader', 'self, parts: list[str], method_entries: list'),
    ('_gmp_emit_class_registration', 'self, all_struct_defs: list, parts: list[str]'),
    ('_gmp_emit_ss_coro_units', 'self, _ss_units: list, parts: list[str]'),
    ('_gmp_emit_agen_word_prelude', 'self, _has_agen_word: bool, parts: list[str]'),
    ('_gmp_emit_type_name_table_decl', 'self, parts: list[str]'),
    ('_gmp_register_all_functions_sigs', 'self, all_functions: list'),
    ('_gmp_collect_imported_names', 'self, stmts: list, _imported_names: set'),
]

# 2026-12-11: the module-level VarDecl scan (the `for stmt in
# _gmi_collect_global_stmts(...)` loop, 223 lines, the last movable statement
# after the closures below were lifted) moved whole with `--phase`. Its
# free names are passed in; the loop binds nothing read afterwards.
ROUND_2026_12_11 = [
    ('_gmp_declare_module_globals', 'self, _declared_global_inits: dict, _declared_globals: dict, _phase17_mod: str, all_global_scan: list, current_mod_name: str, global_decls: list'),
]

# 2026-12-22: `_gmp_emit_str_pool_globals` was deleted by 4f76c0391 (the
# str-pool registration skip for generic instances) and its row was stale;
# dropped here rather than pinned to a function that no longer exists.
# The five statements below were moved whole out of `gen_module_impl` with
# `tools/extract_arm.py --phase` (the bridge-group and copy-graph loops, the
# method return inference, the constant seeding, and the virtual-dispatch
# prototype loop among them). Their annotations are the parent's own
# declarations where it has one; `_vdh`, `_boxed_word_types` and
# `all_structs_for_methods` are annotated from how the parent builds them and
# must be checked against `fire.py --dump` output.
ROUND_2026_12_22 = [
    ('_gmp_emit_virtual_dispatch_prototypes', 'self, _boxed_word_types: set, _vdh: dict, parts: list[str]'),
    ('_gmp_resolve_bridge_groups', 'self, _bridge_group_owners: dict, _bridge_groups: dict, _bridge_pass: int, _bridge_pending: list'),
    ('_gmp_collect_function_copy_graph', 'self, _calls: dict, _copies: dict, _fn_by_name: dict, _nested_lifted: dict, _params: dict, _rets: dict'),
    ('_gmp_register_method_return_inference', 'self, all_structs_for_methods: list'),
    ('_gmp_seed_constant_bindings_from_stmts', 'self, stmts: list'),
]

# 2026-12-23: `_flatten_resolved_conditionals` was lifted out of
# `gen_module_impl` to module level (it closed over nothing but `self`), which
# unblocked the main per-statement loop, the largest movable statement left
# (318 lines), moved whole with `--phase`. Its annotations are the parent's
# own declarations (`_device_explicit`/`_emitted_closures`/`_emitted_env_allocs`
# as sets, `_device_kinds` as a dict, the rest as lists); the C types were
# checked against `fire.py --dump` (MojoSet*/MojoDict*/MojoList*).
# 84340eaf1 added `_nvidia_ci_kernels`/`_device_exported` (the parent's own
# `set` declarations, see the call site) and did not update the pin; updated
# 2026-12-25.
ROUND_2026_12_23 = [
    ('_gmp_emit_main_statement_loop',
     'self, stmts: list, _device_explicit: set[str], _device_fallbacks: list, '
     '_device_kinds: dict, _device_parts: list[str], _emitted_closures: set[str], '
     '_emitted_env_allocs: set[str], func_parts: list[str], toplevel_stmts: list, '
     '_nvidia_ci_kernels: set, _device_exported: set'),
]

# 2026-12-23 (round 4): six nested defs lifted to module level — the four
# `_phase17_*` global-scan helpers (each closed over parent accumulators, now
# passed in) and the `_collect_method_scalar_obs`/`_apply_method_scalar_obs`
# pair.  Lifting the four `_phase17_*` defs unblocked the Phase 1.7
# module-global scan loop (the `for _scan_stmt in _phase17_stmts:` statement,
# 155 lines, previously refused because it called three of those nested defs),
# moved whole with `--phase` to `_gmp_phase17_scan_globals`.  Its annotations
# are the parent's own declarations (`set`/`list` for the accumulators, `str`
# for `_phase17_mod`, matching `_gmp_declare_module_globals`); the lifted
# helpers are NOT `_gmp_*` passes (they are called from several sites, and two
# from inside the new pass), so they are not pinned here — only the one pass
# `gen_module_impl` calls once is.
ROUND_2026_12_23B = [
    ('_gmp_phase17_scan_globals',
     'self, _module_struct_names: set, _none_init_globals: set, '
     '_phase17_deferred_globals: list, _phase17_deferred_names: set, '
     '_phase17_dict_read_binds: list, _phase17_dict_read_names: set, '
     '_phase17_mod: str, _phase17_own_ids: set, _phase17_stmts: list, '
     '_pre_declared_globals: set'),
]

# 2026-12-23: the bases a unit takes from other files (5bb643f07) were written
# inline; both of its blocks moved, and two more passes.
ROUND_2026_12_23C = [
    ('_gmp_per_file_base_pool', 'self, _own_struct_stmts: list', 'list'),
    ('_gmp_find_inherited_method_homes',
     'self, _inherited_method_src: dict, _own_method_ids: dict, all_struct_defs: list'),
    ('_gmp_record_module_qualifier', 'self'),
    ('_gmp_record_local_defs', 'self, stmts: list'),
]

# 2026-12-24: the builtin-`list` subclass backing-store registration, written
# as its own pass from the start (the parent's line ratchet below leaves no
# room for an inline block): the list twin of the inline dict-subclass block
# in gen_module_impl. Its annotations match how the parent builds the two
# arguments (`_struct_bases_map` is the parent's own `dict` of bases,
# `all_struct_defs` the struct-def list every other subclass pass takes).
ROUND_2026_12_24 = [
    ('_gmp_register_list_subclass_backing_store',
     'self, _struct_bases_map: dict, all_struct_defs: list'),
]

ROUNDS = [ROUND_2026_11_21, ROUND_2026_11_21B, ROUND_2026_11_23, ROUND_2026_12_10, ROUND_2026_12_11, ROUND_2026_12_22, ROUND_2026_12_23, ROUND_2026_12_23B, ROUND_2026_12_23C, ROUND_2026_12_24]

# The parent's own line span; it may only shrink as passes move out.  A pass
# written inline here instead of extracted makes this fail.  Measured
# 2026-12-11 at 8441, after four nested closures that captured only parent
# locals were lifted to module level with their free variables passed in
# (`_scan_body_for_local_field_access`, `_scan_scopes_for_local_field_access`,
# `_scan_module_level_for_func_attrs`, `_gscan_declare_global`) and the
# VarDecl scan moved to `_gmp_declare_module_globals`. `tools/c_oracle.py
# check` is byte-identical (294 + 35 programs). The 2026-11-23 history below
# is superseded by that figure.
# Measured 2026-11-23 (8674 at `8eba91535`).  The +5 that remains is not an inlined
# pass: the two `--phase` moves left one call line each, `2adea3531` wrapped
# its `_gmh_record_param_box_names(..., stmts)` call over two lines in each of
# this function's two call sites (+2), and the rest is call-site growth from
# `4e2efdfee` and stage 5c (`ef2df0065`, `84dc1ba8e`, merged in `8f244354d`).
PARENT_LINES = 8337  # (see ROUND_2026_12_23 for the 2026-12-23 move)


def main() -> int:
    src = open(PATH).read()
    tree = ast.parse(src)
    failures = []

    parent = None
    top = {}
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            top[n.name] = n
            if n.name == 'gen_module_impl':
                parent = n
    if parent is None:
        print('FAIL: gen_module_impl is gone')
        return 1

    # A `_gmp_*` callee of the parent is a pass: top-level, called once.
    calls = {}
    for n in ast.walk(parent):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id.startswith('_gmp_')):
            calls[n.func.id] = calls.get(n.func.id, 0) + 1
    for name in sorted(calls):
        if name not in top:
            failures.append(f'{name}: called from gen_module_impl but not a '
                            f'module-level function')
        elif calls[name] != 1:
            failures.append(f'{name}: called {calls[name]} times from '
                            f'gen_module_impl; a pass is called once')

    # `_flatten_resolved_conditionals` is ONE module-level function, not a
    # nested def. A second def under the same name rebinds it, so every later
    # call site gets whichever copy is written last; that is how two
    # evaluators (`bool | None` and the int state) ended up live at once (GIR:
    # "two variants" of _flatten_resolved_conditionals). It is module-level,
    # not a `_gmp_*` pass, because it is called from many sites, not once.
    flatten_defs = [n for n in ast.walk(tree)
                    if isinstance(n, ast.FunctionDef)
                    and n.name == '_flatten_resolved_conditionals']
    if len(flatten_defs) != 1 or flatten_defs[0] not in tree.body:
        failures.append(f'_flatten_resolved_conditionals is defined '
                        f'{len(flatten_defs)} times (module-level: '
                        f'{sum(1 for n in flatten_defs if n in tree.body)}); '
                        f'it must be defined once, at module level')
    for fd in flatten_defs:
        for n in ast.walk(fd):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == '_eval_const_bool'):
                failures.append(f'_flatten_resolved_conditionals line '
                                f'{n.lineno} calls self._eval_const_bool; '
                                f'use _eval_const_bool_state (the bool|None '
                                f'spelling collapses UNKNOWN into False '
                                f'once compiled)')
    for n in ast.walk(parent):
        if (isinstance(n, ast.FunctionDef)
                and n.name == '_flatten_resolved_conditionals'):
            failures.append(f'_flatten_resolved_conditionals is nested in '
                            f'gen_module_impl (line {n.lineno}); lift it')

    pinned = [row for rows in ROUNDS for row in rows]
    for name, sig, *ret in pinned:
        want = f"def {name}({sig}) -> {ret[0] if ret else 'None'}:"
        if not re.search(r'(?m)^' + re.escape(want) + r'$', src):
            failures.append(f'{name}: signature is not {want!r}')
        if calls.get(name) != 1:
            failures.append(f'{name}: not called exactly once from '
                            f'gen_module_impl')

    lines = parent.end_lineno - parent.lineno + 1
    if lines > PARENT_LINES:
        failures.append(f'gen_module_impl is {lines} lines, over the '
                        f'{PARENT_LINES}-line ratchet: extract the new pass '
                        f'with tools/extract_arm.py --phase instead of '
                        f'inlining it')

    # The tool's own verdict is the definition of "done": a movable statement
    # is a pass still inlined, and every refusal it prints is the accepted end
    # state (returns a value, binds a name read later, or calls a nested
    # function).
    listing = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'tools', 'extract_arm.py'),
         '--list-phases', PATH, 'gen_module_impl', '25'],
        capture_output=True, text=True)
    if listing.returncode:
        failures.append(f'extract_arm.py --list-phases failed: '
                        f'{listing.stderr.strip()}')
    else:
        movable = [ln for ln in listing.stdout.splitlines()
                   if ' lines ' in ln and ' NO (' not in ln
                   and 'can be moved' not in ln]
        tail = listing.stdout.strip().splitlines()[-1]
        if movable or tail != '0 lines can be moved':
            failures.append(f'{len(movable)} movable pass(es) left in '
                            f'gen_module_impl ({tail!r}): extract the largest '
                            f'with tools/extract_arm.py --phase')

    for f in failures:
        print(f'FAIL: {f}')
    print(f'{len(pinned)} pass(es) pinned, gen_module_impl '
          f'{lines}/{PARENT_LINES} lines, '
          f'{len(failures)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
