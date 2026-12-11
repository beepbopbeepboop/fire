#!/usr/bin/env python3
"""The tuple-slot spread arm must keep a `None`/`False`/`True` slot's value KIND.

`mojo/backend_gimple/emit_calls.py`'s `lower_call_args` expands a spread tuple into
one element pair per slot. A slot holding `None`/`False`/`True` is read from a
kind-mixed tuple with `mojo_list_get_boxed`, but the CALL's word coercion then
runs `mojo_unbox_plain` on it -- the box (the only thing that still says "this
word is None / a bool") is discarded, so the callee receives 0/1 and prints
`0 0` / `1 3` where CPython prints `None False` / `True 3`.

The direct call `f(None, False)` already prints CPython's output, because there
the call site sees the literal NODE and boxes it. That is the behaviour the
spread must match, and it is the control shape here: a fix that breaks the
direct call is not a fix.

Every program is compiled and RUN through the gimple backend by `tools/pydiff.py`
and compared with CPython (stdout and exit code). Each child costs ~1 s (gcc on a
tiny program), so this file is well inside the gate's fast tier. It needs no
self-hosted binary: the defect is on the reference path.

    python3 test_gir_tuple_spread_none_bool.py
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import pydiff  # noqa: E402

HEAD = (
    'def f(a, b):\n'
    '    print(a, b)\n'
    '\n'
)

PROGRAMS = {
    # The arm's canonical shape: a tuple LITERAL spread in expression position.
    'lit_none': HEAD + 'print(f(*(None, False)))\n',
    'lit_bool': HEAD + 'print(f(*(True, 3)))\n',
    # The same values through a function-LOCAL tuple variable (the second
    # evidence source of the same arm: `_tuple_slot_types` re-keyed by the
    # local's own name).
    'local_none': HEAD + (
        'def h():\n'
        '    t = (None, False)\n'
        '    return f(*t)\n'
        '\n'
        'print(h())\n'
    ),
    'local_bool': HEAD + (
        'def h():\n'
        '    t = (True, 3)\n'
        '    return f(*t)\n'
        '\n'
        'print(h())\n'
    ),
    # CONTROL: the direct calls already match CPython; they must keep doing so.
    'direct_none_bool': HEAD + 'print(f(None, False))\nprint(f(True, 3))\n',
}


class TupleSpreadNoneBool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = os.path.join(HERE, '.tmp')
        os.makedirs(scratch, exist_ok=True)
        cls._tmp = tempfile.TemporaryDirectory(dir=scratch)
        cls.paths = {}
        for name, text in PROGRAMS.items():
            path = os.path.join(cls._tmp.name, name + '.py')
            with open(path, 'w') as fh:
                fh.write(text)
            cls.paths[name] = path

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _check(self, name):
        res = pydiff.run_child(self.paths[name])
        verdict = res.get('verdict')
        self.assertEqual(
            verdict, 'OK',
            '%s: %s\nwant (CPython): %r\ngot  (compiled): %r\n%s' % (
                name, verdict, res.get('want'), res.get('got'),
                res.get('detail', '')))

    def test_literal_tuple_spread_keeps_none_and_bool(self):
        self._check('lit_none')
        self._check('lit_bool')

    def test_local_tuple_spread_keeps_none_and_bool(self):
        self._check('local_none')
        self._check('local_bool')

    def test_direct_literal_arguments_still_match(self):
        self._check('direct_none_bool')


if __name__ == '__main__':
    unittest.main()
