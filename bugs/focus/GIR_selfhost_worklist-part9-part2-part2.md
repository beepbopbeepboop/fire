# GIR self-host worklist part 9 part 2 part 2: funcs/32 probe reports identical on the self-hosted binary, and the hard doc is retired

Split from `bugs/focus/GIR_selfhost_worklist-part9-part2.md` (hard). The `digits:acc` parameter chain
is already measured identical on the self-hosted binary (no step differs), so no compiler change is
expected here. What remains is the binary-level verdict, and then deleting the parent part doc.

## Goal

`tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/funcs/32_recursion_accumulator.py` reports
`identical` on the self-hosted binary built from master, with the chain still identical. Once that
holds, the parent part doc and its parent test are removed in the same commit.

## Acceptance

- `probe` on funcs/32 reports `identical` (no `DIFFERENT` line, no stderr error).
- `chain <dir> digits:acc` shows all four steps equal on both sides.
- The reference output for funcs/32 is byte-identical before and after (`cmp` of `fire.py --dump-full`
  output), so the reference path is untouched.
- The original hard doc `bugs/focus/GIR_selfhost_worklist-part9-part2.md` is deleted when this part
  lands, with `python3 tools/dangling_doc_refs.py --ratchet` clean in the same commit.

## Done when

`SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32` passes
(this is the existing test that names the variable when it is unset).

The binary comes from part 1's build step, so this part runs after part 1 has passed. The probe
itself is seconds once the binary exists.

## Notes

- Depends on the divmod / unknown-declaration ladder part (the ladder must pass first; a crash
  in the ladder is a crash here). That ladder part closed 2026-12-14 (a20n409 lane, closing
  commit `17c44e500`): both
  ladder halves pass on a from-tree gb30 binary, the four-pair chain is identical, and the
  funcs/32 probe reports `identical`.
- If `probe` still reports `DIFFERENT` after part 1 passes, read the diff lines before changing
  anything. The chain is the first place to look, and the parameter steps are not the suspects.
- The parent `test_gir_selfhost_worklist_part9.py` covers `params/21` too. It stays until
  `bugs/focus/GIR_selfhost_worklist-part9-part3.md` also lands.

## Status

