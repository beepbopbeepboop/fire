"""Phase 3 GROUNDWORK ONLY (doc/OWNERSHIP_MODEL.md) — identifies, per
function, which local container bindings are PROVABLY that function's
sole, permanent owner for their entire lifetime: candidates for a future
`mojo_*_free` call at every point the binding is still live at function
exit.

This module does NOT touch codegen, and nothing calls it from `fire.py`'s
build pipeline. It is a pure analysis/reporting layer, deliberately kept
separate from actually emitting any free — see doc/OWNERSHIP_MODEL.md's
"Codegen integration in general" cross-cutting section for why that's a
distinct, later step, and its "Effort and risk, honestly" section for why
Phase 3 is where a WRONG answer stops being a cosmetic bug (a missed free
is just today's existing leak, unchanged) and starts being memory
corruption (a wrong free is a double-free/use-after-free). Every rule
below exists to rule out a SPECIFIC corruption shape, not to maximize how
much it finds — this is deliberately a low-recall, zero-(intended)-false-
positive analysis, same discipline as ownership_check.py's Phases 1-2.

A local `x` is a DESTROY CANDIDATE only if ALL of the following hold,
checked over the whole function body (not flow-sensitively — see "Known
simplifications" below):

  1. Every assignment to `x` (there must be at least one) has a container-
     constructor RHS (`{}`, `[]`, `{1, 2}`, or a bare `dict()`/`list()`/
     `set()` call) — never a bare-name RHS (`x = y`), which would make `x`
     an ALIAS of whatever `y` already owns, not a fresh allocation. This
     is the single most important rule: aliasing is exactly how the
     existing `mojo_dict_clear` double-free war story
     (`runtime/fire_runtime.c:2441-2449`, cited in doc/OWNERSHIP_MODEL.md)
     happened, and this analysis must not reproduce that class of bug.
  2. `x` is assigned EXACTLY ONCE, statically, in the whole function.
     (Multiple constructor-assignments to the same name, e.g. inside a
     loop or across branches, would need real per-assignment lifetime
     tracking to free correctly between them — not attempted here.)
  3. `x` is never returned (a returned value's ownership transfers to the
     caller — freeing it here would hand back a dangling pointer).
  4. `x` is never `^`-transferred (an actual move — same reasoning as 3).
  5. `x` is never assigned to anything else (`y = x`, `self.field = x`,
     appended into another container, etc.) — any of these could make
     another binding believe it shares ownership.
  6. `x` never appears as a call ARGUMENT (positional or keyword) unless
     the call is PROVABLY non-retaining:
- a small whitelisted builtin known not to store its argument
       beyond the call (`len`, `print`, `str`, `repr`, `bool`, `hash`,
       `id` — read the value, never keep it), or
     - a call this module can resolve (same narrow resolver as Phase 2:
       a bare-name free function, or `self.method(...)`) whose matching
       parameter is PROVABLY non-escaping, decided from the CALLEE'S OWN
       BODY by `_summarize_params` — not from a `read` convention keyword.
       In real Mojo a `read` parameter cannot be stored, but this compiler
       lowers a copy (`var y = param`) as the SAME pointer, so a callee that
       copied its `read` parameter into a field would leave the caller's
       container aliased (see `_summarize_params`'s docstring for the real
       crash that motivated this). An unresolved call, or a resolved one whose
       matching parameter may escape, downgrades `x` — being used only via ITS
       OWN methods (`x.append(...)`, `x["k"] = v`) is fine and does NOT count as
       a call-argument use, since `x` there is the method's receiver (`.obj`),
       not one of `args`/`kwargs`.
  7. `x` never appears inside a nested `def`/`LambdaExpr` in the same
     function (a possible closure capture) — conservative exclusion,
     since this module (like ownership_check.py's Phase 1) does not
     analyze closures.
     Deliberately still blanket, even though the parser now records an
     explicit capture list (`FunctionDef.captures` /
     `has_capture_list`) that would in principle say exactly which names
     a nested scope can capture. `_nested_capture_names` already computes
     that set and `analyze_returns_fresh` uses it, so the information
     exists — but this rule rests on the module's core soundness default
     ("a bare IdentExpr reached through generic recursion always
     disqualifies that name... if a future change needs a new safe
     pattern, it must be added as its own branch here, never by weakening
     the default"), and rule 7 has no such branch. Narrowing it would buy
     recall on a rare shape (a nested def rebinding a name that is also
     an enclosing container candidate) at the cost of the one failure
     mode this analysis is built to have none of: a wrong free. Left
     alone deliberately, not overlooked.
  8. `x` is never the target of `del`.

Known simplifications (by design, matching ownership_check.py's own
documented tradeoffs):
  - Not flow-sensitive: rule 1/2 requires a single static assignment
    covering the WHOLE function, so a loop-body-scoped container (like
    the `leak_check.mojo` repro in `bugs/CODEGEN_container_no_
    deallocation_unbounded_growth.md`, which assigns fresh inside a
    `for` loop) is intentionally NOT a candidate under this v0 — real
    per-iteration freeing needs the loop-scoped, flow-sensitive treatment
    doc/OWNERSHIP_MODEL.md's Phase 3 section describes, not this
    simplified whole-function static check. This module is groundwork,
    not the finished Phase 3.
  - Ignores Phase 1's flow-sensitive move state entirely for simplicity:
    if `x` is EVER `^`-transferred anywhere in the function (rule 4), it
    is excluded as a candidate outright, even on paths where the transfer
    doesn't happen. A full implementation would reuse Phase 1's per-path
    "moved"/"maybe_moved" state to free `x` only on the paths where it
    wasn't moved.
  - NOT a definite-assignment analysis: "assigned exactly once, statically"
    counts a SINGLE `AssignStmt` node textually, which by itself says
    nothing about whether every path to a free point actually executed
    it (e.g. `if cond: x = {}` with nothing in the `else`, then `x` used
    after the `if`, on the path where `cond` was false). Freeing an
    uninitialized/never-constructed binding would read garbage as a
    pointer and corrupt memory, not just leak — so rules 1-8's escape
    analysis is composed with a SEPARATE definite-assignment pass
    (`_definitely_assigned`, run at the end of `analyze_function`) that
    intersects "assigned on this path" across every branch/loop/try arm
    and only keeps a candidate that's assigned on EVERY path reaching
    EVERY point the function can exit. `raise` is deliberately NOT treated
    as a function-exit point for this purpose — the exception-unwinding
    gap (a `longjmp` skips any inserted free entirely) is a separate,
    still-unresolved problem covered in the cross-cutting section below,
    not something this module can paper over.
"""

import dataclasses
import fire_compiler as N
from fire_compiler import is_fstring_literal
from fire_compiler import _as_ident_node, _as_member_node, _as_callexpr_node, _as_set
from ownership_check import _terminates, _block_terminates


# `str` is deliberately NOT here. For a container it builds a new string, but for
# a string it is the identity (`x = str(s)` lowers to `x = s`), so a call on a
# name that might be a string can return its own argument: an alias. The rest
# either return a number or a freshly built string.
_NONRETAINING_BUILTINS = {'len', 'print', 'repr', 'bool', 'hash', 'id'}

# Binary operators whose result is a NEW value (a concatenation, a repeat, a
# formatted string, a bool): the operands are read, never handed on. Comparisons
# with a single `==`/`<`/... parse as a plain BinaryOp, not a CompareChain.
# `and`/`or` are deliberately absent: their result IS one of their operands.
_READ_ONLY_BINOPS = ('+', '*', '%', '==', '!=', '<', '>', '<=', '>=')


def _as_str(x: str) -> str:
    """Identity, but with an explicitly `str`-annotated PARAMETER and
    return type — force a call site to coerce a dynamically-typed value
    (e.g. `stmt.target.name`, a `.name` field read off an untyped `stmt`
    parameter via runtime dynamic dispatch) to a real `char *` BEFORE it
    reaches a call that can't do that coercion itself.

    LOAD-BEARING, not a style nicety: a *builtin* method call like `set.
    add(x)`/`dict.get(x)` decides str-vs-int purely from `x`'s own
    inferred STATIC type at that exact call site (gimple_gen_methods.py),
    with no parameter annotation of its own to force a coercion — unlike
    a call into one of THIS module's own functions/methods, which DOES
    coerce its argument because ITS parameter is explicitly annotated
    (confirmed via a real, minimal test: `facts.note(stmt.name)` with
    `note(self, key: str)` correctly emits `mojo_set_add_str`, but
    `assigned.add(stmt.target.name)` — no intervening annotated
    parameter — emits `mojo_set_add_int`, silently storing a real string
    under the WRONG runtime hash scheme). Route any dynamically-typed
    field through `_as_str(...)` before handing it to a builtin
    container method, and the call boundary this function's OWN
    annotated parameter/return provides supplies the coercion the
    builtin method can't."""
    return x


def _set_view(x: set) -> set:
    """Set-typed twin of `_as_str`: identity in CPython, but an explicitly
    `set`-annotated parameter/return so a value read out of an untyped
    `list` (whose elements the self-hosted backend otherwise erases to
    `int64_t`) is recovered as a real `MojoSet *` BEFORE an operator
    inspects it. `_intersect_all` needs exactly this: `sets[0] & sets[i]`
    on `int64_t` elements emits a BITWISE AND of the two pointers
    (`_t9 & _t11` in the generated C — every set here is a heap pointer, so
    that is silent garbage, not a flagged type error), which then reached
    `mojo_set_update` as a bogus `MojoSet *` and heap-overflowed. Routing
    each element through `_set_view` makes `&` lower to
    `mojo_set_intersection` as intended."""
    return x


def _is_node(x):
    return dataclasses.is_dataclass(x) and not isinstance(x, type)


def _is_constructor_expr(node):
    if isinstance(node, (N.DictExpr, N.ListExpr, N.SetExpr)):
        return True
    if (isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr)
            and node.func.name in ('dict', 'list', 'set')):
        return True
    # `List[T]()` / `Dict[K, V]()` / `Set[T]()` with nothing in the parentheses:
    # the typed spelling of an empty container, lowered to a brand-new one.
    if (isinstance(node, N.CallExpr) and isinstance(node.func, N.SubscriptExpr)
            and isinstance(node.func.obj, N.IdentExpr)
            and _as_str(node.func.obj.name) in ('List', 'Dict', 'Set')
            and not node.args and len(node.kwargs or []) == 0):
        return True
    return False


def _is_fresh_string_expr(node) -> bool:
    """True iff `node` is an EXPRESSION whose value is a brand-new heap
    allocation the receiver/caller can never name — so a callee that returns it
    hands its caller sole ownership, exactly as `analyze_returns_fresh` already
    concludes for a container display.

    Every form here was read in the lowering, not inferred from a type:
      - `a + b` — `mojo_str_cat` always copies (doc/MEMORY.html §4.2), and on
        a list the same spelling is `mojo_list_concat`, a fresh list. Either
        way the result is not an alias of an operand. A non-container `+` (two
        ints) is an `int64_t`, which the declaration gate never frees, so
        accepting it is inert rather than wrong.
      - an f-string — its accumulator is built by `_emit_str_cat` and is fresh
        by the same argument.
      - `s[a:b]` — `mojo_cstr_slice` is on the runtime's fresh-string list and
        `mojo_list_slice` on its fresh-container one.

    Deliberately NOT accepted, each because it can return its own argument and a
    `free()` of that is a crash: `str(s)`/`String(s)` (the identity for a
    string — emit_calls.py's `fname_raw == 'str'` branch returns `ev`
    unchanged), a bare string method call (the receiver rules in
    `receiver_results_consumed` decide those, per call site, and the receiver
    may not even be a string), and any other call (whether it is fresh is
    exactly the question being asked)."""
    # `is_fstring_literal(node)` as well as the (never-constructed, see its
    # own definition) `TstringLiteral`: an f-string is a plain `StringLiteral`
    # whose value keeps its `f` prefix and quotes, so without this an
    # interpolated string read as a CONSTANT here and the name that holds it
    # was never credited with owning anything.
    if isinstance(node, (N.TstringLiteral, N.SliceExpr)) or is_fstring_literal(node):
        return True
    if isinstance(node, N.BinaryOp) and node.op == '+':
        return True
    return _is_string_percent_expr(node)


def _provably_str_expr(node, str_params, str_locals=None, recv_struct=None, str_fields=None) -> bool:
    """True iff `node`'s value is certainly a string, proved syntactically:
    a parameter annotated `str`/`char *` (`str_params`), a local every one of
    whose bindings was itself provably string (`str_locals`, name -> bool,
    built by `_census_str_locals`), a plain string literal, a slice or `+` of
    provably-string operands (both sides), an f-string, or a member of a
    receiver whose struct is known (`recv_struct`: receiver name -> struct
    name) and whose field is proven string-typed for that struct
    (`str_fields`: struct name -> proven-string field names, built by
    infra_infer._build_str_field_table from EVERY store in the struct)."""
    if node is None:
        return False
    if isinstance(node, N.IdentExpr):
        _nm = _as_str(node.name)
        # A recorded local binding governs over the parameter fact: a
        # parameter REBOUND by a non-string assignment is no longer the
        # annotated parameter's value (the census records that binding).
        if str_locals is not None and _nm in str_locals:
            return bool(str_locals[_nm])
        return _nm in str_params
    if isinstance(node, N.StringLiteral):
        return not getattr(node, 'is_bytes', False)
    if isinstance(node, N.SliceExpr):
        return _provably_str_expr(node.obj, str_params, str_locals, recv_struct, str_fields)
    if isinstance(node, N.BinaryOp) and node.op == '+':
        return (_provably_str_expr(node.left, str_params, str_locals, recv_struct, str_fields)
                and _provably_str_expr(node.right, str_params, str_locals, recv_struct, str_fields))
    if isinstance(node, N.MemberExpr) and recv_struct is not None and str_fields is not None:
        if isinstance(node.obj, N.IdentExpr):
            _rn = _as_str(node.obj.name)
            if _rn in recv_struct:
                _sn = _as_str(recv_struct[_rn])
                if _sn in str_fields:
                    _sf = str_fields[_sn]
                    return _as_str(node.member) in _sf
        return False
    return is_fstring_literal(node)


def _is_fresh_bytes_expr(node, str_params, funcs, str_locals=None, recv_struct=None, str_fields=None) -> bool:
    """True iff `node`'s value is a brand-new MojoBytes allocation by
    construction, so a callee returning it hands the caller sole ownership:

      - `bytes(...)` / `bytearray(...)` -- every lowering arm of
        `_lc_bytes_ctor`/`_lc_bytearray_ctor` allocates (`mojo_bytes_empty`/
        `_zeros` are fresh `mojo_bytes_alloc` calls; copy/from_str/from_list/
        memoryview_tobytes likewise; bytearray then marks that allocation).
        Declined when the module defines its own `bytes`/`bytearray`
        (`funcs` knows it), where the call may be the user's function.
      - `<provably-str>.encode(...)` -- the char* lowering is
        `mojo_bytes_from_str`, always an allocation. The receiver bound is
        load-bearing: on a bytes receiver the lowering returns the receiver
        itself (measured: `b.encode()` -> `return b;`), and on a user struct
        it is the struct's own method, which may return stored storage --
        both would make a caller's free a use-after-free.
      - a `b"..."` literal -- its one lowering builds `mojo_bytes_new_lit`
        at the literal site, a fresh allocation per evaluation (unlike a
        plain string literal, which is pooled and never credited here).
    """
    if isinstance(node, N.StringLiteral):
        return bool(getattr(node, 'is_bytes', False))
    if not isinstance(node, N.CallExpr):
        return False
    if isinstance(node.func, N.IdentExpr):
        _nm = _as_str(node.func.name)
        if _nm in ('bytes', 'bytearray'):
            if funcs and _nm in funcs:
                return False
            return True
        return False
    if (isinstance(node.func, N.MemberExpr)
            and _as_str(node.func.member) == 'encode'):
        return _provably_str_expr(node.func.obj, str_params, str_locals, recv_struct, str_fields)
    return False


def _is_fresh_returning_call(node, funcs, methods, structs, chain: list, str_fields=None,
                             proved: dict = None) -> bool:
    """True iff `node` is a call to a plain identifier-named function in the
    `funcs` table that `_analyze_returns_fresh` itself proves fresh-returning
    (every path returning a display / fresh-string / fresh-bytes value, or
    itself only such transitive calls).

    Transitivity is the whole point: a wrapper `def mk2(s): return mk(s)`
    hands its caller exactly the brand-new container `mk` built, so crediting
    `mk2` (and freeing its result at read-once consumers) is as sound as
    crediting `mk` -- and declining it leaked the temp per call (measured:
    the direct, local-bound and two-hop shapes all declined before this).

    Bounds, each load-bearing:
      - identifier callees only, looked up in `funcs` by PRESENCE test +
        indexed read (an untyped `.get()` miss is the truthy None box in the
        compiled compiler -- this module's standing trap). A method call
        declines: which body runs depends on the receiver's type, which this
        analysis does not prove here.
      - a callee already on `chain` (the names `_analyze_returns_fresh` is
        currently proving, innermost last) declines, so direct and mutual
        recursion terminate as "not proven" instead of recursing forever;
      - the chain is capped at 4 names (`_summarize_params` caps its own
        chain at 2 the same way, and the two chains are threaded through
        each other -- see `_summarize_params`): deeper wrapper chains
        simply leak.
      - the callee must pass the FULL analysis, so this module's existing
        refusals carry across the hop untouched: async/generator/decorated
        callees, a path falling off the end or returning None/a parameter/
        a field, and a closure capturing the returned local all decline the
        wrapper too. An identity callee (`return l`) therefore launders
        nothing.

    `proved` caches the callee's verdict ('1' or '0'), and
    `_summarize_params` its summaries, for one pass over one
    `funcs`/`structs` table. The analysis starts from fresh facts, so the
    verdict depends only on the callee and on the chain -- and of the chain
    only on which names it holds and how long it is, which is the key.
    Without it every assignment from a call re-analysed the callee, and every
    call site inside that re-analysed the next one: exponential in the chain
    depth (mojo/middle/comptime.py took four minutes here).
    """
    if not isinstance(node, N.CallExpr):
        return False
    if not isinstance(node.func, N.IdentExpr):
        return False
    _nm = _as_str(node.func.name)
    if _nm == '' or _nm in chain or len(chain) >= 4:
        return False
    if not funcs or _nm not in funcs:
        return False
    _callee = funcs[_nm]
    if proved is None:
        return _analyze_returns_fresh(_callee, funcs, methods, structs, chain, str_fields)
    # `str_fields` is either the pass's table or empty (a summary scan's), and
    # the two can prove different things about an `.encode()`.
    _key = ('F|' + _nm + '|' + ('1' if str_fields else '0') + '|' + str(len(chain)) + '|'
            + '|'.join(sorted(chain)))
    if _key in proved:
        return proved[_key] == '1'
    _fresh = _analyze_returns_fresh(_callee, funcs, methods, structs, chain, str_fields, proved)
    proved[_key] = '1' if _fresh else '0'
    return _fresh


