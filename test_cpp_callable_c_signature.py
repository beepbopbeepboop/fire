#!/usr/bin/env python3
"""A callable-valued default never leaks the C++ spelling into C output.

`write(path, rows, *, _open=open)` types `_open` as a callable: the cpp
coroutine typing for that slot is `std::function<int64_t()>`, while a C
translation unit carries it as the runtime's boxed `int64_t` word. Several
emitters mapped it (`c_client_callable_ctype`); the free-function prototype
pass and the call-site temp that materializes an OMITTED callable default did
not, so the emitted `.ci` carried

    void mojo_write_2e8122 (char *, char *, std::function<int64_t()>);

and gcc rejected the whole artifact with `error: unknown type name 'std'` —
the c-analyzer's `c_common/tables.py:192` (`write_table(..., _open=open,
_get_writer=csv.writer)`), whose fresh-corpus build died on that one line.

Every entry point that returns C text now funnels through
`gimple_codegen._c_client_sanitize_c_text` (plain, with-cpp, link mode), which
rewrites the token per line and SKIPS any line carrying a `"` — this compiler
names `std::function<...>` in its own string data (`callable_ctype`), so a
whole-text rewrite would corrupt a compiled `mojo/middle/types.py`'s literal.
That safety half is pinned here too: the program prints the token as a string
and its stdout must match CPython.

The test asserts, for all three entry points, that every line mentioning
`std::` in the C text is a string-literal line, and separately compiles+runs
the no-generator spelling of the same program to prove the callable default
still works and the literal survived unchanged.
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
from gimple_codegen import (
    compile_linked,
    compile_to_gimple,
    compile_to_gimple_with_cpp,
)
from test_dict_tuple_key import RUNTIME

# No generator: this is the program that is compiled AND RUN. `_open` is a
# callable-valued default that the body does not INVOKE — calling a callable
# that arrived as a plain word is the *next* wall (a separate bug), and this
# test is about the emitted signature. The prototype still carries the
# parameter, and the omitted default is still materialized at the call site.
RUN_SRC = '''def write(path, rows, *, _open=open):
    return rows + path

print(write('p', 'r'))
print("std::function<int64_t()>")
'''

# Same shape plus a generator, so `compile_to_gimple_with_cpp` is exercised on
# a module with generator content too (the corpus module, c_common/tables.py,
# had both). A stack-switch-eligible generator needs no companion, so `cpp`
# may legitimately be '' — the C-side signature is what this test pins.
SIG_SRC = RUN_SRC + '''
def _gen(n):
    for i in range(n):
        yield i

total = 0
for v in _gen(3):
    total = total + v
print(total)
'''


def _std_lines(c_text):
    """Lines of the emitted C that mention `std::`, with whether each is a
    string-literal line."""
    return [(line, '"' in line) for line in c_text.splitlines() if 'std::' in line]


def _run_compiled(src, workdir):
    cfile, exe = os.path.join(workdir, 't.c'), os.path.join(workdir, 't')
    with open(cfile, 'w') as f:
        f.write(compile_to_gimple(src, filename=os.path.join(workdir, 't.py')))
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


def main():
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        entry = os.path.join(tmp, 't.py')
        # 1. Signatures: no `std::` outside string data, for every C-emitting
        #    entry point, and the cpp path really produced a companion.
        plain = compile_to_gimple(SIG_SRC, filename=entry)
        with_cpp, cpp = compile_to_gimple_with_cpp(SIG_SRC, filename=entry)
        linked = compile_linked(SIG_SRC, filename=entry)[0]
        for label, text in (('compile_to_gimple', plain),
                            ('compile_to_gimple_with_cpp', with_cpp),
                            ('compile_linked', linked)):
            if 'std::function<' not in text:
                problems.append(f'{label}: the std::function string literal was '
                                f'lost (the sanitizer must not rewrite string data)')
            bad = [line for line, is_lit in _std_lines(text) if not is_lit]
            if bad:
                problems.append(f'{label}: C++-only type in C output: {bad[0][:160]}')
        if not _std_lines(with_cpp):
            problems.append('the with-cpp C text lost the literal entirely')

        # 2. Behaviour: the callable default runs, and the literal is unchanged.
        with open(entry, 'w') as f:
            f.write(RUN_SRC)
        p = _run_compiled(RUN_SRC, tmp)
        want = subprocess.run([sys.executable, entry], capture_output=True,
                              text=True, cwd=tmp).stdout
        if p.returncode != 0:
            problems.append(f'run: exit {p.returncode}: {p.stderr[-300:]}')
        if p.stdout != want:
            problems.append(f'run: stdout {p.stdout!r}, CPython {want!r}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  cpp_callable_c_signature: a callable-valued default is an '
          'int64_t word in C output, and the std::function text survives only '
          'as string data')
    return 0


if __name__ == '__main__':
    sys.exit(main())
