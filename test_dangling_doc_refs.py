#!/usr/bin/env python3
"""Tests for `tools/dangling_doc_refs.py --stale-verdicts`.

The checker reports a `bugs/` doc whose per-stem verdict-table row claims
something a fresh run does not produce (the instrument gap
`--stale-verdicts` closes: a verdict row that was never re-measured against a
fresh run).

The test's real job is the NEGATIVE CONTROL: a table with a deliberately
wrong row must be flagged, and a matching row must not, or the checker can
never fail and is not a checker. The freshness-of-truth half is exercised
with a stub `measure`, because running Lean per row is a manual campaign,
not a unit test.
"""
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'tools'))

import dangling_doc_refs as d

TABLE = """
| — | `keeps` | `lean-rejected` | the one that agrees | some owner |
| — | `flips` | `PASS` | a present-tense claim | — |
| — | `flips2` | `lean-rejected` | another | — |
| — | `oldrow` | was `lean-rejected` | history, skipped | — |
| — | `unmeasured` | not measured | skipped | — |
| — | `varies` | **PASS (2026-10-05)** | a dated PASS claim | — |
"""


# The stems the fixture's "ledger" knows; `verdict_claims` only reads a row whose
# stem the ledger has, which is the one parser both the committed-ledger report
# and this fresh-run mode share.
LEDGER = {s: ('lean-rejected', None, False) for s in
          ('keeps', 'flips', 'flips2', 'oldrow', 'unmeasured', 'varies')}


class StaleVerdictRows(unittest.TestCase):
    def test_a_deliberately_wrong_row_is_the_one_reported(self):
        with tempfile.TemporaryDirectory() as td:
            doc = os.path.join(td, 'FORMAL_fixture.md')
            with open(doc, 'w') as f:
                f.write(TABLE)
            stub = {'keeps': 'fail', 'flips': 'fail', 'flips2': 'pass',
                    'varies': 'pass'}
            rows = d.stale_verdict_rows([doc], lambda s: stub[s], LEDGER)
            self.assertEqual(
                [(r[2], r[3], r[4]) for r in rows],
                [('flips', 'pass', 'fail'),
                 ('flips2', 'fail', 'pass')])

    def test_a_matching_row_is_not_reported(self):
        with tempfile.TemporaryDirectory() as td:
            doc = os.path.join(td, 'FORMAL_fixture.md')
            with open(doc, 'w') as f:
                f.write(TABLE)
            stub = {'keeps': 'fail', 'flips': 'pass', 'flips2': 'fail',
                    'varies': 'pass'}
            self.assertEqual(d.stale_verdict_rows([doc], lambda s: stub[s], LEDGER),
                             [])

    def test_verdict_claims_skips_historical_rows(self):
        claims = list(d.verdict_claims(TABLE, LEDGER))
        self.assertEqual(
            sorted((s, c) for _n, s, c in claims),
            [('flips', 'proved'), ('flips2', 'lean-rejected'),
             ('keeps', 'lean-rejected'), ('varies', 'proved')])


    def test_stale_baseline_entries_reports_file_with_zero_citations(self):
        """Regression for MERGE_formal58: stale_baseline_entries must see
        a file whose citations were all fixed (absent from by_file)."""
        synth = {'a.py': [('X.md', 1)], 'b.py': [('Y.md', 1), ('Z.md', 2)],
                 'c.py': [], 'd.py': [('W.md', 3)]}
        synth = {rel: cites for rel, cites in synth.items() if cites}
        led = {'a.py': 1, 'b.py': 1, 'c.py': 2, 'd.py': 4}
        result = d.stale_baseline_entries(synth, led)
        self.assertEqual(result, {'c.py': (0, 2), 'd.py': (1, 4)})
        self.assertIn('c.py', result)
        self.assertEqual(result['c.py'], (0, 2))

    def test_deleted_bug_doc_specific_citations_rewritten(self):
        _, by_doc, by_file = d.find()
        # The two citations this bug named must be rewritten by symptom,
        # not by deleted doc path (see the deleted bug doc for context).
        gone = {('test_formal_hashlib.py', 'FORMAL_arm64_lsl_imm_is_wrong_for_'
                 'every_amount_above_8.md'),
                ('test_formal_run.py', 'FORMAL_arm64_lsl_imm_is_wrong_for_every_'
                 'amount_above_8.md')}
        still = [f'{f}: {n}' for f, n in sorted(gone)
                 if any(n == d for _, d in by_file.get(f, ()))]
        self.assertEqual(still, [],
                         f'still cited by deleted doc path: {still}; '
                         'rewrite by symptom (commit or doc name)')


