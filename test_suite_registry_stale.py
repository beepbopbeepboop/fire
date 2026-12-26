"""Regression test for bug:SUITE_stale_bucket_member_gpu_offload_validation_part3.

Before the fix, `tools/suite.py` raised SystemExit because
BUCKETS['check'] listed 'gpu-offload-validation-part3', which is neither a test
nor a bucket (its registration and test had been deleted in commit bfbb08378).

After the fix (removal of the stale `BUCKETS['check'].append('gpu-offload-validation-part3')`
line and the 'reg-gpu-offload-validation-part3' entry from the regressions list),
suite.py loads cleanly and the named job is selectable.
"""

import subprocess
import sys

# The bug: suite.py import or CLI aborts with
#   "suite.py: bucket 'check' lists 'gpu-offload-validation-part3', which is
#   neither a test nor a bucket"
# This test asserts that does NOT happen.

# 1) suite.py loads (--list) without error
proc = subprocess.run(
    [sys.executable, "tools/suite.py", "--list"],
    capture_output=True,
    text=True,
)
assert proc.returncode == 0, (
    f"suite.py --list failed (returncode={proc.returncode}):\n{proc.stderr}"
)

# 2) The named job is selectable (it should plan/run, not abort)
proc = subprocess.run(
    [sys.executable, "tools/suite.py", "linked-list-copycounter-element"],
    capture_output=True,
    text=True,
)
assert proc.returncode == 0, (
    f"linked-list-copycounter-element failed (returncode={proc.returncode}):\n{proc.stderr}"
)
