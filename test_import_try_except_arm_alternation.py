#!/usr/bin/env python3
"""Regression test: a `try`/`except` import alternation binds ONE name.

    try:
        from warn_fast import warn
    except ImportError:
        from warn_slow import warn

The two arms are mutually exclusive at run time, so the two different sibling
modules that each define a free function `warn` must not be reported as
`import of 'warn' is ambiguous`. The name binds to the try arm: its import
resolves statically, so it cannot fail, and the handler's re-import is dead
code. Before the fix the handler's binding was written last and pinned the
post-construct call to `warn_slow_warn` (the try arm's module never won).

A genuine conflict must still be diagnosed: two UNCONDITIONAL imports of
different modules under one name in one function scope.

Fixtures are written to a fresh temp directory, so the sibling modules are
resolved next to the compiled source exactly as a real program would see them.

Umbrella: bugs/xhard/CODEGEN_python_stdlib_closure_compilation.md (the
`warn` try/except alternation measured in its 158-refusal log).
"""

import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple

_FAST = 'def warn() -> Int:\n    return 1\n'
_SLOW = 'def warn() -> Int:\n    return 2\n'


def _fixture_dir():
    d = tempfile.mkdtemp(prefix='arm_alt_')
    with open(os.path.join(d, 'warn_fast.mojo'), 'w') as f:
        f.write(_FAST)
    with open(os.path.join(d, 'warn_slow.mojo'), 'w') as f:
        f.write(_SLOW)
    return d


def _compile(src, d):
    return compile_to_gimple(src, do_imports=True,
                             filename=os.path.join(d, 'main.mojo'))


def test_try_except_alternation_is_not_ambiguous():
    d = _fixture_dir()
    try:
        code = _compile('def f() raises -> Int:\n'
                        '    try:\n'
                        '        from warn_fast import warn\n'
                        '    except:\n'
                        '        from warn_slow import warn\n'
                        '    return warn()\n', d)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert 'is ambiguous' not in code, code
    # The post-construct call binds to the try arm, never the handler's
    # dead re-import.
    _calls = set(re.findall(r'= (warn_\w+) \(\);', code))
    assert _calls == {'warn_fast_warn'}, _calls


def test_unconditional_conflict_is_still_ambiguous():
    d = _fixture_dir()
    try:
        try:
            _compile('def f() raises -> Int:\n'
                     '    from warn_fast import warn\n'
                     '    from warn_slow import warn\n'
                     '    return warn()\n', d)
        except RuntimeError as e:
            assert "error: import of 'warn' is ambiguous" in str(e), e
            return
        raise AssertionError('unconditional conflicting imports compiled '
                             'without error')
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    for name, fn in sorted(list(globals().items())):
        if name.startswith('test_') and callable(fn):
            fn()
            print('ok', name)
    print('all tests passed')
