#!/usr/bin/env python3
"""A relative-import sibling's free function keeps ONE signature in link mode.

Reproduces the c-analyzer's `parser__regexes__ind_0f1876` wall: a package
module defines a function whose first parameter the DEFINER freezes to
`char *` (it calls it with a string literal itself), and a sibling in the same
package imports it with a RELATIVE spelling and calls it with a string-typed
module global. Two spellings of the same file (`.sub._regexes` from a module of
the parent package, `._regexes` from the sibling) used to compile it under two
module names, and the importer's extern was typed from the text scan
(`int64_t` first parameter) while the definition emitted `char *`:

    error: conflicting types for 'sub__regexes__first_0f1876'
      have 'char *(int64_t, int64_t, char *)'
    error: passing argument 1 ... makes integer from pointer

The fix has two halves, both pinned here:
  * the definition publishes its committed signature under the file's
    basename qualifier as well (`_module_relative_alias_qualifier`), which is
    the spelling a relative import derives, so `_imported_def_pts` hits it and
    the extern is typed from the DEFINITION rather than the scan;
  * every spelling of an imported module is mapped to ONE canonical compiled
    name before any module compiles (`_gmp_pre_register_inline_module_names`),
    so the global-accessor symbol an importer emits is the one the definer
    emits (`_sub__regexes__mojo_global_get_X`, not `_regexes__...`).

The check is a full link-mode build (`fire.py build`) of the package: the two
diagnostics above are hard gcc errors, so a zero exit with no `conflicting
types`/`passing argument` line IS the regression signal; the binary is then
run to prove the program still starts.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

FILES = {
    'pkg/__init__.py': '',
    'pkg/sub/__init__.py': '',
    # The definer freezes `text` to char * by calling itself with a literal.
    'pkg/sub/_regexes.py': (
        'STRING_LITERAL = "lit"\n'
        '\n'
        'def _first(text, level, edges=" "):\n'
        '    return level\n'
        '\n'
        'CALLED = _first("probe", 2)\n'
    ),
    # The SIBLING relative import: the extern for `_first` must carry the
    # definer's `char *` first parameter, not the scan's int64_t.
    'pkg/sub/_common.py': (
        'from ._regexes import _first, STRING_LITERAL\n'
        '\n'
        'X = _first(STRING_LITERAL, 3, "z")\n'
    ),
    # A module of the PARENT package reaching the same file by its longer
    # relative spelling — the second spelling that used to compile it again
    # and emit a second accessor.
    'pkg/info.py': (
        'from .sub._regexes import STRING_LITERAL as Q\n'
        '\n'
        'Y = Q\n'
    ),
    'main.py': (
        'import pkg.info\n'
        'from pkg.sub._common import X\n'
        'print(X)\n'
    ),
}


def main():
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in FILES.items():
            path = os.path.join(tmp, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                f.write(text)
        exe = os.path.join(tmp, 'out')
        r = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build',
             '-o', exe, os.path.join(tmp, 'main.py')],
            capture_output=True, text=True, cwd=tmp)
        log = (r.stdout or '') + (r.stderr or '')
        problems = []
        if r.returncode != 0:
            problems.append(f'build exited {r.returncode}')
        for marker in ('conflicting types', 'passing argument',
                       'Undefined symbols'):
            if marker in log:
                problems.append(f'{marker!r} still in the build log')
        if os.path.exists(exe):
            run = subprocess.run([exe], capture_output=True, text=True)
            if run.returncode != 0:
                problems.append(f'the binary exited {run.returncode}: '
                                f'{run.stderr[-200:]}')
        else:
            problems.append('no binary was produced')
        if problems:
            for p in problems:
                print(f'FAIL  {p}')
            print(log[-1500:])
            return 1
        print('PASS  import_relative_signature: a relative sibling import '
              'agrees with its definition\'s char * first parameter')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
