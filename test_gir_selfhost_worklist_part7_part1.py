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
  4. The same invariant in `emit_calls.py` (re-anchored rescue of the dead
     part7-part1-part1 lane): `_lower_named_call`'s `kwarg_dict` keys and
     `_lnc_pad_args`' `_kwn_here`/`_kwx` views, the closure paths
     (`_bind_closure_kwargs`, `_pack_closure_star_slots`), the generator-start
     path (`_emit_generator_start_call`, loop build and both padding loops),
     every downstream `kwarg_dict` consumer (`_bind_vararg_spread_call`,
     `_pack_vararg_trailing_params`, `_fill_named_slots_before_kwargs`,
     `_pack_kwargs_slot_call`), the standalone `_kw_pairs` builds feeding
     `_pack_kwargs_dict` (fnptr calls in `emit_calls.py`, `_bound_call_kw_dict`
     in `emit_methods.py`), the spread binder's `kw_pairs`, and the static
     binding-error checks (`_lnc_keyword_only_check`,
     `_direct_call_binding_message`, `_binding_defaults`) must view keyword /
     parameter names through the file's same-module `_ggc_as_str` (resp.
     emit_methods' `_gmm_as_str`), never the imported `_as_str` and never raw.
     The imported view quick-types as an erased word at call sites in
     `emit_calls.py` (see `_ggc_as_str`'s own docstring), so a lookup through
     it misses a `_ggc_as_str`-keyed entry in the self-hosted binary and the
     slot silently takes its default -- the funcs/41 shape, one call path
     over. Each check below pins a KEY/LOOKUP pair on the `kwarg_dict` side
     only; a defaults dict beside it keeps its `_as_str`/raw name (part 2's
     pair, and master's measured defaults-unpacking guard in part 2 above).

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


# --- Part 4: the emit_calls.py keyword-name view invariant (rescue port) ---
# Helpers shared by the part-4 checks. `HELPER` is emit_calls.py's same-module
# `-> str` view; `MHELPER` is emit_methods.py's twin.

HELPER = '_ggc_as_str'
MHELPER = '_gmm_as_str'


def _fn(tree, name):
    return next((n for n in tree.body
                 if isinstance(n, ast.FunctionDef) and n.name == name), None)


def _parse(path):
    with open(path, encoding='utf-8') as f:
        return ast.parse(f.read(), filename=path)


def _helper_name(call):
    """`_ggc_as_str` for both spellings: bare (same module) and `ggc.`-qualified."""
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
        return f.attr
    return None


def _is_and_key(node, var, helper=HELPER):
    """`{<helper>(var): ...}` -- the key of a name-keyed dict comprehension."""
    k = node.key
    return (isinstance(k, ast.Call) and _helper_name(k) == helper
            and len(k.args) == 1 and isinstance(k.args[0], ast.Name)
            and k.args[0].id == var)


def _is_view_call(node, helper=HELPER):
    """`<helper>(<anything>)` -- a same-module `str`-view call."""
    return (isinstance(node, ast.Call) and _helper_name(node) == helper
            and len(node.args) == 1)


def _assigned(fn, names):
    return [n for n in ast.walk(fn)
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id in names for t in n.targets)]


def _keyword_maps(fn, names):
    """The name-keyed dict comprehensions assigned to `names` (an empty `{}`
    initialiser is a different statement and is not one)."""
    return [n for n in _assigned(fn, names) if isinstance(n.value, ast.DictComp)]


def _is_named_view_call(node, arg_name, helper=HELPER):
    """`<helper>(arg_name)` -- a same-module `str`-view call on one name."""
    return (isinstance(node, ast.Call) and _helper_name(node) == helper
            and len(node.args) == 1 and isinstance(node.args[0], ast.Name)
            and node.args[0].id == arg_name)


def _viewed_assignment(fn, target, arg_name):
    """Assignments to `target` whose value is `<helper>(arg_name)`."""
    return [n for n in _assigned(fn, (target,))
            if _is_named_view_call(n.value, arg_name)]


def _has_viewed_assignment(fn, target, arg_name):
    """`<target> = <helper>(<arg_name)>`, allowing the guarded spelling
    `<target> = <helper>(<arg_name>) if <cond> else ...` (the source name may
    be absent on the guarded branch)."""
    for n in _assigned(fn, (target,)):
        v = n.value
        if isinstance(v, ast.IfExp):
            v = v.body
        if _is_named_view_call(v, arg_name):
            return True
    return False


def _membership_lefts(fn, dict_name):
    """Left operands of every `<x> in <dict_name>` / `<x> not in <dict_name>`
    comparison in `fn` (both spellings look the name up the same way)."""
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Compare) and len(n.ops) == 1 \
                and isinstance(n.ops[0], (ast.In, ast.NotIn)):
            if isinstance(n.comparators[0], ast.Name) \
                    and n.comparators[0].id == dict_name:
                out.append(n.left)
    return out


