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

The same table has one more reader, in the shape `_callee_has_vararg`'s own
docstring documents as losing a stored `True` in the compiled compiler
(params/30): `_repack_method_call_spread_args` (`emit_methods.py`) read it
through a nested `.get(mangled, .get(f"{struct_name}_{method}", True))`. That
reader now goes through `ggc._callee_has_vararg` — the one implementation of
the lookup — instead of duplicating it in the nested-`.get` shape.

Both padding loops have a second by-name lookup of the same class, left
explicitly "for the next pass" by part 1: the DEFAULT lookup for an omitted
argument. Rescue adaptation (2026-12-14): this branch originally converted
both loops' default build+lookup to the same-module `str` view by analogy.
Master measured the opposite shape in the self-hosted binary and landed it
(chain-close 79b0f1a35): subscripting the loop-built default pairs misaligns
(an omitted `b` padded with `c`'s default), and routing the build/lookup
through the cross-module `ggc._ggc_as_str` view missed outright (omitted
slots padded 0), while the value twin's plain unpacked keys with an
`_as_str` lookup pad correctly. Both loops therefore keep master's measured
pair here: `{pn: _dv for pn, _dv in _dflts}` (statement twin:
`{_dpn_s: _dpv_s for _dpn_s, _dpv_s in _dflts}`) built by UNPACKING each
pair, and `_dflt_by_pos.get(_as_str(...))` lookups. The guard below pins
that pair in both loops.

Parts, all cheap:
  1. Structural guard: parses `mojo/backend_gimple/emit_calls.py` and requires both
     key conversions in `_callee_has_vararg` (`_a = ...`, `_b = ...`) to be
     `_ggc_as_str(...)` — the same-module `-> str` helper — not the imported
     `_as_str`. Fails before the fix (they are `_as_str(...)`).
  2. Structural guard + behaviour: parses `mojo/backend_gimple/emit_methods.py`
     and requires `_repack_method_call_spread_args` to derive `has_vararg`
     from `ggc._callee_has_vararg(gen, mangled, f"{struct_name}_{method}", True)`
     with no nested `.get` on `_func_kwargs_has_vararg` left in the function,
     and drives the real `_repack_method_call_spread_args` with a stub `gen`
     over every table combination (primary True/False, secondary-only,
     neither, primary-wins) to pin that the reuse preserves the lookup's
     semantics. Fails before the fix (the nested `.get` is there).
  3. Structural guard: parses both padding loops (`_lnc_pad_args` in
     `emit_calls.py`, `_gen_stmt_ExprStmt` in `emit_stmts.py`) and requires
     the default-by-name dict BUILD to unpack each pair under its plain
     name and the LOOKUP to probe through `_as_str` (master's measured
     pair; see the rescue note above). Fails on the subscript/str-view
     shapes.
  4. The reference corpus program `funcs/26_kwargs_sorted_items.py` is registered in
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
SRC_METHODS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_methods.py')
SRC_STMTS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_stmts.py')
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


def check_method_repack_uses_helper() -> int:
    with open(SRC_METHODS, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC_METHODS)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef)
               and n.name == '_repack_method_call_spread_args'), None)
    if fn is None:
        print('FAIL: _repack_method_call_spread_args not found in emit_methods.py')
        return 1
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and n.func.attr == 'get' \
                and '_func_kwargs_has_vararg' in ast.unparse(n.func.value):
            print('FAIL: line %d: _repack_method_call_spread_args still reads '
                  '_func_kwargs_has_vararg through nested .get(...) — the shape '
                  '_callee_has_vararg\'s docstring documents as losing a stored '
                  'True in the compiled compiler (params/30)' % n.lineno)
            return 1
    found = None
    for n in ast.walk(fn):
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) \
                and n.target.id == 'has_vararg':
            found = n.value
        elif isinstance(n, ast.Assign) \
                and any(isinstance(t, ast.Name) and t.id == 'has_vararg'
                        for t in n.targets):
            found = n.value
    if found is None:
        print('FAIL: _repack_method_call_spread_args no longer assigns has_vararg')
        return 1
    ok = (isinstance(found, ast.Call)
          and isinstance(found.func, ast.Attribute)
          and found.func.attr == '_callee_has_vararg'
          and isinstance(found.func.value, ast.Name)
          and found.func.value.id == 'ggc'
          and len(found.args) == 4
          and isinstance(found.args[1], ast.Name)
          and found.args[1].id == 'mangled'
          and isinstance(found.args[3], ast.Constant)
          and found.args[3].value is True)
    if not ok:
        print('FAIL: has_vararg is `%s`, not '
              'ggc._callee_has_vararg(gen, mangled, f"{struct_name}_{method}", True)'
              % ast.unparse(found))
        return 1
    print('PASS: _repack_method_call_spread_args derives has_vararg from '
          'ggc._callee_has_vararg, with no nested .get on the table')
    return 0


def _is_str_view_call(node: ast.AST, qualified: bool) -> bool:
    if not (isinstance(node, ast.Call) and len(node.args) == 1):
        return False
    if qualified:
        return (isinstance(node.func, ast.Attribute)
                and node.func.attr == '_ggc_as_str'
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == 'ggc')
    return isinstance(node.func, ast.Name) and node.func.id == '_ggc_as_str'


