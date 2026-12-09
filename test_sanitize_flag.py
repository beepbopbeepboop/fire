#!/usr/bin/env python3
"""Regression: `--sanitize` is a recognised fire.py flag, not an input filename.

Before this, `fire.py build --sanitize address f.mojo` took `--sanitize` as the
input file and died with `Error reading --sanitize`, exit 1. Now:
  * an unknown sanitizer (`thread`) exits 2 naming the value;
  * a missing value exits 2;
  * `address` exits 2 with the reason no sanitized binary can be built yet
    (it is refused, never silently built without ASan).
No binary is ever produced by any of these. The full ASan build is still open:
bugs/GPU_offload_validation_nvidia-part6.md.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
SRC = 'def main():\n    print(1)\n'


def fire(args):
    d = tempfile.mkdtemp()
    try:
        f = os.path.join(d, 'hello.mojo')
        open(f, 'w').write(SRC)
        out_bin = os.path.join(d, 'hello_bin')
        p = subprocess.run([sys.executable, FIRE, 'build', '-o', out_bin] + args + [f],
                           capture_output=True, text=True, timeout=300)
        return p.returncode, p.stdout + p.stderr, os.path.exists(out_bin)
    finally:
        shutil.rmtree(d)


def test_unknown_sanitizer_is_refused_by_name():
    rc, out, binary = fire(['--sanitize', 'thread'])
    assert rc == 2, (rc, out)
    assert "unknown --sanitize 'thread'" in out, out
    assert 'Error reading' not in out, out
    assert not binary


def test_equals_spelling_is_refused_by_name():
    rc, out, binary = fire(['--sanitize=memory'])
    assert rc == 2, (rc, out)
    assert "unknown --sanitize 'memory'" in out, out
    assert not binary


def test_missing_value_is_an_error():
    # The next token is another flag, so there is no value to take.
    rc, out, binary = fire(['--sanitize', '--Werror'])
    assert rc == 2, (rc, out)
    assert '--sanitize needs a value' in out, out
    assert not binary


def test_address_is_refused_not_silently_built():
    rc, out, binary = fire(['--sanitize', 'address'])
    assert rc == 2, (rc, out)
    assert '--sanitize address is not available' in out, out
    assert not binary, 'a sanitizer request must never produce a non-ASan binary'


def test_extract_sanitize_leaves_other_args_alone():
    sys.path.insert(0, HERE)
    import fire
    assert fire._extract_sanitize(['-O2', 'a.mojo']) == (None, ['-O2', 'a.mojo'])
    assert fire._extract_sanitize(['--sanitize', 'address', 'a.mojo']) == ('address', ['a.mojo'])
    assert fire._extract_sanitize(['--sanitize=address', '-g']) == ('address', ['-g'])


if __name__ == '__main__':
    tests = [v for k, v in list(globals().items()) if k.startswith('test_')]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    print(f'{len(tests) - failed} passed, {failed} failed')
    sys.exit(1 if failed else 0)