def _pop_args(fn, dict_name):
    """Arguments of every `<dict_name>.pop(x)` call in `fn`."""
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and n.func.attr == 'pop' \
                and isinstance(n.func.value, ast.Name) \
                and n.func.value.id == dict_name and n.args:
            out.append(n.args[0])
    return out


def _kwarg_lookups_viewed(fn, viewed, label, own_keys=()):
    """Every membership test, `.pop(...)` and read against `kwarg_dict` in
    `fn` must use one of the viewed names `viewed` -- except a read by the
    dict's own iterated key (one of `own_keys`, e.g. copying leftovers out),
    which already IS a viewed key."""
    bad = 0
    for left in _membership_lefts(fn, 'kwarg_dict'):
        if not (isinstance(left, ast.Name) and left.id in viewed):
            print('FAIL: %s looks a keyword up as `%s`, not a viewed name %s'
                  % (label, ast.unparse(left), viewed))
            bad = 1
    for arg in _pop_args(fn, 'kwarg_dict'):
        if not (isinstance(arg, ast.Name) and arg.id in viewed):
            print('FAIL: %s pops a keyword as `%s`, not a viewed name %s'
                  % (label, ast.unparse(arg), viewed))
            bad = 1
    for sub in [n for n in ast.walk(fn)
                if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                and n.value.id == 'kwarg_dict' and isinstance(n.ctx, ast.Load)]:
        if not (isinstance(sub.slice, ast.Name)
                and sub.slice.id in viewed + own_keys):
            print('FAIL: emit_calls.py:%d: %s reads `kwarg_dict[%s]`, not a '
                  'viewed name %s' % (sub.lineno, label, ast.unparse(sub.slice), viewed))
            bad = 1
    return bad


def check_statement_kwarg_keys() -> int:
    fn = _fn(_parse(SRC), '_gen_stmt_ExprStmt')
    if fn is None:
        print('FAIL: _gen_stmt_ExprStmt not found in emit_stmts.py')
        return 1
    bad = 0
    maps = _keyword_maps(fn, ('kwarg_dict', '_kwarg_exprs'))
    for site in maps:
        if not _is_and_key(site.value, 'kname'):
            print('FAIL: emit_stmts.py:%d: keyword map is `%s`, not a '
                  '{%s(kname): ...} comprehension'
                  % (site.lineno, ast.unparse(site.value), HELPER))
            bad = 1
    if not maps:
        print('FAIL: no kwarg_dict/_kwarg_exprs build found in _gen_stmt_ExprStmt')
        bad = 1
    if not bad:
        print('PASS: _gen_stmt_ExprStmt keys keyword names through ' + HELPER)
    return bad


