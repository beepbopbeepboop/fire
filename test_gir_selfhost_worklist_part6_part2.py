"""GIR self-host worklist part 6, part 2: the f-string loop re-tags its conversion and spec slots.

Fallback for part 1. If the self-hosted probe still reads DIFFERENT after the `gen` annotation
lands, the `(kind, text, _spec, _conv)` tuple slots are still boxed words and `_conv == 'a'`
never matches. The established idiom in the same function is `_as_str(_pv2)` (the plain-literal
loop). This guard requires the same re-tag at the top of the f-string loop body:
`_spec = _as_str(_spec)` and `_conv = _as_str(_conv)`. It also requires each re-tag to
precede any read of that slot in the loop body: a re-tag moved below the first
`_spec`/`_conv` read would leave the boxed word compared against `'a'`/`'r'`, exactly the
bug, even though a top-level `_as_str` assignment is still present somewhere in the body.

Structural guard, no compile: parses `mojo/backend_gimple/emit_exprs.py`. Fails before the
re-tag lands. Runs in milliseconds.

Run: `python3 test_gir_selfhost_worklist_part6_part2.py` (exit 0 = PASS).
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_exprs.py')


def _target_names(node: ast.For) -> list[str]:
    if isinstance(node.target, ast.Tuple):
        return [e.id for e in node.target.elts if isinstance(e, ast.Name)]
    return []


def _retag_positions(body: list[ast.stmt]) -> dict[str, int]:
    """Map name -> statement index for top-level `X = _as_str(X)` assignments."""
    out: dict[str, int] = {}
    for idx, st in enumerate(body):
        if (isinstance(st, ast.Assign) and len(st.targets) == 1
                and isinstance(st.targets[0], ast.Name)
                and isinstance(st.value, ast.Call)
                and isinstance(st.value.func, ast.Name)
                and st.value.func.id == '_as_str'
                and len(st.value.args) == 1
                and isinstance(st.value.args[0], ast.Name)
                and st.value.args[0].id == st.targets[0].id):
            out[st.targets[0].id] = idx
    return out


def _retags(body: list[ast.stmt]) -> set[str]:
    """Names X for which the body has a top-level `X = _as_str(X)`."""
    return set(_retag_positions(body))


def main() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_lower_StringLiteral'), None)
    if fn is None:
        print('FAIL: _lower_StringLiteral not found in emit_exprs.py')
        return 1
    loop = next((n for n in ast.walk(fn)
                 if isinstance(n, ast.For)
                 and _target_names(n) == ['kind', 'text', '_spec', '_conv']), None)
    if loop is None:
        print('FAIL: f-string loop `for kind, text, _spec, _conv in parts` not found')
        return 1
    missing = {'_spec', '_conv'} - _retags(loop.body)
    if missing:
        print('FAIL: f-string loop does not re-tag ' + ', '.join(sorted(missing))
              + ' with _as_str at the top of its body')
        return 1
    positions = _retag_positions(loop.body)
    for name in ('_spec', '_conv'):
        for st in loop.body[:positions[name]]:
            if any(isinstance(n, ast.Name) and n.id == name
                   and isinstance(n.ctx, ast.Load) for n in ast.walk(st)):
                print('FAIL: f-string loop reads ' + name + ' before re-tagging it '
                      'with _as_str; the boxed slot would still be compared as a word')
                return 1
    print('PASS: f-string loop re-tags _spec and _conv with _as_str')
    return 0


if __name__ == '__main__':
    sys.exit(main())
