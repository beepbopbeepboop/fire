#!/usr/bin/env python3
"""Regression for DOCS_dangling_doc_refs_ratchet_red_preexisting.

The root cause: dangling citations to deleted bug docs grow the corpus.
Fix: delete fixed docs; retarget remaining citations by symptom (commit
or bug name), not by deleted doc path. This pins that the doc-refs
ratchet does not gain new citations after the doc is removed.

Also pins the deletion of the closed 2026-11-11 make-check round doc
(SUITE_make_check_round_2026-11-11.md): every one of its six jobs was
fixed on master, and its one citation of a deleted doc (the
gate-formal-host-import-shapes.md that went away with its fix) put the
file over its 0 ratchet baseline. A closed round doc stays out of the
queue, so the round's close deletes it.
"""
import glob
import subprocess, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'tools'))
import dangling_refs_baseline  # noqa: E402 — after the sys.path line

HERE = os.path.dirname(os.path.abspath(__file__))

def test_ratchet_does_not_gain_after_doc_removal():
    """After deleting bugs/DOCS_dangling_doc_refs_ratchet_red_preexisting.md,
    the ratchet should be at or below the pre-deletion count, and the doc
    itself (which cited deleted docs) must not appear."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    # The ratchet exits 1 when files exceed their baseline; after removing
    # the doc we expect the count to drop (the doc itself was over baseline).
    stdout = result.stdout
    # The deleted doc should not be listed as over-baseline.
    assert 'bugs/DOCS_dangling_doc_refs_ratchet_red_preexisting.md' not in stdout, \
        f'deleted doc still over baseline: {stdout}'
    # It may still exit 1 because other files (other workers' claims) still
    # exceed their baselines; that is expected.

def test_doc_is_deleted():
    assert not os.path.exists(os.path.join(HERE, 'bugs', 'DOCS_dangling_doc_refs_ratchet_red_preexisting.md'))


def test_gate_doc_refs_ratchet_red_on_master_fixed():
    """The GATE_doc_refs_ratchet_red_on_master bug doc was deleted after baseline regenerated."""
    assert not os.path.exists(os.path.join(HERE, 'bugs', 'mid', 'GATE_doc_refs_ratchet_red_on_master.md'))
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, result.stdout + result.stderr


def test_gate_doc_refs_ratchet_red_other_lanes_is_retired():
    """The other-lanes doc-refs ratchet red report cited deleted formal docs
    in its own text, so its file was over its 0 ratchet ceiling; the other
    files it named are all at or below their baselines now. The report left
    the queue with this pin: the ratchet is green and a resurrection needs a
    new report rather than the same doc name. The stem is assembled so this
    file does not itself become a citation."""
    stem = 'GATE_doc_refs_ratchet_red_' + 'other_lanes'
    assert not os.path.exists(os.path.join(HERE, 'bugs', stem + '.md')), \
        'the other-lanes ratchet-red report is back in the queue after its fix'
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the other-lanes report was retired:\n' \
        f'{result.stdout}{result.stderr}'


def test_round_2026_11_11_doc_is_deleted():
    """The 2026-11-11 `make check` round report is closed: all six jobs were
    fixed on master, so the doc is deleted from the queue rather than left
    behind with a Status history (bugs/ is a queue of work, not an archive)."""
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'SUITE_make_check_round_2026-11-11.md'))


def test_round_2026_11_11_doc_not_over_ratchet_baseline():
    """The round doc's one citation of a deleted doc (the
    gate-formal-host-import-shapes.md that went away with its fix,
    5f7360ac0) put it over its 0 ratchet baseline. With the doc deleted the
    ratchet must not flag it. It may still exit 1 for other files (other
    workers' claims); that is expected and out of this test's scope."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert 'SUITE_make_check_round_2026-11-11.md' not in result.stdout, \
        f'closed round doc still over its ratchet baseline: {result.stdout}'


def test_two_preexisting_gains_are_pinned():
    """SUITE_doc_refs_ratchet_two_preexisting_gains (2026-11-13): the doc-refs
    ratchet was red on master for two pre-existing citation gains, neither
    caused by the lane that filed the bug —
      * the self-host closure GATE doc cited the deleted parse_module
        sig-table doc (CODEGEN_selfhost_sig_table_parse_module_recover, fixed
        in 32d9c79c7) by its `bugs/` path, and
      * bugs/hard/README.md kept the row of the deleted align-decorator doc
        (DIAGNOSTICS_align_decorator, whose three parts all landed) bare.
    The fix retargeted the GATE doc's citation at the bug and its fix commit,
    dropped the dead row, and deleted this bug's own doc, which cited the
    align-decorator doc in a sentence the bare walk could not skip. The GATE
    doc has since been fixed and deleted in its own commit (the self-host
    closure compiles and the gate job is green), so its half is pinned by
    absence: a restored copy would re-cite the sig-table doc again. This pins
    the ratchet green and keeps both files free of the deleted docs. The stems
    are assembled below without the suffix and never written through as one
    token: this file is a tracked .py, its ratchet budget is already used by
    the pins above, and a citation in it would be the regression this test
    exists to pin."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet still red after the two preexisting gains were fixed:\n' \
        f'{result.stdout}{result.stderr}'
    gate_doc = 'GATE_selfhost_closure_cannot_compile' + '.md'
    assert not os.path.exists(os.path.join(HERE, 'bugs', gate_doc)), \
        'the fixed GATE doc is back; it cited the deleted sig-table doc'
    align_doc = 'DIAGNOSTICS_align_decorator' + '.md'
    with open(os.path.join(HERE, 'bugs', 'hard', 'README.md'), encoding='utf-8') as f:
        assert align_doc not in f.read(), \
            'deleted align-decorator row back in the hard README'
    bug_doc = 'SUITE_doc_refs_ratchet_two_preexisting_gains' + '.md'
    assert not os.path.exists(os.path.join(HERE, 'bugs', bug_doc)), \
        'the bug doc for this ratchet red should be deleted with the fix'


def test_gate_doc_refs_red_on_master_is_retired():
    """The 2026-11-20 `gate-doc-refs` filing: the ratchet was red on master
    for one gain, `tools/test_integrate_probe_loop.py` naming a doc-shaped
    FIXTURE inside a mock. The name does not exist by construction, so it is
    the deliberate-fixture case the tool documents, and the ledger is the
    sanctioned place to say so. The fix (3783b2cf1) added that entry and the
    doc leaves the queue with it. This pins both halves: the entry stays, and
    the ratchet stays green. The doc name is assembled from its stem so this
    file does not itself become the next citation of the deleted doc."""
    assert dangling_refs_baseline.BASELINE.get(
        'tools/test_integrate_probe_loop.py', 0) >= 1, \
        'the deliberate mock fixture lost its ledger entry; the ratchet goes red'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the fixture entry landed:\n{result.stdout}{result.stderr}'


def test_gate_0751f8cb_gains_are_retargeted():
    """The 0751f8cb6b gate filing (first bad 1feecbc787): the ratchet was red
    for two gains, each a citation of a doc deleted with its fix —
      * a new bug doc filed while landing the maybe-none `+` guard named
        that guard's doc by its `bugs/` path in the same commit that
        deleted the doc with the fix (f0f7ed411), and
      * a bug doc filed in the 0751f8cb6b merge cited the row-less generic
        repr crash by bare stem; that crash's doc was deleted with its fix
        (5f82916cc) after the gate ran, stranding the citation.
    Both citations now name the bug and its fix commit instead of the
    deleted doc. Neither bug doc stays in the queue any more, and each
    left for its own reason, both legitimate: the first doc's own bug
    (the runtime-raised exception's class-name prefix in `str(e)`) was
    fixed on master, so that doc was deleted with its fix; and the second
    case's doc (the 2026-12-09 subscript-reads-through-a-static-accessor
    filing, the sibling of the row-less repr crash) was FIXED and deleted
    with its fix -- the fold-mark propagation (`fold_kinds_may_mix` in
    emit_infra.py, pinned by the extend_float_onto_rowless / spread_fresh
    / concat_mixed cases of test_container_subscript_static_kinds.py).
    The deleted filing's own text named the row-less crash by commit,
    never by stem, so its deletion strands no citation. With both halves
    gone with their fixes, no still-open doc remains for this pin to
    watch, and the cases tuple below is empty: what is left to pin is
    that the ratchet itself stays green."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 0751f8cb6b gains were retargeted:\n{result.stdout}{result.stderr}'
    # Empty: both docs this pin watched were deleted WITH their fixes
    # (the class-name-prefix bug on master, the extend-gained-row
    # subscript bug by the fold-mark propagation) -- see the docstring.
    # A still-open doc would re-enter here as a (stem, deleted_stem)
    # pair, its stems assembled so this file does not itself become the
    # next citation of the deleted doc it names.
    cases = ()
    for stem, deleted_stem in cases:
        rel = os.path.join(HERE, 'bugs', stem + '.md')
        assert os.path.exists(rel), \
            f'{stem} is gone; its bug is still open, so the citation ' \
            f'should have been retargeted, not the doc deleted'
        with open(rel, encoding='utf-8') as f:
            text = f.read()
        assert deleted_stem + '.md' not in text, \
            f'{stem} cites the deleted {deleted_stem} doc again'
        assert 'bugs/' + deleted_stem + '.md' not in text, \
            f'{stem} cites the deleted {deleted_stem} doc by path again'


def test_gate_34f0a6cb_gain_is_retargeted():
    """The 34f0a6cb84 gate filing (first bad f17e9ae71a, last good
    709a2ef119): the ratchet was red for one gain, a merge artefact. The
    tagged nested-tuple-slot fix deleted its bug doc and retargeted the
    citation in the generator-runner ledger's case-2 note, but the merge
    also combined in a newer revision of that ledger whose still-open
    section cited the same deleted doc by path — so the merged tree
    cited a doc the merge itself had deleted, and listed the fixed case
    as still open. The citation was retargeted to name the bug, its fix
    commit and its regression tests, and the case recorded landed; the
    ledger itself stayed in the queue because its last case
    (`cpp_fsutil_iter_files_walk_tree_glob_tree`) was still open, so
    deleting it to make the ratchet green was the shortcut this pin
    existed to refuse.

    That last case is now fixed (the kind-'p' str-box consumers:
    cpp isinstance / endswith / mojo_str) and the ledger is deleted with
    it, the way a fully fixed bug's doc leaves. No still-open doc remains
    for this pin to watch, so what is left to pin is that the ratchet
    stays green and that the ledger does not come back: a doc for a new
    generator-runner bug takes a new name, it does not resurrect this
    one. The ledger's name is assembled below so this file does not
    itself become a citation of the deleted doc."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 34f0a6cb84 gain was retargeted:\n{result.stdout}{result.stderr}'
    rel = os.path.join(HERE, 'bugs',
                       'SUITE_gimple_generator_runner_4_failing' + '.md')
    assert not os.path.exists(rel), \
        'the generator-runner ledger is back in the queue after its last ' \
        'open case was fixed; a new bug takes a new doc name'


def test_doc_refs_job_is_enabled():
    """Deleting the doc is only HALF the retirement: the gate filing at
    `0d832b8d39` also switched the job off with a `disabled=` marker, and a job
    that is registered and never run cannot report the ratchet green. The
    marker and the doc are the two halves of one state, so they must move
    together — `disabled_problems()` refuses an import where only one of them
    is left behind, and this pins the registration itself against a re-added
    marker on a doc that is back.

    No `expect=` either: the red this filing recorded was one file over its
    ceiling and that file was deleted with its own fix, so the job is green and
    an `expect=` would be a marker that forgives a real regression."""
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    spec = suite.REGISTRY['doc-refs']
    assert not spec.disabled, \
        f'doc-refs is switched off again (disabled={spec.disabled!r}); a ' \
        f'green ratchet is a job the gate has to run'
    assert not spec.expect, \
        f'doc-refs is marked known-failing again (expect={spec.expect!r})'


def test_ratchet_regress_file_is_registered_in_check():
    """This file's own retirement of the unregistered-file filing: it was
    in no bucket and named by no spec, so its pins only ran when a worker
    happened to run the file by hand, and two of them went stale with a
    FileNotFoundError that no gate noticed. The estate check excused it
    only through the `*regress*` family rule, which a registration
    supersedes by design. This pins the registration itself: the job
    exists, its command names this file, it is in `check` next to
    `doc-refs`, it carries no `disabled=`/`expect=` marker, and the
    finding doc has left the queue with the fix (its stem is assembled
    below so this file does not itself become a citation of it)."""
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    spec = suite.REGISTRY.get('doc-refs-ratchet-regress')
    assert spec is not None, \
        'test_doc_refs_ratchet_regress.py is named by no suite spec; ' \
        'its pins run only by hand and go stale silently'
    assert 'test_doc_refs_ratchet_regress.py' in \
        [os.path.basename(str(c)) for c in spec.cmd], \
        f'doc-refs-ratchet-regress runs {spec.cmd!r}, not this file'
    assert not spec.disabled, \
        f'doc-refs-ratchet-regress is switched off (disabled={spec.disabled!r})'
    assert not spec.expect, \
        f'doc-refs-ratchet-regress is marked known-failing (expect={spec.expect!r})'
    assert 'doc-refs-ratchet-regress' in suite.expand_bucket('check'), \
        'doc-refs-ratchet-regress is registered but in no `check` run'
    assert not os.path.exists(os.path.join(
        HERE, 'bugs', 'DOCREFS_regress_file_unregistered' + '.md')), \
        'the unregistered-file finding doc is back in the queue; it ' \
        'leaves with the registration that fixes it'


def test_gate_doc_refs_svc_and_gpu_citations_are_retargeted():
    """The gate-doc-refs filing at 71dc8531f1 (first bad 13b5cf73a9): the
    ratchet was red for two gains, each a citation of a doc deleted with
    its fix —
      * the arm64 instruction-coverage doc cited the stale svc entry-35
        pin doc (deleted by 0a94a8f6b) by its `bugs/` path at the top and
        by bare stem in its Done-when bullet, and
      * the nvidia sidecar doc cited the GPU part-4 doc (deleted by
        f2d4bd00b) by its `bugs/` path.
    Both citations now name the bug and its fix commit instead of the
    deleted doc. The finding doc for the svc half left the queue with
    this fix (it was the report of this exact red); the gate doc's own
    deletion and the removal of the job's `disabled=` marker are pinned
    by test_gate_doc_refs_red_on_master_is_retired and
    test_doc_refs_job_is_enabled above. This pin asserts the citing
    texts themselves, not only a green ratchet, so raising a baseline
    ceiling cannot mask a reintroduced citation. The deleted stems are
    assembled below so this file does not itself become the next
    citation of them."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the gate-doc-refs gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    svc_deleted = 'FORMAL_svc_step_result_binder_pin_stale'
    # The arm64 coverage doc that carried the svc citation moved through
    # `bugs/mid/` (9fa2c55a4), `bugs/hard/` (1aa343d92, resumed cdf00545d)
    # and `bugs/focus/` (1863d6031) without this pin following, and was
    # then DELETED with its fix (the extended-register closure landed:
    # shard-8 elaboration, both Lean probes, AXIOM_CLOSURE re-pin, and
    # `formal-call-proofgen` exit 0, 2026-12-14). The citation it carried
    # is therefore asserted gone tree-wide instead: no live .py/.md file
    # outside this one may name the deleted svc stem in any spelling.
    coverage_stem = 'FORMAL_arm64_instruction_coverage'
    for _cls in ('focus', 'hard', 'mid', 'xhard'):
        assert not os.path.exists(
            os.path.join(HERE, 'bugs', _cls, coverage_stem + '.md')), \
            f'the arm64 coverage doc is back in bugs/{_cls}/; it left ' \
            f'with its fix and this pin must not be re-pointed at it'
    _self = os.path.abspath(__file__)
    for _root, _dirs, _files in os.walk(HERE):
        _dirs[:] = [d for d in _dirs if d not in (
            '.git', 'build', 'recover', 'tools/rustbench')]
        for _name in _files:
            if not _name.endswith(('.py', '.md')):
                continue
            _path = os.path.join(_root, _name)
            if os.path.abspath(_path) == _self:
                continue
            with open(_path, encoding='utf-8', errors='replace') as _f:
                _text = _f.read()
            assert svc_deleted not in _text, \
                f'{os.path.relpath(_path, HERE)} names the deleted svc ' \
                f'pin stem again (fix commit 0a94a8f6b)'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs',
                     'FORMAL_arm64_coverage_cites_deleted_svc_pin_doc' + '.md')), \
        'the finding doc for this ratchet red is back in the queue; it ' \
        'leaves with the fix that retargets its citations'


