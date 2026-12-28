#!/usr/bin/env python3
"""Regression pin: `linked-list-copycounter-element` is registered and enabled.

The gate job's registration in `tools/suite.py` carried a `disabled=` marker
for the gate-linked-list-copycounter-element bug even though both halves of
`test_linked_list_copycounter_element.py` pass on master (the C-shape
type-spelling fix, 9fb72bcf4). A disabled job reserves nothing and never runs,
so the end-to-end pin could pass by hand while the gate skipped it.

This asserts the registration is a live `check` job with no `disabled=` or
`expect=` marker. It fails on the pre-fix tree (where `is_disabled()` is true)
and passes once the stale marker is dropped.

Run: `python3 test_gate_linked_list_copycounter_element.py`
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))

import suite  # noqa: E402

JOB = 'linked-list-copycounter-element'


class TestCopyCounterGateJobEnabled(unittest.TestCase):
    def test_job_is_registered_and_enabled(self):
        self.assertIn(JOB, suite.REGISTRY)
        spec = suite.REGISTRY[JOB]
        self.assertFalse(
            suite.is_disabled(spec),
            f'{JOB} still carries disabled={getattr(spec, "disabled", "")!r}',
        )
        self.assertFalse(
            getattr(spec, 'expect', ''),
            f'{JOB} carries expect={getattr(spec, "expect", "")!r}; '
            'a green job must be run unconditionally',
        )

    def test_job_is_in_the_check_bucket(self):
        self.assertIn(JOB, suite.BUCKETS['check'])


if __name__ == '__main__':
    unittest.main()
