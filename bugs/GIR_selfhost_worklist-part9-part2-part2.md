# GIR self-host worklist part 9 part 2 part 2: funcs/32 probe reports identical on the self-hosted binary, and the hard doc is retired

Split from `bugs/hard/GIR_selfhost_worklist-part9-part2.md` (hard). The `digits:acc` parameter chain
is already measured identical on the self-hosted binary (no step differs), so no compiler change is
expected here. What remains is the binary-level verdict, and then deleting the parent part doc.

## Goal

`tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/funcs/32_recursion_accumulator.py` reports
`identical` on the self-hosted binary built from master, with the chain still identical. Once that
holds, this doc and the parent hard doc are removed in the same commit (with the dangling-refs
ratchet). The parent test `test_gir_selfhost_worklist_part9.py` is **not** removed here: it still
covers `params/21`, so it stays until part 3 also lands (resolves the Goal/Notes contradiction
flagged in rounds 1-4).

## Acceptance

- `probe` on funcs/32 reports `identical` (no `DIFFERENT` line, no stderr error).
- `chain <dir> digits:acc` shows all four steps equal on both sides.
- The reference output for funcs/32 is byte-identical before and after (`cmp` of `fire.py --dump-full`
  output), so the reference path is untouched.
- The original hard doc `bugs/hard/GIR_selfhost_worklist-part9-part2.md` is deleted when this part
  lands, with `python3 tools/dangling_doc_refs.py --ratchet` clean in the same commit.

## Done when

`SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32` passes
(this is the existing test that names the variable when it is unset).

The binary comes from part 1's build step, so this part runs after part 1 has passed. The probe
itself is seconds once the binary exists.

## Notes

- Depends on `GIR_selfhost_worklist-part9-part2-part1` (the ladder must pass first; a crash in the
  ladder is a crash here).
- If `probe` still reports `DIFFERENT` after part 1 passes, read the diff lines before changing
  anything. The chain is the first place to look, and the parameter steps are not the suspects.
- The parent `test_gir_selfhost_worklist_part9.py` covers `params/21` too. It stays until
  `bugs/hard/GIR_selfhost_worklist-part9-part3.md` also lands.

## Status