def test_gate_doc_refs_2026_12_09_gain_is_retargeted():
    """The 2026-12-09 gate filing (first bad 9786d724a0, last good d58dd034bf):
    the ratchet was red for one gain, a merge artefact. The arm64
    instruction-coverage doc was moved into its class directory (`bugs/mid/`)
    by 9fa2c55a4, which rewrote the citations that existed at the time; a
    branch cut before that move landed afterwards keeping both sides of the
    conflict, so its `bugs/OPEN_WORK.md` row arrived citing the doc at the
    root, where it no longer lives. The citation is retargeted to the class
    directory and the job's `disabled=` marker and this filing both leave with
    the fix. The doc has since moved again, to `bugs/hard/` (1aa343d92),
    which updated the OPEN_WORK row with it, was then parked into
    the xhard directory by e403c4f80, which updated the row again, and
    resumed to `bugs/hard/` by cdf00545d, which updated the row with it;
    the doc then moved to `bugs/focus/` in the 2026-12-14 reorg
    (1863d6031) — which this pin did not follow — and was DELETED with
    its fix on 2026-12-14 (steps 1-4 of its closing sequence green:
    fresh shard-8 elaboration, both Lean probes, AXIOM_CLOSURE re-pin,
    `formal-call-proofgen` exit 0). This pin now asserts the end state
    of that sequence: the doc exists in no class directory, and the
    open-work index names it at no path — root, parked, hard or focus.
    This pin asserts the citing text itself, not only a green ratchet,
    so raising a baseline ceiling cannot mask a reintroduced citation; the
    stem is assembled below so this file does not itself become a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the arm64 coverage doc was deleted:\n' \
        f'{result.stdout}{result.stderr}'
    stem = 'FORMAL_arm64_instruction_coverage'
    for _where in ('bugs/' + stem + '.md', 'bugs/focus/', 'bugs/hard/',
                   'bugs/mid/', 'bugs/xhard/'):
        assert not os.path.exists(os.path.join(HERE, _where, stem + '.md')
                                  if _where.endswith('/') else
                                  os.path.join(HERE, _where)), \
            f'{stem} is back at {_where}; it left with its fix'
    with open(os.path.join(HERE, 'bugs', 'OPEN_WORK.md'), encoding='utf-8') as f:
        open_work = f.read()
    for _cls in ('', 'focus/', 'hard/', 'mid/', 'xhard/'):
        assert 'bugs/' + _cls + stem + '.md' not in open_work, \
            f'the open-work index cites the deleted arm64 coverage doc ' \
            f'at bugs/{_cls}{stem}.md again'


def test_gate_doc_refs_c57b6813_gains_are_retargeted():
    """The gate filing at c57b6813a0 (the `gate-doc-refs` ledger doc; last
    good a919d90d6d): the ratchet was red for three gains, each a citation
    of a doc deleted with its fix —
      * the ELF part4 doc cited the part2 and part3 docs (the runtime
        manifest and the `runtime_library` ELF-runtime bugs) by their
        `bugs/` paths in a merge-conflict measurement made before both
        landed (704e9d578 and f240fbe91, each deleting its doc);
      * the mach-O load-routines LAND doc named the LC_ROUTINES_64
        load-command doc by path (fixed in 498a18992, doc removed in
        06234eb7d; the LAND doc itself has since been deleted by its
        own already-on-master decision, so its pin below now asserts
        the deletion); and
      * the receiver-position LAND doc named the receiver-position doc
        by path (a list subscript lowered to the count instead of the
        element).
    All three citations now name the bug (symptom or landing commit)
    instead of the deleted doc, and the job's `disabled=` marker and the
    ledger doc leave with the fix (pinned above). This pin asserts the
    citing texts themselves so raising a baseline ceiling cannot mask a
    reintroduced citation; the deleted stems are assembled below so this
    file does not itself become a citation. The mach-O and receiver
    claims lines keep their bare claim identifiers, which neither walk
    counts as a citation (no directory, no suffix), so this pin checks
    the path and suffix spellings plus the retargeted wording."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the c57b6813a0 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    # The ELF part-4 doc moved into its class directory (`bugs/hard/`) by
    # c6fc9eeeb; the text asserted below is unchanged by the move.
    elf_part4 = os.path.join(
        HERE, 'bugs', 'hard', 'FORMAL_elf_runtime_not_built-part4' + '.md')
    with open(elf_part4, encoding='utf-8') as f:
        elf_text = f.read()
    for part in ('-part2', '-part3'):
        deleted = 'FORMAL_elf_runtime_not_built' + part
        assert deleted + '.md' not in elf_text, \
            f'the ELF part4 doc cites the deleted {part} doc again'
        assert 'bugs/' + deleted not in elf_text, \
            f'the ELF part4 doc cites the deleted {part} doc by path again'
    assert '704e9d578' in elf_text and 'f240fbe91' in elf_text, \
        'the ELF part4 doc no longer names the part2/part3 landing commits'
    # The mach-O LAND doc was deleted by its own decision (a20x9 round):
    # its branch's emitter fixes are on master in improved form
    # (498a18992 for LC_ROUTINES_64/LC_SOURCE_VERSION and the no-globals
    # __LINKEDIT layout, 924eb0503 for LC_FUNCTION_STARTS and the
    # chained-fixups starts table), pinned by
    # test_formal_macho_routines_64.py and test_formal_dylib.py's
    # dyld-shaped load-command test. The stem is assembled so this file
    # does not itself become a citation of the deleted doc.
    land_macho = os.path.join(
        HERE, 'bugs', 'LAND-formal-macho-load-routines-64-cmd-si' + '.md')
    assert not os.path.exists(land_macho), \
        'the mach-O LAND doc is back; its already-on-master decision ' \
        '(498a18992, 924eb0503) landed when it was deleted -- a re-file ' \
        'needs its own decision commit'
    # The receiver LAND doc has since been deleted by its own landing
    # decision (the a20aa-land-formal-receiver-p round): the subject
    # branch's only still-unlanded content was its pinning test, the
    # receiver doc it named was already deleted on master, and the
    # `DBG LOWSUB` print it removed was already gone. The pin now asserts
    # the deletion; the stem is assembled so this file does not itself
    # become a citation.
    receiver_land = os.path.join(
        HERE, 'bugs', 'LAND-formal-receiver-position' + '.md')
    assert not os.path.exists(receiver_land), \
        'the receiver LAND doc is back; its LAND decision landed (the ' \
        'plain list-subscript pin is in test_formal_receiver_position.py ' \
        'and the receiver doc it named was already deleted on master) ' \
        '-- a resurrection needs its own decision commit'


