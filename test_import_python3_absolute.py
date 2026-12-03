#!/usr/bin/env python3
"""Python-3 absolute-import semantics for a PACKAGED importer.

A bare `import name` written in a module that lives in a package does NOT
search that package's own directory (Python 3 has no implicit relative
imports): `import logging` in `pkg/consumer.py` is the stdlib/installed
`logging`, never the sibling `pkg/logging.py`. Relative imports (`.`, `..`)
are the only spelling that reaches the sibling.

Measured root cause of the c-analyzer startup wall this pins: every module of
`c_common` lives in a package, `c_common/{scriptutil,strutil}.py` do
`import logging`, and `c_common/logging.py` is a sibling — the resolver picked
that file FIRST and compiled it under the BARE module name `logging`, so its
own `import logging` was the re-entrant self-import the cycle guard skips
(module word 0) and the program died at startup with
`AttributeError: getLogger` from `_logging_toplevel` (`#line 9
.../c_common/logging.py`).

Three behaviours are all pinned here:
  * a packaged importer does not search its own directory for a bare name;
  * a FLAT importer still does (the script-directory behaviour this compiler
    has always supported, BUG-2026-014's sibling `parser.mojo`);
  * the entry script's own directory is still searched even when it is a
    package directory (CPython's sys.path[0]);
  * `from . import sibling` still resolves the sibling, and compiles it under
    its qualified name rather than the bare one.
"""
import os
import sys
import tempfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple
from mojo.backend_gimple.emit_resolve import _module_candidate_paths_from


def _gen(entry_dir):
    return SimpleNamespace(_extra_search_paths=[], _entry_dir=entry_dir)


def _check_candidates():
    """Candidate paths for the bare / relative / flat / entry-dir shapes."""
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        pkg = os.path.join(tmp, 'pkg')
        flat = os.path.join(tmp, 'flat')
        os.makedirs(pkg)
        os.makedirs(flat)
        for d in (pkg,):
            with open(os.path.join(d, '__init__.py'), 'w') as f:
                f.write('')
        sib = os.path.join(pkg, 'logging.py')
        with open(sib, 'w') as f:
            f.write("MARK = 'sibling'\n")
        consumer = os.path.join(pkg, 'consumer.py')
        with open(consumer, 'w') as f:
            f.write('')
        helper = os.path.join(flat, 'helper.py')
        with open(helper, 'w') as f:
            f.write('')
        flat_consumer = os.path.join(flat, 'consumer.py')
        with open(flat_consumer, 'w') as f:
            f.write('')
        entry = os.path.join(tmp, 'main.py')
        with open(entry, 'w') as f:
            f.write('')
        entry_dir = tmp

        # 1. Bare name from a PACKAGED importer: its own directory is not
        #    searched (the entry dir is searched, but it is not pkg/).
        cands = _module_candidate_paths_from(_gen(entry_dir), 'logging', consumer)
        existing = [os.path.realpath(c) for c in cands if os.path.exists(c)]
        if os.path.realpath(sib) in existing:
            problems.append('a bare `import logging` from pkg/consumer.py still '
                            f'resolves to the sibling {sib!r}: {existing[:4]}')

        # 2. The ENTRY script's own directory IS sys.path[0], even when that
        #    directory is a package: the same packaged importer, with its dir
        #    as the entry dir, may search it.
        cands = _module_candidate_paths_from(_gen(pkg), 'logging', consumer)
        existing = [os.path.realpath(c) for c in cands if os.path.exists(c)]
        if os.path.realpath(sib) not in existing:
            problems.append('the entry directory (a package dir here) stopped '
                            f'being searched for a bare import: {existing[:4]}')

        # 3. A FLAT importer still searches its own directory (no
        #    __init__.py): that is the script-directory behaviour, and the
        #    only spelling BUG-2026-014's user projects have.
        cands = _module_candidate_paths_from(_gen(entry_dir), 'helper', flat_consumer)
        existing = [os.path.realpath(c) for c in cands if os.path.exists(c)]
        if os.path.realpath(helper) not in existing:
            problems.append('a flat importer lost its own directory: '
                            f'{existing[:4]}')

        # 4. A RELATIVE import still resolves the sibling, from the packaged
        #    importer's own directory.
        cands = _module_candidate_paths_from(_gen(entry_dir), '.logging', consumer)
        existing = [os.path.realpath(c) for c in cands if os.path.exists(c)]
        if os.path.realpath(sib) not in existing:
            problems.append('`from . import logging` no longer resolves the '
                            f'sibling: {existing[:4]}')
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return problems


def _check_compile():
    """End to end: the sibling compiles under its QUALIFIED name only."""
    problems = []
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        pkg = os.path.join(tmp, 'pkg')
        os.makedirs(pkg)
        with open(os.path.join(pkg, '__init__.py'), 'w') as f:
            f.write('')
        with open(os.path.join(pkg, 'logging.py'), 'w') as f:
            f.write("MARK = 'sibling'\n")
        with open(os.path.join(pkg, 'consumer.py'), 'w') as f:
            f.write("from . import logging as sibling\n"
                    "import logging\n"
                    "SIB = sibling.MARK\n")
        with open(os.path.join(tmp, 'main.py'), 'w') as f:
            f.write("import pkg.consumer\n"
                    "print(pkg.consumer.SIB)\n")
        src = open(os.path.join(tmp, 'main.py')).read()
        try:
            code = compile_to_gimple(src, do_imports=True,
                                     filename=os.path.join(tmp, 'main.py'))
        except Exception as e:
            problems.append(f'the two-import shape failed to compile: '
                            f'{type(e).__name__}: {e}')
            return problems
        if '\nvoid _logging_toplevel (void)' in code:
            problems.append('the sibling was compiled under the BARE module '
                            'name `logging` (the self-import that leaves the '
                            'module word 0)')
        if '"sibling"' not in code:
            problems.append('`from . import logging` did not compile the '
                            'sibling at all')
        if not ('__logging_toplevel' in code or 'pkg_logging' in code):
            problems.append('the sibling compiled without a package-qualified '
                            'toplevel symbol')
        # The SAME shape through link mode: a relative import must still
        # resolve for a module that lives in a package, and the missing-module
        # diagnostic must not fire for it (it is not an absolute `logging`).
        try:
            from gimple_codegen import compile_linked
            lcode = compile_linked(src, filename=os.path.join(tmp, 'main.py'))[0]
        except Exception as e:
            problems.append(f'link mode refused the relative import: '
                            f'{type(e).__name__}: {e}')
            return problems
        if '\nvoid _logging_toplevel (void)' in lcode:
            problems.append('link mode compiled the sibling under the bare '
                            'module name `logging`')
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return problems


def main():
    problems = _check_candidates() + _check_compile()
    if problems:
        for p in problems:
            print(f'FAIL  {p}')
        return 1
    print('PASS  python3_absolute_imports: packaged importer skips its own '
          'directory; flat, entry-dir and relative imports still resolve')
    return 0


if __name__ == '__main__':
    sys.exit(main())