class RatchetGreenRequiresBothClasses(unittest.TestCase):
    """A BARE-only gain must not be reported green.

    `main()`'s `--ratchet` branch used to test only the `bugs/`-prefixed half
    of `ratchet_verdict`, so a bare gain was printed as "no file gained a
    citation ... all at or below their baseline" and exited 0. That made
    `BARE_BASELINE` unenforceable: the failure reporter that names the bare
    baseline was unreachable for the one case it exists for. The decision is
    `ratchet_green`, shared with `main()`, so this exercises the condition the
    CLI actually takes.
    """

    def test_bare_only_gain_is_not_green(self):
        prefixed, bare = d.ratchet_verdict(
            {}, {'bugs/TMP_x': [('gone.md', 1)]}, {}, {})
        self.assertEqual(prefixed, [])
        self.assertEqual(bare, [('bugs/TMP_x', 1, 0)])
        self.assertFalse(d.ratchet_green(prefixed, bare),
                         'a bare gain was judged green because the prefixed '
                         'half was clean')

    def test_clean_corpus_is_green(self):
        self.assertTrue(d.ratchet_green(*d.ratchet_verdict({}, {}, {}, {})))


class FallbackCandidatesExcludeTheLedger(unittest.TestCase):
    """The filesystem fallback must apply the `SELF_PATH` exclusion too.

    `candidates()` has two paths, and only the `git ls-files` one dropped
    `tools/dangling_refs_baseline.py`. The fallback is taken whenever git
    cannot answer — a source export has no `.git`, so the census there walks
    the filesystem — and the ledger's whole content is the names of deleted
    docs that other files still cite. Scanning it made the ledger look like a
    citer of every one of them, so `--ratchet` reported two fresh gains in an
    export of the very commit that is green in a checkout: two answers for two
    copies of one commit, which is the failure class the module's docstring
    names.
    """

    def _fallback_candidates(self, returncode, stdout):
        proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                           returncode, stdout, '')
        with mock.patch('subprocess.run', return_value=proc):
            return d.candidates()

    def test_ledger_is_not_a_candidate_when_git_fails(self):
        got = self._fallback_candidates(128, '')
        self.assertNotIn(d.SELF_PATH, got,
                         'the ratchet ledger is being scanned as a citer of '
                         'the deleted docs it records')
        self.assertIn('test_dangling_doc_refs.py', got,
                      'the fallback dropped ordinary files as well as the '
                      'ledger')

    def test_ledger_is_not_a_candidate_when_git_returns_nothing(self):
        got = self._fallback_candidates(0, '')
        self.assertNotIn(d.SELF_PATH, got)


class FixtureExemptFileIsNotACiter(unittest.TestCase):
    """`tools/test_swarm_rescue.py`'s doc paths are synthetic fixture DATA.

    That file exists to test a survey whose premise is a doc that is NOT
    on master, so its fixtures name hypothetical bug docs on purpose. A
    textual walk cannot tell data from prose, so it counted those
    fixtures as dangling citations and the ratchet went red on a tree
    whose only "citations" from the file were the fixtures. The fix is
    one named exemption in the walk, reason recorded beside it — not a
    ceiling (that would lock non-citations in as debt and hide the next
    real citation in the same file behind them), and not a pattern over
    test files (a real citation in any other test file must still
    count; `test_suite.py`'s negative controls stay in the walk for the
    same reason).

    The planted corpus is built stem-and-suffix joined at runtime,
    because this file is scanned by the same walk and a literal doc path
    here would be counted as a citation in THIS file. The control file
    at a non-exempt path carries identical lines and MUST be counted in
    both classes, or the exemption proves nothing.
    """

    def _plant(self, root, rel):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('see ' + 'bugs/' + 'CODEGEN_foo' + '.md' + '\n')
            f.write('see ' + 'CODEGEN_bar' + '.md' + '\n')

    def test_exempt_fixture_file_is_not_counted_but_a_control_is(self):
        exempt = 'tools/test_swarm_rescue.py'
        control = 'tools/test_control_fixture.py'
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs'))
            self._plant(td, exempt)
            self._plant(td, control)
            # Force the filesystem fallback (as the candidates test above
            # does): the temp root is not the tracked tree, so `git
            # ls-files` there must not decide what gets scanned.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                               128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _pref_doc, pref_file = d.find()
                _bare_doc, bare_file = d.bare_find()
        self.assertNotIn(exempt, pref_file,
                         'fixture paths in the exempt file were counted '
                         'as citations of deleted docs')
        self.assertNotIn(exempt, bare_file,
                         'bare fixture paths in the exempt file were '
                         'counted as citations of deleted docs')
        self.assertIn(('CODEGEN_foo' + '.md', 1), pref_file.get(control, []),
                      'the identical prefixed line at a non-exempt path '
                      'must still be counted')
        self.assertIn(('CODEGEN_bar' + '.md', 2), bare_file.get(control, []),
                      'the identical bare line at a non-exempt path must '
                      'still be counted')