def test_gate_doc_refs_af228_gains_are_retargeted():
    """The gate filing at af228f61dd (last working a919d90d6d, first bad
    66987893e7 -- the segment aa38ff597 fixed; the job went red AGAIN after
    that re-enable, on two gains, each a citation of a doc deleted with its
    fix --
      * the two-path disjunction doc was deleted by 41ec1df3b, which did not
        regenerate `bugs/OPEN_WORK.md`, so the derived index kept its row
        (and the index's other added docs were likewise missing -- the fix
        is `formal_doc_index.py --write`, not a hand-dropped row); and
      * the stale-GATE-doc deletion 58eee558d removed the ratchet-over-
        baseline doc that the mod-8 LAND doc's integrator-written Status
        entry had named as a conflicting file, by its `bugs/` path.
    The OPEN_WORK row is gone with the regenerated index, and the LAND
    entry was retargeted to name the bug and its deleting commit instead
    of the path (bfee3cbde). The mod-8 doc has since been deleted by its
    own recorded decision -- its branch was DROPped as stale and the
    mod-3 round landed that decision from master -- so this pin now
    asserts the deletion: a resurrection is noticed and needs its own
    decision commit. The ratchet check above is the living half: it fails
    if any file gains a citation of a deleted doc, baseline ceilings
    included."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the af228 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    disj = 'FORMAL_arm64_disjunction_over_conditional_out_of_image_calls'
    with open(os.path.join(HERE, 'bugs', 'OPEN_WORK.md'), encoding='utf-8') as f:
        open_work = f.read()
    assert 'bugs/' + disj + '.md' not in open_work, \
        'the open-work index cites the deleted disjunction doc by path again'
    assert disj + '.md' not in open_work, \
        'the open-work index cites the deleted disjunction doc again'
    # The mod-8 LAND doc was retargeted by bfee3cbde, then deleted by its
    # own recorded decision: the mod-2 branch DROPped the mod-8 branch as
    # stale (its GATE carry-over named a doc master deleted in 58eee558d;
    # the mod-4 doc deletion belongs to the mod task), and the mod-3 round
    # landed that decision. The stem is assembled so this file does not
    # itself become a citation.
    land8 = os.path.join(
        HERE, 'bugs', 'LAND-formal-pep750-tstring-proof-mod-8' + '.md')
    assert not os.path.exists(land8), \
        'the mod-8 LAND doc is back; its DROP decision landed in the mod-3 ' \
        'round (the mod-8 branch was stale: its GATE carry-over named a doc ' \
        'deleted in 58eee558d, and the mod-4 doc deletion belongs to the ' \
        'mod task) -- a re-file needs its own decision commit'


def test_gate_doc_refs_9f6376bc_gains_are_retargeted():
    """The gate filing at 9f6376bc37 (the `gate-doc-refs` ledger doc; last
    good a919d90d6d, first bad 66987893e7 -- that window is the segment
    already fixed before the af228 re-enable, so the gains at 9f6376bc37
    were two fresh ones, each a citation of the ceil-3 LAND doc deleted by
    899e06a32 (DROP: obsolete, master already adjudicated its work in
    077fc9afd) --
      * the ceil-4 LAND doc's generated "Original work" line named the
        ceil-3 doc by its `bugs/` path when it was written -- it resolved
        then, and the later DROP of ceil-3 stranded it; and
      * the GATE finding doc filed afterwards to report that exact gain
        quoted the deleted ceil-3 path verbatim in its own text, so the
        report itself was a second gain from its first commit.
    The ceil-4 line now names the bug and its deleting commits instead of
    the path. The ceil-4 doc's own LAND decision has since landed as a DROP
    (its branch content was reverted by cf295739c and adjudicated by
    077fc9afd, so the doc leaves with that decision), and the ceil-6 doc's
    generated line, which cited the ceil-4 doc by path, was retargeted the
    same way -- to the bug and its adjudicating commits, not the path.
    The ceil-6 doc has since left with its own DROP decision (50bfaddf9
    in the a20 stack landing: superseded on master), so the assertions
    that read its text cannot see a doc that is gone; what is pinned
    instead is that it stays gone, beside the ceil-4 pin.
    The finding doc was the report of this exact red, so it leaves with
    the fix, the way a fixed bug's doc does -- a new occurrence takes a
    new doc name, it does not resurrect this one. This pin asserts the
    citing text itself so raising a baseline ceiling cannot mask a
    reintroduced citation; the deleted stem is assembled below so this
    file does not itself become a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 9f6376bc37 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    ceil4_stem = 'LAND-formal-x86-endtoend-memory-ceil-4'
    ceil4 = os.path.join(HERE, 'bugs', ceil4_stem + '.md')
    assert not os.path.exists(ceil4), \
        'the ceil-4 LAND doc is back; it left with its own DROP decision ' \
        '(branch content reverted by cf295739c, adjudicated by 077fc9afd)'
    ceil6 = os.path.join(HERE, 'bugs',
                         'LAND-formal-x86-endtoend-memory-ceil-6' + '.md')
    assert not os.path.exists(ceil6), \
        'the ceil-6 LAND doc is back; it left with its own DROP decision ' \
        '(50bfaddf9: superseded on master), so its retargeted text went ' \
        'with it -- a re-filed occurrence takes a new doc name'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'GATE_doc_refs_ratchet_red' + '.md')), \
        'the GATE finding doc is back in the queue after its fix; it ' \
        'reported this exact red and cited the deleted doc itself, so ' \
        'it leaves with the fix'