- 2026-12-13 (a20n199; branch `work/a20n199-gir-selfhost-worklist-part9-pa`; base
  `773783934`): reference half fresh green; binary half unrun — blocked by
  `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`, whose fix a20n196 owns. No compiler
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
  blocked by `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` (no landing Status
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
  blocked by `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`. At this base that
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
- 2026-12-14 (a20n289 round 5; branch `work/a20n289-gir-selfhost-worklist-part9-pa`;
  base `96baa8f2d`): reference half re-run fresh and green; binary half still
  blocked by the CODEGEN selfhost gcc failures doc (no absolute paths here).
  At this base that doc's latest Status is a20n237's (emit_nvidia `_f8_*`
  landed `c07ef39f6`; funcs_shared ClosureLoader typing named next); the
  a20n253 funcs_shared fix (`0df15425b`) is not an ancestor of this tree.
  No compiler code changed this round (docs-only), so no
  stdlib/test_gimple verdict is owed.
  - Reference: `test_gir_selfhost_worklist_part9_part2_ladder...test_reference_ladder`
    PASS (1 test, 4.085 s, exit 0); `python3 tools/pydiff.py
    tools/pydiff_corpus/funcs/32_recursion_accumulator.py` -> `1 programs: OK 1`,
    exit 0; `fire.py run` on funcs/32 matches CPython stdout byte-for-byte
    (`cmp` clean, 73 bytes both, both exit 0, no stderr); two consecutive
    `fire.py --dump-full` runs of funcs/32 in temp dirs produce
    `cmp`-identical `.ci` (120,166 bytes, sha256 `e3859bd4...` prefix, both runs).
  - The named test without `SELFHOST_OUT`
    (`test_gir_selfhost_worklist_part9_funcs32`) FAILs only naming that unset
    variable, by design — the binary half not run, not a reference failure.
  - One permitted gb30 build attempt from this tree
    (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out dir>`,
    no nested memcap beyond memslot's own, flags never used as the out dir):
    exit 1, peak 19.4 GB, no `mojo_selfhost` produced (out dir empty), so
    neither the ladder binary half nor `probe`/`chain` was run (no
    sibling/CAS binary used). 136 real gcc error lines (echoed source lines
    excluded). First real gcc errors verbatim (paths relative):
    `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0'`;
    `:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast`;
    `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'`;
    `:4893:10` `mojo_middle_resolve_shared__is_none_literal_9f63a2` implicit likewise;
    `mojo/backend_gimple/emit_stmts.py:937:12` `..._emit_exprs__const_int_fold_text_ba2192` implicit likewise;
    `:1846:11` `..._emit_methods__is_frame_expr_ba2192` implicit likewise;
    `mojo/backend_gimple/module_gen.py:8084:12` `..._emit_funcs__imported_def_pts_74ddf0` implicit likewise.
    By file: module_gen 61, emit_stmts 44, methods_shared 10, emit_methods 7,
    emit_resolve 5, emit_funcs 5, cpp_core 2, funcs_shared 2 (33 implicit
    declarations, 67 pointer-from-int assignments, plus conflicting-types
    lines where a definition is emitted under another module's name, e.g.
    `emit_funcs.py:4883` defining `..._emit_exprs__const_int_fold_text_...`
    and `methods_shared.py:1153` conflicting-types for
    `mojo_middle_resolve_shared__is_none_literal_9f63a2`).
  - Locus comparison vs round 4: the emit_nvidia `_f8_*` family is absent
    (a20n237's landing is an ancestor here, as measured); the round-4
    `myinterpreter.py:9237/9288/11983` "invalid types in conversion to
    integer" errors are absent as errors this run (only unused-but-set
    warnings at those lines) and no `link_inline_module.cpp:376`
    `__mgco_contextlib__run_word_Awaiter` error line appears (only echoed
    source mentions) — for the CODEGEN owner to confirm as closed vs masked
    by this run's earlier `.ci` failure; `funcs_shared.py:4050:1: error:
    non-trivial conversion in 'var_decl'` and `:4066:1` in `component_ref`
    are unchanged (a20n253's locus 1b). The widened implicit/conflicting
    family above is new-or-unmasked at this base relative to round 4's
    eight lines. Not bisected here (single-attempt scope spent).
  - Exact next steps unchanged once the CODEGEN fix lands: fresh gb30 build,
    part1 ladder (both halves) plus the four-pair `chain`, then this part's
    funcs32 `identical` test; only on observed `identical` delete this doc
    and the parent hard doc in the same commit with the dangling-refs ratchet
    clean (and keep the parent test until part3, per the contradiction noted
    above).
  - Not run, by lane scope: gate / bootstrap / native / full check.
- 2026-12-14 (a20n303 round 6; branch `work/a20n303-gir-selfhost-worklist-part9-pa`;
  base `4de5eec93`): reference half re-run fresh and green; binary half still
  blocked — a fresh gb30 build from this tree is RED at this base, so the
  ladder binary half, the four-pair `chain`, and the funcs32 probe were not
  run (no sibling/CAS binary used), and this doc plus the parent hard doc
  are NOT deleted. No compiler code changed this round (docs-only), so no
  stdlib/test_gimple verdict is owed.
  - Ancestor state verified at base: fix `0df15425b` and its landing
    `879acb224` are ancestors of HEAD. The a20n304 scan fix `b4c7e0669`
    (present on the master tip refs, absent from this tree) is NOT an
    ancestor of HEAD. The green-build measurement taken at the
    `879acb224` baseline therefore does not reproduce from this tree.
  - Reference: `test_gir_selfhost_worklist_part9_part2_ladder...test_reference_ladder`
    PASS (1 test, 1.849 s, exit 0); `python3 tools/pydiff.py
    tools/pydiff_corpus/funcs/32_recursion_accumulator.py` -> `1 programs: OK 1`,
    exit 0. The named test with `SELFHOST_OUT` unset still FAILs only naming
    that variable, by design — the binary half not run, not a reference failure.
  - Build attempts from this tree (gb30, absolute out dir, no nested memcap
    beyond memslot's own, flags never used as the out dir): attempt 1, the
    prescribed 60-minute form, was killed by the tool's 3600 s timeout
    mid-compile after admission (memcap reported signal 15 and NOT accounted
    — no peak, no verdict taken from it). Attempt 2, the 120-minute
    under-load form with everything else identical: exit 1, peak 19.4 GB
    under the 30 GB ceiling, no `mojo_selfhost` produced (out dir empty).
    Generation again began with the emit_calls refusal (twice):
    `'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound
    to a container or pointer value ... cannot also hold a value of another
    C type; ... refused`, followed by `Compilation failed: module_aliases.py`.
  - 134 strict gcc error lines (echoed source lines excluded). First real
    gcc errors verbatim (paths relative):
    `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0'`;
    `:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast`;
    `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'?`;
    `:4893:10` `mojo_middle_resolve_shared__is_none_literal_9f63a2` implicit likewise;
    `mojo/backend_gimple/emit_stmts.py:937:12` `..._emit_exprs__const_int_fold_text_ba2192` implicit likewise;
    `:1846:11` `..._emit_methods__is_frame_expr_ba2192` implicit likewise.
    By file: module_gen 61, emit_stmts 44, methods_shared 10, emit_methods 7,
    emit_resolve 5, emit_funcs 5, cpp_core 2.
  - Locus comparison vs round 5: per-file counts are identical except
    funcs_shared drops from 2 strict errors to 0 (the `0df15425b` locus is
    closed at this base); the implicit/conflicting cross-module family and
    the emit_calls `full_arg_pairs` refusal head are unchanged. This is the
    post-`879acb224` regression window the a20n304 lane owns (`b4c7e0669`
    scan fix named above, not in this tree); not cherry-picked or bisected
    here (docs-only slice; the build-red path is the prescribed outcome).
  - Ratchet at base, unchanged by this round: one pre-existing over-baseline
    file (the part4-part3 sibling doc citing the deleted CODEGEN selfhost
    doc) — zero new citations from this round; nothing here cites that
    deleted doc by path.
  - Exact next steps once a tree containing `b4c7e0669` (integrator rebase/
    landing) is in hand: fresh gb30 build from that tree, part1 ladder both
    halves plus the four-pair `chain` (digits:acc, flatten:acc,
    flatten:items, sum_to:acc) all identical, then this part's funcs32
    `identical` test; only on observed `identical` delete this doc and the
    parent hard doc in the same commit, with the citation repairs mapped
    this round (part1 sibling doc, hard README row, doc-refs regression pin
    that opens this doc) and the dangling-refs ratchet at zero new (keep the
    parent test until part3, per the contradiction noted above).
  - Not run, by lane scope: gate / bootstrap / native / full check.
- 2026-12-14 (a20n359 round 7; branch `work/a20n359-gir-selfhost-worklist-part9-pa`;
  tree `1dde2c371`, master `40384198f`): reference half re-run fresh and green;
  binary half not run — no gb30 build this round, gated as below. No compiler
  code changed (docs-only), so no stdlib/test_gimple verdict is owed.
  - Ancestor state verified: scan fix `b4c7e0669` and its landing `237042a19`
    are ancestors of HEAD (round 6's tree at `4de5eec93` lacked both, so its
    red build does not measure this tree); master is 2 commits ahead of this
    tree.
  - Regression gate: the selfhost-build-regressed doc at master still reports
    its fleet confirmation pending (latest Status is the scan-fix landing
    round; no fleet-green report), and the fleet-confirmation lane's branch
    tip is still `237042a19` with no landing beyond it. This round's scope
    permits the gb30 build only on a reported fleet green and forbids
    duplicating a sibling confirmation on a near-current tree, so no build
    was attempted and no ladder-binary / `chain` / `probe` verdict is claimed
    (no sibling/CAS binary used). Latest fleet-form errors on record remain
    the pre-scan-fix family at base `828400795`, first diagnostic verbatim
    (clause): `'full_arg_pairs' (in _lower_outer_closure_call, line 13455):
    a name bound to a container or pointer value ... cannot also hold a value
    of another C type; ... refused`, followed by `Compilation failed:
    module_aliases.py` — recorded there, NOT re-measured this round and
    stale-base for this tree.
  - Cheap scan-fix check at this base (new this round): per-module dump of
    `mojo/backend_gimple/emit_calls.py` under a gb8 memslot exits 0, produces
    a 41,509,021-byte `.ci`, stderr empty — the `full_arg_pairs` refusal does
    not reproduce per-module on this tree. Per-module clean is not fleet
    green; fleet-form behaviour remains the confirmation lane's to report.
  - Reference: `test_gir_selfhost_worklist_part9_part2_ladder...test_reference_ladder`
    PASS (1 test, 1.842 s, exit 0); `python3 tools/pydiff.py
    tools/pydiff_corpus/funcs/32_recursion_accumulator.py` -> `1 programs: OK 1`,
    exit 0; `fire.py run` on funcs/32 matches CPython stdout byte-for-byte
    (`cmp` clean, 73 bytes both, both exit 0, no stderr); two consecutive
    `fire.py --dump-full` runs of funcs/32 in temp dirs produce `cmp`-identical
    `.ci` (120,167 bytes, sha256 `00388dab...` prefix, both runs). The named
    funcs32 test with `SELFHOST_OUT` unset still FAILs only naming that
    variable, by design — the binary half not run, not a reference failure.
  - Ratchet at base, unchanged by this round: exit 0 (`--ratchet`: no file
    gained a citation of a deleted doc; all counts at or below baseline);
    nothing here cites any deleted doc by path.
  - Exact next steps once fleet green is reported on master: fresh gb30 build
    from that tree (absolute out dir, no nested memcap beyond memslot's own,
    flags never used as the out dir; 120-minute form under load), part1 ladder
    both halves plus the four-pair `chain` (digits:acc, flatten:acc,
    flatten:items, sum_to:acc) all identical, then this part's funcs32
    `identical` test; only on observed `identical` delete this doc and the
    parent hard doc in the same commit, with the citation repairs mapped in
    round 6 (part1 sibling doc, hard README row, doc-refs regression pin that
    opens this doc) and the dangling-refs ratchet at zero new (keep the parent
    test until part3, per the contradiction noted above, unless the landing
    round decides otherwise explicitly). This doc and the parent hard doc are
    NOT deleted this round.
  - Not run, by lane scope: gate / bootstrap / native / full check; and no
    gb30 build (gate above).
- 2026-12-14 (a20n409, ladder-part closure): the divmod / unknown-declaration
  ladder part this part depends on closed on a from-tree gb30/240 binary
  built in that lane (both ladder halves PASS, four-pair `chain` identical,
  funcs/32 `probe` observed `identical (0 diff lines)`, `suite.py stdlib`
  exit 0). This part's own Done-when test run remains this lane's to do, so
  this doc is NOT deleted by that round; only its Depends citation above is
  rewritten (naming the ladder crash class, not the deleted ladder doc).
- 2026-12-14 (landing round for branch `work/bug-gir-selfhost-worklist-part9-part2-pa-2`,
  tip `e64f08518`): LAND — the branch's code and tests are landed on master;
  this doc stays open only for the binary verdict below.
  - Assessment against today's master (462 commits past the branch's base):
    master solves none of this differently. `_ldm_get_lookup` on master still
    routed a pointer-domain hit through `mojo_cstr_or_int_str`, the
    `_scan_container_elems` cross-call scan still kept the empty-literal
    `int64_t` default over a later struct-pointer store, the three
    `dict.get` regression tests were absent, and the funcs/32 test still had
    only its probe half. The code and test hunks therefore auto-merged
    cleanly; the sole conflict was this doc's path (master's reorg moved it
    here), resolved by keeping this file and recording the branch's rounds
    10-12 here instead of its stale pre-reorg copy.
  - Fail-before measured on master with only the branch's test files added
    (gb8 memslot): `test_get_preserves_struct_pointer_value_with_string_default`
    and `test_get_preserves_struct_pointer_through_dict_parameter_with_string_default`
    FAIL printing the object pointer's decimal address / `False`; the
    scalar-alias guard test passes (it guards the fix's other side); the
    funcs/32 reference pin passes, so its expected `PARAM-CHAIN` rows are
    unchanged on master.
  - Pass-after measured with the landed code (gb8 memslot):
    `test_dict_get_list_pop_free_fresh_receiver.py` 12/12 PASS (the three new
    tests included); `test_dict_mixed_join.py` 6/6 PASS;
    `test_reference_param_chain_rows_and_dump_determinism` PASS. The named
    funcs/32 test without `SELFHOST_OUT` reports reference ok plus the two
    binary halves failing cleanly naming only the unset variable, by design.
  - Still owed, unchanged: the integrator's fresh gb30 self-host build from a
    tree containing this landing, then part1 ladder both halves, the
    four-pair `chain` all identical, and this part's funcs/32 `identical`
    probe. Only on that observed verdict are this doc and the parent part
    doc (`bugs/focus/GIR_selfhost_worklist-part9-part2.md`) deleted in one
    commit with the dangling-refs ratchet clean, keeping
    `test_gir_selfhost_worklist_part9.py` until part3 lands. Stdlib compile
    is owed to the integrator's gate (compiled-path change in
    `mojo/backend_gimple/emit_methods.py` and `mojo/middle/infra_infer.py`).
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full
    check, stdlib compile.