class ParkedXhardIsNotACiter(unittest.TestCase):
    """A parked record under the xhard directory is not a live citer.

    The cf4aa5a367 gate filing (first bad 8d83cab2cd; the park commit
    e403c4f80 is the segment that actually turned the ratchet red, on
    the tree measured for this pin): parked cold-resume records are
    frozen snapshots written on their branches, so they cite paths as
    of then — docs since deleted or moved. Counting them made
    `--ratchet` red on a tree whose every LIVE file was at or below its
    ceiling. The fix prunes the parked prefix in `candidates()` (both
    the git and filesystem paths), mirroring `tools/control.py`'s
    `doc_exists_for`, which prunes the same directory from the live-doc
    walk. It does NOT prune resolution: a live citation OF a parked doc
    still resolves, because `existing_docs()` still lists it.

    The planted corpus is built stem-and-suffix at runtime, as in
    `FixtureExemptFileIsNotACiter` above, because this file is scanned
    by the same walk. The control at a live path carries identical
    lines and MUST be counted in both classes, or the exclusion proves
    nothing; the live citer of the parked doc MUST NOT be counted, or
    the resolution half of the fix is broken.
    """

    def _plant(self, root, rel, lines):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('\n'.join(lines) + '\n')

    def test_parked_citer_is_not_counted_but_live_controls_are(self):
        parked_doc = 'bugs/' + 'xhard/PARKED_fixture' + '.md'
        parked_citer = 'bugs/' + 'xhard/CODEGEN_parked_citer' + '.md'
        control = 'bugs/' + 'CODEGEN_control_citer' + '.md'
        live_citer = 'bugs/' + 'CODEGEN_live_citer' + '.md'
        dangling_lines = ['see ' + 'bugs/' + 'CODEGEN_foo' + '.md',
                          'see ' + 'CODEGEN_bar' + '.md']
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs', 'xhard'))
            self._plant(td, parked_doc, ['parked record'])
            self._plant(td, parked_citer, dangling_lines)
            self._plant(td, control, dangling_lines)
            self._plant(td, live_citer,
                        ['see ' + parked_doc])
            # Force the filesystem fallback (as the candidates tests
            # above do): the temp root is not the tracked tree, so
            # `git ls-files` there must not decide what gets scanned.
            # The git path applies the same prefix filter; the
            # fallback is the path this planted corpus can exercise.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                                128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _pref_doc, pref_file = d.find()
                _bare_doc, bare_file = d.bare_find()
                got = d.candidates()
        self.assertNotIn(parked_citer, got,
                         'a parked record is listed as a live citer')
        self.assertIn(control, got,
                      'the live control dropped out of the walk with '
                      'the parked prefix')
        self.assertNotIn(parked_citer, pref_file,
                         'citations inside a parked record were counted '
                         'as live gains over its 0 ceiling')
        self.assertNotIn(parked_citer, bare_file,
                         'bare citations inside a parked record were '
                         'counted as live gains over its 0 ceiling')
        self.assertIn(('CODEGEN_foo' + '.md', 1), pref_file.get(control, []),
                      'the identical prefixed line at a live path '
                      'must still be counted')
        self.assertIn(('CODEGEN_bar' + '.md', 2), bare_file.get(control, []),
                      'the identical bare line at a live path '
                      'must still be counted')
        self.assertNotIn(live_citer, pref_file,
                         'a live citation OF a parked doc was counted '
                         'as dangling; resolution must keep listing '
                         'parked docs as existing')


