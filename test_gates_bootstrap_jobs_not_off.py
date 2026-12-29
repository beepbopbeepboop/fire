"""No `tools/gates.json` OFF entry may turn a bootstrap gate job back off.

GATE_red_recover-land_2026-11-02-part5-part3: two OFF entries named the three
bootstrap jobs.  The underscore entry
`^(bootstrap-stage1-transitive|bootstrap-stage2-dumps|bootstrap-stage3-dumps)$`
(documented by the retired `GATE_red_recover-land_2026-11-02` bootstrap-recovery
umbrella) named all three, and the 23-job recover-land entry documented by
recover-land remainder entry (removed once `mojoc` and `selfhost` passed,
57470e80b) also swept in `bootstrap-stage1-transitive`.  Both are gone in the fix; this pins that state.

The match is `re.search(pattern, job)` because that is exactly how the
integrator decides a job is OFF (`tools/integrate.py:_gate_off_patterns`), so a
pattern that merely *contains* a bootstrap name counts here too.
"""
import json
import re
import unittest

BOOTSTRAP_JOBS = (
    "bootstrap-stage1-transitive",
    "bootstrap-stage2-dumps",
    "bootstrap-stage3-dumps",
)
def load_off():
    with open("tools/gates.json", encoding="utf-8") as f:
        return json.load(f).get("off", {})


class TestBootstrapGateJobsNotOff(unittest.TestCase):
    def test_no_off_entry_matches_a_bootstrap_job(self):
        off = load_off()
        for job in BOOTSTRAP_JOBS:
            matches = [pattern for pattern in off if re.search(pattern, job)]
            self.assertEqual(
                [],
                matches,
                "%s is turned OFF by %r" % (job, matches),
            )


if __name__ == "__main__":
    unittest.main()
