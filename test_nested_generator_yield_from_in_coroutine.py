#!/usr/bin/env python3
"""Regression for the c-analyzer's nested-generator capture wall (the bug
doc was deleted with the fix):
inside a generator that stays on the C++20-coroutine path, `yield from` a
NESTED generator that captures an enclosing name must compile and run.

Measured on the 2026-11-12 tree: the nested generator is claimed by
`cpp_async._compile_nested_generator_closures` (registered in
`_nested_generator_api` with its captures threaded as trailing parameters),
but `cpp_core._cpp_yield_from` only recognises callees registered in
`_generator_api`, so the call falls through to the plain-collection path and
refuses with

    a call to unresolved callee 'section(...)' is not supported in a compiled
    generator/coroutine body

(The negative shapes in part 3 below are refused today with the
not-registered-yet wording plus the no-capture sentence; that current
refusal is what part 3 pins.)

This is exactly the `c_analyzer/__main__.py` shape (`fmt_summary` doing
`yield from section('types')` where `section` reads `fmt_summary`'s `items`),
reduced to a minimal program.

Both fixtures deliberately keep the enclosing generator on the coroutine path
(a local initialised from `list(<param>)`, as `__main__.py`'s
`items = list(analysis)` is). The same shapes are accepted when A3 rewrites the
enclosing generator to a stack-switch body, so a fixture that fell into that
path would not exercise this defect.

Run: `python3 test_nested_generator_yield_from_in_coroutine.py`
Cases: `minimal`, `main`/`main-shape`, `negative`, `tagged`.
With no argument, runs `minimal`, `main-shape`, and `tagged` (the positive
cases).
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import driver
from exec_budget import run_captured, wall_run_lines

SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

# Minimal shape: one captured list local, delegated to via `yield from`.
MINIMAL_SRC = '''def fmt(analysis: list):
    items = list(analysis)
    def section():
        for x in items:
            yield x
    yield from section()

for v in fmt([1, 2]):
    print(v)
'''

# The parent file's shape: two `yield from` sites, a captured list local, and
# the delegated generator yields strings computed from its own parameter.
MAIN_SHAPE_SRC = '''def build_section(name: str, groupitems: list):
    def render():
        yield ''
        yield f'{name}:'
        for item in groupitems:
            yield f'{item}'
    return groupitems, render

def fmt_summary(analysis: list):
    items = list(analysis)
    def section(name: str):
        _, render = build_section(name, items)
        yield from render()
    yield from section('types')
    yield from section('functions')

for v in fmt_summary([1, 2]):
    print(v)
'''

# The parent file's shape with its own trailer: plain string `yield`s AFTER the
# delegations (`fmt_summary`'s `yield ''` and `yield f'grand total: {total}'`). The
# delegated slot is a tagged word, so these sites join it as boxed strings.
MAIN_TRAILER_SRC = '''def build_section(name: str, groupitems: list):
    def render():
        yield ''
        yield f'{name}:'
        for item in groupitems:
            yield f'{item}'
    return groupitems, render

def fmt_summary(analysis: list):
    items = list(analysis)
    total = len(items)
    def section(name: str):
        _, render = build_section(name, items)
        yield from render()
    yield from section('types')
    yield from section('functions')
    yield ''
    yield f'grand total: {total}'

for v in fmt_summary([1, 2]):
    print(v)
'''


def _cpython_run(src: str) -> tuple[int, str]:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    p = os.path.join(tmp, 'ref.py')
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, '-I', p])
    return r.returncode, r.stdout


def _compiled_run(src: str) -> tuple[str, int | None, str]:
    """('refused', None, reason) or ('built', exit code, stdout+stderr)."""
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    src_path = os.path.join(tmp, 'prog.py')
    with open(src_path, 'w') as f:
        f.write(src)
    exe = os.path.join(tmp, 'prog.exe')
    try:
        rc = driver.compile_program(src_path, src, output=exe, run=False)
    except Exception as e:          # a compile-time refusal is the current state
        return 'refused', None, str(e)
    if rc is None:
        return 'refused', None, 'driver.compile_program returned None'
    r = run_captured([exe])
    return 'built', r.returncode, r.stdout + r.stderr


def _expect_refused(name: str, src: str, expected_substrings: list[str]):
    status, rcode, out = _compiled_run(src)
    assert status == 'refused', (
        f'{name}: expected compiler refusal, got status={status!r} '
        f'exit={rcode} out={out!r}')
    for sub in expected_substrings:
        assert sub in out, (
            f'{name}: refusal missing expected text {sub!r}.\n'
            f'Got refusal:\n{out}')


def _check(name: str, src: str):
    want_code, want = _cpython_run(src)
    assert want_code == 0, (name, 'CPython fixture failed', want_code)
    status, rcode, out = _compiled_run(src)
    assert status == 'built', f'{name}: compiler refused a supported shape: {out}'
    assert rcode == 0 and out == want, (
        f'{name}: compiled binary exit {rcode}, printed {out!r}; '
        f'CPython printed {want!r}')


def test_yield_from_captured_nested_generator_in_coroutine_generator():
    _check('minimal', MINIMAL_SRC)


def test_yield_from_captured_nested_generator_main_shape():
    _check('main-shape', MAIN_SHAPE_SRC)


def test_yield_from_captured_nested_generator_main_shape_with_trailer():
    _check('main-trailer', MAIN_TRAILER_SRC)


# --- part 3 (tagged): the delegated value slot keeps the nested generator's
# compiled kind. `section` yields an int and a str, so the compiler boxes each
# site into one TAGGED int64_t word (`mojo_box_from_str` for the string). The
# delegating `yield from` loop must read that word as the nested generator
# wrote it -- previously the enclosing generator's own value slot was typed
# `char *` (no nested value type was consulted), so the delegated word was
# either mis-typed at `co_yield` or rendered as a raw pointer by consumers.
# The capture (`items`) keeps the nested generator on the claimed path.
TAGGED_SRC = '''def fmt(analysis: list):
    items = list(analysis)
    def section():
        yield 1
        if items:
            yield 'a'
    yield from section()

for v in fmt([2, 3]):
    print(v)
'''


def test_yield_from_tagged_nested_generator_delegation_matches_cpython():
    _check('tagged', TAGGED_SRC)


# --- part 3 (negative): shapes the capture model must NOT claim stay refused ---
# Each must still produce a refusal -- nothing may compile wrong. The nested
# generator `section` reads the enclosing `items`, so the compiler reports
# both that it is not registered (yet) in the consuming pass -- it is claimed
# for no shape, so it is "not a generator this codegen supports" here -- and
# that the coroutine path has no capture model for it. These assertions pin
# those two sentences of the current refusal.

NEGATIVE_REBOUND_SRC = r'''def fmt(analysis: list):
    items = list(analysis)
    def section():
        for x in items:
            yield x
    items = []
    yield from section()

for v in fmt([1, 2]):
    print(v)
'''

NEGATIVE_NONLOCAL_SRC = r'''def fmt(analysis: list):
    items = list(analysis)
    def section():
        nonlocal items
        items = []
        for x in items:
            yield x
    yield from section()

for v in fmt([1, 2]):
    print(v)
'''

NEGATIVE_KWARG_SRC = r'''def fmt(analysis: list):
    items = list(analysis)
    def section(label='x'):
        for x in items:
            yield label
            yield x
    yield from section(label='y')

for v in fmt([1, 2]):
    print(v)
'''

# Refusal text observed on the current tree for these unclaimed shapes: the
# consumed generator was never registered for this pass (neither defined
# later, where the retry loop would claim it, nor claimed for its shape),
# beside the no-capture sentence below.
_NEGATIVE_NOT_REGISTERED = (
    "'section(...)': the consumed generator is not registered yet in this "
    "pass (it is defined later in the module, or it is not a generator "
    "this codegen supports)")
_NEGATIVE_NO_CAPTURE = (
    "is a nested generator that reads enclosing-scope variable(s) items; "
    "the coroutine path has no capture model for a generator defined inside "
    "another function")


def test_negative_unclaimed_nested_generator_shapes_stay_refused():
    _expect_refused('negative-rebound', NEGATIVE_REBOUND_SRC,
                    [_NEGATIVE_NOT_REGISTERED, _NEGATIVE_NO_CAPTURE])
    _expect_refused('negative-nonlocal', NEGATIVE_NONLOCAL_SRC,
                    [_NEGATIVE_NOT_REGISTERED, _NEGATIVE_NO_CAPTURE])
    _expect_refused('negative-kwarg', NEGATIVE_KWARG_SRC,
                    [_NEGATIVE_NOT_REGISTERED, _NEGATIVE_NO_CAPTURE])


def test_every_run_is_cpu_bounded():
    """Regression pin for GATE_run_wall_budget_still_load_reachable (deleted).

    No child run in this file may carry a wall `timeout=`: every run goes
    through `run_captured` and is bounded by CPU time. The AST walk is shared
    with the other pins (`exec_budget.wall_run_lines`).
    """
    wall = wall_run_lines(__file__)
    assert not wall, f'wall timeout= at line(s) {wall}; route the run through run_captured'


_CASES = {
    'pins': [test_every_run_is_cpu_bounded],
    'minimal': [test_yield_from_captured_nested_generator_in_coroutine_generator],
    'main': [test_yield_from_captured_nested_generator_main_shape],
    'main-shape': [test_yield_from_captured_nested_generator_main_shape],
    'main-trailer': [test_yield_from_captured_nested_generator_main_shape_with_trailer],
    'negative': [test_negative_unclaimed_nested_generator_shapes_stay_refused],
    'tagged': [test_yield_from_tagged_nested_generator_delegation_matches_cpython],
}

# `main-shape` is in the default now: the parent file's own fmt_summary/section shape
# (a captured nested generator that `yield from`s a generator it got by unpacking
# another function's returned tuple) builds and prints what CPython prints.
# `negative` stays in the default so the unclaimed shapes keep their refusals.
_DEFAULT_CASES = ['pins', 'minimal', 'main-shape', 'main-trailer', 'negative', 'tagged']


if __name__ == '__main__':
    args = sys.argv[1:]
    if args:
        selected = []
        for a in args:
            if a not in _CASES:
                print(f'unknown case: {a} (known: {", ".join(sorted(_CASES))})')
                sys.exit(2)
            selected.extend(_CASES[a])
        tests = [(fn.__name__, fn) for fn in selected]
    else:
        tests = [(fn.__name__, fn)
                 for c in _DEFAULT_CASES for fn in _CASES[c]]

    failed = 0
    for fname, fn in tests:
        try:
            fn()
            print(f'PASS  {fname}')
        except Exception as e:
            failed += 1
            print(f'FAIL  {fname}  {e}')
    if failed:
        print(f'FAILED: {failed}')
        sys.exit(1)
    if args == ['negative']:
        print('PASS  test_nested_generator_yield_from_in_coroutine negative')
    else:
        print('PASS  test_nested_generator_yield_from_in_coroutine')
