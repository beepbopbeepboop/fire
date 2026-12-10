# CODEGEN: `globals()[name] = value` for a name the module never binds aborts the compiled analyzer

**Status (2026-12-09, third round, worker `bug-codegen-globals-subscript-store-new-2`): the
Done-when is met on a tree containing this branch and master's `c29b54a90`.** Measured:
`python3 test_module_globals_compiled.py` 5/5 PASS on this branch (including
`run-time globals() store of new names matches CPython`, the reproducer above). Then, in a
scratch worktree with `c29b54a90` cherry-picked onto this branch (conflicts only in this doc
and the deleted cache-name doc; the code merged cleanly),
`python3 test_analyzer_build.py` exits 0: "analyzer.py builds and matches CPython (177 MB peak
RSS)". **This branch does not contain `c29b54a90`, so this doc is NOT deleted here.** The
integrator, landing on master, should `git rm bugs/CODEGEN_globals_subscript_store_new_module_global.md`
and run `python3 tools/dangling_doc_refs.py --ratchet` in that landing commit (after
`test_analyzer_build.py` passes on the integrated tree).

**Status (2026-12-09, second round): the store, the read and `globals()`
enumeration are fixed, including in an imported module. The compiled analyzer
builds again (it did not, after the first overflow landing). The acceptance
test's remaining blocker is fixed on master but not in this branch's base;
see the second Landed section below. This doc is deleted by whichever commit
first runs `test_analyzer_build.py` green on a tree containing both.**

**Status (2026-12-09, first round): partly fixed. The `globals()` store this doc was filed for no
longer raises; the analyzer's raise was a different bug, now fixed. The acceptance
test still fails, for a separate reason that has its own doc.**

What landed on this branch (`work/bug-codegen-globals-subscript-store-new`):

- Hypothesis 1 (dict iteration yields a non-key) is **resolved** by the earlier
  mixed-key dict work (`84958e04d`, and `4278b1105`). Measured: the real
  `Tools/cases_generator/lexer.py` built with `fire.py build` runs its
  `operators = {...}; for op in operators: globals()[op] = op` loop and prints
  `operators` and `opmap` byte-identical to CPython. The store does not raise.
- Hypothesis 2 (`globals()` enumerates a name the module never binds) is not the
  live cause either: the lexer's names all have struct fields.
- The analyzer's real raise, once the lexer ran, was `check_escaping_calls`:
  `error: lexer.Token | None = None` set through a `nonlocal error` in a nested
  `visit` closure. The captured local is a machine-word cell, and the `None` in it
  was a bare `0`, which `mojo_word_is_none` reads as "not None". So
  `if error is not None:` was True and the analyzer raised "Escaping call" on
  every instruction. **Fixed** by `boxed_capture_none_store`
  (`mojo/backend_gimple/emit_infra.py`, used from `emit_stmts.py`): a literal
  `None` stored into a heap-boxed word cell is `mojo_box_none()`. Pinned by
  `test_nonlocal_optional_none.py` (fails at HEAD, passes with the fix; also
  `int | None` and `str | None` with a nonlocal writer, which failed the same way).
  `test_nonlocal.py` 18/0 and `test_regression_closure_env_boxed_local.py` pass.
- With that fix the compiled analyzer builds, runs to the end on `bytecodes.c`,
  and its output differs from CPython's on 56 lines, all in one field. That is
  `bugs/CODEGEN_cache_entry_name_garbled_in_analyzer.md`.

## Landed 2026-12-09 (partial fix: the store and the read)

The per-module overflow namespace from the plan below is in:

- `module_gen.py` records a module whose source has a `globals()[k] = v` store
  (`emit_infra.scan_module_has_globals_store`, before the first body) and adds a
  `MojoDict *__mojo_globals_overflow` field to its `_<mod>_globals` struct,
  created on the first store. Modules without such a store generate the same C.
- `lower_module_globals_setitem` (`emit_infra.py`): a key matching a bound name
  whose field can hold the value writes that field, as before. A key matching a
  bound name whose field cannot hold it is refused: at BUILD time for a literal
  key, at RUN time for a run-time key. Any other key is a new name and goes to
  the overflow dict (`mojo_dict_set_*` kinds, via `emit_dict_int_value_store`).
