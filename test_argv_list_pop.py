#!/usr/bin/env python3
"""`sys.argv.pop(i)` must lower to a real list pop, not the str stub.

`sys.argv` lowers to a `MojoList *` (`mojo_get_argv()`), but the member-call
receiver path degraded any member receiver it could not resolve to a field
type into an opaque `int64_t` word. The word arm routes `pop` to the str arm
(there is no list arm for it there), which emitted `_t = 0; /* TODO:
char*.pop */`: the pop removed nothing and answered 0. fire.py's own argv
stripping (`sys.argv.pop(1)` for `build`/`run`, the `--dump-full` filter)
hit exactly this in the self-hosted binary, so `mojo_selfhost run x.mojo`
read `run` as the input file.

Two checks, both codegen-only (no gcc):
  - the generated C for `sys.argv.pop(...)` carries no `TODO: char*` stub;
  - it calls `mojo_list_pop_at` on the argv list, the same as a local alias
    `l = sys.argv; l.pop(1)` does.

Run: python3 test_argv_list_pop.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gimple_codegen as g  # noqa: E402

CASES = {
    'pop_index': 'import sys\nsys.argv.pop(1)\n',
    'pop_last': 'import sys\nsys.argv.pop()\n',
    'pop_expr': 'import sys\nx = sys.argv.pop(1)\n',
}
STUB = 'TODO: char*'
POP = 'mojo_list_pop_at'


def main() -> int:
    failures = []
    for name, src in CASES.items():
        c = g.compile_to_gimple(src, do_imports=False, filename=f'{name}.mojo')
        if STUB in c:
            failures.append(f'{name}: the str stub `{STUB}` is still emitted')
        if POP not in c:
            failures.append(f'{name}: no `{POP}` call (the pop was not lowered)')
    if failures:
        for f in failures:
            print(f'  FAIL {f}')
        return 1
    print(f'OK: {len(CASES)} sys.argv pop shapes lower to {POP}, no str stub')
    return 0


if __name__ == '__main__':
    sys.exit(main())
