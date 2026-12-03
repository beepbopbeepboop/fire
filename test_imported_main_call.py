#!/usr/bin/env python3
"""A call to an imported function whose real name is `main` names its symbol.

`gen_func` renames a library module's `def main` to `_<module>_main` (the
root's own becomes `_gimple_main`) so it cannot collide with the C entry point,
but `main` is pinned in `_NO_OVERLOAD_MANGLE`, so `_func_csym` cannot express
that rename. The call site therefore emitted a bare `main (7);` that no unit
declares:

    implicit declaration of function 'main' [-Wimplicit-function-declaration]

(the c-analyzer's `c-analyzer.py` calling `from cpython.__main__ import
main`). `emit_funcs._module_main_symbol` is the one rule both halves ask — the
definition and both call paths (value and bare-statement).

The test builds the two-module shape, compiles with the runtime and compares
stdout with CPython. Before the fix gcc refuses the unit; after, it prints.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import platform

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from gimple_codegen import compile_to_gimple
from test_dict_tuple_key import RUNTIME

FILES = {
    'helper.py': '''def main(x):
    print(x)
''',
    'prog.py': '''from helper import main

main(7)
''',
}


def main():
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in FILES.items():
            with open(os.path.join(tmp, name), 'w') as f:
                f.write(text)
        entry = os.path.join(tmp, 'prog.py')
        c_src = compile_to_gimple(FILES['prog.py'], do_imports=True, filename=entry)
        # The C entry point's own wrapper (`int main (int argc, ...)`) is
        # expected; a CALL to the imported function must not use that symbol.
        if re.search(r'(?<![A-Za-z0-9_])main\s*\(\s*7\s*\)', c_src):
            problems.append('the call still emits the bare `main` symbol')
        cfile, exe = os.path.join(tmp, 't.c'), os.path.join(tmp, 't')
        with open(cfile, 'w') as f:
            f.write(c_src)
        sources = [cfile, os.path.join(RUNTIME, 'fire_runtime.c')]
        arch = ('fire_coro_ctx_aarch64.S'
                if platform.machine().lower() in ('arm64', 'aarch64')
                else 'fire_coro_ctx_generic.c')
        sources += [os.path.join(RUNTIME, x) for x in
                    ('fire_coro_gen.c', 'fire_coro.c', 'fire_async_sched.c', arch)]
        r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe, *sources, '-lm'],
                           capture_output=True, text=True)
        if r.returncode != 0:
            problems.append(f'gcc: {r.stderr.strip().splitlines()[:3]}')
        else:
            p = subprocess.run([exe], capture_output=True, text=True, cwd=tmp)
            want = subprocess.run([sys.executable, entry], capture_output=True,
                                  text=True, cwd=tmp,
                                  env=dict(os.environ, PYTHONPATH=tmp)).stdout
            if p.returncode != 0:
                problems.append(f'exit {p.returncode}: {p.stderr[-300:]}')
            if p.stdout != want:
                problems.append(f'stdout {p.stdout!r}, CPython {want!r}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  imported_main_call: a call to an imported `main` names the '
          'symbol its definition was emitted under, and runs like CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())