def _target_ident_names(tgt, out: list) -> None:
    """Append every plain name `tgt` binds (identifier, or tuple/list of
    them) to `out`. A subscript/member target binds no name. ForStmt and
    Generator targets arrive as TEXT (`'t'`, `'(a, b)'`), so a string target
    is split on commas after stripping the brackets."""
    if isinstance(tgt, str):
        _s = tgt.strip()
        if _s[:1] in ('(', '['):
            _s = _s[1:]
        if _s[-1:] in (')', ']'):
            _s = _s[:-1]
        for _part in _s.split(','):
            _pn = _part.strip().lstrip('*')
            if _pn != '':
                out.append(_pn)
    elif isinstance(tgt, N.IdentExpr):
        out.append(_as_str(tgt.name))
    elif isinstance(tgt, (N.TupleExpr, N.ListExpr)):
        for _e in tgt.elements:
            _target_ident_names(_e, out)


def _collect_ident_names(node, out: list) -> None:
    """Append the name of every IdentExpr under `node` to `out` (generic
    walk; used only to POISON names found in match patterns)."""
    if isinstance(node, (list, tuple)):
        for _item in node:
            _collect_ident_names(_item, out)
        return
    if not _is_node(node):
        return
    if isinstance(node, N.IdentExpr):
        out.append(_as_str(node.name))
        return
    for _f in dataclasses.fields(node):
        _collect_ident_names(getattr(node, _f.name), out)


def _census_note(facts: _FuncFacts, name: str, proven: bool) -> None:
    """Record one binding of `name` in the str-local census: True only while
    EVERY binding recorded so far was proven string (presence + indexed
    read, never `.get()` -- this module's standing trap)."""
    if name == '':
        return
    _prev = True
    if name in facts.str_locals:
        _prev = bool(facts.str_locals[name])
    facts.str_locals[name] = _prev and proven


def _census_note_target(facts: _FuncFacts, tgt, rhs, ann_str: bool) -> None:
    """Record the binding(s) of an assign/var target. A plain identifier is
    proven iff its annotation is string-typed or its RHS is provably string
    against the facts recorded SO FAR (the walk is sequential, so a name
    proven only by a later assignment declines -- safe); a tuple target is
    proven elementwise against a tuple RHS of the same length, and poisoned
    in every other shape."""
    if isinstance(tgt, str):
        _proven0 = ann_str or _provably_str_expr(rhs, facts.str_params, facts.str_locals, facts.recv_struct, facts.str_fields)
        _census_note(facts, tgt, _proven0)
        return
    if isinstance(tgt, N.IdentExpr):
        _proven = ann_str or _provably_str_expr(rhs, facts.str_params, facts.str_locals, facts.recv_struct, facts.str_fields)
        _census_note(facts, _as_str(tgt.name), _proven)
        return
    if isinstance(tgt, (N.TupleExpr, N.ListExpr)) and isinstance(rhs, (N.TupleExpr, N.ListExpr)) \
            and len(tgt.elements) == len(rhs.elements):
        for _ei in range(len(tgt.elements)):
            _census_note_target(facts, tgt.elements[_ei], rhs.elements[_ei], False)
        return
    _names: list = []
    _target_ident_names(tgt, _names)
    for _nm in _names:
        _census_note(facts, _nm, False)


def _census_walk(node, facts: _FuncFacts) -> None:
    """Sequential whole-body census of every binding form, for
    `analyze_returns_fresh`'s encode() receivers (a20n463). Each binding is
    recorded in `facts.str_locals` (see `_census_note`); forms whose RHS
    cannot be proven string here -- for/comprehension/except/with targets,
    walrus, augmented assigns, tuple unpacks of a non-tuple RHS, imports,
    `del`, globals, match-pattern captures, and nested-scope names (whose
    bodies are NOT walked: an inner assignment must never credit an outer
    name) -- record False. Declining is the only failure mode; a recorded
    True means every binding the walk reached was provably string at the
    point it was recorded."""
    if isinstance(node, (list, tuple)):
        for _item in node:
            _census_walk(_item, facts)
        return
    if not _is_node(node):
        return
    if isinstance(node, N.FunctionDef):
        _census_note(facts, _as_str(node.name), False)
        for _pn, _pa in (node.params or []):
            _census_note(facts, _as_str(_pn).lstrip('*'), False)
        for _f in dataclasses.fields(node):
            if _f.name != 'body':
                _census_walk(getattr(node, _f.name), facts)
        return
    if isinstance(node, N.LambdaExpr):
        for _p in (node.params or []):
            if isinstance(_p, str):
                _census_note(facts, _p.lstrip('*'), False)
            elif isinstance(_p, (list, tuple)) and len(_p) > 0:
                _census_note(facts, _as_str(_p[0]).lstrip('*'), False)
        for _f in dataclasses.fields(node):
            if _f.name != 'body':
                _census_walk(getattr(node, _f.name), facts)
        return
    if isinstance(node, N.VarDecl):
        _ann_str = node.type_ann in ('str', 'char *')
        _census_note_target(facts, N.IdentExpr(name=node.name), node.value, _ann_str)
        if isinstance(node.type_ann, str) and node.type_ann != '':
            _cn = _as_str(node.name)
            if _cn in facts.recv_struct and facts.recv_struct[_cn] != node.type_ann:
                facts.recv_struct[_cn] = ''
            elif _cn not in facts.recv_struct:
                facts.recv_struct[_cn] = node.type_ann
        _census_walk(node.value, facts)
        return
    if isinstance(node, N.AssignStmt):
        _ann_str = getattr(node, 'type_ann', None) in ('str', 'char *')
        _census_note_target(facts, node.target, node.value, _ann_str)
        if _ann_str and isinstance(node.target, N.IdentExpr):
            _cn2 = _as_str(node.target.name)
            _ta = _as_str(getattr(node, 'type_ann', ''))
            if _cn2 in facts.recv_struct and facts.recv_struct[_cn2] != _ta:
                facts.recv_struct[_cn2] = ''
            elif _cn2 not in facts.recv_struct:
                facts.recv_struct[_cn2] = _ta
        _census_walk(node.value, facts)
        _census_walk(node.target, facts)
        return
    if isinstance(node, (N.ForStmt, N.ComptimeForStmt)):
        _names2: list = []
        _target_ident_names(node.target, _names2)
        for _nm2 in _names2:
            _census_note(facts, _nm2, False)
        _census_walk(node.iterable, facts)
        _census_walk(node.body, facts)
        _census_walk(getattr(node, 'else_body', None), facts)
        return
    if isinstance(node, N.Generator):
        _names3: list = []
        _target_ident_names(node.target, _names3)
        for _nm3 in _names3:
            _census_note(facts, _nm3, False)
        _census_walk(node.iterable, facts)
        _census_walk(node.conditions, facts)
        return
    if isinstance(node, N.ExceptHandler):
        _hn = getattr(node, 'name', None)
        if isinstance(_hn, str):
            _census_note(facts, _hn, False)
        elif isinstance(_hn, N.IdentExpr):
            _census_note(facts, _as_str(_hn.name), False)
        _census_walk(node.body, facts)
        _census_walk(node.exc_type, facts)
        return
    if isinstance(node, N.WithItem):
        _al = getattr(node, 'alias', None)
        if isinstance(_al, str):
            _census_note(facts, _al, False)
        elif isinstance(_al, N.IdentExpr):
            _census_note(facts, _as_str(_al.name), False)
        _census_walk(node.expr, facts)
        return
    if isinstance(node, N.WalrusExpr):
        _census_note(facts, _as_str(node.name), False)
        _census_walk(node.value, facts)
        return
    if isinstance(node, N.AugAssignStmt):
        _names4: list = []
        _target_ident_names(node.target, _names4)
        for _nm4 in _names4:
            _census_note(facts, _nm4, False)
        _census_walk(node.value, facts)
        return
    if isinstance(node, N.MatchCase):
        _pats: list = []
        _collect_ident_names(getattr(node, 'patterns', None), _pats)
        for _pn2 in _pats:
            _census_note(facts, _pn2, False)
        _census_walk(node.body, facts)
        _census_walk(getattr(node, 'guard', None), facts)
        return
    if isinstance(node, N.ImportStmt):
        _im = getattr(node, 'alias', None)
        if not (isinstance(_im, str) and _im != ''):
            _im = _as_str(getattr(node, 'module', '')).split('.')[0]
        _census_note(facts, _as_str(_im), False)
        return
    if isinstance(node, N.FromImportStmt):
        for _src in (getattr(node, 'name_alias_strs', None) or [], getattr(node, 'names', None) or []):
            for _ent in _src:
                if isinstance(_ent, str):
                    _toks = _ent.replace(',', ' ').split()
                    if _toks:
                        _census_note(facts, _toks[-1], False)
        return
    if isinstance(node, (N.GlobalStmt, N.NonlocalStmt)):
        for _gn in (node.names or []):
            _census_note(facts, _as_str(_gn), False)
        return
    if isinstance(node, N.DelStmt):
        for _dt in (node.targets or []):
            _dnames: list = []
            _target_ident_names(_dt, _dnames)
            for _dnm in _dnames:
                _census_note(facts, _dnm, False)
        return
    if isinstance(node, N.ComptimeVarStmt):
        _tgt5 = getattr(node, 'target', None)
        _census_note_target(facts, _tgt5, getattr(node, 'value', None),
                            getattr(node, 'type_ann', None) in ('str', 'char *'))
        _census_walk(getattr(node, 'value', None), facts)
        return
    if isinstance(node, N.StructDef):
        _census_note(facts, _as_str(node.name), False)
        for _f2 in dataclasses.fields(node):
            if _f2.name not in ('methods', 'nested_structs'):
                _census_walk(getattr(node, _f2.name), facts)
        return
    for _f3 in dataclasses.fields(node):
        _census_walk(getattr(node, _f3.name), facts)


def _census_str_locals(body, facts: _FuncFacts) -> None:
    """Run `_census_walk` over a function body (see its docstring)."""
    _census_walk(body, facts)


def _find_assign_rhs(node, name: str):
    """The RHS of the (single, per the caller's assign-count gate) plain
    `name = ...` / `var name = ...` binding under `node`, else None. Nested
    scopes are not entered. Used only to collect definite-assignment needs
    for a bare-returned local's encode() receiver."""
    if isinstance(node, (list, tuple)):
        for _item in node:
            _r = _find_assign_rhs(_item, name)
            if _r is not None:
                return _r
        return None
    if not _is_node(node):
        return None
    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        return None
    if isinstance(node, N.VarDecl) and _as_str(node.name) == name:
        return node.value
    if isinstance(node, N.AssignStmt) and isinstance(node.target, N.IdentExpr) \
            and _as_str(node.target.name) == name:
        return node.value
    for _f in dataclasses.fields(node):
        _r2 = _find_assign_rhs(getattr(node, _f.name), name)
        if _r2 is not None:
            return _r2
    return None


def _encode_receiver_names(node, facts: _FuncFacts, out: set) -> None:
    """Collect the local names an encode() receiver expression reads through
    the shapes `_provably_str_expr` credits (identifier, slice, `+`, member
    root): those locals must be definitely assigned wherever the encode()
    runs, exactly like a bare-returned local. Parameters are excluded by
    the caller."""
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr) \
            and _as_str(node.func.member) == 'encode':
        _encode_receiver_names(node.func.obj, facts, out)
        return
    if isinstance(node, N.SliceExpr):
        _encode_receiver_names(node.obj, facts, out)
        return
    if isinstance(node, N.BinaryOp) and node.op == '+':
        _encode_receiver_names(node.left, facts, out)
        _encode_receiver_names(node.right, facts, out)
        return
    if isinstance(node, N.MemberExpr):
        _root = node
        while isinstance(_root, N.MemberExpr):
            _root = _root.obj
        if isinstance(_root, N.IdentExpr):
            out.add(_as_str(_root.name))
        return
    if isinstance(node, N.IdentExpr):
        out.add(_as_str(node.name))


def _is_maybe_fresh_expr(node) -> bool:
    """A right-hand side that MAY build a brand-new container the assigned name
    would solely own: a call (a runtime function such as `.split()`/`.keys()`,
    or a user function), a slice, a comprehension, or a `+` (list concat).
    "May" is the point — the analysis cannot tell `x = s.split(" ")` (a fresh
    list) from `x = self.items` reached through a call (a stored one). It
    credits the name as a candidate, and CODEGEN, which knows what the value
    really is, keeps ownership only when it can prove the value fresh at the
    declaration (emit_infra.maybe_push_owned_local); otherwise the name is
    dropped from the candidates right there."""
    if isinstance(node, (N.CallExpr, N.SliceExpr, N.Comprehension,
                         N.TstringLiteral)) or is_fstring_literal(node):
        return True
    if isinstance(node, N.BinaryOp) and node.op == '+':
        return True
    return _is_string_percent_expr(node)


def _is_string_percent_expr(node) -> bool:
    """`'%s' % xs` -- the one `%` that builds a fresh STRING.

    `%` is two operations in Python and the AST does not say which: string
    interpolation when the left operand is a string, numeric modulo otherwise
    (`5 % 2`). Only the first allocates, and only the first may be freed, so
    the left operand has to be a string LITERAL to answer it from the AST
    alone -- which is what the codegen's own `_lower_percent` does too (it
    returns None, and the caller falls through to integer modulo, for every
    shape it cannot prove).

    Without this arm `s = '%s' % xs` was not credited with owning its value,
    so a container on the right leaked its repr buffer once per iteration:
    measured 12.8 B/iteration, flat over a 4x range. `%d` of a container is
    impossible, so the container case is `%s`/`%r` and both are covered by
    the same left-operand test.
    """
    if not isinstance(node, N.BinaryOp) or node.op != '%':
        return False
    return isinstance(node.left, N.StringLiteral)


class _FuncFacts:
    """Accumulated, whole-function facts about every plain-identifier local
    — see module docstring for exactly what each disqualifies."""

    def __init__(self):
        self.assign_count: dict[str, int] = {}       # name -> int
        self.all_ctor_assigns: dict[str, bool] = {}  # name -> bool (True until proven False)
        self.disqualified = set()    # names ruled out by rules 3-8
        # Callee parameter summaries (see `_summarize_params`): memo maps a
        # callee's name to the '|'-joined names of its non-escaping
        # parameters (a string, not a set, on purpose — a set read out of a
        # dict value is the self-hosting trap this module documents
        # elsewhere); `visiting` is the chain of callees being summarised
        # right now, so a recursive call is treated as escaping.
        self.memo = {}
        self.visiting = []
        # analyze_returns_fresh scans a callee with a bare `return name` allowed
        # (recorded, not an escape) and needs to know which names were built
        # ONLY by container displays, not merely by "maybe fresh" calls.
        self.allow_return = False
        self.all_display: dict[str, bool] = {}       # name -> bool: every assignment a display
        # Str-annotated parameter names of the function under analysis
        # (analyze_returns_fresh only; empty for every other scan, which
        # leaves `_is_fresh_bytes_expr` declining encode() receivers).
        self.str_params = set()
        # Binding census for `analyze_returns_fresh` (a20n463): `str_locals`
        # maps a local name to True iff EVERY binding of it the census walk
        # found was provably string when recorded (any binding form the
        # census cannot prove -- a for/comprehension/except/walrus/import
        # target, a tuple unpack, an augmented assign -- records False, and
        # False is sticky). `recv_struct` maps a receiver name to its struct
        # name (from a parameter annotation, a `Struct(...)` prescan bind, or
        # a `var x: Struct` annotation) for member-receiver `encode()` proofs;
        # `str_fields` maps a struct name to its proven-string field names.
        # All three stay empty outside an `analyze_returns_fresh` scan, which
        # leaves every encode() receiver but a parameter's declined there.
        self.str_locals: dict[str, bool] = {}
        self.recv_struct: dict[str, str] = {}
        self.str_fields: dict = {}
        # The pass's verdict cache (see `_is_fresh_returning_call`), or None.
        self.proved = None
        # Chain of `analyze_returns_fresh` callees currently being proved
        # fresh for THIS function (names, innermost last; empty outside an
        # `analyze_returns_fresh` scan). A transitive fresh-returning call
        # (`_is_fresh_returning_call`, consulted at the assignment site below)
        # declines any callee already on the chain, which is what makes a
        # direct or mutual recursion terminate as "not proven" instead of
        # recursing forever. Kept separate from `visiting` above: that list
        # is `_summarize_params`' own chain, and seeding it with these names
        # would change escape summaries this scan does not own.
        self.fresh_chain: list = []
        # Struct instances. `structs` maps a struct name to {method name:
        # FunctionDef} for the module's structs whose constructor the caller has
        # vetted (see infra_infer._build_analysis_structs); `struct_bound` maps
        # a local to the struct name it was constructed as. A struct local is
        # a candidate only while every use is a field access or a call to one of
        # its methods that provably does not retain `self`.
        self.structs = {}
        self.struct_bound = {}

    def note_assign(self, name: str, is_ctor: bool, is_display: bool = False):
        _n0: int = 0
        if name in self.assign_count:
            _n0 = self.assign_count[name]
        self.assign_count[name] = _n0 + 1
        prev: bool = True
        if name in self.all_ctor_assigns:
            prev = self.all_ctor_assigns[name]
        self.all_ctor_assigns[name] = prev and is_ctor
        prev_d: bool = True
        if name in self.all_display:
            prev_d = self.all_display[name]
        self.all_display[name] = prev_d and is_display

    def disqualify(self, name: str):
        self.disqualified.add(name)

    def candidates(self) -> set:
        out = set()
        # Iterate KEYS ONLY (`for name in self.assign_count:`), never
        # `for name, count in self.assign_count.items():` — even with
        # `.items()`'s result stored in a named local first (`_items`,
        # the fix this comment used to describe), self-hosted codegen's
        # tuple-unpacking of a dict-`.items()`-derived pair silently
        # produced a `name` that DID look up correctly by hand via lldb
        # (`self.all_ctor_assigns.get("items")` external to the loop
        # answered True, `"items" not in self.disqualified` answered
        # True) but FAILED every single one of these same checks INSIDE
        # the loop body, leaving `out` permanently empty — confirmed via
        # gdbtool on `list_ops`/`t_list.mojo`-shaped input (`var items =
        # [...]`, never reassigned) 2026-09-20, the NINTH bug in this
        # chain and the reason `make bootstrap`'s per-file A/B sweep
        # (`_ab.py`) still showed 6/27 built-in tests diverging even
        # after the whole-program crash (bugs 1-8) was fully fixed.
        # Looking each value up separately by the (correctly-typed,
        # dict-key-derived) `name` sidesteps whatever `.items()`-pair
        # unpacking loses.
        for name in self.assign_count:
            # Presence test + indexed read, not `.get(name)`: a `.get` with no
            # default of a value the compiler cannot type is the BOXED read
            # (`count == 1` compared a box with the int 1, so no local was ever
            # a candidate and no list was stack-allocated or freed).
            count: int = self.assign_count[name]
            if (count == 1 and name in self.all_ctor_assigns
                    and self.all_ctor_assigns[name]
                    and name not in self.disqualified):
                out.add(name)
        return out


    def ctor_names(self) -> set:
        """Names every one of whose assignments is a container constructor
        and that no rule disqualified, whatever the assignment COUNT —
        the input to the block-scoped analysis, which decides ownership per
        declaration site instead of per function (so the same name declared
        in two sibling loop bodies can qualify, `candidates()` requires one).
        Keys only, for the same self-hosting reason as `candidates()`."""
        out = set()
        for name in self.assign_count:
            if (name in self.all_ctor_assigns and self.all_ctor_assigns[name]
                    and name not in self.disqualified):
                out.add(name)
        return out


