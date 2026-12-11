"""`_cpp_short_circuit_bool` (the `.cpp` coroutine IfStmt dead-branch pass)
must read conditions through the int tri-state, never `_eval_const_bool`'s
`bool | None`. Compiled, that spelling collapses UNKNOWN into False, so an
undecidable `if` would silently take its else arm (the same hazard
`_flatten_resolved_conditionals` already moved off; the `.cpp` IfStmt
pass was the last caller of the `bool | None` spelling).

Two checks:
  1. Structural: the leaf of `_cpp_short_circuit_bool` routes through
     `_eval_const_bool_state` and nothing in the module calls the removed
     `bool | None` evaluator.
  2. Behavioural: under MOJO_CORO=cpp, an `if` on an undecidable coroutine
     condition keeps BOTH arms; a host-decided `and` still drops its dead arm.

Run:  python3 test_cpp_short_circuit_tristate.py
"""
import ast
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

CPP_CORE = os.path.join(HERE, 'mojo', 'backend_gimple', 'cpp_core.py')

SRC = r'''import sys

class E:
    X = 1

async def tick_a():
    pass

async def tick_b():
    pass

async def undecided(x):
    if x:
        await tick_a()
    else:
        await tick_b()
    return 0

async def host_dead(x):
    if sys.platform == 'win32' and E.X == 2:
        await tick_a()
    else:
        await tick_b()
    return 0
'''

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        print(f'PASS  {name}')
        _PASS += 1
    else:
        print(f'FAIL  {name}  {detail}')
        _FAIL += 1


def _function_body(tree, name):
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    return None


def test_leaf_reads_tristate_not_bool_or_none():
    with open(CPP_CORE, encoding='utf-8') as f:
        tree = ast.parse(f.read())
    fn = _function_body(tree, '_cpp_short_circuit_bool')
    if fn is None:
        check('_cpp_short_circuit_bool exists', False, 'not defined in cpp_core')
        return
    calls = {n.func.attr for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    check('leaf reads the int tri-state (_eval_const_bool_state)',
          '_eval_const_bool_state' in calls, f'calls={sorted(calls)}')
    check('leaf does not read the bool|None _eval_const_bool',
          '_eval_const_bool' not in calls, f'calls={sorted(calls)}')
    any_bool_call = [n.lineno for n in ast.walk(tree)
                     if isinstance(n, ast.Attribute)
                     and n.attr == '_eval_const_bool']
    check('no bool|None _eval_const_bool read anywhere in cpp_core',
          not any_bool_call, f'lines={any_bool_call}')


def _coro_branch_counts(cpp_code):
    """(co_await lines naming tick_a, naming tick_b) in the emitted C++."""
    a = sum(1 for ln in cpp_code.splitlines()
            if 'co_await' in ln and 'tick_a' in ln)
    b = sum(1 for ln in cpp_code.splitlines()
            if 'co_await' in ln and 'tick_b' in ln)
    return a, b


def test_undecided_if_keeps_both_arms():
    import gimple_codegen
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='short_circuit_tristate.mojo')
    except Exception as e:
        check('undecided coroutine if compiles', False, f'exception: {e}')
        return
    # Isolate each coroutine's own text so the counts are per function.
    cpp = cpp or ''
    check('undecided coroutine if compiles', bool(cpp), 'empty cpp output')
    start = cpp.find('undecided')
    end = cpp.find('host_dead', start + 1)
    body = cpp[start:end if end > start else None] if start >= 0 else ''
    a, b = _coro_branch_counts(body)
    check('undecided `if x:` keeps the then-arm (tick_a)',
          a >= 1, f'tick_a co_awaits={a}')
    check('undecided `if x:` keeps the else-arm (tick_b)',
          b >= 1, f'tick_b co_awaits={b}')


def test_host_decided_and_drops_dead_arm():
    import gimple_codegen
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='short_circuit_tristate.mojo')
    except Exception as e:
        check('host-decided `and` compiles', False, f'exception: {e}')
        return
    cpp = cpp or ''
    start = cpp.find('host_dead')
    body = cpp[start:] if start >= 0 else ''
    a, b = _coro_branch_counts(body)
    check('host-decided `win32 and ...` drops its then-arm (tick_a)',
          a == 0, f'tick_a co_awaits={a}')
    check('host-decided `win32 and ...` keeps the live else-arm (tick_b)',
          b >= 1, f'tick_b co_awaits={b}')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e}')
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
