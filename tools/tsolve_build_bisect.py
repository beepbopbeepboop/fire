#!/usr/bin/env python3
"""Which S4/S5/S6 switch, set while the self-hosted compiler is BUILT, makes the binary diverge.

    python3 tools/tsolve_build_bisect.py <out_dir> <program.mojo> <ci-line-regex> params fields locals

For each named switch: build `tools/selfhost_probe.py build` with ONLY that switch on at build time
(the other two `=0`), run the binary's `--dump-full` on the program with all three `=0` at run time (so
the runtime cannot be the cause), and print the first generated line matching the regex plus the
reference's line. One build at a time, under tools/memslot.py (~45 min, 30 GB each). It exists because a
binary built with the switches on diverged from the reference (bugs/focus/GIR_type_solver.md, 2026-12-21)
while the reference itself and the same binary with the switches off at run time agreed on the answer.
"""
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def switch_env(on: str) -> dict:
    env = dict(os.environ, SELFHOST_PROBE_KEEP='1', FIRE_KEEP_BUILD_SCRATCH='1')
    for name in ('PARAMS', 'FIELDS', 'LOCALS'):
        env['FIRE_TSOLVE_' + name] = '1' if name.lower() == on else '0'
    return env


def first_match(path: str, rx: str) -> str:
    pat = re.compile(rx)
    with open(path, errors='replace') as f:
        for ln in f:
            if pat.search(ln):
                return ln.rstrip()
    return '<no match>'


def main(argv: list) -> int:
    if len(argv) < 5:
        print(__doc__)
        return 2
    out_dir, prog, rx = os.path.abspath(argv[1]), os.path.abspath(argv[2]), argv[3]
    os.makedirs(out_dir, exist_ok=True)
    ref_dir = os.path.join(out_dir, 'ref')
    os.makedirs(ref_dir, exist_ok=True)
    shutil.copy(prog, os.path.join(ref_dir, 'p.mojo'))
    off = dict(os.environ, FIRE_TSOLVE_PARAMS='0', FIRE_TSOLVE_FIELDS='0', FIRE_TSOLVE_LOCALS='0')
    subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full', 'p.mojo'],
                   cwd=ref_dir, env=off, capture_output=True)
    print('reference:', first_match(os.path.join(ref_dir, 'p.ci'), rx), flush=True)
    for sw in argv[4:]:
        d = os.path.join(out_dir, 'b_' + sw)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        log = os.path.join(out_dir, 'b_' + sw + '.log')
        with open(log, 'w') as lf:
            subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'memslot.py'), '--gb', '30',
                            '--minutes', '240', '--label', 'tsbb-' + sw, '--', sys.executable,
                            os.path.join(ROOT, 'tools', 'selfhost_probe.py'), 'build', d],
                           env=switch_env(sw), stdout=lf, stderr=subprocess.STDOUT)
        exe = os.path.join(d, 'mojo_selfhost')
        if not os.path.exists(exe):
            print(sw, 'BUILD-FAILED, see', log, flush=True)
            continue
        run_dir = os.path.join(d, 'run')
        os.makedirs(run_dir)
        shutil.copy(prog, os.path.join(run_dir, 'p.mojo'))
        subprocess.run([exe, '--dump-full', 'p.mojo'], cwd=run_dir, env=off, capture_output=True)
        print(sw, ':', first_match(os.path.join(run_dir, 'p.ci'), rx), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
