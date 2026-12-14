#!/usr/bin/env python3
"""Regression test for the missing-module compile-time diagnostic.

Modular rejects an import that names no resolvable module at compile time
(`error: unable to locate module 'X'`).  Our compiler used to accept it
silently, because `_compile_imported_module` returned `(None, [])` for every
unresolved name and the caller just skipped it.  A module that is a real
Python module is still fine (the runtime provides it via importlib); a module
that is neither on the search path nor importable as Python is a genuine
missing module and must fail compilation.

Umbrella: the diagnostics missing-validation work (fixed 2026-12-13;
category A, imports).
"""

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402


def _compile(src, filename='t.mojo'):
    return compile_to_gimple(src, do_imports=True, filename=filename)


def test_missing_module_import_fails():
    try:
        _compile('import does_not_exist\n\nfn main():\n    pass\n')
    except RuntimeError as e:
        assert 'unable to locate module' in str(e), e
        assert 'does_not_exist' in str(e), e
        return
    raise AssertionError('missing module import compiled without error')


def test_missing_module_from_import_fails():
    try:
        _compile('from no_such_pkg import thing\n\nfn main():\n    pass\n')
    except RuntimeError as e:
        assert 'unable to locate module' in str(e), e
        assert 'no_such_pkg' in str(e), e
        return
    raise AssertionError('missing from-import module compiled without error')


def test_missing_dotted_component_names_leaf():
    """`import a.b.c` reports the FIRST missing component, like modular:
    with `a` present, the missing leaf `c` is named."""
    _d = os.path.join(HERE, 'test_fixtures', 'imports')
    try:
        _compile('import imported_module.does_not_exist\n\nfn main():\n    pass\n',
                 filename=os.path.join(_d, 'main.mojo'))
    except RuntimeError as e:
        assert "unable to locate module 'does_not_exist'" in str(e), e
        return
    raise AssertionError('missing dotted module compiled without error')


def test_missing_root_component_names_root():
    """A wrong-case/unresolved ROOT is named, not the leaf
    (modular's mojo_import_case_sensitive_error.mojo:
    `from TEST_BINARY_PACKAGE.inner1.myfile import x` -> 'TEST_BINARY_PACKAGE')."""
    try:
        _compile('from TEST_BINARY_PACKAGE.inner1.myfile import print10\n\nfn main():\n    pass\n')
    except RuntimeError as e:
        assert "unable to locate module 'TEST_BINARY_PACKAGE'" in str(e), e
        return
    raise AssertionError('wrong-case root module compiled without error')


def test_python_module_import_passes():
    # A real Python module is provided by the runtime; not an error.
    _compile('import os\n\nfn main():\n    pass\n')


def test_user_sibling_module_import_passes():
    # A sibling .mojo module resolves on the search path.
    _compile('import mymod\n\nfn main():\n    pass\n',
             filename=os.path.join(HERE, 'test_fixtures', 'imports', 'main.mojo'))


def test_from_import_symbol_is_not_a_missing_module():
    """`from X import Y` where Y is a symbol in X (not a submodule) must not
    be reported as a missing module."""
    _compile('from test_helper import double, add\n\nfn main():\n    pass\n')


def test_future_import_passes():
    _compile('from __future__ import annotations\n\nfn main():\n    pass\n')


def test_platform_only_module_is_not_a_typo():
    """A module only ANOTHER platform's CPython build provides is not a typo.

    `nt`/`_winapi`/`winreg` are real modules of CPython's Windows build and
    `posix`/`pwd`/`fcntl` of its POSIX build, so a platform-neutral CPython
    `Lib/` checkout legitimately names both (`os.py` does `import nt` in its
    `elif 'nt' in _names:` arm; `multiprocessing/popen_spawn_win32.py` does
    `import _winapi` with no guard at all). The resolution authority owns that
    answer (`imports.is_platform_only`); the missing-module raise sites consult
    it after their own resolution fails, so "this host's build does not carry
    it" stays a run-time ImportError instead of a compile-time refusal. The
    compiler-side wiring is the next step in
    bugs/focus/COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union.md
    (2026-12-02 entry); this pins the table itself so it cannot drift into
    "every name this compiler cannot resolve", which would silence real typos.
    """
    import imports

    for name in ('nt', '_winapi', '_overlapped', '_wmi', 'msvcrt', 'winreg',
                 'winsound',
                 'posix', 'pwd', 'grp', 'fcntl', 'termios', 'resource',
                 'syslog', '_posixsubprocess', '_posixshmem',
                 '_scproxy'):
        assert imports.is_platform_only(name), name

    # Real modules (host-provided or ordinary source) and plain typos alike
    # must stay out of the table: the first group is imported for real, the
    # second must keep its diagnostic.
    for name in ('os', 'sys', 'random', 'json', 'hashlib', '_sha2', '_json',
                 '_csv', '_pickle', 'does_not_exist', 'no_such_pkg'):
        assert not imports.is_platform_only(name), name


