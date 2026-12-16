#!/usr/bin/env python3
"""Regression: test_implicit_string_concat.py must not leave artifacts at the repo root.

`fire.py build` without `-o` names the output after the input's basename
minus the extension and resolves it against the CWD, not the input's
directory (`driver.compile_program`:
`os.path.abspath(output or os.path.splitext(os.path.basename(input_file))[0])`).
test_implicit_string_concat.py takes its source from `tempfile.mkstemp`
($TMPDIR) and runs the build with cwd=repo root, so before the fix every
run left an untracked executable (`tmpXXXXXX`, no suffix) at the repo root
— a leak that dirties the checkout on every gate run, and that a
`git add -A` in any lane that runs the test would commit.

This test runs the inner test as a subprocess and asserts the repo root
gains no such artifact. The leak filter is deliberately narrow — a NEW
file whose name starts with `tmp` and carries no extension, mkstemp's
shape — so temp files other tests create under the repo root while this
runs (dotted sources, scratch directories) cannot false-positive it. A
hit is unlinked before the assert fails, so this test never leaves behind
the artifact it exists to catch.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _leaked_artifacts(before, after):
    """New repo-root entries matching the leak's shape: mkstemp's
    `tmpXXXXXX` with no suffix, as a file. Directories and dotted names are
    excluded — they are other tests' scratch, not this leak."""
    return sorted(
        os.path.join(HERE, name) for name in (after - before)
        if name.startswith('tmp') and '.' not in name
        and os.path.isfile(os.path.join(HERE, name)))


def test_no_repo_root_leak():
    """test_implicit_string_concat.py passes AND leaves the repo root clean."""
    before = set(os.listdir(HERE))
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, 'test_implicit_string_concat.py')],
        capture_output=True, text=True, cwd=HERE)
    after = set(os.listdir(HERE))

    leaked = _leaked_artifacts(before, after)
    # Clean up any leak before asserting, so this test never leaves the
    # artifact it exists to catch behind.
    for path in leaked:
        try:
            os.unlink(path)
        except OSError:
            pass

    assert proc.returncode == 0, (
        f"test_implicit_string_concat.py failed with returncode "
        f"{proc.returncode}\nSTDOUT: {proc.stdout[-400:]}\n"
        f"STDERR: {proc.stderr[-400:]}")
    assert not leaked, (
        "test_implicit_string_concat.py left build artifacts at the repo "
        f"root: {leaked}")
    print("✓ test_implicit_string_concat.py leaves the repo root clean")


if __name__ == '__main__':
    test_no_repo_root_leak()