def test_gate_doc_refs_2026_12_10_gains_are_retargeted():
    """Master (tip 90e733a77, 2026-12-10) went red on doc-refs:
    `tools/dangling_doc_refs.py --ratchet` named two files citing docs that
    had moved or been deleted, both at a baseline of 0:
      * the hard eval-eq part-3 registration doc cited two eval-eq part-1
        docs that no longer exist. The bridge-lane peak harness landed as
        c7cb3e0c5 (its doc was deleted with it), and the frame-carry shrink
        has no doc at a bugs/ path any more, so the doc named the commits
        instead of the deleted paths. That doc itself was then deleted by
        the bigbody_proof measurement landing (the record committed to
        `formal/proof_memory_peaks.json`, its ceiling decision applied:
        the record was refused, so the stem stays out of
        `PROOF_MEMORY_MB`), so this pin now asserts it stays gone -- the
        same shape as the deleted part-2 doc pin below;
      * test_gir_selfhost_worklist_part9.py cited the GIR part-9 doc at the
        bugs/ root; it lives in bugs/mid/ now. Retargeted.
    The stems are assembled from pieces so this file does not itself become
    one of the citations it pins."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 2026-12-10 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    eval_eq = 'FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3'
    assert not os.path.exists(os.path.join(HERE, 'bugs', 'hard', eval_eq + '.md')), \
        f'{eval_eq}.md is back in bugs/hard/; the bigbody_proof measurement ' \
        'landing deleted it with its fix'
    for gone in ('FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part1',
                 'FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1'):
        assert not os.path.exists(os.path.join(HERE, 'bugs', gone + '.md')), \
            f'{gone} is back at the bugs/ root; its fix deleted or moved it'
        assert not os.path.exists(os.path.join(HERE, 'bugs', 'mid', gone + '.md')), \
            f'{gone} is back in bugs/mid/; its fix deleted or moved it'
    gir = 'GIR_selfhost_worklist-part9'
    assert os.path.exists(os.path.join(HERE, 'bugs', 'hard', gir + '.md')), \
        f'{gir} left bugs/hard/; retarget the citer, do not delete it'
    with open(os.path.join(HERE, 'test_gir_selfhost_worklist_part9.py'),
              encoding='utf-8') as f:
        gir_text = f.read()
    assert 'bugs/' + gir + '.md' not in gir_text, \
        f'test_gir_selfhost_worklist_part9.py cites {gir} at the bugs/ root again'
    assert 'bugs/hard/' + gir + '.md' in gir_text, \
        f'test_gir_selfhost_worklist_part9.py lost its pointer to {gir}'


def test_land_pep750_tstring_proof_mod_decision_is_recorded():
    """The mod LAND doc asked whether the finished branch of that name
    should land. That branch's only change was deleting the mod-4 LAND
    doc and recording DROP of the mod-4 branch, whose PEP 750 part-2
    work (the x86_64 field-less Template tie, landed via 698cbdcdf) is
    already on master: the mod-4 branch tip is an ancestor of master
    and the tie's named test passes its text layer there. The mod-3
    branch then landed that DROP decision from its then-master; its
    tip is not on today's master, its pin was written against a master
    whose ratchet was red, and its copy of this file has since been
    rewritten by the doc-refs fix (7bfc234c3) -- this round adapts the
    pin to today's master, asserting the ratchet green as the other
    pins here now do. All three decision docs left the queue together:
    a resurrection is noticed and needs its own decision commit -- which
    is what mod-4's name has since had: the same path was re-filed on
    2026-12-10 (6a847dfc8, "land: bug-land-formal-pep750-tstring-proof-
    mod-4 cannot land") as the LAND doc of a DIFFERENT, newer branch
    whose original work is the mod-3 doc, so the name is legitimately in
    the queue again and its own decision commit is the record. The pin
    therefore watches the two stems whose decision stands and cannot
    come back, and notes mod-4's re-filing rather than calling it a
    resurrection. The stems are assembled below so this file does not
    itself become a citation of any deleted doc."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the pep750 tstring-proof-mod decision landed:\n' \
        f'{result.stdout}{result.stderr}'
    for stem in ('LAND-formal-pep750-tstring-proof-mod',
                 'LAND-formal-pep750-tstring-proof-mod-3'):
        assert not os.path.exists(
            os.path.join(HERE, 'bugs', stem + '.md')), \
            f'{stem} LAND doc is back; its decision (land the mod ' \
            f'branch\'s DROP of the already-on-master mod-4 work, then ' \
            f'delete all three decision docs) is recorded -- a re-file ' \
            f'needs its own decision commit'



def test_land_fix_replan_formal_eval_eq_mojo_decision_is_recorded():
    """The LAND doc for the finished
    `fix-proof-bug-land-fix-replan-formal-eval-eq-mojo` branch asked whether
    that branch should land. Its content is a replan, not a fix: the
    `bigbody_proof` record measurement was filed twice (the part2-part2-part2
    chain's duplicate and the part2-part2-part3 chain's part 1), so the branch
    consolidates it into ONE part doc, deletes the duplicate, retargets both
    SPLIT lines at the consolidated part, and regenerates the index. Nothing
    on master had solved that differently (no `bigbody_proof` record in
    `formal/proof_memory_peaks.json`, no `PROOF_MEMORY_MB` entry, and the
    `a7eb7126b..master` diff over `formal/` and `tools/measure_proof_peaks.py`
    is empty), so the LAND round recorded ADAPT and landed the consolidation.
    The measurement itself is the integrator's heavy run and stays open in the
    consolidated doc. A resurrection of either deleted doc, or a SPLIT line
    pointing back at the retired duplicate, is noticed here. The stems are
    assembled below so this file does not itself become a citation of any
    deleted doc."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the bigbody measurement consolidation landed:\n' \
        f'{result.stdout}{result.stderr}'

    stable = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    retired = stable + '-part2-part2-part2-part1-part1'
    consolidated = stable + '-part2-part2-part3-part1-part1'
    land = 'LAND-fix-replan-formal-eval-eq-mojo'
    bugs = os.path.join(HERE, 'bugs')

    assert not os.path.exists(os.path.join(bugs, land + '.md')), \
        'the bigbody measurement LAND doc is back; its decision (ADAPT: land ' \
        'the consolidation, retire the duplicate, delete the LAND doc) is ' \
        'recorded -- a re-file needs its own decision commit'
    assert not glob.glob(os.path.join(bugs, '**', retired + '.md'), recursive=True), \
        'the retired bigbody measurement duplicate is back; the job is filed ' \
        'once, as the consolidated part, and everything still true in the ' \
        'duplicate was carried into it'
    with open(os.path.join(bugs, 'OPEN_WORK.md'), encoding='utf-8') as f:
        index = f.read()
    assert retired not in index, \
        'bugs/OPEN_WORK.md still offers the retired bigbody measurement ' \
        'duplicate as work; regenerate it with formal_doc_index.py --write'
    chain = stable + '-part2-part2-part2-part1'
    chain_path = os.path.join(bugs, 'hard', chain + '.md')
    if os.path.exists(chain_path):
        with open(chain_path, encoding='utf-8') as f:
            header = f.readline().strip()
        assert header.startswith('SPLIT: ') and consolidated in header, \
            f'{chain} no longer SPLITs into the consolidated part ' \
            f'(header: {header!r})'


def test_land_fix_replan_formal_eval_eq_mojo_2_decision_is_recorded():
    """The second LAND doc for the finished
    `fix-proof-bug-land-fix-replan-formal-eval-eq-mojo-2` branch asked
    whether that branch should land. Decision: DROP, recorded here.
    The branch is a parallel redo of the consolidation the predecessor
    pin above records: its substantive tip (the ADAPT merge of the
    replan commits, plus two empty review commits) already landed on
    master in improved form (the `1705c0e68` ADAPT landing, integrated
    as `fdc7960c3`) -- the consolidated one-doc-per-job measurement
    part exists, the retired duplicate is gone, both chain SPLIT
    lines name the consolidated part, and master's wording also
    carries the mid->hard path corrections, the regenerated index
    and the hard README row the branch predates. A verbatim merge of
    the branch would regress those, and it changes no code under
    test, so there is nothing left to land from it. The heavy
    `bigbody_proof` measurement itself remains open in the
    consolidated doc; that doc is not this pin's subject. A
    resurrection of the -2 LAND doc, a return of the retired
    duplicate, or a SPLIT line pointing away from the consolidated
    part (while a chain doc still SPLITs) is noticed here.

    The integrator re-filed the -2 LAND doc on 2026-12-12 17:12
    (`33f48ef8c`) because the branch had gained two commits after
    the DROP above: `4ae5337be` took master's versions of the three
    files the merge of the branch conflicts on, and `2fb9668ea`
    records the sibling bridge-doc decision and adds its pin. Neither
    changes the verdict: the convergence is a no-op against master's
    own content, and the sibling pin asserts that the bridge LAND doc
    is gone -- false on master today, where that doc still stands and
    is being resolved under its own claim -- so landing the branch
    here would carry a red test and race another worker's deletion.
    The re-file therefore gets its own decision commit (the same
    DROP), and this pin is the regression test for it. The stems are
    assembled below so this file does not itself become a citation of
    any deleted doc."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the -2 LAND decision (DROP) landed:\n' \
        f'{result.stdout}{result.stderr}'

    stable = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    retired = stable + '-part2-part2-part2-part1-part1'
    consolidated = stable + '-part2-part2-part3-part1-part1'
    land2 = 'LAND-fix-replan-formal-eval-eq-mojo' + '-2'
    bugs = os.path.join(HERE, 'bugs')

    assert not os.path.exists(os.path.join(bugs, land2 + '.md')), \
        'the -2 bigbody measurement LAND doc is back; its decision ' \
        '(DROP: the branch is already landed on master in improved ' \
        'form, with nothing left to merge) is recorded -- a re-file ' \
        'needs its own decision commit'
    assert not glob.glob(os.path.join(bugs, '**', retired + '.md'), recursive=True), \
        'the retired bigbody measurement duplicate is back; the job is filed ' \
        'once, as the consolidated part, and everything still true in the ' \
        'duplicate was carried into it'
    with open(os.path.join(bugs, 'OPEN_WORK.md'), encoding='utf-8') as f:
        index = f.read()
    assert retired not in index, \
        'bugs/OPEN_WORK.md still offers the retired bigbody measurement ' \
        'duplicate as work; regenerate it with formal_doc_index.py --write'
    for chain_suffix in ('-part2-part2-part3-part1', '-part2-part2-part2-part1'):
        chain = stable + chain_suffix
        chain_path = os.path.join(bugs, 'hard', chain + '.md')
        if os.path.exists(chain_path):
            with open(chain_path, encoding='utf-8') as f:
                header = f.readline().strip()
            assert header.startswith('SPLIT: ') and consolidated in header, \
                f'{chain} no longer SPLITs into the consolidated part ' \
                f'(header: {header!r})'
            assert os.path.exists(os.path.join(bugs, consolidated + '.md')), \
                f'{chain} SPLITs into the consolidated part but that ' \
                f'doc is gone; the measurement job must be filed once'


def test_gate_doc_refs_688759c0_gains_are_retargeted():
    """The 688759c0f gate filing (first bad 8a7219b851, last good
    6239255672): the ratchet was red for three gains, and all three are
    the move-artefact class the pins above record -- a class directory
    move rewrites the citations in the tree it sees, and a branch cut
    BEFORE that move lands afterwards with the old path still in its
    text --
      * the x86 endtoend memory-ceiling part-4 doc cited the part-1 doc
        at the bugs/ root. The part-1 doc has lived in `bugs/mid/` and
        then `bugs/hard/` since the split (`b3b330087`, moved into
        `bugs/hard/` by `0373d4dfe`), while the correction paragraph was
        written on a branch cut before the class move and kept the root
        spelling when it merged; and
      * `test_gimple_string_nul_literal.py` and
        `test_gir_selfhost_worklist_part5.py` cite the NUL-string
        worklist doc at the bugs/ root. That branch (`7ef2d92f4`) was
        cut before `c286cb39d` moved the doc into `bugs/mid/` and
        landed after it, so the two brand-new test files arrived citing
        a path the move had already retired (the mover's own rewrite saw
        the moved test file, `test_gir_selfhost_worklist_part8.py`, but
        not these two, which were not on master yet).
    All three citations named the doc in the class directory it
    actually lived in, so they resolved and the ratchet was green. The
    x86 memory-ceiling docs were later fixed and deleted (2026-12-21,
    the sequential-emission memory fix), so what is pinned for them now
    is that they stay gone; the NUL-string worklist doc is still open
    and stays in `bugs/hard/`. The gate doc
    (`gate-doc-refs`) leaves with the fix and the job's `disabled=`
    marker goes with it, pinned by test_doc_refs_job_is_enabled above.
    This pin asserts the citing texts themselves, not only a green
    ratchet, so raising a baseline ceiling cannot mask a reintroduction.
    The stems are assembled below so this file does not itself become a
    citation of a doc that a later fix deletes."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 688759c0f gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    part1 = 'FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1'
    part4 = 'FORMAL_x86_endtoend_memory_ceiling_over8GB-part4'
    for rel in (os.path.join('bugs', 'hard', part1 + '.md'),
                os.path.join('bugs', 'x86', part1 + '.md'),
                os.path.join('bugs', 'hard', part4 + '.md'),
                os.path.join('bugs', 'x86', part4 + '.md')):
        assert not os.path.exists(os.path.join(HERE, rel)), \
            f'{rel} is back after the memory-ceiling fix deleted it'
    nul = 'GIR_selfhost_worklist-part5'
    # The doc has since moved on to bugs/hard/ (c70b2ded2, which also
    # retargeted both citing tests); the pin follows it there.
    nul_doc = os.path.join(HERE, 'bugs', 'hard', nul + '.md')
    assert os.path.exists(nul_doc), \
        f'{nul} left its class directory; its work is still open, so the ' \
        f'citation should have been retargeted, not the doc deleted'
    for rel in ('test_gimple_string_nul_literal.py',
                'test_gir_selfhost_worklist_part5.py'):
        with open(os.path.join(HERE, rel), encoding='utf-8') as f:
            text = f.read()
        assert 'bugs/' + nul + '.md' not in text, \
            f'{rel} cites the NUL-string worklist doc at the bugs/ root ' \
            f'again, where it no longer lives'
        assert 'bugs/mid/' + nul + '.md' not in text, \
            f'{rel} cites the NUL-string worklist doc in bugs/mid/ ' \
            f'again, where it no longer lives'
        assert 'bugs/hard/' + nul + '.md' in text, \
            f'{rel} lost its pointer to the NUL-string worklist doc'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_bb5c5b23_and_2361498_gains_are_retargeted():
    """ADAPT of `work/fix-gate-doc-refs` (244b0a5fd), landed against
    today's master instead of cherry-picked. The branch's own round
    (the bb5c5b23a6 gate filing) was two gains in the DERIVED
    open-work index: the eval-eq bridge part-2-part2-part1 doc had
    been deleted with its fix and the x86-endtoend
    part-4-part1-part1 doc had moved into `bugs/mid/`, neither
    regenerating the index (b314ef1f7). On current master that half
    is already fixed -- 662e65724 regenerated the index (30
    documents, `formal_doc_index --check` PASS) dropping the deleted
    row and retargeting the moved one -- so the branch's
    regenerated index (29 documents) is superseded: taking it
    conflicts in `bugs/OPEN_WORK.md` and would regress rows master
    gained since. It is NOT taken here; its two assertions are kept
    below so the superseded fix stays pinned.

    What is still red on master at 236149860 is the same
    move-artefact shape one round later: 14f728eba moved the ELF
    part-1 doc from the bugs/ root into `bugs/mid/` and rewrote the
    open-work row it could see, but `test_formal_elf_runtime_bind.py`
    (fd18910e2) and the ELF part-2 doc (236149860) were cut before
    that move and landed after it still citing the part-1 doc at
    the root. Both citations now name `bugs/mid/`, where the doc
    lives (its work is open, so a retarget rather than a delete is
    the fix). The gate doc leaves with the fix and the job's
    `disabled=` marker goes with it, pinned by
    test_doc_refs_job_is_enabled above. This pin asserts the citing
    texts themselves, not only a green ratchet, so raising a
    baseline ceiling cannot mask a reintroduction. The stems are
    assembled below so this file does not itself become a citation
    of a deleted doc or of a retired root path."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the bb5c5b23/2361498 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    with open(os.path.join(HERE, 'bugs', 'OPEN_WORK.md'), encoding='utf-8') as f:
        open_work = f.read()
    # The branch's original (bb5c5b23) half, already true on master
    # via 662e65724's regeneration and pinned so it cannot regress.
    deleted = 'FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part1'
    assert not os.path.exists(os.path.join(HERE, 'bugs', deleted + '.md')), \
        'the deleted bridge part-1 doc is back at the bugs/ root; its ' \
        'fix deleted it, so its index row cannot come back'
    assert 'bugs/' + deleted + '.md' not in open_work, \
        'the open-work index cites the deleted bridge part-1 doc by ' \
        'path again'
    assert deleted + '.md' not in open_work, \
        'the open-work index cites the deleted bridge part-1 doc again'
    moved_x86 = 'FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1'
    # The doc moved from `bugs/mid/` to `bugs/hard/` (e18471f3d) and was then
    # fixed and deleted with the sequential-emission memory fix (2026-12-21),
    # so the pin now asserts it is gone and its row left the regenerated index.
    for rel in (os.path.join('bugs', 'hard', moved_x86 + '.md'),
                os.path.join('bugs', 'mid', moved_x86 + '.md'),
                os.path.join('bugs', 'x86', moved_x86 + '.md')):
        assert not os.path.exists(os.path.join(HERE, rel)), \
            f'{rel} is back after its memory-ceiling fix deleted it'
    assert moved_x86 + '.md' not in open_work, \
        'the open-work index still carries a row for the deleted ' \
        'x86-endtoend doc'
    # The current (2361498) half: the ELF part-1 move's two
    # late-landing citations. The doc has since moved again within the
    # queue (it lives in `bugs/hard/` now), so the assertions follow its
    # class directory rather than pinning the `bugs/mid/` path the original
    # pin was written against.
    elf_part1 = 'FORMAL_elf_runtime_not_built-part4-part1'
    assert os.path.exists(os.path.join(HERE, 'bugs', 'hard', elf_part1 + '.md')), \
        f'{elf_part1} left its class directory; its work is still open, ' \
        f'so the citations should follow it, not name a retired path'
    assert 'bugs/hard/' + elf_part1 + '.md' in open_work, \
        'the open-work index lost its row for the moved ELF part-1 doc'
    for rel in ('test_formal_elf_runtime_bind.py',
                os.path.join('bugs', 'hard',
                             'FORMAL_elf_runtime_not_built-part4-part2' + '.md')):
        with open(os.path.join(HERE, rel), encoding='utf-8') as f:
            text = f.read()
        assert 'bugs/' + elf_part1 + '.md' not in text, \
            f'{rel} cites the ELF part-1 doc at the bugs/ root again, ' \
            f'where it no longer lives'
        assert 'bugs/hard/' + elf_part1 + '.md' in text, \
            f'{rel} lost its pointer to the ELF part-1 doc in bugs/hard/'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_90778e01_gains_are_retargeted():
    """The gate filing at 90778e0117 (first bad 5b46a8b429, last good
    98ac35f5d7): the ratchet was red for two gains, each a citation in a
    test landed by the very commit that deleted the cited doc with its
    fix --
      * test_raise_frees_fresh_temp.py named the raise-path
        fresh-temporary leak's doc (gate-native-dumpfull part 6) by its
        path; the fix ea4dba588 deleted that doc in the same commit, so
        the citation dangled from birth; and
      * test_cross_module_method_nonescaping.py named the
        imported-struct non-escaping-method leak's doc (part 7) by its
        path; the fix cab7a9f05 likewise deleted it in the same commit.
    Both citations now name the bug and its fix commit instead of the
    deleted doc. The red reproduces alone on master (`--ratchet` exits 1
    naming both files), so it is not load. The gate doc leaves with the
    fix and the job's `disabled=` marker goes with it, pinned by
    test_doc_refs_job_is_enabled above. This pin asserts the citing texts
    themselves so raising a baseline ceiling cannot mask a reintroduced
    citation; the deleted stems are assembled below so this file does not
    itself become a citation of a deleted doc."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 90778e01 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    cases = (
        ('gate-native-dumpfull-part6', 'ea4dba588',
         'test_raise_frees_fresh_temp.py'),
        ('gate-native-dumpfull-part7', 'cab7a9f05',
         'test_cross_module_method_nonescaping.py'),
    )
    for deleted, fix, rel in cases:
        assert not os.path.exists(os.path.join(HERE, 'bugs', deleted + '.md')), \
            f'the deleted {deleted} doc is back at the bugs/ root; its fix ' \
            f'deleted it, so a citation of it by path cannot be restored'
        with open(os.path.join(HERE, rel), encoding='utf-8') as f:
            text = f.read()
        assert deleted + '.md' not in text, \
            f'{rel} cites the deleted {deleted} doc again'
        assert 'bugs/' + deleted + '.md' not in text, \
            f'{rel} cites the deleted {deleted} doc by path again'
        assert fix in text, \
            f'{rel} no longer names the {deleted} fix commit {fix}'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_2026_12_11_gains_are_retargeted():
    """The gate filing at ef23434fac (first bad 166f77a7cc, last good
    522eb2eed7): the ratchet was red for four gains. Three were bug docs
    citing a sibling path that had already been deleted or moved --
      * the bigbody-peak part-1 doc named the frame-carry shrink's doc by
        `bugs/hard/` path after c7cb3e0c5 deleted that doc with its fix, and
        named the ceiling-registration part there too after 28743f54d moved
        it to `bugs/mid/`;
      * the ret-block part-2 doc abbreviated part 1 and part 3 with a literal
        `...` in place of the common stem, so the finder read a file called
        `...-part2-part1-part3.md`; and
      * the wide_expr gap-branch doc's decision tree named the part-4 doc it
        says to FILE by a full `bugs/` path, which is never a doc this tree
        resolves.
    The fourth was the finding doc filed at 4facb3302 to report the first
    three; it quoted their dangling paths verbatim, so it was red from birth
    and leaves with this fix. The red reproduces alone on master (`--ratchet`
    exits 1 naming all four files), so it is not load. This pin asserts the
    citing texts themselves, not only a green ratchet, so raising a baseline
    ceiling cannot mask a reintroduced citation. The deleted and planned
    stems are assembled below so this file does not itself become a
    citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 2026-12-11 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    bridge = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    # The bridge part-1-half (peak-record) doc and the ceiling-registration
    # part it pointed at both LANDED and were deleted with the bigbody_proof
    # measurement (the record committed to formal/proof_memory_peaks.json;
    # the record was refused, so the stem stays out of PROOF_MEMORY_MB).
    # The assertions that used to read those docs -- no citation of the
    # frame-carry shrink at its deleted path, the fix commit named, the
    # ceiling part's current path -- cannot see docs that are gone; what is
    # pinned instead is that both stay gone.
    peak_doc = 'bugs/hard/' + bridge + '-part2-part2-part2-part1' + '.md'
    assert not os.path.exists(os.path.join(HERE, peak_doc)), \
        f'{peak_doc} is back after the bigbody measurement landed and ' \
        'deleted it with its fix'
    ceiling_part = 'bugs/hard/' + bridge + '-part2-part2-part3' + '.md'
    assert not os.path.exists(os.path.join(HERE, ceiling_part)), \
        f'{ceiling_part} is back after the bigbody measurement landed ' \
        'and deleted it with its fix'
    # The ret-block part-2 doc LANDED and was deleted with its fix
    # (2026-12-12: the ret carry cites the chain blocks' `{S}_win_frame`
    # lemmas). The two assertions that used to read it -- no literal `...`
    # abbreviation, and a pointer to part 3 -- cannot see a doc that is
    # gone; what is pinned instead is that it stays gone, so a resurrected
    # copy cannot bring the abbreviation back unnoticed.
    ret_part2 = 'bugs/hard/' + bridge + '-part2-part1-part2-part2' + '.md'
    assert not os.path.exists(os.path.join(HERE, ret_part2)), \
        f'{ret_part2} is back after its fix landed and deleted it'
    # The wide_expr gap-branch doc was fixed and deleted with the
    # sequential-emission memory fix (2026-12-21), so the planned part-4 path
    # it used to name is no longer a live text to read. Pin that the gap doc
    # stays gone from every class directory it lived in.
    gap_doc = ('FORMAL_x86_endtoend_memory_ceiling_over8GB'
               '-part4-part1-part3-part2')
    for d in ('hard', 'mid', 'x86'):
        assert not os.path.exists(os.path.join(
            HERE, 'bugs', d, gap_doc + '.md')), \
            f'bugs/{d}/{gap_doc}.md is back after its fix deleted it'
    # The finding doc and the gate doc leave with the fix.
    assert not os.path.exists(os.path.join(
        HERE, 'bugs', 'DOCREFS_ratchet_three_citations_of_deleted_docs'
        + '.md')), 'the finding doc for this red is back in the queue'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_e2263d592_gain_is_retargeted():
    """The gate filing at 1b2ffde2fe (first bad 01623422e6, last good
    3b16dc0320): the doc-refs ratchet was red on master, alone, for one gain.
    The formal/elf part-4 doc cited the no-externs DT_NEEDED case by the path
    of a bug doc that its fix e2263d592 deleted. The citation now names the
    fix commit. The gate doc and the finding doc for this red leave with the
    fix. The deleted stem is assembled below so this file does not itself
    become a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the e2263d592 gain was retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    # The formal/elf part-4 doc this pin used to read was itself deleted by
    # its own fix (bdca866cf), so there is no citation left to inspect: pin
    # that it stays gone, which is the state its fix put it in.
    assert not os.path.exists(os.path.join(
            HERE, 'bugs', 'FORMAL_elf_runtime_not_built-part4-part1-part3.md')), \
        'the formal/elf part-4 doc is back in the queue after its fix bdca866cf'
    assert not os.path.exists(os.path.join(
        HERE, 'bugs', 'DOCREFS_elf_runtime_not_built_deleted_citation' + '.md')), \
        'the finding doc for this ratchet red is back in the queue'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_2d2d8670_gains_are_retargeted():
    """The gate filing at 2d2d86707d (the ledger's last good 3b16dc0320,
    first bad 01623422e6): the e2263d592 gain named there was fixed at
    48d1dae97, but three later gains re-broke the ratchet, alone on master:
      * the eval_eq bridge split (358533c00) filed its part-2 doc citing
        the x86 endtoend memory-ceiling part-1 doc at the bugs/ root; that
        doc lives in bugs/hard/ now, so the citation names bugs/hard/;
      * the shared is_none_literal_expr fix (d6c9a9042) deleted its GIR
        part4-part3-part1 doc, which its regression test still cited by
        path; the test now names the fix commit; and
      * the DOCREFS pins finding doc quoted the eval_eq bridge docs at the
        paths 5aa601a29 and e65f45163 moved them from; the pins above are
        retargeted to bugs/hard/ and bugs/mid/ and the finding doc leaves
        with this fix, as a fixed bug's doc does.
    The gate doc leaves with the fix, and test_doc_refs_job_is_enabled pins
    the registration half. Deleted stems are assembled below so this file
    does not itself become a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 2d2d8670 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    # The eval_eq part-2 doc this pin used to read was deleted by its own fix
    # (331c37a1e), so its pointer to the x86 part-1 doc has no file left to
    # live in. The x86 doc itself still lives in bugs/hard/, which is what the
    # retarget pointed at; pin that, and that the part-2 doc stays gone.
    x86_part = ('FORMAL_x86_endtoend_memory_ceiling_over8GB'
                '-part4-part1')
    for d in ('hard', 'x86'):
        assert not os.path.exists(os.path.join(
            HERE, 'bugs', d, x86_part + '.md')), \
            f'bugs/{d}/{x86_part}.md is back after its fix deleted it'
    assert not os.path.exists(os.path.join(
            HERE, 'bugs',
            'FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md')), \
        'the eval_eq part-2 doc is back in the queue after its fix 331c37a1e'
    with open(os.path.join(
            HERE, 'test_gir_selfhost_worklist_part4_part3_part1.py'),
            encoding='utf-8') as f:
        gir_text = f.read()
    deleted_gir = 'bugs/GIR_selfhost_worklist-part4-part3-part1' + '.md'
    assert deleted_gir not in gir_text, \
        'the GIR part4-part3-part1 test cites the doc deleted by ' \
        'd6c9a9042 again'
    assert 'd6c9a9042' in gir_text, \
        'the GIR part4-part3-part1 test no longer names its fix commit ' \
        'd6c9a9042'
    assert not os.path.exists(os.path.join(
        HERE, 'bugs', 'DOCREFS_regress_pins_stale_doc_paths' + '.md')), \
        'the finding doc for the stale pins is back in the queue'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_fb6edb74_gain_is_retargeted():
    """The gate filing at fb6edb74 (the ledger's last good 3b16dc0320,
    first bad 01623422e6): the ratchet was red alone on master, exiting 1
    naming one file -- the eval_eq frame-carry part-3 doc (now in
    bugs/hard/) -- with three citations of docs that do not resolve:
      * part 1 of the ret-block split by the path of the doc that its
        fix 77621612a deleted (that commit rewrote the part-2 doc and
        the index rows it could see, but not this file);
      * part 2 at the bugs/ root, after 4e87cbb1c moved that doc to
        bugs/mid/ (the mover updated the index and one sibling doc,
        not this file); and
      * part 2 abbreviated with a literal `...` in place of the common
        stem, which the finder reads as a citation of a file that never
        existed.
    Part 1's citation now names its fix commit 77621612a; part 2's name
    the live bugs/mid/ path -- the ret-block part-2 doc has since moved on
    to bugs/hard/ (2fefeee31) and the pin follows it there. This filing
    carries no disabled= marker
    and no gate doc. Deleted stems are assembled below so this file
    does not itself become a citation. The frame-carry part-3 doc itself
    has since landed (2cd60b206, b1c903927, 29925024b) and been deleted
    with its fix, so the pin below now asserts that it stays gone."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the fb6edb74 gain was retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    bridge = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    # The frame-carry part-3 doc LANDED and was deleted with its fix: its
    # three sub-parts are on master (per-arm `{S}_arm<k>_frame` lemmas
    # 2cd60b206, cont arm carries citing them b1c903927, uncited
    # `{S}_mem_frame` emission removed 29925024b), and the named pin
    # `test_the_frame_carries_are_named_not_inline_simps` passes. The
    # assertions that used to read that doc -- no citation of the
    # ret-block part-1 doc that 77621612a deleted, no spelling of the
    # ret-block part-2 path -- cannot see a doc that is gone; what is
    # pinned instead is that it stays gone, and that the landed window
    # emitter it named is still in the generator.
    part3_doc = 'bugs/hard/' + bridge + '-part2-part1-part3' + '.md'
    assert not os.path.exists(os.path.join(HERE, part3_doc)), \
        f'{part3_doc} is back after its frame-carry fix landed and ' \
        'deleted it with its sub-parts (2cd60b206, b1c903927, 29925024b)'
    ret_part2_hard = 'bugs/hard/' + bridge + '-part2-part1-part2-part2' + '.md'
    assert not os.path.exists(os.path.join(HERE, ret_part2_hard)), \
        f'{ret_part2_hard} is back after its fix landed and deleted it'
    with open(os.path.join(HERE, 'formal', 'arm64_proof_gen.py'),
              encoding='utf-8') as f:
        gen = f.read()
    assert '_gen_win_frame' in gen, \
        'the generator no longer names the landed window emitter ' \
        '`_gen_win_frame` the frame-carry part-3 doc pointed at'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_02ba526c_gains_are_retargeted():
    """The 02ba526ceb gate filing (ledger: doc-refs last good 3b16dc0320,
    first bad 01623422e6, seen red at 02ba526ceb -- and the SAME run filed
    the regress-side half, whose job and doc are this file's registration
    and filing doc): the ratchet was red on master, alone, for four gains,
    each the move-artefact class this file records -- a citation of a doc
    deleted with its fix, or a citation left at a path a class-directory
    move retired --
      * the cross-arch dylib part3-part1 and part2 docs cited the
        fp16-parameter runtime doc by its `bugs/` path after dbf65dd72
        deleted it with its fix (`mojo_fp16_param_t`), and part 2 also
        cited the dylib gate doc by path after b08331bf9 deleted it when
        it re-enabled that job;
      * the eval_eq bigbody-peak part-1 doc cited its sibling part 2 at
        the bugs/ root (it lives in bugs/mid/) and its prerequisite
        sub-part 2 in bugs/mid/ (it lives in bugs/hard/);
      * the bracketed-method-field-set registration pin cited its gate
        doc's path twice after cd0d35ba3 deleted it with the job's
        re-enable.
    All four citations now name the bug and its fix commit, or the doc's
    current class directory. Both filing docs leave the queue with the fix
    and both jobs come back enabled (pinned below). The red reproduces
    alone on master (`--ratchet` exits 1 naming all four files), so it is
    not load. This pin asserts the citing texts themselves, not only a
    green ratchet, so raising a baseline ceiling cannot mask a
    reintroduced citation. The deleted stems are assembled below so this
    file does not itself become a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 02ba526ceb gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    # Both filing docs leave with the fix, and both jobs come back enabled:
    # a marker on a job whose doc is gone is refused at registry load, and a
    # marker left on a green job is the half-retirement this file exists to
    # catch.
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    for job in ('doc-refs', 'doc-refs-ratchet-regress'):
        spec = suite.REGISTRY[job]
        assert not spec.disabled, \
            f'{job} is switched off again (disabled={spec.disabled!r}); its ' \
            f'02ba526ceb filing doc left with the fix, so the marker cannot ' \
            f'come back'
        assert not spec.expect, \
            f'{job} is marked known-failing again (expect={spec.expect!r})'
    # The fp16-parameter runtime doc's citations in the two dylib docs: the
    # doc went with its fix (dbf65dd72), so both citing texts name the
    # commit, never the deleted path.
    fp16_deleted = 'RUNTIME_fp16_param_breaks_x86_64_runtime_build'
    assert not os.path.exists(os.path.join(HERE, 'bugs', fp16_deleted + '.md')), \
        f'the deleted {fp16_deleted} doc is back; its fix deleted it, so a ' \
        f'citation of it by path cannot be restored'
    # Both halves of this replan left the queue with their own fixes:
    # part 1 (the clang compatibility of the emitted module C) as
    # `a9334fe05`, and part 2 (the measured clang-fallback seam that makes
    # a foreign-arch dylib build define its generic-instance objects
    # end-to-end — case 2c PASSes on a Darwin host) as `26427f0be` +
    # `b179b19c0`. Neither doc can come back. (Part 2's old
    # citations of the fp16 runtime doc — `dbf65dd72` — and of the dylib
    # gate doc, whose job `b08331bf9` re-enabled, went with the part 2
    # doc itself.)
    part1_deleted = 'CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1-part1'
    assert not os.path.exists(os.path.join(HERE, 'bugs', part1_deleted + '.md')), \
        f'the deleted {part1_deleted} doc is back; its fix deleted it'
    part2_deleted = 'CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1-part2'
    assert not os.path.exists(os.path.join(HERE, 'bugs', part2_deleted + '.md')), \
        f'the deleted {part2_deleted} doc is back; its fix deleted it'
    # The parent doc also left the queue with its fix: `0c2181b70` deleted
    # the host-only gate (`_inst_ok`/`_inst_cross`) so generic-instance
    # objects link for every arch, and the seam above (`26427f0be` +
    # `b179b19c0`, on `a9334fe05`) makes case 2c PASS end-to-end on a
    # Darwin host. Its doc cannot come back. The grandparent doc has
    # since left the queue the same way in the a20 stack landing
    # (8a7210684: already fixed upstream by `0c2181b70`, verified with
    # the doc's named quick test), so the assertions that read its text
    # for those fix commits cannot see a doc that is gone; what is
    # pinned instead is that it stays gone, beside the parent pin.
    parent_deleted = 'CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'hard', parent_deleted + '.md')), \
        f'the deleted {parent_deleted} doc is back; its fix deleted it'
    grandparent_deleted = 'CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'hard', grandparent_deleted + '.md')), \
        f'the deleted {grandparent_deleted} doc is back; it left with ' \
        f'its fix (8a7210684, fixed upstream by 0c2181b70)'
    dylib_gate_deleted = 'gate-dylib-generic-instances'
    assert not os.path.exists(os.path.join(HERE, 'bugs', dylib_gate_deleted + '.md')), \
        f'the deleted {dylib_gate_deleted} doc is back; it left with the ' \
        f'job re-enable'
    # The eval_eq bigbody-peak part-1 doc's two stale paths: the siblings
    # moved to bugs/mid/ and bugs/hard/; the citations named the current
    # directories. Both that doc and its sibling part 2 have since LANDED
    # and been deleted with the bigbody_proof measurement (the record
    # committed; refused, so the stem stays out of PROOF_MEMORY_MB), so the
    # assertions that read them -- the landed `{S}_win_frame` lemmas named,
    # the sibling pointer at its current path -- cannot see docs that are
    # gone. What is pinned instead is that both stay gone, and that the
    # prerequisite sub-part 2 (deleted with its fix: the chain blocks'
    # `{S}_win_frame` lemmas, cited from `_ret_and_terminal`) stays gone;
    # the `{S}_win_frame` naming itself is pinned by TestBridgeSimpset.
    bridge = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    peak_doc = bridge + '-part2-part2-part3-part1'
    assert not os.path.exists(os.path.join(HERE, 'bugs', 'hard', peak_doc + '.md')), \
        f'bugs/hard/{peak_doc}.md is back after the bigbody measurement ' \
        'landed and deleted it with its fix'
    sub2 = bridge + '-part2-part1-part2-part2'
    assert not os.path.exists(os.path.join(HERE, 'bugs', 'hard', sub2 + '.md')), \
        f'bugs/hard/{sub2}.md is back after its fix landed and deleted it'
    sib2 = bridge + '-part2-part2-part3-part2'
    assert not os.path.exists(os.path.join(HERE, 'bugs', 'hard', sib2 + '.md')), \
        f'bugs/hard/{sib2}.md is back after the bigbody measurement ' \
        'landed and deleted it with its fix'
    # The bracketed-method-field-set registration pin's two gate-doc
    # citations: the doc left with the job's re-enable (cd0d35ba3), so the
    # pin text names that commit instead of the path.
    bf_gate_deleted = 'gate-formal-bracketed-method-field-set'
    assert not os.path.exists(os.path.join(
            HERE, 'bugs', bf_gate_deleted + '.md')), \
        f'the deleted {bf_gate_deleted} doc is back; it left with the job ' \
        f're-enable'
    with open(os.path.join(HERE,
                           'test_suite_bracketed_method_field_set_regression.py'),
              encoding='utf-8') as f:
        text = f.read()
    assert 'bugs/' + bf_gate_deleted + '.md' not in text, \
        'the registration pin cites the deleted gate doc by path again'
    assert bf_gate_deleted + '.md' not in text, \
        'the registration pin cites the deleted gate doc again'
    assert 'cd0d35ba3' in text, \
        'the registration pin no longer names the gate-doc delete commit ' \
        'cd0d35ba3'
    # The two filing docs themselves leave with the fix.
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs',
                     'gate-doc-refs-ratchet-regress' + '.md')), \
        'the gate-doc-refs-ratchet-regress doc is back in the queue after ' \
        'its fix'


