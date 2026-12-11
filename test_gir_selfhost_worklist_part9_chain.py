#!/usr/bin/env python3
"""GIR self-host worklist part 9 part 1: `tools/selfhost_probe.py chain`.

The subcommand runs the reference compile and the self-hosted compile of one program
with `GMH_PARAM_CHAIN` set, parses the `PARAM-CHAIN` stderr lines, and names the FIRST
of the four parameter-container steps whose value differs between the two sides.

This test needs no binary and no build. It feeds canned `PARAM-CHAIN` text to the
parsing and first-difference functions the subcommand uses, and checks the refusal
path when `<dir>/mojo_selfhost` is absent (that check runs before anything else).
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import selfhost_probe as P  # noqa: E402

REF_LINE = ("PARAM-CHAIN digits.acc container_obs=['MojoList *'] noncontainer_obs=['n'] "
            "container_types='MojoList *' inferred='MojoList *'")


def _with(**step_values: str) -> str:
    """`REF_LINE` with some of its four step values replaced (the canned other side)."""
    fields = {'container_obs': "['MojoList *']", 'noncontainer_obs': "['n']",
              'container_types': "'MojoList *'", 'inferred': "'MojoList *'"}
    fields.update(step_values)
    return ('PARAM-CHAIN digits.acc '
            + ' '.join('%s=%s' % (k, fields[k]) for k in P.CHAIN_STEPS))


class ParseAndVerdict(unittest.TestCase):
    def verdict(self, ref_text: str, got_text: str):
        ref = P.parse_param_chain(ref_text).get('digits.acc')
        got = P.parse_param_chain(got_text).get('digits.acc')
        return P.chain_verdict(ref, got)

    def test_identical_sides_report_all_identical_and_pass(self):
        ok, text = self.verdict(REF_LINE, REF_LINE)
        self.assertTrue(ok)
        self.assertEqual(text, 'all four steps identical')

    def test_sides_differing_only_in_container_types_name_container_types(self):
        got = _with(container_types='None')
        ok, text = self.verdict(REF_LINE, got)
        self.assertFalse(ok)
        self.assertEqual(text, 'first differing step: container_types')

    def test_sides_differing_in_container_obs_and_container_types_name_the_earlier_step(self):
        got = _with(container_obs='[]', container_types='None')
        ok, text = self.verdict(REF_LINE, got)
        self.assertFalse(ok)
        self.assertEqual(text, 'first differing step: container_obs')

    def test_missing_line_on_one_side_is_a_failure_that_names_the_side(self):
        ok, text = self.verdict(REF_LINE, 'BACKTRACE signal=11\n')
        self.assertFalse(ok)
        self.assertIn('self-hosted', text)

    def test_other_stderr_lines_and_other_pairs_are_ignored(self):
        noisy = ('warning: something\n'
                 'PARAM-CHAIN other.fn container_obs=[] noncontainer_obs=[] '
                 'container_types=None inferred=None\n'
                 + REF_LINE + '\n')
        rows = P.parse_param_chain(noisy)
        self.assertEqual(sorted(rows), ['digits.acc', 'other.fn'])
        self.assertEqual(rows['digits.acc']['container_types'], "'MojoList *'")
        ok, _ = P.chain_verdict(rows['digits.acc'], rows['digits.acc'])
        self.assertTrue(ok)


class MissingBinaryRefusal(unittest.TestCase):
    def test_absent_self_hosted_binary_refuses_naming_the_path(self):
        work = tempfile.mkdtemp(prefix='gir9p1_chain_', dir=os.environ.get('TMPDIR') or None)
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                rc = P.chain_main([work, 'digits:acc'])
            self.assertNotEqual(rc, 0)
            self.assertIn(os.path.join(work, 'mojo_selfhost'), err.getvalue())
        finally:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
