#!/usr/bin/env python3
"""A class-body attribute read on a class OBJECT from an IMPORTED module.

`pkg/mod.py` defines `class Base: kind = 7` / `class Child(Base): kind = 8` and
iterates the classes at module level — `for cls in [Base, Child]:
    print(cls.kind)` — which is the class-object attribute read the c-analyzer's
`KIND_CLASSES = {cls.kind: cls for cls in [Variable, ...]}`
(`c_parser/info.py:1358`) needs. The classes are LOCAL to the
module that iterates them, so no cross-module global read is involved.

The run-time class table asks registered CLASSATTR READERS for an attribute a
class body declares. The reader used to be emitted only by the unit that owns
the struct typedefs (`emit_struct_defs`) under ONE fixed static name, so an
imported module compiled by a throwaway temp gen STORED
`_classattr_Base__kind` and could never READ it back: the iteration raised
`AttributeError: kind` at `mojo_obj_getattr(<class tag>, "kind")`. The fix
emits one reader per module (unique static name + its own constructor, the
runtime already keeps a list of readers).

Fails before (`AttributeError: kind`, exit 1) and passes after;
the expectation is CPython's stdout on the same files, not a literal.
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
    'pkg/__init__.py': 'from .mod import GROUPS\n',
    'pkg/mod.py': (
        'SEVEN = 7\n'
        'EIGHT = 8\n'
        '\n'
        'class Base:\n'
        '    kind = SEVEN\n'
        '\n'
        'class Child(Base):\n'
        '    kind = EIGHT\n'
        '\n'
        'for cls in [Base, Child]:\n'
        '    print(cls.kind)\n'
    ),
    'main.py': 'import pkg\n',
}


def _run_compiled(entry_src, entry_path):
    c_src = compile_to_gimple(entry_src, do_imports=True, filename=entry_path)
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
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
        assert r.returncode == 0, r.stderr[-800:]
        return subprocess.run([exe], capture_output=True, text=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in FILES.items():
            path = os.path.join(tmp, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                f.write(text)
        entry = os.path.join(tmp, 'main.py')
        p = _run_compiled(FILES['main.py'], entry)
        want = subprocess.run([sys.executable, entry], capture_output=True,
                              text=True, cwd=tmp,
                              env=dict(os.environ, PYTHONPATH=tmp)).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    problems = []
    if p.returncode != 0:
        problems.append(f'exit {p.returncode}: {p.stderr[-300:]}')
    if p.stdout != want:
        problems.append(f'stdout {p.stdout!r}, CPython {want!r}')
    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  classattr_module_reader: an imported module reads its own '
          "classes' body attributes through a class object")
    return 0


if __name__ == '__main__':
    sys.exit(main())
