"""GIR self-host worklist part 7, part 1: the padding loop's LOOKUP name uses the dict key's view.

`_gen_stmt_ExprStmt` builds `kwarg_dict` with `ggc._ggc_as_str(kname)` so a keyword key is stored
by name in the self-hosted binary. Its by-name padding loop then looks the parameter name up
again (`_kwn_here`) to find that key. That lookup must go through the same `ggc._ggc_as_str`:
the imported `_as_str` leaves the result as an erased word there, so `_kwn_here in kwarg_dict`
misses and `my_func(5, b=20)` as a bare statement passes `b`'s default (10).

Two parts, both cheap:
  1. Structural guard: parses `mojo/backend_gimple/emit_stmts.py` and requires every
     `_kwn_here = ...` assignment inside `_gen_stmt_ExprStmt` to be `ggc._ggc_as_str(...)`.
     Fails before the fix (it is `_as_str(...)`).
  2. The reference corpus program `funcs/41_kwargs_statement_fixed_param.py` is registered in
     `tools/pydiff_ok.txt` and matches CPython under `tools/pydiff.py`. The self-hosted verdict
     for funcs/41 needs the built binary: `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`.

Run: `python3 test_gir_selfhost_worklist_part7_part1.py` (exit 0 = PASS).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_stmts.py')
PYDIFF = os.path.join(HERE, 'tools', 'pydiff.py')
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs', '41_kwargs_statement_fixed_param.py')
OK_LIST = os.path.join(HERE, 'tools', 'pydiff_ok.txt')


def check_lookup_view() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_gen_stmt_ExprStmt'), None)
    if fn is None:
        print('FAIL: _gen_stmt_ExprStmt not found in emit_stmts.py')
        return 1
    sites = [n for n in ast.walk(fn)
             if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == '_kwn_here' for t in n.targets)]
    if not sites:
        print('FAIL: no `_kwn_here = ...` padding lookup found in _gen_stmt_ExprStmt')
        return 1
    for site in sites:
        v = site.value
        ok = (isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute)
              and v.func.attr == '_ggc_as_str'
              and isinstance(v.func.value, ast.Name) and v.func.value.id == 'ggc')
        if not ok:
            print('FAIL: line %d: padding lookup is `%s`, not ggc._ggc_as_str(...)'
                  % (site.lineno, ast.unparse(v)))
            return 1
    print('PASS: %d padding lookup(s) in _gen_stmt_ExprStmt use ggc._ggc_as_str' % len(sites))
    return 0


def check_corpus_registered() -> int:
    if not os.path.isfile(PROGRAM):
        print('FAIL: missing corpus program ' + PROGRAM)
        return 1
    with open(OK_LIST, encoding='utf-8') as f:
        listed = {ln.strip() for ln in f if ln.strip() and not ln.startswith('#')}
    if 'funcs/41_kwargs_statement_fixed_param.py' not in listed:
        print('FAIL: funcs/41_kwargs_statement_fixed_param.py is not in tools/pydiff_ok.txt')
        return 1
    r = subprocess.run([sys.executable, PYDIFF, PROGRAM], capture_output=True, text=True)
    if r.returncode != 0 or '1 programs: OK 1' not in r.stdout:
        print('FAIL: reference pydiff does not match CPython for funcs/41:\n' + r.stdout + r.stderr)
        return 1
    print('PASS: funcs/41 is registered and the reference matches CPython')
    return 0


def main() -> int:
    rc = check_lookup_view()
    return rc or check_corpus_registered()


if __name__ == '__main__':
    sys.exit(main())