def _resolve_callee(func, funcs, methods):
    """Same narrow resolver as ownership_check.py's Phase 2 (bare-name
    free function, or `self.method(...)` against the current struct) —
    duplicated rather than imported to keep this groundwork module
    independently readable and because the two modules may diverge once
    Phase 3 proper starts (this one may need finer-grained per-call-site
    info Phase 2 never needed)."""
    # `_as_*_node` views, not raw chained reads: the compiled backend refines
    # neither a chained expression nor a plain local through `isinstance()`
    # (see fire_compiler._as_ident_node's docstring), so `func.obj.name` read
    # straight off a boxed `func` came back as a boxed word and `== 'self'`
    # never matched. Every `obj.method(...)` call in this analysis then fell to
    # the generic MemberExpr rule, which disqualified the receiver as a
    # bound-method value — measured on classes/01_basic_class: `r` was
    # disqualified once per `r.area()`/`r.perimeter()`/`r.scale(...)` call, so
    # the ownership analysis found no candidate and the reference's stack
    # allocation of `r = Rectangle(3, 4)` never happened.
    if isinstance(func, N.IdentExpr):
        _fn = _as_str(_as_ident_node(func).name)
        if _fn in funcs:
            return funcs[_fn]
        return None
    if isinstance(func, N.MemberExpr):
        _fm = _as_member_node(func)
        if isinstance(_fm.obj, N.IdentExpr):
            if _as_str(_as_ident_node(_fm.obj).name) == 'self':
                _mn = _as_str(_fm.member)
                if _mn in methods:
                    return methods[_mn]
        return None
    return None


def _summarize_params(callee, funcs, methods, memo: dict, visiting: list, structs=None, fresh_chain=None,
                      proved: dict = None) -> str:
    """'|'-joined names of `callee`'s parameters that PROVABLY do not escape
    it, by the same escape rules this module applies to a local: analysing
    the callee's own body with its parameters treated as ordinary names, a
    parameter that is never returned, stored, aliased, captured, moved or
    handed to something that might keep it does not outlive the call.

    This replaces trusting a `read` convention keyword. In real Mojo a `read`
    parameter cannot be stored, but this compiler lowers a copy of a value
    (`var y = param`) as the SAME pointer, so a callee that copies its
    `read` parameter into a field would leave the caller's container
    reachable after the caller frees it. The body analysis has no such gap:
    an alias (`y = param`) disqualifies `param` exactly as it would a local.

    A container parameter that is iterated hands out ELEMENT pointers into its
    own storage (`for v in param`), and a set or dict owns those elements. So
    the same `key_views_consumed` rule that guards a local set/dict applies
    here: a loop variable that is returned or stored (`out.append(v)`) would
    outlive the caller's free of a fresh argument. Without it a
    `return`-ed list of a parameter's elements dangled after the caller freed
    `{'r', 'q'}` (CODEGEN_set_literal_param_loses_element_type).

    Conservative by construction: '' (nothing proven) for a callee that is
    async/a generator (its parameters live in a frame that outlives the
    call) or decorated (a wrapper may keep them), for a recursive call, and
    once two callees are already being summarised (bounds the work per call
    site to a small constant instead of the whole call graph)."""
    key = callee.name
    if key in memo:
        return memo[key]
    if key in visiting or len(visiting) >= 2:
        return ''
    if callee.is_async or callee.is_generator or callee.decorators:
        memo[key] = ''
        return ''
    # `memo` lives as long as one scan's facts, and every
    # `_analyze_returns_fresh` starts new ones, so without a pass-wide cache the
    # same callee was summarised again for each. `proved` is that cache (see
    # `_is_fresh_returning_call`). Keyed by the node, not the name (two structs'
    # `__init__`s share a name), and by the two chains that bound the answer.
    _ckey = ''
    if proved is not None:
        _chain_now = fresh_chain or []
        _ckey = ('S|' + str(id(callee)) + '|' + '|'.join(visiting) + '|'
                 + str(len(_chain_now)) + '|' + '|'.join(sorted(_chain_now)))
        if _ckey in proved:
            _known = _as_str(proved[_ckey])
            memo[key] = _known
            return _known
    sub = _FuncFacts()
    sub.memo = memo
    sub.visiting = visiting + [key]
    # The fresh-return chain crosses this boundary too (a20n456): a scan
    # here reaches `_is_fresh_returning_call` at its assignment site, which
    # recurses into `_analyze_returns_fresh`; without inheriting the
    # caller's chain (and appending this callee), an analyze<->summarize
    # ping-pong reset both guards at every hop and recursed until
    # `RecursionError` compiling fire_compiler.py (80 analyze levels
    # measured). One accumulated chain bounds the pair together.
    sub.fresh_chain = (fresh_chain or []) + [key]
    sub.structs = structs or {}
    sub.proved = proved
    _prescan_struct_binds(callee.body, sub)
    for stmt in callee.body:
        _scan_stmt(stmt, sub, funcs, methods)
    out = ''
    for pname, _ in callee.params:
        p = pname.lstrip('*')
        if p not in sub.disqualified and key_views_consumed(callee.body, p):
            out = out + p + '|'
    memo[key] = out
    if proved is not None:
        proved[_ckey] = out
    return out


def _struct_ctor_name(node, facts: _FuncFacts) -> str:
    """The struct a call constructs (`Pt(...)` for a struct the caller vetted),
    or ''."""
    if (isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr)
            and node.func.name in facts.structs):
        return _as_str(node.func.name)
    return ''


def _prescan_struct_binds(node, facts: _FuncFacts) -> None:
    """Record every `name = Struct(...)` / `var name = Struct(...)` in `node`
    BEFORE the escape scan runs. The scan is a single forward walk, and a use of
    `name.method()` that appears lexically before the binding (a loop body, a
    branch) would otherwise be judged as a plain container receiver, i.e. safe.
    A name bound as two different structs is disqualified."""
    if not facts.structs:
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _prescan_struct_binds(item, facts)
        return
    if not _is_node(node):
        return
    nm = ''
    if isinstance(node, N.VarDecl):
        nm = _as_str(node.name)
    elif isinstance(node, N.AssignStmt) and isinstance(node.target, N.IdentExpr):
        nm = _as_str(node.target.name)
    if nm != '':
        sname = _struct_ctor_name(node.value, facts)
        if sname != '':
            prev = facts.struct_bound.get(nm, '')
            if prev != '' and prev != sname:
                facts.disqualify(nm)
            facts.struct_bound[nm] = sname
    for f in dataclasses.fields(node):
        _prescan_struct_binds(getattr(node, f.name), facts)


def _scan_operand(op, read_only_position: bool, facts: _FuncFacts, funcs, methods) -> None:
    """One operand of an operator/condition: a bare identifier in a position that
    only reads it is not an escape (unless it is a struct instance, whose
    operators run user code); anything else is scanned normally."""
    if (isinstance(op, N.IdentExpr) and read_only_position
            and facts.struct_bound.get(_as_str(op.name), '') == ''):
        return
    _scan_expr(op, facts, funcs, methods)


def _param_is_nonescaping(callee, pname: str, funcs, methods, facts: _FuncFacts) -> bool:
    summary = _summarize_params(callee, funcs, methods, facts.memo, facts.visiting, facts.structs, facts.fresh_chain,
                                facts.proved)
    return pname in summary.split('|')


def _call_arg_is_safe(idx: int, in_closure: bool, is_whitelisted_builtin: bool, callee,
                      param_names: list, offset: int, funcs, methods,
                      facts: _FuncFacts) -> bool:
    """Is the `idx`th positional argument of a call safe to pass a bare local to?

    A module-level function taking everything it reads as a parameter, not a
    closure nested in `_scan_expr` (which is what this used to be). Self-hosted,
    the nested form's captured-variable environment was laid out in a different
    order where it was built than where it was read, so `len(param_names)` read
    the `is_whitelisted_builtin` slot (`True`, i.e. 1) as a list and
    `mojoc --dump-full fire.py` died in `mojo_list_len(0x1)` while analysing the
    compiler's own sources."""
    if in_closure:
        return False
    if is_whitelisted_builtin:
        return True
    # `isinstance`, not `is None`: `callee` is an untyped `funcs[...]`/`methods[...]` read or a
    # miss, and compiled a miss is a boxed None that is not `None` -- `callee.name` then raised
    # `AttributeError: name` and the whole imported module was dropped from the closure.
    if not isinstance(callee, N.FunctionDef):
        return False
    real_idx = idx + offset
    if not (0 <= real_idx < len(param_names)):
        return False
    return _param_is_nonescaping(callee, param_names[real_idx], funcs, methods, facts)


def _scan_expr(node, facts: _FuncFacts, funcs: dict, methods: dict, in_closure=False):
    """Visits every expression node reachable from `node`. THE CORE
    SOUNDNESS RULE (fixed 2026-09-15 after a real, reproducible self-host
    crash — see the "IMPORTANT correctness fix" note in the module
    docstring's history for the full story): a bare `IdentExpr` reached
    through GENERIC recursion always disqualifies that name. Escaping
    that default requires one of the specific, deliberately-reasoned-
    through safe patterns below to consume the identifier WITHOUT ever
    handing it to the generic recursion at all — each one is a distinct
    `isinstance` branch here, not a flag threaded through. There is no
    other mechanism that keeps a name a candidate; if a future change
    needs a new safe pattern, it must be added as its own branch here,
    never by weakening the default.

    Current safe patterns (everything else disqualifies):
      - The RECEIVER of a member access or subscript (`x.field`, `x[0]`,
        `x.method(...)`) when it's a bare identifier — reading through or
        calling a method on a container doesn't hand its pointer away.
      - A call argument resolved as providably non-retaining (a
        whitelisted builtin, or a resolved callee's `read` parameter).
      - `x^` (a transfer) is its own disqualifying event (rule 4), not a
        "read" at all — handled before the generic default would apply.
    """
    if node is None:
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _scan_expr(item, facts, funcs, methods, in_closure)
        return
    if not _is_node(node):
        return

    if isinstance(node, N.IdentExpr):
        facts.disqualify(node.name)  # the default — see docstring above
        return

    if isinstance(node, N.UnaryOp) and node.op == '^':
        if isinstance(node.operand, N.IdentExpr):
            facts.disqualify(node.operand.name)  # rule 4
            return
        _scan_expr(node.operand, facts, funcs, methods, in_closure)
        return

    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        # Don't recurse with move/call-argument semantics inside a nested
        # scope — just disqualify anything it touches (rule 7) via the
        # in_closure flag. (Already covered by the new default too, since
        # a bare identifier disqualifies unconditionally now — in_closure
        # is kept for clarity/documentation of WHY, not because it still
        # changes behavior here.)
        for f in dataclasses.fields(node):
            _scan_expr(getattr(node, f.name), facts, funcs, methods, True)
        return

    if isinstance(node, N.CallExpr):
        # ONE typed view of the call, then single-level field reads: `node` is
        # an untyped parameter, so `node.args` / `node.func` are chained reads
        # that the compiled backend answers through dynamic dispatch (see
        # fire_compiler._as_callexpr_node). Everything below reads `_call`.
        _call = _as_callexpr_node(node)
        _cfn = _call.func
        callee = None if in_closure else _resolve_callee(_cfn, funcs, methods)
        if (isinstance(callee, N.FunctionDef) and isinstance(_cfn, N.IdentExpr)
                and (_as_ident_node(_cfn).name in facts.assign_count
                     or _as_ident_node(_cfn).name in facts.disqualified)):
            # The caller assigns or receives a local of this name (a function
            # pointer, a parameter): it is not the module-level function.
            callee = None
        # `p.method(...)` where `p` is a struct instance this function
        # constructed: the call is safe for `p` only if that method provably
        # does not retain `self`; the method then also supplies the parameter
        # conventions for the remaining arguments.
        struct_recv = ''
        _is_member = False
        if isinstance(_cfn, N.MemberExpr):
            _is_member = True
        _cm = None
        if _is_member:
            _cm = _as_member_node(_cfn)
        _has_recv = False
        if _is_member:
            if isinstance(_cm.obj, N.IdentExpr):
                _has_recv = True
        if (not isinstance(callee, N.FunctionDef) and not in_closure and _has_recv):
            _rn = _as_str(_as_ident_node(_cm.obj).name)
            _sb = ''
            if _rn in facts.struct_bound:
                _sb = _as_str(facts.struct_bound[_rn])
            if _sb != '':
                struct_recv = _rn
                # Presence tests + indexed reads at BOTH levels: a `.get`
                # miss on this dict-of-dicts is the boxed None word, not
                # Python's None (see _FuncFacts.candidates' own note).
                _m = None
                if _sb in facts.structs:
                    _ms = facts.structs[_sb]
                    if _cm.member in _ms:
                        _m = _ms[_cm.member]
                # Explicit nested tests, NOT `_m is not None and _m.params and
                # ...`: self-hosted, a bool operand followed by a list operand in
                # one `and` chain feeds the BOOL's raw value (1) into the later
                # `mojo_list_len` truthiness check -- `mojo_list_len(0x1)`, the
                # SIGSEGV that ended `mojoc --dump-full fire.py` here (the same
                # class as emit_infra._reset_func's `params or ()`, e7fc3ec).
                _callee_ok = False
                if _m is not None:
                    if len(_m.params) > 0:
                        _callee_ok = _param_is_nonescaping(_m, _m.params[0][0], funcs, methods, facts)
                if _callee_ok:
                    callee = _m
                else:
                    facts.disqualify(_rn)
        is_whitelisted_builtin = False
        if not in_closure:
            if isinstance(_cfn, N.IdentExpr):
                if _as_ident_node(_cfn).name in _NONRETAINING_BUILTINS:
                    is_whitelisted_builtin = True
        _have_callee = isinstance(callee, N.FunctionDef)
        param_names = [p[0] for p in callee.params] if _have_callee else []
        offset = 1 if (_have_callee and _is_member) else 0

        for i, a in enumerate(_call.args):
            if isinstance(a, N.IdentExpr):
                if not _call_arg_is_safe(i, in_closure, is_whitelisted_builtin, callee,
                                         param_names, offset, funcs, methods, facts):
                    facts.disqualify(a.name)
                # else: a bare identifier has no further substructure to
                # scan, and it's already been proven safe — do NOT also
                # route it through the generic IdentExpr default below.
            else:
                _scan_expr(a, facts, funcs, methods, in_closure)
        for kw_name, v in (_call.kwargs or []):
            if isinstance(v, N.IdentExpr):
                safe = (not in_closure) and (is_whitelisted_builtin or (
                    _have_callee
                    and _param_is_nonescaping(callee, kw_name, funcs, methods, facts)))
                if not safe:
                    facts.disqualify(v.name)
            else:
                _scan_expr(v, facts, funcs, methods, in_closure)
        # `node.func`: for `obj.method(...)`, `obj` is a safe receiver
        # (see docstring) — scanning `node.func` generically would hit
        # the MemberExpr case below, which already carries that same
        # safe-receiver logic, so no special-casing is needed here. A struct
        # receiver was fully decided above (and would look like a bound-method
        # VALUE to the MemberExpr rule).
        if struct_recv == '':
            _scan_expr(_cfn, facts, funcs, methods, in_closure)
        return

    if isinstance(node, N.MemberExpr):
        if not isinstance(node.obj, N.IdentExpr):
            _scan_expr(node.obj, facts, funcs, methods, in_closure)
        else:
            _rn2 = _as_str(node.obj.name)
            _sn2 = ''
            if _rn2 in facts.struct_bound:
                _sn2 = _as_str(facts.struct_bound[_rn2])
            _has_meth = False
            if _sn2 != '':
                if _sn2 in facts.structs:
                    if node.member in facts.structs[_sn2]:
                        _has_meth = True
            if _sn2 != '' and _has_meth:
                # `p.method` NOT in call position (a call is handled in the
                # CallExpr case): a bound method captures `self`, so `p` now
                # lives wherever that value goes.
                facts.disqualify(_rn2)
        # else: bare-identifier receiver of `.member` — safe (see docstring)
        return

    if isinstance(node, N.SliceExpr):
        # `name[a:b]` READS `name` and builds a new container from it (the
        # runtime copies the elements), exactly like `name[i]`: a bare
        # identifier receiver is safe, the bounds are scanned normally.
        if not isinstance(node.obj, N.IdentExpr):
            _scan_expr(node.obj, facts, funcs, methods, in_closure)
        _scan_expr(node.start, facts, funcs, methods, in_closure)
        _scan_expr(node.stop, facts, funcs, methods, in_closure)
        _scan_expr(node.step, facts, funcs, methods, in_closure)
        return

    if isinstance(node, N.SubscriptExpr):
        if not isinstance(node.obj, N.IdentExpr):
            _scan_expr(node.obj, facts, funcs, methods, in_closure)
        # else: bare-identifier receiver of `[...]` — safe (see docstring),
        # same reasoning as MemberExpr — found for real via this exact
        # fix: without this case, `d["a"] = 1` (this module's single most
        # common validated pattern) would disqualify `d` merely for being
        # subscripted, since indexing has no dedicated carve-out otherwise.
        _scan_expr(node.index, facts, funcs, methods, in_closure)
        _scan_expr(getattr(node, 'attrs', None), facts, funcs, methods, in_closure)
        return

    # Operators and conditions that only READ a bare local. Left operand of `+`,
    # `*`, `%` and the first operand of a comparison: the runtime copies (concat,
    # repeat) or compares, and never keeps the operand. A RIGHT operand is only
    # safe when the left one is a string literal (`"n=" + s`): otherwise the
    # left operand may be a user type whose `__add__`/`__eq__` receives it and
    # can keep it. Never for `and`/`or` (the result IS one of the operands) and
    # never for a struct instance (its operators run user code).
    if isinstance(node, N.BinaryOp) and node.op in _READ_ONLY_BINOPS and not in_closure:
        _lit_left = isinstance(node.left, (N.StringLiteral, N.TstringLiteral))
        _scan_operand(node.left, True, facts, funcs, methods)
        _scan_operand(node.right, _lit_left, facts, funcs, methods)
        return
    if isinstance(node, N.CompareChain) and not in_closure:
        _prev_lit = False
        for _op in node.operands:
            _scan_operand(_op, _prev_lit or _op is node.operands[0], facts, funcs, methods)
            _prev_lit = isinstance(_op, (N.StringLiteral, N.TstringLiteral))
        return
    if isinstance(node, N.UnaryOp) and node.op == 'not' and not in_closure:
        _scan_operand(node.operand, True, facts, funcs, methods)
        return
    if isinstance(node, N.TernaryExpr) and not in_closure:
        _scan_operand(node.condition, True, facts, funcs, methods)
        _scan_expr(node.then_val, facts, funcs, methods, in_closure)
        _scan_expr(node.else_val, facts, funcs, methods, in_closure)
        return

    if isinstance(node, N.Generator):
        # A comprehension clause `for x in <name>`: the comprehension is
        # lowered inline as a loop over the container, which reads it and
        # never keeps it past the clause — the same non-retaining read as a
        # `for` statement over a bare local (see `_scan_stmt`'s ForStmt
        # case). Inside a closure the usual rule (disqualify) still applies.
        if isinstance(node.iterable, N.IdentExpr) and not in_closure:
            pass
        else:
            _scan_expr(node.iterable, facts, funcs, methods, in_closure)
        _scan_expr(node.conditions, facts, funcs, methods, in_closure)
        return

    for f in dataclasses.fields(node):
        _scan_expr(getattr(node, f.name), facts, funcs, methods, in_closure)