class StaleParkedPathCitations(unittest.TestCase):
    """A hand resume must not leave citers pointing at the parked path.

    The unpark filing's step 3: a doc resumes by a hand move out of the
    parked directory, and nothing rewrites its citers on the way back, so
    every citation at the parked path dangles. For `.md`/`.py` citers
    `--ratchet` catches that as a gain; for `.mojo`/`.lean` citers the
    dangling walk never scans the file (measured 2026-12-14: the one live
    stale citation in the tracked tree sat in a formal hostmod `.mojo`), so
    this guard is the only check that sees it. It lives beside the parked-
    citer pin above because the two are the two halves of the parked prefix:
    parked records do not CITE, and live files must not cite a RESUMED doc
    at the parked path. The live-tree half fails naming the citer and the
    doc's live path, so the fix at a resume is the retarget this guard asks
    for.

    The planted corpus is built stem-and-suffix at runtime, as in
    `ParkedXhardIsNotACiter` above, because this file is scanned by the same
    walk. Its controls pin the classification, or the guard proves nothing:

    - a `.mojo` citer of a resumed doc at its parked path MUST be flagged
      (the negative control, and the suffix reach `find()` does not have);
    - a `.py` citer of a STILL-parked doc at the parked path must not be
      (it resolves; live files cite parked docs legitimately);
    - a citation of a doc that is NOWHERE must not be flagged HERE (that is
      `find()`'s gone-doc case and the ratchet's ledger);
    - a frozen parked record citing the resumed doc at its parked path
      must not be (the parked prefix prune, `ParkedXhardIsNotACiter`).
    """

    def _plant(self, root, rel, lines):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('\n'.join(lines) + '\n')

    def _at(self, directory, stem):
        return 'bugs/' + directory + '/' + stem + '.md'

    def test_planted_corpus_flags_only_the_resumed_doc_at_its_parked_path(self):
        resumed, parked, gone = 'RESUMED_fixture', 'PARKED_fixture', 'GONE_fixture'
        with tempfile.TemporaryDirectory() as td:
            self._plant(td, self._at('hard', resumed), ['# resumed doc'])
            self._plant(td, self._at('xhard', parked), ['# parked doc'])
            self._plant(td, self._at('xhard', 'frozen_citer'),
                        ['see ' + self._at('xhard', resumed)])
            self._plant(td, 'planted.mojo',
                        ['see ' + self._at('xhard', resumed)])
            self._plant(td, 'planted.py',
                        ['see ' + self._at('xhard', parked),
                         'see ' + self._at('xhard', gone)])
            self._plant(td, 'planted.md',
                        ['see ' + self._at('hard', resumed)])
            # Filesystem fallback, as the planted-corpus tests above: the
            # temp root is not the tracked tree, so `git ls-files` there
            # must not decide what gets scanned.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                                128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                rows = d.stale_parked_citations(root=td)
        self.assertEqual(
            rows,
            [('planted.mojo', 1, resumed + '.md',
              self._at('hard', resumed))],
            'the planted corpus was not classified as pinned: only the '
            '.mojo citation of the resumed doc at its parked path is stale')

    def test_live_tree_has_no_stale_parked_path_citation(self):
        rows = d.stale_parked_citations()
        self.assertEqual(
            rows, [],
            'a resumed doc is still cited at its parked path; retarget '
            'each citation to the live path in its tuple: %r' % (rows,))


class FanoutColonCitationIsSeen(unittest.TestCase):
    """The fanout-item spelling `bugs/<fanout>:<file>.md` must be extracted.

    Regression for the colon-fanout finding doc (deleted with its fix): REF's
    character class excluded `:`, so a citation of a per-item gate doc — the
    spelling the gate ledger auto-files for a fanout's items, and the one
    `tools/suite.py`'s `_split` keys on — was invisible to the census and the
    ratchet. A file could cite a deleted per-item doc with no census row, no
    ceiling and no `--ratchet` failure, which is the surviving-citation failure
    mode the BARE half exists to end.

    The corpus is assembled stem-and-suffix at runtime because this file is
    scanned by the same walk and a literal fanout path here would be counted
    as a citation of a doc that does not exist — the pattern
    `FixtureExemptFileIsNotACiter` uses for the same reason.
    """

    # The real spelling family, assembled so this file never carries the
    # literal: a gate fanout parent and one of its items.
    _FANOUT = 'gate-bootstrap-stage2-dumps'
    _ITEM = 'fire_main.py'

    def _colon_ref(self):
        return 'bugs/' + self._FANOUT + ':' + self._ITEM + '.md'

    def test_ref_extracts_the_colon_fanout_spelling(self):
        line = 'see ' + self._colon_ref() + ' and nothing else'
        self.assertEqual(d.REF.findall(line),
                         [self._FANOUT + ':' + self._ITEM + '.md'])

    def test_find_counts_a_citation_of_a_deleted_fanout_item_doc(self):
        # A doc that EXISTS in the planted tree: its citation must NOT be
        # reported, so the test cannot pass by reporting everything.
        live = 'gate-live-control.md'
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs'))
            with open(os.path.join(td, 'bugs', live), 'w') as f:
                f.write('# a live control doc\n')
            for rel, text in (('citer.py', 'see ' + self._colon_ref()),
                              ('control.py', 'see ' + 'bugs/' + live)):
                with open(os.path.join(td, rel), 'w') as f:
                    f.write(text + '\n')
            # Force the filesystem fallback (as the candidates test above
            # does): the temp root is not the tracked tree, so `git
            # ls-files` there must not decide what gets scanned.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                               128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _by_doc, by_file = d.find()
        self.assertIn((self._FANOUT + ':' + self._ITEM + '.md', 1),
                      by_file.get('citer.py', []),
                      'the fanout-item citation was not extracted; the census '
                      'cannot see per-item gate docs because the `:` is '
                      'outside REF\'s character class')
        self.assertNotIn(live, by_file.get('control.py', []),
                         'a citation of a doc that exists was reported')