def test_dunder_main_is_runtime_provided():
    """`import __main__` is not a missing module.

    `importlib.util.find_spec('__main__')` RAISES `ValueError:
    __main__.__spec__ is None` for a script/`-c` main, and the resolution
    probe's `except` read that as "missing" — measured on `pdb.py:2558`
    (`import __main__; __main__.__dict__...`), a real module every CPython
    process has. The compiled runtime's ability to answer `__main__.attr` is a
    separate, unmodelled question; the import itself must not be refused.
    """
    _compile('import __main__\n\nfn main():\n    pass\n')
    _compile('from __main__ import anything\n\nfn main():\n    pass\n')
    # A typo keeps its diagnostic (the escape hatch is the NAME, not the shape).
    try:
        _compile('import mian\n\nfn main():\n    pass\n')
    except RuntimeError as e:
        assert "unable to locate module 'mian'" in str(e), e
        return
    raise AssertionError('a typo compiled after the __main__ exemption')


def test_dead_platform_import_arm_is_not_collected():
    """`do_imports` must not collect an import from a statically DEAD arm.

    Link mode (`fire.py build`) stopped diagnosing these when its scan became
    fold-aware; the `do_imports` closure collector
    (`module_shared._collect_import_modules_rec`) still walked every arm, so
    `compile_to_gimple(do_imports=True)` refused the same file through
    `_compile_imported_module`. Both now use one arm-liveness rule
    (`comptime.live_branch_bodies`), pinned here at the collector's own raise
    site. `sys.platform` folds to the host's value, so the win32 arm cannot
    run on this build.
    """
    _compile("""import sys

if sys.platform == 'win32':
    import totally_fake_module_zz

fn main():
    pass
""")


def test_live_import_arm_still_refused():
    """The control for the case above: the SAME import in the arm this host
    takes is a real import site and keeps its diagnostic."""
    try:
        _compile("""import sys

if sys.platform != 'win32':
    import totally_fake_module_zz

fn main():
    pass
""")
    except RuntimeError as e:
        assert "unable to locate module 'totally_fake_module_zz'" in str(e), e
        return
    raise AssertionError('a live import arm was not collected')


def test_unfoldable_import_arm_still_refused():
    """Only a statically FALSE arm is skipped — never an arm this compiler
    cannot decide. `len(sys.argv)` is a run-time quantity, so its arm must be
    scanned exactly as before."""
    try:
        _compile("""import sys

if len(sys.argv) > 99:
    import totally_fake_module_zz

fn main():
    pass
""")
    except RuntimeError as e:
        assert "unable to locate module 'totally_fake_module_zz'" in str(e), e
        return
    raise AssertionError('an unfoldable import arm was skipped')


def test_os_head_folds_builtin_module_names():
    """os.py's head, verbatim in shape: the dead `elif 'nt' in _names:` arm is
    not an import site AND the assignment no longer reads the attribute at run
    time.

    Two separate defects, both pinned here:
      * `sys.builtin_module_names` had no fold, so `'posix' in _names` was
        CONST_UNKNOWN and the `elif` arm was emitted (`import nt` had no
        provider — the `AttributeError: builtin_module_names` measured in
        bugs/hard/COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_
        something_not_a_structure_or_union.md);
      * even folded, `_names = sys.builtin_module_names` lowered to a
        `_mojo_dispatch_getattr` on a bare module marker, which is obj=NULL and
        raised at run time before any branch. The module-level prefold rewrites
        the RHS to the value it stands for, so the emitted C contains no
        `builtin_module_names` READ at all — the string may still appear in the
        source-line comments, never as a getattr operand.
    """
    c = _compile("""import sys

_names = sys.builtin_module_names

if 'posix' in _names:
    _x = 1
elif 'nt' in _names:
    import totally_fake_module_zz
    _x = 2
else:
    _x = 3

fn main():
    pass
""")
    assert '"builtin_module_names"' not in c, (
        'the folded assignment still emits a runtime attribute read')
    assert 'totally_fake_module_zz' not in c


