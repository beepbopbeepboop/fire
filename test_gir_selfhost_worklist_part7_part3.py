"""GIR self-host worklist part 7, part 3: `_callee_has_vararg`'s key probes use the same-module str view.

`_pack_kwargs_slot_call` (emit_calls.py) asks `_callee_has_vararg` whether a `**kwargs`
callee ALSO declares a `*args` before it, to decide whether the call passes a packed
`MojoList *` slot ahead of the packed `MojoDict *`. A `def f(**kwargs)`-only callee
records `False`; the lookup falls back to its `default` when the probe misses, and the
default at the packing call site is `True` — so a missed probe makes every
literal-keyword call to a kwargs-only callee take the `_has_vararg` arm and pass an
extra `(MojoDict *)`-cast empty `mojo_list_new()` ahead of the packed dict.

Measured 2026-12-11 (mojoc75, built from a tree carrying both landed fixes 254d330b8
and c7f6f7b64): the self-hosted binary's `.ci` for funcs/26_kwargs_sorted_items is
DIFFERENT — all four literal-keyword `describe(...)` statement calls pass two arguments
to the one-parameter `describe_d353a7 (MojoDict *)`, while the reference passes the
packed dict alone (its spread-path calls, which never consult the flag, match). The
two key conversions in `_callee_has_vararg` went through the imported
`fire_compiler._as_str`, whose `-> str` return type does not resolve at a
module-level call site in this file — the hazard `_ggc_as_str`'s own docstring
records — so the probe left the str domain for the runtime-discriminating
`mojo_dict_contains_kw` twin. The fix routes both keys through the same-module
`_ggc_as_str`, the one-view invariant already landed for the `kwarg_dict` key
normalisations (254d330b8) and the padding-loop lookup (c7f6f7b64).

Two parts, both cheap:
  1. Structural guard: parses `mojo/backend_gimple/emit_calls.py` and requires both
     key conversions in `_callee_has_vararg` (`_a = ...`, `_b = ...`) to be
     `_ggc_as_str(...)` — the same-module `-> str` helper — not the imported
     `_as_str`. Fails before the fix (they are `_as_str(...)`).
  2. The reference corpus program `funcs/26_kwargs_sorted_items.py` is registered in
     `tools/pydiff_ok.txt` and matches CPython under `tools/pydiff.py` — the reference
     half of the verdict. The self-hosted verdict itself needs the built binary:
     `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py` (funcs/26 AND
     funcs/41 must both read `identical`).

Run: `python3 test_gir_selfhost_worklist_part7_part3.py` (exit 0 = PASS).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_calls.py')
PYDIFF = os.path.join(HERE, 'tools', 'pydiff.py')
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs', '26_kwargs_sorted_items.py')
OK_LIST = os.path.join(HERE, 'tools', 'pydiff_ok.txt')


def check_key_view() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_callee_has_vararg'), None)
    if fn is None:
        print('FAIL: _callee_has_vararg not found in emit_calls.py')
        return 1
    sites = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign):
            targets = [t for t in n.targets if isinstance(t, ast.Name)
                       and t.id in ('_a', '_b')]
            value = n.value
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) \
                and n.target.id in ('_a', '_b'):
            targets = [n.target]
            value = n.value
        else:
            continue
        for t in targets:
            sites[t.id] = (n, value)
    missing = [v for v in ('_a', '_b') if v not in sites]
    if missing:
        print('FAIL: _callee_has_vararg no longer converts the keys into %s '
              '(found %s)' % (', '.join(missing), ', '.join(sorted(sites)) or 'nothing'))
        return 1
    for name in ('_a', '_b'):
        node, v = sites[name]
        ok = (isinstance(v, ast.Call) and isinstance(v.func, ast.Name)
              and v.func.id == '_ggc_as_str')
        if not ok:
            print('FAIL: line %d: key %s is `%s`, not _ggc_as_str(...) — the imported '
                  '_as_str does not resolve its -> str view at a module-level call '
                  'site in this file' % (node.lineno, name, ast.unparse(v)))
            return 1
    print('PASS: both key conversions in _callee_has_vararg use the same-module '
          '_ggc_as_str')
    return 0


def check_corpus_registered() -> int:
    if not os.path.isfile(PROGRAM):
        print('FAIL: missing corpus program ' + PROGRAM)
        return 1
    with open(OK_LIST, encoding='utf-8') as f:
        listed = {ln.strip() for ln in f if ln.strip() and not ln.startswith('#')}
    if 'funcs/26_kwargs_sorted_items.py' not in listed:
        print('FAIL: funcs/26_kwargs_sorted_items.py is not in tools/pydiff_ok.txt')
        return 1
    r = subprocess.run([sys.executable, PYDIFF, PROGRAM], capture_output=True, text=True)
    if r.returncode != 0 or '1 programs: OK 1' not in r.stdout:
        print('FAIL: reference pydiff does not match CPython for funcs/26:\n'
              + r.stdout + r.stderr)
        return 1
    print('PASS: funcs/26 is registered and the reference matches CPython')
    return 0


def main() -> int:
    rc = check_key_view()
    return rc or check_corpus_registered()


if __name__ == '__main__':
    sys.exit(main())
