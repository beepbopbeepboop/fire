"""Shared nested-function (closure) discovery for all codegen backends.

ONE copy of the real machinery: capture discovery, mut-name analysis,
sibling shared-env merge, and transitive capture fixup. GIMPLE
(`mojo/backend_gimple/module_gen.py`) and the formal arm64 path
(`formal/build.py`) both call `discover_closures`; future architecture
backends must too. Do not fork a simplified hoist.

`ctx` is any backend object exposing the TypeCtx protocol:
    var_types, func_return_types, struct_field_types (dicts)
    _func_param_defaults, _nested_async_api (dicts)
    _method_threaded_comptime_params (dict)
    _quick_type(expr) -> str
    _resolve_type(ptype) -> str
    _infer_return_type(body) -> str
    _struct_method_overload_ids(structdef) -> list[str]
Optional:
    selfhost_param_ctype(pname, ptype, fn) -> str | None
        (GIMPLE self-host only; formal omits it)
"""
from __future__ import annotations

import os

from fire_compiler import (
    AssignStmt, AugAssignStmt, CallExpr, ExprStmt, ForStmt, FunctionDef,
    IdentExpr, IfStmt, LambdaExpr, MatchStmt, MemberExpr, NonlocalStmt,
    ReturnStmt, StructDef, TryStmt, VarDecl, WalrusExpr, ListExpr, TupleExpr, UnaryOp,
    WhileStmt, WithStmt,     _as_funcdef_node, _as_str, _as_list, _as_dict,
    for_target_names, _ann_absent,
)
from mojo.middle.types import TypeLattice, _declared_vars_body, _mojo_type, _used_idents_node
from mojo.middle.types import _elem_name, _var_spelling
from mojo.middle.types import captures_dict
from mojo.middle.types import _var_put, _var_update
from mojo.middle.exprtypes import _walk_ast, is_bound_method_value, _fstring_field_names
from mojo.middle.solvers import ClosureInfo


def _selfhost_fn_reassigns_method(_fn) -> bool:
    """True if `_fn`'s body monkey-patches a METHOD on the `gen`/`self` param
    (`gen._emit = intercepted_emit` — the `_gen_stmt_TryStmt` emit-
    interception idiom). Those functions must keep the param OPAQUE in the
    closure pre-pass: typed as `GimpleGen *`, the nested closures capture a
    real void method as a value and the reassignment / later calls don't
    lower to valid C. try/except codegen already doesn't run natively, so
    leaving it stubbed (as before) is no regression.

    Only the METHOD-reassignment shape counts — the RHS is a nested `def`
    name or a lambda. An ORDINARY `self.<datafield> = value` assignment
    (which `gen_module_impl` and most GimpleGen methods do constantly) must
    NOT trip this: it would wrongly force `self`/`gen` to `int64_t` in the
    closure pre-pass, so `_scan_for_closures`'s capture of `self` typed
    `int64_t` -> `self._mutated_free_names(...)` stubbed -> `mojo_set_union
    (self, ...)` -> SEGV compiling any program with a nested `def`."""
    # The receiver names are a local, not a defaulted parameter: a default is
    # padded at a cross-module call site, and the padding for a TUPLE default is
    # the integer 0 once self-hosted -- `_n.target.obj.name in 0` was a SIGSEGV
    # for every input that defines a function (no caller ever passed one).
    _pnames = ('gen', 'self')
    _local_defs = {_d.name for _d in _walk_ast(getattr(_fn, 'body', []) or [])
                   if isinstance(_d, FunctionDef)}
    for _n in _walk_ast(getattr(_fn, 'body', []) or []):
        if (isinstance(_n, AssignStmt) and isinstance(_n.target, MemberExpr)
                and isinstance(_n.target.obj, IdentExpr)
                and _n.target.obj.name in _pnames):
            _rhs = _n.value
            if isinstance(_rhs, LambdaExpr):
                return True
            if isinstance(_rhs, IdentExpr) and _rhs.name in _local_defs:
                return True
    return False


def closure_lifted_name(outer_name: str, inner_name: str, tag: str = '') -> str:
    """The C function name a nested `def` is emitted under.

    ONE definition, because two places must agree on it to the character or
    a fact recorded about a nested def becomes unlookupable:
    `discover_closures` builds `ClosureInfo.lifted_name` from it (and the
    whole emission pipeline keys on that), while the GIMPLE module pass's
    cross-call string evidence records against it — the `print` ladder's
    `mojo_cstr_or_int_str` discriminator asks with `gen.current_func_name`,
    which IS this name while the lifted body is being lowered. Two separate
    f-strings would silently drift and the evidence would be written to a key
    nobody reads, which looks exactly like no fix at all.

    `tag` is the DEFINING module's identity (`closure_lift_tag(ctx)`), applied
    ONCE at the front: two modules' same-named factories each nesting a
    same-named `def` (the c-analyzer's `c_parser.__main__.add_output_cli` and
    `c_analyzer.__main__.add_output_cli`, both nesting `process_args`) used to
    share one C symbol — `redefinition of 'add_output_cli_process_args'`. The
    tag is left alone when the composed name already carries it, which is what
    the nested recursion passes: a nested closure composes `<parent>_<child>`
    from the parent's LIFTED name, so tagging every level would spell the same
    name differently at every depth.
    """
    if tag and not (outer_name == tag or outer_name.startswith(tag + '_')):
        return f"{tag}_{outer_name}_{inner_name}"
    return f"{outer_name}_{inner_name}"


def closure_lift_tag(ctx: 'GimpleGen') -> str:
    """The DEFINING module's identity for a lifted closure name, or ''.

    Derived from the unit's SOURCE FILE whenever its module name is relative:
    the same file is compiled under more than one spelling in one closure
    (`.submod` by its package's `__init__`, `pkg.submod` by a later importer),
    and a tag taken from the COMPILE spelling renamed one and not the other —
    measured on the first attempt at this fix: 12 -> 81 diagnostics, with
    stdlib closures called under a symbol only their own unit declared
    (`implicit declaration of UTFNChunks___next___safe_get`). The file is the
    identity both spellings agree on (`module_loader.module_name_for_path` is
    the same source the relative-name alias in `emit_funcs` uses).
    """
    # The FILE is the identity, for absolute and relative module spellings
    # alike: both compiles of one path must produce one tag. STDLIB files keep
    # `module_name_for_path`'s dotted identity (`std_os___init__`, the
    # established prefix); everything else is parent-dir + file stem, because
    # outside STDLIB_PATH that function answers the BASENAME and the corpus has
    # TWO `__main__.py` files (`c_parser/__main__.py` and
    # `c_analyzer/__main__.py`) whose same-named `add_output_cli.process_args`
    # is exactly the collision this tag exists to break.
    _path = _as_str(getattr(ctx, '_current_filename', '') or '')
    if _path:
        try:
            import module_loader as _ml
            from mojo.middle.module_shared import module_qualifier as _mq
            _ap = os.path.abspath(_path)
            _pfx = _as_str(_ml.STDLIB_PATH).rstrip('/') + '/'
            if _ap.startswith(_pfx):
                return _mq(_ml.module_name_for_path(_ap))
            _parts = _ap.split(os.sep)
            _stem = _as_str(_parts[-1])
            if '.' in _stem:
                _stem = _stem.rsplit('.', 1)[0]
            _parent = _as_str(_parts[-2]) if len(_parts) >= 2 else ''
            if _stem == '__init__' and _parent:
                _stem = _parent
                _parent = _as_str(_parts[-3]) if len(_parts) >= 3 else ''
            return _mq((_parent + '_' + _stem) if _parent else _stem)
        except Exception:
            pass
    _m = _as_str(getattr(ctx, 'module_name', '') or '')
    if not _m:
        return ''
    from mojo.middle.module_shared import module_qualifier
    return module_qualifier(_m)