def _scan_assign_target_escape(target, facts: _FuncFacts):
    """Rule 5: a target that ISN'T the simple `name = ...` shape (a
    subscript/member target, e.g. `d[k] = x` or `self.f = x`) means
    whatever's on the RHS may now be reachable from somewhere else —
    handled by the caller checking the RHS separately; this only flags
    the non-identifier target's OWN object as a used receiver, not a
    disqualification by itself (see _scan_stmt's AssignStmt case)."""
    return isinstance(target, N.IdentExpr)


def _is_stmt_node(x) -> bool:
    """True for a node `_scan_stmt` (not `_scan_expr`) must visit when it is
    nested inside another statement's body. `VarDecl` is a statement whose
    class name does not end in `Stmt`, so the old `endswith('Stmt')` test
    sent every NESTED `var x = ...` to the expression scanner, which never
    records an assignment: a `var` inside a loop/if/try was invisible to
    the single-assignment rule (rule 2), and a redeclaration of a name
    inside a nested block did not count against it."""
    if isinstance(x, (N.FunctionDef, N.VarDecl)):
        return True
    return type(x).__name__.endswith('Stmt')


def _scan_stmt(stmt, facts: _FuncFacts, funcs, methods):
    if isinstance(stmt, (N.FunctionDef,)):
        for f in dataclasses.fields(stmt):
            _scan_expr(getattr(stmt, f.name), facts, funcs, methods, True)
        return

    if isinstance(stmt, (N.AssignStmt, N.VarDecl)):
        name = stmt.target.name if isinstance(stmt, N.AssignStmt) and isinstance(stmt.target, N.IdentExpr) \
            else (stmt.name if isinstance(stmt, N.VarDecl) else None)
        value = stmt.value
        is_simple_target = (isinstance(stmt, N.VarDecl)
                             or _scan_assign_target_escape(stmt.target, facts))
        if is_simple_target and name is not None:
            is_ctor = _is_constructor_expr(value) or _is_maybe_fresh_expr(value)
            _sname = _struct_ctor_name(value, facts)
            if _sname != '':
                # The constructor runs user code with `self`: a struct whose
                # `__init__` keeps `self` (registers it, stores it) is not owned
                # by this name.
                _init = facts.structs[_sname].get('__init__')
                if _init is not None and (not _init.params or not _param_is_nonescaping(
                        _init, _init.params[0][0], funcs, methods, facts)):
                    facts.disqualify(name)
            if not is_ctor and isinstance(value, N.IdentExpr):
                # `x = y`: y is now aliased by x — a value with more than
                # one believed owner. Disqualify the ALIASED name (y) too:
                # even if y itself was otherwise a clean single-assignment
                # constructor, x now holds the same pointer.
                facts.disqualify(value.name)
            facts.note_assign(name, is_ctor,
                               _is_constructor_expr(value) or _is_fresh_string_expr(value)
                               or _is_fresh_bytes_expr(value, facts.str_params, funcs, facts.str_locals, facts.recv_struct, facts.str_fields)
                               or _is_fresh_returning_call(value, funcs, methods,
                                                           facts.structs, facts.fresh_chain, facts.str_fields,
                                                           facts.proved))
            _scan_expr(value, facts, funcs, methods)
        else:
            # Non-identifier target (subscript/member): its RHS is now
            # reachable from that container/object — disqualify a bare
            # identifier RHS as escaped, and still scan for nested uses.
            if isinstance(value, N.IdentExpr):
                facts.disqualify(value.name)
            _scan_expr(value, facts, funcs, methods)
            _scan_expr(stmt.target, facts, funcs, methods)
        return

    if isinstance(stmt, N.ReturnStmt):
        if isinstance(stmt.value, N.IdentExpr):
            if not facts.allow_return:
                facts.disqualify(stmt.value.name)  # rule 3
        elif isinstance(stmt.value, N.TupleExpr):
            for e in stmt.value.elements:
                if isinstance(e, N.IdentExpr):
                    facts.disqualify(e.name)
        if facts.allow_return and (isinstance(stmt.value, N.IdentExpr)
                                   or _moved_name(stmt.value) != ''):
            # `return name` (or `return name^`, the move that is how Mojo code
            # returns a local) is recorded, not an escape, in a callee scan for
            # analyze_returns_fresh; the generic scan below would disqualify
            # the bare identifier all the same.
            return
        _scan_expr(stmt.value, facts, funcs, methods)
        return

    if isinstance(stmt, N.DelStmt):
        for t in stmt.targets:
            if isinstance(t, N.IdentExpr):
                facts.disqualify(t.name)  # rule 8
            else:
                _scan_expr(t, facts, funcs, methods)
        return

    if isinstance(stmt, (N.GlobalStmt, N.NonlocalStmt)):
        for n in (stmt.names or []):
            facts.disqualify(n)
        return

    if isinstance(stmt, (N.PassStmt, N.BreakStmt, N.ContinueStmt,
                          N.ImportStmt, N.FromImportStmt)):
        return

    if isinstance(stmt, N.ForStmt):
        # `for x in <name>:` READS the container (an index/iterator loop that
        # is torn down when the loop ends) and never keeps it, so a bare
        # local iterable is not an escape — exactly like the receiver of
        # `name[i]` or `name.method()`. Anything else as the iterable
        # (a call result, an expression) is scanned normally.
        if not isinstance(stmt.iterable, N.IdentExpr):
            _scan_expr(stmt.iterable, facts, funcs, methods)
        for b in stmt.body:
            _scan_stmt(b, facts, funcs, methods)
        if stmt.else_body:
            for b in stmt.else_body:
                _scan_stmt(b, facts, funcs, methods)
        return

    for f in dataclasses.fields(stmt):
        val = getattr(stmt, f.name)
        if (f.name == 'condition' and isinstance(stmt, (N.IfStmt, N.WhileStmt))
                and isinstance(val, N.IdentExpr)
                and facts.struct_bound.get(_as_str(val.name), '') == ''):
            continue   # `if s:` / `while s:` reads the value; it does not keep it
        _scan_stmt_part(val, facts, funcs, methods)


def _scan_stmt_part(val, facts: _FuncFacts, funcs, methods) -> None:
    """One field of a statement. Lists and tuples are walked to any depth:
    `elifs` holds `(condition, body)` tuples, and skipping them left every
    `elif` body unscanned, so a name aliased or stored there was still freed."""
    if isinstance(val, (list, tuple)):
        for item in val:
            _scan_stmt_part(item, facts, funcs, methods)
    elif _is_node(val):
        if _is_stmt_node(val):
            _scan_stmt(val, facts, funcs, methods)
        else:
            _scan_expr(val, facts, funcs, methods)


def _intersect_all(sets: list) -> set:
    """Plain-loop replacement for `set.intersection(*sets)` (the unbound-
    method-called-with-star-unpacking idiom) — self-hosted codegen has no
    lowering for that shape at all: a real, reproducible test (`set.
    intersection(*[a, b, c])` on plain non-empty sets) returns an empty/
    wrong result under a compiled binary, and iterating it even trips the
    generic `mojo_unsupported_iter` fallback. Every one of this module's
    4 original call sites fed straight into `set` mutation/comparison, so
    this silently corrupted the whole definite-assignment pass under
    self-hosting (found via the same `make bootstrap` t_list.mojo
    divergence `analyze_function`'s own docstring documents — this was
    the SECOND, independent bug in that one chain, not a duplicate of
    the `facts`-typing fix).

    NOTE: `out = sets[0] & sets[0]` below (an `&` self-intersection), never
    a bare `out = sets[0]` subscript read and never `set(sets[0])` — a
    FOURTH, independent bug in this same chain, found 2026-09-20 via ASan
    (heap-buffer-overflow, `mojo_set_update` reading 8 bytes past the
    24-byte `MojoList *` `branch_sets_if`/`branch_sets_match`/`all_sets_try`
    itself — `_ia_if`/`_ia_match`/`_ia_try` held the enclosing LIST's own
    pointer, not one of its `MojoSet *` elements, whenever `live_if`/
    `live_match`/`all_sets_try` had exactly ONE surviving element, i.e. no
    loop iteration of `out = out & sets[i]` ever ran to invoke `&`'s type
    resolution). A bare `out = sets[0]` is a bare subscript read with no
    further operation forcing element-type recovery at all, and — per the
    THIRD bug this docstring already documents just below — `sets` (a
    plain `list` parameter with no element-type annotation the parser
    recognizes) loses its "elements are MojoSet*" tracking at the function
    boundary, so a bare `sets[0]` can come back typed as the LIST itself
    rather than the set at index 0. `set(sets[0])` has its own separate
    failure mode (documented below): self-hosted `set(<value read from an
    untyped list>)` silently degrades to `mojo_set_new()` (a fresh EMPTY
    set, `/* TODO: comprehension over int64_t */` in the generated C), not
    an error. `sets[0] & sets[i]` (a genuine `&`, even self-intersection)
    doesn't hit either failure: the `&` operator's own type resolution
    (unlike a bare subscript read OR `set()`'s constructor dispatch)
    correctly recovers the real MojoSet* regardless. Since `&` (not `&=`)
    always allocates a fresh result set, `out` is never the same object as
    `sets[0]`, so this doesn't alias/mutate any of the caller's original
    sets either — true for the self-intersection base case too."""
    if not sets:
        return set()
    # `_set_view(...)` on every element, NOT a bare `sets[i]`: see `_set_view`'s
    # own docstring — untyped-list elements erase to int64_t, so
    # `sets[0] & sets[i]` was a bitwise AND of two heap pointers (the
    # `&`-type-resolution claim this docstring used to make only held when
    # the elements were already statically MojoSet*). A real ASan
    # heap-buffer-overflow in `mojo_set_update` (called from `_dfa_stmt`'s
    # loop-arm `assigned.update(_new_assigned)` with TWO elements) was this
    # exact bug; the one-element case got lucky because `p & p == p`.
    _first = _set_view(sets[0])
    out = _first & _first
    for i in range(1, len(sets)):
        out = out & _set_view(sets[i])
    return out


def _dfa_if(stmt, assigned: set, terminals: list) -> None:
    """The `_dfa_stmt` IfStmt/ComptimeIfStmt case, extracted into its own
    function (2026-09-20). Was inlined directly in `_dfa_stmt`'s own body
    alongside the TryStmt/MatchStmt cases — even after two independent
    fixes (flat lists instead of `(set, bool)` tuples; every local given
    a branch-unique `_if`/`_try`/`_match` suffix), `make bootstrap`/native
    `--dump-full fire.py` still crashed `mojo_set_update` intermittently
    (confirmed via AddressSanitizer, not just lldb: `_ia_if`'s VALUE
    equaled `branch_sets_if`'s own `MojoList *` pointer — the wrong
    OBJECT entirely, not merely a wrong TYPE tag — even though every
    individual step of the generated GIMPLE, read line by line, was
    verified structurally correct). Root cause never fully pinned down
    at the instruction level (GCC's `-fgimple -O0` register/stack-slot
    allocation for `_dfa_stmt` as ONE ~820-local function was the leading
    suspect, not a logic bug in this module), but extracting each branch
    into its OWN function — this project's own documented fix pattern
    for this exact bug class, see `gimple_module_gen.py`'s
    `_emit_reflection_dispatch` history — shrinks each branch to a small,
    independent stack frame and is the standard remedy here. If this
    ever regresses again, suspect this function specifically rather than
    re-inlining it."""
    branch_sets_if: list = []
    branch_terms_if: list = []
    a1_if = set(assigned)
    _dfa_walk_block(stmt.then_body, a1_if, terminals)
    branch_sets_if.append(a1_if)
    branch_terms_if.append(_block_terminates(stmt.then_body))
    for cond_if, body_if in (stmt.elifs or []):
        a_if = set(assigned)
        _dfa_walk_block(body_if, a_if, terminals)
        branch_sets_if.append(a_if)
        branch_terms_if.append(_block_terminates(body_if))
    if stmt.else_body is not None:
        a_if = set(assigned)
        _dfa_walk_block(stmt.else_body, a_if, terminals)
        branch_sets_if.append(a_if)
        branch_terms_if.append(_block_terminates(stmt.else_body))
    else:
        branch_sets_if.append(set(assigned))
        branch_terms_if.append(False)
    live_if: list = []
    for i_if in range(len(branch_sets_if)):
        if not branch_terms_if[i_if]:
            live_if.append(branch_sets_if[i_if])
    assigned.clear()
    if live_if:
        # `_ia_if` as its own local, NOT `assigned.update(
        # _intersect_all(live_if))` inline — see this same note
        # elsewhere in this module: a `-> set`-returning call's
        # result must be stored into a local before being handed to
        # another method call as an argument, not passed through
        # directly.
        _ia_if = _intersect_all(live_if)
        assigned.update(_ia_if)


