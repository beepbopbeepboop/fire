"""GIR self-host worklist part 7, part 1: the padding loop's LOOKUP name uses the dict key's view.

`_gen_stmt_ExprStmt` builds `kwarg_dict` with `ggc._ggc_as_str(kname)` so a keyword key is stored
by name in the self-hosted binary. Its by-name padding loop then looks the parameter name up
again (`_kwn_here`) to find that key. That lookup must go through the same `ggc._ggc_as_str`:
the imported `_as_str` leaves the result as an erased word there, so `_kwn_here in kwarg_dict`
misses and `my_func(5, b=20)` as a bare statement passes `b`'s default (10).

Three parts, all cheap:
  1. Structural guard: parses `mojo/backend_gimple/emit_stmts.py` and requires every
     `_kwn_here = ...` assignment inside `_gen_stmt_ExprStmt` to be `ggc._ggc_as_str(...)`.
     Fails before the fix (it is `_as_str(...)`).
  2. Omitted-default guard: the `_dflt_by_pos_s` defaults-dict build in the same loop must
     mirror the value twin `_lnc_pad_args` exactly: `_dflts` read through
     `ggc._pdefs_for(gen, fname, raw_name)` (typed-local presence tests, not a
     `.get(...) or .get(...)` chain), each recorded `(name, default)` pair UNPACKED
     (`for _pn, _dv in _dflts`) with the plain unpacked name as key, and the lookup by
     `_as_str(_slot_names_s[_pos])`. Measured against a from-tree self-hosted binary:
     the subscript build padded an omitted `b` with `c`'s default (funcs/41, funcs/43
     likewise), the unpacking build routed through `ggc._ggc_as_str` missed outright
     (omitted slots padded 0), while the value twin's forms — same layout helper, same
     recorded pairs — probe `identical` in value position against the same binary.
     A miniature of the exact shape (loop-built pairs + indexing comprehension + a
     runtime-string slot lookup) is WRONG/CRASH under the reference compiler and OK
     when the comprehension unpacks. The same guard covers `_callee_has_vararg`'s
     bool read (`== True` returns only; a plain bool-subscript return measured as
     always-True in funcs/26) and emit_methods' reader of that table.
  3. The reference corpus program `funcs/41_kwargs_statement_fixed_param.py` is registered in
     `tools/pydiff_ok.txt` and matches CPython under `tools/pydiff.py`, and a funcs/41-shaped
     synthetic (omitted middle parameter) compiles and runs identically to CPython. The
     self-hosted verdict for funcs/41 needs the built binary:
     `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`.

Run: `python3 test_gir_selfhost_worklist_part7_part1.py` (exit 0 = PASS).
"""
import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_stmts.py')
SRC_CALLS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_calls.py')
SRC_METHODS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_methods.py')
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


def check_defaults_build_unpacking() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_gen_stmt_ExprStmt'), None)
    if fn is None:
        print('FAIL: _gen_stmt_ExprStmt not found in emit_stmts.py')
        return 1
    builds = [n for n in ast.walk(fn)
              if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == '_dflt_by_pos_s'
                      for t in n.targets)]
    if not builds:
        print('FAIL: no `_dflt_by_pos_s = ...` defaults dict found in _gen_stmt_ExprStmt')
        return 1
    for site in builds:
        v = site.value
        if not isinstance(v, ast.DictComp) or len(v.generators) != 1:
            print('FAIL: line %d: defaults dict is `%s`, not a one-generator dict comprehension'
                  % (site.lineno, ast.unparse(v)))
            return 1
        gen = v.generators[0]
        if not isinstance(gen.target, ast.Tuple) or len(gen.target.elts) != 2:
            print('FAIL: line %d: defaults-dict comprehension iterates `%s` without unpacking '
                  'the (name, default) pair; unpack it (`for _pn, _dv in _dflts`)'
                  % (site.lineno, ast.unparse(gen.target)))
            return 1
        if ast.unparse(v.key) != ast.unparse(gen.target.elts[0]):
            print('FAIL: line %d: defaults-dict key is `%s`, not the plain unpacked name `%s` '
                  '(the value twin form; a routed key view measured as a miss in the binary)'
                  % (site.lineno, ast.unparse(v), ast.unparse(gen.target.elts[0])))
            return 1
        if ast.unparse(v.value) != ast.unparse(gen.target.elts[1]):
            print('FAIL: line %d: defaults-dict value is `%s`, not the unpacked default `%s`'
                  % (site.lineno, ast.unparse(v.value), ast.unparse(gen.target.elts[1])))
            return 1
        # No subscript read of a recorded pair anywhere in the build (the
        # measured-misaligning shape): key and value must be the unpacked names.
        for sub in ast.walk(v):
            if isinstance(sub, ast.Subscript):
                print('FAIL: line %d: defaults-dict build subscripts a recorded pair: `%s`'
                      % (site.lineno, ast.unparse(v)))
                return 1
    # The pairs themselves must come through `_pdefs_for`'s typed-local
    # presence tests (the value twin's source), not a `.get(...) or
    # .get(...) or []` chain.
    srcs = [n for n in ast.walk(fn)
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == '_dflts' for t in n.targets)]
    if not srcs:
        print('FAIL: no `_dflts = ...` recorded-defaults source found in _gen_stmt_ExprStmt')
        return 1
    for site in srcs:
        v = site.value
        ok = (isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute)
              and v.func.attr == '_pdefs_for'
              and isinstance(v.func.value, ast.Name) and v.func.value.id == 'ggc')
        if not ok:
            print('FAIL: line %d: recorded defaults come from `%s`, not '
                  'ggc._pdefs_for(gen, fname, raw_name)' % (site.lineno, ast.unparse(v)))
            return 1
    # The lookup must be the value twin's `_as_str(...)` form.
    lookups = [n for n in ast.walk(fn)
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == 'get'
               and isinstance(n.func.value, ast.Name)
               and n.func.value.id == '_dflt_by_pos_s']
    if not lookups:
        print('FAIL: no `_dflt_by_pos_s.get(...)` lookup found in _gen_stmt_ExprStmt')
        return 1
    for site in lookups:
        ok = (site.args and isinstance(site.args[0], ast.Call)
              and isinstance(site.args[0].func, ast.Name)
              and site.args[0].func.id == '_as_str')
        if not ok:
            print('FAIL: line %d: defaults-dict lookup is `%s`, not _as_str(...)'
                  % (site.lineno, ast.unparse(site)))
            return 1
    print('PASS: %d defaults-dict build(s) unpack each (name, default) pair keyed by the '
          'plain name, from ggc._pdefs_for, looked up by _as_str' % len(builds))
    return 0