def _gmi_all_stmts_nonfunc(stmts: list) -> list:
    """Hoisted out of `gen_module_impl._scan_for_closures` (was a
    2-level-deep nested closure) — see `_gmi_prefold_toplevel_comptime`'s
    docstring. Recursive, pure. Returns a list of statements recursively
    through control flow, NOT entering FunctionDef bodies. Explicit
    per-node-type branches (not `getattr(s, <loop-var>)` + `isinstance`):
    the self-hosted backend's `isinstance(<int64_t>, list)` stub is always
    false, so a dynamic getattr keyed by a runtime attr name would make it
    never recurse into any control flow."""
    result = []
    for s in stmts:
        result.append(s)
        if isinstance(s, FunctionDef):
            continue
        if isinstance(s, IfStmt):
            result.extend(_gmi_all_stmts_nonfunc(s.then_body))
            if s.else_body:
                result.extend(_gmi_all_stmts_nonfunc(s.else_body))
            for _cond, _eb in (s.elifs or []):
                result.extend(_gmi_all_stmts_nonfunc(_eb))
        elif isinstance(s, TryStmt):
            result.extend(_gmi_all_stmts_nonfunc(s.body))
            for _h in (s.handlers or []):
                _hb = getattr(_h, 'body', None)
                if _hb:
                    result.extend(_gmi_all_stmts_nonfunc(_hb))
            if s.else_body:
                result.extend(_gmi_all_stmts_nonfunc(s.else_body))
            if s.finally_body:
                result.extend(_gmi_all_stmts_nonfunc(s.finally_body))
        elif isinstance(s, MatchStmt):
            # A `case` body is a control-flow block like an `if` arm. Without
            # this arm the closure pre-pass never typed a local whose only
            # assignment was in a case body, so the class-capture box used the
            # `int64_t` default -- wrong for a `str` local (the method printed
            # the pointer's digits) even once the bound-name walk saw it.
            for _mc in (s.cases or []):
                result.extend(_gmi_all_stmts_nonfunc(_mc.body))
        elif isinstance(s, (WhileStmt, ForStmt, WithStmt)):
            result.extend(_gmi_all_stmts_nonfunc(s.body))
            if isinstance(s, (WhileStmt, ForStmt)) and getattr(s, 'else_body', None):
                result.extend(_gmi_all_stmts_nonfunc(s.else_body))
    return result



def loop_target_names(target) -> list:
    """The LEAF NAMES a `for`/`with` target binds, as `str` and deduplicated.

    **A THIN named wrapper, not a second reader, and the reason is a
    measurement.** `fire_compiler.for_target_names` is this tree's one answer to
    "which names does this target spell", it is already correct for every shape
    the parser produces, and the caller-facing question here has one extra term
    — `_as_str`, because under self-compilation a name can come back boxed —
    plus the `'int64_t'` default the capture map needs and a `set`, because
    `enriched_scope` is a DICT and `inner_assign_targets` is a set.

    **The bug this exists for was a second reader, and the second reader was
    wrong in a way the tests would not have shown.** `inner_assign_targets`
    spelled it `isinstance(tgt, str)` / `hasattr(tgt, 'name')`, and measured on
    this tree `ForStmt.target` is **always a bare `str`** — `"i"`, or the tuple
    spelling `"(k, v)"` — never an `IdentExpr` (`mojo/middle/boundnames.py`
    says so at length and records that missing this dropped every for-loop
    variable from the shared bound set). So that spelling returned the literal
    two-character-and-comma string `'(k, v)'` as ONE name, and a private
    `elts`/`items` walk would have returned nothing at all for the only shape
    the parser actually produces. `boundnames.py::_lbn_target_names` is the same
    lesson learned twice already: "the representation is `fire_compiler.py`'s to
    own, and a private copy is what let a 1-tuple target and a parenthesised
    single name be indistinguishable". Three readers of one field is how that
    happened, so this one delegates.

    **A starred leaf keeps its star** — `for_target_names` hands back `*rest`
    and stripping the star is a BINDING rule, not a spelling, so it happens
    here. That is `boundnames.py`'s rule verbatim and for its reason: `*rest`
    binds `rest`.

    **A `Comprehension` is NOT routed through here.** A comprehension is a
    separate scope and its targets are not enclosing-scope locals — see
    `formal/build.py::_apply_module_constant_sites`, which says so at length —
    so answering for one would capture a comprehension's loop variable into a
    closure and shadow it. Callers pass a loop STATEMENT's target, never a
    comprehension's `generators`.
    """
    out: set = set()
    for _n in _as_list(for_target_names(target)):
        _s = _as_str(_n)
        if _s.startswith('*'):
            _s = _s[1:].strip()
        if _s:
            out.add(_s)
    return sorted(out)


def mutated_free_names(inner: FunctionDef, candidate_names) -> frozenset:
    """Which of `candidate_names` `inner`'s own body ever REASSIGNS.

    Moved verbatim from `mojo/backend_gimple/cpp_async.py` (the `gen`
    parameter was unused). Plain `name = ...` counts only in THIS def's
    body (nested defs excluded); augmented assigns count at any depth.
    Those names need by-REFERENCE capture; everything else is by-value.
    """
    mutated: set = set()
    _stack = list(_as_list(inner.body))
    while _stack:
        n = _stack.pop(0)
        if isinstance(n, FunctionDef):
            continue
        if isinstance(n, AssignStmt) and isinstance(n.target, IdentExpr):
            if n.target.name in candidate_names:
                mutated.add(n.target.name)
        elif isinstance(n, AugAssignStmt) and isinstance(n.target, IdentExpr):
            if n.target.name in candidate_names:
                mutated.add(n.target.name)
        elif isinstance(n, IfStmt):
            _stack.extend(n.then_body)
            for _, _eb in n.elifs:
                _stack.extend(_eb)
            if n.else_body:
                _stack.extend(n.else_body)
        elif isinstance(n, (WhileStmt, ForStmt)):
            _stack.extend(n.body)
            if getattr(n, 'else_body', None):
                _stack.extend(n.else_body)
        elif isinstance(n, WithStmt):
            _stack.extend(n.body)
        elif isinstance(n, TryStmt):
            _stack.extend(n.body)
            for _h in (n.handlers or []):
                _stack.extend(_h.body)
            if n.else_body:
                _stack.extend(n.else_body)
            if n.finally_body:
                _stack.extend(n.finally_body)
    return frozenset(mutated)


def _lambda_free_names(body) -> set:
    """Names that lambdas lexically inside `body` read from the scope `body`
    belongs to.

    `_used_idents_node` treats a LambdaExpr as a closure boundary (its names
    are its own capture analysis, not its host's), so a nested `def` whose
    only read of an outer local is through a lambda in its body --
    `def inner(y): g = lambda z: z + n` with `n` owned by `outer` -- did not
    capture `n`. The lifted lambda then read a slot with no home and came out
    as `0`, silently (`outer(4)` printed 4 for CPython's 6). The lambda is
    still a closure of its own, so its OWN params are subtracted; its default
    values are evaluated in the host scope and are counted.

    An over-approximation (a name the host shadows after the lambda is still
    counted) only costs a slightly larger env, which `inner_declared`'s
    subtraction already absorbs -- the same direction `_used_idents_node`
    takes everywhere else.
    """
    out: set = set()
    for _nd in _walk_ast(body):
        if not isinstance(_nd, LambdaExpr):
            continue
        _bound: set = set()
        for _pn, _pd in _nd.params:
            _bound.add(_as_str(_pn))
            for _dv in _used_idents_node(_pd):
                out.add(_as_str(_dv))
        for _v in _used_idents_node(_nd.body):
            if _as_str(_v) not in _bound:
                out.add(_as_str(_v))
    return out


