#!/usr/bin/env python3
"""Regression: a nested sync generator that reads an enclosing BOOL.

`showtb` reaches the moved generator three ways, and each used to print
as `0`/`1` instead of `False`/`True` (exit 0, silently wrong):

  * an unannotated parameter of the enclosing def, every call site of
    which passes a bool (`outer(False)` / `outer(True)`) -- the binder
    is the parameter, so the bool-ness lives at the call sites;
  * a `bool`-annotated parameter of the enclosing def;
  * a local whose one binder is a bool literal (`showtb = False`).

Shapes pinned, each compared against CPython:
  * direct: the generator is called by its enclosing def and prints the
    captured bool after its yields;
  * escape: the generator is returned, so the closure trampoline starts
    the moved generator with the captured bool;
  * mixed direct / mixed escape: the enclosing parameter gets a bool at
    one call site and an int at another (`outer(False)` / `outer(1)`), so
    it is not provably bool and the capture is a dynamic word. The moved
    generator must still print the bool as `False`, not as the word `0`
    (the moved generator printed `restore 0`, the caller unboxing the
    bool before the call, and the C++ companion printing the raw word);
  * yield-only: the captured bool is the generator's only yielded value
    (a generator that also yields an int widens its value slot to int64_t
    -- the deliberate mixed int/bool decision in `_generator_value_kind`
    -- so that shape is not asserted here);
  * ctor: every call site passes a `bool(x)` constructor call -- the
    `_provably_bool_expr` ctor branch, `_NUMERIC_CTORS.get(name) == 'b'`
    -- so the capture is bool and prints False/True. This pins
    fcb0d4866's ratchet fix (which replaced the census-counted
    `in ('bool', 'Bool')` tuple test with that lookup) as semantically
    unchanged; `_check_ctor_table` below pins the `Bool` spelling the
    same way, which a CPython-compared program cannot spell, and pins
    the `_provably_bool_expr` branch directly (see there for why an
    end-to-end case alone no longer isolates it).
Two guards pin the evidence rule from the other side: an unannotated
parameter every call site passes an INT to still prints as an int, an
`int(x)` constructor argument (scores 'i', not 'b') likewise prints as
an int, and a parameter rebound to `5` before the nested def prints
`5` (the single-binder rule keeps the rebind from counting as a bool).
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
FIRE = os.path.join(HERE, 'fire.py')

SRC_DIRECT = (
    'def outer(showtb):\n'
    '    label = "L"\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", label, showtb)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(False)\n'
    'outer(True)\n'
)

SRC_ESCAPE = (
    'def outer(showtb):\n'
    '    label = "L"\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", label, showtb)\n'
    '    return gen()\n'
    '\n'
    '\n'
    'def main():\n'
    '    for v in outer(False):\n'
    '        print(v)\n'
    '    for v in outer(True):\n'
    '        print(v)\n'
    '\n'
    '\n'
    'main()\n'
)

SRC_LOCAL = (
    'def outer_f():\n'
    '    showtb = False\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", showtb)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'def outer_t():\n'
    '    showtb = True\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", showtb)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer_f()\n'
    'outer_t()\n'
)

SRC_ANNOTATED = (
    'def outer(showtb: bool):\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", showtb)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(False)\n'
    'outer(True)\n'
)

SRC_MIXED_DIRECT = (
    'def outer(showtb):\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", showtb)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(False)\n'
    'outer(1)\n'
)

SRC_MIXED_ESCAPE = (
    'def outer(showtb):\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", showtb)\n'
    '    return gen()\n'
    '\n'
    '\n'
    'def main():\n'
    '    for v in outer(False):\n'
    '        print(v)\n'
    '    for v in outer(1):\n'
    '        print(v)\n'
    '\n'
    '\n'
    'main()\n'
)

SRC_INT_GUARD = (
    'def outer(n):\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", n)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(0)\n'
    'outer(2)\n'
)

SRC_REBIND_GUARD = (
    'def outer(b):\n'
    '    b = 5\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", b)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(True)\n'
)

SRC_CTOR_BOOL = (
    'def outer(showtb):\n'
    '    label = "L"\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", label, showtb)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(bool(0))\n'
    'outer(bool(2))\n'
)

SRC_CTOR_INT_GUARD = (
    'def outer(n):\n'
    '    label = "L"\n'
    '    def gen():\n'
    '        yield 0\n'
    '        print("restore", label, n)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(int(0))\n'
    'outer(int(2))\n'
)

SRC_YIELD_ONLY = (
    'def outer(showtb):\n'
    '    def gen():\n'
    '        yield showtb\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(False)\n'
    'outer(True)\n'
)

CASES = {'direct': SRC_DIRECT, 'escape': SRC_ESCAPE, 'local': SRC_LOCAL,
         'annotated': SRC_ANNOTATED, 'int_guard': SRC_INT_GUARD,
         'rebind_guard': SRC_REBIND_GUARD, 'yield_only': SRC_YIELD_ONLY,
         'mixed_direct': SRC_MIXED_DIRECT, 'mixed_escape': SRC_MIXED_ESCAPE,
         'ctor_bool': SRC_CTOR_BOOL, 'ctor_int_guard': SRC_CTOR_INT_GUARD}


def _check_ctor_table() -> str | None:
    """The `Bool` spelling, which no CPython-compared program above can
    spell: fcb0d4866 replaced `name in ('bool', 'Bool')` with
    `_NUMERIC_CTORS.get(name) == 'b'`, so both spellings must still
    score 'b' (and `int` must not).

    Also pin `_provably_bool_expr`'s ctor branch itself, on a fabricated
    `name(...)` call. The end-to-end `ctor_bool` case no longer isolates
    that branch on current master: with the branch's `'b'` broken to
    `'z'` (measured, reverted), the capture falls back to a dynamic word
    and the mixed-case printing still renders `False`/`True`, while a
    direct call answers False for `bool(...)`. A CPython-compared
    program also cannot spell `Bool(...)`, so the fabricated call is
    the only pin for that spelling's branch."""
    import fire_compiler as N
    from mojo.middle.coro import _NUMERIC_CTORS, _provably_bool_expr
    for name, want_b in (('bool', True), ('Bool', True), ('int', False)):
        if (_NUMERIC_CTORS.get(name) == 'b') != want_b:
            return (f'ctor table: _NUMERIC_CTORS.get({name!r}) == '
                    f'{_NUMERIC_CTORS.get(name)!r}, want_b={want_b}')
        got = _provably_bool_expr(N.CallExpr(N.IdentExpr(name), []),
                                  None, {}, {})
        if got != want_b:
            return (f'ctor branch: _provably_bool_expr({name}(...)) == '
                    f'{got}, want {want_b}')
    return None