def check_value_path() -> int:
    tree = _parse(SRC_CALLS)
    builder = _fn(tree, '_lower_named_call')
    pad = _fn(tree, '_lnc_pad_args')
    if builder is None or pad is None:
        print('FAIL: _lower_named_call / _lnc_pad_args not found in emit_calls.py')
        return 1
    bad = 0
    keyed = _keyword_maps(builder, ('kwarg_dict',))
    if not keyed:
        print('FAIL: no kwarg_dict build found in _lower_named_call')
        return 1
    for site in keyed:
        if not _is_and_key(site.value, 'kname'):
            print('FAIL: emit_calls.py:%d: value-path keyword map is `%s`, not a '
                  '{%s(kname): ...} comprehension'
                  % (site.lineno, ast.unparse(site.value), HELPER))
            bad = 1
    lookups = _assigned(pad, ('_kwn_here',))
    if not lookups:
        print('FAIL: no `_kwn_here = ...` padding lookup found in _lnc_pad_args')
        return 1
    for site in lookups:
        v = site.value
        if not (isinstance(v, ast.Call) and _helper_name(v) == HELPER):
            print('FAIL: emit_calls.py:%d: value-path padding lookup is `%s`, not %s(...)'
                  % (site.lineno, ast.unparse(v), HELPER))
            bad = 1
    if not bad:
        print('PASS: the value twin keys and looks up keyword names through ' + HELPER)
    return bad


def check_lnc_kwexprs_view() -> int:
    fn = _fn(_parse(SRC_CALLS), '_lnc_pad_args')
    if fn is None:
        print('FAIL: _lnc_pad_args not found in emit_calls.py')
        return 1
    stores = [n for n in ast.walk(fn)
              if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
              and n.value.id == '_kwx' and isinstance(n.ctx, ast.Store)]
    if not stores:
        print('FAIL: no _kwx store found in _lnc_pad_args')
        return 1
    bad = 0
    for sub in stores:
        if not _is_named_view_call(sub.slice, '_kwn_x'):
            print('FAIL: emit_calls.py:%d: _kwx key is `%s`, not %s(_kwn_x)'
                  % (sub.lineno, ast.unparse(sub.slice), HELPER))
            bad = 1
    if not bad:
        print('PASS: _lnc_pad_args keys _kwx through ' + HELPER)
    return bad


def check_closure_path() -> int:
    tree = _parse(SRC_CALLS)
    binder = _fn(tree, '_bind_closure_kwargs')
    pack = _fn(tree, '_pack_closure_star_slots')
    if binder is None or pack is None:
        print('FAIL: _bind_closure_kwargs / _pack_closure_star_slots not found in emit_calls.py')
        return 1
    bad = 0
    keyed = _keyword_maps(binder, ('kwarg_dict',))
    if not keyed:
        print('FAIL: no kwarg_dict build found in _bind_closure_kwargs')
        bad = 1
    for site in keyed:
        if not _is_and_key(site.value, 'kname'):
            print('FAIL: emit_calls.py:%d: closure keyword map is `%s`, not a '
                  '{%s(kname): ...} comprehension'
                  % (site.lineno, ast.unparse(site.value), HELPER))
            bad = 1
    if not _viewed_assignment(binder, '_pname_kw', '_pname'):
        print('FAIL: _bind_closure_kwargs computes no `_pname_kw = %s(_pname)` lookup view'
              % HELPER)
        bad = 1
    for left in _membership_lefts(binder, 'kwarg_dict'):
        if not (isinstance(left, ast.Name) and left.id == '_pname_kw'):
            print('FAIL: _bind_closure_kwargs looks a keyword up as `%s`, not the '
                  'viewed `_pname_kw`' % ast.unparse(left))
            bad = 1
    subs = [n for n in ast.walk(binder)
            if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
            and n.value.id == 'kwarg_dict']
    for sub in subs:
        if not (isinstance(sub.slice, ast.Name) and sub.slice.id == '_pname_kw'):
            print('FAIL: emit_calls.py:%d: closure keyword read is `kwarg_dict[%s]`, '
                  'not the viewed `_pname_kw`' % (sub.lineno, ast.unparse(sub.slice)))
            bad = 1
    # The stash consumer: `_pre_lowered` keys are the viewed kwarg_dict keys, and
    # `_kw_pairs` keys are embedded as literals by _pack_kwargs_dict.
    for sub in [n for n in ast.walk(pack)
                if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                and n.value.id == '_pre_lowered']:
        if isinstance(sub.ctx, ast.Load) \
                and not (isinstance(sub.slice, ast.Name)
                         and sub.slice.id == '_kname_view'):
            print('FAIL: emit_calls.py:%d: _kw_lowered stash read is `%s`, not the '
                  'viewed key' % (sub.lineno, ast.unparse(sub.slice)))
            bad = 1
    for sub in [n for n in ast.walk(pack)
                if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                and n.value.id == '_kw_pairs' and isinstance(n.ctx, ast.Store)]:
        if not (isinstance(sub.slice, ast.Name) and sub.slice.id == '_kname_view'):
            print('FAIL: emit_calls.py:%d: _kw_pairs key is `%s`, not the viewed '
                  '`_kname_view`' % (sub.lineno, ast.unparse(sub.slice)))
            bad = 1
    if not _viewed_assignment(pack, '_kname_view', '_kname'):
        print('FAIL: _pack_closure_star_slots computes no `_kname_view = %s(_kname)`'
              % HELPER)
        bad = 1
    if not bad:
        print('PASS: the closure paths key and look up keyword names through ' + HELPER)
    return bad


