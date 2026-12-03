#!/usr/bin/env python3
"""A lifted closure's C symbol carries its DEFINING module's identity.

`closure_lifted_name` composes `<enclosing>_<inner>` with no module identity, so
two modules that each define a same-named factory with a same-named nested def
both lifted to ONE symbol — the c-analyzer's
`redefinition of 'add_output_cli_process_args'` (`c_parser.__main__.add_output_cli`
and `c_analyzer.__main__.add_output_cli`). They are genuinely different
closures, so each needs its own symbol. `closures.closure_lift_tag` gives every
lifted name a tag derived from the DEFINING FILE (parent dir + stem outside the
stdlib, `module_name_for_path`'s dotted identity for stdlib), applied once at
the front of the composed name, so nested closures keep composing.

The same rule must NOT split one closure: the SAME module imported under a
relative spelling (`from . import sub`, compiled as `.sub`) and an absolute one
(`import pkg.sub`) is one file, so both units emit ONE symbol — reusing the
same tag — and the body is emitted once.

This test builds both shapes in one program and checks the emitted C: two
distinct symbols for the two modules' closures, exactly one for the
once-defined closure, and a binary that matches CPython.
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
    'a.py': '''def add_output(parser):
    def process_args(args):
        return args + 1

    return process_args
''',
    'b.py': '''def add_output(parser):
    def process_args(args):
        return args + 2

    return process_args
''',
    'pkg/__init__.py': '',
    'pkg/sub.py': '''def outer(p):
    def process(x):
        return x + p
    return process
''',
    'pkg/use1.py': '''from . import sub

def go():
    print(sub.outer(1)(10))
''',
    'app.py': '''import a
import b
import pkg.sub
import pkg.use1

print(a.add_output(1)(10))
print(b.add_output(1)(10))
pkg.use1.go()
print(pkg.sub.outer(2)(20))
''',
}


def _defs(c_src, suffix):
    return re.findall(r'^_*GIMPLE .*?\b(\w*' + re.escape(suffix) + r')\s*\(',
                      c_src, re.MULTILINE)


def main():
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in FILES.items():
            path = os.path.join(tmp, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                f.write(text)
        entry = os.path.join(tmp, 'app.py')
        c_src = compile_to_gimple(FILES['app.py'], do_imports=True, filename=entry)

        # Two DIFFERENT closures that happen to share an enclosing/inner name.
        two = _defs(c_src, 'add_output_process_args')
        if len(two) != 2:
            problems.append(f'expected two add_output closures, found {two}')
        elif len(set(two)) != 2:
            problems.append(f'both modules\' closures share one symbol: {sorted(two)}')

        # ONE closure reached through two import spellings: one symbol, one body.
        one = _defs(c_src, 'outer_process')
        if len(one) != 1:
            problems.append(f'the same closure was emitted {len(one)} times: {one}')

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
    print('PASS  closure_symbol_identity: different modules\' same-named '
          'closures get distinct symbols, one closure reached through two '
          'import spellings gets one, and the program runs like CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())