- 2026-12-13 (a20n199; branch `work/a20n199-gir-selfhost-worklist-part9-pa`; base
  `773783934`): reference half fresh green; binary half unrun — blocked by
  `bugs/CODEGEN_selfhost_build_gcc_failures.md`, whose fix a20n196 owns. No compiler
  code changed this round (docs-only), so no stdlib/test_gimple verdict is owed.
  - Ancestor state: master split the old part9-part2 into part1/part2 at `d6de6f11e`;
    this doc is part2. The part1 ladder test named in the part1 doc
    (`test_gir_selfhost_worklist_part9_part2_ladder.py`) does not exist yet, and the
    parent hard doc is still present (it is deleted only when this part lands).
  - Reference half: `fire.py run` on `funcs/32_recursion_accumulator.py` matches
    CPython stdout byte-for-byte, both exit 0 with no stderr; two consecutive
    `fire.py --dump-full` runs of the same program are `cmp`-identical (91,455 bytes).
    The part1 ladder shapes on the reference path also match CPython (exit codes and
    stdout): `n % 10`, `n // 10`, `acc.append(n % 10)`, `x = 1`, `print(1)`; and
    `print(zzz)` exits 1 with `use of unknown declaration 'zzz'` on both.
  - The named test run without `SELFHOST_OUT` fails naming that variable, as designed:
    that is the binary half not run, not a reference failure.
  - One permitted gb30 build attempt from this tree
    (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out dir>`)
    failed: exit 1, peak 18.0 GB, no `mojo_selfhost` produced. First diagnostics are the
    same family as the CODEGEN gcc doc, sites drifted: `expected expression before '(' token`
    at `fire_compiler.py:10841,10843,10967,11104` and `myinterpreter.py:9041,9050,9429,9439,9440,9442,12047`;
    paired `invalid argument to gimple call` at `fire_compiler.py:11241` (x4) and
    `myinterpreter.py:5266,9043,9052,12048` and `9366` (x4); `gimple_codegen.py:5696-5697`;
    missing `_clscell_*` members at `myinterpreter.py:1504-1507,2608,2634`. One extra
    diagnostic was first in this run's log: `__mgco_contextlib__run_word_Awaiter` not
    declared, in the generated `link_inline_module.cpp:374` — for a20n196 to confirm as
    same family or a new site; not bisected here (single-attempt scope spent).
  - Exact next steps once a20n196 lands, in order: (1) build a fresh from-tree binary
    with the gb30 memslot command above into a new absolute out dir (never a
    sibling/CAS binary); (2) part1 first — add the part2 ladder test per the part1
    doc's Done-when (same `SELFHOST_OUT` pattern as the funcs32 test), run the ladder
    twice, and run the four-pair `chain` (digits:acc, flatten:acc, flatten:items,
    sum_to:acc) all identical; (3) then this part —
    `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`
    passes, `probe` on funcs/32 reports `identical`, `chain <dir> digits:acc` shows all
    four steps equal; (4) delete this doc and the parent hard doc in the same commit and
    run `python3 tools/dangling_doc_refs.py --ratchet`. Resolve before that commit the
    doc's own contradiction: Goal says the parent test is removed with this part, Notes
    say it stays until part3 lands — Notes also say it still covers `params/21`, so keep
    the test file until part3 unless the landing round decides otherwise explicitly.
  - Not run, by lane scope: gate / bootstrap / native / full check.
- 2026-12-13 (a20n219 round 3; branch `work/a20n219-gir-selfhost-worklist-part9-pa`;
  base `89021f3c4`): reference half re-run fresh and green; binary half still
  blocked by `bugs/CODEGEN_selfhost_build_gcc_failures.md` (no landing Status
  in that doc at base; sibling part1's ladder test from a20n202 is present).
  No compiler code changed.
  - Reference: `test_gir_selfhost_worklist_part9_part2_ladder...test_reference_ladder`
    PASS (1 test, 3.2 s, exit 0); `python3 tools/pydiff.py
    tools/pydiff_corpus/funcs/32_recursion_accumulator.py` -> `1 programs: OK 1`,
    exit 0; `fire.py run` on funcs/32 matches CPython stdout byte-for-byte, both
    exit 0, no stderr; two `fire.py --dump-full` runs in a temp dir produce
    `cmp`-identical `.ci` (120,166 bytes, sha256 `46a7edcc...` prefix).
  - The named test without `SELFHOST_OUT`
    (`test_gir_selfhost_worklist_part9_funcs32`) FAILs only naming that unset
    variable, by design — the binary half not run, not a reference failure.
  - One permitted gb30 build attempt from this tree
    (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out dir>`,
    no nested memcap): exit 1, peak 17.9 GB, no `mojo_selfhost` produced, so
    neither the ladder binary half nor `probe`/`chain` was run (no
    sibling/CAS binary used). First real gcc errors verbatim (paths relative):
    `link_inline_module.cpp:374:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope`
    (the same site a20n199/a20n202 flagged);
    `mojo/backend_gimple/emit_nvidia.py:110:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_init'`;
    `:452:3` `_f8_finish` likewise; `:1389:10` `_f8_note_param` likewise plus
    `:1389:97: error: unexpected RHS for assignment before ';' token`;
    `:1456:10` `_f8_target_ctype` and `:1456:3` `_f8_check_store` implicit
    declarations; `:1478:3` `_f8_check_operation` likewise;
    `myinterpreter.py:9237:1: error: invalid types in conversion to integer` (x3),
    `:9288:1` likewise, `:11983:1` likewise (x2). The round-2
    `expected expression before '(' token` sites did not appear as real errors
    this run (remaining grep hits are echoed source lines). Whether the
    emit_nvidia `_f8_*` / conversion sites are the same CODEGEN family or a
    drifted/new one is for a20n196 to classify; not bisected here
    (single-attempt scope spent).
  - Exact next steps unchanged from a20n199's entry above once a20n196 lands:
    fresh gb30 build, part1 ladder (both halves) plus the four-pair `chain`,
    then this part's funcs32 `identical` test; only on observed `identical`
    delete this doc and the parent hard doc in the same commit with the
    dangling-refs ratchet clean (and keep the parent test until part3, per
    the contradiction noted above).
  - Not run, by lane scope: gate / bootstrap / native / full check.