def _dfa_try(stmt, assigned: set, terminals: list) -> None:
    """The `_dfa_stmt` TryStmt case, extracted into its own function —
    see `_dfa_if`'s docstring for why."""
    pre_try = set(assigned)
    try_assigned_try = set(assigned)
    _dfa_walk_block(stmt.body, try_assigned_try, terminals)
    all_sets_try = [try_assigned_try]
    for h_try in (stmt.handlers or []):
        # Same reasoning as ownership_check.py's TryStmt case: a
        # handler can run after an exception struck at ANY point in
        # the try body, so it must not be credited with anything the
        # try body itself assigned — start from the PRE-try state.
        ha_try = set(pre_try)
        # Direct attribute access, NOT `getattr(h_try, 'body', [])`:
        # `ExceptHandler.body` is a plain always-present `list` field
        # (fire_compiler.py's ExceptHandler dataclass), but a
        # `getattr(..., default)` read on a self-hosted struct goes
        # through the generic dynamic-dispatch path, which returns an
        # opaque value with NO element-type metadata even when the
        # field is guaranteed to exist — corrupting every set this
        # value's elements later flow into. Root-caused 2026-09-20
        # while chasing the whole-program `--dump-full` mojo_set_update
        # EXC_BAD_ACCESS crash.
        _htb = h_try.body
        _dfa_walk_block(_htb if _htb else [], ha_try, terminals)
        all_sets_try.append(ha_try)
    assigned.clear()
    _ia_try = _intersect_all(all_sets_try)
    assigned.update(_ia_try)
    if stmt.else_body:
        _dfa_walk_block(stmt.else_body, assigned, terminals)
    if stmt.finally_body:
        _dfa_walk_block(stmt.finally_body, assigned, terminals)


def _dfa_match(stmt, assigned: set, terminals: list) -> None:
    """The `_dfa_stmt` MatchStmt case, extracted into its own function —
    see `_dfa_if`'s docstring for why."""
    branch_sets_match: list = []
    branch_terms_match: list = []
    for case_match in (stmt.cases or []):
        a_match = set(assigned)
        # Direct attribute access, NOT `getattr(case_match, 'body', [])`
        # — see the TryStmt handler-body note above for why: `MatchCase.
        # body` is a plain always-present `list` field, but `getattr`
        # with a default goes through the generic dynamic-dispatch path
        # and loses element-type metadata even so.
        body_match = case_match.body
        _dfa_walk_block(body_match if body_match else [], a_match, terminals)
        branch_sets_match.append(a_match)
        branch_terms_match.append(_block_terminates(body_match))
    branch_sets_match.append(set(assigned))  # no wildcard case: may fall through
    branch_terms_match.append(False)
    live_match: list = []
    for i_match in range(len(branch_sets_match)):
        if not branch_terms_match[i_match]:
            live_match.append(branch_sets_match[i_match])
    assigned.clear()
    if live_match:
        _ia_match = _intersect_all(live_match)
        assigned.update(_ia_match)


def _dfa_stmt(stmt, assigned: set, terminals: list) -> None:
    """Mutates `assigned` in place to reflect what's definitely assigned
    immediately AFTER `stmt`, given it was the set immediately before.
    Appends a snapshot to `terminals` at every point control could leave
    the function (a `return`, or falling off the end of a block that
    doesn't itself terminate — the latter is handled by the caller after
    the top-level walk, matching `_block_terminates`'s own convention).

    The IfStmt/TryStmt/MatchStmt cases are each their own top-level
    function (`_dfa_if`/`_dfa_try`/`_dfa_match`) rather than inlined
    here — see `_dfa_if`'s docstring for why (a real, AddressSanitizer-
    confirmed `mojo_set_update` memory-corruption bug tied to this
    dispatch being one enormous function, not fixed by giving every
    branch's locals unique names alone)."""
    if isinstance(stmt, N.AssignStmt) and isinstance(stmt.target, N.IdentExpr):
        assigned.add(_as_str(stmt.target.name))
        return
    if isinstance(stmt, N.AssignStmt) and isinstance(stmt.target, (N.TupleExpr, N.ListExpr)):
        # `t, u = ...` definitely assigns every plain name in the target on
        # the paths that reach past it (a failed unpack raises instead).
        _tnames: list = []
        _target_ident_names(stmt.target, _tnames)
        for _tn in _tnames:
            assigned.add(_tn)
        return
    if isinstance(stmt, N.VarDecl):
        assigned.add(_as_str(stmt.name))
        return
    if isinstance(stmt, N.ReturnStmt):
        terminals.append(set(assigned))
        return
    if isinstance(stmt, (N.RaiseStmt, N.BreakStmt, N.ContinueStmt)):
        # These terminate the CURRENT block but aren't "the function
        # exits here with this binding needing to be freed" points under
        # this whole-function model (a `raise` unwinds to a handler or
        # the caller — see doc/OWNERSHIP_MODEL.md's exception-handling
        # cross-cutting section for why that's its own unresolved
        # problem, not something this module should paper over by
        # treating `raise` as a normal exit point).
        return
    if isinstance(stmt, (N.IfStmt, N.ComptimeIfStmt)):
        _dfa_if(stmt, assigned, terminals)
        return
    if isinstance(stmt, (N.WhileStmt, N.ForStmt, N.ComptimeForStmt)):
        # A loop may run zero times, so anything only assigned INSIDE the
        # body is not definitely assigned after it — intersect the body's
        # own exit state with the pre-loop state (the "0 iterations" case)
        # exactly like an if with an implicit empty else.
        body_assigned = set(assigned)
        _dfa_walk_block(stmt.body, body_assigned, terminals)
        # `_intersect_all` + reassign, NOT `assigned.intersection_update
        # (body_assigned)` — self-hosted codegen for `set.intersection_
        # update()` was found to silently give a WRONG result (a real,
        # reproducible test: {"x","y","z"}.intersection_update({"y","z",
        # "w"}) left the receiver at length 3, not the correct 2), the
        # same underlying gap `_intersect_all` (see its own docstring)
        # already exists to route around for `set.intersection(*args)`.
        _new_assigned = _intersect_all([assigned, body_assigned])
        assigned.clear()
        assigned.update(_new_assigned)
        return
    if isinstance(stmt, N.TryStmt):
        _dfa_try(stmt, assigned, terminals)
        return
    if isinstance(stmt, N.WithStmt):
        _dfa_walk_block(stmt.body, assigned, terminals)
        return
    if isinstance(stmt, N.MatchStmt):
        _dfa_match(stmt, assigned, terminals)
        return
    if isinstance(stmt, N.FunctionDef):
        return  # nested def: its own body's assignments don't count here
    # Everything else (pass, expr-stmt, del, assert, global, import, ...)
    # has no effect on which candidate names are definitely assigned.


def _dfa_walk_block(body, assigned: set, terminals: list) -> None:
    for stmt in body:
        _dfa_stmt(stmt, assigned, terminals)


def _definitely_assigned(fn: N.FunctionDef, candidates: set) -> set:
    """Of `candidates` (names already cleared by the escape analysis
    above), returns only those provably assigned on EVERY path from
    function entry to EVERY point control can leave the function — see
    the module docstring's "NOT a definite-assignment analysis" limitation
    this closes. A candidate assigned inside only one arm of a branch,
    with a free point reachable without ever taking that arm, is excluded
    here rather than risk freeing an uninitialized/never-constructed
    binding."""
    if not candidates:
        return set()
    assigned = set()
    terminals = []
    _dfa_walk_block(fn.body, assigned, terminals)
    if not _block_terminates(fn.body):
        terminals.append(assigned)  # falls off the end: implicit return
    if not terminals:
        return set()
    # `_ia_term` as its own local — same rule as `_ia_if`/`_ia_try`/
    # `_ia_match`/`analyze_function`'s `_candidates` elsewhere in this
    # module: store a `-> set`-returning call's result before using it,
    # rather than folding it directly into another expression that's
    # itself immediately returned.
    _ia_term = _intersect_all(terminals)
    return candidates & _ia_term


def _scan_function(fn: N.FunctionDef, funcs, methods, structs=None) -> _FuncFacts:
    """The whole-function escape scan shared by `analyze_function` and
    `analyze_scoped_locals`: every fact the module docstring's rules 1-8
    need, accumulated over `fn`'s body. `facts` is explicitly typed
    `_FuncFacts` for the same self-hosting reason `analyze_function`'s
    docstring gives — an untyped receiver makes `facts.note_assign(...)`
    an auto-stubbed no-op."""
    facts = _FuncFacts()
    facts.proved = {}
    facts.structs = structs or {}
    _prescan_struct_binds(fn.body, facts)
    for pname, _ in fn.params:
        # Parameters are out of scope for v0 (see module docstring) —
        # mark them disqualified outright so a same-named local shadow
        # can't accidentally get credited with the parameter's uses.
        facts.disqualify(pname.lstrip('*'))
    for stmt in fn.body:
        _scan_stmt(stmt, facts, funcs, methods)
    return facts


def analyze_function(fn: N.FunctionDef, funcs, methods, structs=None) -> set:
    """Returns the set of local names in `fn` that are destroy candidates
    per the module docstring's rules 1-8, AND are definitely assigned on
    every path to every point the function can exit (see
    `_definitely_assigned`).

    `facts` below is explicitly typed `_FuncFacts` (as are the `facts`
    parameters of every helper this calls transitively — `_scan_expr`/
    `_scan_stmt`/`_scan_assign_target_escape`) — this is LOAD-BEARING,
    not stylistic. Self-hosted: an untyped (bare Python, no annotation)
    parameter that later has a user-defined-class method called on it
    (`facts.note_assign(...)`, `facts.disqualify(...)`) can't be resolved
    to a real struct method at that call site, so the self-hosted
    compiler silently AUTO-STUBS the call (`int64_t.note_assign() ...
    stubbed` — a no-op, not an error) instead of raising or falling back
    to dynamic dispatch. Found via a real, reproducible `make bootstrap`
    stage1-vs-stage2 divergence (t_list.mojo's `.ci` missing `mojo_
    cleanup_push_list`/`mojo_list_free`): self-hosted `analyze_function`
    ran to completion, `_scan_stmt` was called the right number of times,
    but every `facts.note_assign`/`facts.disqualify` call inside it was
    silently a no-op, so `facts.assign_count` stayed empty end to end —
    python3 (which runs this module as plain, uncompiled CPython even
    when compiling something else) was correct throughout and never hit
    this at all, which is why it was invisible until the C runtime's
    python3-subprocess fallback was removed."""
    facts = _scan_function(fn, funcs, methods, structs)
    # `_candidates` as its own local, NOT `_definitely_assigned(fn, facts.
    # candidates())` inline — this file's own repeatedly-documented rule
    # (see `_ia_if`/`_ia_try`/`_ia_match`'s identical notes): a `-> set`-
    # returning call's result must be stored into a local before being
    # handed to another call as an argument, never passed through
    # directly. This exact line was the one place in the whole module
    # that still broke that rule — found via AddressSanitizer 2026-09-20
    # (heap-buffer-overflow in `mojo_set_update`, `src` aliasing a
    # `MojoList *` built by `mojo_dict_items` inside `_FuncFacts.
    # candidates()` itself, i.e. `_definitely_assigned`'s second
    # parameter wasn't reliably typed `MojoSet *` at this call site).
    _candidates = facts.candidates()
    return _definitely_assigned(fn, _candidates)


def _count_name(node, name: str) -> int:
    """How many times the identifier `name` occurs anywhere under `node`,
    as ANY string-valued field (an `IdentExpr.name`, a `VarDecl.name`, a
    loop/with/except target, a parameter, ...). Counting every string leaf
    that equals `name`, rather than only `IdentExpr`, is deliberately
    over-inclusive: an occurrence this counts that is not really a use can
    only make a name look MORE widely used, which disqualifies it — never
    the unsafe direction.

    An f-string / t-string is one string leaf here: its `{expr}` interpolations
    are parsed only later, at codegen, so a use of `name` inside one is
    invisible as an identifier. A string containing `{` and the name as a
    substring is therefore counted as an occurrence. Without this, a loop-local
    container that is read after the loop ONLY inside an f-string
    (`print(f"{len(l)}")`) looked unused there, was credited to its loop body
    and freed before that read."""
    if isinstance(node, str):
        if node == name:
            return 1
        if '{' in node and name in node:
            return 1
        # A comma-joined binding list (`var x, y = ...` stores the name as
        # "x,y"; a tuple `for` target can be stored the same way). Without
        # this, `x` was never counted as bound there, so a same-named second
        # binding looked like the only one.
        if ',' in node:
            for piece in node.split(','):
                if piece.strip() == name:
                    return 1
        return 0
    n = 0
    if isinstance(node, (list, tuple)):
        for item in node:
            n += _count_name(item, name)
        return n
    if _is_node(node):
        for f in dataclasses.fields(node):
            n += _count_name(getattr(node, f.name), name)
    return n


def _collect_loop_bodies(node, out: list) -> None:
    """Appends the body (statement list) of every `for`/`while` under `node`
    that has no `else:` clause. A loop with an `else` is skipped: `break`
    bypasses it, so its exits are not the plain "end of body / break /
    continue" set the block-scoped free is built for."""
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_loop_bodies(item, out)
        return
    if not _is_node(node):
        return
    if isinstance(node, (N.ForStmt, N.WhileStmt)) and not node.else_body:
        out.append(node.body)
    for f in dataclasses.fields(node):
        _collect_loop_bodies(getattr(node, f.name), out)


def _decl_name(stmt) -> str:
    """The local a plain single-target declaration/assignment statement
    binds, or '' if `stmt` is not one."""
    if isinstance(stmt, N.VarDecl):
        return _as_str(stmt.name)
    if isinstance(stmt, N.AssignStmt) and isinstance(stmt.target, N.IdentExpr):
        return _as_str(stmt.target.name)
    return ''


def analyze_scoped_locals(fn: N.FunctionDef, funcs, methods, whole: set, structs=None) -> set:
    """Block-scoped twin of `analyze_function`: the locals that are a
    destroy candidate for THEIR LOOP BODY rather than for the whole
    function, i.e. exactly the ones `analyze_function` cannot credit
    because a loop may run zero times (so they are never "definitely
    assigned at every function exit") — `whole` is `analyze_function`'s
    result and is excluded, so each candidate is owned at exactly one level.

    A name qualifies iff ALL of:
      - every assignment to it is a container constructor and it never
        escapes (the module docstring's rules 1, 3-8; rule 2, "assigned
        once", is replaced by the next two conditions, applied per loop
        body);
      - each of its assignments is a DIRECT child statement of a distinct
        `for`/`while` body with no `else:`, exactly one per body (so every
        path that reaches the end of the body, or any `break`/`continue`/
        `return` lexically after the declaration, has executed it — no
        definite-assignment analysis is needed because straight-line order
        within one block is the proof). The same name in two sibling loops
        therefore qualifies in both;
      - the name occurs NOWHERE outside those declarations and the rest of
        their bodies (`_count_name` over the whole function equals the sum
        over each `body[idx:]`). This is what makes the free at the end of the
        body safe for plain-Python source, where a loop-body local stays
        visible after the loop: any later read would be a use-after-free.
    The free itself is emitted per iteration at the end of the body and
    before each `break`/`continue`/`return` that leaves it (codegen side:
    mojo/backend_gimple/emit_infra.py's block-scope section)."""
    out = set()
    bodies = []
    _collect_loop_bodies(fn.body, bodies)
    if not bodies:
        return out
    # Cheap pre-check before the full escape scan: is there any loop-body
    # direct-child constructor declaration at all?
    have_ctor_decl = False
    for body in bodies:
        for st in body:
            if _decl_name(st) != '' and (_is_constructor_expr(st.value)
                                         or _is_maybe_fresh_expr(st.value)):
                have_ctor_decl = True
    if not have_ctor_decl:
        return out
    facts = _scan_function(fn, funcs, methods, structs)
    _cands = facts.ctor_names()
    for nm in sorted(_cands):
        if nm in whole:
            continue
        decls = 0     # loop bodies that declare `nm` (each exactly once)
        region = 0    # occurrences of `nm` from each declaration to its body's end
        ok = True
        for body in bodies:
            first = -1
            in_body = 0
            for idx in range(len(body)):
                if _decl_name(body[idx]) == nm:
                    in_body += 1
                    if first < 0:
                        first = idx
            if in_body > 1:
                ok = False   # a rebinding inside one block: the first value would leak
            if first >= 0:
                decls += 1
                for j in range(first, len(body)):
                    region += _count_name(body[j], nm)
        # Every assignment must be one of those direct-child declarations, and
        # the name must occur nowhere else: nested same-name declarations
        # count twice (inside the outer region and their own), so they fail
        # the equality below and stay unfreed rather than shadow each other.
        if ok and decls >= 1 and nm in facts.assign_count and decls == facts.assign_count[nm] \
                and _count_name(fn.body, nm) == region:
            out.add(nm)
    return out


def _moved_name(node) -> str:
    """`name^` (a transfer of a local) -> `name`, else ''."""
    if (isinstance(node, N.UnaryOp) and node.op == '^'
            and isinstance(node.operand, N.IdentExpr)):
        return _as_str(node.operand.name)
    return ''


def _collect_returns(node, out: list) -> None:
    """Appends every `return` statement under `node`, not descending into a
    nested `def`/`lambda` (their returns are their own)."""
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_returns(item, out)
        return
    if not _is_node(node) or isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        return
    if isinstance(node, N.ReturnStmt):
        out.append(node)
        return
    for f in dataclasses.fields(node):
        _collect_returns(getattr(node, f.name), out)


def _has_nested_scope(node) -> bool:
    """True if a nested `def`/`lambda` appears anywhere under `node`: a closure
    could capture a container the function goes on to return."""
    if isinstance(node, (list, tuple)):
        for item in node:
            if _has_nested_scope(item):
                return True
        return False
    if not _is_node(node):
        return False
    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        return True
    for f in dataclasses.fields(node):
        if _has_nested_scope(getattr(node, f.name)):
            return True
    return False


