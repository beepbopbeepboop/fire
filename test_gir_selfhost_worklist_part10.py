"""GIR self-host worklist part 10: the self-hosted `mojoc` must not depend on its cwd.

A trivial program run through the self-hosted binary with the binary's working
directory set to the program's own directory must exit 0 with the same output on
every run, exactly as it does from any other directory. Before the fix the
binary's `_SELFHOST_DIR` answered the process CWD (`module_loader.compiler_source_dir`
returns `dirname(abspath('<bootstrap>'))` == CWD when MOJO_HOME is unset), so every
compiler-source lookup keyed on it read the program's directory instead of the
compiler's own source.

Needs the self-hosted binary: `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`, built
by `python3 tools/selfhost_probe.py build <dir>`. It FAILS when SELFHOST_OUT is unset
or the binary is missing; it does not skip. Run under tools/memcap.py --limit-gb 8.

`--dump-full` writes `<program>.ci` next to the program and prints nothing to
stdout, so "the same output" is the `.ci` bytes (freshly written each run),
not stdout -- an earlier version of this harness asserted non-empty stdout
and failed every run of a healthy binary.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
RUNS = 10
PROGRAM = 'print("hello from part 10")\n'


def main() -> int:
    out_dir = os.environ.get('SELFHOST_OUT', '')
    if not out_dir:
        print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
              'mojo_selfhost built by tools/selfhost_probe.py build')
        return 1
    exe = os.path.abspath(os.path.join(out_dir, 'mojo_selfhost'))
    if not os.path.isfile(exe):
        print('FAIL: no self-hosted binary at %s' % exe)
        return 1

    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as prog_dir:
        src = os.path.join(prog_dir, 'part10_prog.mojo')
        with open(src, 'w') as f:
            f.write(PROGRAM)
        # MOJO_HOME is removed on purpose: with it set, the binary's compiler-source
        # directory comes from MOJO_HOME and the cwd is not consulted at all.
        env = {k: v for k, v in os.environ.items() if k != 'MOJO_HOME'}
        ci_path = os.path.join(prog_dir, os.path.splitext(os.path.basename(src))[0] + '.ci')
        results = []
        for i in range(RUNS):
            if os.path.exists(ci_path):
                os.unlink(ci_path)
            p = subprocess.run([exe, '--dump-full', os.path.basename(src)],
                               cwd=prog_dir, env=env, capture_output=True, timeout=COMPILE_TIMEOUT_S)
            err = p.stderr.decode('utf8', 'replace')
            if p.returncode != 0:
                print('FAIL: run %d from the program directory exited %d\n%s'
                      % (i + 1, p.returncode, err[-2000:]))
                return 1
            if not os.path.isfile(ci_path):
                print('FAIL: run %d wrote no .ci (stdout=%r, stderr=%s)'
                      % (i + 1, p.stdout[:200], err[-2000:]))
                return 1
            with open(ci_path, 'rb') as f:
                ci = f.read()
            if not ci:
                print('FAIL: run %d wrote an empty .ci' % (i + 1))
                return 1
            results.append((p.returncode, p.stdout, ci))
    if any(r[1] != results[0][1] or r[2] != results[0][2] for r in results):
        print('FAIL: output differs between runs from the program directory')
        return 1
    print('PASS: %d runs from the program directory, all exit 0 with identical output'
          % RUNS)
    return 0


if __name__ == '__main__':
    sys.exit(main())
