#!/usr/bin/env python3
"""An import guarded by `except ImportError` is not a compile error.

CPython code tests for an optional or platform-only module with
`try: import X` / `except ImportError: X = None`. On a host that does not
carry `X` the compiler used to stop the whole closure with
`error: unable to locate module 'X'`, which is right for an UNGUARDED import
and wrong for a guarded one: the program handles the absence itself.

Policy (the guarded-import part of the CODEGEN python stdlib closure
compilation bug, split out of bugs/xhard/CODEGEN_python_stdlib_closure_compilation.md):

  * an import inside a `try` body whose handler catches a failed import
    (`ImportError`, `ModuleNotFoundError`, `Exception`, `BaseException`, a bare
    `except:`, or a tuple naming one of them) compiles. The name stays
    unresolved;
  * a call through that name raises the loud run-time marker
    `module 'X' is not compiled into this binary`, never a silent value;
  * an unguarded import of a missing module still fails compilation;
  * a `try` whose handler does NOT catch an import failure guards nothing;
  * a function body's import runs at call time, outside the `try`, so it is
    never guarded by that `try`.

The guard decision lives in `comptime.try_guards_import`; the do_imports
closure collector (`module_shared._collect_import_modules_rec`) and the
link-mode scan (`emit_resolve._register_link_imports`) both apply it.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple
from exec_budget import run_captured  # noqa: E402

# A module name no host or stdlib carries, so the missing-module path is taken.
ABSENT = 'nosuchmod_xyz'


def _compile(src, filename='t.mojo'):
    return compile_to_gimple(src, do_imports=True, filename=filename)


def _guarded(handler_line):
    return (f'try:\n    import {ABSENT}\n{handler_line}\n'
            f'    pass\n\ndef main():\n    pass\n')


def _expect_missing(src, name=ABSENT):
    try:
        _compile(src)
    except RuntimeError as e:
        assert f"unable to locate module '{name}'" in str(e), e
        return
    raise AssertionError(f'missing module {name!r} compiled without error')


def test_guarded_import_compiles():
    """Acceptance 1: the guarded import compiles, with no diagnostic."""
    _compile(_guarded('except ImportError:'))


def test_guarded_import_with_assignment_compiles():
    """The guard's own `X = None` fallback (the stdlib idiom) compiles too."""
    _compile(f'try:\n    import {ABSENT}\nexcept ImportError:\n'
             f'    {ABSENT} = None\n\ndef main():\n    pass\n')


def test_other_catching_handlers_compile():
    """Every handler that catches a failed import guards the import."""
    for handler in ('except Exception:',
                    'except ModuleNotFoundError:',
                    'except BaseException:',
                    'except (ValueError, ImportError):',
                    'except:'):
        _compile(_guarded(handler))


def test_unguarded_import_still_fails():
    """Acceptance 2: the same import with no enclosing guard still fails."""
    _expect_missing(f'import {ABSENT}\n\ndef main():\n    pass\n')


def test_handler_not_catching_import_error_still_fails():
    """A `try` whose handler is for something else guards nothing."""
    _expect_missing(_guarded('except ValueError:'))
    _expect_missing(_guarded('except (KeyError, TypeError):'))


def test_guarded_and_unguarded_import_still_fails():
    """A module imported under a guard AND unguarded elsewhere is an unguarded
    import, so the diagnostic (naming the unguarded site) must still fire."""
    _expect_missing(f'try:\n    import {ABSENT}\nexcept ImportError:\n    pass\n\n'
                    f'import {ABSENT}\n\ndef main():\n    pass\n')


def test_function_body_import_in_try_still_fails():
    """A function-body import runs when the function is called, outside the
    enclosing `try`, so the `try` does not guard it."""
    _expect_missing(f'try:\n    def f():\n        import {ABSENT}\n'
                    f'except ImportError:\n    pass\n\ndef main():\n    pass\n')


def test_guarded_from_import_compiles():
    """The `from X import Y` spelling is guarded the same way."""
    _compile(f'try:\n    from {ABSENT} import thing\nexcept ImportError:\n'
             f'    pass\n\ndef main():\n    pass\n')


def test_guarded_call_raises_loud_marker():
    """Acceptance 3: a name bound only by the absent guarded import, when
    called, raises the loud marker in the compiled binary. It must not print a
    silent value. Built and run through the runner's production harness."""
    import test_gimple_runner as _runner

    exe = _runner.compile_mojo_to_gimple_exe(
        f'try:\n    import {ABSENT}\nexcept ImportError:\n    pass\n\n'
        f'def main():\n'
        f'    try:\n'
        f'        print({ABSENT}.f())\n'
        f'        print("silent")\n'
        f'    except NotImplementedError as e:\n'
        f'        print("loud", e)\n'
        f'main()\n')
    try:
        r = run_captured([exe],  text=False)
    finally:
        try:
            os.remove(exe)
        except OSError:
            pass
    out = r.stdout.decode('utf-8', errors='replace')
    assert out.startswith('loud '), (out, r.stderr[-300:])
    assert f"module '{ABSENT}' is not compiled into this binary" in out, out
    assert 'silent' not in out, out


if __name__ == '__main__':
    for name, fn in sorted(list(globals().items())):
        if name.startswith('test_') and callable(fn):
            fn()
            print('ok', name)
    print('all tests passed')