# Every name a nested scope under `node` could capture, and whether that set is
# COMPLETE. `(True, names)` means every nested `def` wrote an explicit capture
# list naming specific names, so `names` is the exact capture set and a name
# outside it provably is not captured. `(False, names)` means at least one
# nested scope is UNKNOWN — no capture list at all (so captures are inferred
# from its body), a `{mut}`/`{var}` bare-convention entry (which by definition
# captures whatever the body references), or a `lambda` (whose capture list is
# not parsed into names). Callers must keep their conservative behaviour then.
def _nested_capture_names(node) -> tuple:
    complete = True
    names: set = set()
    if isinstance(node, (list, tuple)):
        for item in node:
            c, n = _nested_capture_names(item)
            complete = complete and c
            # `n` comes out of a returned tuple, so the compiled backend erases it to
            # int64_t: `|=` on the bare word is "cannot convert to a pointer type".
            names |= _as_set(n)
        return complete, names
    if not _is_node(node):
        return True, names
    if isinstance(node, N.LambdaExpr):
        # A lambda's `captures` field is the raw `{ref}` / `{imm key}` TEXT
        # (LambdaExpr's own docstring), not a name list, so there is nothing to
        # extract and the set stays unknown.
        return False, names
    if isinstance(node, N.FunctionDef):
        if not getattr(node, 'has_capture_list', False):
            return False, names        # captures inferred from the body
        for entry in (getattr(node, 'captures', None) or []):
            if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                return False, names
            cap_name = entry[0]
            if cap_name is None:
                return False, names    # `{mut}` — captures whatever is referenced
            names.add(_as_str(cap_name))
        # Do NOT descend into the nested body: its own nested scopes are
        # separate closures with their own capture sets, already visited when
        # the walk reached them from the enclosing statement lists.
        return complete, names
    for f in dataclasses.fields(node):
        c, n = _nested_capture_names(getattr(node, f.name))
        complete = complete and c
        names |= _as_set(n)
    return complete, names


def analyze_returns_fresh(fn: N.FunctionDef, funcs, methods, structs=None, str_fields=None,
                          proved: dict = None) -> bool:
    """`proved`: a dict the caller keeps for one pass over one table (see
    `_is_fresh_returning_call`)."""
    if proved is None:
        proved = {}
    return _analyze_returns_fresh(fn, funcs, methods, structs, [], str_fields, proved)


def _analyze_returns_fresh(fn: N.FunctionDef, funcs, methods, structs, chain: list, str_fields=None,
                           proved: dict = None) -> bool:
    """True iff EVERY call to `fn` provably returns a brand-new container that
    nothing else references, so the caller may own it (and free it).

    Every condition below closes a specific way that a caller's `mojo_*_free`
    of the result would be a crash or a use-after-free:
      - `fn` is a plain function (not async/a generator/decorated: a
        coroutine/generator returns a frame object, a decorator may wrap or
        cache the result) whose nested `def`/`lambda` scopes do NOT capture
        anything it returns. Refined from "contains any nested scope at all":
        a nested `def` with an explicit capture list naming specific names
        cannot capture a returned name outside that list, and `{}` captures
        nothing, so either may be ignored — but a nested scope with no list, a
        bare `{mut}`/`{var}`, or any `lambda` leaves the set unknown and the
        refusal stands;
      - EVERY path returns a value: the body ends in a terminator and no
        `return` is bare. A path that falls off the end or returns None hands
        the caller a NULL pointer, and freeing that crashes;
      - each returned value is a container DISPLAY (`return []`,
        `return [a, b]`) or a fresh-bytes expression (`_is_fresh_bytes_expr`:
        a `bytes()`/`bytearray()` call, a provably-string receiver's
        `encode()`, a `b"..."` literal), or a bare local that (i) is assigned
        exactly once, from a fresh-producing expression (a display, a
        fresh-string/fresh-bytes form, or a transitive fresh-returning call
        -- the `all_display` fact), (ii) is definitely assigned on every
        path to every
        exit (else the return reads an uninitialised pointer) and (iii) never
        escapes any way OTHER than this return — the module docstring's
        rules, with `return name` recorded instead of disqualifying. A
        returned call result is accepted only TRANSITIVELY:
        `_is_fresh_returning_call` recurses into this same analysis for a
        plain identifier callee in `funcs`, so every condition above must
        hold for the callee too (a wrapper around an identity callee, a
        decorated callee, or a callee with a non-fresh return path declines);
        a callee already on the `chain` being proved declines, as does any
        chain past 4 names.
    """
    _fn_name = _as_str(fn.name)
    if _fn_name in chain:
        return False
    _chain = chain + [_fn_name]
    if fn.is_async or fn.is_generator or fn.decorators:
        return False
    if not fn.body or not _block_terminates(fn.body):
        return False
    rets = []
    _collect_returns(fn.body, rets)
    if not rets:
        return False
    facts = _FuncFacts()
    facts.allow_return = True
    facts.fresh_chain = _chain
    facts.proved = proved
    facts.structs = structs or {}
    _prescan_struct_binds(fn.body, facts)
    for pname, _ in fn.params:
        facts.disqualify(pname.lstrip('*'))
    # Parameters annotated as strings: the only `.encode()` receivers
    # `_is_fresh_bytes_expr` may credit (see its docstring for why a bytes
    # or struct receiver must not be).
    for _pn, _pa in fn.params:
        if _pa in ('str', 'char *'):
            facts.str_params.add(_pn.lstrip('*'))
    # Receiver structs for member `.encode()` proofs: a parameter annotated
    # with a struct this analysis knows, or a local the prescan bound to a
    # `Struct(...)` construction. The local census below adds `var x: Struct`
    # annotations as it walks.
    facts.str_fields = str_fields or {}
    for _pn2, _pa2 in fn.params:
        if _pa2 in facts.structs or _pa2 in facts.str_fields:
            facts.recv_struct[_pn2.lstrip('*')] = _pa2
    for _rn3 in facts.struct_bound:
        facts.recv_struct[_rn3] = _as_str(facts.struct_bound[_rn3])
    _census_str_locals(fn.body, facts)
    for stmt in fn.body:
        _scan_stmt(stmt, facts, funcs, methods)
    names = set()
    _param_names: set = set()
    for _epn, _epa in fn.params:
        _param_names.add(_epn.lstrip('*'))
    for r in rets:
        v = r.value
        if v is None:
            return False
        if (_is_constructor_expr(v) or _is_fresh_string_expr(v)
                or _is_fresh_bytes_expr(v, facts.str_params, funcs, facts.str_locals, facts.recv_struct, facts.str_fields)
                or _is_fresh_returning_call(v, funcs, methods, structs, _chain, facts.str_fields, proved)):
            # An encode() receiver local (or struct-receiver local) must be
            # definitely assigned wherever this return runs, exactly like a
            # bare-returned local below: parameters are always assigned, so
            # only non-parameter receiver names join the gate.
            _recv: set = set()
            _encode_receiver_names(v, facts, _recv)
            for _rn4 in _recv:
                if _rn4 not in _param_names:
                    names.add(_rn4)
            continue
        nm = _moved_name(v)
        if nm == '':
            if not isinstance(v, N.IdentExpr):
                return False
            nm = _as_str(v.name)
        if nm in facts.disqualified:
            return False
        if (nm not in facts.assign_count or facts.assign_count[nm] != 1
                or nm not in facts.all_display or not facts.all_display[nm]):
            return False
        names.add(nm)
        # The returned local's sole assignment may itself be an encode() of
        # a receiver local: that receiver joins the same gate.
        _rhs = _find_assign_rhs(fn.body, nm)
        if _rhs is not None:
            _recv2: set = set()
            _encode_receiver_names(_rhs, facts, _recv2)
            for _rn5 in _recv2:
                if _rn5 not in _param_names:
                    names.add(_rn5)
    if names:
        _da = _definitely_assigned(fn, names)
        for nm in names:
            if nm not in _da:
                return False
    # The closure veto, applied to the NAMES this function actually returns
    # rather than to the mere existence of a nested scope.
    #
    # It used to be an unconditional `or _has_nested_scope(fn.body)`, which
    # refused the whole question for any function containing a `def` or
    # `lambda` anywhere — including one whose closures provably capture
    # nothing from this scope, and including the very common shape of a helper
    # that defines a callback and then returns a container the callback never
    # sees. Each refusal costs the CALLER a free it could have owned
    # (doc/MEMORY.html §3.B, "user functions proven to return fresh
    # containers"), so the veto was buying safety with a real leak.
    #
    # Now: if every nested scope wrote an explicit capture list naming specific
    # names, the capture set is known and a returned name outside it cannot be
    # captured. If any nested scope is unknown — no list (captures inferred from
    # its body), a bare `{mut}`/`{var}` (captures whatever it references), or a
    # `lambda` — the old veto stands in full. `{}` counts as KNOWN and captures
    # nothing, which is what it asserts; `has_capture_list` is what tells the
    # two apart, since both leave `captures == []`.
    _caps_complete, _captured = _nested_capture_names(fn.body)
    if _caps_complete:
        if names & _as_set(_captured):
            return False
    elif _has_nested_scope(fn.body):
        return False
    return True


_CONSUMING_BUILTINS = ('len', 'print', 'bool')

# String methods whose lowering for a `char *` receiver always returns a NEW
# heap string, never the receiver or a pointer into it (emit_methods.py's
# `_CSTR_METHODS`, `_char_replace_impl`, `mojo_str_join`, `mojo_str_expandtabs`;
# runtime `_str_fresh_copy`). A call to one of these cannot make its result an
# alias of the receiver, so it needs no "consumed on the spot" condition.
_FRESH_RESULT_STR_METHODS = frozenset([
    'upper', 'lower', 'strip', 'lstrip', 'rstrip', 'replace', 'join', 'expandtabs',
])


def receiver_results_consumed(node, name: str, consumed: bool = False) -> bool:
    """True iff EVERY use of `name` as the receiver of a method call under `node`
    has its result consumed on the spot, so it cannot become an alias of `name`.

    Why this exists (strings only; the container rules never needed it): many
    string methods return their own receiver when there is nothing to change
    (`strip`, `lstrip`, `replace`, `ljust`, ...), so `t = s.strip()` may make `t`
    the very same pointer as `s`. If `s` is a local the function owns and frees at
    scope exit, `t` then dangles the moment it outlives that exit. A method call
    on `name` is therefore acceptable only where the result is read immediately:
    a bare statement, an argument of `len`/`print`/`bool`, an operand of a
    read-only operator or comparison, or a condition. Assigned, returned, passed
    to another function, subscripted, or stored — all rejected. A bound method
    taken as a value (`f = s.strip`) captures the receiver and is rejected too.
    (Text inside an f-string is invisible here; an interpolation consumes its
    value immediately, so that is fine.)"""
    if isinstance(node, (list, tuple)):
        for item in node:
            if not receiver_results_consumed(item, name, False):
                return False
        return True
    if not _is_node(node):
        return True
    if isinstance(node, N.CallExpr):
        is_recv = (isinstance(node.func, N.MemberExpr)
                   and isinstance(node.func.obj, N.IdentExpr)
                   and _as_str(node.func.obj.name) == name)
        if (is_recv and not consumed
                and _as_str(node.func.member) not in _FRESH_RESULT_STR_METHODS):
            return False
        arg_consumed = (isinstance(node.func, N.IdentExpr)
                        and _as_str(node.func.name) in _CONSUMING_BUILTINS)
        for a in node.args:
            if not receiver_results_consumed(a, name, arg_consumed):
                return False
        for kw in (node.kwargs or []):
            if not receiver_results_consumed(kw[1], name, arg_consumed):
                return False
        if not is_recv:
            return receiver_results_consumed(node.func, name, False)
        return True
    if isinstance(node, N.MemberExpr):
        if isinstance(node.obj, N.IdentExpr) and _as_str(node.obj.name) == name:
            return False        # `s.method` not in call position: a bound method
        return receiver_results_consumed(node.obj, name, False)
    if isinstance(node, N.ExprStmt):
        return receiver_results_consumed(node.value, name, True)
    if isinstance(node, N.BinaryOp) and node.op in _READ_ONLY_BINOPS:
        return (receiver_results_consumed(node.left, name, True)
                and receiver_results_consumed(node.right, name, True))
    if isinstance(node, N.CompareChain):
        for _op in node.operands:
            if not receiver_results_consumed(_op, name, True):
                return False
        return True
    if isinstance(node, N.UnaryOp) and node.op == 'not':
        return receiver_results_consumed(node.operand, name, True)
    if isinstance(node, (N.IfStmt, N.WhileStmt, N.TernaryExpr)):
        for f in dataclasses.fields(node):
            v = getattr(node, f.name)
            if not receiver_results_consumed(v, name, f.name == 'condition'):
                return False
        return True
    if isinstance(node, N.AugAssignStmt):
        # `t += x` is `t = t + x`: the value is an operand of the same
        # read-only operator the BinaryOp arm above accepts, and the target
        # is written. The generic field walk below gave the value
        # `consumed=False`, so a receiver method result read by `+=` looked
        # like an alias kept past the statement.
        return (receiver_results_consumed(node.target, name, False)
                and receiver_results_consumed(node.value, name, True))
    for f in dataclasses.fields(node):
        if not receiver_results_consumed(getattr(node, f.name), name, False):
            return False
    return True



def _name_uses_consumed(node, name: str, consumed: bool = False) -> bool:
    """True iff EVERY use of the identifier `name` under `node` is a read whose
    result cannot outlive the statement it is in: an operand of a read-only
    operator or comparison, a condition, an argument of `len`/`print`/`bool`, an
    index (`x[name]`), a statement of its own, or a receiver whose method result is
    consumed at once (or a method that always returns a new string). Anything else
    — assigned, returned, appended, passed to a call, stored in a tuple/list —
    could keep the pointer alive and is rejected. The sibling of
    `receiver_results_consumed`, which only vets the receiver position."""
    if isinstance(node, (list, tuple)):
        for item in node:
            if not _name_uses_consumed(item, name, False):
                return False
        return True
    if not _is_node(node):
        return True
    if isinstance(node, N.IdentExpr):
        return consumed or _as_str(node.name) != name
    if isinstance(node, N.CallExpr):
        is_recv = (isinstance(node.func, N.MemberExpr)
                   and isinstance(node.func.obj, N.IdentExpr)
                   and _as_str(node.func.obj.name) == name)
        if is_recv and not consumed and _as_str(node.func.member) not in _FRESH_RESULT_STR_METHODS:
            return False
        arg_consumed = (isinstance(node.func, N.IdentExpr)
                        and _as_str(node.func.name) in _CONSUMING_BUILTINS)
        for a in node.args:
            if not _name_uses_consumed(a, name, arg_consumed):
                return False
        for kw in (node.kwargs or []):
            if not _name_uses_consumed(kw[1], name, arg_consumed):
                return False
        if not is_recv:
            return _name_uses_consumed(node.func, name, False)
        return True
    if isinstance(node, N.MemberExpr):
        if isinstance(node.obj, N.IdentExpr) and _as_str(node.obj.name) == name:
            return False        # a bound method taken as a value
        return _name_uses_consumed(node.obj, name, False)
    if isinstance(node, N.SubscriptExpr):
        # the element read out of `name` is `name`'s own memory when `name` is a pair
        return (_name_uses_consumed(node.obj, name, consumed)
                and _name_uses_consumed(node.index, name, True))
    if isinstance(node, N.ExprStmt):
        return _name_uses_consumed(node.value, name, True)
    if isinstance(node, N.BinaryOp) and node.op in _READ_ONLY_BINOPS:
        return (_name_uses_consumed(node.left, name, True)
                and _name_uses_consumed(node.right, name, True))
    if isinstance(node, N.CompareChain):
        for _op in node.operands:
            if not _name_uses_consumed(_op, name, True):
                return False
        return True
    if isinstance(node, N.UnaryOp) and node.op == 'not':
        return _name_uses_consumed(node.operand, name, True)
    if isinstance(node, (N.IfStmt, N.WhileStmt, N.TernaryExpr)):
        for f in dataclasses.fields(node):
            v = getattr(node, f.name)
            if not _name_uses_consumed(v, name, f.name == 'condition'):
                return False
        return True
    if isinstance(node, N.AugAssignStmt):
        # `t += x` is `t = t + x`: the value is an operand of the same
        # read-only operator the BinaryOp arm above accepts, and the target is
        # written. The generic field walk below gave the value
        # `consumed=False`, so `for x in l: t += x` looked like a RETAINED use
        # of the loop variable. That made a callee which merely sums its list
        # argument (`total(l)`) summarise as retaining `l`, so a caller never
        # freed a fresh list argument: measured +600 B per iteration on
        # gimplerunner's gimple_solver_callee_summaries_iteration_sibling_loops.
        return (_name_uses_consumed(node.target, name, False)
                and _name_uses_consumed(node.value, name, True))
    for f in dataclasses.fields(node):
        if not _name_uses_consumed(getattr(node, f.name), name, False):
            return False
    return True


def list_elements_owned(fn_body, name: str) -> bool:
    """True iff a list local `name` that owns its own string ELEMENTS
    (`mojo_str_split`/`mojo_str_splitlines`, whose every element is a fresh
    allocation made by the function that built the list) may be torn down with
    the element strings included, without leaving a dangling pointer anywhere.

    The list is the only owner of the allocations, but the PROGRAM can still
    hand an element pointer out, and then the list is no longer the owner of
    that element's lifetime: `kept.append(parts[0])` stores a pointer the free
    then invalidates, and the read comes back as the pointer's bits. So this
    asks a strictly narrower question than the container analyses do — may any
    ELEMENT of `name` be named at all? — and the answer is deliberately the
    smallest one that is still useful:

      - the declaration's own target (`var name = ...`, `name = ...`) is not a
        use;
      - `len(name)`, `repr/str/print/bool/hash/id(name)` read the list's
        length or its contents and hand nothing back;
      - `name` as a statement of its own, and as an operand of `==`/`!=`/`<`/
        `>`/`<=`/`>=` (which compare, and build no new list);
      - `not name` and a condition.

    Everything else is rejected, which is the fail-closed direction: a missed
    free leaks a few bytes, a wrong one is a use-after-free. So `parts[0]`,
    `for p in parts:`, `list(parts)`, `parts[:]`, `parts + other`, `sorted
    (parts)`, `kept.extend(parts)` and every method call on `parts` all keep
    the plain `mojo_list_free` and the pre-existing leak. That is the same
    trade doc/MEMORY.html section 7 records for nested list literals ("Left
    leaking on purpose") and for a dict/set's `key_views_consumed` above; this
    is the LIST-element counterpart, and the leak it does close — the
    ~48 B/iteration of `String("a b c").split(" ")` measured over 100k and
    400k iterations in CODEGEN_call_result_container_never_freed — is
    the `len()`-and-drop shape, which is the common one."""
    return _list_str_uses_ok(fn_body, name)