def run_case(name: str, src_text: str, tmp: str) -> str | None:
    """Return None on success, or a failure message."""
    src = os.path.join(tmp, f'nested_bool_{name}.py')
    out = os.path.join(tmp, f'out_nested_bool_{name}')
    with open(src, 'w', encoding='utf-8') as f:
        f.write(src_text)
    r = subprocess.run(
        [sys.executable, FIRE, 'build', '-o', out, src],
        cwd=HERE, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S,
    )
    if r.returncode != 0:
        return (f'{name}: build refused\n'
                f'stderr: {(r.stderr or "")[-1200:]}')
    want = run_captured([sys.executable, src], 
                          text=True)
    if want.returncode != 0:
        return f'{name}: CPython could not run the reference program'
    run = run_captured([out],  text=True)
    if run.returncode != 0:
        return f'{name}: built binary failed (exit {run.returncode})'
    got = (run.stdout or '').strip().splitlines()
    expect = (want.stdout or '').strip().splitlines()
    if got != expect:
        return f'{name}: wrong output\n  got:  {got}\n  want: {expect}'
    return None


def main() -> int:
    failures = []
    msg = _check_ctor_table()
    if msg:
        failures.append(msg)
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, '.tmp')) as tmp:
        for name, text in CASES.items():
            msg = run_case(name, text, tmp)
            if msg:
                failures.append(msg)
    if failures:
        for m in failures:
            print('FAIL:', m)
        return 1
    print('PASS: nested generator reads an enclosing bool (direct, escape, '
          'local, annotated, mixed bool/int call sites, yield-only, '
          'bool-ctor; int, int-ctor and rebind guards; Bool/bool ctor branch)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