def test_builtin_module_names_value_read_is_a_tuple_literal():
    """A bare VALUE read (`len(sys.builtin_module_names)`, not an assignment)
    must be the host's tuple too, not a dead `sys` marker read.

    The module-level prefold covers `_names = sys.builtin_module_names`; a
    direct expression is `_lower_MemberExpr`'s business and had no arm, so it
    lowered to `_mojo_dispatch_getattr(<bare sys marker>, "builtin_module_names")`
    — obj=NULL there, a fatal run-time `AttributeError`. The arm builds the
    same tuple literal the prefold uses, so the attribute name cannot appear in
    the emitted C at all, and the value is a real tuple (`mojo_mark_as_tuple`)
    that `len`/membership/iteration read as CPython's does.
    """
    c = _compile("""import sys

print(len(sys.builtin_module_names) > 0)

fn main():
    pass
""")
    assert '"builtin_module_names"' not in c, (
        'a value read of sys.builtin_module_names still emits a getattr')
    assert 'mojo_mark_as_tuple' in c, (
        'the value was not materialized as a tuple')


def _sibling_fixture(names):
    """A fresh directory holding one sibling module per name, each `f()`
    returning a distinct value, so a call resolves to a real symbol."""
    d = tempfile.mkdtemp(prefix='except_arm_')
    for i, name in enumerate(names):
        with open(os.path.join(d, name + '.mojo'), 'w') as f:
            f.write(f'def f() -> Int:\n    return {7 + i}\n')
    return d


def test_except_arm_import_is_collected():
    """`localmod` is imported only in an `except` arm: it is a closure member,
    so its body is compiled into this translation unit. Before, the handler
    was never walked and the call read the extern `localmod_f` that nothing
    defines (a link failure) behind a `0` module marker."""
    d = _sibling_fixture(['localmod'])
    try:
        code = compile_to_gimple(
            'try:\n    import nosuchmod_xyz\nexcept ImportError:\n'
            '    import localmod\n\n'
            'def main() raises:\n    print(localmod.f())\n\nmain()\n',
            do_imports=True, filename=os.path.join(d, 'main.mojo'))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert 'Imported module: localmod' in code, code


def test_else_and_finally_arm_imports_are_collected():
    """`else` and `finally` arms run outside the try's guard, so an import
    there is collected exactly like one in the body."""
    d = _sibling_fixture(['elsemod', 'finmod'])
    try:
        code = compile_to_gimple(
            'try:\n    pass\nexcept ImportError:\n    pass\n'
            'else:\n    import elsemod\n'
            'finally:\n    import finmod\n\n'
            'def main() raises:\n    print(elsemod.f() + finmod.f())\n\n'
            'main()\n',
            do_imports=True, filename=os.path.join(d, 'main.mojo'))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert 'Imported module: elsemod' in code, code
    assert 'Imported module: finmod' in code, code


def test_except_arm_import_of_missing_module_still_fails():
    """The `try`'s own handler does not guard an import in that handler: an
    absent module imported there is an unguarded import and is refused."""
    d = _sibling_fixture([])
    try:
        try:
            compile_to_gimple(
                'try:\n    import localmod_absent_q\nexcept ImportError:\n'
                '    import nosuchmod_xyz\n\ndef main():\n    pass\n',
                do_imports=True, filename=os.path.join(d, 'main.mojo'))
        except RuntimeError as e:
            assert "unable to locate module 'nosuchmod_xyz'" in str(e), e
            return
        raise AssertionError('missing handler-arm import compiled without error')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_except_arm_import_runs():
    """End to end through the production driver (`fire.py build`, link mode):
    the handler-only sibling module links and its call runs."""
    import subprocess
    d = _sibling_fixture(['localmod'])
    try:
        main = os.path.join(d, 'main.mojo')
        with open(main, 'w') as f:
            f.write('try:\n    import nosuchmod_xyz\nexcept ImportError:\n'
                    '    import localmod\n\n'
                    'def main() raises:\n    print(localmod.f())\n\nmain()\n')
        exe = os.path.join(d, 'main.exe')
        b = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'),
                            'build', '-o', exe, main],
                           capture_output=True, timeout=SWEEP_TIMEOUT_S)
        assert b.returncode == 0, b.stderr[-400:]
        r = run_captured([exe],  text=False)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert r.returncode == 0, r.stderr[-300:]
    assert r.stdout.decode().strip() == '7', r.stdout


if __name__ == '__main__':
    for name, fn in sorted(list(globals().items())):
        if name.startswith('test_') and callable(fn):
            fn()
            print('ok', name)
    print('all tests passed')
