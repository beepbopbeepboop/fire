#!/usr/bin/env python3
"""Regression pin: `formal-bracketed-method-field-set` stays ENABLED, with the
runtime in its cache key.

The gate job was disabled (a `disabled=` marker on its gate doc — that doc left the
queue when cd0d35ba3 re-enabled the job after master fixed the root cause) when its two
x86_64 rows went red: a formal image links a per-arch
`fire_runtime.o` (via `formal/link.py`), and clang/x86_64 could not compile
`mojo_half_to_bits(__fp16)` at all. Master fixed that root cause in
`dbf65dd72` (`mojo_fp16_param_t`, pinned by
`test_runtime_fp16_param_x86_64.py`), after which the job's own 27 cases pass
(`test_formal_bracketed_method_field_set.py`, PASS=27 FAIL=0) — but a green
test file proves nothing while its registration says `disabled=`: the gate
never runs it. This pin asserts the registration half of the fix, which no
behavioral test can see (the test file passes standalone on master too):

  * the spec carries no `disabled=` marker (and the gate doc it pointed at
    is gone, so the registry would refuse to load a stale marker anyway);
  * `RUNTIME_SRC`/`RUNTIME_HDR` are in the spec's `extra`, so an edit under
    `runtime/` that breaks the x86_64 build moves the cache key and re-runs
    the job instead of replaying a recorded PASS;
  * the job is listed in the `check` and `proofs` buckets.

Without the landing commit both of the first two assertions fail: the pre-fix spec
carried a `disabled=` marker (its gate doc has since left the queue with the fix)
and its `extra` named neither runtime file.

Run: python3 test_suite_bracketed_method_field_set_regression.py
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))

import suite  # noqa: E402

JOB = "formal-bracketed-method-field-set"


class TestBracketedMethodFieldSetRegistration(unittest.TestCase):
    def test_job_is_enabled(self):
        spec = suite.REGISTRY[JOB]
        self.assertFalse(
            spec.disabled,
            f"{JOB} is disabled={spec.disabled!r}: the gate does not run it, "
            "so its 27 cases passing standalone proves nothing")

    def test_runtime_is_in_the_cache_key(self):
        spec = suite.REGISTRY[JOB]
        for path in (suite.RUNTIME_SRC, suite.RUNTIME_HDR):
            self.assertIn(
                path, spec.extra,
                f"{path} missing from {JOB}'s extra: its x86_64 rows link a "
                "per-arch fire_runtime.o, so a runtime edit that breaks that "
                "build must move the cache key, not replay a recorded PASS")

    def test_job_is_in_check_and_proofs(self):
        for bucket in ("check", "proofs"):
            self.assertIn(JOB, suite.BUCKETS[bucket],
                          f"{JOB} dropped out of the {bucket} bucket")


if __name__ == "__main__":
    unittest.main()
