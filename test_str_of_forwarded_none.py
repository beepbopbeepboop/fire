#!/usr/bin/env python3
"""Regression: `str()` of a None forwarded into a `char *` slot spells "None".

`_stringify_value`'s `char *` arm (emit_infra.py) used to return the operand
bare: `str(s)` on a statically `char *` value is the identity fold. That is
right for a real string and wrong for NULL. A None forwarded through a
mixed-call-site parameter reaches `s` as NULL (`mojo_word_cstr_value` answers
NULL for the None box), and `mojo_str_cat(NULL, "!")` treats NULL as "", so

    def g(s):
        return str(s) + '!'
    def f(x=None):
        return g(x)
    print(f('fwd'))   # fwd!
    print(f(None))    # CPython: None!   compiled (before): !

The fix routes the `char *` arm through `mojo_cstr_str_or_none`, which answers
"None" for NULL and the operand itself otherwise (the same borrowed contract
the identity fold had, so no ownership changes for real strings).

Cases (each compiled stdout must equal CPython's on the same text):
  1. the mixed-call-site program above -- FAILS before the fix;
  2. the single-call-site shape `f(None)` only -- passes before and after
     (the literal-None arm already spells it);
  3. the bare `return str(s)` shape -- print re-spells NULL, passes before
     and after;
  4. an f-string and a `%s` consumer of the forwarded NULL -- the same
     `char *` arm serves both, so they must spell None too.

Run: python3 test_str_of_forwarded_none.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# The shared compile-and-compare harness (CPython reference, link-mode build,
# compiled run) lives beside the mixed-word str test; reuse it, do not copy.
from test_mixed_word_str_arm_owned import _run_case

MIXED_CALL_SITES = (
    'def g(s):\n'
    '    return str(s) + "!"\n'
    '\n'
    'def f(x=None):\n'
    '    return g(x)\n'
    '\n'
    'def main():\n'
    '    print(f("fwd"))\n'
    '    print(f(None))\n'
    '\n'
    'main()\n'
)

SINGLE_CALL_SITE = (
    'def g(s):\n'
    '    return str(s) + "!"\n'
    '\n'
    'def f(x=None):\n'
    '    return g(x)\n'
    '\n'
    'def main():\n'
    '    print(f(None))\n'
    '\n'
    'main()\n'
)

BARE_RETURN = (
    'def g(s):\n'
    '    return str(s)\n'
    '\n'
    'def f(x=None):\n'
    '    return g(x)\n'
    '\n'
    'def main():\n'
    '    print(f("fwd"))\n'
    '    print(f(None))\n'
    '\n'
    'main()\n'
)

FSTRING_AND_PERCENT = (
    'def g(s):\n'
    '    return f"<{s}>" + "%s" % (s,)\n'
    '\n'
    'def f(x=None):\n'
    '    return g(x)\n'
    '\n'
    'def main():\n'
    '    print(f("fwd"))\n'
    '    print(f(None))\n'
    '\n'
    'main()\n'
)


def _files(text: str) -> dict:
    return {'kma.py': text}


CASES = (
    ('mixed_call_sites', _files(MIXED_CALL_SITES), 'kma.py',
     'fwd!\nNone!\n',
     'str() of a forwarded None, concatenated, spells None (mixed call sites)'),
    ('single_call_site', _files(SINGLE_CALL_SITE), 'kma.py',
     'None!\n',
     'the single-call-site None shape keeps spelling None'),
    ('bare_return_str', _files(BARE_RETURN), 'kma.py',
     'fwd\nNone\n',
     'the bare return str(s) shape keeps spelling None'),
    ('fstring_and_percent', _files(FSTRING_AND_PERCENT), 'kma.py',
     '<fwd>fwd\n<None>None\n',
     'an f-string and a %s consumer of a forwarded None spell None too'),
)


def main() -> int:
    failures = []
    passed = []
    for name, files, entry, expected, message in CASES:
        case_failures = _run_case(name, files, entry, expected)
        failures.extend(case_failures)
        if not case_failures:
            passed.append(message)
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS  ' + '; '.join(passed))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
