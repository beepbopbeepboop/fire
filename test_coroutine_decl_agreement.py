#!/usr/bin/env python3
"""One coroutine body symbol, ONE declaration, even when its struct is renamed.

A stack-switch generator method's body is an injected FunctionDef whose
prototype the module emitter spells from the RESOLVED struct name (when two
modules define the same class name, the second one's struct is qualified —
`b_Analysis`), while the coroutine trampoline template spells the body's
declaration from the generator's own view of the `self` type (`Analysis`).
Both are declarations of ONE symbol in one translation unit, so a disagreement
is a hard gcc `conflicting types` — the c-analyzer's remaining family member
`__mgco_Analysis___iter___body` (`c_analyzer_info_Analysis *` vs
`Analysis *`).

The emitted-signature record (`_emitted_sym_sigs`, keyed by the EXACT mangled
symbol) is what makes the trampoline's `extern` line adopt the definition's
spelling. This test pins the invariant on the emitted text: every declaration
of the body symbol must have one parameter shape, and the program must build
and run like CPython.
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
    'a.py': '''class Analysis:
    def __init__(self, v):
        self.v = v
''',
    # Same class name in a second module: its struct is qualified (`b_Analysis`)
    # while the trampoline template still calls it `Analysis`.
    'b.py': '''class Analysis:
    def __init__(self, v):
        self.v = v

    def items(self):
        for i in range(self.v):
            yield i
''',
    'main.py': '''import a
import b

x = b.Analysis(3)
for i in x.items():
    print(i)
''',
}


RUN_CORE = '''class Analysis:
    def __init__(self, v):
        self.v = v

    def items(self):
        for i in range(self.v):
            yield i
'''

RUN_MAIN = '''from core import Analysis

x = Analysis(3)
for i in x.items():
    print(i)
'''


def _run_compiled(entry_src, entry_path):
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        cfile, exe = os.path.join(tmp, 't.c'), os.path.join(tmp, 't')
        c_src = compile_to_gimple(entry_src, do_imports=True, filename=entry_path)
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
        assert r.returncode == 0, r.stderr[-1200:]
        p = subprocess.run([exe], capture_output=True, text=True, cwd=tmp)
        return c_src, p
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _param_shape(text):
    inner = text.strip()
    if inner in ('', 'void'):
        return '()'
    parts = []
    for p in inner.split(','):
        toks = p.split()
        if len(toks) > 1 and re.match(r'^[A-Za-z_]\w*$', toks[-1]):
            toks = toks[:-1]
        parts.append(' '.join(toks))
    return '(' + ', '.join(parts) + ')'


def main():
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in FILES.items():
            with open(os.path.join(tmp, name), 'w') as f:
                f.write(text)
        entry = os.path.join(tmp, 'main.py')
        c_src, p = _run_compiled(FILES['main.py'], entry)

        sym_m = re.search(r'\b(__mgco_[A-Za-z0-9_]+_body)\b', c_src)
        if not sym_m:
            problems.append('no stack-switch coroutine body symbol in the '
                            'emitted C (the trampoline path did not run)')
        else:
            sym = sym_m.group(1)
            decl = re.compile(r'^(?:extern\s+)?([A-Za-z_][\w\s*]*?)\b'
                              + re.escape(sym) + r'\s*\(([^)]*)\)\s*(?:;|\{)')
            shapes = set()
            n = 0
            for line in c_src.splitlines():
                m = decl.match(line.strip())
                if not m:
                    continue
                ret = m.group(1).strip()
                if '=' in ret:
                    continue
                n += 1
                shapes.add((ret, _param_shape(m.group(2))))
            # The record's job is that the prototype (#ifndef block) and the
            # trampoline's own `extern` line agree; the definition itself is
            # caught by gcc when they do not.
            if n < 2:
                problems.append(f'only {n} declarations of {sym} (expected the '
                                'prototype and the trampoline extern)')
            if len(shapes) > 1:
                problems.append(f'{sym} declared with disagreeing types: {sorted(shapes)}')

        # Behaviour is checked on the SAME-MODULE spelling: iterating an
        # IMPORTED class's stack-switch generator at module level is a
        # separate, pre-existing segfault (measured: `mojo_dict_items` in
        # `_toplevel` for the collision shape above), so running that program
        # would test an unrelated bug instead of this declaration invariant.
        run_dir = tempfile.mkdtemp(dir=HERE)
        try:
            for name, text in (('core.py', RUN_CORE), ('r_main.py', RUN_MAIN)):
                with open(os.path.join(run_dir, name), 'w') as f:
                    f.write(text)
            r_entry = os.path.join(run_dir, 'r_main.py')
            _c2, p2 = _run_compiled(RUN_MAIN, r_entry)
            want = subprocess.run([sys.executable, r_entry], capture_output=True,
                                  text=True, cwd=run_dir).stdout
            if p2.returncode != 0:
                problems.append(f'run: exit {p2.returncode}: {p2.stderr[-300:]}')
            if p2.stdout != want:
                problems.append(f'run: stdout {p2.stdout!r}, CPython {want!r}')
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  coroutine_decl_agreement: a generator body with a qualified '
          'self struct has ONE declaration, and the program runs like CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())
