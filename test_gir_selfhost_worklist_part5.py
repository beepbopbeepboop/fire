#!/usr/bin/env python3
"""Done-when pin for the GIR self-host worklist part 5 NUL-string defect: the self-hosted binary's repr of a NUL string.

The doc's acceptance #1 is that `strings/18_repr_string_quotes.py` is OK under
the SELF-HOSTED binary. That needs a built self-host (`tools/selfhost_probe.py
build`, about 15 minutes and 10 GB), which is the integrator's run, so this test
takes the built output directory from SELFHOST_OUT and fails when it is unset:
a silent skip here would report the bug as fixed without the one check that
proves it.

Run (after a build):
    SELFHOST_OUT=<dir with mojo_selfhost> python3 test_gir_selfhost_worklist_part5.py

The probe compares the self-hosted `--dump-full` of each program against the
reference's, line for line, and prints `identical` for a match; this test
requires that verdict for the one program the doc names, and exit 0 from the probe.

The reference-codegen regression for the same defect (the table in the doc,
checked against CPython's output) is test_gimple_string_nul_literal.py.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import SWEEP_TIMEOUT_S  # noqa: E402
PROGRAM = os.path.join('tools', 'pydiff_corpus', 'strings', '18_repr_string_quotes.py')


def main() -> int:
    out_dir = os.environ.get('SELFHOST_OUT', '')
    if not out_dir:
        print('FAIL  test_gir_selfhost_worklist_part5  SELFHOST_OUT is unset: point it at a '
              'built self-host directory (python3 tools/selfhost_probe.py build <dir>)')
        return 1
    if not os.path.exists(os.path.join(out_dir, 'mojo_selfhost')):
        print(f'FAIL  test_gir_selfhost_worklist_part5  no mojo_selfhost binary in {out_dir}')
        return 1

    run = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
         '--label', 'selfhost-probe-worklist-part5', '--',
         sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir, os.path.join(HERE, PROGRAM)],
        capture_output=True, text=True, cwd=HERE, timeout=SWEEP_TIMEOUT_S)
    report = run.stdout + run.stderr
    name = os.path.splitext(os.path.basename(PROGRAM))[0]
    line = next((ln for ln in report.splitlines() if ln.startswith(name)), '')
    if run.returncode != 0 or 'identical' not in line:
        print(f'FAIL  test_gir_selfhost_worklist_part5  probe exit {run.returncode}: '
              f'{line or report[-500:]!r}')
        return 1
    print(f'PASS  self-hosted repr of a NUL string matches the reference: {line.strip()}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
