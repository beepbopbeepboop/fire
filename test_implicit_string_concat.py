#!/usr/bin/env python3
"""Regression test for implicit multi-line string concatenation.

Tests that implicit string concatenation across newlines (without backslash)
is parsed as a single statement rather than emitting "Unexpected INDENT".
"""

import subprocess
import os
import tempfile


def test_implicit_string_concat():
    """Test that implicit string concatenation across newlines works."""
    test_content = 'def f():\n    x = "first"\n        "second"\n    return x\n'

    fd, test_file = tempfile.mkstemp(suffix='.mojo')
    out_file = test_file + '.bin'
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(test_content)

        # `-o` keeps the built binary beside the source in the temp dir:
        # `fire.py build` without `-o` names the output after the input's
        # basename minus the extension and resolves it against the CWD (the
        # repo root here, not the source's temp dir), which would leave an
        # untracked executable in the checkout on every run. Same convention
        # as the sibling build tests (test_comptime_parity.py,
        # test_regress_formal_known_limits_4326.py);
        # test_implicit_string_concat_cleanup.py pins that the tree stays
        # clean.
        result = subprocess.run(
            ['python3', 'fire.py', 'build', '-o', out_file, test_file],
            capture_output=True, text=True,
            cwd=os.path.dirname(__file__) or '.',
        )

        assert result.returncode == 0, (
            f"Build failed with returncode {result.returncode}\n"
            f"STDOUT: {result.stdout[-200:]}\nSTDERR: {result.stderr[-200:]}"
        )
        assert 'Unexpected INDENT' not in result.stdout, (
            f"Got 'Unexpected INDENT' in stdout: {result.stdout[-200:]}"
        )
        print("✓ Implicit string concatenation test passed")
    finally:
        # The build only produces out_file on success, so a failed build's
        # missing binary must not turn cleanup into a second failure.
        for path in (test_file, out_file):
            try:
                os.unlink(path)
            except OSError:
                pass


if __name__ == '__main__':
    test_implicit_string_concat()