def _check_default_dict(fn: ast.FunctionDef, build_name: str, qualified: bool,
                        label: str) -> int:
    """One padding loop's default-by-name build unpacks its pairs and its
    lookup probes in `_as_str` — the value twin's measured-correct pair in
    the self-hosted binary, to which the statement twin aligns (master's
    chain-close measurement: subscripting the loop-built pairs misaligns,
    and the cross-module str view misses outright there)."""
    build = None
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign) \
                and any(isinstance(t, ast.Name) and t.id == build_name
                        for t in n.targets):
            build = n
    if build is None:
        print('FAIL: %s: no `%s = {...}` default dict build found'
              % (label, build_name))
        return 1
    if not (isinstance(build.value, ast.DictComp)
            and len(build.value.generators) == 1
            and isinstance(build.value.generators[0].target, ast.Tuple)
            and len(build.value.generators[0].target.elts) == 2
            and isinstance(build.value.key, ast.Name)
            and isinstance(build.value.generators[0].target.elts[0], ast.Name)
            and build.value.key.id
            == build.value.generators[0].target.elts[0].id):
        print('FAIL: %s line %d: %s build is `%s`, not an unpacking '
              '{pn: _dv for pn, _dv in _dflts} over plain keys'
              % (label, build.lineno, build_name, ast.unparse(build.value)))
        return 1
    lookups = [n for n in ast.walk(fn)
               if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Attribute) and n.func.attr == 'get'
               and isinstance(n.func.value, ast.Name)
               and n.func.value.id == build_name]
    if not lookups:
        print('FAIL: %s: no `%s.get(...)` default lookup found'
              % (label, build_name))
        return 1
    for lk in lookups:
        if not lk.args or not (isinstance(lk.args[0], ast.Call)
                               and isinstance(lk.args[0].func, ast.Name)
                               and lk.args[0].func.id == '_as_str'):
            print('FAIL: %s line %d: %s lookup key is `%s`, not `_as_str(...)`'
                  % (label, lk.lineno, build_name, ast.unparse(lk)))
            return 1
    print('PASS: %s default build unpacks plain keys, lookup uses _as_str'
          % label)
    return 0


def check_default_lookup_view() -> int:
    with open(SRC, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == '_lnc_pad_args'), None)
    if fn is None:
        print('FAIL: _lnc_pad_args not found in emit_calls.py')
        return 1
    rc = _check_default_dict(fn, '_dflt_by_pos', False,
                             '_lnc_pad_args (emit_calls.py)')
    if rc:
        return rc
    with open(SRC_STMTS, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=SRC_STMTS)
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef)
               and n.name == '_gen_stmt_ExprStmt'), None)
    if fn is None:
        print('FAIL: _gen_stmt_ExprStmt not found in emit_stmts.py')
        return 1
    return _check_default_dict(fn, '_dflt_by_pos_s', True,
                               '_gen_stmt_ExprStmt (emit_stmts.py)')


class _StubGen:
    """The slice of `gen` `_repack_method_call_spread_args` touches."""

    def __init__(self, has_vararg_table):
        self._func_kwargs_slot = {'MangledName': 2}
        self._func_kwargs_has_vararg = has_vararg_table

    def _rt_call(self, ctype, name, args):
        return 'lst'

    def _rt_void(self, name, args):
        pass

    def _coerce_to_type(self, ctype, target, value):
        return value


def check_repack_behavior() -> int:
    import mojo.backend_gimple.emit_methods as gmp
    import mojo.middle.types as gimple_ctypes

    spread_args = [gimple_ctypes.UnaryOp('*', None),
                   gimple_ctypes.UnaryOp('**', None)]
    pairs = [('int64_t', 'a'), ('MojoDict *', 'd')]
    with_list = [('MojoList *', 'lst'), ('MojoDict *', 'd')]
    without_list = [('int64_t', 'a'), ('MojoDict *', 'd')]
    cases = [
        ({'MangledName': True}, with_list, 'primary True packs the list'),
        ({'MangledName': False}, without_list, 'primary False packs no list'),
        ({'Struct_method': False}, without_list,
         'secondary-only False packs no list'),
        ({'Struct_method': True}, with_list, 'secondary-only True packs the list'),
        ({}, with_list, 'neither key falls back to the True default'),
        ({'MangledName': False, 'Struct_method': True}, without_list,
         'primary wins over secondary'),
    ]
    for table, want, label in cases:
        got = gmp._repack_method_call_spread_args(
            _StubGen(table), 'MangledName', 'Struct', 'method',
            list(spread_args), list(pairs))
        if got != want:
            print('FAIL: %s: table %r gave %r, want %r' % (label, table, got, want))
            return 1
    print('PASS: _repack_method_call_spread_args semantics preserved over '
          'all %d table combinations' % len(cases))
    return 0


def main() -> int:
    rc = check_key_view()
    if rc:
        return rc
    rc = check_method_repack_uses_helper()
    if rc:
        return rc
    rc = check_repack_behavior()
    if rc:
        return rc
    rc = check_default_lookup_view()
    if rc:
        return rc
    return check_corpus_registered()


if __name__ == '__main__':
    sys.exit(main())
