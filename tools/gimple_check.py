#!/usr/bin/env python3
"""Compile the C the Python compiler emits for the compiler's own modules.

    python3 tools/gimple_check.py [-j N] [files...]

`fire.py build` of the compiler spends ~30 minutes emitting C before GCC sees
any of it, so one `__GIMPLE` syntax error costs that long. This dumps each
module by itself and runs `gcc -fgimple` on it; the default file list is every
module under mojo/ plus the top-level compiler sources. Exit 1 on any error.
"""
import argparse
import concurrent.futures as cf
import glob
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import build_config  # noqa: E402

TOP = ('fire.py', 'fire_compiler.py', 'gimple_codegen.py', 'module_loader.py',
       'myinterpreter.py', 'driver.py', 'monomorphize.py', 'elaborate.py')


def default_files() -> list:
    out = [os.path.join(ROOT, f) for f in TOP if os.path.exists(os.path.join(ROOT, f))]
    out += sorted(glob.glob(os.path.join(ROOT, 'mojo', '**', '*.py'), recursive=True))
    return [f for f in out if os.path.basename(f) != '__init__.py']


def check(src: str, gcc: str) -> tuple:
    """`(src, first error lines)`; an empty list is a clean compile."""
    with tempfile.TemporaryDirectory() as tmp:
        dump = subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump', src],
                              cwd=tmp, capture_output=True, text=True, timeout=1800)
        cis = glob.glob(os.path.join(tmp, '*.ci'))
        if dump.returncode != 0 or not cis:
            return src, ['dump failed: ' + (dump.stderr or dump.stdout).strip()[-300:]]
        cc = subprocess.run([gcc, '-fgimple', '-S', '-I', os.path.join(ROOT, 'runtime'),
                             '-Werror=int-conversion', '-x', 'c', cis[0], '-o', os.devnull],
                            capture_output=True, text=True, timeout=1800)
        errors = [line for line in cc.stderr.splitlines() if 'error:' in line]
        if cc.returncode != 0 and not errors:
            errors = [cc.stderr.strip()[-300:]]
        return src, errors[:4]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('-j', '--jobs', type=int, default=4)
    ap.add_argument('files', nargs='*')
    args = ap.parse_args()
    files = [os.path.abspath(f) for f in args.files] or default_files()
    gcc = build_config.find_gcc()
    bad = 0
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        for src, errors in pool.map(lambda f: check(f, gcc), files):
            if errors:
                bad += 1
                print(f'FAIL {os.path.relpath(src, ROOT)}', flush=True)
                for line in errors:
                    print('     ' + line[:200], flush=True)
    print(f'gimple_check: {len(files)} modules, {bad} failing')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