def test_gate_doc_refs_1742f2d0_gains_are_retargeted():
    """The 1742f2d0db gate filing (ledger: doc-refs last good d688f4bd33,
    first bad 8d83cab2cd, seen red at 1742f2d0db -- and the SAME run filed
    the regress-side half, whose job and doc are this file's registration
    and filing doc): the ratchet was red on master, alone, for two gains,
    each a citation in a file landed by the commit that deleted the cited
    doc --
      * the dangling-refs colon-fanout finding doc's own regex example
        quoted a fictional LAND doc by its `bugs/` path as the control
        citation, so the finding doc dangled from birth; 6b27e6d77 dropped
        the `bugs/` prefix from the sample, so the example no longer cites
        a doc that never existed; and
      * the formal-receiver-spelling registration pin quoted its gate
        doc's path in the very commit (4e47eab3f) that deleted that doc
        and re-enabled its job; the pin now names that commit instead.
    6b27e6d77 retargeted both gains and re-enabled `doc-refs`, its filing
    doc leaving with the fix; this round retires the regress-side filing
    doc and re-enables this file's job, so both jobs are enabled again
    (pinned below). The red reproduced alone on master (`--ratchet` exited
    1 naming both files), so it was not load. This pin asserts the citing
    texts themselves, not only a green ratchet, so raising a baseline
    ceiling cannot mask a reintroduced citation. The deleted stems are
    assembled below so this file does not itself become a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 1742f2d0 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    # Both filing docs leave with the fix, and both jobs come back enabled:
    # a marker on a job whose doc is gone is refused at registry load, and a
    # marker left on a green job is the half-retirement this file exists to
    # catch.
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    for job in ('doc-refs', 'doc-refs-ratchet-regress'):
        spec = suite.REGISTRY[job]
        assert not spec.disabled, \
            f'{job} is switched off again (disabled={spec.disabled!r}); its ' \
            f'1742f2d0 filing doc left with the fix, so the marker cannot ' \
            f'come back'
        assert not spec.expect, \
            f'{job} is marked known-failing again (expect={spec.expect!r})'
    for stem in ('gate-doc-refs', 'gate-doc-refs-ratchet-regress'):
        assert not os.path.exists(
            os.path.join(HERE, 'bugs', stem + '.md')), \
            f'the {stem} filing doc is back in the queue after its fix'
    # The colon-fanout finding doc LEFT WITH ITS FIX: REF's character class
    # now carries the `:` of the fanout-item spelling, so the census counts
    # the per-item pins and the ledger carries their raised ceilings. Its
    # deletion is pinned here the way every fixed doc's is, and its stem is
    # assembled so this pin does not itself cite the deleted doc by bare
    # stem. (The retargeted LAND-x example and the subject citation this pin
    # used to check inside the doc left with it.)
    colon_stem = 'DOCS_dangling_refs_blind_to_colon_' + 'fanout_item_docs'
    colon_doc = os.path.join(HERE, 'bugs', colon_stem + '.md')
    assert not os.path.exists(colon_doc), \
        'the colon-fanout finding doc is back in the queue after its fix; ' \
        'the hole it reported (REF could not see the `:` of a fanout-item ' \
        'citation) is closed, so the doc leaves with the fix'
    # The formal-receiver-spelling registration pin: its gate doc left
    # with the job's re-enable (4e47eab3f), so the pin text names that
    # commit instead of the path.
    receiver_gate_deleted = 'gate-formal-receiver-spelling'
    assert not os.path.exists(os.path.join(
        HERE, 'bugs', receiver_gate_deleted + '.md')), \
        'the deleted receiver-spelling gate doc is back; it left with ' \
        'the job re-enable'
    with open(os.path.join(
            HERE, 'test_suite_formal_receiver_spelling_regression.py'),
              encoding='utf-8') as f:
        receiver_text = f.read()
    assert 'bugs/' + receiver_gate_deleted + '.md' not in receiver_text, \
        'the receiver-spelling pin cites its deleted gate doc by path again'
    assert receiver_gate_deleted + '.md' not in receiver_text, \
        'the receiver-spelling pin cites its deleted gate doc again'
    assert '4e47eab3f' in receiver_text, \
        'the receiver-spelling pin no longer names the gate-doc delete / ' \
        're-enable commit 4e47eab3f'


def test_docs_ratchet_two_files_red_is_retired():
    """The worker-filed DOCS_ratchet_red_on_master_two_files report -- the
    ratchet red on master for two citations that predated the branch that
    filed it: the colon-fanout finding doc's own regex example quoting a
    fictional LAND doc, and the formal-receiver-spelling registration pin
    quoting its deleted gate doc -- recorded the same two gains the gate
    filed at 1742f2d0db. Both fixes are on master: REF's character class
    now carries the `:` of the fanout-item spelling and the finding doc
    left with it (a6eddfe5c), and the registration pin names its retarget
    commits instead of the deleted doc path (6b27e6d77; the text-level
    facts are pinned by test_gate_doc_refs_1742f2d0_gains_are_retargeted
    above). The report's causes are fixed, so the report leaves the queue
    with this pin -- one doc per bug: the gate-side filing already left
    with the fix, and a second doc for the same two gains is what let this
    one sit in the queue after the fix. What this pin adds over the
    canonical one: it carries no registration check, so it runs while the
    gate-doc-refs-ratchet-regress ledger doc is open and that job is
    switched off, and it pins that the green is the retarget and not a
    banked ceiling -- the receiver-spelling pin was over its 0 baseline at
    the filing and now carries no baseline entry at all, which is the
    warning the report itself carried (do NOT --write-baseline the two
    rows without the reasoning). The stems are assembled below so this
    file does not itself become a citation of a doc that no longer
    exists."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the two-files report was retired:\n' \
        f'{result.stdout}{result.stderr}'
    two_files = 'DOCS_ratchet_red_on_master_' + 'two_files'
    assert not os.path.exists(os.path.join(HERE, 'bugs', two_files + '.md')), \
        'the two-files ratchet-red report is back in the queue; its two ' \
        'causes are fixed on master, so a re-file takes a new name'
    assert dangling_refs_baseline.BASELINE.get(
        'test_suite_formal_receiver_spelling_regression.py', 0) == 0, \
        'a baseline entry was banked for the receiver-spelling pin; the ' \
        'report warned against banking its two rows instead of ' \
        'retargeting them'


