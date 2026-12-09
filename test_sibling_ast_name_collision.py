#!/usr/bin/env python3
"""Regression: a sibling module's class whose bare name is one of this compiler's
own AST node names (`IfStmt`, `ForStmt`, `WhileStmt`, `Parser`, ...) must keep
its OWN layout in the generated C, not the compiler's pre-seeded AST layout.

The repro is the real CPython `Tools/cases_generator` parser set
(parsing.py, parser.py, plexer.py, lexer.py, cwriter.py). The toy two-file
fixture passes on the current tree and proves nothing, so it is not used.

Checks (both through compile_to_gimple(do_imports=True)):
  (a) the `IfStmt` typedef carries if_/body/else_ and not then_body/elifs;
  (b) gcc -fgimple -fsyntax-only accepts the generated C with no `error:`.

SKIP (exit 0) when the CPython source tree is absent. Locate it with
$PYTHON_SRC, default /Users/mrs/net/Python-3.14.6.

Run: `python3 test_sibling_ast_name_collision.py`
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from gimple_codegen import compile_to_gimple, compile_to_gimple_linked

SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

PY_SRC = os.environ.get('PYTHON_SRC', '/Users/mrs/net/Python-3.14.6')
CG_DIR = os.path.join(PY_SRC, 'Tools', 'cases_generator')
SIBLINGS = ['parsing.py', 'parser.py', 'plexer.py', 'lexer.py', 'cwriter.py']

MAIN_SRC = '''import parser

def f() -> int:
    s = parser.IfStmt(1, 2, 3, 4, 5)
    return s.if_
'''


def _ifstmt_typedef(c_src: str) -> str | None:
    """Return the body of the sibling IfStmt typedef.

    The sibling module's class may keep the bare name or take a
    module-qualified C spelling (e.g. parsing_IfStmt) when it collides with
    the compiler's pre-seeded AST layout; accept either, selecting the one
    that carries the sibling's own fields.
    """
    for name in re.findall(r'typedef struct (\w*IfStmt\w*) \{', c_src):
        m = re.search(r'typedef struct %s \{(.*?)\} %s;' % (re.escape(name), re.escape(name)),
                      c_src, re.S)
        if not m:
            continue
        body = m.group(1)
        if re.search(r'\bif_;', body) or re.search(r'\bthen_body;', body):
            # Prefer the sibling layout (has if_) over the compiler layout.
            if re.search(r'\bif_;', body):
                return body
    # Fallback: bare name if present.
    m = re.search(r'typedef struct IfStmt \{(.*?)\} IfStmt;', c_src, re.S)
    return m.group(1) if m else None


# A user class whose bare name is one of the compiler's OWN hardcoded self-host
# layouts (`Token`, `Scope`, `Parser`, ...; `_gmp_selfhost_ast_layouts`) must
# take over that C name, not merge with the compiler's layout. The hardcoded
# layouts are applied to every file `_is_selfhost_source_file` calls the
# compiler's own source: a REAL `*.py` beside fire_compiler.py (a virtual name
# is refused by design). So the root fixture is written beside fire_compiler.py
# under a unique name and removed afterwards; a sibling it imports lives in a
# scratch directory.
TOKEN_SIBLING = '''class Token:
    def __init__(self):
        self.kind = "IDENTIFIER"
        self.text = "x"
'''
TOKEN_LOCAL_ROOT = '''class Token:
    def __init__(self):
        self.kind = "IDENTIFIER"
        self.text = "x"

def main() -> int:
    t = Token()
    return len(t.kind)
'''
TOKEN_IMPORT_ROOT = '''from tokmod import Token

def main() -> int:
    t = Token()
    return len(t.kind)
'''
# The compiler's hardcoded `Token` layout carries these; a user `Token` must not.
COMPILER_TOKEN_ONLY_FIELDS = ('value', 'line', 'col')


def _struct_body(c_src: str, name: str) -> str | None:
    m = re.search(r'typedef struct %s \{(.*?)\} %s;'
                  % (re.escape(name), re.escape(name)), c_src, re.S)
    return m.group(1) if m else None


def _compile_as_selfhost_root(src: str, mode: str) -> str:
    """Compile `src` as a root-level compiler-source file (see the note above).

    `mode` is 'local' (one unit, no imports), 'inline' (compile_to_gimple with
    do_imports=True, the imports inlined into this unit) or 'linked' (the
    `fire.py build` path: the import is an extern, and its layout is NOT in
    this unit)."""
    fd, path = tempfile.mkstemp(prefix='sibling_selfhost_layout_', suffix='.py',
                                dir=HERE)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(src)
        if mode == 'linked':
            return compile_to_gimple_linked(src, filename=path)
        return compile_to_gimple(src, do_imports=(mode == 'inline'), filename=path)
    finally:
        os.unlink(path)


def _check_user_token_takes_selfhost_layout(failures: list) -> None:
    """(a) a root-level user `Token` defined in the file itself, and (b) one
    defined by a sibling the root imports: each `typedef struct Token` carries
    the user's own fields and none of the compiler-only fields."""
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    cwd, old_path = os.getcwd(), list(sys.path)
    try:
        with open(os.path.join(tmp, 'tokmod.py'), 'w') as f:
            f.write(TOKEN_SIBLING)
        os.chdir(tmp)
        sys.path.insert(0, tmp)
        cases = (
            ('local', TOKEN_LOCAL_ROOT, 'local'),
            ('inline', TOKEN_IMPORT_ROOT, 'inline'),
            ('linked', TOKEN_IMPORT_ROOT, 'linked'),
        )
        for label, root_src, mode in cases:
            try:
                c_src = _compile_as_selfhost_root(root_src, mode)
            except Exception as e:  # a crash here is a failure, not a skip
                failures.append(f'{label}: compile_to_gimple raised {e!r}')
                continue
            body = _struct_body(c_src, 'Token')
            if body is None:
                failures.append(f'{label}: no `typedef struct Token` in the C')
                continue
            for field in ('kind', 'text'):
                if not re.search(r'\b%s;' % field, body):
                    failures.append(f'{label}: Token typedef lacks field {field!r}')
            for field in COMPILER_TOKEN_ONLY_FIELDS:
                if re.search(r'\b%s;' % field, body):
                    failures.append(f'{label}: Token typedef carries the compiler-'
                                    f'only field {field!r}')
    finally:
        os.chdir(cwd)
        sys.path[:] = old_path
        shutil.rmtree(tmp, ignore_errors=True)