- 2026-12-14 (a20n241 round 4; branch `work/a20n241-gir-selfhost-worklist-part9-pa`;
  base `cb29f79e2`): reference half re-run fresh and green; binary half still
  blocked by `bugs/CODEGEN_selfhost_build_gcc_failures.md`. At this base that
  doc's latest Status is a20n221's (emit_nvidia `_f8_*` base-class resolution,
  then the `(void *)` double conversion in `_declared_conversion`'s callers);
  no a20n237 landing is present in this tree. No compiler code changed this
  round (docs-only), so no stdlib/test_gimple verdict is owed.
  - Reference: `test_gir_selfhost_worklist_part9_part2_ladder...test_reference_ladder`
    PASS (1 test, ~3 s, exit 0); `python3 tools/pydiff.py
    tools/pydiff_corpus/funcs/32_recursion_accumulator.py` -> `1 programs: OK 1`,
    exit 0; `fire.py run` on funcs/32 matches CPython stdout byte-for-byte
    (73 bytes both, both exit 0, no stderr); two consecutive `fire.py
    --dump-full` runs of funcs/32 in temp dirs produce `cmp`-identical `.ci`
    (120,166 bytes, sha256 `f9052542...` prefix, both runs).
  - The named test without `SELFHOST_OUT`
    (`test_gir_selfhost_worklist_part9_funcs32`) FAILs only naming that unset
    variable, by design — the binary half not run, not a reference failure.
  - One permitted gb30 build attempt from this tree
    (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out dir>`,
    no nested memcap): exit 1, peak 17.9 GB, no `mojo_selfhost` produced, so
    neither the ladder binary half nor `probe`/`chain` was run (no
    sibling/CAS binary used). First real gcc errors verbatim (paths relative):
    `link_inline_module.cpp:376:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope`
    (drifted from round 3's `:374`; same site a20n199/a20n202/a20n219 flagged);
    `mojo/backend_gimple/emit_nvidia.py:110:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_init'`;
    `:452:3` `_f8_finish` likewise; `:1389:10` `_f8_note_param` likewise plus
    `:1389:97: error: unexpected RHS for assignment before ';' token`;
    `:1456:10` `_f8_target_ctype` and `:1456:3` `_f8_check_store` implicit
    declarations; `:1478:3` `_f8_check_operation` likewise;
    `myinterpreter.py:9237:1: error: invalid types in conversion to integer`
    (x3), `:9288:1` likewise, `:11983:1` likewise (x2). These are the same
    three loci a20n221 measured — no locus closed and no new locus at this
    base; the emit_nvidia locus is a20n237's to land. Not bisected here
    (single-attempt scope spent).
  - Exact next steps unchanged once the CODEGEN fix lands: fresh gb30 build,
    part1 ladder (both halves) plus the four-pair `chain`, then this part's
    funcs32 `identical` test; only on observed `identical` delete this doc
    and the parent hard doc in the same commit with the dangling-refs ratchet
    clean (and keep the parent test until part3, per the contradiction noted
    above).
  - Not run, by lane scope: gate / bootstrap / native / full check.
- 2026-12-14 (round 5; branch `work/bug-gir-selfhost-worklist-part9-part2-pa-2`;
  base `443d52136`, which includes a20n237's landing): reference half fresh
  green at the new base and now pinned in the named test; binary half still
  blocked by `bugs/CODEGEN_selfhost_build_gcc_failures.md` (claim held by the
  a20n253 lane; part1's ladder is claimed by its sibling lane). No compiler
  code changed this round, so no stdlib/test_gimple verdict is owed. No gb30
  self-host build was attempted this round (light-worker scope forbids it;
  it is the integrator's step below).
  - Blocker state at this base (CODEGEN doc's latest Status, a20n237 landed
    `443d52136`): the emit_nvidia `_f8_*` locus is gone. Remaining loci, in
    CODEGEN's own order: (1b) `ClosureLoader.gen` field/param typing in
    `mojo/middle/funcs_shared.py` (`:4050`, `:4066` conversions), (2) the
    `(void *)value` double conversion (`myinterpreter.py:9237` x3, `:9288`,
    `:11983` x2), (3) `link_inline_module.cpp:376`
    `__mgco_contextlib__run_word_Awaiter` not declared. None of these is in
    this part's claim; do not edit them from this lane.
  - Reference measurements at base (each under
    `tools/memslot.py --gb 8`): two `fire.py --dump-full` runs of funcs/32
    are `cmp`-identical (86,761 bytes; the second run carried
    `GMH_PARAM_CHAIN` for all four pairs, so the tracing does not perturb
    the dump); `fire.py run` stdout matches CPython's byte-for-byte (73
    bytes, both exit 0, no stderr — extra lines in the captured file are the
    memslot banner); `tools/pydiff.py` on funcs/32 -> `1 programs: OK 1`;
    `test_gir_selfhost_worklist_part9_part2` + `..._part1` 10/10 OK;
    part2-ladder `test_reference_ladder` + `..._part9_chain` 7/7 OK.
    Reference `PARAM-CHAIN` rows measured: `digits.acc container_obs=
    ['MojoList *'] noncontainer_obs=['n'] container_types='MojoList *'
    inferred='MojoList *'`; `flatten.acc` same but `noncontainer_obs=[]`;
    `flatten.items container_obs=['MojoList *'] noncontainer_obs=[]
    container_types=None inferred='int64_t'`; `sum_to.acc container_obs=[]
    noncontainer_obs=['n'] container_types=None inferred=None`.
  - Coverage landed this commit (the round's forward progress): the named
    test `test_gir_selfhost_worklist_part9_funcs32.py` gains
    `test_reference_param_chain_rows_and_dump_determinism`, pinning the four
    reference rows above (parsed with the probe's own `parse_param_chain`)
    plus two-run `.ci` byte-identity — the two reference facts every prior
    round re-measured by hand. It passes at base (1 test, OK). The full
    named test without `SELFHOST_OUT` now reports reference-ok +
    binary-FAIL naming only the unset variable, by design (same shape as
    part1's ladder test). This is a pin of existing reference behaviour
    (passes before and after, like part2's oracle), not a regression repro:
    no reference defect exists at this base.
  - Goal/Notes contradiction resolved in this commit: the parent test stays
    until part 3 lands; only this doc and the parent hard doc are deleted
    when this part lands.
  - Exact next steps for the integrator/next round, in order: (1) land the
    CODEGEN loci above (a20n253's claim) until a from-tree gb30 build
    produces `mojo_selfhost`:
    `python3 tools/memslot.py --gb 30 --minutes 120 --label <label> --
    python3 tools/selfhost_probe.py build <absolute out dir>` (never a
    sibling/CAS binary); (2) part1 first (sibling lane):
    `SELFHOST_OUT=<dir> python3 -m unittest
    test_gir_selfhost_worklist_part9_part2_ladder` (both halves) and
    `python3 tools/selfhost_probe.py chain <dir> digits:acc flatten:acc
    flatten:items sum_to:acc` all identical; (3) then this part:
    `SELFHOST_OUT=<dir> python3 -m unittest
    test_gir_selfhost_worklist_part9_funcs32` passes its binary half too,
    `probe` on funcs/32 reports `identical`; (4) only on that observed
    verdict, delete this doc and the parent hard doc in the same commit,
    run `python3 tools/dangling_doc_refs.py --ratchet` clean, and keep
    `test_gir_selfhost_worklist_part9.py` until part3.
  - Not run, by lane scope: gb30 self-host build, gate / bootstrap /
    native / full check, stdlib compile (no compiled-path code changed).
- 2026-12-14 (round 8; branch
  `work/bug-gir-selfhost-worklist-part9-part2-pa-4`; base `8b20f53b5`, pa-2's
  round-5 commit on `443d52136`): reference half fresh green; binary half
  still not run — no gb30 build this round (light-worker gb8 scope; the build
  is the integrator's step). No compiler code changed, so no
  stdlib/test_gimple verdict is owed. This doc and the parent hard doc are
  NOT deleted.
  - Ancestor/blocker state at this base (`git merge-base --is-ancestor`
    checked): the scan fix `b4c7e0669` and `0df15425b` are NOT ancestors of
    HEAD. The CODEGEN selfhost gcc-failures family that blocked rounds 1-5
    is fixed and deleted on master (`0df15425b`); the live blocker is the
    selfhost-build-regressed fleet confirmation (a20n320's claim — not this
    lane's to edit), whose latest master Status is the scan-fix landing with
    fleet green unreported. Rounds 6-7 on master (a20n303, a20n359) recorded
    the same gate from newer bases; this branch starts from pa-2's round-5
    commit and predates them, so the integrator's merge must keep master's
    round 6-7 entries ahead of this one.
  - Reference measurements at base (each under `tools/memslot.py --gb 8`):
    the round-5 pin
    `test_reference_param_chain_rows_and_dump_determinism` PASS; one
    `fire.py --dump-full` of funcs/32 exits 0 and writes an 87,940-byte
    `.ci` (sha256 `a0965b35...` prefix, this base); `tools/pydiff.py` on
    funcs/32 -> `1 programs: OK 1`; ladder-reference + part9_chain 7/7 OK.
    The full named test without `SELFHOST_OUT` reports reference-ok plus
    both binary tests FAIL naming only the unset variable, by design.
  - Coverage landed this commit (the round's forward progress):
    (1) the binary `chain` acceptance is now automated —
    `test_funcs32_chain_is_identical_on_the_selfhost_binary` runs
    `selfhost_probe.py chain` for all four pairs through the real binary
    and asserts rc 0 plus four `all four steps identical` verdicts;
    previously only the canned parser tests in
    `test_gir_selfhost_worklist_part9_chain.py` and a manual CLI existed.
    (2) missing-binary guard: before, `SELFHOST_OUT=<dir with no
    mojo_selfhost>` made the probe test fail with the probe tool's
    `FileNotFoundError` traceback (`probe()`, unlike `chain_main`, does not
    check the binary exists); both binary tests now fail cleanly naming
    the looked-for path through the shared `_required_selfhost_out`
    helper (the ladder test's contract). After: an empty-dir run is
    reference-ok plus two clean FAILs naming the path, no tool traceback.
    Honest scope: binary-half scaffolding/pins, not a reference-defect
    repro — the reference test passed before and after.
  - Exact next steps once fleet green is reported on master, unchanged:
    fresh gb30 build from a tree containing the scan fix (absolute out
    dir, no sibling/CAS binary); part1 ladder both halves plus the
    four-pair `chain` all identical; then
    `SELFHOST_OUT=<dir> python3 -m unittest
    test_gir_selfhost_worklist_part9_funcs32` passes its binary halves
    (probe and chain) too; only on that observed verdict delete this doc
    and the parent hard doc in the same commit, with the citation repairs
    mapped in round 6 (part1 sibling doc, hard README row, doc-refs
    regression pin that opens this doc), the dangling-refs ratchet at
    zero new, and the parent test kept until part3.
  - Not run, by lane scope: gb30 self-host build, gate / bootstrap /
    native / full check, stdlib compile (no compiled-path code changed).
- 2026-12-14 (round 9; branch `work/bug-gir-selfhost-worklist-part9-part2-pa-2`;
  base `745d2b138`, which is behind master): no code change. Blocker state
  corrected: the CODEGEN gcc blocker this doc cited is gone on master —
  `5ae9222ed` / `879acb224` record a from-tree gb30 `mojo_selfhost` build exit 0
  with zero gcc `.ci` errors, and the CODEGEN doc is deleted. So the binary
  half is no longer blocked by a compiler defect; it is blocked only on the
  heavy step, the from-tree build plus `probe`/`chain` on funcs/32, which
  light-worker scope does not allow.
  - Measured here (`tools/memslot.py --gb 8`): `python3 -m unittest
    test_gir_selfhost_worklist_part9_funcs32` -> 3 tests, reference test OK,
    and both binary tests FAIL naming only the unset `SELFHOST_OUT`, by design.
  - Not verified on master: `probe` on funcs/32 and the four-pair `chain` have
    NOT been run against a master binary. master's green build measured only
    `m1.mojo` identical, so the funcs32 `identical` verdict is still owed.
  - Exact next step, unchanged in order: on master, `python3
    tools/memslot.py --gb 30 --minutes 120 --label <label> --
    python3 tools/selfhost_probe.py build <absolute out dir>`; then part1 ladder
    both halves and the four-pair `chain`; then this part's funcs32 binary
    halves. Only on an observed `identical` delete this doc and
    `bugs/hard/GIR_selfhost_worklist-part9-part2.md` in one commit, run the
    dangling-refs ratchet, and keep `test_gir_selfhost_worklist_part9.py` until
    part3.
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full check,
    stdlib compile (no compiled-path code changed).
- 2026-12-14 (round 10; branch `work/bug-gir-selfhost-worklist-part9-part2-pa-4`,
  inherited base `443d52136`): REAL PARTIAL FIX landed at the compiled-compiler
  divergence that makes `funcs/32` DIFFERENT. The doc stays open only for the
  from-tree binary rebuild/probe; no doc deleted.
  - Measured with the existing binaries (no build run; gb8 memslot only):
    (a) the available master-ish `a20n381-selfhost` binary (from `8e2ccbae4`,
    which predates the gir-fix merge) crashes on funcs/32 with `IndexError` in
    `Summarizer.resolve_name` — the `_Mod.names` / list-field collision already
    fixed on master by `a53b82ebb`/`d4fd6c6e8`, both absent from this branch;
    (b) the gir-fix `mojoc153` binary (06:42, includes those fixes) compiles
    funcs/32 rc=0 but its `.ci` DIFFERS from the reference. The diff is one
    lowering choice in `flatten`'s dict arm: reference emits the key as
    `void *` then `int64_t` word (`_shadow1_x = _t60`), `mojoc153` emits
    `_shadow1_x = (char *) _t58;` (all later differences are temp numbering
    downstream of the two missing casts).
  - Root cause: `_ldm_get_lookup` (`mojo/backend_gimple/emit_methods.py`)
    widened a `dict.get(k, 'char *')` result to `char *` when the value domain
    was non-string, and passed the HIT word through `mojo_cstr_or_int_str`.
    For a non-scalar pointer/struct value domain (the compiler's own
    `gen.var_types.get(var, 'char *')` in `_gen_for_dict`, whose values are
    interned `Type` objects) that runtime call stringifies the object pointer
    to its decimal address, so `_elem_name` in the compiled compiler sees text
    instead of the `Type` and `TypeLattice.is_word(vt)` is False: the compiled
    compiler picks the wrong dict-arm cast and emits `(char *) _t58` into an
    `int64_t` variable. Fix: only scalar/word value domains take the
    `mojo_cstr_or_int_str` path; non-scalar pointer/struct domains keep the raw
    pointer bits through a two-step `void *` cast (same rule for a pointer
    default beside a scalar/unknown domain). No change to the reference path's
    semantics.
  - Regression pin (fails before, passes after):
    `test_dict_get_list_pop_free_fresh_receiver.py::test_get_preserves_struct_pointer_value_with_string_default`.
    Before: prints `4305785520` / `False` (the `Type('int64_t')` object pointer
    as decimal text). After: prints `int64_t` / `True`. The full file (10
    tests, including the linked dict.get/pop runtime test) PASS under
    `tools/memslot.py --gb 8`.
  - Reference half unchanged: `fire.py --dump-full` on funcs/32 `cmp`-identical
    before/after (81,259 bytes in this working dir), and
    `Funcs32Selfhost.test_reference_param_chain_rows_and_dump_determinism`
    PASS under gb8. No stdlib compile/test_gimple run here (integrator gates
    after landing); this is a compiled-path change so stdlib compile is owed.
  - Exact next steps for the integrator, in order: rebuild from a tree with
    this fix (gb30 `selfhost_probe.py build`, absolute out dir); confirm
    `probe` on funcs/32 reports `identical` (the lowering fix should remove the
    only semantic diff, leaving the two new word casts); run
    `SELFHOST_OUT=<dir> python3 -m unittest
    test_gir_selfhost_worklist_part9_funcs32`; on observed `identical` delete
    this doc and `bugs/hard/GIR_selfhost_worklist-part9-part2.md` in one commit,
    run `python3 tools/dangling_doc_refs.py --ratchet`, and keep the parent
    `test_gir_selfhost_worklist_part9.py` until part3 lands.
  - Residual (not fixed, noted for the same lowering family): a `dict.get(k,
    'char *')` on a dict whose value domain is a scalar `int64_t` WORD that
    actually holds a struct pointer still goes through `mojo_cstr_or_int_str`
    and stringifies that pointer (repro: `pick(d, k): return d.get(k, 'char *')`
    with `d` a function parameter; the known-word path cannot distinguish an
    int from an object pointer and the int-with-string-default tests rely on
    the conversion). The funcs32 path uses a non-scalar pointer value domain,
    which this round fixed.
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full check,
    stdlib compile.
- 2026-12-14 (round 11; branch `work/bug-gir-selfhost-worklist-part9-part2-pa`,
  starting from the inherited 4 commits ending at `0fc65ce45`): corrected the
  round-10 scalar classification in `_ldm_get_lookup` and pinned the regression;
  binary half still owed (no gb30 build this round — light-worker gb8 scope).
  Doc stays; nothing deleted.
  - Round-10 flaw found and fixed: the HIT arm enumerated scalar predicates
    (`_val_scalar`) and the DEFAULT arm tested `not _dflt_scalar`; both omit
    scalar spellings outside `int64_t`/`bool`/`double` (e.g. `int32_t`,
    `uint64_t`, `ssize_t`, `long`). A str-valued dict with an `Int32` default
    above `0xffff` therefore cast the integer bits to `void *` and `print`
    dereferenced the address: `{'a':'x'}.get('z', g())` (g -> Int32 1234567)
    exited 139 before this round, while `d.get('a', g())` printed `x` only
    because the hit path was not taken. Fix: both arms now detect the
    pointer/struct domain positively with `TypeLattice.is_pointer(ty)` (the
    single `*`-spelling test) and preserve raw pointer bits only there; every
    scalar spelling keeps the `mojo_cstr_or_int_str` text conversion. The
    funcs/32 `var_types` domain is `Type *`, so the pointer-preserving path
    that rounds 10's root-cause analysis needs is unchanged.
  - New regression test (fails before this round, passes after):
    `test_dict_get_list_pop_free_fresh_receiver.py::test_get_str_dict_keeps_scalar_alias_default_as_text`
    (prints `x` / `1234567`). Full file 11 tests PASS under
    `tools/memslot.py --gb 8 --label dictget -- python3 -m pytest
    test_dict_get_list_pop_free_fresh_receiver.py -q` (4.80 s). Reference pin
    `test_gir_selfhost_worklist_part9_funcs32.Funcs32Selfhost.test_reference_param_chain_rows_and_dump_determinism`
    PASS under gb8 (0.375 s).
  - Named Done-when test with `SELFHOST_OUT` unset still reports reference ok
    plus the two binary tests failing cleanly naming only the unset variable,
    by design; its binary half needs the from-tree rebuild.
  - Exact next steps unchanged: from a tree with this fix, gb30 build
    (`tools/memslot.py --gb 30 --minutes 120 --label <label> --
    python3 tools/selfhost_probe.py build <absolute out dir>`), then
    `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`
    (probe `identical` plus four-pair `chain`), and only on observed
    `identical` delete this doc and `bugs/hard/GIR_selfhost_worklist-part9-part2.md`
    in one commit, run `python3 tools/dangling_doc_refs.py --ratchet`, keep the
    parent `test_gir_selfhost_worklist_part9.py` until part3.
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full check,
    stdlib compile (compiled-path change, so stdlib compile is owed to the
    integrator).
- 2026-12-14 (round 12; branch `work/bug-gir-selfhost-worklist-part9-part2-pa-2`,
  starting from the inherited 5 commits ending at `e432b71a7`): completed the
  `dict.get` pointer-preservation fix across the cross-call dict-value
  contract; binary half still owed (no gb30 build this round — light-worker
  gb8 scope). Doc stays; nothing deleted.
  - Residual from round 10 fixed: a dict built as `d = {}; d[k] = SomeStruct()`
    and passed to a callee (`def pick(d, k): return d.get(k, 'char *')`) kept
    the empty-literal `int64_t` storage marker in `_scan_container_elems`'s
    cross-call dict-value map (`dict_val.setdefault(v, vt)`), so the callee
    parameter was recorded as known `int64_t` and the round-10 pointer arm
    did not fire: the struct pointer still went through
    `mojo_cstr_or_int_str` and printed as its decimal address. Fix in
    `mojo/middle/infra_infer.py` mirrors `_join_dict_store`'s rule that an
    `int64_t` marker is not evidence against a struct-pointer store: a
    pointer `vt` now replaces an already-default `int64_t` entry.
  - New regression test (fails before, passes after):
    `test_dict_get_list_pop_free_fresh_receiver.py::test_get_preserves_struct_pointer_through_dict_parameter_with_string_default`
    (prints `int64_t` / `True`; before the fix the same source printed the
    pointer decimal / `False`). Full file 12 tests PASS under
    `tools/memslot.py --gb 8 --label dictget -- python3 -m pytest
    test_dict_get_list_pop_free_fresh_receiver.py -q` (8.85 s).
    `test_dict_mixed_join.py` 6/6 PASS under gb8; reference pin
    `test_gir_selfhost_worklist_part9_funcs32.Funcs32Selfhost.test_reference_param_chain_rows_and_dump_determinism`
    PASS under gb8.
  - Named Done-when test with `SELFHOST_OUT` unset still reports reference ok
    plus the two binary tests failing cleanly naming only the unset variable,
    by design; its binary half still needs the from-tree rebuild.
  - Exact next steps unchanged: from a tree with these fixes, gb30 build
    (`tools/memslot.py --gb 30 --minutes 120 --label <label> --
    python3 tools/selfhost_probe.py build <absolute out dir>`), then
    `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`
    (probe `identical` plus four-pair `chain`), and only on observed
    `identical` delete this doc and `bugs/hard/GIR_selfhost_worklist-part9-part2.md`
    in one commit, run `python3 tools/dangling_doc_refs.py --ratchet`, keep the
    parent `test_gir_selfhost_worklist_part9.py` until part3.
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full check,
    stdlib compile (compiled-path change, so stdlib compile is owed to the
    integrator).