def test_gate_doc_refs_847f30dc_gain_is_retargeted():
    """The 847f30dc58 gate filing (ledger: doc-refs last good c9bcb9cb40,
    first bad 847f30dc58, seen red at 847f30dc58 -- the integrate of the
    type-string-ratchet fix 90d612826): the ratchet was red at that commit
    for one gain, exiting 1 naming one file -- the --apply-peaks labelling
    finding doc (SUITE_apply_peaks_labels_any_run_a_full_gate) filed by
    90d612826 itself, which cited the type-string-ratchet gate doc by its
    `bugs/` path in the very commit that deleted that doc with its fix and
    re-enabled its job. The finding doc's own bug (the provenance label a
    one-job log gets) is still open tooling work, so the doc stays; its
    citation now names the fix commit 90d612826 instead of the deleted
    path (retargeted by 928002120). The red reproduced alone at 847f30dc58
    (`--ratchet` exited 1 naming that one file), so it was not load. This
    pin asserts the citing text itself, not only a green ratchet, so
    raising a baseline ceiling cannot mask a reintroduced citation. The
    deleted stem is assembled below so this file does not itself become a
    citation. The finding doc has since left with its own fix
    (52d161910), so the text assertions cannot read a doc that is gone;
    what is pinned instead is that it stays gone, beside the green
    ratchet and the enabled job."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the 847f30dc gain was retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    finding_rel = os.path.join(
        HERE, 'bugs', 'SUITE_apply_peaks_labels_any_run_a_full_gate' + '.md')
    assert not os.path.exists(finding_rel), \
        'the --apply-peaks labelling finding doc is back; it left with ' \
        'its fix (52d161910), so its retargeted text went with it -- a ' \
        're-filed occurrence takes a new doc name'
    # The filing doc leaves with the fix, and the job comes back enabled:
    # a marker on a job whose doc is gone is refused at registry load, and
    # a marker left on a green job is the half-retirement this file exists
    # to catch.
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    spec = suite.REGISTRY['doc-refs']
    assert not spec.disabled, \
        f'doc-refs is switched off again (disabled={spec.disabled!r}); ' \
        f'its 847f30dc58 filing doc left with the fix, so the marker ' \
        f'cannot come back'
    assert not spec.expect, \
        f'doc-refs is marked known-failing again (expect={spec.expect!r})'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'gate-doc-refs' + '.md')), \
        'the gate-doc-refs doc is back in the queue after its fix'


def test_gate_doc_refs_cf4aa5a3_xhard_park_not_live_citers():
    """The cf4aa5a367 gate filing (ledger: last good d688f4bd33, first
    bad 8d83cab2cd, seen red at cf4aa5a367): on that tree the ratchet
    itself was green and these pins were the stale half (one pin
    asserted a dylib part doc deleted that a later stack had re-filed;
    it left again in e9a209677). The park commit e403c4f80 then turned
    the ratchet red on master by itself, measured alone: its parent
    was green (540 prefixed / 90 bare) and e403c4f80 exited 1 naming
    14 parked files over a 0 baseline — frozen cold-resume snapshots
    citing paths as of their branches, docs since deleted or moved
    into the parked directory itself. Counting them would make every
    future park redden the gate until someone rewrites history in the
    snapshots.

    The fix prunes the parked prefix in `candidates()` (both its git
    and filesystem paths), the walk `tools/control.py`'s
    `doc_exists_for` already prunes for the live-doc question; a doc
    resumes by moving back to a class directory, which re-enters the
    walk with a worker on it. Resolution is untouched: a live citation
    OF a parked doc still resolves. The planted-corpus half is pinned
    in test_dangling_doc_refs.py; this pin asserts the tree-level
    facts: the ratchet is green, this job is enabled, the filing doc
    has left, the parked prefix is pruned from the candidates, and a
    live class-directory file still is a candidate. The parked record
    this pin first watched (the gate-gimple record) has since resumed
    to `bugs/hard/` (d52a74bb6) and left with its fix (513acde30), so
    no parked directory remains on this tree and the exclusion itself
    is proved by the planted corpus; what this pin adds is that the
    resumed record stays gone and the prune took nothing live. The
    parked stem is assembled below so this file does not itself become
    a citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the parked records stopped counting as ' \
        f'live citers:\n{result.stdout}{result.stderr}'
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    spec = suite.REGISTRY['doc-refs-ratchet-regress']
    assert not spec.disabled, \
        f'doc-refs-ratchet-regress is switched off again ' \
        f'(disabled={spec.disabled!r}); its cf4aa5a367 filing doc left ' \
        f'with the fix, so the marker cannot come back'
    assert not spec.expect, \
        f'doc-refs-ratchet-regress is marked known-failing again ' \
        f'(expect={spec.expect!r})'
    filing = 'gate-doc-refs-ratchet-regress' + '.md'
    assert not os.path.exists(os.path.join(HERE, 'bugs', filing)), \
        'the cf4aa5a367 filing doc is back in the queue; it leaves ' \
        'with the fix that re-enables this job'
    import dangling_doc_refs as d  # noqa: E402 — after the sys.path line
    parked = 'bugs/' + 'xhard/' + 'gate-gimple' + '.md'
    assert not os.path.exists(os.path.join(HERE, parked)), \
        'the gate-gimple parked record is back at its parked path; it ' \
        'resumed to bugs/hard/ (d52a74bb6) and left with its fix ' \
        '(513acde30) -- a re-filed occurrence takes a new name'
    got = d.candidates()
    assert parked not in got, \
        'a parked record is listed as a live citer again; the ' \
        'park commit class of gain is back'
    assert not any(p.startswith(d.PARKED_CITER_PREFIX) for p in got), \
        'candidates() returned a parked path; the prefix prune is gone'
    assert 'bugs/hard/README.md' in got, \
        'a live class-directory file dropped out of the walk with ' \
        'the parked prefix; the prune took too much'