def check_generator_start_path() -> int:
    fn = _fn(_parse(SRC_CALLS), '_emit_generator_start_call')
    if fn is None:
        print('FAIL: _emit_generator_start_call not found in emit_calls.py')
        return 1
    bad = 0
    # Build: a dict comprehension keyed by the view, or an explicit loop
    # storing through the view (master's current shape). Every store into
    # `_gen_kwarg_dict` must route its key through the view.
    stores = [n for n in ast.walk(fn)
              if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
              and n.value.id == '_gen_kwarg_dict'
              and isinstance(n.ctx, ast.Store)]
    comps = _keyword_maps(fn, ('_gen_kwarg_dict',))
    if not stores and not comps:
        print('FAIL: no _gen_kwarg_dict build found in _emit_generator_start_call')
        bad = 1
    for sub in stores:
        if not _is_view_call(sub.slice):
            print('FAIL: emit_calls.py:%d: generator keyword store key is `%s`, '
                  'not a %s(...) view' % (sub.lineno, ast.unparse(sub.slice), HELPER))
            bad = 1
    for site in comps:
        if not _is_view_call(site.value.key):
            print('FAIL: emit_calls.py:%d: generator keyword map key is `%s`, '
                  'not a %s(...) view' % (site.lineno, ast.unparse(site.value.key), HELPER))
            bad = 1

    def _is_viewed_here(assign):
        v = assign.value
        if isinstance(v, ast.IfExp):
            v = v.body
        return (isinstance(v, ast.Call) and _helper_name(v) == HELPER
                and len(v.args) == 1 and isinstance(v.args[0], ast.Subscript))

    viewed = [n for n in _assigned(fn, ('_gen_pname_here',)) if _is_viewed_here(n)]
    if not viewed:
        print('FAIL: _emit_generator_start_call computes no '
              '`_gen_pname_here = %s(_gen_pnames[_pos])` lookup view' % HELPER)
        bad = 1
    # The post-pack fill loop keeps its raw name for its defaults dict and
    # views a second variable for the kwarg_dict side.
    if not _viewed_assignment(fn, '_pname2_kw', '_pname2'):
        print('FAIL: _emit_generator_start_call computes no '
              '`_pname2_kw = %s(_pname2)` lookup view' % HELPER)
        bad = 1
    viewed_names = ('_gen_pname_here', '_pname2_kw')
    for left in _membership_lefts(fn, '_gen_kwarg_dict'):
        if not (isinstance(left, ast.Name) and left.id in viewed_names):
            print('FAIL: _emit_generator_start_call looks a keyword up as `%s`, not '
                  'a viewed name %s' % (ast.unparse(left), viewed_names))
            bad = 1
    subs = [n for n in ast.walk(fn)
            if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
            and n.value.id == '_gen_kwarg_dict' and isinstance(n.ctx, ast.Load)]
    for sub in subs:
        if not (isinstance(sub.slice, ast.Name) and sub.slice.id in viewed_names):
            print('FAIL: emit_calls.py:%d: generator keyword read is '
                  '`_gen_kwarg_dict[%s]`, not a viewed name %s'
                  % (sub.lineno, ast.unparse(sub.slice), viewed_names))
            bad = 1
    for arg in _pop_args(fn, '_gen_kwarg_dict'):
        if not (isinstance(arg, ast.Name) and arg.id in viewed_names):
            print('FAIL: _emit_generator_start_call pops a keyword as `%s`, not '
                  'a viewed name %s' % (ast.unparse(arg), viewed_names))
            bad = 1
    if not bad:
        print('PASS: the generator-start path keys and looks up keyword names through '
              + HELPER)
    return bad