# The hard-bug index is hand-maintained prose, so nothing but these two checks
# ever compares it with the directory it indexes. Both were false at once on
# 2026-10-29: nine of the names it cited were deleted docs, and three live docs
# had no row at all.
HARD = os.path.join(HERE, 'bugs', 'hard')
HARD_INDEX = os.path.join(HARD, 'README.md')
DOC_NAME = re.compile(r'(?<![\w.-])([A-Za-z0-9_][A-Za-z0-9_.-]*\.md)(?![\w-])')
# Homes scanned when resolving a name the hard index mentions.  Includes
# doc/ because the index may carry a pointer to a workflow doc that lives
# outside bugs/ (e.g. doc/SELFHOST_DIVERGENCE_WORKFLOW.md).
HARD_INDEX_HOMES = (HARD, os.path.join(HERE, 'bugs'), HERE,
                    os.path.join(HERE, 'doc'))


def _index_names():
    with open(HARD_INDEX) as f:
        return set(DOC_NAME.findall(f.read()))


class HardIndexIsTrue(unittest.TestCase):
    def test_every_doc_the_index_names_exists(self):
        missing = sorted(n for n in _index_names()
                         if not any(os.path.exists(os.path.join(h, n))
                                    for h in HARD_INDEX_HOMES))
        self.assertEqual(missing, [])

    def test_doc_directory_is_scanned(self):
        # The hard index may point at a workflow doc that lives outside
        # bugs/ (e.g. doc/SELFHOST_DIVERGENCE_WORKFLOW.md). The existence
        # scan must cover doc/ or a live pointer is reported missing.
        # Regression: SUITE_hard_index_stale_rows.
        self.assertIn(os.path.join(HERE, 'doc'), HARD_INDEX_HOMES)

    def test_every_hard_doc_is_indexed(self):
        on_disk = {f for f in os.listdir(HARD)
                   if f.endswith('.md') and f != 'README.md'}
        self.assertEqual(sorted(on_disk - _index_names()), [])


# `--ratchet`'s green path used to test only the `bugs/`-prefixed half
# (`if not regressions:`), so a BARE-only gain fell through to `return 0` while
# the green sentence -- printed from the same walk that found the gain -- said
# "all at or below their baseline". `test_suite.py`'s BARE row was red on
# exactly that file. Pin both directions: a BARE-only gain fails, and the same
# corpus with an empty BARE half stays green (so the pin cannot pass by making
# the check always fail).
class RatchetFailsOnBareOnlyGain(unittest.TestCase):
    # Deliberately NOT `.md`-shaped: this file is scanned by the same walker,
    # so a doc-shaped literal here would be read as a citation of a deleted doc
    # and fail the ratchet. The verdict only compares a citing file's count
    # against its ceiling, so the spelling does not matter to the check.
    _CITER = 'bugs/PLANTED_CITER_FOR_BARE_GAIN'
    _DELETED = 'PLANTED_DELETED_DOC_NOT_ON_DISK'

    def _run_ratchet(self, prefixed, bare):
        with mock.patch.object(d, 'find',
                               return_value=({}, {}, prefixed)), \
             mock.patch.object(d, 'bare_find',
                               return_value=({}, bare)), \
             mock.patch.object(d, 'stale_baseline_entries', return_value={}), \
             mock.patch('sys.argv', ['dangling_doc_refs.py', '--ratchet']), \
             mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            rc = d.main()
        return rc, out.getvalue()

    def test_a_bare_only_gain_exits_nonzero_and_names_the_file(self):
        rc, text = self._run_ratchet(
            {}, {self._CITER: [(self._DELETED, 1)]})
        self.assertEqual(rc, 1, f'a BARE-only gain was reported as green: {text}')
        self.assertIn(self._CITER, text,
                      'the failure does not name the file that gained')

    def test_the_same_corpus_with_a_clean_bare_half_is_green(self):
        rc, text = self._run_ratchet({}, {})
        self.assertEqual(rc, 0, f'a clean corpus was red: {text}')
        self.assertIn('no file gained a citation', text)


