"""GIR self-host worklist part 7: a `**kwargs`-only callee must not be read
as also declaring `*args` in the self-hosted binary.

`_pack_kwargs_slot_call` (emit_calls.py) asks `_callee_has_vararg` whether the
callee declares a real `*args` beside its `**kwargs`. For `describe(**kwargs)`
the recorded answer is `False`, but the lookup routed both candidate names
through the IMPORTED `fire_compiler._as_str`, whose `-> str` return type is
not resolved at a module-level call site in emit_calls.py (the exact reason
the same-module `_ggc_as_str` exists, see its docstring): in the self-hosted
binary both presence tests missed, the `True` default stood, and every
`funcs/26` call to a kwargs-only callee packed a spurious empty `MojoList`
temp ahead of the dict -- one extra temp per call site, renumbering every
later temp in `_gimple_main` (721 diff lines, first hunk `MojoDict * _t2;`
in the reference vs `MojoList * _t2;` in the self-hosted `.ci`). The lookup
now routes both names through the same-module `_ggc_as_str`.

Two cheap checks (the self-hosted `identical` verdict still needs a built
binary: `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`):
  1. Structural: `_callee_has_vararg` views both candidate names with
     `_ggc_as_str` and never with the imported `_as_str`. Fail-before: the
     pre-fix forms are `_as_str(primary)` / `_as_str(secondary)`.
  2. Behavioural (reference side, unchanged by the fix): `tools/pydiff.py`
     on funcs/26 (kwargs-only callee) and params/30 (a genuine
     `*args` + `**kwargs` callee, whose pack the fix must not suppress)
     is `2 programs: OK 2`. The reference cannot reproduce the erased-word
     miss (its names are plain `str`, so `_as_str` is the identity there);
     only the self-hosted binary shows it.

Run: `python3 test_gir_selfhost_worklist_part7_hasvararg.py` (exit 0 = PASS).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_calls.py')
PYDIFF = os.path.join(HERE, 'tools', 'pydiff.py')
PROGRAMS = [os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs',
                         '26_kwargs_sorted_items.py'),
            os.path.join(HERE, 'tools', 'pydiff_corpus', 'params',
                         '30_kwargs_dict_collect.py')]


def check_lookup_view() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef)
               and n.name == '_callee_has_vararg'), None)
    if fn is None:
        print('FAIL: _callee_has_vararg not found in emit_calls.py')
        return 1
    views = []
    for n in ast.walk(fn):
        # `_a: str = _as_str(primary)` is an AnnAssign, not an Assign.
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) \
                and n.target.id in ('_a', '_b') \
                and isinstance(n.value, ast.Call):
            views.append(ast.unparse(n.value.func))
    if views != ['_ggc_as_str', '_ggc_as_str']:
        print('FAIL: _callee_has_vararg candidate-name views are %s, not '
              'two _ggc_as_str(...) calls (the imported _as_str view '
              'misses in the self-hosted binary and the True default '
              'packs a spurious *args list)' % (views,))
        return 1
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) \
                and n.func.id == '_as_str':
            print('FAIL: line %d: _callee_has_vararg still routes a name '
                  'through the imported _as_str' % n.lineno)
            return 1
    print('PASS: both _callee_has_vararg candidate names use _ggc_as_str '
          '(no imported _as_str left in the lookup)')
    return 0


def check_corpus_matches() -> int:
    r = subprocess.run([sys.executable, PYDIFF] + PROGRAMS,
                       capture_output=True, text=True)
    if r.returncode != 0 or '2 programs: OK 2' not in r.stdout:
        print('FAIL: reference pydiff does not match CPython for '
              'funcs/26 + params/30:\n' + r.stdout + r.stderr)
        return 1
    print('PASS: funcs/26 and params/30 reference-match CPython')
    return 0


def main() -> int:
    rc = check_lookup_view()
    return rc or check_corpus_matches()


if __name__ == '__main__':
    sys.exit(main())