def check_downstream_kwarg_consumers() -> int:
    """The helpers `_lower_named_call` / `_gen_stmt_ExprStmt` hand the
    `_ggc_as_str`-keyed `kwarg_dict` to must look names up through the same
    view. Each keeps its `_as_str`/raw name for its OWN defaults dict beside
    the viewed one; only the `kwarg_dict` side is pinned here."""
    tree = _parse(SRC_CALLS)
    bad = 0

    binder = _fn(tree, '_bind_vararg_spread_call')
    if binder is None or not _has_viewed_assignment(binder, '_pn2_kw', '_pn2'):
        print('FAIL: _bind_vararg_spread_call._slot_pair computes no '
              '`_pn2_kw = %s(_pn2)` lookup view' % HELPER)
        bad = 1
    else:
        bad = _kwarg_lookups_viewed(binder, ('_pn2_kw',),
                                    '_bind_vararg_spread_call._slot_pair') or bad

    packer = _fn(tree, '_pack_vararg_trailing_params')
    packer_viewed = ('_tname_kw', '_fname2_kw')
    if packer is None or not _has_viewed_assignment(packer, '_tname_kw', '_tname') \
            or not _has_viewed_assignment(packer, '_fname2_kw', '_fname2'):
        print('FAIL: _pack_vararg_trailing_params computes no viewed lookup '
              '(`_tname_kw = %s(_tname)`, `_fname2_kw = %s(_fname2)`)' % (HELPER, HELPER))
        bad = 1
    else:
        bad = _kwarg_lookups_viewed(packer, packer_viewed,
                                    '_pack_vararg_trailing_params') or bad

    filler = _fn(tree, '_fill_named_slots_before_kwargs')
    if filler is None or not _has_viewed_assignment(filler, '_pn_kw', '_pn'):
        print('FAIL: _fill_named_slots_before_kwargs computes no '
              '`_pn_kw = %s(_pn)` lookup view' % HELPER)
        bad = 1
    else:
        bad = _kwarg_lookups_viewed(filler, ('_pn_kw',),
                                    '_fill_named_slots_before_kwargs',
                                    own_keys=('_k',)) or bad
        # `_taken` holds the viewed names, so both its test in the bind loop and
        # the leftover test against the dict's own keys use the view.
        for left in _membership_lefts(filler, '_taken'):
            if not ((isinstance(left, ast.Name) and left.id == '_pn_kw')
                    or _is_named_view_call(left, '_k')):
                print('FAIL: _fill_named_slots_before_kwargs tests `_taken` with '
                      '`%s`, not the viewed name' % ast.unparse(left))
                bad = 1

    slotcall = _fn(tree, '_pack_kwargs_slot_call')
    if slotcall is None or not _has_viewed_assignment(slotcall, '_sn_kw', '_sn'):
        print('FAIL: _pack_kwargs_slot_call computes no '
              '`_sn_kw = %s(_sn)` lookup view' % HELPER)
        bad = 1
    else:
        bad = _kwarg_lookups_viewed(slotcall, ('_sn_kw',),
                                    '_pack_kwargs_slot_call',
                                    own_keys=('_tk',)) or bad
        # The leftover exclusion compares the dict's keys against the viewed
        # trailing-slot names, not the raw `_slot_names` slice.
        built = [n for n in ast.walk(slotcall)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr == 'append'
                 and isinstance(n.func.value, ast.Name)
                 and n.func.value.id == '_trail_viewed' and n.args
                 and _is_named_view_call(n.args[0], '_tn')]
        if not built:
            print('FAIL: _pack_kwargs_slot_call builds no viewed `_trail_viewed` '
                  'name list for its leftover exclusion')
            bad = 1
        for left in _membership_lefts(slotcall, '_trail_viewed'):
            if not _is_named_view_call(left, '_tk'):
                print('FAIL: _pack_kwargs_slot_call excludes a leftover by '
                      '`%s`, not %s(_tk)' % (ast.unparse(left), HELPER))
                bad = 1
    if not bad:
        print('PASS: every downstream kwarg_dict consumer looks names up through '
              + HELPER)
    return bad


