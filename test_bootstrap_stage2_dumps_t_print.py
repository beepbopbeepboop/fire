"""Regression test: the bootstrap-stage2-dumps per-item reds are cascade artifacts.

`bootstrap-stage2-dumps` is the fanout that runs the `stage2/mojo` binary over
every bootstrap source. At `c0182fd3` its producer (`bootstrap-stage2-cc`) was
disabled, so `stage2/mojo` was never built, and the scheduler of that day
satisfied deps on DISABLED — so all fifty items ran against a binary that did
not exist and died in a second with `FileNotFoundError: './mojo'`. Nothing in
any item was broken: one red producer was auto-filed as fifty per-item docs.

Two of those items are pinned here, and the shape of the resolution is the same
for both — the doc goes, because the item was never the bug:

- `t_print.mojo` — the item this file was created for (the first one whose
  deletion the gate ran a pin over).
- `fire_main.py` — added 2026-12-12 with the rescue of
  `work/fix-proof-fix-gate-bootstrap-stage2-dumps-fire-main-py`. That branch's
  only commit deletes this item's doc, which this tree's master lineage had
  already consolidated away into the parent gate doc (deleted 2026-12-31)
  (`test_bootstrap_stage2_dumps_skip.py` is where the wider deleted-doc list
  lives). The item's own input is sound, so this file also executes its dump.

The producer has been enabled since `54a69ed1c`; the FANOUT's own `disabled=`
marker was under the parent doc until the 2026-12-13 blockers (fire.py and
myinterpreter.py compiled dumps) were fixed on master (2026-12-31). The parent
doc and the fanout's marker are gone now, so this test also pins the re-enabled
state: the doc is absent and the fanout is not disabled. The upstream
`bootstrap-stage1-transitive` doc remains a separate job.

This is the pin of the family that the gate RUNS — registered as
`bootstrap-stage2-dumps-t-print` in the `check` bucket. The assertions fail
before the docs are deleted / the fanout is re-enabled and pass after.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import suite
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

STALE_DOC = 'bugs/gate-bootstrap-stage2-dumps:t_print.mojo.md'
FIRE_MAIN_DOC = 'bugs/gate-bootstrap-stage2-dumps:fire_main.py.md'
FANOUT = 'bootstrap-stage2-dumps'
PRODUCER = 'bootstrap-stage2-cc'
FIRE = os.path.join(HERE, 'fire.py')


def _fanout(spec_name=FANOUT):
    spec = suite.REGISTRY.get(spec_name)
    assert spec is not None, '%s not registered' % spec_name
    return spec


def _items(spec):
    return list(spec.items() if callable(spec.items) else spec.items)


class TestBootstrapStage2DumpsTPrint(unittest.TestCase):
    def test_t_print_mojo_item_is_not_red(self):
        """The stale per-item red-doc is gone: the job is not red."""
        self.assertFalse(
            os.path.exists(os.path.join(HERE, STALE_DOC)),
            '%s still exists: the job is wrongly documented as red' % STALE_DOC)

    def test_fire_main_py_item_is_not_red(self):
        """The same cascade, the same resolution: no doc, and a real item."""
        self.assertFalse(
            os.path.exists(os.path.join(HERE, FIRE_MAIN_DOC)),
            '%s still exists: the job is wrongly documented as red'
            % FIRE_MAIN_DOC)
        self.assertIn('fire_main.py', _items(_fanout()),
                      'fire_main.py must be one of the fanout items')

    def test_fanout_depends_on_cc(self):
        """The fanout depends on the stage2 producer, so it runs only after it."""
        self.assertIn(PRODUCER, _fanout().deps,
                      '%s must depend on %s' % (FANOUT, PRODUCER))

    def test_stage2_producer_is_enabled(self):
        """`bootstrap-stage2-cc` runs under the gate (its marker was lifted).

        Pinning the producer's state keeps the distinction honest — "the item
        is skipped because its producer is disabled" was the old story, and it
        is not the one the registry tells any more.
        """
        producer = suite.REGISTRY.get(PRODUCER)
        self.assertIsNotNone(producer, '%s not registered' % PRODUCER)
        self.assertFalse(suite.is_disabled(producer),
                         '%s must not carry a disabled marker' % PRODUCER)

    def test_parent_doc_is_gone_and_fanout_is_enabled(self):
        """The 2026-12-31 fix: the parent doc is deleted and the switch is off.

        The parent doc was the switch on the fanout; deleting the doc without
        removing the marker refuses to load the registry, and removing the
        marker without deleting the doc leaves a stale disabled doc behind.
        Both halves must move together.
        """
        parent_doc = os.path.join(HERE, 'bugs',
                                  'gate-bootstrap-stage2-dumps.md')  # deleted
        self.assertFalse(os.path.exists(parent_doc),
                         'the parent gate doc must be deleted once fixed')
        fanout = _fanout()
        self.assertFalse(suite.is_disabled(fanout),
                         '%s must not carry a disabled marker' % FANOUT)

    def test_fire_main_py_dumps_through_the_reference_path(self):
        """The item's input is sound: the reference dump writes all four artifacts.

        The gate item runs `./mojo --dump ../fire_main.py` under `stage2/`; the
        reference path below is the same `--dump` through `fire.py`, which is
        the check the item's branch ran by hand (its commit records 1.8 s at
        0.1 GB) and the only one available while the fanout is disabled.

        Content, not mere existence: `_gimple_main` is this module's `main()`,
        and `mojo_get_argv` appears only because `fire_main.py` reads
        `sys.argv`. A dump that exited 0 having skipped the function body would
        still write a `.ci` and fail here.
        """
        td = tempfile.mkdtemp(prefix='fire_main_dump_')
        try:
            r = subprocess.run(
                [sys.executable, FIRE, '--dump',
                 os.path.join(HERE, 'fire_main.py')],
                cwd=td, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

            artifacts = ('fire_main.tok', 'fire_main.ast',
                         'fire_main.ci', 'fire_main.pyi')
            for art in artifacts:
                path = os.path.join(td, art)
                self.assertTrue(os.path.exists(path), 'missing %s' % art)
                self.assertGreater(os.path.getsize(path), 0,
                                   '%s is empty' % art)

            with open(os.path.join(td, 'fire_main.ast')) as f:
                ast_text = f.read()
            self.assertIn("FunctionDef(name='main'", ast_text)
            self.assertIn("FromImportStmt(module='fire_compiler'", ast_text)

            with open(os.path.join(td, 'fire_main.ci')) as f:
                ci_text = f.read()
            self.assertIn('_gimple_main', ci_text)
            self.assertIn('mojo_get_argv', ci_text)

            with open(os.path.join(td, 'fire_main.pyi')) as f:
                self.assertIn('# Type stubs for fire_main', f.read())
        finally:
            shutil.rmtree(td, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