def discover_closures(ctx: 'GimpleGen', stmts: list) -> dict:
    """Discover every nested FunctionDef under `stmts`; fill `ctx._all_closures`.

    Returns `ctx._all_closures`: outer_name -> {inner_name → ClosureInfo}.
    Side effects on ctx: var_types (restored), func_return_types (lifted
    signatures added), _func_param_defaults (lifted defaults), _all_closures.
    """
    ctx._all_closures: dict = {}  # outer_name → {inner_name → ClosureInfo}
    # The DEFINING module's identity every lifted name carries (see
    # `closure_lift_tag`), computed once per discovery: the unit's module
    # spelling can differ between compiles of the same file, the FILE cannot.
    _lift_tag = closure_lift_tag(ctx)
    # `ctx._skip_closure_factory_lift` (closure factories with a `nonlocal` in
    # the returned closure) is filled by gen_module_impl, and only for a module
    # with a generator/async function; this pass just reads it. It is declared
    # in `GimpleGen.__init__`, not created here: a lazy `hasattr` initialiser
    # never runs in the compiled compiler (the field exists and is NULL there).

    def _scan_for_closures(ctx: 'GimpleGen', outer_name: str, outer_scope: dict, body: list):
        """Scan a function/method body for nested FunctionDefs and register them as closures."""
        enriched_scope = dict(outer_scope)
        _saved_vt2 = dict(ctx.var_types)
        _var_update(ctx, outer_scope)
        for bstmt in _gmi_all_stmts_nonfunc(body):
            if isinstance(bstmt, AssignStmt) and isinstance(bstmt.target, IdentExpr):
                name = bstmt.target.name
                if name not in enriched_scope:
                    t = ctx._quick_type(bstmt.value)
                    # `original_emit = gen._emit` (a method taken as a value —
                    # the `_gen_stmt_TryStmt` emit-interception idiom): the
                    # body lowers this to a `MojoBoundMethod *` (see
                    # `_lower_bound_method_value`), but `_quick_type` reports
                    # the method's own return type (`void` / `int64_t`). A
                    # mismatched — or `void` — capture makes the env-struct
                    # field disagree with the body's local (hard C error).
                    if (isinstance(bstmt.value, MemberExpr)
                            and isinstance(bstmt.value.obj, IdentExpr)
                            and is_bound_method_value(
                                ctx, bstmt.value,
                                _var_spelling(ctx, bstmt.value.obj.name, ''))):
                        t = 'MojoBoundMethod *'
                    # UnsafePointer/Pointer(to=x): _quick_type returns int64_t but the
                    # real lowering gives a typed pointer (e.g. Point *). Preserve it
                    # for closure captures so ptr[]/field access lowers correctly.
                    _rv = bstmt.value
                    if (isinstance(_rv, CallExpr) and isinstance(_rv.func, IdentExpr)
                            and _rv.func.name in ('UnsafePointer', 'Pointer', 'OwnedPointer', 'ArcPointer')):
                        _to = None
                        for _kw in (_rv.kwargs or []):
                            if len(_kw) == 2 and _kw[0] == 'to':
                                _to = _kw[1]
                                break
                        if _to is None and _rv.args:
                            _to = _rv.args[0]
                        if isinstance(_to, IdentExpr):
                            _tot = _var_spelling(ctx, _as_str(_to.name), '')
                            if _tot and TypeLattice.ends_in_star(_tot):
                                t = _tot
                            elif _tot and _tot in getattr(ctx, 'struct_field_types', {}):
                                t = _tot + ' *'
                            elif _as_str(_to.name) == 'self' and getattr(ctx, '_current_struct_name', None):
                                t = _as_str(ctx._current_struct_name) + ' *'
                    if TypeLattice.is_void(t):
                        t = 'int64_t'
                    enriched_scope[name] = t
                    _var_put(ctx, name, t)
            elif (isinstance(bstmt, AssignStmt)
                  and isinstance(bstmt.target, (TupleExpr, ListExpr))):
                # `a, b = f()` binds `a` and `b` here too. Without this arm a
                # nested `def` read them as globals and got a constant 0
                # (`/* ct param or undeclared */`).
                _elts: list = bstmt.target.elements
                _vals: list = []
                if (isinstance(bstmt.value, (TupleExpr, ListExpr))
                        and len(bstmt.value.elements) == len(_elts)):
                    _vals = bstmt.value.elements
                for _i, _el in enumerate(_elts):
                    # `*rest` parses as `UnaryOp('*', rest)` and binds a list.
                    _star = isinstance(_el, UnaryOp)
                    for _tgt in loop_target_names(_el.operand if _star else _el):
                        if _tgt in enriched_scope:
                            continue
                        t = 'MojoList *' if _star else 'int64_t'
                        if _vals and isinstance(_el, IdentExpr):
                            t = ctx._quick_type(_vals[_i])
                        if TypeLattice.is_void(t):
                            t = 'int64_t'
                        enriched_scope[_tgt] = t
                        _var_put(ctx, _tgt, t)
            elif isinstance(bstmt, VarDecl):
                if bstmt.name not in enriched_scope:
                    t = ctx._quick_type(bstmt.value) if bstmt.value else 'int64_t'
                    _rv = bstmt.value
                    if (isinstance(_rv, CallExpr) and isinstance(_rv.func, IdentExpr)
                            and _rv.func.name in ('UnsafePointer', 'Pointer', 'OwnedPointer', 'ArcPointer')):
                        _to = None
                        for _kw in (_rv.kwargs or []):
                            if len(_kw) == 2 and _kw[0] == 'to':
                                _to = _kw[1]
                                break
                        if _to is None and _rv.args:
                            _to = _rv.args[0]
                        if isinstance(_to, IdentExpr):
                            _tot = _var_spelling(ctx, _as_str(_to.name), '')
                            if _tot and TypeLattice.ends_in_star(_tot):
                                t = _tot
                            elif _tot and _tot in getattr(ctx, 'struct_field_types', {}):
                                t = _tot + ' *'
                            elif _as_str(_to.name) == 'self' and getattr(ctx, '_current_struct_name', None):
                                t = _as_str(ctx._current_struct_name) + ' *'
                    if TypeLattice.is_void(t):
                        t = 'int64_t'
                    enriched_scope[bstmt.name] = t
                    _var_put(ctx, bstmt.name, t)
            elif isinstance(bstmt, ForStmt):
                # `loop_target_names` and NOT an `AssignStmt`-shaped arm: a
                # `for i in …` binds `i` in the enclosing function exactly as
                # `i = …` does, and without this arm a nested `def` reading a
                # loop variable classified `i` as a free GLOBAL, so the capture
                # filter (`if v in enriched_scope`) dropped it and the lift
                # produced a `main_get()` whose body read a name with no home —
                # refused downstream as `'i' has no home`, a sentence about the
                # register allocator for what is a fact about this pass.
                #
                # `'int64_t'` is the `VarDecl` arm's own no-initializer default,
                # reused rather than invented: a loop target's type is whatever
                # the iterable yields, this pass does not ask, and the
                # alternative — `_quick_type` on the iterable — would make the
                # capture's width depend on the ITERABLE, which is exactly the
                # kind of inference `_selfhost_fn_reassigns_method` above exists
                # to refuse.
                for _tgt in loop_target_names(bstmt.target):
                    if _tgt not in enriched_scope:
                        enriched_scope[_tgt] = 'int64_t'
                        _var_put(ctx, _tgt, 'int64_t')
            elif isinstance(bstmt, TryStmt):
                # `except E as e:` binds `e` to the caught object. The
                # handler body is already in this flattened list, but the
                # NAME has no statement to hang a type on, so a class capture
                # of it defaulted to int64_t and printed the message pointer's
                # digits. Ask the emitter's own handler classification so the
                # type agrees with what `_emit_except_handler` binds: a
                # user exception class WITH fields is a struct pointer, every
                # other handler (builtin exception, fieldless user class, bare
                # `except`) is the message text.
                for _h in (bstmt.handlers or []):
                    _hn = _as_str(getattr(_h, 'name', ''))
                    if not _hn or _hn in enriched_scope:
                        continue
                    _exc_name = ''
                    _hen = getattr(type(ctx), '_handler_exc_name', None)
                    if _hen is not None:
                        _exc_name = _as_str(_hen(ctx, _h))
                    _sft = getattr(ctx, 'struct_field_types', {})
                    _ht = 'char *'
                    if (_exc_name and _exc_name in _sft
                            and len(_sft[_exc_name]) > 0):
                        _ht = _exc_name + ' *'
                    enriched_scope[_hn] = _ht
                    _var_put(ctx, _hn, _ht)
        # A walrus target is a local binding in an EXPRESSION, not a
        # statement, so the arms above never type it and the class-capture box
        # fell back to `int64_t` even after the shared bound-name walk learned
        # the spelling (a `str` would print its pointer's digits). Walk each
        # already-flattened statement's expressions; skip nested functions and
        # classes, whose locals belong to their own scope.
        for _ws in _gmi_all_stmts_nonfunc(body):
            if isinstance(_ws, (FunctionDef, StructDef)):
                continue
            for _wn in _walk_ast(_ws):
                if not isinstance(_wn, WalrusExpr):
                    continue
                _wname = _as_str(_wn.name)
                if _wname not in enriched_scope:
                    _wt = ctx._quick_type(_wn.value)
                    if TypeLattice.is_void(_wt):
                        _wt = 'int64_t'
                    enriched_scope[_wname] = _wt
                    _var_put(ctx, _wname, _wt)
        ctx.var_types = _saved_vt2
        # A class declared in this scope whose methods read `enclosing` names
        # captures them BY REFERENCE (`module_gen._gmi_capture_nested_class_
        # enclosing_reads`), which means the enclosing local is heap-boxed.
        # Boxing needs the local's C TYPE, and this pass is what types a
        # function's whole enclosing scope (`enriched_scope`). Publish the
        # answer for the names that pass recorded as still needing one; the
        # module backend reads it back after this call
        # (`_gmi_apply_class_ref_types`, `_seed_mut_captured_local_types`).
        _ref_pending = getattr(ctx, '_class_ref_pending', None)
        if _ref_pending is not None:
            _pending_names = _ref_pending.get(outer_name)
            if _pending_names:
                _class_locals = getattr(ctx, '_class_ref_locals', None)
                if _class_locals is None:
                    _class_locals = {}
                    ctx._class_ref_locals = _class_locals
                _typed = {}
                for _crn0 in _pending_names:
                    _crn = _as_str(_crn0)
                    _crt = 'int64_t'
                    if _crn in enriched_scope:
                        _crt = _as_str(enriched_scope[_crn])
                    if (TypeLattice.is_no_type(_crt) or TypeLattice.is_void(_crt) or TypeLattice.is_none_type(_crt) or TypeLattice.is_unsolved(_crt)):
                        _crt = 'int64_t'
                    _typed[_crn] = _crt
                _class_locals[outer_name] = _typed
        # Parallel structures instead of a list-of-3-tuples: a tuple element
        # indexed on the self-hosted compiled path erases to `int64_t`, and
        # the third field here (the set of names each sibling calls) then
        # can't be iterated (`mojo_unsupported_iter` at the sibling-merge
        # loop, silently zeroing out the shared-env grouping under
        # MOJO_NO_SHIM=1). `_sib_calls` maps sibling name -> the sorted names
        # it calls, a typed `list[str]` the merge pass iterates directly. (It
        # used to be a NUL-joined string re-`split` there: the compiled
        # compiler's C string ended at the first NUL, and the split's fresh
        # list was freed with the strings the adjacency lists had kept.)
        _sibling_names: list = []
        _sib_calls: dict[str, list[str]] = {}
        for stmt in _gmi_all_stmts_nonfunc(body):
            if not isinstance(stmt, FunctionDef):
                continue
            # `_as_funcdef_node`: identity in CPython, but its `-> FunctionDef`
            # annotation gives the self-hosted backend a real `FunctionDef *`
            # view of the otherwise-boxed loop element — without it `inner.name`
            # goes through dynamic getattr and the lifted symbol comes out
            # `outer_<garbage-bytes>`, the `_all_closures` key is garbage, and
            # every nested `def` degrades to a weak "unavailable" stub.
            inner     = _as_funcdef_node(stmt)
            inner_body = _as_list(inner.body)
            inner_params = _as_list(inner.params)
            if inner.is_async and not inner.is_generator:
                continue
            # A closure factory with a `nonlocal` in its returned closure is
            # skipped via `_skip_closure_factory_lift` below, which the module
            # sets only when it has a generator/async function (the coroutine
            # lift copies captures by value, wrong for a `nonlocal` cell).
            skip_set = getattr(ctx, '_skip_closure_factory_lift', set())
            if id(inner) in skip_set or _as_str(inner.name) in skip_set:
                continue
            lifted    = closure_lifted_name(outer_name, _as_str(inner.name),
                                           _lift_tag)
            # `_as_str` each element: `_used_idents_node` returns a set whose
            # str members erase to boxed int64_t under self-compile, so the
            # `used - inner_declared` difference below misses a declared name
            # (boxed vs clean str hash differently) — that name leaks into
            # `free`, `_as_str(v)` then finds it in `enriched_scope`, and the
            # closure gains a spurious capture whose env-struct allocation
            # (`_alloc_X_env()` vs `(X *)0`) flips run to run.
            used      = set()
            for body_node in inner_body:
                for _ui in _used_idents_node(body_node):
                    used.add(_as_str(_ui))
            # A lambda in this body is a closure boundary to
            # `_used_idents_node`, so its reads of the enclosing scope are
            # this def's reads too -- see `_lambda_free_names`.
            for _lf in _lambda_free_names(inner_body):
                used.add(_lf)
            # An f-string is one raw literal to `_used_idents_node`; the names its
            # `{...}` fields read are captures like any other.
            for _fsn in _fstring_field_names(inner_body):
                used.add(_as_str(_fsn))
            # Names this function declares `nonlocal`. They are NOT its own
            # variables: the assignment that follows the declaration rebinds
            # the ENCLOSING function's cell, so they have to come out of
            # `inner_declared` below or the capture analysis would classify
            # them as locals and the write would be invisible outside. Python's
            # rule is the same — a `nonlocal` name is free in this function.
            _inner_nonlocals: set = set()
            for bstmt in _gmi_all_stmts_nonfunc(inner_body):
                if isinstance(bstmt, NonlocalStmt):
                    for _nl in bstmt.names:
                        _inner_nonlocals.add(_as_str(_nl))
            inner_assign_targets = set()
            for bstmt in _gmi_all_stmts_nonfunc(inner_body):
                if isinstance(bstmt, AssignStmt) and isinstance(bstmt.target, IdentExpr):
                    if bstmt.target.name not in _inner_nonlocals:
                        inner_assign_targets.add(bstmt.target.name)
                elif (isinstance(bstmt, AssignStmt)
                      and isinstance(bstmt.target, (TupleExpr, ListExpr))):
                    for _el in bstmt.target.elements:
                        _star = isinstance(_el, UnaryOp)
                        for _ttgt in loop_target_names(_el.operand if _star else _el):
                            if _ttgt not in _inner_nonlocals:
                                inner_assign_targets.add(_ttgt)
                elif isinstance(bstmt, ForStmt):
                    for _ftgt in loop_target_names(bstmt.target):
                        if _ftgt not in _inner_nonlocals:
                            inner_assign_targets.add(_ftgt)
            # A PLAIN for-loop unpack (`for _pn, _pt in inner.params:`),
            # NOT a comprehension (`{pn for pn, _ in ...}` — tuple-unpack-
            # in-a-comprehension boxes `pn` to int64_t self-hosted) and
            # NOT `for _p in inner.params: _p[0]` either — subscripting a
            # value obtained by single-var for-loop iteration over a real
            # AST list field is a SEPARATE, also-confirmed-broken self-
            # hosted trap (working `==` but corrupted `len()`/hashing on
            # the subscripted slot; see this file's `FromImportStmt.names`
            # fixes and the general writeup in bugs/CODEGEN_selfhost_
            # actual_types_identifier_field_key.md). A plain multi-target
            # unpack directly in the for-statement (not a comprehension,
            # not a subscript) is the one shape confirmed safe for
            # `list[tuple[str, str]]` dataclass fields throughout this
            # session's fixes (e.g. `gen_func`'s own param-seeding loop).
            # Previously this WAS `_p[0]`-subscripted (with an `_as_str`
            # guard) as a fix for the comprehension version — itself the
            # "dominant --dump-full fire.py nondeterminism" per the
            # original comment here — but that fix just swapped one
            # broken shape for the other; confirmed still nondeterministic
            # this session via `mojoc fire.py --dump-full` run twice in a
            # row disagreeing with ITSELF at a closure call's argument
            # count (module_loader.py's `_scan_source` closure).
            _ipn: set = set()
            for _pn, _pt in inner_params:
                _ipn.add(_pn)
            inner_declared: set = set()
            for _idv in (_ipn
                         | _declared_vars_body(inner_body)
                         | inner_assign_targets):
                if _as_str(_idv) not in _inner_nonlocals:
                    inner_declared.add(_as_str(_idv))
            # `used - inner_declared` is the whole free-variable set, and
            # `v in enriched_scope` below is the whole scoping decision: a
            # name the ENCLOSING function binds is a capture, full stop.
            #
            # This used to subtract a `free_globals` set (every name in
            # `ctx.func_return_types`) first, on the theory that a
            # module-level function name can never be a capture, guarded by
            # "unless an enclosing PARAMETER shadows it". The theory only
            # holds for a name the enclosing scope does not ALSO bind, and
            # the `v in enriched_scope` test already says exactly that, so
            # subtracting first only ever deleted captures whose name the
            # enclosing function had bound to something else — a collision,
            # not a global reference. (And the guard did not even mean
            # "parameter": `outer_params` came from `outer_scope.keys()`,
            # which holds the enclosing function's parameters AND the names
            # its body binds at STATEMENT level. What fell through was the
            # shape that actually occurs here — the binding nested one
            # block down, which `outer_scope` does not walk but
            # `enriched_scope` does.)
            #
            # The capture then vanished from the env struct, the nested body
            # re-resolved the name as the function, and
            # `param_names[real_idx]` in ownership_destruct.py's
            # `_arg_is_safe` (a local bound inside an `if` arm, read by a
            # nested def, colliding with `mojo/middle/comptime.py`'s
            # function of the same name) became pointer arithmetic on a
            # function address: `_mojo_at_void (_funcptr_mojo_middle_
            # comptime_param_names_9f63a2, _t19)`, gcc's "invalid
            # argument to gimple call", and the self-host build broken
            # (mojoc, selfhost, bootstrap-stage2-cc). The same read had
            # also degraded `len(param_names)` to a literal 0, so it was
            # answering wrong before gcc noticed the syntax.
            #
            # `test_closure_capture_shadows_function.py` covers the rule
            # and the four cases that must keep behaving.
            free         = used - inner_declared
            # An EXPLICIT capture list on the inner def is authoritative and
            # replaces the inference above. `def handler(...) {mut got_sum}:`
            # says exactly what the body borrows from this scope and under
            # which convention; inferring that from the body instead gets it
            # wrong in both directions — a name the body only AUGMENTS
            # (`got_sum += x`) never appears in `used` at all and was
            # silently dropped, while a name it ASSIGNS (`got_str = ...`)
            # lands in `inner_assign_targets`, is classified as a local of the
            # inner function, and its write is lost to the enclosing scope.
            # A list that is present but EMPTY (`{}`) is a statement of
            # "captures nothing" and is honoured as one. Presence is
            # `FunctionDef.has_capture_list`, not a non-empty list: `{}` and
            # "no list written" both leave `captures == []` and mean opposite
            # things, so testing the list's length would let a source that says
            # "captures nothing" fall back to the inference and get captures
            # anyway. `getattr(..., False)` for an AST built without the field.
            _explicit_caps = getattr(inner, 'captures', None)
            _has_explicit_caps = bool(getattr(inner, 'has_capture_list', False))
            _cap_convs: dict = {}
            # Bound unconditionally, not only inside the `if` below: the
            # reference a few lines further down is inside a conditional
            # expression, which CPython evaluates lazily but this codebase's
            # self-hosted backend does not reliably short-circuit — a name
            # only defined on one branch is a latent NameError there.
            _default_conv = None
            _named_caps = []
            if _has_explicit_caps:
                # `{mut}` / `{var}` with no name: "every free name, under this
                # convention". Resolved against `free` below.
                for _cn, _cc in _as_list(_explicit_caps or []):
                    _cn = _as_str(_cn) if _cn is not None else None
                    _cc = _as_str(_cc) if _cc is not None else None
                    if _cn is None:
                        _default_conv = _cc
                    else:
                        _named_caps.append((_cn, _cc))
            # `_as_str(v)`: elements of `sorted(free)` (a set-of-str) erase
            # to boxed int64_t under self-compile — without the static
            # `str` view `v in enriched_scope` would hash the pointer.
            captures     = []
            if _has_explicit_caps:
                for _cn, _cc in _named_caps:
                    if _cn in enriched_scope:
                        captures.append((_cn, enriched_scope[_cn]))
                        _cap_convs[_cn] = _cc
                # The convention-only form contributes every free name the
                # list did not already name.
                for v in _as_list(sorted(free)):
                    v = _as_str(v)
                    if v in enriched_scope and v not in _cap_convs:
                        captures.append((v, enriched_scope[v]))
                        _cap_convs[v] = _default_conv
            else:
                for v in _as_list(sorted(free)):
                    v = _as_str(v)
                    if v in enriched_scope:
                        captures.append((v, enriched_scope[v]))
            _cap_names_so_far = {_cn for _cn, _ in captures}
            for _cn, _cc in _named_caps:
                # A name the list states that is not in scope at all is
                # dropped rather than captured from nothing — but it still
                # counts as "named", so the transitive fixup below will not
                # re-add it under a different convention.
                _cap_convs.setdefault(_cn, _cc)
            # An explicit loop into a list of `_as_str` views: the set
            # comprehension over an untyped walk handed the join below boxed
            # words, and the sibling call graph came out empty in the
            # compiled compiler.
            _called_list: list[str] = []
            for nd in _walk_ast(inner_body):
                if isinstance(nd, CallExpr) and isinstance(nd.func, IdentExpr):
                    _cnm0 = _as_str(nd.func.name)
                    if _cnm0 not in _called_list:
                        _called_list.append(_cnm0)
                elif isinstance(nd, IdentExpr):
                    # A sibling closure named as a VALUE (handed to another function,
                    # stored) needs its env exactly as a call to it does: the group
                    # below shares one env across connected siblings, and a closure
                    # that only REFERENCES another used to be left out of the group,
                    # so the value was built with a NULL env.
                    _cnm1 = _as_str(nd.name)
                    if _cnm1 not in _called_list:
                        _called_list.append(_cnm1)
            _called_names = set(_called_list)
            _transitive_mut: set = set()
            for _called in _called_names:
                _t_api = ctx._nested_async_api.get(f"{outer_name}::{_called}")
                if _t_api is None:
                    continue
                for _tn, _tt in (_t_api.get('captures') or []):
                    if _tn not in _cap_names_so_far and _tn in enriched_scope:
                        captures.append((_tn, enriched_scope[_tn]))
                        _cap_names_so_far.add(_tn)
                    if _tn in (_t_api.get('mut_capture_names') or frozenset()):
                        _transitive_mut.add(_tn)
            env_struct   = f"{lifted}_env" if len(captures) > 0 else ""
            ci           = ClosureInfo(lifted, env_struct, captures, inner)
            # Call-site evidence for this closure's UNANNOTATED parameters
            # (`_gmi_closure_call_site_param_evidence`); absent for callers
            # that never ran that pass (formal).
            _cs_all = getattr(ctx, '_closure_call_site_types', None) or {}
            ci.call_site_param_types = dict(_cs_all.get(lifted) or {})
            _meta = enriched_scope.get('__capture_meta__', {})
            ci.capture_meta = {n: _meta[n] for n,_ in captures if n in _meta}
            _inner_dflts = getattr(inner, 'param_defaults', None) or {}
            if _inner_dflts:
                ctx._func_param_defaults[lifted] = [
                    (_pn2, _dv2) for _pn2, _dv2 in _inner_dflts.items()]
            ci.mut_names = mutated_free_names(inner, _cap_names_so_far) | _transitive_mut
            # An explicit `mut`/`var` capture is authoritative about
            # mutability too: `mutated_free_names` has to see the name in the
            # body to decide, so a capture the list says is mutable but the
            # body only READS would otherwise be classified immutable and the
            # enclosing scope would get a stale copy. The list wins.
            # Rebuilt rather than mutated in place — `mut_names` is a frozenset.
            _explicit_mut = {_cn for _cn, _cc in _cap_convs.items()
                             if _cc == 'mut' and _cn in _cap_names_so_far}
            if _explicit_mut:
                ci.mut_names = frozenset(set(ci.mut_names) | _explicit_mut)
            # A class declared in this nested `def` can capture one of the
            # ENCLOSING function's locals by reference
            # (`module_gen._gmi_capture_nested_class_enclosing_reads`): the
            # `class` statement is emitted in THIS lifted function, so the
            # owner's heap box has to travel here through this closure's env.
            # Make the name a `mut_names` member, which widens the env field
            # to `T *` and makes the caller seed the BOX POINTER, and prune
            # the candidate list to the names this function really captures:
            # a local of this `def` that merely SHADOWS the same name must
            # stay by value (its home is this frame, not the owner's).
            _class_pending = getattr(ctx, '_class_ref_pending', None)
            if _class_pending is not None:
                _cand = _class_pending.get(lifted)
                if _cand:
                    # A name owned by THIS lifted frame (a class declared in
                    # this `def` reading this `def`'s own local) is not a
                    # capture from the enclosing scope at all, so it must
                    # survive the capture prune and be typed/boxed here. The
                    # pass recorded those names separately for exactly this
                    # reason (`_class_ref_self`).
                    _self_now: set = set()
                    _class_self = getattr(ctx, '_class_ref_self', None)
                    if _class_self is not None:
                        for _sn0 in (_class_self.get(lifted) or []):
                            _self_now.add(_as_str(_sn0))
                    _cap_names_now = captures_dict(ci.captures)
                    _kept: list = []
                    for _cand_n in _cand:
                        _cand_s = _as_str(_cand_n)
                        if _cand_s in _cap_names_now or _cand_s in _self_now:
                            _kept.append(_cand_n)
                    if len(_kept) != len(_cand):
                        _class_pending[lifted] = _kept
                    # Only a real capture becomes a `mut_names` member: the
                    # self-owned names are locals of this frame and there is
                    # no env field to widen for them.
                    _kept_caps: list = []
                    for _kn in _kept:
                        if _as_str(_kn) in _cap_names_now:
                            _kept_caps.append(_kn)
                    if _kept_caps:
                        ci.mut_names = frozenset(
                            set(ci.mut_names) | set(_kept_caps))
            if outer_name not in ctx._all_closures:
                ctx._all_closures[outer_name] = {}
            # Keyed by the `_as_str` view: the call-group merge below looks
            # members up by `_as_str` names, and a key stored from the raw
            # (boxed) field missed there in the compiled compiler.
            ctx._all_closures[outer_name][_as_str(inner.name)] = ci
            _sibling_names.append(_as_str(inner.name))
            _sib_calls[_as_str(inner.name)] = sorted(_called_list)
            if inner.return_type:
                ctx.func_return_types[lifted] = ctx._resolve_type(inner.return_type)
            else:
                for pname, ptype in inner_params:
                    _var_put(ctx, pname, ctx._resolve_type(ptype))
                    if _ann_absent(ptype) and pname in ci.call_site_param_types:
                        _var_put(ctx, pname, ci.call_site_param_types[pname])
                for _cn, _ct in captures:
                    if _cn not in ctx.var_types:
                        _var_put(ctx, _cn, _ct)
                ctx.func_return_types[lifted] = ctx._infer_return_type(inner_body, inner)
                ctx.var_types.clear()
            inner_scope = dict(enriched_scope)
            for pn, pt in inner_params:
                inner_scope[pn] = ctx._resolve_type(pt)
            for bstmt in inner_body:
                if isinstance(bstmt, AssignStmt) and isinstance(bstmt.target, IdentExpr):
                    name = bstmt.target.name
                    if name not in inner_scope:
                        inner_scope[name] = ctx._quick_type(bstmt.value)
            _scan_for_closures(ctx, lifted, inner_scope, inner_body)

        # Mutually-recursive SIBLING closures (e.g. `_infer_param_types`'s
        # `scan_expr` <-> `scan_nodes`) each got their OWN env struct with
        # only their OWN captures. When one calls the other,
        # `_lower_sibling_closure_call` can forward only the fields whose
        # names match between the two envs — the callee's other captures
        # stay NULL and it SEGVs (`accessed_fields.add(...)` on NULL). Give
        # each connected call-group ONE shared env struct holding the UNION
        # of the group's captures, so any member can call any other by
        # passing its own (now identical-layout) env through.
        if len(_sibling_names) > 1:
            _names_here: set = set()
            for _sc0 in _sibling_names:
                _names_here.add(_as_str(_sc0))
            _adj: dict[str, list] = {}
            for _n in _names_here:
                _adj[_as_str(_n)] = []
            for _nk in _sib_calls:
                _n = _as_str(_nk)
                _calls: list[str] = _sib_calls[_n]
                for _m0 in _calls:
                    _m = _as_str(_m0)
                    if _m and _m in _names_here and _m != _n:
                        if _m not in _adj[_n]:
                            _adj[_n].append(_m)
                        if _n not in _adj[_m]:
                            _adj[_m].append(_n)
            _seen_names: set = set()
            for _start in sorted(_names_here):
                if _start in _seen_names:
                    continue
                _stack: list = [_start]
                _members: list = []
                while _stack:
                    _cur = _as_str(_stack.pop())
                    if _cur in _seen_names:
                        continue
                    _seen_names.add(_cur)
                    _members.append(_cur)
                    for _nb0 in _adj[_cur]:
                        _nb = _as_str(_nb0)
                        if _nb not in _seen_names:
                            _stack.append(_nb)
                if len(_members) < 2:
                    continue
                _member_map = _as_dict(ctx._all_closures[outer_name])
                _member_cis = [_member_map[_m] for _m in _members]
                _merged_caps: dict[str, str] = {}
                _merged_mut: list = []
                for _mci in _member_cis:
                    for _cap in _mci.captures:  # index, not unpack — tuple-boxing bug
                        _cv = _as_str(_cap[0])
                        if _cv not in _merged_caps:
                            _merged_caps[_cv] = _as_str(_cap[1])
                    for _mn in (getattr(_mci, 'mut_names', None) or []):
                        if _mn not in _merged_mut:
                            _merged_mut.append(_mn)
                if not _merged_caps:
                    continue
                _shared_env = outer_name + "_" + "_".join(sorted(_members)) + "_env"
                _shared_list = [(_cv, _merged_caps[_cv]) for _cv in sorted(_merged_caps)]
                _shared_mut = frozenset([_mn for _mn in _merged_mut if _mn in _merged_caps])
                for _mci in _member_cis:
                    # ONE list object for the whole group, not a `list()` copy
                    # per member. Every member declares the same C struct, so
                    # its field list is one fact about that struct; handing
                    # each member its own copy is what let the group drift
                    # apart the moment anything appended to it. The
                    # transitive fixup at the end of this function DOES
                    # append — a grandchild's capture the parent does not own
                    # becomes the parent's own capture — and it appends to
                    # whichever member it walks, so with per-member copies
                    # only that member learned the new field. The struct
                    # typedef is emitted from the FIRST member the emission
                    # loop reaches (`_emitted_structs` dedupes by name), and
                    # that member's list is what it printed, so a capture the
                    # first member never learned was a `has no member named
                    # 'self'` error in both the allocator and the body that
                    # write it. Measured: `gen_module_impl`'s
                    # `_is_foreign_main` <-> `_mk_round` call group shares
                    # `gen_module_impl__is_foreign_main__mk_round_env`, and
                    # `_mk_round`'s grandchild `_mk` captures `self`, so the
                    # fixup appended it to `_mk_round` alone — while the
                    # typedef came out of `_is_foreign_main`, three fields
                    # and no `self`. With one shared list, whichever member
                    # the fixup reaches first appends and every member (and
                    # every env fill emitted from it) sees the field.
                    _mci.captures = _shared_list
                    _mci.env_struct = _shared_env
                    _mci.mut_names = _shared_mut

        def _find_re_sub_callbacks(search_body, context_outer):
            # Walk EVERY node, not just top-level call expressions in
            # statement-value position. Two shapes the shallow scan missed
            # (both left `is_re_sub_callback` unset, so the prelude never
            # wrote the static-handle DECLARATION
            # `static void * _mojo_cb_<lifted> = (void *)<lifted>;` and gcc
            # failed at the reference with `'_mojo_cb_...' undeclared`):
            #   * `return re.sub(pattern, cb, string)` (zipfile/_path/
            #     glob.py:101, 2026-10-25) -- value in ReturnStmt.value.
            #   * `return self._apply_text_markup(_re.sub(fmt, colorize,
            #     ...))` (Lib/argparse.py:760 `_expand_help`) -- the re.sub
            #     call NESTED as an argument of another call, so no
            #     statement-value expr IS the re.sub call (measured in the
            #     dylib build: 5 formatters' colorize closures undeclared,
            #     the argparse TU skipped at gcc).
            for expr in _walk_ast(search_body):
                if not isinstance(expr, CallExpr):
                    continue
                func = expr.func
                # Canonical module behind the receiver spelling
                # (`import re as _re`): the emit-side `re.sub` arm keys
                # on the same resolution (emit_methods' `_canon_mod`),
                # so the flag and the arm must agree on aliases or the
                # use site writes `_mojo_cb_<lifted>` with no declaration
                # (measured on Lib/argparse.py's `_re.sub(fmt, colorize,
                # ...)` in the dylib build).
                _re_alias_mod = func.obj.name if isinstance(func, MemberExpr) and isinstance(func.obj, IdentExpr) else ''
                _re_entry = ctx.imported_symbols.get(_re_alias_mod) if isinstance(getattr(ctx, 'imported_symbols', None), dict) else None
                _is_re_recv = (_re_alias_mod == 're'
                               or (isinstance(_re_entry, dict)
                                   and _as_str(_re_entry.get('module') or '') == 're'))
                if (isinstance(func, MemberExpr)
                        and isinstance(func.obj, IdentExpr)
                        and _is_re_recv
                        and func.member == 'sub'
                        and len(expr.args) >= 2):
                    cb_arg = expr.args[1]
                    if isinstance(cb_arg, IdentExpr):
                        inner_map = ctx._all_closures.get(context_outer, {})
                        if cb_arg.name in inner_map:
                            inner_map[cb_arg.name].is_re_sub_callback = True
        _find_re_sub_callbacks(body, outer_name)

    for s in stmts:
        if isinstance(s, FunctionDef):
            s = _as_funcdef_node(s)   # real FunctionDef view: keeps `pname`/
            # `ptype` from `s.params` as `char *` so `outer_scope` is keyed
            # by the parameter NAME, not a boxed pointer — otherwise a
            # nested closure's `if v in enriched_scope` capture filter never
            # matches and every capture is silently dropped (`return add`
            # from a capturing closure came out a bare funcptr, no env).
            outer_scope: dict = {}
            for pname, ptype in s.params:
                _sh_ct = None
                if not _selfhost_fn_reassigns_method(s):
                    _hook = getattr(ctx, 'selfhost_param_ctype', None)
                    if _hook is not None:
                        # `_hook` is the module-level
                        # `_selfhost_gen_self_param_ctype(gen, pname, ptype,
                        # node)` — a NON-capturing function, so its stored
                        # value is a raw code pointer. Pass `ctx` explicitly
                        # (4 args): the previous 3-arg call site invoked a
                        # capturing nested `def` wrapper through
                        # `mojo_fnptr_call_3`, which jumped to the closure's
                        # DATA pointer and SIGBUS'd
                        # (^EXC_BAD_ACCESS at a heap address; repro:
                        # std/atomic/atomic.mojo).
                        _sh_ct = _hook(ctx, pname, ptype, s)
                outer_scope[pname] = _sh_ct or ctx._resolve_type(ptype)
                if _ann_absent(ptype) and not _sh_ct:
                    # An unannotated parameter's real type is what the
                    # use/call-site inference settled on, not the bare
                    # `int64_t` default: a closure capturing `p` stores it in
                    # its env under THIS type.
                    # Presence tests and typed views, not `.get(...)` chains: a
                    # miss is the boxed None word on the self-hosted path, and
                    # `_ip[pname]` on an untyped value indexed a LIST with the
                    # name (`mojo_list_get_int` crash on any program with a `def`).
                    _ipt = _as_dict(getattr(ctx, '_inferred_param_types', None) or {})
                    _sname = _as_str(s.name)
                    if _sname in _ipt:
                        _ipd = _as_dict(_ipt[_sname])
                        if pname in _ipd and _as_str(_ipd[pname]) != '':
                            outer_scope[pname] = _as_str(_ipd[pname])
            _saved_vt = dict(ctx.var_types)
            _var_update(ctx, outer_scope)
            for stmt in s.body:
                if isinstance(stmt, VarDecl) and not _ann_absent(stmt.type_ann):
                    t = _mojo_type(stmt.type_ann)
                    outer_scope[stmt.name] = t
                    _var_put(ctx, stmt.name, t)
                elif isinstance(stmt, AssignStmt) and isinstance(stmt.target, IdentExpr):
                    if stmt.target.name not in outer_scope:
                        t = ctx._quick_type(stmt.value)
                        outer_scope[stmt.target.name] = t
                        _var_put(ctx, stmt.target.name, t)
            ctx.var_types = _saved_vt
            _scan_for_closures(ctx, s.name, outer_scope, s.body)
        elif isinstance(s, StructDef):
            _moids = ctx._struct_method_overload_ids(s)
            # index walk, NOT `zip(s.methods, _moids)` — the zip 2-tuple
            # unpack boxes `_oid` on the self-hosted path, so `f"...{_oid}"`
            # emitted the (non-deterministic) POINTER of the empty-string
            # oid into every closure-env struct name for a non-overloaded
            # method (stage2-vs-stage3 idempotency failure).
            for _smi in range(len(s.methods)):
                method = _as_funcdef_node(s.methods[_smi])
                _oid = _as_str(_moids[_smi]) if _smi < len(_moids) else ''
                outer_name = f"{s.name}_{method.name}{_oid}"
                outer_scope = {s.name.lower(): f"{s.name} *"}  # struct instance
                for pname, ptype in method.params:
                    if pname == 'self':
                        outer_scope['self'] = f"{s.name} *"
                    else:
                        outer_scope[pname] = ctx._resolve_type(ptype)
                for _cp_name in ctx._method_threaded_comptime_params.get((s.name, method.name), {}).get(_oid, []):
                    outer_scope[_cp_name] = 'int64_t'
                _saved_vt = dict(ctx.var_types)
                _var_update(ctx, outer_scope)
                for stmt in method.body:
                    if isinstance(stmt, VarDecl) and not _ann_absent(stmt.type_ann):
                        t = _mojo_type(stmt.type_ann)
                        outer_scope[stmt.name] = t
                        _var_put(ctx, stmt.name, t)
                    elif isinstance(stmt, AssignStmt) and isinstance(stmt.target, IdentExpr):
                        if stmt.target.name not in outer_scope:
                            t = ctx._quick_type(stmt.value)
                            outer_scope[stmt.target.name] = t
                            _var_put(ctx, stmt.target.name, t)
                ctx.var_types = _saved_vt
                _scan_for_closures(ctx, outer_name, outer_scope, method.body)

    _changed = True
    while _changed:
        _changed = False
        # Index-walk both dict levels, NOT nested `.items()` 2-tuple
        # unpacks: the SECOND one boxes `_ci` itself on the self-hosted
        # path, so `_ci.env_struct = f"{_ci.lifted_name}_env"` below
        # wrote a garbage/degraded string onto a mis-typed handle —
        # a real `MOJO_NO_SHIM=1 --dump myinterpreter.py` corruption
        # (raw heap-garbage bytes in place of a closure-env struct name
        # in the generated .ci, a hard GCC parse failure). Mirrors the
        # closure-typedef-emission loops' identical fix.
        for _outer_name in sorted(list(ctx._all_closures)):
            # `_as_dict`: `ctx` is an untyped parameter, so `ctx._all_closures` has
            # no recorded value type on the self-hosted path and its subscript
            # was lowered as a LIST read (`mojo_list_get_int` with a string
            # index -- a SIGSEGV for any input containing a nested `def`).
            _inner_map = _as_dict(ctx._all_closures[_outer_name])
            for _inner_name in list(_inner_map):
                _ci = _inner_map[_inner_name]
                _sub_closures = ctx._all_closures.get(_ci.lifted_name, {})
                if not _sub_closures:
                    continue
                _ci_param_names: set = set()  # index, not unpack — tuple-boxing bug
                for _cipp in _ci.inner_def.params:
                    _ci_param_names.add(_as_str(_cipp[0]))
                _ci_local_assigns = set()
                for _bstmt in _ci.inner_def.body:
                    if isinstance(_bstmt, AssignStmt) and isinstance(_bstmt.target, IdentExpr):
                        _ci_local_assigns.add(_bstmt.target.name)
                _ci_own_vars = (_ci_param_names
                                | _declared_vars_body(_ci.inner_def.body)
                                | _ci_local_assigns)
                _ci_captures_dict = captures_dict(_ci.captures)
                for _sub_ci in _sub_closures.values():
                    for _sv, _st in _sub_ci.captures:
                        if _sv not in _ci_own_vars and _sv not in _ci_captures_dict:
                            _ci.captures.append((_sv, _st))
                            _ci_captures_dict[_sv] = _st
                            if not _ci.env_struct:
                                _ci.env_struct = f"{_ci.lifted_name}_env"
                            _changed = True
                        # BY-REFERENCE-ness has to be propagated with the
                        # capture, not just the name. A grandchild closure
                        # that reassigns a `nonlocal`/`{mut}` name holds a
                        # POINTER to the owner's box (`mut_names` widens
                        # the env field to `T *`); if the INTERMEDIATE
                        # closure captured the same name by value, its env
                        # field is a plain `T` and the grandchild's seeding
                        # became `_env_grandchild->x = _env->x;` — an
                        # `int64_t` stored into an `int64_t *` field, a
                        # hard GCC `-Wint-conversion` error (the exact
                        # failure `Tools/wasm/wasi/__main__.py`'s
                        # `subdir` -> `decorator` -> `wrapper` chain hit).
                        # With the name in the parent's `mut_names` too,
                        # every level in the chain shares the ONE box the
                        # owner allocated, which is Python's cell model.
                        #
                        # The propagated set is intersected with the
                        # parent's own captures: `mut_names` is only ever
                        # read as `name in ci.mut_names` alongside a
                        # `name in ci.captures` check (the env-struct
                        # field emission, the seeding in
                        # `_gen_stmt_FunctionDef`, the `_mutptr_` preload
                        # in `_gen_lifted_closure`, and
                        # `_seed_mut_captured_local_types`), so a name the
                        # parent does not capture has no meaning there
                        # and must not linger in the set.
                        if (_sv in _sub_ci.mut_names
                                and _sv in _ci_captures_dict
                                and _sv not in _ci.mut_names):
                            _ci.mut_names = frozenset(
                                list(_ci.mut_names) + [_sv])
                            _changed = True

    return ctx._all_closures


def _is_closure_factory_with_nonlocal(inner):
    """If inner is a closure factory returning a closure with nonlocal, 
    lifting would be wrong - let backend handle (and refuse)."""
    try:
        if not getattr(inner, 'body', None):
            return False
        if not isinstance(inner.body[-1], ReturnStmt):
            return False
        ret = inner.body[-1].value
        if not isinstance(ret, IdentExpr):
            return False
        pre = inner.body[:-1]
        # find nested function being returned
        from . import types as gimple_ctypes
        import mojo.middle.exprtypes as gimple_exprtypes
        nested = [n for n in gimple_exprtypes._walk_ast(pre)
                  if isinstance(n, gimple_ctypes.FunctionDef)]
        if len(nested) != 1 or nested[0].name != ret.name:
            return False
        C = nested[0]
        # check for nonlocal in C
        for x in gimple_exprtypes._walk_own_body(C.body):
            if isinstance(x, gimple_ctypes.NonlocalStmt):
                return True
    except Exception:
        pass
    return False
