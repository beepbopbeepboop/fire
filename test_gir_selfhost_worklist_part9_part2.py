#!/usr/bin/env python3
"""Fast reference-path oracle for the two untyped-list corpus programs of
GIR self-host worklist part 9.

The self-host proof (`test_gir_selfhost_worklist_part9.py`) needs a binary built
by `tools/selfhost_probe.py build` (about 15 minutes and 10 GB). This test is
the cheap half: it pins the answer that binary is compared against, by
compiling the same two programs on the REFERENCE path only and reading the C
type of each untyped list parameter:

  * `funcs/32_recursion_accumulator.py`: `digits(n, acc)` must declare `acc` as
    `MojoList *` (a list pointer), not the `int64_t` default.
  * `params/21_early_returns.py`: `first_negative(items)` must declare `items`
    as `MojoList *`.

It reuses the reference check the parent doc measured, `fire.py --dump-full`
(which drives `gimple_codegen.compile_to_gimple_parallel_frozen` ->
`_run_pipeline`), rather than a second compile path, so the pin cannot drift
away from the measurement. No self-hosted binary and no build are needed.

Measured 2026-12-11 on this tree, each run wrapped in
`python3 tools/memslot.py --gb 8 --label part9-part2 -- ...`:
`32_recursion_accumulator.py` 1.8 s / 0.13 GB peak, `21_early_returns.py`
0.7 s / 0.06 GB peak. It is a pin of existing behaviour: it passes before and
after the part 9 fix, and fails if the reference path ever falls back to
`int64_t` for either parameter.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
PROGRAMS = {
    '32_recursion_accumulator': {
        'path': os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs',
                             '32_recursion_accumulator.py'),
        'function': 'digits',
        'parameter': 'acc',
    },
    '21_early_returns': {
        'path': os.path.join(HERE, 'tools', 'pydiff_corpus', 'params',
                             '21_early_returns.py'),
        'function': 'first_negative',
        'parameter': 'items',
    },
}


def _definition_parameters(c_code, function):
    """The parameter declarations of `function`'s C definition, or None.

    The generated `.ci` carries a prototype (unnamed parameters, ending in
    `;`) and the definition (named parameters). Only the definition is useful
    here, because the parameter NAME is what identifies `acc`/`items`; a
    prototype that agrees is implied by the C compiler, not by this parser.
    The mangled suffix (`digits_2f7ad9`) is a per-file hash, so match any
    hex suffix rather than pinning it.
    """
    pat = re.compile(
        r'^[A-Za-z_][\w \t*]*\b' + re.escape(function) +
        r'_[0-9a-f]+\s*\(([^)]*)\)\s*$', re.MULTILINE)
    m = pat.search(c_code)
    return m.group(1) if m else None


def _parameter_type(params, name):
    """The C type of parameter `name` in a comma-separated declaration list."""
    for param in params.split(','):
        words = param.split()
        if words and words[-1] == name:
            return re.sub(r'\s+', ' ', ' '.join(words[:-1])).strip()
    return None


def _fail_unless_list_pointer(c_code, function, parameter, where):
    params = _definition_parameters(c_code, function)
    if params is None:
        raise AssertionError(
            f'{where}: the generated C has no {function} definition')
    ctype = _parameter_type(params, parameter)
    if ctype != 'MojoList *':
        raise AssertionError(
            f'{where}: {function} parameter {parameter!r} is {ctype!r}, not '
            f'"MojoList *" -- the untyped list parameter fell back to the '
            f'int64_t default; the self-hosted comparison no longer has a '
            f'correct reference to match')


def _reference_c(program_path):
    """`fire.py --dump-full` the program in a scratch directory, return the .ci."""
    work = tempfile.mkdtemp(prefix='gir9p2_ref_',
                            dir=os.environ.get('TMPDIR') or None)
    try:
        name = os.path.basename(program_path)
        src = os.path.join(work, name)
        shutil.copyfile(program_path, src)
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), '--dump-full', src],
            cwd=work, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if proc.returncode != 0:
            raise AssertionError(
                'reference --dump-full exited %d for %s:\n%s%s'
                % (proc.returncode, name, proc.stdout, proc.stderr))
        ci = os.path.join(work, os.path.splitext(name)[0] + '.ci')
        if not os.path.isfile(ci):
            raise AssertionError(
                'reference --dump-full wrote no .ci for %s:\n%s%s'
                % (name, proc.stdout, proc.stderr))
        with open(ci, encoding='utf-8', errors='replace') as fh:
            return fh.read()
    finally:
        shutil.rmtree(work, ignore_errors=True)


class SelfhostWorklistPart9Part2(unittest.TestCase):
    def test_digits_acc_is_a_list_pointer(self):
        """`digits(n, acc)` in the recursion-accumulator corpus program."""
        spec = PROGRAMS['32_recursion_accumulator']
        self.assertTrue(os.path.isfile(spec['path']),
                        'corpus program missing: ' + spec['path'])
        c_code = _reference_c(spec['path'])
        _fail_unless_list_pointer(c_code, spec['function'], spec['parameter'],
                                  spec['path'])

    def test_first_negative_items_is_a_list_pointer(self):
        """`first_negative(items)` in the early-returns corpus program."""
        spec = PROGRAMS['21_early_returns']
        self.assertTrue(os.path.isfile(spec['path']),
                        'corpus program missing: ' + spec['path'])
        c_code = _reference_c(spec['path'])
        _fail_unless_list_pointer(c_code, spec['function'], spec['parameter'],
                                  spec['path'])

    def test_the_list_pointer_check_rejects_the_int64_default(self):
        """The oracle must be able to FAIL: an int64_t `acc` is not accepted."""
        regressed = ('MojoList * digits_2f7ad9 (int64_t n, int64_t acc)\n'
                     '{\n  return 0;\n}\n')
        with self.assertRaises(AssertionError):
            _fail_unless_list_pointer(regressed, 'digits', 'acc', 'negative control')


if __name__ == '__main__':
    unittest.main()