class SkipArgIsAccepted(unittest.TestCase):
    """--skip is repeatable and must not crash argparse (regression)."""

    def _run(self, extra):
        with mock.patch.object(d, 'find',
                               return_value=({}, {}, {})), \
             mock.patch.object(d, 'bare_find',
                               return_value=({}, {})), \
             mock.patch.object(d, 'stale_baseline_entries', return_value={}), \
             mock.patch('sys.argv',
                        ['dangling_doc_refs.py', '--ratchet'] + extra), \
             mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            rc = d.main()
        return rc, out.getvalue()

    def test_skip_arg_does_not_crash_argparse(self):
        # default=() + action='append' made this raise AttributeError.
        rc, _ = self._run(['--skip', 'nonexistent.txt'])
        self.assertEqual(rc, 0)

    def test_skip_arg_is_forwarded_to_find(self):
        with mock.patch.object(d, 'find',
                               return_value=({}, {}, {})) as find, \
             mock.patch.object(d, 'bare_find',
                               return_value=({}, {})), \
             mock.patch.object(d, 'stale_baseline_entries', return_value={}), \
             mock.patch('sys.argv',
                        ['dangling_doc_refs.py', '--ratchet',
                         '--skip', 'a.txt', '--skip', 'b.txt']), \
             mock.patch('sys.stdout', new_callable=io.StringIO):
            rc = d.main()
        self.assertEqual(rc, 0)
        self.assertEqual(find.call_args.kwargs['skip'], {'a.txt', 'b.txt'})


# The gate doc for this file's job claims the job is red on master and says to
# delete itself when the job is green there. It ran that cycle twice in one
# day: master 8f7e64375 (2026-11-19) deleted it with the index sync, the job
# went red again (a live doc with no index row) and the integrator re-filed it
# (ef7029347); the re-filing's cause was closed (that doc went in merge
# 76bfc1b8d, the c_common rows with ae81bbf68/d960ce50f) and the job has been
# green since, but the re-filed doc sat behind. Pin its deletion: if this file
# is red, the doc's claim is live and the real failure is beside this one; if
# this file is green, the doc is stale.
class GateDocOfGreenJobIsDeleted(unittest.TestCase):
    def test_gate_doc_for_green_job_is_deleted(self):
        # Stem joined at runtime for the same reason as the planted
        # citations above: this file is scanned by the dangling walk, and a
        # literal doc path here would itself be counted as a citation of the
        # deleted gate doc the moment it is gone.
        doc = os.path.join(HERE, 'bugs',
                           'gate-doc-refs-stale-verdicts' + '.md')
        self.assertFalse(
            os.path.exists(doc),
            'the gate doc for the doc-refs-stale-verdicts job (deleted with '
            '8f7e64375, re-filed by ef7029347) is in the tree; its own rule is '
            'to exist only while the job is red, and every check in this file '
            'has passed, so it is stale')


class UnmergedPathIsCandidateOnce(unittest.TestCase):
    """An unmerged path is listed by `git ls-files` once per index stage.

    A conflict resolved in the working tree but not yet `git add`ed is in the
    UNMERGED state, and `git ls-files -z` reports that path up to three times
    (base, ours, theirs). `candidates()` used to return that list as-is, so
    the walk scanned the file three times and its citation count tripled: a
    phantom ratchet GAIN on content that had not changed. A file is one
    citer however the index describes it, so the list must be unique.
    """

    def _git_candidates(self, stdout):
        proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                           0, stdout, '')
        with mock.patch('subprocess.run', return_value=proc):
            return d.candidates()

    def test_unmerged_path_appears_once(self):
        stdout = 'tools/a.py\0tools/c.py\0tools/b.py\0tools/b.py\0tools/b.py\0'
        got = self._git_candidates(stdout)
        self.assertEqual(len(got), len(set(got)),
                         f'candidates() lists a path more than once: {got}')
        self.assertIn('tools/b.py', got)
        self.assertIn('tools/a.py', got)