def check_has_vararg_read() -> int:
    # `_callee_has_vararg` (emit_calls.py) reads a bool-valued dict. A plain
    # assignment/`return` of that subscript mislowers in the compiled
    # compiler (boxed-word slot re-read cast to _Bool: a stored False reads
    # True), so every `**kwargs`-only callee packed a phantom empty `*args`
    # tuple (funcs/26). Require every return to be the default or an
    # explicit `== True` comparison, and require emit_methods.py's reader
    # of the same table to go through the helper, not its own `.get` chain.
    with open(SRC_CALLS, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC_CALLS)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_callee_has_vararg'), None)
    if fn is None:
        print('FAIL: _callee_has_vararg not found in emit_calls.py')
        return 1
    returns = [n for n in ast.walk(fn) if isinstance(n, ast.Return)]
    if not returns:
        print('FAIL: _callee_has_vararg has no returns')
        return 1
    for r in returns:
        v = r.value
        if isinstance(v, ast.Name) and v.id == 'default':
            continue
        ok = (isinstance(v, ast.Compare) and len(v.ops) == 1
              and isinstance(v.ops[0], ast.Eq) and len(v.comparators) == 1
              and isinstance(v.comparators[0], ast.Constant)
              and v.comparators[0].value is True)
        if not ok:
            print('FAIL: _callee_has_vararg line %d returns `%s`; a bool dict-subscript '
                  'must be returned by `== True` comparison, not plain'
                  % (r.lineno, ast.unparse(v) if v is not None else 'None'))
            return 1
    with open(SRC_METHODS, encoding='utf-8') as f:
        msrc = f.read()
    if '_func_kwargs_has_vararg.get(' in msrc or '_func_kwargs_has_vararg[' in msrc:
        print('FAIL: emit_methods.py reads _func_kwargs_has_vararg directly; use '
              'ggc._callee_has_vararg so the bool reads back by comparison')
        return 1
    print('PASS: _callee_has_vararg returns only `default` or `== True` comparisons; '
          'emit_methods routes through it')
    return 0


SYNTHETIC = (
    'def show(a, b=10, c=100):\n'
    '    print(a, b, c)\n'
    '\n'
    '\n'
    'def main():\n'
    '    show(1)\n'
    '    show(1, c=7)\n'
    '    show(1, b=20)\n'
    '\n'
    '\n'
    'main()\n'
)
SYNTHETIC_WANT = '1 10 100\n1 10 7\n1 20 100\n'


def check_synthetic_compiled() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, 'omitted_middle_default.py')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(SYNTHETIC)
        py = subprocess.run([sys.executable, path], capture_output=True, text=True)
        if py.returncode != 0 or py.stdout != SYNTHETIC_WANT:
            print('FAIL: synthetic does not print its own defaults under CPython:\n'
                  + py.stdout + py.stderr)
            return 1
        r = subprocess.run([sys.executable, PYDIFF, path], capture_output=True, text=True)
        if r.returncode != 0 or '1 programs: OK 1' not in r.stdout:
            print('FAIL: omitted-middle synthetic does not compile+run like CPython:\n'
                  + r.stdout + r.stderr)
            return 1
    print('PASS: omitted middle parameter pads its OWN default, compiled+run vs CPython')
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
    rc = rc or check_defaults_build_unpacking()
    rc = rc or check_has_vararg_read()
    rc = rc or check_synthetic_compiled()
    return rc or check_corpus_registered()


if __name__ == '__main__':
    sys.exit(main())