def _check_root_sibling_token_takes_its_layout(failures: list) -> None:
    """(c) the sibling itself sits at the compiler root, beside fire_compiler.py.

    The root is on the default MOJO_PATH, so the sibling resolves as a dylib
    provider, and its class layout must still come from the sibling's own
    source. Before the fix the dylib's reflection gave `struct Token { }` (it
    encodes only annotated fields, and a Python class's `self.x = ...` fields
    have none), and the compiler's hardcoded `Token` row (`kind,value,line,col`,
    no `text`) was written over that. The importer then read `t.text` as a
    missing field. Compiled `linked`, the `fire.py build` path."""
    stem = f'selfhost_root_sibling_{os.getpid()}_tok'
    sib_path = os.path.join(HERE, stem + '.py')
    try:
        with open(sib_path, 'w') as f:
            f.write(TOKEN_SIBLING)
        root_src = (f'from {stem} import Token\n\n'
                    'def main() -> int:\n'
                    '    t = Token()\n'
                    '    return len(t.kind)\n')
        try:
            c_src = _compile_as_selfhost_root(root_src, 'linked')
        except Exception as e:
            failures.append(f'root sibling: compile_to_gimple_linked raised {e!r}')
            return
        body = _struct_body(c_src, 'Token')
        if body is None:
            failures.append('root sibling: no `typedef struct Token` in the C')
            return
        for field in ('kind', 'text'):
            if not re.search(r'\b%s;' % field, body):
                failures.append(f'root sibling: Token typedef lacks field {field!r}')
        for field in COMPILER_TOKEN_ONLY_FIELDS:
            if re.search(r'\b%s;' % field, body):
                failures.append(f'root sibling: Token typedef carries the compiler-'
                                f'only field {field!r}')
    finally:
        os.unlink(sib_path)


def main() -> int:
    user_failures: list = []
    _check_user_token_takes_selfhost_layout(user_failures)
    _check_root_sibling_token_takes_its_layout(user_failures)
    if user_failures:
        for msg in user_failures:
            print(f'FAIL  test_sibling_ast_name_collision  selfhost-layout: {msg}')
        return 1
    print('PASS  test_sibling_ast_name_collision  selfhost-layout (user Token)')

    if not os.path.isfile(os.path.join(CG_DIR, 'parsing.py')):
        print(f'SKIP  test_sibling_ast_name_collision: {CG_DIR}/parsing.py absent')
        return 0

    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        for name in SIBLINGS:
            shutil.copy(os.path.join(CG_DIR, name), tmp)
        main_path = os.path.join(tmp, 'main.py')
        with open(main_path, 'w') as f:
            f.write(MAIN_SRC)

        cwd, old_path = os.getcwd(), list(sys.path)
        os.chdir(tmp)
        sys.path.insert(0, tmp)
        try:
            c_src = compile_to_gimple(MAIN_SRC, do_imports=True, filename=main_path)
        finally:
            os.chdir(cwd)
            sys.path[:] = old_path

        body = _ifstmt_typedef(c_src)
        failures = []
        if body is None:
            failures.append('no `typedef struct IfStmt` in the generated C')
        else:
            for field in ('if_', 'body', 'else_'):
                if not re.search(r'\b%s;' % field, body):
                    failures.append(f'IfStmt typedef lacks field {field!r}')
            for field in ('then_body', 'elifs'):
                if re.search(r'\b%s;' % field, body):
                    failures.append(f'IfStmt typedef carries the compiler-layout field {field!r}')

        cfile = os.path.join(tmp, 'main.c')
        with open(cfile, 'w') as f:
            f.write(c_src)
        r = subprocess.run([find_gcc(), '-fgimple', '-fsyntax-only',
                            '-I' + os.path.join(HERE, 'runtime'), cfile],
                           capture_output=True, text=True)
        errors = [ln for ln in r.stderr.splitlines() if 'error:' in ln]
        if r.returncode != 0 or errors:
            failures.append(f'gcc -fgimple reports {len(errors)} error(s); first: '
                            f'{errors[:1]}')

        if failures:
            for msg in failures:
                print(f'FAIL  test_sibling_ast_name_collision  {msg}')
            return 1
        print('PASS  test_sibling_ast_name_collision')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