def test_gate_doc_refs_b11f1eed_gains_are_retargeted():
    """The b11f1eed69 gate filing (ledger: last good 52c275088e, first bad
    c7fd5a36ac, a merge; seen red at b11f1eed69 on both this job and
    `doc-refs`): the ratchet was red on master, alone, for 38 files -- the
    unpark move artefact one round after the cf4aa5a3 pin above, plus four
    citations of docs deleted with their fixes.
      * thirty-four files cited a doc at its parked xhard/ path after the
        unpark moves took the docs to bugs/hard/ (the stdlib-closure doc
        to the bugs/ root); the GIR worklist part-9 part-2-part2 doc also
        cited its part-3 sibling at the root after that doc moved to
        bugs/hard/. Every such citation now names the class directory (or
        the root) the doc actually lives in -- the docs are open work, so
        a retarget rather than a delete is the fix;
      * the QA postcheckin doc named the formal-doc-truth filing by path
        in the commit that deleted it (562070486, landing b2e7e65a3);
      * the contextlib doc named the coro star-args str/double doc by
        path after 10ee514eb deleted it with its fix;
      * the recover-land part-2 doc named its parent part-1 doc by path
        after 8d17f3461 deleted it with its fix; and
      * the instance-module sidecar pin named the gate-gimple doc by path
        after 513acde30 deleted it when it re-enabled that job.
    The last four now name the bug and its fix commit instead of the
    deleted path. Both filing docs leave with the fix and both jobs come
    back enabled (pinned below). The red reproduced alone on master
    (`--ratchet` exited 1 naming 38 files), so it was not load. This pin
    asserts the citing texts themselves, not only a green ratchet, so
    raising a baseline ceiling cannot mask a reintroduced citation. The
    stems are assembled below so this file does not itself become a
    citation."""
    result = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'dangling_doc_refs.py'), '--ratchet'],
        capture_output=True, text=True, cwd=HERE)
    assert result.returncode == 0, \
        f'ratchet red after the b11f1eed69 gains were retargeted:\n' \
        f'{result.stdout}{result.stderr}'
    # Both filing docs leave with the fix, and both jobs come back enabled.
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    import suite  # noqa: E402 — after the sys.path line
    for job in ('doc-refs', 'doc-refs-ratchet-regress'):
        spec = suite.REGISTRY[job]
        assert not spec.disabled, \
            f'{job} is switched off again (disabled={spec.disabled!r}); its ' \
            f'b11f1eed69 filing doc left with the fix, so the marker cannot ' \
            f'come back'
        assert not spec.expect, \
            f'{job} is marked known-failing again (expect={spec.expect!r})'
    for stem in ('gate-doc-refs', 'gate-doc-refs-ratchet-regress'):
        assert not os.path.exists(
            os.path.join(HERE, 'bugs', stem + '.md')), \
            f'the {stem} filing doc is back in the queue after its fix'
    # The unpark retargets, one per shape: parked -> hard, parked -> root,
    # and root -> hard.
    diverges = 'the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)'
    assert os.path.exists(os.path.join(HERE, 'bugs', 'hard', diverges + '.md')), \
        f'{diverges} left bugs/hard/; its work is still open, so the ' \
        f'citations should have been retargeted, not the doc deleted'
    with open(os.path.join(HERE, 'bugs', 'hard', 'gate-native-dumpfull.md'),
              encoding='utf-8') as f:
        dumpfull_text = f.read()
    assert 'bugs/' + 'xhard/' + diverges + '.md' not in dumpfull_text, \
        'gate-native-dumpfull cites the diverges doc at its parked path again'
    assert 'bugs/hard/' + diverges + '.md' in dumpfull_text, \
        'gate-native-dumpfull lost its pointer to the diverges doc in bugs/hard/'
    closure = 'CODEGEN_python_stdlib_closure_compilation'
    assert os.path.exists(os.path.join(HERE, 'bugs', closure + '.md')), \
        f'{closure} left the bugs/ root; retarget the citer, do not delete it'
    with open(os.path.join(HERE, 'build_stdlib_dylib.py'),
              encoding='utf-8') as f:
        dylib_text = f.read()
    assert 'bugs/' + 'xhard/' + closure + '.md' not in dylib_text, \
        'build_stdlib_dylib cites the closure doc at its parked path again'
    assert 'bugs/' + closure + '.md' in dylib_text, \
        'build_stdlib_dylib lost its pointer to the closure doc at the root'
    part9p3 = 'GIR_selfhost_worklist-part9-part3'
    assert os.path.exists(os.path.join(HERE, 'bugs', 'focus', part9p3 + '.md')), \
        f'{part9p3} left bugs/focus/; retarget the citer, do not delete it'
    part9p2p2 = 'GIR_selfhost_worklist-part9-part2-part2'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'focus', part9p2p2 + '.md')), \
        f'the {part9p2p2} doc is back in the queue after its funcs/32 ' \
        'identical closure (a20n435); a re-filed occurrence takes a new name'
    # The four deleted-doc citations now name the bug and its fix commit.
    # The QA postcheckin part doc is superseded differently: it was itself
    # deleted when the formal-doc-truth peak-row refresh it existed solely
    # for landed, so its retargeted citation of the deleted gate filing is
    # gone with it. Stays-gone pins both lane docs so neither re-enters the
    # queue (a re-filed occurrence takes a new name).
    qa_part = 'QA_formal_postcheckin-part1'
    assert not os.path.exists(os.path.join(HERE, 'bugs', qa_part + '.md')), \
        f'the {qa_part} doc is back in the queue after its peak-row fix'
    assert not os.path.exists(os.path.join(
        HERE, 'bugs', 'hard', 'QA_formal_postcheckin' + '.md')), \
        'the QA_formal_postcheckin lane record is back in bugs/hard/ after its closure'
    coro_deleted = 'CODEGEN_coro_star_args_str_double_elements_yield_as_int'
    assert not os.path.exists(os.path.join(HERE, 'bugs', coro_deleted + '.md')), \
        f'the deleted {coro_deleted} doc is back; its fix deleted it'
    # The contextlib doc itself was deleted with its a20n490 fix
    # (4561041dd, 5eb5747c7, 58554b424), so its former citation of the
    # deleted coro star-args doc (fix commit 10ee514eb) is moot:
    # the doc is gone from both trees it lived in.
    for _ctx_dir in ('focus', 'hard'):
        assert not os.path.exists(os.path.join(
            HERE, 'bugs', _ctx_dir,
            'COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_'
            'something_not_a_structure_or_union.md')), \
            'the deleted-with-its-fix contextlib doc is back in bugs/' + _ctx_dir
    parent5 = 'GATE_red_recover-land_2026-11-02-part5'
    assert not os.path.exists(
        os.path.join(HERE, 'bugs', 'hard', parent5 + '.md')), \
        f'the deleted {parent5} doc is back; its fix deleted it'
    with open(os.path.join(HERE, 'bugs', 'hard', parent5 + '-part2.md'),
              encoding='utf-8') as f:
        part2_text = f.read()
    assert 'bugs/hard/' + parent5 + '.md' not in part2_text, \
        'the recover-land part-2 doc cites its deleted parent doc again'
    assert '8d17f3461' in part2_text, \
        'the recover-land part-2 doc no longer names its parent fix commit'
    with open(os.path.join(HERE, 'test_instance_module_object_links_sidecar.py'),
              encoding='utf-8') as f:
        sidecar_text = f.read()
    assert 'bugs/hard/' + 'gate-gimple' + '.md' not in sidecar_text, \
        'the sidecar pin cites the deleted gate-gimple doc again'
    assert '513acde30' in sidecar_text, \
        'the sidecar pin no longer names the gate-gimple delete commit'


