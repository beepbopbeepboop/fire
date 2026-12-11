"""GIR self-host worklist part 6, part 1: `_lower_StringLiteral` types its `gen` parameter.

The f-string conversion slot is read through `gen._parse_fstring_parts(val)`. On the self-hosted
path an UNANNOTATED `gen` gives the call no receiver type, so the row-annotation hook
(`gimple_codegen._lower_call` -> `_tuple_slot_types`) cannot fire there. Annotating `gen` gives
the call a receiver type.

Structural guard, no compile: parses `mojo/backend_gimple/emit_exprs.py` and requires the first
parameter of `_lower_StringLiteral` to carry an annotation naming the generator class
(`gimple_codegen.GimpleGen`, the class in `gimple_codegen.py` that defines
`_parse_fstring_parts`). Any annotation at all is not enough: e.g. `gen: int` would pass a
bare presence check but gives `gen._parse_fstring_parts(val)` no usable receiver type on the
self-hosted path. Fails before the change (the parameter is bare `gen`). Runs in milliseconds.

Run: `python3 test_gir_selfhost_worklist_part6_part1.py` (exit 0 = PASS).
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_exprs.py')


def main() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_lower_StringLiteral'), None)
    if fn is None:
        print('FAIL: _lower_StringLiteral not found in emit_exprs.py')
        return 1
    first = fn.args.args[0] if fn.args.args else None
    if first is None or first.arg != 'gen':
        print('FAIL: first parameter of _lower_StringLiteral is not `gen`')
        return 1
    if first.annotation is None:
        print('FAIL: `gen` in _lower_StringLiteral is unannotated; its '
              '_parse_fstring_parts call has no receiver type on the self-hosted path')
        return 1
    annotation = ast.unparse(first.annotation)
    if annotation not in ('gimple_codegen.GimpleGen', 'GimpleGen'):
        print('FAIL: `gen` in _lower_StringLiteral is annotated as ' + annotation +
              ', not the generator class (gimple_codegen.GimpleGen) that defines '
              '_parse_fstring_parts; the call has no usable receiver type on the '
              'self-hosted path')
        return 1
    print('PASS: gen is annotated as ' + annotation)
    return 0


if __name__ == '__main__':
    sys.exit(main())
