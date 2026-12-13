#!/usr/bin/env python3
"""GIR self-host worklist part 2: funcs/28 under the self-hosted compiler.

`tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` crashes (or used to
crash) the self-hosted binary with `object is not subscriptable` in the
call-argument lowering (`lower_call_args` / its spread consumer). This pins
the probe verdict for that one file against a binary built into
`SELFHOST_OUT`.

Two halves, in order:

1. Reference (no binary needed): `python3 fire.py run <subject>` must print
   exactly what CPython prints on the same file and exit 0. The subject
   calls `main()` itself, so no trailing-call copy is needed.
2. Self-hosted: `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`, built by
   `python3 tools/selfhost_probe.py build <dir>`. `probe` runs
   `mojo_selfhost --dump-full` on the subject and compares the `.ci` with
   `fire.py --dump-full` of the same file; its real verdict is `identical`
   (not `OK` -- the doc's wording predates the probe interface). The
   crash sentence must not appear in the report either.

It FAILS, and does not skip, when `SELFHOST_OUT` is unset or holds no
binary. It is deliberately not registered in `tools/suite.py`: it needs a
binary the everyday gate does not build. Run it under the cap:

    SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- \
        python3 test_gir_selfhost_worklist_part2.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
SUBJECT = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs',
                       '28_star_double_star_unpack.py')
CRASH = 'object is not subscriptable'
PY = sys.executable


def reference_check() -> int:
    mine = subprocess.run([PY, os.path.join(HERE, 'fire.py'), 'run', SUBJECT],
                          capture_output=True, text=True, timeout=120)
    ref = subprocess.run([PY, SUBJECT], capture_output=True, text=True,
                         timeout=120)
    if ref.returncode != 0:
        print('FAIL: CPython oracle exited %d\n%s'
              % (ref.returncode, ref.stderr[-1500:]))
        return 1
    if mine.returncode != 0:
        print('FAIL: fire.py run exited %d\n%s'
              % (mine.returncode, mine.stderr[-1500:]))
        return 1
    if mine.stdout != ref.stdout:
        print('FAIL: fire.py run stdout %r != CPython %r'
              % (mine.stdout, ref.stdout))
        return 1
    print('PASS: reference path matches CPython (stdout and exit code)')
    return 0


def main() -> int:
    if reference_check() != 0:
        return 1
    out = os.environ.get('SELFHOST_OUT', '')
    if not out or not os.path.isfile(os.path.join(out, 'mojo_selfhost')):
        print('FAIL: SELFHOST_OUT is unset or holds no mojo_selfhost; '
              'point it at a directory built by '
              'tools/selfhost_probe.py build <dir>')
        return 1
    r = subprocess.run([PY, PROBE, 'probe', os.path.abspath(out), SUBJECT],
                       capture_output=True, text=True, timeout=600)
    report = r.stdout + r.stderr
    print(report)
    if CRASH in report:
        print('FAIL: %r appears in the self-hosted run' % CRASH)
        return 1
    if r.returncode != 0 or 'identical' not in r.stdout:
        print('FAIL: selfhost_probe did not report identical for funcs/28')
        return 1
    if 'DIFFERENT' in r.stdout:
        print('FAIL: selfhost_probe reported DIFFERENT for funcs/28')
        return 1
    print('PASS: self-hosted dump identical to the reference on funcs/28')
    return 0


if __name__ == '__main__':
    sys.exit(main())