if __name__ == '__main__':
    test_doc_is_deleted()
    test_ratchet_does_not_gain_after_doc_removal()
    test_round_2026_11_11_doc_is_deleted()
    test_round_2026_11_11_doc_not_over_ratchet_baseline()
    test_gate_doc_refs_ratchet_red_on_master_fixed()
    test_gate_doc_refs_ratchet_red_other_lanes_is_retired()
    test_two_preexisting_gains_are_pinned()
    test_gate_doc_refs_red_on_master_is_retired()
    test_gate_0751f8cb_gains_are_retargeted()
    test_gate_34f0a6cb_gain_is_retargeted()
    test_doc_refs_job_is_enabled()
    test_ratchet_regress_file_is_registered_in_check()
    test_gate_doc_refs_svc_and_gpu_citations_are_retargeted()
    test_gate_doc_refs_2026_12_09_gain_is_retargeted()
    test_gate_doc_refs_c57b6813_gains_are_retargeted()
    test_gate_doc_refs_af228_gains_are_retargeted()
    test_gate_doc_refs_9f6376bc_gains_are_retargeted()
    test_gate_doc_refs_688759c0_gains_are_retargeted()
    test_gate_doc_refs_bb5c5b23_and_2361498_gains_are_retargeted()
    test_gate_doc_refs_2026_12_10_gains_are_retargeted()
    test_land_pep750_tstring_proof_mod_decision_is_recorded()
    test_land_fix_replan_formal_eval_eq_mojo_decision_is_recorded()
    test_land_fix_replan_formal_eval_eq_mojo_2_decision_is_recorded()
    test_gate_doc_refs_90778e01_gains_are_retargeted()
    test_gate_doc_refs_2026_12_11_gains_are_retargeted()
    test_gate_doc_refs_e2263d592_gain_is_retargeted()
    test_gate_doc_refs_2d2d8670_gains_are_retargeted()
    test_gate_doc_refs_fb6edb74_gain_is_retargeted()
    test_gate_doc_refs_02ba526c_gains_are_retargeted()
    test_gate_doc_refs_1742f2d0_gains_are_retargeted()
    test_docs_ratchet_two_files_red_is_retired()
    test_gate_doc_refs_847f30dc_gain_is_retargeted()
    test_gate_doc_refs_cf4aa5a3_xhard_park_not_live_citers()
    test_gate_doc_refs_b11f1eed_gains_are_retargeted()
    print('regression: PASS')