- 2026-12-14 (re-verification round for the landing branch
  `work/bug-mid-land-gir-selfhost-worklist-part9`, landing tip `a07cd5027`,
  assessed against master `67fc32cb8` — 35 commits past the landing's merge
  base `84aabc315`): the LAND decision stands; nothing on master solved this
  differently, and no further light-worker step remains.
  - Region state: master's 35 new commits touch
    `mojo/backend_gimple/emit_methods.py` only at the bound-method-value class
    tag (~line 831) and the os.path dotted-receiver arm (~line 5614); the
    `_ldm_get_lookup` char*-result block is byte-identical to the landing's
    base, and `mojo/middle/infra_infer.py` is untouched, so both the defect
    and the fix's context are unchanged. `tools/selfhost_probe.py`,
    `tools/memslot.py`, `tools/dangling_doc_refs.py` and `tools/pydiff.py`
    are untouched too. A read-only merge check (`git merge-tree --write-tree
    master HEAD`) merges both code files and both test files cleanly; the only
    conflicts are the two docs named under merge resolutions below.
  - Fail-before re-measured on master's exact `emit_methods.py` +
    `infra_infer.py` swapped into this tree (gb8 memslot):
    `test_get_preserves_struct_pointer_value_with_string_default` and
    `test_get_preserves_struct_pointer_through_dict_parameter_with_string_default`
    FAIL printing the object pointer's decimal address (`4343938176`) and
    `False`; the scalar-alias guard passes (it guards the fix's other side).
  - Pass-after re-measured on the branch tree (gb8 memslot):
    `python3 -m pytest test_dict_get_list_pop_free_fresh_receiver.py` 12/12
    PASS — this is the named quick test for the fix (it fails before, passes
    after; the LAND doc named no quick test of its own);
    `python3 test_dict_mixed_join.py` 6/6 PASS (0 failures);
    `test_reference_param_chain_rows_and_dump_determinism` OK — the funcs/32
    reference PARAM-CHAIN rows are unchanged on master.
  - Merge resolutions owed to the integrator (the branch cannot pre-resolve a
    rename it never saw): (1) the LAND doc, stem
    LAND-gir-selfhost-worklist-part9-part2-pa-2 (deleted) — the landing
    deleted its top-level bugs/ path and master moved that same file under
    bugs/mid/ after the base, so the merge reports a rename/delete CONFLICT;
    resolve it by `git rm` of the moved bugs/mid/ path in the merge commit
    (the merge's own conflict line names the exact path). The LAND decision is
    recorded in landing commit `a07cd5027` and the entries above; no file on
    master or on this branch cites the doc, so its deletion adds no dangling
    citation. (2) This doc — the landing's
    entry and master's a20n409 entry both append at EOF and master also
    rewrote the Depends bullet; this round carried master's current version
    into the branch file (a20n409's Notes rewrite and Status entry included,
    the landing record re-appended after it), so the content conflict resolves
    by taking the branch's side with nothing lost. Run
    `python3 tools/dangling_doc_refs.py --ratchet` in the merge commit.
  - Still owed, unchanged: the integrator's stdlib compile at the gate
    (compiled-path change in `mojo/backend_gimple/emit_methods.py` and
    `mojo/middle/infra_infer.py`), then a fresh gb30 self-host build from the
    merged tree and this part's named binary test
    `SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`.
    a20n409 observed the funcs/32 probe `identical` on its from-tree binary
    (built WITHOUT this fix), but this part's own Done-when test has not been
    run on a tree containing the fix. Only on that observed verdict are this
    doc and the parent part doc (`bugs/focus/GIR_selfhost_worklist-part9-part2.md`)
    deleted in one commit, keeping `test_gir_selfhost_worklist_part9.py`
    until part3 lands.
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full
    check, stdlib compile.
- 2026-12-14 (LAND round for branch
  `work/bug-mid-land-gir-selfhost-worklist-part9`, tip `3a43465c2`, merged
  into `work/bug-land-mid-land-gir-selfhost-worklist` against master
  `0f4fd130e` — 92 commits past the merge base `84aabc315`, same day): LAND
  executed; the merge resolutions the entry above owed are now discharged.
  - Assessment re-run against master `0f4fd130e`: master still solves none of
    this. `_ldm_get_lookup` has no pointer-domain arm (`is_pointer(val_type)`
    absent; hits still route through `mojo_cstr_or_int_str`),
    `_scan_container_elems` has no `_prev_dv` replacement for the
    empty-literal `int64_t` marker, the three `dict.get` regression tests are
    absent from `test_dict_get_list_pop_free_fresh_receiver.py`, and the
    funcs/32 test still has only its probe half. Not obsolete, not rewritten
    elsewhere.
  - Merge: `git merge` of the branch auto-merged both code files and both
    test files cleanly onto today's master (a read-only `git merge-tree`
    pre-check predicted exactly the two doc conflicts and nothing else).
    Resolutions: (1) rename/delete — `git rm` of the moved pa-2 LAND doc
    under `bugs/mid/`, as the entry above prescribed; (2) this doc's single
    EOF-append conflict — took the branch's side, which already carries
    master's a20n409 entry and Depends rewrite verbatim (verified: the
    merged file differs from master only by the appended
    landing/re-verification entries and this one). This round's LAND doc is
    deleted in the same merge commit, with the dangling-refs ratchet run
    there.
  - Fail-before re-measured fresh on master `0f4fd130e` with only the
    branch's two test files swapped in (gb8 memslot, restored after):
    `test_get_preserves_struct_pointer_value_with_string_default` and
    `test_get_preserves_struct_pointer_through_dict_parameter_with_string_default`
    FAIL printing decimal addresses (`4371184768` / `4319673472`) and `False`;
    the scalar-alias guard passes; the funcs/32 reference pin passes, so its
    expected `PARAM-CHAIN` rows are unchanged on today's master.
  - Pass-after measured on the merged tree (gb8 memslot):
    `test_dict_get_list_pop_free_fresh_receiver.py` 12/12 PASS (the three
    landed tests included); `test_dict_mixed_join.py` 6/6 PASS (0 failures);
    `test_reference_param_chain_rows_and_dump_determinism` OK.
  - Still owed, unchanged: the integrator's stdlib compile at the gate
    (compiled-path change in `mojo/backend_gimple/emit_methods.py` and
    `mojo/middle/infra_infer.py`), then a fresh gb30 self-host build from a
    tree containing this landing and this part's named binary test
    `SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`
    (the binary halves were not run here; by design they fail naming the
    unset `SELFHOST_OUT`). Only on that observed verdict are this doc and
    the parent part doc (`bugs/focus/GIR_selfhost_worklist-part9-part2.md`)
    deleted in one commit, keeping `test_gir_selfhost_worklist_part9.py`
    until part3 lands.
  - Not run, by lane scope: gb30 build, gate / bootstrap / native / full
    check, stdlib compile.
