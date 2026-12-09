#!/usr/bin/env python3
"""A class-body attribute read inside a comprehension keeps its real type.

`[cls.kind for cls in [Base, Child]]` (and the dict-comprehension spelling
`{cls.kind: cls for cls in [Base, Child]}`, which is the c-analyzer's
`KIND_CLASSES = {cls.kind: cls for cls in [Variable, ...]}` at
`c_parser/info.py:1358`) reads `kind` through a class OBJECT held in a plain
tag word. There is no static class for the `_class_attrs` member path to
resolve against, so the C type of the read came from `_known_field_type` — a
name-only scan over every struct in the compilation, INCLUDING the compiler's
own AST nodes. `Comprehension.kind` is a `char *`, so an int class-body
attribute was typed as a string and appended with `mojo_list_append_str`:

  * `kind = 0` printed `None` (NULL is the string sentinel), and
  * `kind = 100000` was a wild pointer dereference — SIGSEGV, exit 139.

The class-body attribute's own declared type (the word the registered reader
answers) now decides: an int attribute appends as a word, and a `char *`
attribute still appends as a string. The two attribute kinds are compiled as
separate programs on purpose: one program may declare `kind` with one C type
(two classes disagreeing about a name keeps the old name-based answer), so
mixing them would test the ambiguity rule rather than this fix.

The expectation is CPython's stdout on the same source, never a literal.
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

INT_SRC = '''class Base:
    kind = 100000

class Child(Base):
    kind = 100001

G = [cls.kind for cls in [Base, Child]]
print(G)

# The dict-comprehension spelling the c-analyzer uses for KIND_CLASSES.
D = {cls.kind: 1 for cls in [Base, Child]}
print(len(D), sorted(D))

# `sorted(<int-keyed dict>)` orders the integer KEYS numerically. An all-int
# key list carries no kinds row (be2d55e0e), so this is the shape that used
# to reach the string comparator through `mojo_dict_sorted_keys`' STR bias:
# keys at/above the comparator's pointer window (100000 above) strcmp'd as
# `char *` and segfaulted, smaller keys came back in range-guard order
# ([3, 0, 100000]), and a key above 2 GiB is pointer-shaped to a range test
# while being a bare integer to the sound discriminator.
print(sorted({100000: 1, 3: 2, 0: 3}))
print(sorted({3000000000: 1, 5: 2}))

# The value 0 is the spelling that used to print None, not 0.
class Zero:
    kind = 0

print([cls.kind for cls in [Zero]])

# The element is a word, so ordinary arithmetic on it works.
print(G[1] + 1)
'''

STR_SRC = '''class Named:
    kind = 'var'

class Named2(Named):
    kind = 'stmt'

print([cls.kind for cls in [Named, Named2]])
print({cls.kind: 1 for cls in [Named, Named2]})

# The string domain through the same `sorted(<dict>)` entry point: ordering
# is lexicographic, not numeric and not by address.
SD = {cls.kind: 1 for cls in [Named, Named2]}
print(sorted(SD))
'''


def _run_compiled(src):
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        cfile, exe = os.path.join(tmp, 't.c'), os.path.join(tmp, 't')
        with open(cfile, 'w') as f:
            f.write(compile_to_gimple(src))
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


def _compare(label, src, problems):
    p = _run_compiled(src)
    want = subprocess.run([sys.executable, '-c', src], capture_output=True,
                          text=True).stdout
    if p.returncode != 0:
        problems.append(f'{label}: exit {p.returncode}: {p.stderr[-300:]}')
    if p.stdout != want:
        problems.append(f'{label}: stdout {p.stdout!r}, CPython {want!r}')


def main():
    problems = []
    _compare('int', INT_SRC, problems)
    _compare('str', STR_SRC, problems)
    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  classattr_comprehension: a class-body attribute keeps its '
          'real type inside a comprehension (int word and char *)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
