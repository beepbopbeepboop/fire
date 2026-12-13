"""GIR self-host worklist part 7: a bare-statement `f(**extra)` must pass the
forwarded dict itself to the callee's `**kwargs` slot.

`describe(**extra)` as an ExprStmt reached `_expand_sole_spread_into_fixed_slots`
(the by-name binder declines a callee with no `*args` slot), whose per-slot
expansion looked the parameter's NAME up inside the forwarded dict
(`mojo_dict_contains(extra, "kwargs")`), missed, and filled the slot with NULL:
the callee saw an empty kwargs, so funcs/26 line 15 (`print(len(describe(**extra)))`'s
len) compiled to `0` where CPython prints `2`. The expression-level twin never
took that path (`_pack_kwargs_dict` copies the dict). The expansion now marks
the callee's `**` C slot (`_kw_slot_pos`, from `_root_function_def`'s params,
whose `**` spelling `_callee_slot_layout` strips) and fills it with a
`mojo_dict_copy` of the forwarded dict.

Two cheap checks (the self-hosted `identical` verdict still needs a built
binary: `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`):
  1. Structural: the expansion guards its by-name lookup with the kw-slot
     index and fills that slot from `mojo_dict_copy`.
  2. Behavioural, fail-before: `tools/pydiff.py` on funcs/26 (reference compiled
     path vs CPython) is `1 programs: OK 1`. Before the fix it was WRONG at
     output line 15 (compiled `0`, CPython `2`).

Run: `python3 test_gir_selfhost_worklist_part7_stmt_dstar.py` (exit 0 = PASS).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_calls.py')
PYDIFF = os.path.join(HERE, 'tools', 'pydiff.py')
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs',
                       '26_kwargs_sorted_items.py')


def check_kw_slot_guard() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef)
               and n.name == '_expand_sole_spread_into_fixed_slots'), None)
    if fn is None:
        print('FAIL: _expand_sole_spread_into_fixed_slots not found in emit_calls.py')
        return 1
    text = ast.unparse(fn)
    if '_kw_slot_pos' not in text:
        print('FAIL: the expansion marks no **kwargs slot (_kw_slot_pos absent)')
        return 1
    if 'mojo_dict_copy' not in text:
        print('FAIL: the expansion never fills the kw slot from mojo_dict_copy')
        return 1
    print('PASS: the expansion marks the ** slot and copies the forwarded dict into it')
    return 0


def check_corpus_matches() -> int:
    r = subprocess.run([sys.executable, PYDIFF, PROGRAM],
                       capture_output=True, text=True)
    if r.returncode != 0 or '1 programs: OK 1' not in r.stdout:
        print('FAIL: reference pydiff does not match CPython for funcs/26:\n'
              + r.stdout + r.stderr)
        return 1
    print('PASS: funcs/26 is registered-shape and the reference matches CPython')
    return 0


def main() -> int:
    rc = check_kw_slot_guard()
    return rc or check_corpus_matches()


if __name__ == '__main__':
    sys.exit(main())
