"""Regression pin: a `self.<minted> = v` store inside a C++-backend
generator/async method must not crash codegen, and its presence-set
suffix must reach the emitted C++.

A minted field (assigned outside `__init__`, so presence-tracked in
`StructDef.presence_fields`) stored from `_cps_assign_stmt`'s
self-field arm built

    return [_cpp_assign_line(...) + (f" {_pset}" if _pset else '')]

`_cpp_assign_line` returns an IR `Instr`, not text, so the `+` raised
a bare `TypeError: unsupported operand type(s) for +: 'Instr' and
'str'` — not `_UnsupportedGeneratorShape`, so it escaped the
cpp-unit refusal catch and killed the whole module compile. This is
the first crash `asyncio/base_events.py` standalone hits on
`7495aba32`. The aug-assign twin already used the correct form (set
the suffix on the instruction's `note`); the plain-assign arm now
mirrors it. (Round 2 fixed this same arm in `d8a831532`; the IR
stage-7 conversion of the old f-string line reintroduced it.)

Measured red pre-fix: both shapes below crash at
`cpp_core.py:11263` under `coro.pinned('cpp')` with that `TypeError`.
Post-fix: the cpp text carries `self->y = 42;` followed by the
presence-set statement, and the generator shape builds+runs to
CPython's answers (`hasattr` False before the store, True after).
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GEN_SRC = """\
class C:
    def __init__(self):
        self.x = 0
    def gen(self):
        self.y = 42
        yield self.y

def main():
    c = C()
    print(hasattr(c, 'y'))
    for v in c.gen():
        print(v)
    print(hasattr(c, 'y'))
main()
"""

ASYNC_SRC = """\
class C:
    def __init__(self):
        self.x = 0
    async def m(self):
        self.y = 42
        return self.y

def main():
    print(1)
main()
"""

_PRESENCE_RE = re.compile(r"self->y\s*=\s*42;.*__mojo_present\[0\]\s*\|=")


def _compile_cpp(src):
    import gimple_codegen
    from mojo.middle import coro
    with coro.pinned('cpp'):
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            src, do_imports=False, filename='presence_assign.py')
    return cpp


def test_cpp_generator_minted_field_store_compiles_with_presence_set():
    cpp = _compile_cpp(GEN_SRC)
    assert _PRESENCE_RE.search(cpp), (
        'cpp text lacks the presence-set suffix:\n'
        + '\n'.join(l for l in cpp.splitlines() if '->y' in l or '__mojo_present' in l))


def test_cpp_async_method_minted_field_store_compiles_with_presence_set():
    cpp = _compile_cpp(ASYNC_SRC)
    assert _PRESENCE_RE.search(cpp), (
        'cpp text lacks the presence-set suffix:\n'
        + '\n'.join(l for l in cpp.splitlines() if '->y' in l or '__mojo_present' in l))


def test_cpp_generator_minted_field_store_runs_to_cpython():
    from exec_budget import run_captured
    from mojo.middle import coro
    import test_gimple_generator_runner as runner
    with coro.pinned('cpp'):
        exe = runner._build_generator_program(GEN_SRC)
    out = run_captured([exe], text=False).stdout.decode()
    assert out == 'False\n42\nTrue\n', out


if __name__ == '__main__':
    test_cpp_generator_minted_field_store_compiles_with_presence_set()
    print('PASS gen compile')
    test_cpp_async_method_minted_field_store_compiles_with_presence_set()
    print('PASS async compile')
    test_cpp_generator_minted_field_store_runs_to_cpython()
    print('PASS gen build+run')