- Bare-name reads of an unresolved name (`_lower_IdentExpr`, before the
  placeholder) in such a module read the overflow dict through
  `mojo_globals_overflow_get_boxed`, which raises `NameError` for an absent name.
- `globals()` snapshots append the overflow entries (`mojo_globals_overflow_merge`).
- Runtime: `mojo_raise_name_error`, `_MOJO_EXC_TAG_NAMEERROR` (same tag as the
  codegen's `_exc_type_id('NameError')`).

**Behaviour change:** `test_module_globals_compiled.py`'s text-into-int case used
to be refused at BUILD time for a run-time key. It now builds and is refused when
it runs, because a run-time key can be a new name, which the overflow dict must
accept. The literal-key form is still refused at build time.

Verified: `python3 test_module_globals_compiled.py` 4/4 PASS (the reproducer
`globals()[name] = 5; print(newname)` now prints `5`, matching CPython).

**Still open:** `test_analyzer_build.py` (the Done-when) also needs the garbled
cache-entry name (its own doc). Not covered by this change: `globals()`-enumeration
of a name created after a function-scope store, and `del globals()[k]`.

## Landed 2026-12-09 (second round: the imported module's struct)

Measured on this branch before the fix: `python3 test_analyzer_build.py` FAILED
at BUILD with `'struct _lexer_toplev' has no member named
'__mojo_globals_overflow'` at `lexer.py:76` (`globals().items()`), `:78` (the
store) and `analyzer.py:1067`. The first overflow landing declared the field
only in the defining module's own `_<mod>_toplev` block
(`module_gen.py`'s globals-struct emission). A sibling module's struct is
also emitted by the importing fragment's preamble
(`_gmp_emit_imported_toplevel_decls`), under the same
`_MOJO_TOPLEV_GUARD_<mod>` guard -- first emission in the assembled file
wins, and module fragments assemble in sorted module order, so the analyzer
fragment (`analyzer` < `lexer`) emitted `lexer`'s typedef first, without the
field, and the defining block was guard-skipped. The single-module tests
could not see it: there the defining block is the only emission.

Fix (`mojo/backend_gimple/module_gen.py`): the field declarations of a
`_<mod>_toplev` struct are now rendered by ONE helper,
`_toplevel_struct_field_lines(items, has_overflow)` (plus
`_overflow_field_line()`), used by both the defining block and the sibling
preamble under the same `_<mod> in _module_dyn_globals` predicate, and by
the C++ mirror struct. A module with no `globals()` store renders byte-identical
field lines (the helper reproduces the previous loop exactly).

Regression: `test_module_globals_compiled.py` gained an imported-module case
whose helper name sorts after the entry module (`zzz_ovhelper`), putting the
importing fragment's preamble first -- the analyzer's shape. It FAILED at the
pre-fix HEAD (build exit 1, missing-member error) and passes with the fix:
5/5 cases, `python3 tools/memslot.py --gb 8 -- python3
test_module_globals_compiled.py`.

After the fix the compiled analyzer builds (exit 0) and runs on
`bytecodes.c` with exactly 56 differing lines (112 `!` lines in a unified
diff), every one the garbled `CacheEntry` name of
`bugs/CODEGEN_cache_entry_name_garbled_in_analyzer.md`. That bug is FIXED on
master by `c29b54a90` ("call-site element types come from each caller's own
scope", which deleted its doc there) but this branch's base predates it, so
`test_analyzer_build.py` still fails here with `UnicodeDecodeError` on the
garbled bytes. On a tree containing both this change and `c29b54a90` the
acceptance is expected green; delete this doc in that commit, per Done-when.

## Remaining scope (measured 2026-12-09, planning round; the store and read are now done)

The symptom in this doc's title is still live for a name the module never binds.
Reproducer (`.tmp/unbound/prog.py` shape):

    x = 1
    for name in ["newname"]:
        globals()[name] = 5
    print(x)
    print(newname)

`python3 fire.py build prog.py` succeeds; the binary aborts inside `_toplevel`
via `mojo_unavailable_callable` (the `lower_module_globals_setitem` `else` arm,
"creating a new module global at run time is not supported"). CPython prints
`1` and `5`. The refusal is loud and deliberate, not a silent drop, but it is
still a wrong result for a valid program.

Why it cannot be a one-line fix: the store key is a run-time string and the
module namespace is a fixed `_<mod>_globals` C struct, so a name with no field
has nowhere to live. Decision and plan:

1. **Decision (recommended): an overflow namespace per module.** Give each
   compiled module a dynamic `mojo_dict` (`_<mod>_globals_extra`, str -> boxed
   word) that the `else` arm writes to instead of raising. Keep the struct
   fields as the fast path for every name bound at compile time, so existing
   codegen does not change for bound names. Declaration site:
   `mojo/backend_gimple/module_gen.py`, the `_<mod>_globals = {}` emission
   near line 26587 (the struct is emitted even with no globals); create the
   dict in module init. The store is the `else` arm of
   `lower_module_globals_setitem` (`emit_infra.py`, the
   `mojo_raise_not_implemented` call), which becomes an
   `emit_dict_int_value_store` into the overflow dict; that helper already
   handles every value kind (`emit_infra.py`, `emit_dict_int_value_store`).
2. **Reads.** A bare-name read of a name with no struct field, and every
   `globals()` snapshot, must consult the overflow dict after the fields. Without
   this, `print(newname)` above still fails even if the store succeeds.
   Hook, located 2026-12-09:
   - The read falls through to the placeholder at the end of
     `_lower_IdentExpr` (`mojo/backend_gimple/emit_exprs.py`, the
     `# Unknown identifier` block near line 1980, which emits `(int64_t)0`).
     That is where `print(newname)` lands today, silently yielding 0 if the
     store were to succeed. The overflow read goes immediately before it, and
     only when the module has a dynamic-key `globals()[k] = v` store (a new
     per-module predicate, computed once beside `is_module_globals_call` in
     `emit_infra.py`). Absent key → raise `NameError` as CPython does, not the
     placeholder.
   - `globals()` snapshots: `lower_module_globals_read` (`emit_infra.py`,
     `module_globals_bound_names` feeds it) must append the overflow entries
     after the struct fields.
   - Open for the next round: a read of the overflow dict yields a word of no
     static kind, and `print` must render it by the slot's recorded kind
     (`_DictSlot.kind`). Find the existing read lowering for a `d[k]` on a
     mixed-kind dict and reuse it rather than writing a second one.
3. **Tests.** Add `test_module_globals_compiled.py` cases for the reproducer
   above (store then read, store then `globals()` enumeration, store of two
   different value kinds). Each must FAIL at HEAD, which is the check that the
   refusal really is what they hit.
4. **Not in scope.** Making `globals()` a live dict view (writes through it,
   deletions) and the function-scope `globals()` store, which the same dispatch
   serves but no test covers yet.

Open question for the owner: is a per-module overflow dict acceptable in the
compiled path, or should a program that creates module globals at run time be
rejected at compile time (which would need a whole-module scan for
`globals()[...] =` with a non-constant key, and would refuse the lexer idiom
that now works)? The plan above assumes the first.

## Done when

`python3 test_analyzer_build.py` exits 0 (the byte-identical comparison and the
RSS check both pass). That needs the garbled cache name fixed (its own doc;
fixed on master by `c29b54a90`, not yet in this branch's base -- see the second
Landed section). The
regression for the nonlocal Optional bug is `python3 test_nonlocal_optional_none.py`.

## What was run (original report, master `5d7bf71c1`, 2026-12-08)

    python3 test_analyzer_build.py

The build passed. The compiled binary exited 1 with
`NotImplementedError: globals()[name] = value: creating a new module global at run
time is not supported by the compiled path`, from `_lexer_toplevel`.

## Notes

- The guard that raised is `mojo/backend_gimple/emit_infra.py`'s
  `lower_module_globals_setitem` `else` arm. It is still there and is still correct:
  it fires only for a key no bound name matches, and no such key reaches it in the
  lexer any more.
- `test_module_globals_compiled.py` covers the `globals()` idiom and passes.
- A separate, real gap found in the same investigation (membership of a frozen
  dataclass in a set compares identity): `bugs/CODEGEN_frozen_struct_set_membership_by_identity.md`.