def check_standalone_kw_pairs_builds() -> int:
    """`_kw_pairs` dicts built standalone and handed straight to
    `_pack_kwargs_dict` (which embeds each key as a C literal) key by the
    file's same-module `str` view, never the raw tuple-unpacked name. On
    master the maybe-bound build lives in emit_methods'
    `_bound_call_kw_dict` (both its spread and no-spread arms)."""
    bad = 0
    calls_tree = _parse(SRC_CALLS)
    for fname in ('_lower_fnptr_spread_call', '_lower_fnptr_call_value'):
        fn = _fn(calls_tree, fname)
        if fn is None:
            print('FAIL: %s not found in emit_calls.py' % fname)
            bad = 1
            continue
        maps = _keyword_maps(fn, ('_kw_pairs',))
        if not maps:
            print('FAIL: no _kw_pairs build found in %s' % fname)
            bad = 1
        for site in maps:
            if not _is_and_key(site.value, 'kn'):
                print('FAIL: emit_calls.py:%d: %s builds _kw_pairs as `%s`, not a '
                      '{%s(kn): ...} comprehension'
                      % (site.lineno, fname, ast.unparse(site.value), HELPER))
                bad = 1
    meths_tree = _parse(SRC_METHODS)
    fn = _fn(meths_tree, '_bound_call_kw_dict')
    if fn is None:
        print('FAIL: _bound_call_kw_dict not found in emit_methods.py')
        bad = 1
    else:
        comps = [n for n in ast.walk(fn) if isinstance(n, ast.DictComp)]
        if not comps:
            print('FAIL: no kwargs dict build found in _bound_call_kw_dict')
            bad = 1
        for comp in comps:
            if not _is_and_key(comp, 'kn', MHELPER):
                print('FAIL: emit_methods.py:%d: _bound_call_kw_dict builds '
                      'its kwargs dict as `%s`, not a {%s(kn): ...} comprehension'
                      % (comp.lineno, ast.unparse(comp), MHELPER))
                bad = 1
    meth = _fn(meths_tree, '_lower_maybe_bound_call')
    if meth is None:
        print('FAIL: _lower_maybe_bound_call not found in emit_methods.py')
        bad = 1
    elif not any(isinstance(n, ast.Call)
                 and ((_helper_name(n) == '_bound_call_kw_dict')
                      if isinstance(n.func, ast.Name) else False)
                 for n in ast.walk(meth)):
        print('FAIL: _lower_maybe_bound_call does not delegate its kwargs '
              'dict build to _bound_call_kw_dict')
        bad = 1
    if not bad:
        print('PASS: the standalone _kw_pairs builds key through the same-module '
              'str view')
    return bad


def check_spread_binder_kw_pairs_view() -> int:
    """`_try_lower_call_with_dict_spreads` binds a call containing `**dict`
    spreads by parameter NAME, and it is the last keyword-name-keyed map in
    emit_calls.py that still used the imported `_as_str`. Its keys are
    compared against `param_names` -- the callee's REGISTERED names, not the
    call site's kwargs -- so the two sides are different runtime strings and
    the pair only agrees when both carry the `str` view. Key by the file's
    own same-module view like every other kwarg map here."""
    fn = _fn(_parse(SRC_CALLS), '_try_lower_call_with_dict_spreads')
    if fn is None:
        print('FAIL: _try_lower_call_with_dict_spreads not found in emit_calls.py')
        return 1
    maps = _keyword_maps(fn, ('kw_pairs',))
    if not maps:
        print('FAIL: no kw_pairs build found in _try_lower_call_with_dict_spreads')
        return 1
    bad = 0
    for site in maps:
        if not _is_and_key(site.value, '_kn'):
            print('FAIL: emit_calls.py:%d: spread-binder kw_pairs is `%s`, not a '
                  '{%s(_kn): ...} comprehension'
                  % (site.lineno, ast.unparse(site.value), HELPER))
            bad = 1
    if not bad:
        print('PASS: _try_lower_call_with_dict_spreads keys kw_pairs through '
              + HELPER)
    return bad


