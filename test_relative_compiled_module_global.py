#!/usr/bin/env python3
"""A module compiled under a RELATIVE name is read back by its ABSOLUTE name.

`pkg/submod.py` imported as `.submod` by its package compiles under the key
`.submod`, so its globals struct is `__submod_globals`. A later importer
inside a sibling submodule (`pkg/__main__.py`'s `from . import submod`) binds
the SAME module by its absolute name `pkg.submod`, and the read named a struct
that does not exist:

    _t1 = _pkg_submod_globals.K;                 /* emitted */
    struct __submod_toplev __submod_globals;     /* declared */

gcc: `'_pkg_submod_globals' undeclared (first use in this function); did you
mean '__submod_globals'?` — and, for an `in` operand, the c-analyzer's 31
`expected ';' before '.' token` errors at `cpython/__main__.py`
(`_analyzer.KNOWN_IN_DOT_C`, `_capi.KINDS`, `_capi._FORMATS`).

`emit_exprs._resolve_module_globals_name` resolves the module reference to the
key it was actually registered under, by SOURCE-PATH identity (candidate-path
resolution, the same rules `_compile_imported_module` uses) — never by
basename, so a different module that merely shares a basename is not picked.

The test builds the two-module shape, compiles it with the runtime and compares
stdout with CPython. Before the fix gcc refuses the unit (`'_pkg_submod_globals'
undeclared`); after, both print the dict.
"""
import os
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
    'pkg/__init__.py': '',
    'pkg/submod.py': "K = {'a': 1}\n",
    'pkg/__main__.py': '''from . import submod

def run():
    print(submod.K)
''',
    'app.py': '''from pkg.__main__ import run

run()
''',
}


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
            problems.append(f'gcc: {r.stderr.strip().splitlines()[-3:]}')
        else:
            p = subprocess.run([exe], capture_output=True, text=True, cwd=tmp)
            want = subprocess.run([sys.executable, entry], capture_output=True,
                                  text=True, cwd=tmp,
                                  env=dict(os.environ, PYTHONPATH=tmp)).stdout
            if p.returncode != 0:
                problems.append(f'exit {p.returncode}: {p.stderr[-300:]}')
            if p.stdout != want:
                problems.append(f'stdout {p.stdout!r}, CPython {want!r}')
        # The emitted read must name the DECLARED struct, not the absolute
        # spelling of a module compiled relatively.
        if '_pkg_submod_globals' in c_src:
            problems.append('the emitted C reads `_pkg_submod_globals` while '
                            'the struct is `__submod_globals`')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  relative_compiled_module_global: a module compiled as '
          '`.submod` is read back through `__submod_globals` from an absolute '
          'importer, and the program runs like CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())
