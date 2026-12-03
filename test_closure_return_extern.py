#!/usr/bin/env python3
"""A closure-returning function imported from a sibling keeps ONE declaration.

`helper.make()` builds and returns a nested `def`, so its C return type is the
runtime's bound-method value (`MojoBoundMethod *`) while the import SCAN
(`module_loader`) defaults an unannotated `def` to `int64_t`. The extern the
importing unit emits therefore has to take the DEFINITION's answer; when it
does not, the single-TU build is a hard gcc

    conflicting types for 'helper_make_...'; have 'int64_t(char *)'
    note: previous definition ... with type 'MojoBoundMethod *(char *)'

which is exactly the c-analyzer's first family member
(`c_parser_preprocessor_get_preprocessor_57bf70`). The extern is spelled by
`module_gen` from `sym_info['module']`; `_home_def_return_type_by_module`
resolves the definition's published answer under THAT module's qualifier,
because the name-keyed tiers are first-claim shared registries and two modules
can define the same bare name in one closure.

This pins the invariant on the emitted text: every declaration of the symbol
(the `extern ... /* from helper */`, the definition's own prototype and the
definition) must agree on the return type and the parameter list, and the
program must build into a binary that matches CPython.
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

HELPER = '''def make(*, tag='a'):
    def inner(x):
        return tag + x
    return inner
'''

MAIN = '''import helper

g = helper.make(tag='b:')
print(g('x'))
h = helper.make(tag='c:')
print(h('y'))
'''


def _run_compiled(entry_src, entry_path, workdir):
    cfile, exe = os.path.join(workdir, 't.c'), os.path.join(workdir, 't')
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
    return c_src, subprocess.run([exe], capture_output=True, text=True, cwd=workdir)


def _param_shape(text):
    """`(char * tag, int64_t)` -> `(char *, int64_t)`: drop parameter NAMES so
    a declaration and a definition of the same function compare equal."""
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


def _declarations(c_src, sym):
    """(kind, ret, params) for every declared/defined occurrence of `sym`."""
    out = []
    pat = re.compile(r'^(?:extern\s+)?(.+?)\b' + re.escape(sym) + r'\s*\(([^)]*)\)\s*(?:;|\{)')
    for line in c_src.splitlines():
        stripped = line.strip()
        m = pat.match(stripped)
        if not m:
            continue
        ret = m.group(1).strip()
        # A CALL through the symbol also ends in `;` (`_t28 = helper_make_…(…)`);
        # it is not a declaration. Every real type prefix is a plain type text.
        if '=' in ret or not ret:
            continue
        kind = 'extern' if stripped.startswith('extern') else 'decl'
        out.append((kind, ret, _param_shape(m.group(2))))
    return out


def main():
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in (('helper.py', HELPER), ('main.py', MAIN)):
            with open(os.path.join(tmp, name), 'w') as f:
                f.write(text)
        entry = os.path.join(tmp, 'main.py')
        # The mangled symbol of `helper.make`; its suffix is derived from the
        # parameter shape, so find it in the extern the importer emitted.
        c_src, p = _run_compiled(MAIN, entry, tmp)
        m = re.search(r'extern\s+.+?\b(helper_make_[0-9a-f]{6})\s*\(', c_src)
        if not m:
            problems.append('no extern for helper.make in the emitted C '
                            '(the import path this test exists to check did '
                            'not run)')
        else:
            sym = m.group(1)
            decls = _declarations(c_src, sym)
            if len(decls) < 2:
                problems.append(f'only {len(decls)} declaration(s) of {sym}')
            shapes = sorted({(ret, params) for _kind, ret, params in decls})
            if len(shapes) > 1:
                problems.append(f'{sym} is declared with disagreeing types: {shapes}')
            if not any(kind == 'extern' for kind, _r, _p in decls):
                problems.append(f'{sym}: no extern among {[k for k, _r, _p in decls]}')
        want = subprocess.run([sys.executable, entry], capture_output=True,
                              text=True, cwd=tmp).stdout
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
    print('PASS  closure_return_extern: a closure-returning sibling function is '
          'declared once, with the definition\'s shape, and runs like CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())
