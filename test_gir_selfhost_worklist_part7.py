#!/usr/bin/env python3
"""GIR self-host worklist part 7: keyword arguments on a bare-statement call.

A call whose value is discarded (`my_func(x, b=20)` as an ExprStmt) must pack
its keyword arguments exactly as the value-receiving call does. The self-hosted
compiled path lowered the statement's keyword NAMES without the same-module
`str` view the expression path uses, so `'b' in kwarg_dict` missed and `b`
took its default (10) instead of 20. Only the self-hosted binary shows it: the
reference (`fire.py --dump-full`) keys are plain `str` and always matched.

The probe compares the self-hosted binary's `.ci` output for
`tools/pydiff_corpus/funcs/26_kwargs_sorted_items.py` (the `**kwargs` dict-packing half,
`_pack_kwargs_dict`) and for `funcs/41_kwargs_statement_fixed_param.py` (the by-name padding half,
a keyword bound to a DECLARED parameter) against the reference's.
It needs a built self-hosted binary, so the path is taken from SELFHOST_OUT (the
directory `tools/selfhost_probe.py build` wrote `mojo_selfhost` into). Unset is a
FAILURE, not a skip: a silent skip would let the defect stay unobserved.

Usage:  SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
PROGRAMS = [os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs', name) for name in
            ('26_kwargs_sorted_items.py', '41_kwargs_statement_fixed_param.py')]


def main() -> int:
    out_dir = os.environ.get('SELFHOST_OUT', '')
    if not out_dir:
        print('FAIL: SELFHOST_OUT is unset; point it at the directory holding a built '
              'mojo_selfhost (tools/selfhost_probe.py build <dir>)')
        return 1
    if not os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')):
        print('FAIL: no mojo_selfhost binary in SELFHOST_OUT=%s' % out_dir)
        return 1
    failed = 0
    for program in PROGRAMS:
        name = os.path.splitext(os.path.basename(program))[0]
        r = subprocess.run([sys.executable, PROBE, 'probe', out_dir, program],
                           capture_output=True, text=True)
        lines = [ln for ln in r.stdout.splitlines() if ln.startswith(name + ' ')]
        print(r.stdout, end='')
        if r.returncode != 0 or not lines:
            print('FAIL: probe reported a difference (or did not report %s)' % name)
            failed = 1
        elif 'identical' not in lines[-1]:
            print('FAIL: verdict for %s is not identical: %s' % (name, lines[-1]))
            failed = 1
        else:
            print('OK: %s matches the reference' % name)
    return failed


if __name__ == '__main__':
    sys.exit(main())