# Read-only builtins that read a container without handing any of its contents
# back. `str` is here (unlike `_NONRETAINING_BUILTINS`, where it is not): for a
# LIST `str(x)` is `repr(x)`, which builds a new string from the contents; the
# string-identity case that excluded it there is a different question.
_LIST_READ_BUILTINS = frozenset(['len', 'repr', 'str', 'print', 'bool',
                                 'hash', 'id'])
# Comparison operators only. `+`/`*` are absent on purpose: `parts + other`
# builds a list that SHARES the element pointers.
_LIST_SAFE_CMP = frozenset(['==', '!=', '<', '>', '<=', '>='])


def _list_str_uses_ok(node, name: str, seen: bool = False) -> bool:
    """`seen` is True when this subtree has already been accepted by a
    recognised read-only parent (the argument of `len(name)`, an operand of a
    comparison), so a bare `name` inside it is a use that is fine rather than
    one that hands an element out."""
    if isinstance(node, (list, tuple)):
        for item in node:
            if not _list_str_uses_ok(item, name, False):
                return False
        return True
    if not _is_node(node):
        return True
    # The binding itself: the target is not a use of the value.
    if isinstance(node, N.VarDecl) and _as_str(node.name) == name:
        return _list_str_uses_ok(node.value, name, False)
    if (isinstance(node, (N.AssignStmt, N.AugAssignStmt))
            and isinstance(node.target, N.IdentExpr)
            and _as_str(node.target.name) == name):
        return _list_str_uses_ok(node.value, name, False)
    if isinstance(node, N.CallExpr) and isinstance(node.func, N.IdentExpr) \
            and _as_str(node.func.name) in _LIST_READ_BUILTINS:
        for a in node.args:
            if not _list_str_uses_ok(a, name, True):
                return False
        for kw in (node.kwargs or []):
            if not _list_str_uses_ok(kw[1], name, True):
                return False
        return True
    if isinstance(node, N.ExprStmt):
        return _list_str_uses_ok(node.value, name, True)
    if isinstance(node, N.BinaryOp) and node.op in _LIST_SAFE_CMP:
        return (_list_str_uses_ok(node.left, name, True)
                and _list_str_uses_ok(node.right, name, False))
    if isinstance(node, N.CompareChain):
        for o in node.operands:
            if not _list_str_uses_ok(o, name, True):
                return False
        for op in (node.ops or []):
            if op not in _LIST_SAFE_CMP:
                return False
        return True
    if isinstance(node, N.UnaryOp) and node.op == 'not':
        return _list_str_uses_ok(node.operand, name, True)
    if isinstance(node, (N.IfStmt, N.WhileStmt, N.TernaryExpr)):
        for f in dataclasses.fields(node):
            v = getattr(node, f.name)
            if not _list_str_uses_ok(v, name, f.name == 'condition'):
                return False
        return True
    if isinstance(node, N.IdentExpr):
        return seen or _as_str(node.name) != name
    for f in dataclasses.fields(node):
        v = getattr(node, f.name)
        if v is None:
            continue
        if not _list_str_uses_ok(v, name, False):
            return False
    return True


def lambda_value_owned(fn_body, name: str) -> bool:
    """True iff the callable local `name` may be freed at scope exit TOGETHER
    with the environment it captured, i.e. nothing can name it except the call
    it is written for.

    A capturing lambda's value is a `MojoBoundMethod` wrapping a `malloc`'d
    environment: two allocations and a `_reg_bound_method` entry per creation,
    ~74 B/iteration measured over 100k and 400k iterations in the
    capturing-lambda env-leak probe. That object dies
    with the scope that made it only if the scope is its last holder, and
    "holder" here is narrow: the ONLY acceptable mention of `name` after its
    binding is as the CALLEE of a call (`f(x)`). Everything else can keep the
    pointer past the free —
      `g = f`, `return f`, `kept.append(f)`, `f` in a list/tuple display,
      `f` captured by another `lambda`/`def`, `f.attr`, `f[0]`, or a call
      through a container it was put into — and is rejected.

    The binding itself must be a `lambda` expression and there must be exactly
    one: a second assignment is a second value with an independent lifetime,
    and a non-lambda RHS is some other callable whose allocation the free does
    not know the shape of (a bare function pointer, or a bound method whose
    `self` is somebody's receiver — that one is `mojo_bound_method_free`, not
    this, see runtime/fire_runtime.c).

    Deliberately separate from the container candidate analysis rather than
    folded into it: a function containing a `lambda` is excluded from that one
    outright (`_is_free_eligible_function`), because inside a closure the
    receiver rules that make `d[k]`/`d.x`/`d[a:b]`/`for x in d` safe are not
    safe, and lifting that exclusion is a separate piece of work. This rule
    asks nothing about containers, so it holds on a body the container analysis
    refuses to look at."""
    return _lambda_uses_ok(fn_body, name)


def call_value_owned(fn_body, name: str) -> bool:
    """True iff the callable local `name` that is bound to a CALL RESULT (a
    callee proven to return a fresh closure, see `returns_fresh_closure`) may
    be freed at scope exit TOGETHER with the closure the call returned — its
    environment and the `{mut}` boxes it holds — i.e. `mojo_closure_free`.

    This is the caller-side half of the escaping-closure ownership: the value
    leaves the CALLEE, and the question "is the caller its last holder?" is the
    same one `lambda_value_owned` asks of a local lambda, except the binding is
    a call (`var f = make_counter(r)`) rather than a `lambda`. Everything else
    is identical and fail-closed: the only acceptable mention of `name` after
    its binding is as the CALLEE of a call (`f(x)`); `g = f`, `return f`,
    `kept.append(f)`, a display, `f.attr`, `f[0]`, or a capture by another
    `lambda`/`def` all keep the value alive (today's leak, never a wrong free).
    """
    return _lambda_uses_ok(fn_body, name, binding_is_lambda=False)


def nested_def_env_owned(fn_body, name: str) -> bool:
    """True iff the environment `_alloc_<name>_env()` allocated for a nested
    `def name` may be freed when the enclosing function returns.

    The same rule `lambda_value_owned` applies to a capturing lambda's value,
    and for the same reason: the environment dies with the scope that made it
    only if that scope is its last holder, and "holder" is narrow — the ONLY
    acceptable mention of `name` is as the CALLEE of a call. `return inner(1)
    + inner(2)` (one env, two calls, the shape of a nested `def` whose
    environment is created and called without ever being bound to a local —
    measured at +16 B/iteration) qualifies; `g = inner`, `kept.append(inner)`,
    `return inner`, `inner.attr` and a mention inside any nested
    `lambda`/`def` (whose own environment can outlive this scope) do not.

    What is DIFFERENT from a capturing lambda, and why this is its own name
    rather than a second rule:

    * a capturing lambda's value is a `MojoBoundMethod *` PLUS the env, one
      allocation unit freed by `mojo_closure_free` (which also drops the
      `_reg_bound_method` entry — freeing the object without it makes
      `mojo_is_bound_method` report whatever the allocator hands back next);
    * a nested `def` produces NO bound method at all. Its call sites are
      DIRECT (`helper_inner (_env_inner, 1)`), the env var is
      function-scoped, and the value is a plain `malloc` block — so the
      teardown is a bare `free` and the unwind entry is `MOJO_CLEANUP_PTR` /
      `mojo_cleanup_push_ptr` ("a plain malloc/calloc block: a struct
      instance"). `mojo_closure_free` would be WRONG here: it would treat a
      `helper_inner_env *` as a `MojoBoundMethod` and free two words of it.

    So it is the same question with a different teardown, which is exactly
    what `lambda_value_owned`'s own docstring means by "This rule asks
    nothing about containers, so it holds on a body the container analysis
    refuses to look at" — this one asks nothing about a callable VALUE,
    because there is none.
    """
    # The `def` must be a DIRECT statement of the owning function's body, not
    # nested in an `if`/loop/`try`/`with`. The env's cleanup thunk is pushed
    # at the `def` statement and `emit_return_frees` frees-and-cancels it at
    # EVERY later `return` in the function -- which is only sound when the `def`
    # has run on every path to that return. A `def` inside one arm of an `if`
    # (or a loop that may not iterate, or a `try` whose handler returns after
    # the unwind already freed it) breaks that: the other arms' returns freed an
    # env that was never allocated and cancelled a thunk nobody pushed, driving
    # the cleanup-stack top below -1 so the next push wrote BEFORE the array --
    # onto an unrelated static table. Real: `lower_binary`'s nested
    # `class_member_and_name` (the self-hosted compiler's own `a == b` lowering)
    # and `ModuleLoader.load_module_from_path`'s `_scan_source`, whose whole
    # body is a `try`. A top-level `def` is executed before anything after it,
    # which is the dominance the free needs.
    if not _def_is_toplevel_statement(fn_body, name):
        return False
    return _lambda_uses_ok(fn_body, name)


def _def_is_toplevel_statement(fn_body, name: str) -> bool:
    """True iff `fn_body` (the owner's statement list) has exactly one `def
    name` and it is one of that list's own statements."""
    top = 0
    for st in fn_body:
        if isinstance(st, N.FunctionDef) and _as_str(st.name) == name:
            top += 1
    if top != 1:
        return False
    return _count_defs_named(fn_body, name) == 1


def _count_defs_named(node, name: str) -> int:
    """How many `def name` statements `node` contains at any depth."""
    if isinstance(node, (list, tuple)):
        n = 0
        for item in node:
            n += _count_defs_named(item, name)
        return n
    if not _is_node(node):
        return 0
    n = 0
    if isinstance(node, N.FunctionDef) and _as_str(node.name) == name:
        n = 1
    for f in dataclasses.fields(node):
        n += _count_defs_named(getattr(node, f.name), name)
    return n


def _lambda_uses_ok(node, name: str, as_callee: bool = False,
                    binding_is_lambda: bool = True) -> bool:
    if isinstance(node, (list, tuple)):
        for item in node:
            if not _lambda_uses_ok(item, name, False, binding_is_lambda):
                return False
        return True
    if not _is_node(node):
        return True
    if isinstance(node, N.VarDecl) and _as_str(node.name) == name:
        # The binding: a lambda local binds a `lambda`; a call-bound local binds
        # a CALL RESULT (a callee proven to return a fresh closure). Anything
        # else is a second value we do not own.
        return (isinstance(node.value, N.LambdaExpr) if binding_is_lambda
                else isinstance(node.value, N.CallExpr))
    if (isinstance(node, (N.AssignStmt, N.AugAssignStmt))
            and isinstance(node.target, N.IdentExpr)
            and _as_str(node.target.name) == name):
        return False        # a rebinding: a second value, independently owned
    if isinstance(node, N.CallExpr):
        if not _lambda_uses_ok(node.func, name, True, binding_is_lambda):
            return False
        for a in node.args:
            if not _lambda_uses_ok(a, name, False, binding_is_lambda):
                return False
        for kw in (node.kwargs or []):
            if not _lambda_uses_ok(kw[1], name, False, binding_is_lambda):
                return False
        return True
    if isinstance(node, N.IdentExpr):
        return as_callee or _as_str(node.name) != name
    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        # A nested scope that MENTIONS `name` captures it into its environment,
        # and that environment can outlive this scope — the exact hazard this
        # rule exists to prevent. Reject on the mention, whatever shape it has
        # inside (a call position included).
        return not _mentions_name(node, name)
    for f in dataclasses.fields(node):
        v = getattr(node, f.name)
        if v is None:
            continue
        if not _lambda_uses_ok(v, name, False, binding_is_lambda):
            return False
    return True


def _mentions_name(node, name: str) -> bool:
    if isinstance(node, (list, tuple)):
        for item in node:
            if _mentions_name(item, name):
                return True
        return False
    if not _is_node(node):
        return False
    if isinstance(node, N.IdentExpr):
        return _as_str(node.name) == name
    for f in dataclasses.fields(node):
        if _mentions_name(getattr(node, f.name), name):
            return True
    return False


def _all_nested_scopes(node, out: list) -> None:
    """Every nested `def`/`lambda` at any depth under `node`, in order."""
    if isinstance(node, (list, tuple)):
        for item in node:
            _all_nested_scopes(item, out)
        return
    if not _is_node(node):
        return
    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        out.append(node)
    for f in dataclasses.fields(node):
        _all_nested_scopes(getattr(node, f.name), out)


def _closure_box_names(clo_def) -> tuple:
    """The names a nested `def` closes over BY REFERENCE (its `{mut}` heap
    boxes): its `nonlocal` names plus any explicitly-named `mut` capture-list
    entry. Returns `(names, complete)`; `complete` is False when a bare-
    convention entry (`{mut}` with no name) makes the capture set unknowable,
    in which case the caller must keep the conservative behaviour. A by-value
    capture and a read of an enclosing name are not boxes."""
    names = set()
    complete = True
    for n in _walk_names(clo_def.body):
        if isinstance(n, N.NonlocalStmt):
            for nm in (n.names or []):
                names.add(_as_str(nm))
    if getattr(clo_def, 'has_capture_list', False):
        for entry in (getattr(clo_def, 'captures', None) or []):
            if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                complete = False
                continue
            cap_name, conv = entry[0], entry[1]
            if cap_name is None:
                # `{mut}` / `{var}` — capture whatever the body references; the
                # names are inferred, so a `mut` one is an unknowable box set.
                if _as_str(conv) == 'mut':
                    complete = False
                continue
            if _as_str(conv) == 'mut':
                names.add(_as_str(cap_name))
    return names, complete


