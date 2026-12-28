#!/usr/bin/env python3
"""Regression: `s + '!'` / `'!' + s` on a forwarded None raises TypeError.

`mojo_str_cat` used to treat a NULL operand as the empty string (its
defensive "not a valid C string pointer" path). A None forwarded through a
mixed-call-site parameter reaches the `char *` slot as NULL
(`mojo_word_cstr_value` answers NULL for the None box), so `s + '!'`
silently concatenated "" instead of raising like CPython. The NULL case is a
None, not a bogus pointer, and must raise Python's TypeError.

Cases (compiled stdout/stderr/rc must match CPython's on the same text):
  1. the mixed-call-site program from the bug doc -- `f('fwd')` prints
     `fwd!`, then `f(None)` raises TypeError on the `+` (left side None);
  2. the mirror: right-side None (`'!' + s`) raises the other CPython
     TypeError wording.

Run: python3 test_str_concat_forwarded_none_raises.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured
import driver

PY = sys.executable

# Case 1: the bug doc's exact shape. The first call succeeds (proves the
# happy path is unchanged); the second hits `s + '!'` with s=None.
LEFT_NONE = (
    'def g(s):\n'
    "    return s + '!'\n"
    '\n'
    'def f(x=None):\n'
    '    return g(x)\n'
    '\n'
    'def main():\n'
    "    print(f('fwd'))\n"
    '    print(f(None))\n'
    '\n'
    'main()\n'
)

# Case 2: mirror -- None on the right side of the concatenation.
RIGHT_NONE = (
    'def g(s):\n'
    "    return '!' + s\n"
    '\n'
    'def f(x=None):\n'
    '    return g(x)\n'
    '\n'
    'def main():\n'
    "    print(f('fwd'))\n"
    '    print(f(None))\n'
    '\n'
    'main()\n'
)


def _files(text: str) -> dict:
    return {'kma.py': text}


def _run_raises(name: str, files: dict, entry: str):
    """Compile + run `files[entry]`; assert compiled matches CPython's
    stdout, exit code, and that stderr carries a TypeError mentioning
    'NoneType'."""
    failures = []
    with tempfile.TemporaryDirectory(prefix=f'strcat_none_{name}_') as d:
        for fname, text in files.items():
            with open(os.path.join(d, fname), 'w') as f:
                f.write(text)
        ref = run_captured([PY, entry], cwd=d)
        # Sanity: the case must actually raise under CPython.
        if ref.returncode == 0:
            failures.append(f'{name}: CPython did not raise (stdout={ref.stdout!r})')
            return failures
        if 'TypeError' not in ref.stderr:
            failures.append(f'{name}: CPython stderr has no TypeError: {ref.stderr[-400:]}')
            return failures

        src_path = os.path.join(d, entry)
        with open(src_path) as f:
            src_text = f.read()
        out = os.path.join(d, 'prog')
        cwd = os.getcwd()
        os.chdir(d)
        try:
            rc = driver.compile_program(src_path, src_text, output=out, run=False)
        except driver.BuildFailed as e:
            failures.append(f'{name}: link-mode build failed: {str(e)[:1200]}')
            return failures
        finally:
            os.chdir(cwd)
        if rc != 0 or not os.path.exists(out):
            failures.append(f'{name}: compile_program rc={rc}, binary exists={os.path.exists(out)}')
            return failures
        got = run_captured([out], cwd=d)

        # Pin stdout exactly (the successful call's output must survive).
        if got.stdout != ref.stdout:
            failures.append(f'{name}: stdout {got.stdout!r}, CPython gives {ref.stdout!r}')
        # Pin exit code (non-zero, like CPython).
        if got.returncode == 0:
            failures.append(f'{name}: compiled exited 0 but CPython exits {ref.returncode}; '
                            f'stdout={got.stdout!r} stderr={got.stderr[-400:]}')
        if got.returncode != ref.returncode:
            failures.append(f'{name}: exit code {got.returncode}, CPython gives {ref.returncode}')
        # The TypeError must be present.
        if 'TypeError' not in (got.stderr + got.stdout):
            failures.append(f'{name}: no TypeError in compiled output: '
                            f'stdout={got.stdout!r} stderr={got.stderr[-400:]}')
        # Pin the NoneType mention (the core of the message).
        if "NoneType" not in (got.stderr + got.stdout):
            failures.append(f'{name}: no NoneType in compiled output: '
                            f'stdout={got.stdout!r} stderr={got.stderr[-400:]}')
        # The right-side case has distinct CPython wording; pin the key phrase.
        if name == 'right_none':
            if "can only concatenate str" not in (got.stderr + got.stdout):
                failures.append(f'{name}: missing CPython wording: '
                                f'stdout={got.stdout!r} stderr={got.stderr[-400:]}')
        else:
            if "unsupported operand type(s) for +" not in (got.stderr + got.stdout):
                failures.append(f'{name}: missing CPython wording: '
                                f'stdout={got.stdout!r} stderr={got.stderr[-400:]}')
    return failures


def main() -> int:
    failures = []
    passed = []
    for name, files, entry, msg in [
        ('left_none', _files(LEFT_NONE), 'kma.py',
         "s + '!' with forwarded None raises TypeError like CPython"),
        ('right_none', _files(RIGHT_NONE), 'kma.py',
         "'!' + s with forwarded None raises TypeError like CPython"),
    ]:
        case_failures = _run_raises(name, files, entry)
        failures.extend(case_failures)
        if not case_failures:
            passed.append(msg)
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS  ' + '; '.join(passed))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