def check_binding_error_name_views() -> int:
    """The static binding-error checks compare call-site keyword names
    against the callee's declared parameter/keyword-only names. They are two
    different runtime strings, so every view must be the same-module
    `_ggc_as_str` (not the imported `_as_str`, whose `-> str` does not
    resolve in this file on the self-hosted path): under the erased-word
    view the set/list membership compares pointer words and misses, so a
    valid `width=3` looks unexpected or a missing `width` goes unreported."""
    tree = _parse(SRC_CALLS)
    bad = 0
    for fname in ('_lnc_keyword_only_check', '_direct_call_binding_message',
                  '_binding_defaults'):
        fn = _fn(tree, fname)
        if fn is None:
            print('FAIL: %s not found in emit_calls.py' % fname)
            bad = 1
            continue
        for call in ast.walk(fn):
            if isinstance(call, ast.Call) and _helper_name(call) == '_as_str':
                print('FAIL: emit_calls.py:%d: %s still views a name through `_as_str`'
                      % (call.lineno, fname))
                bad = 1

    fn = _fn(tree, '_lnc_keyword_only_check')
    if fn is not None:
        for kind, var in ((ast.ListComp, '_k'), (ast.SetComp, '_kn')):
            hits = [n for n in ast.walk(fn)
                    if isinstance(n, kind)
                    and isinstance(n.elt, ast.Call) and _helper_name(n.elt) == HELPER
                    and len(n.elt.args) == 1
                    and isinstance(n.elt.args[0], ast.Name)
                    and n.elt.args[0].id == var]
            if not hits:
                print('FAIL: _lnc_keyword_only_check has no %s %s(%s) name view'
                      % (kind.__name__, HELPER, var))
                bad = 1

    fn = _fn(tree, '_direct_call_binding_message')
    if fn is not None:
        # The callee's declared parameter names must be viewed as one list, and
        # the `_given` set must add viewed call-site keyword names.
        viewed_lists = [n for n in ast.walk(fn)
                        if isinstance(n, ast.ListComp)
                        and isinstance(n.elt, ast.Call)
                        and _helper_name(n.elt) == HELPER]
        if not viewed_lists:
            print('FAIL: _direct_call_binding_message builds no viewed parameter-name list')
            bad = 1
        adds = [n for n in ast.walk(fn)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == 'add' and isinstance(n.func.value, ast.Name)
                and n.func.value.id == '_given' and len(n.args) == 1]
        if not adds:
            print('FAIL: _direct_call_binding_message adds nothing to `_given`')
            bad = 1
        for add in adds:
            a = add.args[0]
            if not (isinstance(a, ast.Call) and _helper_name(a) == HELPER):
                print('FAIL: emit_calls.py:%d: `_given.add(%s)` is not a %s(...) view'
                      % (add.lineno, ast.unparse(a), HELPER))
                bad = 1
    if not bad:
        print('PASS: the static binding-error checks view every keyword/parameter name '
              'through ' + HELPER)
    return bad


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
    rc = 0
    rc = check_lookup_view() or rc
    rc = check_defaults_build_unpacking() or rc
    rc = check_has_vararg_read() or rc
    rc = check_statement_kwarg_keys() or rc
    rc = check_value_path() or rc
    rc = check_lnc_kwexprs_view() or rc
    rc = check_closure_path() or rc
    rc = check_generator_start_path() or rc
    rc = check_downstream_kwarg_consumers() or rc
    rc = check_standalone_kw_pairs_builds() or rc
    rc = check_spread_binder_kw_pairs_view() or rc
    rc = check_binding_error_name_views() or rc
    rc = check_synthetic_compiled() or rc
    return rc or check_corpus_registered()


if __name__ == '__main__':
    sys.exit(main())