def _walk_names(node):
    """Yield every AST node under `node` (depth-first), for the box-name scan."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (list, tuple)):
            stack.extend(n)
            continue
        if not _is_node(n):
            continue
        yield n
        for f in dataclasses.fields(n):
            stack.append(getattr(n, f.name))


def returns_fresh_closure(fn: N.FunctionDef) -> bool:
    """True iff EVERY call to `fn` provably returns a brand-new CAPTURING
    closure that nothing else can reference, so the CALLER may own the value —
    and, with it, the environment and the `{mut}` boxes it holds — freeing all
    of them at the caller's scope exit.

    This is the escaping counterpart of `lambda_value_owned`/`nested_def_env_
    owned`: those ask of a local whether it may be freed at ITS scope's exit,
    and this asks of the value that LEAVES the function whether the caller
    becomes its sole owner. Every condition closes fail-closed, because a wrong
    answer is a use-after-free (the caller frees a box or environment another
    holder still reads) while a missed answer is today's leak:
      - `fn` is a plain function (not async/a generator/decorated) whose body
        ends in a terminator and whose EVERY `return` hands back the same
        local, by name — a bare return, a returned call or display, or two
        returns of two different closures all refuse;
      - that local is a capturing nested `def` declared in `fn`'s own body —
        the value a `return <name>` of a non-capturing `def` hands out is a
        bare function pointer, which `mojo_closure_free` would misread as a
        bound method, so the `def` must close over at least one box;
      - that `def` is the ONLY nested scope in `fn`'s body, so it is the sole
        captor of every box it holds (a sibling closure — or a lambda, whose
        capture set is not parsed into names — sharing a box would outlive the
        free, and this cannot tell the two apart);
      - none of the boxes the `def` closes over is named anywhere in `fn`'s
        own body outside the `def`: a store, a second return, a pass-on or a
        subscript would keep a box alive past the returned closure, so any
        mention at all is refused rather than judged.
    """
    if getattr(fn, 'is_async', False) or getattr(fn, 'is_generator', False) \
            or fn.decorators:
        return False
    if not fn.body or not _block_terminates(fn.body):
        return False
    rets = []
    _collect_returns(fn.body, rets)
    if not rets:
        return False
    names = set()
    for r in rets:
        v = r.value
        if v is None or not isinstance(v, N.IdentExpr):
            return False
        names.add(_as_str(v.name))
    if len(names) != 1:
        return False
    clo_name = names.pop()
    clo_def = None
    for st in fn.body:
        if isinstance(st, N.FunctionDef) and _as_str(st.name) == clo_name:
            if clo_def is not None:
                return False   # two `def <name>` in the body: which escapes?
            clo_def = st
    if clo_def is None:
        return False
    box_names, complete = _closure_box_names(clo_def)
    if not complete or not box_names:
        return False
    scopes = []
    _all_nested_scopes(fn.body, scopes)
    for s in scopes:
        if s is not clo_def:
            return False
    for box in box_names:
        if _box_leaves_body(fn.body, box, clo_def):
            return False
    return True


def _box_leaves_body(fn_body, box: str, clo_def) -> bool:
    """True iff `box` is named in `fn_body` anywhere other than inside the
    returned `clo_def` — the only place it may be read or written. The
    declaration (`var box = ...`) names it through a string field, not an
    `IdentExpr`, so it does not count; any OTHER mention (a store, a pass, a
    subscript, a second return) would hand the box out and keep it alive past
    the returned closure."""
    def check(node) -> bool:
        if isinstance(node, (list, tuple)):
            return any(check(item) for item in node)
        if not _is_node(node):
            return False
        if node is clo_def:
            return False        # the returned closure's body is its own territory
        if isinstance(node, N.IdentExpr):
            return _as_str(node.name) == box
        for f in dataclasses.fields(node):
            if check(getattr(node, f.name)):
                return True
        return False
    return check(fn_body)


def _key_view_source(it, name: str) -> str:
    """'keys' when the iterable `it` walks `name`'s keys/elements (`name` or
    `name.keys()`), 'items' for `name.items()`, else ''."""
    if isinstance(it, N.IdentExpr) and _as_str(it.name) == name:
        return 'keys'
    if (isinstance(it, N.CallExpr) and isinstance(it.func, N.MemberExpr)
            and isinstance(it.func.obj, N.IdentExpr) and _as_str(it.func.obj.name) == name
            and not it.args and _as_str(it.func.member) in ('keys', 'items')):
        return _as_str(it.func.member)
    return ''


def _target_key_names(target, source: str) -> list:
    """The loop variables that hold a KEY view of the dict (all of them for
    `keys`; the first slot, or a lone pair variable, for `items`)."""
    t = _as_str(target).strip()
    if t.startswith('(') and t.endswith(')'):
        t = t[1:-1]
    names = [p.strip() for p in t.split(',') if p.strip()]
    if source == 'items' and len(names) > 1:
        return names[:1]
    return names


def key_views_consumed(fn_body, name: str) -> bool:
    """True iff a dict or set local `name` may be freed at scope exit without
    leaving a dangling key. A dict OWNS its key strings and a set OWNS its string
    elements: `for k in d`, `d.keys()` and `d.items()` hand out pointers into
    them, so a loop variable that is appended, returned or stored would outlive
    the free. Every such variable must therefore be `_name_uses_consumed`
    throughout the function; iterating `name` any other way (a comprehension,
    `.keys()` outside a `for`, `.popitem()`) is rejected outright."""
    keyvars = []
    if not _collect_key_views(fn_body, name, keyvars):
        return False
    for kv in keyvars:
        if not _name_uses_consumed(fn_body, kv, False):
            return False
    return True


def _collect_key_views(node, name: str, keyvars: list) -> bool:
    if isinstance(node, (list, tuple)):
        for item in node:
            if not _collect_key_views(item, name, keyvars):
                return False
        return True
    if not _is_node(node):
        return True
    if isinstance(node, N.ForStmt):
        src = _key_view_source(node.iterable, name)
        if src != '':
            for kn in _target_key_names(node.target, src):
                keyvars.append(kn)
            return (_collect_key_views(node.body, name, keyvars)
                    and _collect_key_views(node.else_body, name, keyvars))
    if isinstance(node, N.Generator) and _key_view_source(node.iterable, name) != '':
        return False
    if (isinstance(node, N.CallExpr) and isinstance(node.func, N.MemberExpr)
            and isinstance(node.func.obj, N.IdentExpr) and _as_str(node.func.obj.name) == name
            and _as_str(node.func.member) in ('keys', 'items', 'popitem', '__iter__')):
        return False        # a key view outside a `for` header
    for f in dataclasses.fields(node):
        if not _collect_key_views(getattr(node, f.name), name, keyvars):
            return False
    return True


def _sacc_decl_value_ok(value) -> bool:
    """A declaration may start a string accumulator from a plain string literal
    or from `String(<plain string literal>)`, the two spellings a string local
    is written with. Both are static text, which is why the declaration copies
    the value to the heap (`mojo_str_own`) instead of aliasing it."""
    if isinstance(value, N.CallExpr):
        if not (isinstance(value.func, N.IdentExpr) and value.func.name == 'String'
                and len(value.args) == 1 and not value.kwargs):
            return False
        value = value.args[0]
    return (isinstance(value, N.StringLiteral) and not value.is_interpolated
            and not value.is_bytes and not value.is_tstring)


def _sacc_qualifies(fn: N.FunctionDef, name: str) -> bool:
    """Whether `name`, declared by a top-level `var` of `fn`, is a string
    accumulator: every mention of it in the whole body is one of the shapes
    below, and there is at least one reassignment.

      * the declaration itself (the only binding);
      * `name = name + e`, where `e` does not mention `name`;
      * an operand of a read-only binary operator (`+`, `==`, ...), which
        returns a new value and keeps no reference to its operands;
      * `return name`, which transfers the value to the caller;
      * an argument of `len(...)` / `print(...)`, which keep nothing.

    Counting is over-inclusive on purpose (`_count_name`): anything the walk
    does not recognise, including a mention inside a nested `def`, a lambda,
    an f-string, a `for` target or a `del`, makes the total exceed the
    recognised count and disqualifies the name. Over-freeing is a use-after-
    free, so the rule errs toward keeping a value alive."""
    body = fn.body
    total = _count_name(body, name)
    decls = 0
    accumulates = 0
    sanctioned = 0
    for node in _walk_names(body):
        if isinstance(node, N.VarDecl):
            if _count_name(node.name, name) > 0:
                decls += 1
                sanctioned += 1
        elif isinstance(node, N.AssignStmt):
            tgt = node.target
            if isinstance(tgt, N.IdentExpr) and tgt.name == name:
                v = node.value
                if (not node.is_alias and isinstance(v, N.BinaryOp) and v.op == '+'
                        and isinstance(v.left, N.IdentExpr) and v.left.name == name
                        and _count_name(v.right, name) == 0):
                    accumulates += 1
                    # The target only; the left operand is counted as a read-
                    # only operand of the `+` below.
                    sanctioned += 1
        elif isinstance(node, N.BinaryOp):
            if node.op in _READ_ONLY_BINOPS:
                for side in (node.left, node.right):
                    if isinstance(side, N.IdentExpr) and side.name == name:
                        sanctioned += 1
        elif isinstance(node, N.ReturnStmt):
            if isinstance(node.value, N.IdentExpr) and node.value.name == name:
                sanctioned += 1
        elif isinstance(node, N.CallExpr):
            if isinstance(node.func, N.IdentExpr) and node.func.name in ('len', 'print'):
                for arg in node.args:
                    if isinstance(arg, N.IdentExpr) and arg.name == name:
                        sanctioned += 1
    return decls == 1 and accumulates >= 1 and total == sanctioned


def analyze_str_accumulators(fn: N.FunctionDef) -> set:
    """The local string names of `fn` that are OWNED ACCUMULATORS: a string
    built up by reassignment (`out = out + ch` in a loop) that the function
    owns outright, so each reassignment may free the value it replaces.

    Only a top-level `var name = <string literal>` (or `String(<literal>)`)
    declaration qualifies a name, and `_sacc_qualifies` decides the rest. The
    declaration runs once, before any use, so the name is bound on every path
    that reaches a use; parameters are excluded, as in `_scan_function`.

    Codegen (emit_stmts / emit_infra) then keeps the invariant the free relies
    on: the declaration copies its literal to the heap, and every later store
    frees the previous value. A name in this set is never freed at function
    exit: a `return name` hands it to the caller, and any other exit path
    keeps today's leak, which is the safe direction."""
    params = set()
    for pname, _ in fn.params:
        params.add(pname.lstrip('*'))
    out = set()
    for stmt in fn.body:
        if not isinstance(stmt, N.VarDecl) or not isinstance(stmt.name, str):
            continue
        name = stmt.name
        if name in params or not _sacc_decl_value_ok(stmt.value):
            continue
        if _sacc_qualifies(fn, name):
            out.add(name)
    return out


def _exc_name_text(x) -> str:
    """The text of a handler name/type field, which producers spell as a
    plain string or, for a bare identifier type, an `IdentExpr`."""
    if isinstance(x, str):
        return x
    if isinstance(x, N.IdentExpr):
        return _as_str(x.name)
    return ''


def _starts_lower(s: str) -> bool:
    """Does `s` start like a bind-all NAME (`e`, `caught_err`, `_exc`): an ASCII
    lowercase letter, an underscore, or a non-ASCII lowercase letter?

    The positive form of the question `_exc_candidate_name` asks (it used to be
    `not _starts_upper(et)`, an ASCII range test that replaced a slice-then-
    `.isupper()` that answered False in the compiled compiler), because the
    negative form was also True for a string that is not
    text at all. The compiled parser stores the `exc_type` of `except
    ValueError:` as a boxed word (its local holds a str, a list, an expression
    and None, so it is a tagged word), `_exc_name_text` hands that box back as
    the "string" (its `isinstance(x, str)` unwraps the box and answers True,
    and the return is the box itself, not its payload), and the box's first
    byte is the 0x01 of its magic: not upper, so the typed nameless handler
    looked like a bind-all `except e:` and `analyze_bare_exc_handlers` never
    listed it -- no `mojo_exc_obj_get` capture at handler entry in
    flow/13, 15, 16, 18, 41, 43, funcs/20, 29, params/08, min/try_except and
    classes/25. A lowercase-identifier start is true of no box."""
    if len(s) == 0:
        return False
    c: int = ord(s[0])
    if c < 128:
        return (c >= 97 and c <= 122) or c == 95
    return s[0].islower()


def _exc_candidate_name(handler) -> str:
    """The local `handler` binds the caught exception to, as this analysis
    can tell without a symbol table, or '' when it binds nothing.

    `except ... as e:` carries the name in `handler.name`. The bind-all
    idiom `except e:` reaches this analysis with the name in `exc_type`
    only from producers that did not resolve it (the parser already puts
    it in `name`); there it is told apart from a real type name by case --
    exception types are capitalized (`ValueError`), bind names are
    ordinary identifiers (`e`, `caught_err`). Codegen re-resolves the
    binding with the real symbol table (`_handler_bind_name`) and only
    frees when that resolution is in the returned set, so a misread here
    can only lose a free, never invent one."""
    nm = _exc_name_text(handler.name)
    if nm:
        return nm
    et = _exc_name_text(handler.exc_type)
    if et and _starts_lower(et):
        return et
    return ''


def _exc_own_handlers(node, out: list) -> None:
    """Append every `ExceptHandler` under `node` that sits in `node`'s own
    scope -- not inside a nested `def`/`lambda`, whose handlers belong to
    that nested function's own analysis."""
    if isinstance(node, (list, tuple)):
        for item in node:
            _exc_own_handlers(item, out)
        return
    if not _is_node(node):
        return
    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        return
    if isinstance(node, N.ExceptHandler):
        out.append(node)
    for f in dataclasses.fields(node):
        _exc_own_handlers(getattr(node, f.name), out)


def _exc_mentions_text(node, needle: str) -> bool:
    """True iff any string leaf under `node` contains `needle`."""
    if isinstance(node, str):
        return needle in node
    if isinstance(node, (list, tuple)):
        for item in node:
            if _exc_mentions_text(item, needle):
                return True
        return False
    if not _is_node(node):
        return False
    for f in dataclasses.fields(node):
        if _exc_mentions_text(getattr(node, f.name), needle):
            return True
    return False


def _exc_sanctioned_count(node, name: str, in_handler: bool) -> int:
    """How many mentions of `name` under `node` are reads that cannot retain
    the exception object, given `in_handler` (this subtree runs inside a
    handler body/finally binding `name`, so a mention here still executes
    before that handler's fall-through free):

      * an operand of a read-only binary operator (the same `_READ_ONLY_
        BINOPS` as the string-accumulator rule: every one returns a new
        value and keeps no reference to its operands);
      * an argument of `len(...)` / `print(...)`, which keep nothing.

    Everything else -- a store, a call argument, `str(name)` (the identity
    on the message string, so it aliases), a member/subscript read such as
    `name.args`, a return, a mention inside a nested scope, a mention
    outside the handler binding it -- is simply not counted, so the
    caller's total-vs-sanctioned comparison disqualifies the name. The
    walk does not descend into a nested `def`/`lambda` at all: a closure
    capturing `name` could read it after the handler, which is exactly
    the use-after-free this rule exists to refuse."""
    if isinstance(node, (list, tuple)):
        n = 0
        for item in node:
            n += _exc_sanctioned_count(item, name, in_handler)
        return n
    if not _is_node(node):
        return 0
    if isinstance(node, (N.FunctionDef, N.LambdaExpr)):
        return 0
    if isinstance(node, N.TryStmt):
        n = _exc_sanctioned_count(node.body, name, in_handler)
        binds = False
        for h in node.handlers or []:
            hb = _exc_candidate_name(h) == name
            if hb:
                binds = True
            n += _exc_sanctioned_count(h.body, name, in_handler or hb)
        if node.else_body:
            n += _exc_sanctioned_count(node.else_body, name, in_handler)
        if node.finally_body:
            # The finally copy emitted for the handler binding `name` runs
            # before that handler's fall-through free, so it inherits the
            # sanctioned territory (codegen emits the free after it).
            n += _exc_sanctioned_count(node.finally_body, name, in_handler or binds)
        return n
    n = 0
    if in_handler:
        if isinstance(node, N.BinaryOp) and node.op in _READ_ONLY_BINOPS:
            for side in (node.left, node.right):
                if isinstance(side, N.IdentExpr) and _as_str(side.name) == name:
                    n += 1
        elif isinstance(node, N.CallExpr):
            if isinstance(node.func, N.IdentExpr) \
                    and _as_str(node.func.name) in ('len', 'print'):
                for arg in node.args or []:
                    if isinstance(arg, N.IdentExpr) and _as_str(arg.name) == name:
                        n += 1
    for f in dataclasses.fields(node):
        n += _exc_sanctioned_count(getattr(node, f.name), name, in_handler)
    return n


def analyze_exc_bindings(fn: N.FunctionDef) -> set:
    """The handler-bound names of `fn` whose caught exception object may be
    freed (`mojo_exc_free`) at the handler's fall-through exit: every binding
    of the name is an `except ... as name` (or bind-all) handler in `fn`'s
    own scope, the name is not a parameter, and EVERY mention of it in the
    whole body is the binding itself or a sanctioned read inside such a
    handler (`_exc_sanctioned_count`). Counting is `_count_name`'s
    over-inclusive walk against that sanctioned count, exactly as in
    `_sacc_qualifies`, so any shape this analysis does not recognise -- a
    store (`kept.append(e)`), a pass to a call, `str(e)`, `e.args`, a
    return, a nested-scope capture -- disqualifies the name for the whole
    function. Qualification is per NAME, not per handler: two handlers
    binding `e` are freed only if both are clean, which is the safe
    direction and matches how codegen consumes the set.

    A body mentioning `exc_info` anywhere disqualifies every name: that is
    a second channel that can hand out the live exception object without
    ever naming the binding. (On the compiled path `sys.exc_info()` does
    not lower today, but the free must not depend on that staying true.)"""
    if _exc_mentions_text(fn.body, 'exc_info'):
        return set()
    params = set()
    for pname, _ in fn.params:
        params.add(pname.lstrip('*'))
    handlers = []
    _exc_own_handlers(fn.body, handlers)
    candidates = set()
    for h in handlers:
        cn = _exc_candidate_name(h)
        if cn:
            candidates.add(cn)
    out = set()
    for name in candidates:
        if name in params:
            continue
        bindings = 0
        for h in handlers:
            if _exc_candidate_name(h) == name:
                bindings += 1
        sanctioned = _exc_sanctioned_count(fn.body, name, False)
        if bindings >= 1 and _count_name(fn.body, name) == bindings + sanctioned:
            out.add(name)
    return out


def exc_handler_key(handler: N.ExceptHandler) -> str:
    """The identity of one handler in `analyze_bare_exc_handlers`'s result.

    Its source position, not `id(handler)`: an `id()`-keyed set is unreliable
    in the self-hosted compiler (the compiled binary's object ids do not
    survive the set's round trip through the frame), so the nameless-handler
    free silently stopped firing there (funcs/20: `except StopIteration:`
    lost its `mojo_exc_free`). Two `except` clauses never share a position.
    The parser records it (`ExceptHandler.line/col`)."""
    return f'{handler.line}:{handler.col}'


def analyze_bare_exc_handlers(fn: N.FunctionDef) -> list:
    """The `exc_handler_key`s of `fn`'s own-scope handlers that bind NO name -- a bare
    `except:` or a typed `except ValueError:` with no `as` -- whose caught
    exception object codegen may free at the handler's fall-through exit.

    A nameless handler has no name to sanction, so there is no mention to
    audit: nothing in its body can reference the exception object except a
    bare `raise`, and that path longjmps out of the handler without ever
    reaching the fall-through free. Codegen captures `mojo_exc_obj_get()`
    into a temp at handler entry and frees that pointer, so a nested
    handler inside the body (which overwrites and may free its own object,
    clearing the globals) cannot turn this free into freeing the WRONG
    exception (`mojo_exc_free` also refuses to clear globals that no
    longer alias its argument). The one disqualifier is the `exc_info`
    channel, as in `analyze_exc_bindings`.

    This is the extension the bounded-memory repro needs: its handler is a
    bare `except:` (`gimple_loop_scoped_containers_freed_on_exception_
    unwind`), so a named-binding rule alone frees nothing there."""
    if _exc_mentions_text(fn.body, 'exc_info'):
        return []
    handlers = []
    _exc_own_handlers(fn.body, handlers)
    # A list, not a set: the keys are freshly built f-strings, and a set's
    # membership test compares them by ADDRESS in the compiled compiler, so
    # the lookup in emit_stmts never found a key this function had stored.
    out = []
    for h in handlers:
        if not _exc_candidate_name(h):
            out.append(exc_handler_key(h))
    return out


def analyze_module(stmts: list):
    """Returns {qualified_name: set(candidate_local_names)} for every
    function and struct method in a parsed module, where qualified_name
    is the bare function name or "Struct.method"."""
    result = {}
    funcs = {}
    structs = []
    for s in stmts:
        if isinstance(s, N.FunctionDef):
            funcs[s.name] = s
        elif isinstance(s, N.StructDef):
            structs.append(s)

    for s in stmts:
        if isinstance(s, N.FunctionDef):
            cands = analyze_function(s, funcs, {})
            if cands:
                result[s.name] = cands

    for st in structs:
        method_table = {m.name: m for m in st.methods}
        for m in st.methods:
            cands = analyze_function(m, funcs, method_table)
            if cands:
                result[f"{st.name}.{m.name}"] = cands

    return result


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        print("usage: python3 ownership_destruct.py <file.mojo>", file=sys.stderr)
        sys.exit(2)
    path = sys.argv[1]
    src = open(path).read()
    tokens = N.py_tokenize(src)
    stmts = N.Parser(tokens).with_filename(path).parse_module()
    result = analyze_module(stmts)
    if not result:
        print(f"{path}: no destroy candidates found")
    for qname, names in result.items():
        print(f"{path}: {qname}: {sorted(names)}")