class MojoCitationsAreWalked(unittest.TestCase):
    """The dangling walk must scan `.mojo` files, and must not mistake the
    wrapped tail of a `bugs/` path for a bare citation.

    The walk's suffixes used to be `.md` and `.py` only. A `.mojo` file's
    comment prose cites bug docs the same way those do, so a deleted doc left
    a dangling citation there with nothing red; the parked-path guard caught
    only stale parked paths, and only for files it happened to scan.  The
    planted corpus is built stem-and-suffix at runtime because this test file
    is itself scanned by the walk.
    """

    def _plant(self, root, rel, lines):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('\n'.join(lines) + '\n')

    def test_prefixed_and_bare_citations_in_mojo_are_reported(self):
        prefixed = 'PLANTED_mojo' + '_deleted' + '.md'
        bare = 'PLANTED_bare' + '_deleted' + '.md'
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs'))
            self._plant(td, 'formal/planted.mojo',
                        ['# see bugs/' + prefixed,
                         '# see ' + bare])
            # Force the filesystem fallback, as the planted-corpus tests
            # above do: the temp root is not the tracked tree, so
            # `git ls-files` there must not decide what gets scanned.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                               128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _by_doc, by_file = d.find()
                _bare_doc, bare_file = d.bare_find()
        self.assertIn((prefixed, 1), by_file.get('formal/planted.mojo', []),
                      'a prefixed citation in a .mojo file was invisible to '
                      'the walk')
        self.assertIn((bare, 2), bare_file.get('formal/planted.mojo', []),
                      'a bare citation in a .mojo file was invisible to the '
                      'walk')

    def test_wrapped_tail_of_a_prefixed_path_is_not_a_bare_citation(self):
        # The complete path is live; its first line is written only up to the
        # underscore before the wrapped basename tail.  The tail must not be
        # reported as a bare citation of a doc named just by that tail.
        present = 'PLANTED_present_same_' + 'Im' + 'age.md'
        control = 'PLANTED_control' + '_missing' + '.md'
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs'))
            self._plant(td, 'bugs/' + present, ['# a live doc'])
            self._plant(td, 'planted.py',
                        ['# see `bugs/' + 'PLANTED_present_same_',
                         '# ' + 'Im' + 'age.md`, which is live'])
            self._plant(td, 'control.py', ['# see ' + control])
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                               128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _by_doc, by_file = d.find()
                _bare_doc, bare_file = d.bare_find()
        self.assertNotIn('planted.py', bare_file,
                         'the wrapped tail of a prefixed path was counted as '
                         'a bare citation')
        self.assertNotIn('planted.py', by_file,
                         'a live wrapped citation was reported as dangling')
        self.assertIn((control, 1), bare_file.get('control.py', []),
                      'an unwrapped bare citation on a normal line must '
                      'still be reported')


class WrappedPrefixedCitationsAreWalked(unittest.TestCase):
    """A `bugs/` path wrapped across physical lines must be read whole.

    The walks used to read one physical line at a time, so a wrapped
    citation was invisible in both classes: the first line carried no
    complete path, and the second carried only the tail, which the bare
    walk could mistake for a standalone bare citation. The planted corpus
    covers the three leader shapes the tree writes (a `#` comment, a bare
    `.md` paragraph and a `//` comment in a `.mojo` file), a path wrapped
    twice, a live-doc control that must resolve rather than report, and an
    unwrapped control that must still be counted. Names are assembled at
    runtime, as in the classes above, because this file is itself scanned
    by the walk -- which now joins lines, so a literal split across two
    source lines here would be counted too.
    """

    def _plant(self, root, rel, lines):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('\n'.join(lines) + '\n')

    def _names(self):
        gone_head, gone_tail = 'PLANTED_gone_wrapped_', 'TailSheet' + '.md'
        live_head, live_tail = 'PLANTED_live_wrapped_', 'ReportSheet' + '.md'
        md_head, md_tail = 'PLANTED_gone_paragraph_', 'Endmark' + '.md'
        mojo_a = 'PLANTED_gone_mojo_three_'
        mojo_b, mojo_c = 'PartAlpha', 'PartBeta' + '.md'
        plain = 'PLANTED_gone_plain' + '.md'
        return (gone_head, gone_tail, live_head, live_tail,
                md_head, md_tail, mojo_a, mojo_b, mojo_c, plain)

    def _corpus(self, td):
        (gone_head, gone_tail, live_head, live_tail, md_head, md_tail,
         mojo_a, mojo_b, mojo_c, plain) = self._names()
        gone, live = gone_head + gone_tail, live_head + live_tail
        gone_md = md_head + md_tail
        gone_mojo = mojo_a + mojo_b + mojo_c
        os.makedirs(os.path.join(td, 'bugs'))
        self._plant(td, 'bugs/' + live, ['# a live doc'])
        self._plant(td, 'planted.py',
                    ['# see `bugs/' + gone_head,
                     '# ' + gone_tail + '`, the measurement',
                     '# see `bugs/' + live_head,
                     '# ' + live_tail + '`, which is live',
                     '# see `bugs/' + plain])
        self._plant(td, 'planted.md',
                    ['See `bugs/' + md_head, md_tail + ' for details.'])
        self._plant(td, 'planted.mojo',
                    ['// see `bugs/' + mojo_a,
                     '// ' + mojo_b,
                     '// `' + mojo_c + '`'])
        return gone, live, gone_md, gone_mojo, plain

    def test_wrapped_prefixed_citations_are_seen_in_every_file_class(self):
        with tempfile.TemporaryDirectory() as td:
            gone, live, gone_md, gone_mojo, plain = self._corpus(td)
            # Force the filesystem fallback, as the planted-corpus tests
            # above do: the temp root is not the tracked tree, so
            # `git ls-files` there must not decide what gets scanned.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                                128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _by_doc, by_file = d.find()
                _bare_doc, bare_file = d.bare_find()
        self.assertIn((gone, 1), by_file.get('planted.py', []),
                      'a wrapped prefixed citation in a comment was '
                      'invisible to find()')
        self.assertIn((plain, 5), by_file.get('planted.py', []),
                      'an unwrapped prefixed citation stopped being '
                      'counted next to a wrapped one')
        self.assertIn((gone_md, 1), by_file.get('planted.md', []),
                      'a wrapped prefixed citation in a paragraph was '
                      'invisible to find()')
        self.assertIn((gone_mojo, 1), by_file.get('planted.mojo', []),
                      'a path wrapped twice was invisible to find()')
        self.assertNotIn(live, [n for n, _n in by_file.get('planted.py', [])],
                         'a wrapped citation of a live doc was reported '
                         'as dangling instead of resolving')
        for rel in ('planted.py', 'planted.md', 'planted.mojo'):
            self.assertNotIn(rel, bare_file,
                             'the tail of a wrapped prefixed path in %s '
                             'was counted as a bare citation' % rel)

    def test_sanitize_rewrites_a_wrapped_dangling_citation_only(self):
        (gone_head, gone_tail, live_head, live_tail, *_rest) = self._names()
        gone, live = gone_head + gone_tail, live_head + live_tail
        live_lines = ('# see `bugs/' + live_head + '\n# ' + live_tail
                      + '`, which is live')
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs'))
            self._plant(td, 'bugs/' + live, ['# a live doc'])
            text = ('# see `bugs/' + gone_head + '\n# ' + gone_tail
                    + '`, the measurement\n' + live_lines + '\n')
            out = d.sanitize_text(text, root=td)
        self.assertNotIn('bugs/' + gone, out,
                         'a wrapped dangling citation survived '
                         'sanitize_text, so a landed doc quoting it '
                         'would carry the citation the ratchet now sees')
        self.assertIn(gone[:-3] + ' (deleted)', out,
                      'the wrapped dangling citation was not rewritten '
                      'to the bare stem plus "(deleted)"')
        self.assertIn(live_lines, out,
                      'a wrapped citation of a live doc was rewritten '
                      'instead of left untouched, line breaks included')


class LeanCitationsAreWalked(unittest.TestCase):
    """The dangling walk must scan `.lean` files, in both citation classes.

    The walk's suffixes used to stop at `.mojo`. A `.lean` file's comment
    prose cites bug docs the same way a `.mojo` file's does, so a deleted
    doc left dangling citations in `lib/` (23 prefixed and one bare,
    measured 2026-12-15) with nothing red; the parked-path guard scanned
    `.lean` but answered only the stale-parked-path question. The planted
    corpus is built stem-and-suffix at runtime because this test file is
    itself scanned by the walk.
    """

    def _plant(self, root, rel, lines):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('\n'.join(lines) + '\n')

    def test_prefixed_and_bare_citations_in_lean_are_reported(self):
        prefixed = 'PLANTED_lean' + '_deleted' + '.md'
        bare = 'PLANTED_bare' + '_deleted' + '.md'
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'bugs'))
            self._plant(td, 'lib/planted.lean',
                        ['-- see bugs/' + prefixed,
                         '-- see ' + bare])
            # Force the filesystem fallback, as the planted-corpus tests
            # above do: the temp root is not the tracked tree, so
            # `git ls-files` there must not decide what gets scanned.
            proc = subprocess.CompletedProcess(['git', 'ls-files', '-z'],
                                               128, '', '')
            with mock.patch.object(d, 'ROOT', td), \
                    mock.patch('subprocess.run', return_value=proc):
                _have, _by_doc, by_file = d.find()
                _bare_doc, bare_file = d.bare_find()
        self.assertIn((prefixed, 1), by_file.get('lib/planted.lean', []),
                      'a prefixed citation in a .lean file was invisible to '
                      'the walk')
        self.assertIn((bare, 2), bare_file.get('lib/planted.lean', []),
                      'a bare citation in a .lean file was invisible to the '
                      'walk')


if __name__ == '__main__':
    unittest.main()
