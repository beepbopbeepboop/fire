# Moved from gimple_cpp_async.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""C++20 coroutine generator/async unit generation.

Function-extraction architecture: former GimpleGen methods as
module-level functions taking `gen` first; delegates remain on
the class; cross-module references are qualified.
"""
from __future__ import annotations

import os
import re

from fire_compiler import (
    IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral,
    EllipsisLiteral, NoneLiteral,
    IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr,
    SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr,
    ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension,
    VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt,
    ReturnStmt, RaiseStmt,
    BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt,
    ImportStmt, FromImportStmt,
    IfStmt, WhileStmt, ForStmt,
    FunctionDef, TryStmt, WithStmt,
    ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt,
    GlobalStmt, NonlocalStmt, DelStmt, MatchStmt,
    StructDef, TraitDef,
    YieldExpr, YieldFromExpr, AwaitExpr,
    method_receiver_kind,
)
import fire_compiler as N
import regex_compile
import mlir
# Direct imports of fire_compiler's target helpers (not `gimple_ctypes.X`): the
# re-export is invisible to the self-hosted call lowering while this module is
# inside the compiler's own import cycle, and the call became a weak
# "unavailable in compiled mode" stub returning 0.
from fire_compiler import for_target_names
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import (_CPP_CALLABLE_CTYPE, _CPP_CALLABLE_CTYPE_1ARG)
from mojo.middle.calls_shared import _variadic_param_shape, _RUNTIME_CALLABLE_VALUES
import mojo.ir.build as build
from mojo.middle.types import _FOREIGN_CALLABLES
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
from mojo.middle.exprtypes import _cpp_word_of_kind, _fstring_field_names
import mojo.middle.coro as coro_mod
from mojo.middle.exprtypes import _walk_ast_invalidate
import gimple_codegen
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import mojo.backend_gimple.emit_exprs as gex
import mojo.backend_gimple.cpp_core as gcc_
from mojo.ir.instr import Instr, render_lines
import mojo.middle.coro as gimple_gen_coro
def _cpp_declared_type(gen, node) -> str | None:
    """C++ type of a node for `in`/`not in` dispatch, when it is a plain
    local/param the coroutine-body `declared` map tracks (set on
    self._cpp_declared by _cpp_stmt before emitting body statements).
    Returns None for anything the body model can't statically type."""
    if isinstance(node, gimple_ctypes.IdentExpr):
        if gen._cpp_declared is not None:
            return gen._cpp_declared.get(node.name)
    # A subscript of a known-typed container keeps the element type
    # (e.g. a str/bytes element indexed off a char* stays char *).
    if isinstance(node, gimple_ctypes.SubscriptExpr) and isinstance(node.obj, gimple_ctypes.IdentExpr):
        bt = gen._cpp_declared_type(node.obj)
        if gimple_ctypes.TypeLattice.is_cstr(bt):
            return 'char'
    return None


def _cpp_known_ptr_struct(gen, g_mtype: str) -> bool:
    """True iff `g_mtype` like `_DeprecatedGenericAlias *` references a real
    opaque struct this translation unit declares — i.e. a runtime opaque
    type in _CPP_OPAQUE_PTR_STRUCTS, or a user-defined mojo `struct` whose
    typedef this compiler emitted (tracked in self.struct_field_types). A
    `X *` whose basename is neither is an opaque Python CLASS used only as
    a type annotation (typing._DeprecatedGenericAlias, etc.); emitting `X
    field;` in the globals struct would be an undeclared-type compile error,
    so callers force such fields to `void *` instead. Used during the
    globals-struct assembly in gen_module."""
    base = g_mtype
    if gimple_ctypes.TypeLattice.ends_in_star(base):
        base = base[:-2]
    base = base.strip().lstrip('*').strip()
    if base in gimple_ctypes._CPP_OPAQUE_PTR_STRUCTS:
        return True
    return base in gen.struct_field_types


def _cpp_struct_ptr_local(gen, name: str) -> str | None:
    """If `name` is a declared local/param in the coroutine body
    currently being emitted whose C++ type is a known struct pointer
    (e.g. 'ArgResolver *'), return the bare struct name; else None.
    Used to pick `->` vs `.` for a non-self member access/method call,
    and to find the struct a method call on `name` belongs to — see
    CODEGEN_generator_struct_typed_param_refused."""
    if gen._cpp_declared is None:
        return None
    ct = gen._cpp_declared.get(name)
    if ct and gimple_ctypes.TypeLattice.ends_in_star(ct):
        sn = ct[:-2]
        if sn in gen.struct_field_types:
            return sn
    return None


def _cpp_is_callable_value_expr(gen, node) -> bool:
    """True for a coroutine-body expression this codegen's callable-value
    declared-type family can represent: an admitted-shape `lambda`
    literal — the shape decision is `gimple_ctypes._cpp_lambda_ctype`,
    the SAME helper `_cpp_expr`'s own LambdaExpr value emission asks, so
    the two cannot drift apart — or a bound-method-as-VALUE read
    (`self.<method>` / `<struct-pointer local>.<method>`, NOT immediately
    called) off a struct whose methods this compile already knows how to
    dispatch through. Used by `_cpp_stmt`'s AssignStmt case to give a
    first-assigned local the right declared type — mirrors (and must stay
    in sync with) `_cpp_expr`'s own LambdaExpr/MemberExpr cases, the
    single source of truth for the actual VALUE emission this type just
    needs to agree with. See
    the (since-fixed) compiled-generator lambda-expression bug."""
    if isinstance(node, gimple_ctypes.LambdaExpr):
        return gimple_ctypes._cpp_lambda_ctype(node) is not None
    if isinstance(node, gimple_ctypes.MemberExpr):
        # `_struct_method_names` (real method names straight off the
        # struct's own AST) is the sole authoritative signal — NOT
        # "absent from struct_field_types" (see `_cpp_expr`'s matching
        # `self.<method>` case for why that alone isn't proof: this
        # file's dynamic-attribute pre-pass synthesizes phantom field
        # entries for unrecognized member reads too, including a real
        # method read as a value like this one). A struct field can't
        # legitimately share a name with one of its own methods, so
        # this check alone — with no field-absence requirement — is
        # both necessary and sufficient, matching `_cpp_expr`'s own
        # method-name-checked-first ordering.
        # A @property getter is EXCLUDED here (mirroring `_cpp_expr`'s
        # own property carve-out): real Python auto-invokes a property
        # on every bare read, so `x = self.<prop>` binds the getter's
        # RESULT, not a callable — the local must get that value's
        # ordinary inferred ctype, not `_CPP_CALLABLE_CTYPE`.
        struct_name = getattr(gen, '_cpp_gen_self_struct', None)
        if struct_name and isinstance(node.obj, gimple_ctypes.IdentExpr) and node.obj.name == 'self':
            return (node.member in gen._struct_method_names.get(struct_name, ())
                    and node.member not in gen._struct_property_names.get(struct_name, ()))
        if isinstance(node.obj, gimple_ctypes.IdentExpr):
            ptr_struct = gen._cpp_struct_ptr_local(node.obj.name)
            if ptr_struct:
                return (node.member in gen._struct_method_names.get(ptr_struct, ())
                        and node.member not in gen._struct_property_names.get(ptr_struct, ()))
    return False


def _cpp_dict_key_access(gen, idx_node, idx_cpp: str) -> tuple[str, str]:
    """The (suffix, key) pair a coroutine-body dict access (the SubscriptExpr
    read/write branches and the `.get()` arm of _cpp_expr/_cpp_stmt) passes to
    the runtime. Append `suffix` to the dict helper's base name and pass `key`:

    * a str index (or a `(char *)` spelling, e.g. a range-for over a
      string-literal tuple, which binds `const char *`) -> ``('', '(char *)(k)')``,
      the plain `char *` helpers;
    * anything else -- an Int, a bool, a tuple/container -> ``('_kw',
      '(int64_t)(k)')``, the `_kw` twin taking the raw key word.

    The second arm is load-bearing. An integer key lives in the runtime's
    integer domain, which `_dict_lookup` reaches only through a key the
    integer-text conversion registered (`mojo_int_str_transient`). A fresh
    `mojo_str_from_int(k)` is an unregistered content string, so it NEVER
    matches a slot the plain path stored: `cls._value_map.get(k)` inside a
    compiled generator missed every entry and yielded NULL. The `_kw` twins
    (`_kw_kind`) classify the word the same way the plain path's
    `mojo_dict_get_boxed_kw` does, so the two paths read one slot.

    This is a fresh, self-contained helper rather than _char_to_cstr: that
    method is stateful (it emits GIMPLE lines into the PLAIN path's buffer),
    incompatible with this emitter's text-line-based .cpp translation.
    """
    self_fields = getattr(gen, '_cpp_gen_self_fields', None)
    ictype = gimple_exprtypes._infer_simple_expr_ctype(
        idx_node, gen._cpp_declared, self_fields, gen._async_api)
    if gimple_ctypes.TypeLattice.is_cstr(ictype):
        return "", f"(char *)({idx_cpp})"
    return "_kw", f"(int64_t)({idx_cpp})"

def _cpp_fresh_name(gen, prefix: str = "_mg_t") -> str:
    """Generate a unique C++ variable name for the generator body."""
    gen._cpp_fresh_name_counter += 1
    return f"{prefix}_{gen._cpp_fresh_name_counter}"


def _cpp_stmt_with_break_flag(gen, s, declared: dict, indent: str,
                               brk_var: str) -> list[Instr]:
    """Like _cpp_stmt but intercepts BreakStmt to set brk_var = true before
    breaking, so while/else can detect whether the loop exited via break."""
    if isinstance(s, gimple_ctypes.BreakStmt):
        return [gcc_._cpp_assign_line(brk_var, 'true', indent), gcc_._cpp_ir_line(indent, 'break')]
    return gen._cpp_stmt(s, declared, indent)


def _cpp_with_guard_type_name(gen, expr) -> str | None:
    """The recognized-no-op-guard type name `with EXPR(...):`'s `EXPR`
    resolves to, or None if `expr` isn't a call to a plain name (`Type
    (...)`) or a bracket-parametrized name (`Type[args](...)`,
    `Trace[level](...)`'s own shape) at all."""
    if not isinstance(expr, gimple_ctypes.CallExpr):
        return None
    if isinstance(expr.func, gimple_ctypes.IdentExpr):
        return expr.func.name
    if (isinstance(expr.func, gimple_ctypes.SubscriptExpr)
            and isinstance(expr.func.obj, gimple_ctypes.IdentExpr)):
        return expr.func.obj.name
    # Intrinsic RAII guard: tempfile.TemporaryDirectory()
    if isinstance(expr.func, gimple_ctypes.MemberExpr):
        if isinstance(expr.func.obj, gimple_ctypes.IdentExpr):
            return expr.func.obj.name + '.' + expr.func.member
    return None


def _cpp_iterable_is_delegatable_generator_call(gen, iterable) -> bool:
    """True when `iterable` is a call this compile can potentially
    delegate to via `_cpp_for_generator_delegate` — a bare
    `name(...)` naming a free-function generator, `self.method(...)`
    / `cls.method(...)` naming a generator METHOD on the SAME struct this
    body belongs to (`self._cpp_gen_self_struct`, set by
    `_gen_cpp_generator_unit` while compiling a generator method's body
    — None for a free function, so the method-call branch below naturally
    never matches there), or `<module>.<name>(...)` naming a generator
    compiled in another module of the same whole-program build (resolved
    via the whole-program/cross-module generator registries). Uses
    `self._all_generator_names` (every generator name anywhere in the
    module, computed once up front — see that attribute's own docstring)
    rather than `self._generator_api`/`self._generator_method_api`
    directly, so a callee that's a real generator but hasn't been
    COMPILED yet in this pass still counts as "delegatable" here —
    `_cpp_for_generator_delegate` itself raises
    `_UnsupportedGeneratorShape` for that case, which is exactly what
    gets the caller retried in gen_module's later passes instead of
    silently falling through to the generic (non-generator-aware)
    iterable lowering."""
    if not isinstance(iterable, gimple_ctypes.CallExpr):
        return False
    # `for mo in re.finditer(p, s):` / `for mo in pat.finditer(s):` is a
    # run-time regex LIST (match words), lowered by `_cpp_re_dynamic_
    # call_ex`/`_cpp_re_module_call_ex` plus the indexed-loop arm --
    # never a delegatable generator call. Checked first because the
    # module-alias fallback below otherwise claims EVERY
    # `<module>.<method>(...)` whose receiver is a bound module name
    # (`re` included), and the delegate then refuses it as an
    # untranslated `<module>.<gen>` -- the whole generator refused for
    # a shape the loop arm handles directly. A foreign module's own
    # generator named `finditer` is unaffected: that receiver is
    # canonical-module-bound to a module other than `re` (or a struct/
    # typed receiver), so `_cpp_re_list_iterable_ok` is False there.
    if (isinstance(iterable.func, gimple_ctypes.MemberExpr)
            and iterable.func.member in ('finditer', 'findall')
            and gcc_._cpp_re_list_iterable_ok(gen, iterable)):
        return False
    if isinstance(iterable.func, gimple_ctypes.IdentExpr):
        name = iterable.func.name
        return (name in gen._all_generator_names
                or (name in gen._generator_api))
    if isinstance(iterable.func, gimple_ctypes.MemberExpr):
        _self_struct = getattr(gen, '_cpp_gen_self_struct', None)
        if (_self_struct
                and isinstance(iterable.func.obj, gimple_ctypes.IdentExpr)
                and iterable.func.obj.name in ('self', 'cls')
                and (iterable.func.member in gen._all_generator_names
                     # a method the stack-switch path already compiled
                     # (`__mgco_<S>_<m>_start/_resume/_value/_destroy`: the same four
                     # entry points) is driven exactly like a coroutine one
                     or (_self_struct, iterable.func.member) in gen._generator_method_api)):
            return True
        # `<module>.<name>(...)` — a generator in another module of this
        # whole-program build. `self`/`cls` receivers were handled above.
        if (isinstance(iterable.func.obj, gimple_ctypes.IdentExpr)
                and iterable.func.obj.name not in ('self', 'cls')):
            try:
                _api = gcc_._cpp_resolve_generator_call_api(gen, iterable.func)
            except Exception:
                _api = None
            if _api is not None:
                return True
            _obj = iterable.func.obj.name
            _ma = getattr(gen, '_module_alias_names', None)
            if _ma and _obj in _ma:
                # Not resolved/compiled yet in this pass, but the base is a
                # module alias and the member names some generator in the
                # whole-program build: treat as potentially delegatable so the
                # delegate can raise a retriable UnsupportedGeneratorShape.
                if iterable.func.member in gen._all_generator_names:
                    return True
                return True
        return False
    return False


def _cpp_match_struct_tagged(gen, s, declared: dict, indent: str, names) -> list[Instr]:
    """`match <name>:` where `<name>` is a STRUCT-tagged word (a `for` loop over a
    generator that yields instances of several structs). Each `case C():` tests
    the box's type tag and narrows `<name>` to `C *` for its body; `case _:` is
    the wildcard. Only attribute reads of the narrowed name are compiled (see
    cpp_core._cpx_member_expr); any other use of the name in the body is refused,
    because the word is not a pointer until a class pattern has said which struct."""
    name = s.subject.name
    lines = []
    for match_case in s.cases:
        is_wildcard = not match_case.patterns or any(
            isinstance(p, gimple_ctypes.IdentExpr) and p.name == '_' for p in match_case.patterns)
        cls = None
        if is_wildcard:
            lines.append(gcc_._cpp_ir_line(indent, 'else'))
        else:
            p = match_case.patterns[0] if len(match_case.patterns) == 1 else None
            if not (isinstance(p, gimple_ctypes.CallExpr) and isinstance(p.func, gimple_ctypes.IdentExpr)
                    and not p.args and p.func.name in names):
                raise gimple_exprtypes._UnsupportedGeneratorShape(
                    f"`match {name}:` over a value that holds instances of several "
                    f"structs ({', '.join(sorted(names))}): only `case <Struct>():` "
                    "for one of those structs, and `case _:`, are compiled")
            cls = p.func.name
            lines.append(gcc_._cpp_ir_line(
                indent, 'if',
                f"mojo_read_type_tag(mojo_box_ptr_word({name})) == "
                f"(int64_t){gimple_exprtypes._struct_type_id(cls)}"))
        if cls is not None:
            _check_struct_tag_body(match_case.body, name)
        prev_narrow = gen._cpp_struct_narrow.get(name)
        prev_decl = declared.get(name)
        if cls is not None:
            # The body's own type inference sees `C *`, so `item.title` types as
            # the field it is; the C name itself is still the word (see
            # cpp_core._cpx_member_expr for the unboxing read).
            gen._cpp_struct_narrow[name] = cls
            declared[name] = f"{cls} *"
        try:
            for st in match_case.body:
                lines.extend(gen._cpp_stmt(st, declared, indent + '    '))
        finally:
            if prev_narrow is None:
                gen._cpp_struct_narrow.pop(name, None)
            else:
                gen._cpp_struct_narrow[name] = prev_narrow
            if prev_decl is None:
                declared.pop(name, None)
            else:
                declared[name] = prev_decl
        lines.append(gcc_._cpp_ir_line(indent, 'end'))
    return lines


def _check_struct_tag_body(body, name: str) -> None:
    """Refuse a `case C():` body that uses the struct-tagged `name` other than as
    the object of an attribute read: a bare read, a method call on it, or passing it
    on would read the box where a struct pointer is meant."""
    nodes = [n for st in body for n in coro_mod._walk(st)]
    field_objs = set()
    method_objs = set()
    for n in nodes:
        if isinstance(n, gimple_ctypes.MemberExpr) and isinstance(n.obj, gimple_ctypes.IdentExpr) \
                and n.obj.name == name:
            field_objs.add(id(n.obj))
        if (isinstance(n, gimple_ctypes.CallExpr) and isinstance(n.func, gimple_ctypes.MemberExpr)
                and isinstance(n.func.obj, gimple_ctypes.IdentExpr) and n.func.obj.name == name):
            method_objs.add(id(n.func.obj))
    for n in nodes:
        if isinstance(n, gimple_ctypes.IdentExpr) and n.name == name and (
                id(n) not in field_objs or id(n) in method_objs):
            raise gimple_exprtypes._UnsupportedGeneratorShape(
                f"`{name}` is read other than as `{name}.<field>` inside its "
                "`case` body (a method call, or the whole value); only fields of the "
                "matched struct are compiled")


def _cpp_match_stmt(gen, s, declared: dict, indent: str) -> list[Instr]:
    """`match subject: case p: ... case _: ...` inside a generator body.
    Lowers to a chain of if/else comparisons (switch-style equality),
    mirroring _gen_stmt_MatchStmt's dispatch: each case's patterns are
    OR-ed equality checks against the subject; an empty-pattern or `_`
    case is a wildcard else-branch. A class-pattern `case str(x):`
    (parsed as CallExpr) is approximated as a truthy-subject check with
    `x` bound to the subject — good enough for dataclasses._get_slots's
    `case None:` / `case str(slot):` idiom."""
    if (isinstance(s.subject, gimple_ctypes.IdentExpr)
            and s.subject.name in gen._cpp_struct_tagged_names):
        return _cpp_match_struct_tagged(
            gen, s, declared, indent, gen._cpp_struct_tagged_names[s.subject.name])
    subj = gen._cpp_expr(s.subject)
    lines = []
    for i, match_case in enumerate(s.cases):
        is_wildcard = not match_case.patterns or any(
            isinstance(p, gimple_ctypes.IdentExpr) and p.name == '_' for p in match_case.patterns)
        if is_wildcard:
            lines.append(gcc_._cpp_ir_line(indent, 'else'))
        else:
            conds = []
            for p in match_case.patterns:
                if isinstance(p, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(p.name):
                    conds.append(f"({subj} == 0)")
                elif isinstance(p, gimple_ctypes.CallExpr) and isinstance(p.func, gimple_ctypes.IdentExpr):
                    # class pattern `case C(x)`: bind the capture, and test the
                    # type exactly as `isinstance(subject, C)` does. The class
                    # pattern IS a type test; a truthiness check on the subject
                    # answered "is non-null", so every value matched every case.
                    if p.args and isinstance(p.args[0], gimple_ctypes.IdentExpr):
                        declared[p.args[0].name] = 'int64_t'
                        lines.append(gcc_._cpp_assign_line(p.args[0].name, subj, indent))
                    conds.append(gen._cpp_expr(gimple_ctypes.CallExpr(
                        func=gimple_ctypes.IdentExpr('isinstance'),
                        args=[s.subject, gimple_ctypes.IdentExpr(p.func.name)])))
                else:
                    conds.append(f"({subj} == {gen._cpp_expr(p)})")
            cond = ' || '.join(conds)
            lines.append(gcc_._cpp_ir_line(indent, 'if', cond))
        for st in match_case.body:
            lines.extend(gen._cpp_stmt(st, declared, indent + '    '))
        lines.append(gcc_._cpp_ir_line(indent, 'end'))
    return lines


def _cpp_except_handler_body(gen, handler, caught_var: str, declared: dict,
                              indent: str) -> list[Instr]:
    """Emit one `except ...:` handler's binding + body as C++ lines,
    nested inside the dispatch `if`/`else if` this handler's caller
    (_cpp_try_stmt) already built OUTSIDE the actual `catch` clause (see
    that method's docstring for why). `caught_var` names the local
    `_MojoCppExc` variable — a plain copy taken inside the catch clause
    — holding the exception this handler is running for; `except X as
    e:` binds `e` by reading straight out of it. `declared` is shared
    (not copied) with the enclosing generator body, matching this
    emitter's existing if/while convention (see _cpp_stmt's IfStmt/
    WhileStmt cases) — a name first assigned inside this handler is
    registered globally for the rest of the translation, for better or
    worse consistently with every other nested block here, not a new
    scoping rule invented just for except-handlers."""
    lines = []
    if handler.name:
        # Mirrors _emit_except_handler's own binding convention for the
        # ordinary GIMPLE path: the object slot is a bare message string
        # for every exception this narrow model can raise (see
        # _cpp_raise_stmt), so bind as char * — there is no struct-typed
        # exception payload in this scalar-only generator-body model.
        declared[handler.name] = 'char *'
        lines.append(gcc_._cpp_ir_line(indent, 'decl', f"char *{handler.name} = {caught_var}.msg"))
    gen._cpp_reraise_stack.append(caught_var)
    try:
        for st in handler.body:
            lines.extend(gen._cpp_stmt(st, declared, indent))
    finally:
        gen._cpp_reraise_stack.pop()
    return lines


_Y_SITE = re.compile(r'^(.*?)co_yield /\*Y:([^*]*)\*/ \((.*)\);$')


def _cpp_tag_yield_sites(body_lines: list, tagged_bases=()):
    """The body lines with every `co_yield /*Y:<ctype>*/ (<expr>);` site boxed
    into one int64_t word by its marked ctype (a double as `mojo_box_from_double`,
    a bool as `mojo_box_from_bool`, a string as `mojo_box_from_str`, an int as itself),
    or None when the sites do not form a TAGGED value slot: fewer than two
    different ctypes (a generator whose ONLY yields are None is the one
    single-kind word: its box is `mojo_box_none()`, which the consumers render
    as `None`), a ctype that is not one of the scalar kinds, or a yield with no
    marker (a tuple / delegated / bare yield)."""
    kinds = set()
    out = []
    for ln in body_lines:
        if 'co_yield' not in ln:
            out.append(ln)
            continue
        m = _Y_SITE.search(ln.strip())
        if m is None:
            # A `yield from` of a TAGGED generator forwards that generator's words as
            # they are: they are already boxes by kind, so the site needs no boxing, and
            # it is a word kind of its own beside the marked sites.
            if any(f"co_yield {_tb}_value(" in ln for _tb in tagged_bases):
                kinds.add('word')
                out.append(ln)
                continue
            return None
        # group 1 is any `x = ` prefix a received yield put in front of the
        # co_yield; it is kept, so the sent word still lands in `x`.
        prefix = m.group(1)
        ct = {'int': 'int64_t', 'dbl': 'double', 'str': 'char *',
              'bool': '_Bool', 'bytes': 'MojoBytes *', 'none': 'None'}.get(m.group(2).strip())
        if ct is None:
            return None
        kinds.add(ct)
        indent = ln[:len(ln) - len(ln.lstrip())]
        expr = m.group(3)
        w = _cpp_word_of_kind(ct, expr)
        out.append(f"{indent}{prefix}co_yield {w};")
    if kinds == {'None'}:
        return out
    if len(kinds) < 2 or kinds == {'int64_t', '_Bool'}:
        return None
    return out


def _cpp_tag_struct_yield_sites(body_lines: list):
    """The body lines with every `co_yield /*Y:obj:<Struct>*/ (<expr>);` site boxed
    as a STRUCT word (`mojo_box_from_ptr`, a kind-'o' box that carries the instance
    pointer), for a generator whose yields are instances of two or more different
    structs. Returns `(lines, sorted struct names)`, or None when the sites are not
    all struct-instance sites or fewer than two struct names occur (a single struct
    keeps its own `Struct *` promise and never reaches here)."""
    names = set()
    out = []
    for ln in body_lines:
        if 'co_yield' not in ln:
            out.append(ln)
            continue
        m = _Y_SITE.search(ln.strip())
        if m is None or not m.group(2).strip().startswith('obj:'):
            return None
        names.add(m.group(2).strip()[len('obj:'):])
        indent = ln[:len(ln) - len(ln.lstrip())]
        out.append(f"{indent}{m.group(1)}co_yield mojo_box_from_ptr("
                   f"(int64_t)(intptr_t)({m.group(3)}));")
    if len(names) < 2:
        return None
    return out, sorted(names)


def _delegates_only_to_tagged(gen, fn) -> bool:
    """True when every yield site of generator `fn` is a `yield from <name>(...)` of a
    generator this compile has already registered with a TAGGED value slot (a nested
    generator keyed `(fn.name, name)`, or a module-level one). Such a generator
    forwards that delegate's words unchanged, so its own slot is tagged too and its
    consumers render each word by kind. Any plain `yield`, or a delegate that is not
    tagged, makes it False."""
    sites = [n for n in gimple_exprtypes._walk_own_body(fn.body)
             if isinstance(n, (gimple_ctypes.YieldExpr, gimple_ctypes.YieldFromExpr))]
    if not sites:
        return False
    nested = getattr(gen, '_nested_generator_api', None) or {}
    for n in sites:
        if not isinstance(n, gimple_ctypes.YieldFromExpr):
            return False
        c = n.value
        if not (isinstance(c, gimple_ctypes.CallExpr) and isinstance(c.func, gimple_ctypes.IdentExpr)):
            return False
        api = nested.get((fn.name, c.func.name)) or (gen._generator_api or {}).get(c.func.name)
        if not (api and api.get('tagged')):
            return False
    return True


def _cpp_adapt_word_iter_yields(body_lines: list, value_ctype: str | None) -> list:
    """Rewrite every `/*YFWORD*/`-marked `co_yield` (a `yield from <opaque
    word iterator>` site — see `cpp_core._cpp_yield_from`) to carry the
    generator's FINAL promise type.

    `_cpp_yield_from` runs while the body is emitted, which is BEFORE
    `_generator_yield_ctype` decides the promise type (it needs the local
    types the body walk itself records). Such a site yields a boxed WORD,
    but when another yield site in the same generator is a tuple yield (or a
    tuple-yielding delegate) the promise is `MojoList *` — the word is the
    boxed tuple list, so the emitted `co_yield` must cast it back to that
    pointer. That is exactly the `_iter_filenames` shape (`yield filename,
    ...` beside `yield from items`, where `items` is a first-class iterator
    over the 4-tuples). Any other promise type keeps the word as it is
    (int64_t is the representation every `mojo_iter_word` consumer uses).
    The marker is always stripped, so a type that needs no conversion is
    byte-identical to the unmarked emission."""
    out = []
    for ln in body_lines:
        if '/*YFWORD*/' in ln:
            if gimple_ctypes.TypeLattice.is_list(value_ctype):
                ln = ln.replace('/*YFWORD*/ ', '(MojoList *)(intptr_t)')
            else:
                ln = ln.replace('/*YFWORD*/ ', '')
        out.append(ln)
    return out


def _delegates_first(stmts: list, generator_ids) -> list:
    """`stmts` reordered so a generator that `yield from`s a SIBLING generator of
    the same module comes after it (stable otherwise). The consumer-visible shape
    of a delegating generator (its tuple slots) is the delegate's, and it is only
    known once the delegate has been compiled: Lib/os.py defines `fwalk` BEFORE
    the `_fwalk` it delegates to. Plain loops: this module is self-compiled."""
    by_name = {}
    for st in stmts:
        if isinstance(st, FunctionDef) and id(st) in generator_ids:
            by_name[st.name] = st
    out = []
    placed = set()
    visiting = set()

    def place(st):
        if id(st) in placed or id(st) in visiting:
            return
        visiting.add(id(st))
        for n in gimple_exprtypes._walk_own_body(st.body):
            if (isinstance(n, gimple_ctypes.YieldFromExpr)
                    and isinstance(n.value, gimple_ctypes.CallExpr)
                    and isinstance(n.value.func, gimple_ctypes.IdentExpr)
                    and n.value.func.name in by_name
                    and n.value.func.name != st.name):
                place(by_name[n.value.func.name])
        visiting.discard(id(st))
        if id(st) not in placed:
            placed.add(id(st))
            out.append(st)

    for st in stmts:
        if isinstance(st, FunctionDef) and id(st) in generator_ids:
            place(st)
        else:
            if id(st) not in placed:
                placed.add(id(st))
                out.append(st)
    return out


def _home_generator_context(gen) -> dict:
    """The whole-program generator/import registries `_generator_yield_ctype`
    and `_generator_tuple_yield_slot_ctypes` need to type a
    `yield from module.gen(...)` delegate the same way the emission side's
    `_cpp_resolve_generator_call_api` resolves it (see
    `_yield_from_delegate_ctype`'s module-qualified arm)."""
    return dict(home_generator_api=getattr(gen, '_generator_home_api', None),
                imported_symbols=getattr(gen, 'imported_symbols', None),
                module_alias_names=getattr(gen, '_module_alias_names', None))


def _seed_field_elems_from_appends(gen, struct_name) -> None:
    """Seed `gen._field_elem_types[struct_name]` from `self.<field>.append(x)`
    sites in the struct's own methods, for fields whose element type no
    earlier pass recorded (annotation seeding and emit-time `_lower_list_method`
    seeding both run too late or not at all for the yield-kind scan):
    `TarFile.__iter__` does `yield from self.members` beside
    `yield tarinfo`, and the scan refused the generator because the
    delegate side had no element type while the yield side resolved
    `TarInfo *` (tarfile closure part14). Only a single
    agreeing non-word element type across every append site seeds;
    ambiguous or word-typed fields keep the existing fallbacks."""
    if not struct_name:
        return
    sdef = (getattr(gen, '_struct_def_nodes', None) or {}).get(struct_name)
    if sdef is None:
        return
    seeded = gen._field_elem_types.setdefault(struct_name, {})
    by_field = {}
    _self_fields = gen.struct_field_types.get(struct_name)
    _known_structs = frozenset(gen.struct_field_types.keys())
    for _m in sdef.methods:
        # Per-method assignment-tracked known map (the same overlay the
        # yield-kind scan builds): `tarinfo = self.tarinfo.fromtarfile(..)`
        # types the later `self.members.append(tarinfo)` argument.
        _known: dict = {}
        for _n in gimple_exprtypes._walk_own_body(_m.body):
            if (isinstance(_n, gimple_ctypes.AssignStmt)
                    and isinstance(_n.target, gimple_ctypes.IdentExpr)):
                _vt = gimple_exprtypes._infer_simple_expr_ctype(
                    _n.value, _known, _self_fields, gen._async_api, None,
                    _known_structs, None, gen.func_return_types,
                    self_struct_ctype=f"{struct_name} *")
                if _vt is not None:
                    _known[_n.target.name] = _vt
                continue
            if not (isinstance(_n, gimple_ctypes.CallExpr)
                    and isinstance(_n.func, gimple_ctypes.MemberExpr)
                    and _n.func.member == 'append'
                    and isinstance(_n.func.obj, gimple_ctypes.MemberExpr)
                    and isinstance(_n.func.obj.obj, gimple_ctypes.IdentExpr)
                    and _n.func.obj.obj.name == 'self'
                    and len(_n.args or []) == 1):
                continue
            _fld = gimple_ctypes._as_str(_n.func.obj.member)
            if _fld in seeded:
                continue
            _at = gimple_exprtypes._infer_simple_expr_ctype(
                _n.args[0], _known, _self_fields, gen._async_api, None,
                _known_structs, None, gen.func_return_types,
                self_struct_ctype=f"{struct_name} *")
            if _at is not None:
                by_field.setdefault(_fld, []).append(_at)
    for _fld, _ets in by_field.items():
        _uniq = set(_ets)
        if len(_uniq) == 1:
            _et = next(iter(_uniq))
            if _et and not gimple_ctypes.TypeLattice.is_word(_et):
                seeded[_fld] = _et


def _gen_cpp_generator_unit(gen, fn: gimple_ctypes.FunctionDef,
                             struct_name: str | None = None,
                             extra_captures: list | None = None,
                             struct_def: str | None = None) -> tuple[str, str, str, list]:
    """Translate ONE supported generator FunctionDef into a
    self-contained C++20 coroutine fragment. Returns (cpp_text,
    value_ctype, base_name, param_ctypes). Raises
    _UnsupportedGeneratorShape for anything gen_module's pre-pass didn't
    already rule out via _generator_quick_eligible — this method (not a
    second hand-written checklist) is the actual authority on "is this
    shape compilable", so gen_module's pre-pass calls it directly and
    catches that one exception type to decide supported-vs-refused.

    `struct_name`, when given, means `fn` is a generator METHOD (not a
    free function) on that struct: `fn.params[0]` must be `self`, typed
    as `{struct_name} *` in the emitted C++ — the SAME pointer type an
    ordinary (non-generator) compiled method's `self` already uses (see
    _gen_struct_method's `self.var_types['self'] = f"{struct_name} *"`),
    not a new convention. The struct's C layout (typedef) is already
    emitted once, verbatim, into the main .c/.ci output by gen_module's
    existing struct-typedef emission (from self.struct_field_types) —
    rather than inventing a second representation for the .cpp side,
    gen_module's preamble for self.generated_cpp textually re-emits that
    SAME typedef (see the `_generator_cpp_units`-consuming code near the
    end of gen_module) so both the gcc-compiled .c/.ci and the g++-
    compiled .cpp see byte-identical field layout/order — a plain C
    struct with only scalar/pointer fields is valid, ABI-identical C and
    C++, so no `extern "C"` wrapping or separate mirror definition is
    needed, just the one shared piece of text. Field access is limited
    to `self.<field>` reads of a SCALAR (int64_t/double/_Bool) field —
    see _cpp_expr's MemberExpr case and _infer_simple_expr_ctype's
    self_fields parameter — method calls on self, nested attribute
    chains, and mutating a self field are all out of this step's scope
    and refuse naturally (see _cpp_expr/_cpp_stmt's existing refusal
    paths, unchanged): a call on self.method() is a CallExpr, which
    _cpp_expr has no case for; an assignment to self.field has a
    MemberExpr (not IdentExpr) target, which _cpp_stmt's AssignStmt case
    already refuses.

    Calling convention (opaque handle + 4 extern "C" functions): a
    std::coroutine_handle<Promise> IS already just a wrapped pointer to
    the compiler-allocated coroutine frame (.address()/from_address()
    round-trip it losslessly), so the opaque `MojoGenerator *` the C side
    sees is literally that address reinterpret_cast through an
    incomplete `struct MojoGenerator` — no separate heap-allocated
    wrapper object is needed.
      <base>_start(params...)     -> MojoGenerator*  (constructs, does
                                      NOT run any body code yet --
                                      initial_suspend() is suspend_always.
                                      Parameters (as of the parameter-
                                      support step) are ordinary by-value
                                      C++ function parameters on the
                                      `impl` coroutine function --
                                      std::coroutine_handle's frame
                                      allocation copies them into the
                                      frame itself, the same as any other
                                      C++20 coroutine, so no manual
                                      threading into the promise is
                                      needed: they're simply in scope for
                                      the whole coroutine body, exactly
                                      like a local variable.)
      <base>_resume(MojoGenerator*) -> _Bool  (advances to the next
                                      co_yield or co_return; mirrors this
                                      codegen's existing __has_next__
                                      convention for user __iter__
                                      structs — see _gen_for_struct_iter
                                      — reused rather than inventing a
                                      new "returns 2 things" scheme)
      <base>_value(MojoGenerator*)  -> value_ctype  (the value most
                                      recently produced by _resume;
                                      mirrors __next__'s role in that
                                      same existing convention)
      <base>_destroy(MojoGenerator*) -> void  (coroutine_handle::destroy())
    """
    _has_sd = False
    for _n in gimple_exprtypes._walk_ast(fn):
        if gcc_._cpp_scandir_item(gen, _n) is not None:
            _has_sd = True
    if _has_sd:
        fn = gcc_._cpp_lower_scandir_withs(gen, fn)   # `with scandir(..) as e` -> a real list of DirEntry handles
    gen.func_return_types.setdefault('mojo_list_slice_word', 'MojoList *')
    _saved_self_struct = getattr(gen, '_cpp_gen_self_struct', None)
    gen._cpp_gen_self_struct = struct_name   # the delegatable-call test reads it
    try:
        fn = gcc_._cpp_drain_generator_args(gen, fn)   # `yield from sorted(G(..))` -> drain G first
    finally:
        gen._cpp_gen_self_struct = _saved_self_struct
    if gcc_._cpp_needs_posix_idioms(gen, fn):
        fn = gcc_._cpp_lower_posix_idioms(gen, fn)   # fd-relative posix calls -> runtime calls
    gen._cpp_str_evidence_names = gimple_exprtypes._str_evidence_names(fn)
    gen._cpp_object_params = set()   # parameters declared `object`: dynamic words
    for _opn, _opa in (fn.params or []):
        if _opa == 'object':
            gen._cpp_object_params.add(gimple_ctypes._as_str(_opn))
    gen._cpp_list_word_names = gimple_exprtypes._list_method_names(fn)
    # Expose current function for lowering helpers (e.g. with-open default
    # resolution in cpp_core._cpp_with_stmt).
    gen._cpp_current_fn_node = fn
    gen._cpp_current_func_name = fn.name
    _opa = gcc_._cpp_collect_os_path_aliases(fn)
    if _opa:
        fn = gcc_._cpp_lower_os_path_aliases(fn, _opa)   # `join(a, b)` -> `os.path.join(a, b)`

    # Reset the tuple-yield side channel up front (see its own
    # docstring at __init__) so an early exception/refusal in THIS
    # compile attempt can never leave a PRIOR generator's leftover
    # slot-types list around for some later, unrelated read to pick up.
    gen._cpp_last_tuple_slot_ctypes = None
    gen._cpp_last_mixed_slots = False
    # Same reset convention for the value-carrying-return side channel
    # (see the eligibility computation below).
    gen._cpp_last_has_return_value = False
    # Parameters: only plain scalar (int64_t/double/_Bool) positional
    # params are supported this step. *args/**kwargs and any param whose
    # resolved C type isn't one of those three are refused — string/
    # struct/pointer parameters cross the C++/C boundary with lifetime
    # and ownership questions this narrow step deliberately defers (see
    # the parameter-support step's writeup: "small natural extension of
    # what's already being built" vs. "opens new complexity"). Computed
    # BEFORE value_ctype below so `yield <param>` can resolve the
    # param's real type via _generator_yield_ctype's `known` map instead
    # of always guessing int64_t (see _infer_simple_expr_ctype's
    # docstring) — a double/_Bool param that's yielded (directly, or via
    # a local assigned straight from it, e.g. `v = start`) needs this to
    # actually round-trip correctly, not just type-check.
    param_ctypes: list[tuple[str, str]] = []
    fn_params = list(fn.params or [])
    # A nested SYNC generator that reads an enclosing def's parameter or
    # local (see _nested_generator_captures). This emitter has no capture
    # model for generator frames, so the body would name that variable at
    # file scope and g++ would reject the .cpp. Refuse honestly instead.
    _captured = getattr(gen, '_nested_gen_captures', {}).get(id(fn))
    # `extra_captures` (see _compile_nested_generator_closures) threads the
    # enclosing names this generator reads into its frame as trailing
    # parameters, so a read of them is then an ordinary parameter read. A
    # read it does NOT cover is still refused, exactly as before.
    if _captured and not set(_captured) <= {_cn for _cn, _ in (extra_captures or [])}:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            "is a nested generator that reads enclosing-scope "
            f"variable(s) {', '.join(_captured)}; the coroutine path has no "
            "capture model for a generator defined inside another function "
            "(threading the enclosing variables into the generator frame is "
            "the remaining work)")
    # A `nonlocal` name this generator ASSIGNS is a write to the enclosing
    # def's variable, which a by-value capture cannot carry back. Without
    # this check the write landed on a fresh local of the generator (the
    # enclosing variable was never read, and the generator's own copy starts
    # at zero): a wrong answer with exit 0. Refused honestly instead. A
    # `nonlocal` that is only READ is an ordinary capture (above).
    _nl_written = sorted({_nm for _nd in gimple_exprtypes._walk_own_body(fn.body)
                          if isinstance(_nd, gimple_ctypes.NonlocalStmt)
                          for _nm in _nd.names
                          if _binding_site_count(fn.body, _nm)})
    if _nl_written:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            f"{fn.name}: a generator that assigns enclosing-scope variable(s) "
            f"{', '.join(_nl_written)} through `nonlocal` is not supported (a "
            "generator frame has no by-reference capture to write them back "
            "through)")
    # Increment D guard: a nested async GENERATOR that captures enclosing
    # locals in a shape the A3 capture-box threading cannot reach (driven
    # from a further-nested `async def` sibling's `async for`/await loop).
    # The A3 side records these in `_UNTHREADABLE_NESTED_ASYNC_GENS`, on
    # BOTH backends (mojo/middle/coro.py's `_scan_unthreadable_nested_async_
    # gens`, which runs whether or not the stack-switch lowering does) --
    # it used to be populated only by that lowering, so this guard never
    # fired here and the shape it exists to refuse produced a generated-C++
    # error instead. This emitter has no capture model at all, so
    # emitting one produced a body referencing the captured name in a scope
    # where it does not exist -- a hard "'acc' was not declared in this
    # scope" from the generated .cpp, which blames generated code rather
    # than the program. Refuse honestly instead.
    if (getattr(fn, 'name', None) in gimple_gen_coro._UNTHREADABLE_NESTED_ASYNC_GENS
            or (struct_name and f'{struct_name}_{fn.name}'
                in gimple_gen_coro._UNTHREADABLE_NESTED_ASYNC_GENS)):
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            "is a nested async generator that captures enclosing locals "
            "which are only read from a further-nested `async def` sibling's "
            "`async for`/await drive loop; the capture box cannot be threaded "
            "into a driven consumer (threading it through the async-for "
            "driver is the remaining work)")
    # SHARED ambiguity gate with the A3 stack-switch backend. Both backends
    # fix ONE C value-slot type per generator, so a generator that yields a
    # parameter whose call sites do not all pass the same statically-known
    # kind cannot be represented by either: the slot defaults to int64_t and
    # a yielded float is silently truncated while a yielded string prints as
    # its address. `gimple_gen_coro._scan_callsite_param_kinds` records
    # exactly those params in `_CALLSITE_PARAM_CONFLICTS` (populated once per
    # module, before either backend runs) -- both the provable-disagreement
    # ones and the ones with a call site it could not type at all -- and its
    # own `_eligible` refuses them; this is the same refusal for the C++
    # backend, so neither can silently miscompile what the other rejects. The
    # message is built by the same helper so the two cannot drift. See
    # CODEGEN_coro_yield_kind_unresolved_callsite.
    _bad = gimple_gen_coro._ambiguous_yielded_params(fn, struct_name)
    # A LIST parameter whose call sites disagree on the element type is not
    # ambiguous to this backend: the loop over it reads each slot by the kind
    # the list recorded (`_cpp_mixed_list_params`), so the int64_t value slot
    # carries a box, not a bare word. Every other ambiguous parameter (a
    # scalar, or a call site the static scan could not type at all) still has
    # no sound single slot and is refused below.
    _mixed_ok = set(getattr(gen, '_param_elem_mixed', {}).get(fn.name, ()))
    _bad = set(_b for _b in _bad if _b not in _mixed_ok)
    if _bad:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            gimple_gen_coro._ambiguous_slot_message(_bad, 'compiled'))
    if struct_name is not None:
        # Which receiver, if any, this method takes. Decorator-first: a
        # `@staticmethod`'s first parameter is a REAL argument, so the old
        # "`params[0][0]` must be self/cls" test refused every staticmethod
        # generator outright (Lib/importlib/resources/readers.py's
        # `_resolve_zip_path`), and the earlier free-function filter that
        # was supposed to route it here could not recognise it either. Only a
        # method with NO decorator and a first parameter that is neither
        # `self` nor `cls` remains ambiguous, and is still refused.
        _rcv_kind = method_receiver_kind(fn)
        if _rcv_kind == '' and (getattr(fn, 'decorators', None) or []) \
                and 'staticmethod' not in [
                    gimple_ctypes._as_str(d)
                    for d in (getattr(fn, 'decorators', None) or [])]:
            raise gimple_exprtypes._UnsupportedGeneratorShape(
                f"{fn.name}: a generator method must take `self` or `cls` "
                "as its first parameter, or be a @staticmethod")
        if _rcv_kind == 'cls':
            # @classmethod generator (conventionally-named `cls` first
            # param, same name-convention basis the ordinary compiled
            # path already uses for `cls.method(...)` resolution — see
            # this file's CallExpr lowering, "`cls.method(...)` inside a
            # @classmethod"). Unlike `self`, `cls` names the CLASS
            # object, not an instance — there is no real object behind
            # it in this codegen (see `param_ctypes.append(('cls', ...))`
            # below), so a classmethod generator body that touches `cls`
            # must be checked shape-by-shape: `_cls_refs_supported`
            # allows the two shapes `_cpp_expr`'s MemberExpr/CallExpr
            # `cls.<...>` handling actually supports (a class-level-
            # attribute read via the `self._class_attrs` global
            # redirect; a call to a real compiled classmethod/static
            # method of the enclosing struct) and refuses anything else
            # — a bare `cls` used as a plain value, or a `cls.<attr>`/
            # `cls.<method>(...)` shape neither of those cover — exactly
            # as conservatively as the original blanket "any cls
            # reference -> refuse" check did for every unsupported
            # shape, so nothing can reach _cpp_expr's MemberExpr
            # "non-self member access" fallback (invalid C++ on a
            # scalar) or silently read the placeholder as a real value.
            # See CODEGEN_enum_runtime_class_creation's
            # 2026-08-21 update for the motivating Lib/enum.py
            # `Flag._iter_member_by_value_` shape (previously refused
            # unconditionally here — see the
            # CODEGEN_generator_classmethod_first_param_must_be_self
            # hard-bug doc for that original, narrower carve-out).
            if not gen._cls_refs_supported(fn.body, struct_name):
                raise gimple_exprtypes._UnsupportedGeneratorShape(
                    f"{fn.name}: a @classmethod generator that "
                    "references `cls` in its body in an unsupported "
                    "way is not supported (only a class-level-"
                    "attribute read, or a call to a real compiled "
                    "classmethod/static method of the enclosing "
                    "class, are supported for `cls.<...>` access in a "
                    "compiled generator)")
            # `cls` itself is only ever an opaque, never-dereferenced
            # int64_t placeholder -- every supported access above is
            # resolved purely by NAME (via `struct_name`), never by
            # reading `cls`'s own runtime value -- so this placeholder
            # keeps the emitted C++ signature's parameter COUNT/
            # POSITION correct (call sites already pass the receiver
            # positionally — see the method-call CallExpr lowering's
            # `all_args = [(ot, ov)] + arg_pairs`, which doesn't care
            # what this parameter's name or real value is) without
            # inventing any new class-object representation.
            param_ctypes.append(('cls', 'int64_t'))
        elif _rcv_kind == 'self':
            # Mirrors _gen_struct_method's own convention exactly (see that
            # method's `self.var_types['self'] = f"{struct_name} *"`) — the
            # SAME pointer type an ordinary compiled method's `self` already
            # uses, not a new one.
            param_ctypes.append(('self', f"{struct_name} *"))
        # `_rcv_kind == ''` (a @staticmethod): NO receiver slot at all, and
        # nothing stripped — every declared parameter is a real one. The
        # registered `receiver` key is '' for exactly this case, and the
        # call-site lowering reads it to know not to prepend a receiver.
        if _rcv_kind:
            fn_params = fn_params[1:]
    for pn, pt in fn_params:
        if pn.startswith('**'):
            # **kwargs: represent as a MojoDict* of keyword args
            param_ctypes.append((pn[2:], 'MojoDict *'))
            continue
        if pn.startswith('*'):
            # *args: represent as a MojoList* of positional args
            param_ctypes.append((pn[1:], 'MojoList *'))
            continue
        ctype = gen._param_ctype(pn, pt, fn, self_struct=struct_name)
        # For foreign callable defaults used in generators, pass as word
        try:
            _fc_tbl = _FOREIGN_CALLABLES or {}
            if _fc_tbl and ctype in (_CPP_CALLABLE_CTYPE,
                                     _CPP_CALLABLE_CTYPE_1ARG):
                # Check if it's a known foreign callable
                _pdflt = (getattr(fn, 'param_defaults', None) or {}).get(pn.lstrip('*'))
                if _pdflt is not None:
                    from fire_compiler import MemberExpr, IdentExpr, CallExpr, StringLiteral
                    _qname = None
                    if isinstance(_pdflt, MemberExpr):
                        if isinstance(_pdflt.obj, IdentExpr):
                            _qname = f"{_pdflt.obj.name}.{_pdflt.member}"
                        elif isinstance(_pdflt.obj, CallExpr) and isinstance(_pdflt.obj.func, IdentExpr) and _pdflt.obj.func.name == '__import__':
                            if getattr(_pdflt.obj, 'args', None):
                                _a0 = _pdflt.obj.args[0]
                                if isinstance(_a0, StringLiteral):
                                    _qname = f"{getattr(_a0, 'value', '')}.{_pdflt.member}"
                    if _qname in _fc_tbl or ctype in (_CPP_CALLABLE_CTYPE,):
                        ctype = 'int64_t'
        except Exception:
            pass
        # Read the evidence off THIS FunctionDef, not the module-level table:
        # by the time an imported module's generator unit is emitted, the
        # module's own imports have been compiled (each a `lower()` that
        # refills the bare-name table), so the table describes the last
        # nested module rather than this one. See
        # `coro._compute_pointer_evidence`, which stamps `_ptr_evidence` on
        # every FunctionDef for exactly this reader. No fallback to the
        # table: an unstamped node has no evidence of its own, and the
        # table's entry belongs to whichever module ran last.
        _ptr_ev = getattr(fn, '_ptr_evidence', ())
        if ((gimple_ctypes.TypeLattice.is_cstr(ctype) or (gimple_ctypes.TypeLattice.is_set(ctype) or gimple_ctypes.TypeLattice.is_dict(ctype) or gimple_ctypes.TypeLattice.is_list(ctype)))
                and (pt is None or pt == '')
                and pn in _ptr_ev
                and any(isinstance(_n, gimple_ctypes.CallExpr)
                        and isinstance(_n.func, gimple_ctypes.IdentExpr)
                        and _n.func.name == 'isinstance' and len(_n.args) == 2
                        and isinstance(_n.args[0], gimple_ctypes.IdentExpr)
                        and _n.args[0].name == pn
                        and isinstance(_n.args[1], gimple_ctypes.IdentExpr)
                        and _n.args[1].name in ('str', 'bytes')
                        for _n in gimple_exprtypes._walk_ast(fn))):
            # A path/union word the body asks `isinstance(p, str|bytes)` of:
            # it may be a str/bytes OR another runtime object at run time (e.g.
            # a file handle or iterable passed in), so it is the runtime word,
            # not a narrowed pointer type inferred from a particular call site.
            ctype = 'int64_t'
        if (gimple_ctypes.TypeLattice.is_word(ctype) and (pt is None or pt == '')
                and pn in gimple_exprtypes._list_method_params(fn)):
            ctype = 'MojoList *'     # used as a list: its call sites just were not typed yet
        if gimple_ctypes.TypeLattice.is_cstr(ctype) and pn in gimple_exprtypes._tagged_word_params(fn):
            # rebound from a heterogeneous `pop()`: the boxed word, not the
            # call sites' string (see `_tagged_word_params`).
            ctype = 'int64_t'
        # A struct pointer is an ordinary trivially-copyable C type —
        # the compiler-generated coroutine frame copies it into itself
        # by value exactly like any scalar/container parameter, zero
        # additional plumbing needed for ACCEPTANCE. What used to be
        # missing was BODY-side support for calling a method on such a
        # parameter (`->` vs `.`, and the mangled-symbol-call
        # machinery) — now handled by _cpp_struct_ptr_local/
        # _cpp_struct_method_refs. See bugs/hard/CODEGEN_generator_
        # struct_typed_param_refused.md.
        _is_struct_ptr = (gimple_ctypes.TypeLattice.ends_in_star(ctype)
                          and ctype[:-2] in gen.struct_field_types)
        if _is_struct_ptr:
            gen._cpp_param_struct_names.add(ctype[:-2])
        # Allow foreign callable types (from foreign callable table)
        _is_foreign_callable = isinstance(ctype, str) and ctype.startswith('std::function')
        if ctype not in _GENERATOR_PARAM_CTYPES and not _is_struct_ptr and not _is_foreign_callable:
            raise gimple_exprtypes._UnsupportedGeneratorShape(
                f"{fn.name}: generator parameter '{pn}' has unsupported "
                f"type {ctype!r} (only int64_t/double/_Bool/char*/"
                "MojoList*/MojoDict*/MojoSet*/<known struct>* parameters "
                "are supported for compiled generators)")
        param_ctypes.append((pn, ctype))
    # Captured enclosing names, appended AFTER the real parameters so the
    # call site (emit_calls._emit_nested_generator_start_call) can keep the
    # user's arguments in their own positions and append the captured
    # values. Each is a by-value snapshot: _compile_nested_generator_closures
    # has already proved the enclosing def never rebinds it. A name the
    # generator itself assigns is its own local, never a capture, so a
    # `nonlocal` write cannot reach here.
    if extra_captures:
        for _cap_name, _cap_ctype in extra_captures:
            _is_foreign_callable_cap = isinstance(_cap_ctype, str) and _cap_ctype.startswith('std::function')
            if _cap_ctype not in _GENERATOR_PARAM_CTYPES and not _is_foreign_callable_cap:
                raise gimple_exprtypes._UnsupportedGeneratorShape(
                    f"{fn.name}: enclosing-scope variable {_cap_name!r} has "
                    f"type {_cap_ctype!r}, which a nested generator cannot yet "
                    "capture (only int64_t/double/_Bool/char*/MojoList*/"
                    "MojoDict*/MojoSet* can be threaded into its frame)")
            param_ctypes.append((_cap_name, _cap_ctype))
    if struct_name is not None:
        base = f"_mojogen_{gimple_ctypes._safe_name(struct_name)}_{gimple_ctypes._safe_name(fn.name)}"
    else:
        # Module-qualify a free-function generator's C symbol exactly
        # like an ordinary free function's (`_func_csym`/SB-1's
        # `bf96f55`/`13e6a5c`) — before this, TWO UNRELATED generator
        # functions in different modules sharing a bare name (`walk`
        # is common: os.py's own 4-param `walk` vs. an unrelated
        # 1-param `walk` reachable via threading.py) both mangled to
        # the identical bare `_mojogen_walk_start`, producing a hard
        # "conflicting types" GCC error across the whole-program
        # compile the moment both were transitively reachable (real:
        # `python3 fire.py build .../Lib/os.py`) — see
        # CODEGEN_generator_function_symbol_not_module_qualified.
        # `_func_qualifier` is called here EXACTLY as `_func_csym` calls
        # it for an ordinary function's definition: `fn.name` is always
        # one of THIS gen_module() call's own top-level FunctionDefs at
        # this call site (both callers below iterate `stmts`/
        # `_generator_fns`, itself built from `_walk_ast(stmts)` scoped
        # to the currently-compiling module), so tier 1
        # (`_local_top_level_func_names`, this module's OWN top-level
        # names) always fires here — the same purely-per-instance,
        # never-shared-dict-dependent info `_func_qualifier`'s
        # docstring documents as "always authoritative for itself, full
        # stop". Every reader of the registered `base` (self.
        # _generator_api[name]['base']) does a single dict read reused
        # for both the extern "C" forward-declaration/param-types
        # registration and the actual call, so whatever this returns is
        # automatically self-consistent at every call site — no
        # separate cross-module CALL-resolution fix is needed to close
        # THIS bug (unlike SB-1's ordinary-function fix, which also had
        # to fix call-site resolution): the confirmed real-world
        # collision is between two functions that never call each
        # other, purely a shared-symbol-name definition clash. A
        # from-scratch `self._generator_api` cross-module CALL
        # collision (module A calling module B's same-bare-name
        # generator while a DIFFERENT module C's own same-name
        # generator is also in scope) remains the same class of
        # documented, accepted "first-registered-module-wins" residual
        # limitation `_imported_func_home`'s own docstring already
        # carries for ordinary functions (tier 3) -- not fixed here,
        # not exercised by any confirmed repro, and not attempted per
        # this bug's own documented preference for a narrowly-verified
        # fix over a speculative, higher-risk rework of the
        # shared-dict call-resolution machinery.
        _gen_qualifier = gen._func_qualifier(fn.name)
        base = (f"_mojogen_{_gen_qualifier}_{gimple_ctypes._safe_name(fn.name)}"
                if _gen_qualifier else f"_mojogen_{gimple_ctypes._safe_name(fn.name)}")
        # Several DISTINCT nested `def`s can share one bare name inside
        # different enclosing functions (test_sys_setprofile.py defines
        # `def f(): yield i` in three separate test methods) — every one
        # compiled to the SAME `_mojogen_f_*` symbol set, a hard
        # "redefinition of 'struct _mojogen_f_Task'" C++ error. Append a
        # deterministic ordinal (compilation order is source order, which
        # is stable for identical input, preserving CAS-cache identity)
        # to the second and later same-named units. Call-site resolution
        # remains name-keyed (`_generator_api[name]`, last registration
        # wins) — the same accepted "first/last-writer-wins" residual
        # limitation the ordinary-function home machinery already
        # documents for cross-module same-bare-name functions.
        _seen_bases = getattr(gen, '_seen_generator_base_names', None)
        if _seen_bases is None:
            _seen_bases = gen._seen_generator_base_names = {}
        _occurrence = _seen_bases.get(base, 0) + 1
        _seen_bases[base] = _occurrence
        if _occurrence > 1:
            base = f"{base}_{_occurrence}"
    # Params are already "declared" locals as far as the body emitter is
    # concerned — a param can be read (`i = start`) or directly
    # reassigned/augmented (`start = start + 1`) without a fresh `Type
    # name = ...` declaration, exactly like any other C++ function
    # parameter used as a mutable local. Body emission runs BEFORE
    # value_ctype is computed below (reordered from this method's
    # original param-less shape) precisely so `declared` ends up holding
    # every local's REAL inferred type (not just the params') by the
    # time _generator_yield_ctype looks a `yield <name>`'s name up in
    # it — e.g. `v = start` (start: Float64 param) correctly types `v`
    # as double via the AssignStmt case just below, and a later `yield
    # v` then resolves to double too, instead of the int64_t default.
    # `self` is deliberately EXCLUDED from `declared`/`known` — it's a
    # struct pointer, not a scalar, so a bare (non-`.field`) reference to
    # it must refuse (see _cpp_expr's IdentExpr case), not silently fall
    # through to the int64_t default every other unknown name gets.
    # Reset + seed self._cpp_kw_param_renames for THIS unit's params
    # before the body is lowered below (_cpp_stmt/_cpp_expr consult
    # it while lowering `fn.body` a few lines down, so registration
    # must happen before that, not alongside cpp_sig's later
    # construction) — see that attribute's own docstring. Reset
    # first so a PRIOR generator/async unit's own renames (e.g. some
    # earlier function's unrelated keyword-named parameter) can
    # never leak into this one.
    gen._cpp_kw_param_renames = {}
    # Same per-unit reset for the lambda beta-reduction's per-function map
    # (`_inlined_lambdas`), and for the same reason: it is FUNCTION-scoped
    # state, and this is a function entry point that the map's own
    # invariant ("cleared at the real per-function entry points" — see
    # emit_calls._lower_LambdaExpr) requires, but which had no such reset
    # because the map postdates it.
    #
    # Without it, a stale entry leaked into this file's SIGNATURE-building
    # code, which calls the ordinary call lowering on codegen-internal
    # names (`_sig_pn(...)`) that are not user calls at all. A self-host
    # compile then "inlined a lambda" there, emitting the inlined body's
    # result into an int64_t it had no type for — `-Werror=int-conversion`
    # failures (`char *` into `int64_t`) that failed `make check-selfhost`
    # outright.
    #
    # Clearing is the correct fix rather than teaching the signature code
    # to ignore the map: those calls genuinely are not calls in any
    # enclosing function scope, so no reduction can legitimately apply to
    # them, and an empty map says exactly that.
    gen._inlined_lambdas = {}
    for _pn, _ in param_ctypes:
        if _pn in gimple_ctypes._C_KEYWORDS or _pn in gimple_ctypes._CPP_KEYWORD_FIELDS or _pn in gimple_ctypes._C_PARAM_EXTRA_KEYWORDS:
            gen._cpp_kw_param_renames[_pn] = f"_kw_{_pn}"
    declared: dict[str, str] = {pn: ct for pn, ct in param_ctypes if pn != 'self'}
    self_fields = gen.struct_field_types.get(struct_name, {}) if struct_name else None
    # Instance-scoped context for _cpp_expr/_cpp_stmt (mirrors this
    # file's existing self._current_struct_name convention for ordinary
    # struct methods) — set for the duration of this one generator's
    # translation and always cleared afterward (even on refusal), so a
    # LATER free-function generator (struct_name=None) in the same
    # module never sees stale self-method context.
    gen._cpp_gen_self_struct = struct_name
    gen._cpp_gen_self_fields = self_fields
    gen._cpp_gen_cls_receiver = method_receiver_kind(fn) == 'cls'
    gen._cpp_declared = declared
    # Names this unit declared with C++ `auto` (a self-recursive
    # generator's loop target): they have no ctype in `declared`, but a
    # READ of one must emit the identifier, not the unknown-name zero
    # fallback. See `_cpx_ident_expr` and the self-recursive arm beside
    # `_cp_gen_for_generator`'s `auto {target}` line.
    gen._cpp_auto_locals = set()
    # Self-recursion context for `yield from <this-same-function>(...)`
    # (_cpp_yield_from) and this function's own value-type inference
    # (_generator_yield_ctype/_yield_from_delegate_ctype, called just
    # below): a generator's registration into self._generator_api only
    # happens AFTER this whole method returns successfully (gen_module's
    # calling loop), so a genuinely self-recursive `yield from
    # <fn.name>(...)` inside fn's OWN body can never find itself there
    # — a chicken-and-egg gap that silently mis-lowered the call as
    # "yield from over a plain (non-generator) collection" instead
    # (WRONG on two counts at once: the kwarg-forwarding skip that
    # fallback shares with nothing, and defaulting the WHOLE function's
    # yield-value type to char* — see
    # CODEGEN_generator_recursive_yield_from_no_arg_forwarding).
    # Set here (this function's own `base`/`param_ctypes` are already
    # fully computed above) and cleared in `finally`, mirroring
    # `_cpp_gen_self_struct`'s exact same scoped-context convention.
    gen._cpp_gen_self_name = fn.name
    gen._cpp_gen_self_base = base
    # The C type of each parameter, NOT the `(name, ctype)` pairs: every reader
    # of `_cpp_gen_self_params` builds a `_generator_api` entry, whose `params`
    # are bare ctype strings (the extern "C" `{base}_start (...)` declaration
    # joins them). Pairs here made a self-recursive generator's declaration
    # `', '.join` a tuple. Plain loop, not a comprehension: see the unpack
    # note at this function's return.
    _self_cts = []
    for _spn0, _sct0 in param_ctypes:
        _self_cts.append(_sct0)
    gen._cpp_gen_self_params = _self_cts
    # The PARAMETER NAMES parallel to `_cpp_gen_self_params`, one per slot.
    # Every `_generator_api` entry carries the same `param_names` key (see
    # `_register_free_generator`), which is what lets a delegated call bind
    # its keyword arguments to the right slot by name; a self-recursive
    # `yield from <this-same-function>(...)` builds its api locally (below),
    # so it needs the names from here for exactly the same reason.
    _self_pnames = []
    for _spn1, _sct1 in param_ctypes:
        _self_pnames.append(gimple_ctypes._as_str(_spn1))
    gen._cpp_gen_self_param_names = _self_pnames
    # This unit's own parameter defaults, in `param_defaults`' `[(name,
    # default_ast), ...]` shape — the snapshot a self-recursive delegated
    # call needs to pad an OMITTED trailing argument. Registration into
    # `_func_param_defaults` only happens after this whole unit succeeds, so
    # without this local copy `yield from <this-function>(n - 1)` against
    # `def countdown(n, step=1)` had no default to pad with (and the old
    # `yield from` padding loop, which computed a default but never appended
    # it, hung instead of refusing). Indexed loop, not a `.items()`
    # comprehension: see the tuple-unpack note at this function's return.
    _self_dflts = []
    for _sdk in (getattr(fn, 'param_defaults', None) or {}):
        _self_dflts.append((_sdk, fn.param_defaults[_sdk]))
    gen._cpp_gen_self_defaults = _self_dflts
    gen._cpp_os_path_aliases = gcc_._cpp_collect_os_path_aliases(fn)
    gen._cpp_tuple_guarded_yields = gimple_exprtypes._tuple_guarded_bare_yields(fn)
    # Set True by _cpp_yield_from the moment it actually emits a
    # self-recursive delegation call — read back (into a local,
    # BEFORE `finally` below) to decide whether `{base}_start`/
    # `_resume`/`_value`/`_destroy` need FORWARD declarations ahead of
    # `{impl}`'s own definition: `impl`'s body (built in the try block
    # just below) can reference its own not-yet-defined extern "C"
    # wrapper functions, which are only emitted textually AFTER
    # `impl` further down in this same method's returned `lines` —
    # `_cpp_gen_self_recursed` is that signal.
    gen._cpp_gen_self_recursed = False
    # The SAME problem, for a callee that is NOT this unit: a `yield
    # from <other-generator>(...)` emits calls to that other generator's
    # four `extern "C"` wrappers, which are DEFINED only in the callee's
    # own unit. When the callee's unit is textually earlier in this .cpp
    # (the ordinary source-order case) the definitions are already in
    # scope and nothing is needed; when it is LATER, g++ reports
    # "'<base>_start' was not declared in this scope" for all four.
    # `_cpp_yield_from` records the callee here (as
    # `(base, cpp_sig, cpp_value_ctype)`) the moment it emits such a
    # delegation, and the forward-declaration block below emits one
    # declaration set per recorded callee. Redundant when the definition
    # already precedes `impl` — a repeated matching declaration is legal
    # C++ and, if the two ever DISAGREE, a hard compile error rather than
    # a silent miscompile.
    gen._cpp_fwd_gen_delegates: list = []
    func_decls: list[str] = []
    gen._cpp_func_scope_decls = []
    # Pre-body-emission tuple-slot arity pass: `_cpp_yield_tuple` runs
    # DURING the emission loop just below, but the unified per-slot list
    # it must pad every site out to can only be computed from a
    # whole-body walk — so run that walk here, BEFORE emission, on this
    # unit's own initial `declared` (params only at this point) and the
    # same `generator_api` view the post-emission companion call below
    # will see (neither changes during one unit's compile: registration
    # happens only after all units finish, so both passes observe an
    # identical set of yield/delegate sites — arity unification is purely
    # structural; only per-slot TYPES differ between the two passes, and
    # only the post-emission result is trusted for consumer-side
    # accessor selection). Stashed via _cpp_pending_tuple_slots for
    # `_cpp_yield_tuple` to consult; cleared in `finally` below.
    _pre_ok, _pre_slots = gimple_exprtypes._generator_tuple_yield_slot_ctypes(
        fn, declared, self_fields, gen._async_api,
        generator_api=gen._generator_api,
        nested_generator_api=getattr(gen, '_nested_generator_api', None),
        outer_fn_name=fn.name,
        **_home_generator_context(gen))
    gen._cpp_pending_tuple_slots = list(_pre_slots) if (_pre_ok and _pre_slots) else None
    # Value-carrying `return <expr>` support (real CPython 3.14
    # asyncio/futures.py's `Future.__await__`: `yield self` ... `return
    # self.result()`). Python delivers a generator's return value via
    # StopIteration(value); this codegen now materializes that channel
    # as a per-unit extern "C" global `{base}_return_slot` typed by the
    # return expression(s)'s own inference: an ELIGIBLE generator
    # stores its final value into the slot immediately before
    # co_return, so anything reading the slot after the generator
    # reports done gets exactly the Python return value. Deliberately
    # NOT a promise field/method: the C++20 rule makes return_void XOR
    # return_value mandatory (this promise needs return_void for every
    # ordinary generator), and this project's GCC 15 has a DOCUMENTED
    # coroutine-frame-layout bug with extra promise FIELDS (see the
    # unhandled_exception comment below) — a plain translation-unit
    # global touches neither. Eligibility is deliberately conservative
    # — ALL of:
    #   - at least one value-carrying `return`,
    #   - NO bare `return` anywhere in the body, and
    #   - the body's LAST top-level statement is a valued return (so
    #     no control path completes without storing).
    # Anything else keeps the honest refusal.
    _ret_stmts = [n for n in gimple_exprtypes._walk_own_body(fn.body)
                  if isinstance(n, gimple_ctypes.ReturnStmt)]
    _valued_rets = [n for n in _ret_stmts if n.value is not None]
    _bare_rets = [n for n in _ret_stmts if n.value is None]
    _ends_with_valued_ret = (bool(fn.body)
                             and isinstance(fn.body[-1], gimple_ctypes.ReturnStmt)
                             and fn.body[-1].value is not None)
    _has_return_value = bool(_valued_rets) and not _bare_rets and _ends_with_valued_ret
    gen._cpp_pending_return_store = None
    if _has_return_value:
        _ret_ct = None
        for _r in _valued_rets:
            _t = gimple_exprtypes._infer_simple_expr_ctype(
                _r.value, declared, self_fields, gen._async_api,
                None, frozenset(gen.struct_field_types.keys()),
                method_return_types=gen.func_return_types)
            if _t is not None and gimple_ctypes.TypeLattice.ends_in_star(_t) is False and gimple_ctypes.TypeLattice.is_c_scalar(_t):
                _ret_ct = _t if _ret_ct is None else (_t if _t == _ret_ct else 'int64_t')
        _ret_ct = _ret_ct or 'int64_t'
        _ret_base = (f"{base}_return_slot")
        gen._cpp_pending_return_store = (_ret_base, _ret_ct)
    gen._cpp_last_has_return_value = _has_return_value
    gen._cpp_list_local_elem_types = {}
    gen._cpp_list_local_nested_elem_types = {}
    gen._cpp_word_locals = set()
    gen._cpp_unpacked_call_words = set()
    gen._cpp_object_word_locals = set()
    gen._cpp_word_iter_locals = set()
    # Locals that must be represented as a plain function-pointer WORD
    # because they are yielded as a tuple element (see
    # cpp_core._cpp_word_lambda_names / _cpp_lambda_word_expr).
    gen._cpp_word_lambda_names = gcc_._cpp_word_lambda_names(gen, fn)
    gen._cpp_str_word_locals = gcc_._cpp_str_word_polymorphic_locals(gen, fn, param_ctypes)
    # Locals of this unit that hold a TAGGED word (a generator's boxed slot
    # bound by a for loop or `x = next(g)`); see cpp_core._cpp_is_tagged_word_expr.
    # Parameters the caller passes as DYNAMIC words (`_mojo_dynamic_params`, see
    # `coro._lower_escaping_generators`): an escaping generator's captured name
    # or an unannotated parameter no single call-site kind describes. A bool,
    # float or str argument arrives boxed, and the word is only read back as its value by
    # `mojo_repr_boxed` -- a `%lld` of the word prints `False` as `0`. So they
    # are tagged exactly like a for-loop/`next()` local (see
    # cpp_core._cpp_is_tagged_word_expr). `mojo_repr_boxed` renders a plain int
    # word as itself, so an int argument prints as before.
    gen._cpp_tagged_word_names = set(getattr(fn, '_mojo_dynamic_params', ()) or ())
    # Locals of this unit that hold a STRUCT-tagged word (name -> struct names of
    # its boxes), and the narrowing a `case C():` match puts in force for its body
    # (name -> C). See cpp_core._cpp_mark_struct_tagged_word / cpp_async._cpp_match_stmt.
    gen._cpp_struct_tagged_names = {}
    gen._cpp_struct_narrow = {}
    gen._cpp_param_names = set(gimple_ctypes._as_str(_p[0]) for _p in (fn.params or []))
    # Include captured/extra parameters too (e.g. lifted async closures that
    # capture free function values from enclosing scopes), so that `_cpp_dyn_call_expr`
    # can correctly recognise calls to captured function-valued parameters
    # (like `func()` where `func` was a bracket‑parameter of the enclosing function).
    gen._cpp_param_names |= set(gimple_ctypes._as_str(_c[0]) for _c in (extra_captures or []))
    gen._cpp_mixed_list_params = set(
        getattr(gen, '_param_elem_mixed', {}).get(fn.name, ()))
    gen._cpp_mixed_list_params |= set(getattr(gen, '_cpp_inherited_mixed', ()))
    gen._cpp_inherited_mixed = set()
    # `<module marker>.<name>` -> ctype for the module-level constants this
    # unit's body can read as values (see `gcc_._cpp_module_global_ctypes`).
    # Seeded HERE, before the body-emission loop below, because that loop is
    # what types each local bound to such a read (`div = os.linesep`) — and
    # `_generator_yield_ctype`, which runs after it, reads those same
    # `declared` entries.
    gen._cpp_module_global_ctypes = gcc_._cpp_module_global_ctypes(gen)
    gcc_._cpp_reset_unit_state(gen)
    # Seed param list-ELEMENT types into the coroutine-body emitter's local
    # elem registry BEFORE body emission: a MojoList*-typed param whose
    # element type is known from a caller's collection-literal contract
    # (_xmod_gen_elem_hints, merged into _param_list_elem_types by
    # gen_module) makes `for line in <param>:` declare the loop variable
    # with the REAL element type (char *) and read through the matching
    # accessor — which in turn types every `yield <loop-var>` (and so this
    # unit's whole promise/value ctype) correctly, instead of the boxed
    # int64_t default that made foreign string generators unusable via
    # next()/for consumption. Same registry the AssignStmt/list-literal
    # tracking below already populates for LOCAL lists; params just had no
    # seeding site before.
    _pl_elem_hints = getattr(gen, '_param_list_elem_types', None) or {}
    _fn_elem_hints = _pl_elem_hints.get(fn.name) or {}
    for _spn, _sct in param_ctypes:
        if _spn in gen._cpp_mixed_list_params:
            # A KIND-MIXED parameter (its call sites disagree on the element
            # type) reads each slot by the runtime kind, which this registry
            # spells as the int64_t placeholder. ONLY a real list takes it: a
            # WORD parameter is the iteration-only demotion (see module_gen.
            # _gmh_demote_unproven_iteration_lists), its value may be a FILE
            # whose lines are strings, and the cpp body model has no
            # str-method lowering for a boxed element (a chained
            # `e.strip().replace(...)` on one lowers to 0). With no
            # placeholder the word loop falls through to the element hint
            # below or to the body's own string evidence
            # (`_cpp_body_str_evidence`), which is right for both a list of
            # strings and a file.
            if gimple_ctypes.TypeLattice.is_list(_sct):
                gen._cpp_list_local_elem_types[_spn] = 'int64_t'
            continue
        # A WORD parameter counts too: an iteration-only parameter is demoted
        # to the kind-neutral word when no call site proves one container kind
        # (see module_gen's _gmh_demote_unproven_iteration_lists), and the
        # element type a caller's literal or local proved is still the element
        # type its list elements are read with. The word loop itself copies
        # this entry onto its materialized-list temp — see
        # cpp_core._cpf_word_iterable — so `for e in param:` keeps reading `e`
        # as `char *` instead of the int64_t box.
        if ((gimple_ctypes.TypeLattice.is_list(_sct)
             or gimple_ctypes.TypeLattice.is_word(_sct))
                and _fn_elem_hints.get(_spn)):
            gen._cpp_list_local_elem_types[_spn] = _fn_elem_hints[_spn]
    # Nested non-capturing sync helper `def`s referenced as callees inside
    # this generator's body (summarize_stats.py's `calc_*` helpers,
    # importlib/metadata's `quoted_marker`/`url_req_space`/`make_condition`).
    # Compiled here as standalone `static` C++ functions emitted just ahead
    # of `{impl}` (see `nested_helper_lines` in the `lines` assembly below)
    # and registered on `gen._cpp_nested_helper_syms` so `_cpp_expr`'s
    # CallExpr lowering resolves `helper(args)` to the real symbol instead
    # of the honest "unresolved callee" refusal. Deliberately conservative
    # (see `_cpp_compile_nested_sync_helpers`): a helper is compiled ONLY
    # when actually called from the body, captures no enclosing local,
    # takes only scalar/string/container params, has a statically
    # inferrable agreeing return ctype, and contains no further nested
    # `def` (a returned closure stays refused). Anything else: the helper
    # is skipped, its call stays unresolved, and the whole generator falls
    # back to the honest refusal exactly as before.
    gen._cpp_nested_helper_syms = {}
    gen._cpp_nested_helper_defaults = {}
    gen._cpp_nested_helper_captures = {}
    gen._cpp_closure_factory_names = set()
    nested_helper_lines: list[str] = _cpp_compile_nested_sync_helpers(
        gen, fn, base, declared, self_fields, struct_name)
    gcc_._cpp_reset_unit_state(gen)
    # Struct-valued local dicts, seeded before the body is lowered in order so
    # a read that textually precedes its store is still typed (see
    # `_cpp_prescan_dict_struct_values`).
    gen._cpp_local_dict_val_types = gcc_._cpp_prescan_dict_struct_values(gen, fn)
    _tagged_yield = False
    try:
        body_lines: list[str] = []
        for s in fn.body:
            body_lines.extend(render_lines(gen._cpp_stmt(s, declared, '    ')))
        # Struct-pointer-yield support: `known_structs` (every struct
        # this compile has a real layout for) validates a "T *" ctype
        # actually names one; `_dict_val_types` maps `self.<field>` (for
        # a generator METHOD only — struct_name is None for a free
        # function, so this stays empty there, exactly like
        # `self_fields` itself does) to that field's dict VALUE ctype,
        # reusing `self._field_dict_val_types` (already populated
        # whole-program by ordinary struct-assignment analysis, not
        # freshly computed here) rather than inventing new tracking;
        # `self.func_return_types` (already the single source of truth
        # every ordinary compiled struct-method CALL site resolves a
        # method's return type through) doubles as `method_return_types`
        # for a struct-returning method-call chain. See
        # _infer_simple_expr_ctype's docstring for the full picture.
        _known_structs = frozenset(gen.struct_field_types.keys())
        _dict_val_types = ({f"self.{_fld}": _vt for _fld, _vt in
                             gen._field_dict_val_types.get(struct_name, {}).items()}
                            if struct_name is not None else {})
        # `cls.<class-attr>` sibling of the `self.<field>` seeding just
        # above — same "receiver key -> dict VALUE ctype" shape
        # `_receiver_key`'s `cls.` branch expects, sourced from
        # `self._class_attrs`/`self._global_dict_val_types` (the class-
        # level-global analogue of `_field_dict_val_types`) instead of
        # a per-instance field. Real: Lib/enum.py's `Flag.
        # _iter_member_by_value_`: `cls._value2member_map_.get(val)`.
        if struct_name is not None:
            for _aname, _gname in gen._class_attrs.get(struct_name, {}).items():
                _vt = gen._global_dict_val_types.get(_gname)
                if _vt is not None:
                    _dict_val_types[f"cls.{_aname}"] = _vt
        _seed_field_elems_from_appends(gen, struct_name)
        _field_elem_types = (gen._field_elem_types.get(struct_name, {})
                             if struct_name is not None else {})
        # A TUPLE-target `for a, b in <call to a compiled generator>:`
        # binds each name to the callee's own registered per-slot ctype.
        # `_generator_yield_ctype`'s pre-pass overlays only a PLAIN target
        # (`for x in <gen>()`), so `yield <name>` over a tuple slot used to
        # stay unresolved and refuse the whole generator — real:
        # tables.py's `parse_table` doing `for line, filename in
        # strutil.parse_entries(...)` then `yield line`. Resolve the callee
        # through the SAME cross-module resolver `_cpp_for_generator_delegate`
        # uses, and seed a COPY of `declared` with the slot ctypes; the
        # pre-pass itself copies `known` again, so the seeds survive.
        _yield_declared = declared
        for _yn in gimple_exprtypes._walk_own_body(fn.body):
            if not (isinstance(_yn, gimple_ctypes.ForStmt)
                    and isinstance(_yn.iterable, gimple_ctypes.CallExpr)
                    and gimple_ctypes.for_target_is_tuple(_yn.target)):
                continue
            _ynames = for_target_names(_yn.target)
            if len(_ynames) < 2:
                continue
            _capi = gcc_._cpp_resolve_generator_call_api(gen, _yn.iterable.func)
            if _capi is None:
                continue
            _yslots = _capi.get('tuple_slot_ctypes')
            if not _yslots:
                continue
            if _yield_declared is declared:
                _yield_declared = dict(declared)
            for _yi, _ynm in enumerate(_ynames):
                if _yi < len(_yslots) and isinstance(_ynm, str):
                    _yield_declared[_ynm] = _yslots[_yi]
        value_ctype = gimple_exprtypes._generator_yield_ctype(
            fn, _yield_declared, gen._generator_api, self_fields,
            known_structs=_known_structs, dict_val_types=_dict_val_types,
            method_return_types=gen.func_return_types,
            fn_return_types=gcc_._cpp_trusted_fn_return_types(gen),
            field_elem_types=_field_elem_types,
            local_elem_types=getattr(gen, '_cpp_list_local_elem_types', None),
            include_returns=False,
            generator_method_api=gen._generator_method_api,
            self_struct_name=struct_name,
            self_struct_ctype=(f"{struct_name} *" if struct_name else None),
            module_global_types=getattr(gen, '_cpp_module_global_ctypes', None),
            nested_generator_api=getattr(gen, '_nested_generator_api', None),
            outer_fn_name=fn.name,
            **_home_generator_context(gen))
        # Tuple-valued yield (`yield a, b, ...`): _generator_yield_ctype
        # (just above) only decided the OVERALL promise value type
        # ('MojoList *' for a tuple yield, same as any plain list-
        # valued yield) — this companion call resolves the per-SLOT
        # element types a consumer for-loop needs to unbox that
        # pointer correctly (see _generator_tuple_yield_slot_ctypes's
        # own docstring). `has_tuple_yield=True, slots=None` means fn
        # DOES tuple-yield but the sites disagree on arity/slot type —
        # a real unsupported shape, so force the same graceful refusal
        # every other unsupported shape gets here, even though
        # _generator_yield_ctype itself came back non-None.
        has_tuple_yield, tuple_slot_ctypes = gimple_exprtypes._generator_tuple_yield_slot_ctypes(
            fn, declared, self_fields, gen._async_api,
            generator_api=gen._generator_api,
            nested_generator_api=getattr(gen, '_nested_generator_api', None),
            outer_fn_name=fn.name,
            **_home_generator_context(gen))
        if has_tuple_yield and tuple_slot_ctypes is None:
            value_ctype = None
        gen._cpp_last_tuple_slot_ctypes = tuple_slot_ctypes if has_tuple_yield else None
        # `yield from <opaque word iterator>` sites were emitted as a boxed
        # word before the promise type was known; now that it is (it can be
        # `MojoList *` from a tuple-yield site), cast them to the promise's
        # own representation. See _cpp_adapt_word_iter_yields.
        # A generator whose ONLY yield sites are `yield from <word iterator>` carries
        # words of whatever kind the delegate yields (a string pointer, an integer):
        # the slot is TAGGED, so a consumer renders each word by what it is at run
        # time (`mojo_repr_boxed`) rather than as the integer it is stored as.
        _yield_lines = [_bl for _bl in body_lines if 'co_yield' in _bl]
        _word_iter_only = (bool(_yield_lines)
                           and all('/*YFWORD*/' in _bl for _bl in _yield_lines))
        if _word_iter_only and gimple_ctypes.TypeLattice.is_word(value_ctype) and not has_tuple_yield:
            # Tagged, so each word is yielded as the BOX the runtime's drain built for
            # it (its kind says string / int / double), not unwrapped to the bare word
            # (`mojo_box_word`), which is what lost the kind.
            body_lines = [re.sub(r'co_yield /\*YFWORD\*/ mojo_box_word\((.*)\);',
                                 r'co_yield \1;', _bl) for _bl in body_lines]
        body_lines = _cpp_adapt_word_iter_yields(body_lines, value_ctype)
        gen._cpp_last_mixed_slots = bool(getattr(gen, '_cpp_mixed_list_params', None) or getattr(gen, '_cpp_word_iter_locals', None))
        # TAGGED-word value slot: the yields' kinds are all KNOWN but not one
        # type (the solver cannot keep it tight), and the module only ever
        # consumes this generator through `for` loops, which bind the value as a
        # boxed word. Box each site by its marked ctype.
        _tagged_yield = bool((_word_iter_only or _delegates_only_to_tagged(gen, fn))
                             and gimple_ctypes.TypeLattice.is_word(value_ctype) and not has_tuple_yield)
        if _tagged_yield:
            gen._cpp_last_mixed_slots = True
        _has_dirent_word_yield_tags = any(
            (('/*Y:str*/' in _bl or '/*Y:bytes*/' in _bl)
             and ('mojo_dirent_name(' in _bl or 'mojo_dirent_path(' in _bl
                  or 'mojo_fsencode_w(' in _bl))
            for _bl in body_lines)
        _gvk = None
        try:
            _gvk = coro_mod._generator_value_kind(
                fn, coro_mod._static_env(fn, struct_def))[0]
        except Exception:
            _gvk = None
        _tagged_bases = [_a.get('base') for _a in
                         list((getattr(gen, '_nested_generator_api', None) or {}).values())
                         + list((gen._generator_api or {}).values())
                         if _a.get('tagged') and _a.get('base')]
        # The stack-switch kind analysis cannot see through a `yield from` of a
        # generator (it reports an unresolved kind), so a body that delegates to a
        # TAGGED generator is judged by `_cpp_tag_yield_sites` alone, which accepts
        # only sites that are each a marked yield or such a delegate.
        _has_tagged_delegate = any(f"co_yield {_tb}_value(" in _bl
                                   for _bl in body_lines for _tb in _tagged_bases)
        # A generator whose yields are instances of two or more DIFFERENT structs
        # (the join in `_generator_yield_ctype` made its promise the int64_t word):
        # box each site by its struct. The for-only consumer rule is checked last,
        # because it walks the whole module.
        _struct_tagged = (_cpp_tag_struct_yield_sites(body_lines)
                          if gimple_ctypes.TypeLattice.is_word(value_ctype) and not has_tuple_yield else None)
        if (_struct_tagged is not None
                and not coro_mod._struct_tagged_consumers_ok(fn.name)):
            _struct_tagged = None
        _struct_tag_names = None
        if _struct_tagged is not None:
            body_lines = _struct_tagged[0]
            value_ctype = 'int64_t'
            gen._cpp_last_mixed_slots = True
            _tagged_yield = True
            _struct_tag_names = _struct_tagged[1]
        elif ((value_ctype is None
                or (gimple_ctypes.TypeLattice.is_cstr(value_ctype)
                    and any('/*Y:bytes*/' in _bl for _bl in body_lines))
                or any('/*Y:none*/' in _bl for _bl in body_lines)
                or (gimple_ctypes.TypeLattice.is_word(value_ctype) and _has_dirent_word_yield_tags))
                and not has_tuple_yield
                and (_gvk == 'w' or (_gvk is None and _has_tagged_delegate))):
            # the stack-switch kind analysis (which also checks the consumers)
            # must agree: every yield has a KNOWN kind -- the cpp typer alone
            # reads an unresolved name as int64_t, which would tag a hole.
            _tag_body = _cpp_tag_yield_sites(body_lines, _tagged_bases)
            if _tag_body is not None:
                body_lines = _tag_body
                value_ctype = 'int64_t'
                gen._cpp_last_mixed_slots = True
                _tagged_yield = True
            elif gimple_ctypes.TypeLattice.is_word(value_ctype) and _has_dirent_word_yield_tags:
                # Uniform pointer-word yields (e.g. DirEntry.name/fsencode words)
                # were marked as Y:str at emission but look like int64_t to the
                # cpp typer; box them as tagged words so consumers see strings.
                def _box_word_yields(lines):
                    out = []
                    for ln in lines:
                        m = _Y_SITE.search(ln.strip())
                        if m is not None:
                            _yt = m.group(2).strip()
                            if (_yt in ('str', 'bytes')
                                    and ('mojo_dirent_name(' in m.group(3)
                                         or 'mojo_dirent_path(' in m.group(3)
                                         or 'mojo_fsencode_w(' in m.group(3))):
                                indent = ln[:len(ln) - len(ln.lstrip())]
                                expr = m.group(3)
                                prefix = m.group(1)
                                box = 'mojo_box_from_str' if _yt == 'str' else 'mojo_box_from_bytes'
                                out.append(f"{indent}{prefix}co_yield {box}({expr});")
                                continue
                        out.append(ln)
                    return out
                body_lines = _box_word_yields(body_lines)
                value_ctype = 'int64_t'
                gen._cpp_last_mixed_slots = True
                _tagged_yield = True
        elif (gimple_ctypes.TypeLattice.is_word(value_ctype)
              and not has_tuple_yield and not _tagged_yield
              and any(('mojo_dirent_name(' in _bl or 'mojo_dirent_path(' in _bl
                       or 'mojo_fsencode_w(' in _bl)
                      and ('/*Y:str*/' in _bl or '/*Y:bytes*/' in _bl)
                      for _bl in body_lines)):
            # Fallback: DirEntry/fsencode pointer-word yields are runtime int64_t
            # words but must cross the cpp coroutine boundary as boxed str/bytes
            # values. Box tagged word yields when coro kind analysis could not
            # prove 'w' on the original AST.
            _tag_body = _cpp_tag_yield_sites(body_lines)
            if _tag_body is not None:
                body_lines = _tag_body
                value_ctype = 'int64_t'
                gen._cpp_last_mixed_slots = True
                _tagged_yield = True
            else:
                def _box_word_yields(lines):
                    out = []
                    for ln in lines:
                        m = _Y_SITE.search(ln.strip())
                        if m is not None:
                            _yt = m.group(2).strip()
                            if (_yt in ('str', 'bytes')
                                    and ('mojo_dirent_name(' in m.group(3)
                                         or 'mojo_dirent_path(' in m.group(3)
                                         or 'mojo_fsencode_w(' in m.group(3))):
                                indent = ln[:len(ln) - len(ln.lstrip())]
                                expr = m.group(3)
                                prefix = m.group(1)
                                box = 'mojo_box_from_str' if _yt == 'str' else 'mojo_box_from_bytes'
                                out.append(f"{indent}{prefix}co_yield {box}({expr});")
                                continue
                        out.append(ln)
                    return out
                body_lines = _box_word_yields(body_lines)
                value_ctype = 'int64_t'
                gen._cpp_last_mixed_slots = True
                _tagged_yield = True
        # Published for the registrar (module_gen._register_free_generator,
        # and the nested-generator api below): a consumer of a TAGGED slot
        # must render it as a box (see cpp_core._cpp_is_tagged_word_expr),
        # and the api dict is the only record that crosses modules.
        gen._cpp_last_tagged_yield = _tagged_yield
        gen._cpp_last_struct_tags = _struct_tag_names
        func_decls = list(gen._cpp_func_scope_decls)
        self_recursed = gen._cpp_gen_self_recursed
        fwd_delegates = list(gen._cpp_fwd_gen_delegates)
    finally:
        gen._cpp_pending_tuple_slots = None
        gen._cpp_pending_return_store = None
        gen._cpp_emit_kind = 'generator'
        gen._cpp_gen_self_struct = None
        gen._cpp_gen_self_fields = None
        gen._cpp_declared = None
        gen._cpp_func_scope_decls = None
        gen._cpp_list_local_elem_types = {}
        gen._cpp_list_local_nested_elem_types = {}
        gen._cpp_word_lambda_names = set()
        gen._cpp_str_word_locals = set()
        gen._cpp_module_global_ctypes = None
        gen._cpp_nested_helper_syms = {}
        gen._cpp_nested_helper_defaults = {}
        gen._cpp_nested_helper_captures = {}
        gen._cpp_closure_factory_names = set()
        gen._cpp_gen_self_name = None
        gen._cpp_gen_self_base = None
        gen._cpp_gen_self_params = None
        gen._cpp_gen_self_param_names = None
        gen._cpp_gen_self_defaults = None
        gen._cpp_os_path_aliases = None
        gen._cpp_str_evidence_names = None
        gen._cpp_list_word_names = None
        gen._cpp_tuple_guarded_yields = None
        gen._cpp_gen_self_recursed = None
        gen._cpp_fwd_gen_delegates = None
    # A STRUCT yield (`/*Y:obj:..*/`) can only sit in the int64_t word slot through
    # the struct-tagged path above. If that path declined (a consumer outside a
    # `for` loop), the promise is still int64_t and the unboxed struct pointer
    # would not convert to it: refuse here rather than emit that C.
    if (gimple_ctypes.TypeLattice.is_word(value_ctype) and _struct_tag_names is None
            and any('/*Y:obj:' in _bl for _bl in body_lines)):
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            f"{fn.name}: yields instances of two different structs, which is "
            "only compiled when every consumer is a `for` loop over this "
            "generator (a `list()`, `next()`, comprehension or `yield from` "
            "would read the struct's box as a plain word)")
    # The cpp typer types a yield it cannot resolve as int64_t, and that
    # silently truncates a float or prints a bool as 1. The stack-switch
    # kind analysis knows the real kind, so the fallback refuses any yield
    # whose slot cannot hold it (bugs/CODEGEN_generator_yield_kind_rebound_
    # name_silent_wrong_value.md, Shape 2). Checked only when a slot was
    # decided at all: an undecided slot is refused below with its own message.
    if value_ctype is not None and not _tagged_yield:
        _slot_why = gimple_gen_coro.cpp_value_slot_refusal(fn, value_ctype, struct_def)
        if _slot_why is not None:
            raise gimple_exprtypes._UnsupportedGeneratorShape(f"{fn.name}: {_slot_why}")
    # A None yield (bare `yield` / `yield None`) that did not become a tagged
    # word has no slot this path can carry: its marked site would otherwise
    # be written as a 0. A mixed-kind generator was boxed above (`_tagged_yield`),
    # so this refuses only the lone-None shape. Runs after the body is lowered
    # and covers every shape, not just a statement-level bare yield.
    if (value_ctype is not None and not _tagged_yield and any(
            coro_mod._is_none_yield(_n) for _n in coro_mod._walk(fn))):
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            f"{fn.name}: {coro_mod.NONE_YIELD_CPP_REFUSAL}")
    if value_ctype is not None:
        # A SELF-recursive generator's own extern declaration was registered while
        # its value type was still unknown (the placeholder int64_t); now that it
        # is decided, make the module-level declaration agree with the definition.
        _xr = getattr(gen, '_cpp_xmod_generator_refs', None)
        if _xr is not None and base in _xr:
            _xr[base]['value_ctype'] = value_ctype
    if value_ctype is None:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            f"{fn.name}: every `yield` must carry a value, and all "
            "values must agree on one scalar type (int64_t/double/_Bool) "
            "— they disagree, or one of them's value kind could not be "
            "resolved at all")
    if (gimple_ctypes.TypeLattice.ends_in_star(value_ctype) and not (gimple_ctypes.TypeLattice.is_set(value_ctype) or gimple_ctypes.TypeLattice.is_dict(value_ctype) or gimple_ctypes.TypeLattice.is_list(value_ctype))
            and value_ctype[:-2] in gen.struct_field_types):
        gen._cpp_value_struct_names.add(value_ctype[:-2])

    promise, handle_t, task, impl = (
        f"{base}_promise", f"{base}_handle", f"{base}_Task", f"{base}_impl")
    cpp_bool = 'bool'
    # value_ctype (returned below) is the C-side spelling — kept as-is
    # ('_Bool' included) since that's what the .c/.ci extern declaration
    # for `<base>_value` needs. Every occurrence INSIDE this .cpp text
    # must use cpp_value_ctype instead — '_Bool' isn't a valid C++ type
    # name (see _c_to_cpp_scalar_type's docstring); int64_t/double are
    # spelled identically in both languages so this is a no-op for them.
    cpp_value_ctype = gimple_exprtypes._c_to_cpp_scalar_type(value_ctype)
    # Parameter signature text, shared verbatim between the `impl`
    # coroutine function and the extern "C" `_start` wrapper that calls
    # it — the C++20 coroutine mechanics need no separate promise-side
    # plumbing: parameters to a coroutine function are copied into the
    # compiler-allocated coroutine frame exactly like any other C++20
    # coroutine's parameters (verified empirically: a plain `co_yield`-
    # based generator function can take ordinary by-value parameters and
    # they remain valid/in-scope across suspend/resume, same as a local
    # variable declared in the body).
    # Keyword-escaped parameter names were already registered into
    # self._cpp_kw_param_renames earlier, before the body was lowered
    # (see that attribute's own docstring for why it must happen
    # there and not here) — just consult it for this signature text.
    _sig_pn = lambda pn: gen._cpp_kw_param_renames.get(pn, pn)
    # Plain unpack loops, NOT genexprs with a tuple-unpack target joined
    # into a string — the established self-hosted trap.
    _sig_parts = []
    for _spn, _sct in param_ctypes:
        _sig_parts.append(f"{gimple_exprtypes._c_to_cpp_scalar_type(_sct)} {_sig_pn(_spn)}")
    cpp_sig = ', '.join(_sig_parts) or 'void'
    _call_arg_parts = []
    for _cpn, _cpt in param_ctypes:
        _call_arg_parts.append(_sig_pn(_cpn))
    call_args = ', '.join(_call_arg_parts)
    # The `_step` template below emits this fixed message as a `char *`
    # word (`mojo_exc_msg_set`), so it joins the unit's literal pool like
    # every other literal that can become a word (_cpp_note_str_literal).
    gcc_._cpp_note_str_literal(
        gen, "can't send non-None value to a just-started generator")
    lines = [
        f"struct {promise};",
        f"using {handle_t} = std::coroutine_handle<{promise}>;",
        f"struct {task} {{",
        f"    using promise_type = {promise};",
        f"    {handle_t} h;",
        f"}};",
        # `x = yield` reads the word `send()` delivered (see `{base}_send`
        # below). The awaiter is what `co_yield` evaluates to: a plain
        # `co_yield` discards it, `x = co_yield ...` takes the sent word.
        # Defined fully after the promise so await_resume can access promise
        # fields and compute the handle for throw-into-generator checks.
        f"struct {promise}_sent_await {{",
        f"    {promise} *p;",
        f"    bool await_ready() noexcept {{ return false; }}",
        f"    void await_suspend(std::coroutine_handle<>) noexcept {{}}",
        # NOT noexcept: await_resume throws a staged `throw()` exception
        # into the body at the suspension point (the throw_take arm in
        # the definition below) — noexcept there terminated the process
        # instead (contextlib inner part16, measured).
        f"    int64_t await_resume();",
        f"}};",
        f"struct {promise} {{",
        f"    {cpp_value_ctype} current_value{{}};",
        f"    int64_t sent_word{{}};",
        f"    bool started{{}};",
        f"    {task} get_return_object() {{ return {task}{{ {handle_t}::from_promise(*this) }}; }}",
        f"    std::suspend_always initial_suspend() noexcept {{ return {{}}; }}",
        f"    std::suspend_always final_suspend() noexcept {{ return {{}}; }}",
        # Milestone D: an exception that escapes this coroutine's own
        # body uncaught is caught HERE, by the compiler-generated
        # wrapper around the whole coroutine body (invokes
        # unhandled_exception() from within its own catch-all).
        # Written STRAIGHT to the shared mojo_exc_*/mojo_exc_pending
        # globals rather than staged on the promise object first (the
        # obvious first-draft design) — found the hard way, via this
        # milestone's own required real compile+link+RUN verification
        # (not just the -fsyntax-only compile check test_gimple.py
        # does): adding even ONE extra field to a promise type breaks a
        # genuinely unrelated thing, a coroutine function taking 2+
        # parameters, on this project's GCC 15 -- confirmed via a
        # minimal, Mojo-independent repro (a plain promise with one
        # extra bool field plus a 2-parameter coroutine; the SECOND
        # parameter's value was read back out of the UNRELATED extra
        # promise field after resume — a real GCC-15 coroutine-frame-
        # layout miscalculation, not anything about exceptions
        # specifically). The promise here is therefore kept at its
        # ORIGINAL Milestone B/C shape (current_value only) —
        # unhandled_exception() has no reason to touch the promise at
        # all, so this sidesteps the compiler bug entirely rather than
        # working around it.
        f"    void unhandled_exception() {{",
        f"        try {{ std::rethrow_exception(std::current_exception()); }}",
        f"        catch (_MojoCppExc &__e) {{",
        f"            mojo_exc_type_set(__e.type_id);",
        f"            mojo_exc_msg_set(__e.msg);",
        f"            mojo_exc_obj_set(__e.obj);",
        f"            mojo_exc_pending_set(1);",
        f"        }}",
        f"        catch (...) {{",
        f"            /* Some other, non-Mojo C++ exception (e.g. a",
        f"               std::bad_alloc) escaped -- tag 0 (untyped) so",
        f"               it's still reported/catchable as SOME pending",
        f"               exception rather than silently discarded. */",
        f"            mojo_exc_type_set(0);",
        f"            mojo_exc_msg_set(nullptr);",
        f"            mojo_exc_obj_set(nullptr);",
        f"            mojo_exc_pending_set(1);",
        f"        }}",
        f"    }}",
        f"    {promise}_sent_await yield_value({cpp_value_ctype} v) {{ current_value = v; return {{ this }}; }}",
        f"    void return_void() {{}}",
        f"}};",
        f"inline int64_t {promise}_sent_await::await_resume() {{",
        f"    int64_t __tt = 0; char *__tm = nullptr; void *__to = nullptr;",
        f"    int64_t __hw = (int64_t)(intptr_t){handle_t}::from_promise(*p).address();",
        f"    if (mojo_gen_throw_take(__hw, &__tt, &__tm, &__to)) {{",
        f"        throw _MojoCppExc{{__tt, __tm, __to}};",
        f"    }}",
        f"    return p->sent_word;",
        f"}}",
        # Self-recursion (see `self_recursed`/_cpp_yield_from's own
        # `is_self_recursive` branch): `{impl}`'s OWN body, built just
        # below, can call `{base}_start`/`_resume`/`_value`/`_destroy`
        # on itself (a delegating `yield from <this-same-function>
        # (...)`) — those extern "C" wrapper functions are only
        # DEFINED further down, after `{impl}`, so without a forward
        # declaration here first, g++ sees an undeclared-identifier
        # error at the self-call site (confirmed: this exact "was not
        # declared in this scope" error, for all four wrapper names,
        # reproduced before this forward-declaration block was added).
        # Harmless/unused when `self_recursed` is False (the ordinary,
        # non-recursive case) — nothing else in this file's own
        # generated .cpp text depends on absence of a forward decl.
        *([f"extern \"C\" MojoGenerator *{base}_start ({cpp_sig});",
           f"extern \"C\" {cpp_bool} {base}_resume (MojoGenerator *g);",
           f"extern \"C\" {cpp_bool} {base}_send (MojoGenerator *g, int64_t word);",
           f"extern \"C\" {cpp_value_ctype} {base}_value (MojoGenerator *g);",
           f"extern \"C\" void {base}_destroy (MojoGenerator *g);"]
          if self_recursed else []),
        # Forward declarations for `yield from <other-generator>(...)`
        # callees whose own unit comes LATER in this .cpp -- see
        # `_cpp_fwd_gen_delegates`'s own comment at its initialisation
        # above. One four-declaration set per recorded callee, each
        # carrying that callee's OWN signature and value type (both
        # resolved from its registered api entry, not from this unit's).
        *([d for _fd in fwd_delegates
           for d in (f"extern \"C\" MojoGenerator *{_fd[0]}_start ({_fd[1]});",
                     f"extern \"C\" {cpp_bool} {_fd[0]}_resume (MojoGenerator *g);",
                     f"extern \"C\" {cpp_bool} {_fd[0]}_send (MojoGenerator *g, int64_t word);",
                     f"extern \"C\" {_fd[2]} {_fd[0]}_value (MojoGenerator *g);",
                     f"extern \"C\" void {_fd[0]}_destroy (MojoGenerator *g);")]),
        # Value-carrying `return` channel (see the eligibility
        # computation above): one extern "C" global per unit, written by
        # the body's valued `return` right before co_return and read by
        # consumers after the generator reports done. C-linkage spelling
        # so cross-unit consumers can declare it by name. (The
        # initializer makes this a definition, not just a declaration.)
        *( [f"extern \"C\" {gimple_exprtypes._c_to_cpp_scalar_type(_ret_ct)} {_ret_base} = 0;"]
           if _has_return_value else [] ),
        # Nested non-capturing sync helper functions this generator's body
        # calls (see `_cpp_compile_nested_sync_helpers`) — emitted `static`
        # here, ahead of `{impl}`, so the coroutine body's resolved calls
        # to `{base}_h_<name>(...)` see a definition.
        *nested_helper_lines,
        f"static {task} {impl} ({cpp_sig}) {{",
        *(f"    {d}" for d in func_decls),
        *body_lines,
        f"    co_return;",
        f"}}",
        f'extern "C" MojoGenerator *{base}_start ({cpp_sig}) {{',
        f"    {task} __task = {impl} ({call_args});",
        f"    return reinterpret_cast<MojoGenerator *>(__task.h.address());",
        f"}}",
        # One resume implementation for both entries. `word` is what the
        # suspended `x = yield` reads on the way back in: `{base}_resume`
        # (next(), a for loop, yield from) delivers the None box, the same
        # word those consumers always meant; `{base}_send` delivers the sent
        # value. It is stored before the handle resumes, so it is in place
        # when the coroutine continues past its `co_yield`.
        f"static {cpp_bool} {base}_step (MojoGenerator *g, int64_t word) {{",
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        f"    if (h.done()) return false;",
        f"    if (!h.promise().started) {{",
        f"        if (word != mojo_box_none()) {{",
        f"            mojo_exc_type_set(348628165);",
        f"            mojo_exc_msg_set((char *)\"can't send non-None value to a just-started generator\");",
        f"            mojo_exc_pending_set(1);",
        f"            return false;",
        f"        }}",
        f"        h.promise().started = true;",
        f"    }}",
        f"    h.promise().sent_word = word;",
        # Cleared right before resuming (not after — see
        # mojo_exc_pending_get's docstring in fire_runtime.h): this
        # resume call is the only thing that could set it again before
        # anyone looks, so this is just belt-and-suspenders against a
        # flag some earlier, unrelated call left set without a
        # consumer ever clearing it.
        f"    mojo_exc_pending_set(0);",
        f"    h.resume();",
        # See fire_runtime.h's long comment on _mojo_exc_pending: this
        # is the ONE place a compiled generator's own escaped exception
        # is translated into the shared, pre-existing mojo_exc_type/
        # msg/obj slots -- every ordinary (never-suspended) consumer of
        # this generator's `_resume` (a `for` loop, next(), or a
        # `yield from` delegation loop one level up) checks
        # mojo_exc_pending_get() immediately after seeing `_resume`
        # return false to tell real exhaustion apart from this.
        f"    if (mojo_exc_pending_get()) return false;",
        f"    return !h.done();",
        f"}}",
        f'extern "C" {cpp_bool} {base}_resume (MojoGenerator *g) {{',
        f"    return {base}_step(g, mojo_box_none());",
        f"}}",
        f'extern "C" {cpp_bool} {base}_send (MojoGenerator *g, int64_t word) {{',
        f"    return {base}_step(g, word);",
        f"}}",
        f'extern "C" {cpp_value_ctype} {base}_value (MojoGenerator *g) {{',
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        f"    return h.promise().current_value;",
        f"}}",
        f'extern "C" void {base}_destroy (MojoGenerator *g) {{',
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        f"    if (h) h.destroy();",
        f"}}",
    ]
    lines.extend(_cpp_generator_sig_lines(gen, fn, base, param_ctypes, cpp_value_ctype,
                                          extra_captures, struct_name))
    # Plain unpack loop, NOT `[ct for _, ct in param_ctypes]` — a
    # comprehension's tuple-unpack target boxes to int64_t self-hosted.
    _ret_cts = []
    for _rpn, _rct in param_ctypes:
        _ret_cts.append(_rct)
    return '\n'.join(render_lines(lines)), value_ctype, base, _ret_cts


_SIG_WORD_CTYPES = frozenset({'int64_t', '_Bool', 'int', 'char *',
                              'MojoList *', 'MojoDict *', 'MojoSet *'})


def _cpp_sig_default_word(gen, dv, is_double: bool = False,
                          param_ctype=None) -> str | None:
    """C++ text of a parameter DEFAULT as an int64_t word, for a generator's
    runtime signature (`mojo_gen_sig_register`); None when the default is not
    one this can spell, which leaves the generator unregistered (calling it by
    value with keywords then raises a catchable TypeError rather than guessing).

    `param_ctype` is the callee's declared C type for that slot. It matters
    for exactly one default: `None`. A word parameter must receive the SAME
    boxed word the direct-call padding passes (`mojo_box_none()`), not the
    literal 0, because `mojo_word_is_none(0)` is FALSE — a callee testing
    `x is None` (c_common/tables.py's `_normalize_fix_read`) otherwise takes
    the `else: raise NotImplementedError(x)` arm. A pointer parameter keeps
    the real NULL, matching `_null_default_pair` / `_default_expr_to_pair`.
    """
    if is_double:
        # The word is the double's bit pattern (`mojo_double_from_bits`).
        if dv is None:
            return '0'
        _num = None
        if isinstance(dv, gimple_ctypes.IntLiteral):
            _num = float(dv.value)
        elif isinstance(dv, gimple_ctypes.FloatLiteral):
            _num = float(dv.value)
        if _num is None:
            return None
        return f'mojo_double_to_bits({_num!r})'
    if dv is None:
        return '0'
    if isinstance(dv, gimple_ctypes.BoolLiteral):
        return '1' if dv.value else '0'
    if isinstance(dv, gimple_ctypes.IdentExpr):
        if gimple_ctypes.TypeLattice.is_none_type(dv.name):
            # The direct-call padding (`_default_expr_to_pair`, the
            # `is_none_type` arm) answers `mojo_box_none()` for a non-pointer
            # slot and a typed NULL for a pointer one. Register the same word
            # so every path pads the same value: a call that reaches this
            # table (a local alias `f = g; f()`, a cross-module binding whose
            # snapshot lost the defaults) and a direct `g()` cannot disagree.
            # `_as_str`: on the self-hosted path a ctype read out of a list of
            # pairs re-boxes to int64_t, and the bare `isinstance(str)` test
            # would then miss a real pointer spelling.
            _pc = gimple_ctypes._as_str(param_ctype) if param_ctype is not None else ''
            if gimple_ctypes.TypeLattice.ends_with_star(_pc):
                return '0'
            return 'mojo_box_none()'
        if dv.name == 'False':
            return '0'
        if dv.name == 'True':
            return '1'
        _api = (getattr(gen, '_generator_api', None) or {}).get(dv.name)
        if (_api is not None and dv.name in getattr(gen, '_supported_generators', ())
                and not gimple_ctypes._as_str(_api['base']).startswith('__mgco_')):
            return f"(int64_t)(intptr_t)(void *){_api['base']}_start"
        # A module FUNCTION named as a default (`_f=upper`, or a compiled
        # async function `_f=known_cb`): its word cannot be spelled yet. An
        # async function's bare csym is defined nowhere (its only bodies are
        # the companion `_mojoasync_*` units), and the async maps are EMPTY
        # while generator units are generated — so the choice between the
        # bare csym and `<base>_start` is deferred to assembly, where
        # `module_gen._cpp_resolve_fnvalue_placeholders` answers it from the
        # final registrations (the same answer the C-side `_funcptr_` table
        # gives for that name).
        if (_api is None and dv.name in getattr(gen, 'func_param_types', {})
                and dv.name not in getattr(gen, '_global_var_types', {})
                and dv.name not in getattr(gen, 'struct_field_types', {})):
            return f"(int64_t)(intptr_t)(void *)@@FNVALUE:{dv.name}@@"
        # A builtin with a runtime-callable-word implementation: `_open=open`
        # is Tools/c-analyzer's `read_table` default. One unspellable default
        # drops the generator's whole signature (see `_cpp_generator_sig_lines`),
        # which also lost the perfectly spellable `csv.reader` and the tab
        # separator, so calls by value got 0 for every default.
        _bw = _BUILTIN_DEFAULT_WORDS.get(dv.name)
        if _bw is not None:
            return f"(int64_t)(intptr_t)(void *){_bw}"
        return None
    if isinstance(dv, gimple_ctypes.IntLiteral):
        return str(dv.value)
    if isinstance(dv, gimple_ctypes.StringLiteral) and not getattr(dv, 'is_bytes', False):
        _desc = gimple_ctypes._c_escape(dv.value)
        gcc_._cpp_note_str_literal(gen, _desc)
        return f'(int64_t)(intptr_t)"{_desc}"'
    if (isinstance(dv, gimple_ctypes.MemberExpr)
            and isinstance(dv.obj, gimple_ctypes.IdentExpr)):
        _fv = _RUNTIME_CALLABLE_WORDS.get(f'{dv.obj.name}.{dv.member}')
        if _fv:
            return f'(int64_t)(intptr_t)(void *){_fv}'
    return None


#: `module.attr` callables as function VALUES: the same table calls_shared
#: keeps for every other lowering, not a second copy of it.
_RUNTIME_CALLABLE_WORDS = _RUNTIME_CALLABLE_VALUES

#: Builtins that can be a parameter DEFAULT and have a runtime callable VALUE.
#: `open` is the real one: `_open=open` in Tools/c-analyzer's `read_table`,
#: and `opener=open`. Its word is a variadic callable (`mojo_open_w`), so a
#: call through the value binds `open`'s arguments by its own signature.
_BUILTIN_DEFAULT_WORDS = {
    'open': 'mojo_open_w',
}


def _cpp_generator_sig_lines(gen, fn: FunctionDef, base, param_ctypes, cpp_value_ctype,
                             extra_captures, struct_name) -> list:
    """The constructor that registers a free generator's runtime signature
    (parameter names, where the keyword-only ones start, defaults as words, how
    its yielded value is read) with `mojo_gen_sig_register`, so a call through
    the generator's `_start` ADDRESS used as a value (`mojo_dyn_call`) can bind
    keywords by name and a `for` over the returned handle can drain it.
    Emitted only for a plain free generator whose every default is spellable
    and whose parameters are words or doubles. A double travels in a float
    register, so the signature carries a per-parameter `is_double` mask and
    `_gen_sig_call` passes the integer and floating-point words separately
    (the two register files are assigned independently on both supported
    ABIs); that bounds a unit at 6 integer and 8 double parameters."""
    if extra_captures or struct_name is not None or len(param_ctypes) > 8:
        return []
    _vk = {'int64_t': 0, '_Bool': 1, 'double': 2, 'char *': 3}.get(cpp_value_ctype)
    if _vk is None:
        if (gimple_ctypes.TypeLattice.is_set(cpp_value_ctype) or gimple_ctypes.TypeLattice.is_dict(cpp_value_ctype) or gimple_ctypes.TypeLattice.is_list(cpp_value_ctype)):
            _vk = 4
        elif (gimple_ctypes.TypeLattice.ends_in_star(cpp_value_ctype)
                and cpp_value_ctype[:-2] in gen.struct_field_types):
            # A struct-pointer yield travels as its pointer word: the
            # runtime signature's vkind only decides how `_gen_drain`
            # appends an element (word, like kind 0's int append) and
            # `_gen_sig_call` ignores it, so kind 0 registers the shape.
            # Without a registration, a call through the escaping
            # trampoline (`mojo_gen_call_with`) found no signature and
            # raised TypeError for every struct-yielding moved generator.
            _vk = 0
        else:
            return []
    _names = [gimple_ctypes._as_str(_pn) for _pn, _ in param_ctypes]
    # A generator that yields a parameter declared `object` (a dynamic word:
    # an escaping closure generator's caller-supplied argument) yields words
    # whose kind - string or integer - only the run time knows.
    _obj_params = set()
    for _pn0, _pa0 in (fn.params or []):
        if _pa0 == 'object':
            _obj_params.add(gimple_ctypes._as_str(_pn0))
    if _vk == 0 and _obj_params:
        for _yn in gimple_exprtypes._walk_ast(fn.body):
            if (isinstance(_yn, gimple_ctypes.YieldExpr)
                    and isinstance(_yn.value, gimple_ctypes.IdentExpr)
                    and _yn.value.name in _obj_params):
                _vk = 5
                break
    # A struct pointer travels in an integer register like any word (an
    # escaping method generator takes its receiver this way).
    for _pn, _ct in param_ctypes:
        if _ct not in _SIG_WORD_CTYPES and not gimple_ctypes.TypeLattice.is_double(_ct) and not (
                gimple_ctypes.TypeLattice.ends_in_star(_ct) and _ct[:-2] in gen.struct_field_types):
            return []
    _isd = ['1' if gimple_ctypes.TypeLattice.is_double(_ct) else '0' for _pn, _ct in param_ctypes]
    if len(_isd) - _isd.count('1') > 6:
        return []
    # The one `*args` and `**kwargs` slot, by index; `-1` when there is none.
    _star = _kwstar = -1
    for _i, (_pn1, _pa1) in enumerate(fn.params or []):
        _spelled = gimple_ctypes._as_str(_pn1)
        if _spelled.startswith('**'):
            _kwstar = _i
        elif _spelled.startswith('*'):
            _star = _i
    _defs = getattr(fn, 'param_defaults', None) or {}
    _kwonly = [gimple_ctypes._as_str(_k) for _k in (getattr(fn, 'kwonly', None) or [])]
    _fk = len(_names)
    for _i, _n in enumerate(_names):
        if _n in _kwonly:
            _fk = _i
            break
    _words = []
    _has = []
    for _i, _n in enumerate(_names):
        _has_def = bool(fn.param_has_default.get(_n)) if getattr(fn, 'param_has_default', None) else (_n in _defs)
        if _has_def:
            _w = _cpp_sig_default_word(gen, _defs.get(_n), _isd[_i] == '1',
                                       gimple_ctypes._as_str(param_ctypes[_i][1]))
            if _w is None:
                return []
        else:
            _w = '0'
        _words.append(_w)
        _has.append('1' if _has_def else '0')
    _np = len(_names)
    _namelist = ', '.join('"%s"' % _n for _n in _names) or '""'
    out = [
        f"__attribute__((constructor)) static void {base}_sig_reg () {{",
        f"    static const char *const _nm[] = {{ {_namelist} }};",
        f"    static int64_t _df[{max(_np, 1)}];",
        f"    static const unsigned char _hd[{max(_np, 1)}] = {{ {', '.join(_has) or '0'} }};",
        f"    static const unsigned char _id[{max(_np, 1)}] = {{ {', '.join(_isd) or '0'} }};",
    ]
    for _i, _w in enumerate(_words):
        out.append(f"    _df[{_i}] = {_w};")
    out.append(f"    mojo_gen_sig_register((void *){base}_start, (void *){base}_resume, "
               f"(void *){base}_value, (void *){base}_destroy, {_vk}, {_np}, _nm, {_fk}, _df, _hd, _id);")
    if _star >= 0 or _kwstar >= 0:
        out.append(f"    mojo_gen_sig_star((void *){base}_start, {_star}, {_kwstar});")
    out.append("}")
    return out


_HELPER_SCALAR_CTYPES = frozenset({
    'int', 'int64_t', 'double', '_Bool', 'char *',
    'MojoList *', 'MojoDict *', 'MojoSet *',
})
# Free names a nested helper may reference without it counting as an
# enclosing-scope capture: Python builtins this coroutine-body emitter
# already lowers (or safely stubs) and the always-available literals.
_HELPER_FREE_BUILTINS = frozenset({
    'None', 'True', 'False',
    'len', 'ord', 'chr', 'str', 'repr', 'int', 'float', 'bool', 'abs',
    'min', 'max', 'sum', 'range', 'enumerate', 'zip', 'reversed', 'sorted',
    'list', 'dict', 'set', 'tuple', 'frozenset',
    'map', 'filter', 'any', 'all', 'isinstance', 'print',
})


def _helper_bound_names(body: list) -> set:
    """Names locally bound anywhere in `body` (a nested helper's own body,
    not crossing into deeper `def`s) — assignment / augmented-assignment /
    walrus / `for` / `with ... as` / `except ... as` / `var` targets. Used
    to tell a helper's own locals apart from genuine enclosing-scope
    captures."""
    bound: set = set()
    for n in gimple_exprtypes._walk_own_body(body):
        bound |= gimple_exprtypes._binding_node_names(n)
    return bound


def _binding_site_count(body: list, name: str) -> int:
    """How many binding SITES in `body` (own scope, as `_helper_bound_names`)
    bind `name`. A parameter must have none, a local exactly its one `var`
    declaration; anything else is a rebinding."""
    return sum(1 for n in gimple_exprtypes._walk_own_body(body)
               if name in gimple_exprtypes._binding_node_names(n))


def _nested_generator_captures(stmts: list) -> dict[int, list[str]]:
    """Map `id(g)` -> the sorted enclosing-scope names a NESTED generator
    `g` reads, for every generator `g` that is defined inside another `def`
    in `stmts` and reads a parameter or local of that enclosing `def`.

    Such a generator has no capture model on the coroutine path: its body
    would name the enclosing variable at file scope, which g++ rejects with
    "'name' was not declared in this scope" blaming the generated .cpp.
    `g` is lifted into the module's generator set by `_walk_ast`, so the
    emitter would otherwise see it as an ordinary free generator. Only
    names that an enclosing `def` binds (its parameters and its own
    locals, via `_helper_bound_names`) count — a name that is a module
    global or a builtin is not a capture, and a name the generator rebinds
    itself is not either.
    """
    enclosing: dict[int, set] = {}
    nested: dict[int, gimple_ctypes.FunctionDef] = {}
    for f in gimple_exprtypes._walk_ast(stmts):
        if not isinstance(f, gimple_ctypes.FunctionDef):
            continue
        scope = {pn for pn, _ in (f.params or [])} | _helper_bound_names(f.body)
        for g in gimple_exprtypes._walk_ast(f.body):
            if (isinstance(g, gimple_ctypes.FunctionDef) and g is not f
                    and g.is_generator):
                enclosing.setdefault(id(g), set()).update(scope)
                nested[id(g)] = g
    out: dict[int, list[str]] = {}
    for gid, g in nested.items():
        own = {pn for pn, _ in (g.params or [])} | _helper_bound_names(g.body)
        reads = (gimple_exprtypes._used_idents_deep(g.body)
                 | _fstring_field_names(g.body))
        # A `nonlocal k` names the enclosing local even though the body
        # also binds it (`k = k + 1` makes it "own" below). Without this, a
        # generator that writes its enclosing local compiles with a fresh
        # local of the same name and the write never reaches the enclosing
        # frame -- silently wrong output, not a refusal.
        nonlocal_names = {n for x in gimple_exprtypes._walk_ast(g.body)
                          if isinstance(x, N.NonlocalStmt) for n in x.names}
        caps = ((reads & enclosing[gid]) - own) | (nonlocal_names & enclosing[gid])
        if caps:
            out[gid] = sorted(caps)
    return out


# The C types a compiled generator's parameter (and, since a nested generator
# threads its captures in as parameters, a captured enclosing name) may have.
# One list for both: a capture is a parameter of the coroutine frame.
_GENERATOR_PARAM_CTYPES = ('int64_t', 'double', '_Bool', 'char *', 'MojoList *',
                           'MojoDict *', 'MojoSet *')


def _only_directly_called(body: list, name: str) -> bool:
    """True when every reference to `name` inside `body` is the callee of a
    direct call. Only the direct call has a call site that threads the
    captured values (emit_calls._emit_nested_generator_start_call); a bare
    reference (`return g`, `h = g`) would hand out a generator whose captures
    were never supplied, so it must keep the honest refusal."""
    called: set = set()
    refs: list = []
    for nd in gimple_exprtypes._walk_ast(body):
        if (isinstance(nd, gimple_ctypes.CallExpr)
                and isinstance(nd.func, gimple_ctypes.IdentExpr)
                and nd.func.name == name):
            called.add(id(nd.func))
        elif isinstance(nd, gimple_ctypes.IdentExpr) and nd.name == name:
            refs.append(nd)
    return all(id(r) in called for r in refs)


def _compile_nested_generator_closures(gen, outer_fn: gimple_ctypes.FunctionDef,
                                       generator_fns: dict) -> None:
    """Compile each NESTED sync generator of `outer_fn` that reads enclosing
    names, by threading those names into its C++ coroutine frame as
    trailing parameters (the same by-value capture the nested async closure
    path uses, `_compute_nested_closure_captures` + `extra_captures`).

    Scope, deliberately narrow -- everything else keeps the honest refusal
    `_gen_cpp_generator_unit` already gives:
      * the generator is a DIRECT top-level statement of `outer_fn` (the same
        scope `_compile_nested_async_functions` walks), not a method, and it
        is only ever CALLED by name from `outer_fn` (`_only_directly_called`).
        A generator RETURNED from `outer_fn` (the escaping shape) no longer
        reaches this claim: `mojo/middle/coro.py`'s `_lower_escaping_
        generators` moves it to module level before the backend runs, leaving
        a variadic trampoline the ordinary nested-closure mechanism compiles;
        the escapes that path leaves alone (a nonlocal write, a rebound
        capture) keep the honest refusal from the generic pass below;
      * every enclosing name it reads is one `_compute_nested_closure_
        captures` resolves against `outer_fn`'s params and top-level locals
        (`_enclosing_scope_with_locals`) -- a read of anything else is not
        claimed; that resolver seeds only scalar parameters and locals
        (int64_t/double/_Bool), so a char * capture is not threaded yet and
        keeps the honest refusal;
      * no captured name is REBOUND in `outer_fn`'s own body: a parameter
        has no binding site and a local has exactly its one `var`
        declaration. Python reads an enclosing name at each resume, so a
        snapshot taken at the call is only equal to that when nothing ever
        rebinds it.
    A claimed generator is registered in `gen._nested_generator_api` keyed
    by (outer_fn.name, generator name) -- the same key shape the call site
    uses for `_async_closure_api` -- and removed from `generator_fns`, so the
    module-level generator passes neither refuse nor register it by bare
    name. Anything not claimed is left in `generator_fns` untouched."""
    outer_scope = None
    outer_params = {_pn.lstrip('*') for _pn, _ in (outer_fn.params or [])}
    for inner in outer_fn.body:
        if not (isinstance(inner, gimple_ctypes.FunctionDef)
                and inner.is_generator and not inner.is_async):
            continue
        if id(inner) not in generator_fns:
            continue
        read = gen._nested_gen_captures.get(id(inner))
        if not read:
            continue
        if not _only_directly_called(outer_fn.body, inner.name):
            continue
        if outer_scope is None:
            outer_scope = gen._enclosing_scope_with_locals(outer_fn)
        caps = gen._compute_nested_closure_captures(inner, outer_scope)
        # Every enclosing name the generator reads must be one we can
        # resolve; a read that the scope does not cover stays refused.
        if [_cn for _cn, _ in caps] != list(read):
            continue
        # A captured name is snapshotted when the generator is CALLED, which
        # equals Python's read-at-each-resume when nothing rebinds it after.
        # Exactly one site (a parameter: none) is the original rule; further
        # rebindings are fine too provided every one of them precedes the
        # `def` in the enclosing body, so the name is final by then
        # (iterutil's `items = iter(items)` before `def chain()`).
        # An explicit loop, not `next(<genexp>)`: compiling this module with the
        # self-hosted compiler raised `'_inner_ix'` here (mojoc87), the same
        # failure as `coro.py`'s `pos = next(...)`.
        _inner_ix: int = -1
        for _ix in range(len(outer_fn.body)):
            if outer_fn.body[_ix] is inner:
                _inner_ix = _ix
                break
        if _inner_ix < 0:
            raise StopIteration
        _before = outer_fn.body[:_inner_ix]
        _after = outer_fn.body[_inner_ix + 1:]
        if any(_binding_site_count(outer_fn.body, _cn)
               != (0 if _cn in outer_params else 1)
               and (_binding_site_count(_after, _cn) != 0
                    or (_cn not in outer_params
                        and _binding_site_count(_before, _cn) == 0))
               for _cn, _ in caps):
            continue
        # `self` in a method cannot be supplied to a nested generator whose
        # result escapes the enclosing frame (the receiver would outlive the
        # method's frame), so do not thread it as a capture in that case and
        # let the generator unit refuse it honestly.
        _caps_for_compile = list(caps)
        if any(_cn == 'self' for _cn, _ in caps) and coro_mod._generator_result_escapes(outer_fn, inner.name):
            _caps_for_compile = [(_cn, _ct) for _cn, _ct in caps if _cn != 'self']
        # Captured names the enclosing function's contract marks kind-mixed
        # stay kind-mixed inside the generator frame.
        gen._cpp_inherited_mixed = set(
            _cn for _cn, _ in caps
            if _cn in getattr(gen, '_param_elem_mixed', {}).get(outer_fn.name, ()))
        try:
            cpp_text, value_ctype, base, param_ctypes = gen._gen_cpp_generator_unit(
                inner, extra_captures=_caps_for_compile)
        except gimple_exprtypes._UnsupportedGeneratorShape as e:
            gen._cpp_refusal_reasons.setdefault(inner.name, str(e))
            continue
        gen._nested_generator_api[(outer_fn.name, inner.name)] = {
            'base': base, 'value_ctype': value_ctype,
            'params': param_ctypes, 'captures': caps,
            'nested_name': inner.name,
            'tagged': gen._cpp_last_tagged_yield,
            'struct_tags': getattr(gen, '_cpp_last_struct_tags', None),
            'tuple_slot_ctypes': getattr(gen, '_cpp_last_tuple_slot_ctypes', None),
            'mixed_slots': bool(getattr(gen, '_cpp_last_mixed_slots', False)),
        }
        gen.func_param_types[f"{base}_start"] = param_ctypes
        gen._generator_cpp_units.append(cpp_text)
        generator_fns.pop(id(inner), None)


def _nested_generator_sibling_defs(stmts: list) -> dict[int, list]:
    """Map `id(g)` -> the `def`s that sit beside a NESTED generator `g` in
    the enclosing `def`'s own body (`g`'s siblings, excluding `g` itself),
    for every generator `g` defined inside another `def` in `stmts`.

    `g` is lifted into the module's generator set by `_walk_ast`, so its
    coroutine body sees only its own body. A sibling `def` that `g` calls
    (`def t0(): def nested(): ...; def gen(): yield nested()`) is therefore
    not in `g.body` and would be refused as an unresolved callee, even
    though it is exactly the non-capturing sync helper that
    `_cpp_compile_nested_sync_helpers` already knows how to compile when it
    is defined inside the generator. `_nested_generator_captures` does not
    count a called name as a capture (a call's callee is not a value the
    generator reads), so these siblings are reachable only through this map.
    """
    out: dict[int, list] = {}
    for f in gimple_exprtypes._walk_ast(stmts):
        if not isinstance(f, gimple_ctypes.FunctionDef):
            continue
        defs = [d for d in f.body if isinstance(d, gimple_ctypes.FunctionDef)]
        for g in gimple_exprtypes._walk_ast(f.body):
            if (isinstance(g, gimple_ctypes.FunctionDef) and g is not f
                    and g.is_generator):
                out[id(g)] = [d for d in defs if d is not g]
    return out


def _helper_kw_renames(params) -> dict:
    """`{param: _kw_param}` for each helper parameter whose name collides with
    a C/C++ keyword. Applied in both the helper signature and every body read
    (via `gen._cpp_kw_param_renames`), exactly as the coroutine `{impl}` does."""
    return {
        pn: f"_kw_{pn}" for pn, _ in params
        if pn in gimple_ctypes._C_KEYWORDS
        or pn in gimple_ctypes._CPP_KEYWORD_FIELDS
        or pn in gimple_ctypes._C_PARAM_EXTRA_KEYWORDS
    }


def _closure_factory_parts(d: gimple_ctypes.FunctionDef):
    """`(closure, pre)` when `d` is a closure FACTORY: a sync `def` whose body
    is some statements `pre` followed by a final `return C`, where `C` is the
    one nested `def` in the whole body (and `pre` holds no other `def` and no
    other `return`). Otherwise None.

    `C` is returned by value, so its captures are `d`'s parameters and locals
    as they stand when the `return` runs. Nothing can assign them afterwards,
    which is what makes capturing by value exact (see
    `_try_compile_closure_factory`)."""
    if not d.body or not isinstance(d.body[-1], gimple_ctypes.ReturnStmt):
        return None
    ret = d.body[-1].value
    if not isinstance(ret, gimple_ctypes.IdentExpr):
        return None
    pre = d.body[:-1]
    # `_walk_own_body` never yields a FunctionDef (it stops at them), so the
    # nested defs come from the full walk.
    nested = [n for n in gimple_exprtypes._walk_ast(pre)
              if isinstance(n, gimple_ctypes.FunctionDef)]
    if len(nested) != 1 or nested[0].name != ret.name:
        return None
    if any(isinstance(n, gimple_ctypes.ReturnStmt)
           for n in gimple_exprtypes._walk_own_body(pre)):
        return None
    return nested[0], [n for n in pre if n is not nested[0]]


def _cpp_compile_nested_sync_helpers(gen, fn: gimple_ctypes.FunctionDef,
                                     base: str, declared: dict,
                                     self_fields, struct_name) -> list:
    """Compile every nested NON-CAPTURING sync `def` that `fn` (a
    generator being lowered to a C++20 coroutine) actually calls from its
    own body into a standalone `static` C++ function, returning the lines
    of C++ text to emit ahead of the coroutine `{impl}` and registering
    each on `gen._cpp_nested_helper_syms` (name -> C symbol). Also seeds
    `declared[name]` with each helper's return ctype so the coroutine
    body's `x = helper(...)` assignments infer the right local type.

    Deliberately conservative — a helper is compiled ONLY when:
      * it is actually referenced as a direct callee (`name(...)`) in `fn`'s
        own body (so a generator that already compiles is never perturbed);
      * it is a plain sync `def` (not a generator, not `async`) with no
        further nested `def` in its body (a returned closure is the
        genuinely feature-sized case and stays refused);
      * it captures nothing from the enclosing scope — every free name is a
        parameter, one of its own locals, a module-level global/function, a
        sibling nested `def`, or a recognized builtin;
      * every parameter resolves to a scalar/string/container ctype
        (no *args/**kwargs);
      * every value-carrying `return` has a statically inferrable
        scalar/string/container ctype and they all agree (or the helper
        has no valued return at all -> `void`);
      * its body fully lowers through the ordinary coroutine-body emitter.
    Any failure just skips that helper: its call stays unresolved and the
    whole generator falls back to the honest refusal, exactly as before.
    """
    own_defs = [n for n in fn.body if isinstance(n, gimple_ctypes.FunctionDef)]
    # A nested generator's enclosing `def` supplies further candidates: the
    # sibling `def`s beside it (see `_nested_generator_sibling_defs`). A
    # sibling the generator's own body also defines is shadowed by it.
    _own_names = {d.name for d in own_defs}
    _sibs = getattr(gen, '_nested_gen_sibling_defs', {}).get(id(fn), [])
    direct_defs = own_defs + [d for d in _sibs if d.name not in _own_names]
    if not direct_defs:
        return []
    def_by_name = {d.name: d for d in direct_defs}
    sibling_names = set(def_by_name)
    # Callees referenced directly in fn's own body (not inside the nested
    # defs themselves).
    called: set = set()
    for n in gimple_exprtypes._walk_own_body(fn.body):
        if (isinstance(n, gimple_ctypes.CallExpr)
                and isinstance(n.func, gimple_ctypes.IdentExpr)):
            called.add(n.func.name)
    targets = [d for d in direct_defs if d.name in called]
    if not targets:
        return []

    module_names = (set(getattr(gen, '_cpp_early_global_names', None) or ())
                    | set(getattr(gen, '_cpp_module_fn_names', None) or ())
                    | set(getattr(gen, '_all_generator_names', None) or ())
                    | set(gen.struct_field_types.keys()))

    fwd: list = []
    defs: list = []
    reg_rettypes: dict = {}
    _known_structs = frozenset(gen.struct_field_types.keys())
    _self_ctype = f"{struct_name} *" if struct_name else None
    _trusted = gcc_._cpp_trusted_fn_return_types(gen)

    def _helper_param_defaults(d: gimple_ctypes.FunctionDef, params: list) -> list:
        """`[(param name, default AST node or None)]` for every parameter of
        helper `d`, in signature order. The C signature has no default
        arguments, so a call site that omits a slot needs the declared default
        to pad it (`cpp_core._cpp_nested_helper_call_args`)."""
        _dflts = getattr(d, 'param_defaults', None) or {}
        return [(pn, _dflts.get(pn)) for pn, _ in params]

    def _supported_helper_ctype(ct) -> bool:
        """A ctype a nested helper's parameter or return may carry in its
        emitted `static` signature: the scalar/string/container set, a
        pointer to a struct this module has a layout for (`Stats *` --
        summarize_stats.py's `calc(stats: Stats) -> Rows` closure), or a
        typed `std::function<...>` callable. Anything else keeps the
        honest refusal: emitting a guessed type risks a g++ hard-fail
        with no fallback."""
        if ct in _HELPER_SCALAR_CTYPES:
            return True
        if isinstance(ct, str) and ct.startswith('std::function<'):
            return True
        return (isinstance(ct, str) and gimple_ctypes.TypeLattice.ends_in_star(ct)
                and ct[:-2] in _known_structs)

    def _infer_helper_param_ctypes(d: gimple_ctypes.FunctionDef):
        """Per-parameter ctype for nested helper `d`: its annotation when
        that resolves to a supported ctype (`_supported_helper_ctype`:
        scalar/string/container, known-struct pointer, typed callable), else
        the type inferred from EVERY positional call site (in `fn`'s body
        and in the sibling helpers') — all of which must agree. Returns
        None (reject the helper) if any parameter can't be pinned down —
        emitting a helper with a guessed parameter type risks an
        invalid-conversion g++ hard-fail with no fallback."""
        out: list = []
        # (call-args, known-map) pairs for every unambiguous positional
        # call of d by name.
        sites: list = []
        scopes = [(fn.body, declared)] + [
            (sd.body, None) for sd in direct_defs if sd is not d]
        for body, kmap in scopes:
            for x in gimple_exprtypes._walk_own_body(body):
                if (isinstance(x, gimple_ctypes.CallExpr)
                        and isinstance(x.func, gimple_ctypes.IdentExpr)
                        and x.func.name == d.name and len(x.kwargs or []) == 0):
                    sites.append((x.args, kmap or {}))
        try:
            usage = gen._infer_param_types(d) or {}
        except Exception:
            usage = {}
        for i, (pn, pt) in enumerate(d.params or []):
            ann = gen._param_ctype(pn, pt, d) if pt is not None else None
            if gimple_ctypes.TypeLattice.is_c_int(ann):
                ann = 'int64_t'
            if pt is not None and _supported_helper_ctype(ann):
                out.append((pn, ann))
                continue
            seen: set = set()
            for cargs, kmap in sites:
                if i >= len(cargs):
                    seen.add(None)
                    continue
                t = gimple_exprtypes._infer_simple_expr_ctype(
                    cargs[i], kmap, self_fields, gen._async_api, None,
                    _known_structs, None, gen.func_return_types, _trusted,
                    self_struct_ctype=_self_ctype)
                if gimple_ctypes.TypeLattice.is_c_int(t):
                    t = 'int64_t'
                seen.add(t if _supported_helper_ctype(t) else None)
            if len(seen) == 1 and None not in seen:
                _only = None
                for _s in seen:
                    _only = _s
                out.append((pn, _only))
                continue
            # Word-compatible disagreement (`char *` message word at one
            # call site, `int64_t` at another — Lib/contextlib.py's
            # `_fix_exception_context(new_exc, old_exc)`, whose args are
            # an except-bound message and an exc-details word): both
            # travel as one 8-byte word, so the helper parameter is the
            # word type and call sites pass bits unchanged.
            if seen and seen <= {'char *', 'int64_t'}:
                out.append((pn, 'int64_t'))
                continue
            # Last resort: usage-based inference from the helper's own
            # body (`param.partition(...)`, `x in param`, `param[i]`, ...),
            # the same signal `_param_ctype` consults for module-level
            # unannotated params.
            u = usage.get(pn)
            u = 'int64_t' if gimple_ctypes.TypeLattice.is_c_int(u) else u
            if _supported_helper_ctype(u):
                out.append((pn, u))
            else:
                return None
        return out

    def _helper_return_ctype(body, hdecl):
        """The one scalar/string/container ctype every valued `return` in
        `body` agrees on; `'void'` when there is no valued return; None (refuse)
        when the returns disagree, mix bare and valued, or are not a supported
        ctype."""
        ret_ct = None
        saw_valued = False
        saw_bare = False
        for r in gimple_exprtypes._walk_own_body(body):
            if not isinstance(r, gimple_ctypes.ReturnStmt):
                continue
            if r.value is None:
                saw_bare = True
                continue
            saw_valued = True
            t = gimple_exprtypes._infer_simple_expr_ctype(
                r.value, hdecl, self_fields, gen._async_api, None,
                _known_structs, None, gen.func_return_types, _trusted,
                self_struct_ctype=_self_ctype)
            if gimple_ctypes.TypeLattice.is_c_int(t):
                t = 'int64_t'
            if not _supported_helper_ctype(t):
                return None
            if ret_ct is None:
                ret_ct = t
            elif ret_ct != t:
                return None
        if saw_valued and saw_bare:
            return None
        return ret_ct or 'void'

    def _emit_helper_body(body, hdecl, kw_renames):
        """Lower `body` through the ordinary coroutine-body emitter in 'helper'
        mode (plain `return`, no `co_return`) against the declared-type map
        `hdecl`. Returns `(hoisted declarations, body lines)`, or None when the
        body falls outside the emitter's supported shapes."""
        sv_declared = gen._cpp_declared
        sv_kind = gen._cpp_emit_kind
        sv_fsd = gen._cpp_func_scope_decls
        sv_self_struct = gen._cpp_gen_self_struct
        sv_self_fields = gen._cpp_gen_self_fields
        sv_list_elem = gen._cpp_list_local_elem_types
        sv_list_nested = getattr(gen, '_cpp_list_local_nested_elem_types', None)
        sv_mod_globals = getattr(gen, '_cpp_module_global_ctypes', None)
        sv_kw = dict(gen._cpp_kw_param_renames or {})
        gen._cpp_declared = hdecl
        gen._cpp_auto_locals = set()
        gen._cpp_emit_kind = 'helper'
        gen._cpp_func_scope_decls = []
        gen._cpp_gen_self_struct = struct_name
        gen._cpp_gen_self_fields = self_fields
        gen._cpp_list_local_elem_types = {}
        gen._cpp_list_local_nested_elem_types = {}
        # Rebuilt against this body's own `hdecl`, for the same reason the
        # helper swaps `declared`: a parameter can shadow a module marker, and
        # that local must not be resolved through a globals mirror.
        gen._cpp_module_global_ctypes = gcc_._cpp_module_global_ctypes(gen)
        gen._cpp_kw_param_renames = dict(kw_renames)
        try:
            lines = []
            for st in body:
                lines.extend(render_lines(gen._cpp_stmt(st, hdecl, '    ')))
            hoist = list(gen._cpp_func_scope_decls)
        except gimple_exprtypes._UnsupportedGeneratorShape:
            # Covers _UnsupportedAsyncShape too (subclass).
            return None
        finally:
            gen._cpp_declared = sv_declared
            gen._cpp_emit_kind = sv_kind
            gen._cpp_func_scope_decls = sv_fsd
            gen._cpp_gen_self_struct = sv_self_struct
            gen._cpp_gen_self_fields = sv_self_fields
            gen._cpp_list_local_elem_types = sv_list_elem
            gen._cpp_list_local_nested_elem_types = sv_list_nested
            gen._cpp_module_global_ctypes = sv_mod_globals
            gen._cpp_kw_param_renames = sv_kw
        return hoist, lines

    def _try_compile_closure_factory(F: gimple_ctypes.FunctionDef,
                                     C: gimple_ctypes.FunctionDef,
                                     pre: list) -> bool:
        """Compile closure factory `F` (`pre`; `return C`, see
        `_closure_factory_parts`) into a `static` C++ function that returns
        the closure value of `C`, boxed as an int64 `MojoBoundMethod`.

        The closure is a `mutable` C++ lambda with `[=]` capture (held on the
        heap as a `std::function` over int64 boxes, `_CPP_CALLABLE_CTYPE[_1ARG]`)
        and is reached through a per-factory trampoline, so it is callable by
        `mojo_fnptr_call_N` like any other function value. `[=]` copies every factory local `C`
        reads at the moment `return` runs, which is exact: `return C` is the
        factory's last statement, so no later assignment can change what `C`
        would read. A closure that assigns through `nonlocal` would need a
        shared cell rather than a copy, so it is refused. Like the plain
        helper path, any shape outside the supported set refuses (returns
        False) and the caller's honest unresolved-callee refusal stands."""
        if C.is_generator or C.is_async or F.is_generator or F.is_async:
            return False
        if any(pn.startswith('*') for pn, _ in (F.params or []) + (C.params or [])):
            return False
        params_F = _infer_helper_param_ctypes(F)
        if params_F is None or _helper_kw_renames(params_F):
            return False
        params_C = _infer_helper_param_ctypes(C)
        if params_C is None:
            return False
        # The callable-value model admits parameters/returns that are
        # pointer-shaped (str/list/dict/struct pointers) in addition to int64.
        if len(params_C) > 4:
            return False
        if any(gimple_ctypes.TypeLattice.is_void(ct) or ct is None for _, ct in params_C):
            return False
        # For now, allow int64_t and pointer types
        for _, ct in params_C:
            ct_n = 'int64_t' if gimple_ctypes.TypeLattice.is_c_int(ct) else ct
            if not gimple_ctypes.TypeLattice.is_word(ct_n) and not (isinstance(ct_n, str) and gimple_ctypes.TypeLattice.ends_with_star(ct_n)):
                return False
        if any(isinstance(x, gimple_ctypes.NonlocalStmt)
               for x in gimple_exprtypes._walk_own_body(C.body)):
            return False
        used_C = gimple_exprtypes._used_idents_deep(C.body)
        # A sibling `def` is a call, not a capture, and the factory's own
        # locals are not siblings: calling one from `C` is out of scope.
        if used_C & sibling_names:
            return False
        c_pnames = {pn for pn, _ in params_C}
        captures = (used_C - c_pnames - _helper_bound_names(C.body)
                    - module_names - _HELPER_FREE_BUILTINS - {C.name})
        f_locals = {pn for pn, _ in params_F} | _helper_bound_names(pre)
        if captures - f_locals:
            return False
        # The factory's own statements land first, in its frame; `C` then
        # sees them as declared locals.
        hF = {pn: ct for pn, ct in params_F}
        f_emit = _emit_helper_body(pre, hF, {})
        if f_emit is None:
            return False
        hC = dict(hF)
        hC.update({pn: (ct if not gimple_ctypes.TypeLattice.is_c_int(ct) else 'int64_t') for pn, ct in params_C})
        c_ret = _helper_return_ctype(C.body, hC)
        if c_ret is None:
            return False
        c_ret_n = 'int64_t' if gimple_ctypes.TypeLattice.is_c_int(c_ret) else c_ret
        # Allow int64_t and pointer types as returns
        if not gimple_ctypes.TypeLattice.is_void(c_ret_n) and not gimple_ctypes.TypeLattice.is_word(c_ret_n) and not (isinstance(c_ret_n, str) and gimple_ctypes.TypeLattice.ends_with_star(c_ret_n)):
            return False
        c_kw = _helper_kw_renames(params_C)
        c_emit = _emit_helper_body(C.body, hC, c_kw)
        if c_emit is None:
            return False
        # Build typed callable
        try:
            c_param_list = [(ct if not gimple_ctypes.TypeLattice.is_c_int(ct) else 'int64_t') for _, ct in params_C]
            callable_ct = gimple_ctypes.callable_ctype(c_param_list, c_ret_n if not gimple_ctypes.TypeLattice.is_void(c_ret_n) else 'int64_t')
        except Exception:
            callable_ct = (_CPP_CALLABLE_CTYPE_1ARG if params_C
                           else _CPP_CALLABLE_CTYPE)
        csym = f"{base}_h_{gimple_ctypes._safe_name(F.name)}"
        tramp = f"{csym}_tramp"
        sig_F = ', '.join(
            f"{gimple_exprtypes._c_to_cpp_scalar_type(ct)} {pn}"
            for pn, ct in params_F) or 'void'
        # Pass through as-is for pointers, int64_t for ints
        sig_C_list = []
        for pn, ct in params_C:
            pct = ct if not gimple_ctypes.TypeLattice.is_c_int(ct) else 'int64_t'
            pct_cpp = gimple_exprtypes._c_to_cpp_scalar_type(pct)
            sig_C_list.append(f"{pct_cpp} {c_kw.get(pn, pn)}")
        sig_C = ', '.join(sig_C_list)
        tramp_args = ''.join(f", int64_t _a{k}" for k in range(len(params_C)))
        # The trampoline keeps the runtime's int64-word ABI at its boundary
        # (that is what `mojo_bound_method_new`'s dispatch passes and takes),
        # but the closure it invokes is typed: a pointer-shaped argument
        # arrives as its address word and must be cast back to the
        # parameter's pointer type, and a pointer result must be boxed
        # back to the word. Passing the raw `_a{k}` int64_t straight to a
        # `Stats *` parameter (or returning a `MojoList *` as int64_t) is
        # ill-formed C++ -- measured on summarize_stats.py's
        # `calc(stats: Stats) -> Rows` histogram closure.
        _tramp_call_args = []
        for _k, (_pn, _ct) in enumerate(params_C):
            _pct = _ct if not gimple_ctypes.TypeLattice.is_c_int(_ct) else 'int64_t'
            if gimple_ctypes.TypeLattice.ends_with_star(_pct):
                _pct_cpp = gimple_exprtypes._c_to_cpp_scalar_type(_pct)
                _tramp_call_args.append(f"({_pct_cpp})(intptr_t)_a{_k}")
            else:
                _tramp_call_args.append(f"_a{_k}")
        call_args = ', '.join(_tramp_call_args)
        _tramp_call = f"(*({callable_ct} *)env)({call_args})"
        if gimple_ctypes.TypeLattice.is_void(c_ret_n):
            _tramp_body = f"{_tramp_call}; return 0;"
        elif gimple_ctypes.TypeLattice.ends_with_star(c_ret_n):
            _tramp_body = f"return (int64_t)(intptr_t)({_tramp_call});"
        else:
            _tramp_body = f"return {_tramp_call};"
        fwd.append(f"static int64_t {csym} ({sig_F});")
        fwd.append(f"static int64_t {tramp} (void *env{tramp_args}) {{ "
                   f"{_tramp_body} }}")
        block = [f"static int64_t {csym} ({sig_F}) {{"]
        block += [f"    {x}" for x in f_emit[0] + f_emit[1]]
        cpp_ret_c = gimple_exprtypes._c_to_cpp_scalar_type(c_ret_n) if not gimple_ctypes.TypeLattice.is_void(c_ret_n) else 'int64_t'
        block.append(f"    {callable_ct} *_clo = new {callable_ct}([=]({sig_C}) mutable -> {cpp_ret_c} {{")
        block += [f"        {x}" for x in c_emit[0] + c_emit[1]]
        if not gimple_ctypes.TypeLattice.is_void(cpp_ret_c):
            dflt = 'nullptr' if gimple_ctypes.TypeLattice.ends_with_star(cpp_ret_c) else '0'
            block.append(f"        return ({cpp_ret_c}){dflt};  /* fallthrough guard */")
        else:
            pass  # void case shouldn't happen if we require returns, but handle
        block.append("    });")
        block.append(f"    return (int64_t)(intptr_t)mojo_bound_method_new((void *){tramp}, (void *)_clo);")
        block.append("}")
        defs.extend(block)
        gen._cpp_nested_helper_syms[F.name] = csym
        gen._cpp_nested_helper_defaults[F.name] = _helper_param_defaults(F, params_F)
        gen._cpp_closure_factory_names.add(F.name)
        reg_rettypes[F.name] = 'int64_t'
        return True

    def _try_compile(d: gimple_ctypes.FunctionDef) -> bool:
        if d.name in gen._cpp_nested_helper_syms:
            return True
        if d.is_generator or d.is_async:
            return False
        _factory = _closure_factory_parts(d)
        if _factory is not None:
            return _try_compile_closure_factory(d, *_factory)
        # No further nested def (would be a closure / needs capture).
        # (`_walk_own_body` stops at a FunctionDef and never yields one, so
        # this must scan the full walk.)
        if any(isinstance(x, gimple_ctypes.FunctionDef)
               for x in gimple_exprtypes._walk_ast(d.body)):
            return False
        for pn, _pt in (d.params or []):
            if pn.startswith('*'):
                return False
        params = _infer_helper_param_ctypes(d)
        if params is None:
            return False
        pnames = {pn for pn, _ in params}
        bound = _helper_bound_names(d.body)
        used = gimple_exprtypes._used_idents_deep(d.body)
        captures = used - pnames - bound - sibling_names - module_names - _HELPER_FREE_BUILTINS
        # A capture is admitted only as a READ-ONLY enclosing local (or
        # parameter) of scalar/string/container ctype: it is threaded in as a
        # trailing parameter, and every call site in the enclosing body passes
        # its current value (see `cpp_core._cpp_nested_helper_call_args`). A
        # helper that writes or rebinds the name is not a capture at all (it
        # binds it, so it is in `bound`), and `nonlocal`/`global` is refused.
        cap_params: list = []
        if captures:
            if any(isinstance(x, (gimple_ctypes.NonlocalStmt, gimple_ctypes.GlobalStmt))
                   for x in gimple_exprtypes._walk_ast(d.body)):
                return False
            # The enclosing scope's typed locals (the same resolver the
            # closure path uses, so the type matches what the ordinary
            # compile declares). A capture must be read-only: a parameter
            # has no binding site in `fn`'s own body, a local exactly its one
            # `var` declaration, so any reassignment disqualifies it.
            _enc_scope = _enclosing_scope_with_locals(gen, fn)
            _param_names = {pn for pn, _ in (fn.params or [])}
            for cname in sorted(captures):
                cct = _enc_scope.get(cname)
                if cct not in _HELPER_SCALAR_CTYPES:
                    return False
                _binds = _binding_site_count(fn.body, cname)
                if _binds != (0 if cname in _param_names else 1):
                    return False
                cap_params.append((cname, cct))
        # Every sibling this helper calls must itself be compilable first. A
        # capturing sibling is refused: its captured values exist only in the
        # enclosing body's frame, which this helper's own body does not have.
        inner_called = {x.func.name for x in gimple_exprtypes._walk_own_body(d.body)
                        if isinstance(x, gimple_ctypes.CallExpr)
                        and isinstance(x.func, gimple_ctypes.IdentExpr)}
        for sib in inner_called & sibling_names:
            if sib == d.name:
                return False  # self-recursive nested def: out of scope
            if sib not in gen._cpp_nested_helper_syms and not _try_compile(def_by_name[sib]):
                return False
            if gen._cpp_nested_helper_captures.get(sib):
                return False
        # Return ctype: unify every valued return; bare-only -> void.
        hdeclared = {pn: ct for pn, ct in params + cap_params}
        for hn, hrt in reg_rettypes.items():
            hdeclared.setdefault(hn, hrt)
        ret_ct = _helper_return_ctype(d.body, hdeclared)
        if ret_ct is None:
            return False
        # A parameter whose name collides with a C/C++ keyword is renamed in
        # BOTH the signature and every body read.
        kw_renames = _helper_kw_renames(params + cap_params)
        emitted = _emit_helper_body(d.body, hdeclared, kw_renames)
        if emitted is None:
            return False
        hoist, hbody = emitted
        csym = f"{base}_h_{gimple_ctypes._safe_name(d.name)}"
        cpp_ret = ('void' if gimple_ctypes.TypeLattice.is_void(ret_ct)
                   else gimple_exprtypes._c_to_cpp_scalar_type(ret_ct))
        sig = ', '.join(
            f"{gimple_exprtypes._c_to_cpp_scalar_type(ct)} {kw_renames.get(pn, pn)}"
            for pn, ct in params + cap_params) or 'void'
        fwd.append(f"static {cpp_ret} {csym} ({sig});")
        block = [f"static {cpp_ret} {csym} ({sig}) {{"]
        block += [f"    {x}" for x in hoist]
        block += hbody
        if not gimple_ctypes.TypeLattice.is_void(cpp_ret):
            _dflt = 'nullptr' if gimple_ctypes.TypeLattice.ends_with_star(cpp_ret) else '0'
            block.append(f"    return ({cpp_ret}){_dflt};  /* fallthrough guard */")
        block.append("}")
        defs.extend(block)
        gen._cpp_nested_helper_syms[d.name] = csym
        gen._cpp_nested_helper_defaults[d.name] = _helper_param_defaults(d, params)
        gen._cpp_nested_helper_captures[d.name] = [cn for cn, _ in cap_params]
        _pt_map = getattr(gen, '_cpp_nested_helper_param_types', None)
        if _pt_map is None:
            gen._cpp_nested_helper_param_types = {}
            _pt_map = gen._cpp_nested_helper_param_types
        _pt_map[d.name] = [ct for _, ct in params]
        reg_rettypes[d.name] = ret_ct if not gimple_ctypes.TypeLattice.is_void(ret_ct) else 'int64_t'
        return True

    for d in targets:
        _try_compile(d)

    for hn, hrt in reg_rettypes.items():
        declared.setdefault(hn, hrt)

    if not defs:
        return []
    return fwd + [''] + defs + ['']


def _compute_nested_closure_captures(gen, inner: gimple_ctypes.FunctionDef, outer_scope: dict) -> list:
    """[(name, ctype)] for free variables `inner` (a nested async
    closure — device_context.mojo's `async def wrapper(...) capturing
    -> None:` shape) references that resolve to a name in the enclosing
    method's own scope (self/params/threaded comptime params — see
    gen_module's nested-async-closure discovery pass, the only caller).
    Mirrors gen_module's own `_scan_for_closures` inner free-variable
    computation (used - declared - globals) for the ordinary (non-
    async) closure-lifting path, but deliberately NOT shared code with
    it — that closure is deeply embedded inside gen_module's own local
    scope and not easily factored out without broader risk to the
    already-working ordinary path; kept as its own small, self-
    contained duplicate instead, matching this project's already-
    accepted generator/async promise-type duplication precedent (see
    _gen_cpp_async_unit's own docstring for why that trade was made
    deliberately, not by oversight)."""
    used = gimple_exprtypes._used_idents_deep(inner.body)
    # Plain unpack loop, NOT `{pn.lstrip('*') for pn, _ in ...}` — a
    # comprehension's target unpack over a `list[tuple[str, str]]` boxes
    # both slots to int64_t self-hosted. See
    # identifier-field-key identity.
    inner_params = set()
    for _pn, _pt in (inner.params or []):
        inner_params.add(_pn.lstrip('*'))
    declared_vars = gimple_codegen._declared_vars_body(inner.body)
    free = used - inner_params - declared_vars
    # An enclosing function/method's `*args`/`**kwds` parameters are keyed
    # in `outer_scope` WITH their asterisks (`*args`, `**kwds`), while a
    # nested closure that reads them spells the bare name (`args`, `kwds`).
    # Without this normalization the lookup below silently DROPS them, so a
    # nested `async def _exit_wrapper(...): await callback(*args, **kwds)`
    # (contextlib's AsyncExitStack._create_async_cb_wrapper) compiled to
    # `mojo_dyn_call` over an UNDECLARED `args`, a hard g++ error. Keep the
    # original asterisked entries too, so a capture name that genuinely is
    # `*args` still resolves.
    _lookup = {}
    for _lk, _lv in outer_scope.items():
        _lookup[_lk] = _lv
        # A `*args` / `**kwds` enclosing parameter's packed container type
        # is the capture's real type, not whatever scalar `_resolve_type`
        # answered for its (absent) annotation: the nested unit reads
        # `args` as a `MojoList *` (dyn-call spreads) and `kwds` as a
        # `MojoDict *`, and every consumer of the capture list (the
        # `_start` signature, the value-closure env, the C-side
        # `_make_closure` prototype) must agree with the enclosing
        # function's own packed parameter types.
        if _lk.startswith('**'):
            _lookup[_lk.lstrip('*')] = 'MojoDict *'
        elif _lk.startswith('*'):
            _lookup[_lk.lstrip('*')] = 'MojoList *'
        else:
            _lookup[_lk.lstrip('*')] = _lv
    return [(v, _lookup[v]) for v in sorted(free) if v in _lookup]


def _enclosing_scope_with_locals(gen, outer_fn: gimple_ctypes.FunctionDef) -> dict:
    """Widens `_compute_nested_closure_captures`'s `outer_scope` argument
    beyond just `outer_fn`'s own PARAMETERS (all every existing caller
    supplied before this method existed) to ALSO include `outer_fn`'s
    own top-level LOCAL variables (`var lock = ...`, `var counter =
    ...`) declared directly in its body -- real Mojo's own mutable-
    capture idiom (test_locks.mojo's `async def inc() {mut}: ...`
    closing over `lock`/`rawCounter`/`counter`, all locals of the
    enclosing `test_basic_lock`, not parameters) needs exactly this:
    without it, `_compute_nested_closure_captures`'s final `if v in
    outer_scope` filter silently DROPS every captured local (they were
    simply never in the dict at all), which is what made a captured
    local look like a plain undeclared name to the body emitter (the
    "augmented assignment to an undeclared/non-simple target" refusal)
    rather than being recognized as a capture in the first place.

    Deliberately SHALLOW (only `outer_fn.body`'s own top-level
    statements, via a single sequential pass -- does not descend into
    `if`/`for`/`with`/`try` blocks, mirroring `_declared_vars_body`'s
    own scope, and does NOT walk into nested function bodies, which
    are a separate scope entirely): real Mojo requires a local be
    declared (`var x = ...`) before any closure defined later in the
    same body can reference it, so a single top-to-bottom scan in
    source order, seeded with `outer_fn`'s own scalar parameters,
    correctly sees every local declared before the nested closure's
    own `async def` statement. A local declared AFTER the closure (or
    only inside a conditional/loop) is not resolvable this way and is
    simply left out of the returned scope -- exactly like an
    unresolvable parameter type already is -- so `_compute_nested_
    closure_captures` correctly treats it as "not capturable" rather
    than guessing.

    A captured local's ctype must match whatever `outer_fn`'s own
    ORDINARY (non-async) body compile will actually declare it as in
    real C -- getting this wrong doesn't just mis-infer a type, it
    makes a mutable capture's pointer parameter (`{ctype} *`) disagree
    with the real variable's own address (`&counter`), a hard `gcc`
    "incompatible pointer type" error (confirmed via a real hand-
    written repro). Two sources, tried in order, mirroring exactly how
    `_gen_stmt_VarDecl` itself decides a variable's declared type:
      1. `self._inferred_var_types[outer_fn.name]` -- populated by
         `_infer_local_var_types` in an earlier gen_module pass (always
         runs before this one). This is `_gen_stmt_VarDecl`'s own
         `self.var_types.get(name, ctype)` pre-seed: the WIDENED type
         a variable settles on when it's REASSIGNED (a plain `x = ...`,
         not `var x = ...`) one or more times with a value of a
         different type than its initial `var` declaration. Only
         covers names with at least one such reassignment (`_infer_
         local_var_types` scans `AssignStmt` only, never `VarDecl`).
      2. For a name with NO entry there (test_locks.mojo's/this
         method's own target shape: `var counter = 0`, declared once,
         never reassigned by a plain `counter = ...` anywhere) --
         `_gen_stmt_VarDecl` falls through to `vtype` from `self.
         lower_expr(node.value)`, i.e. the INITIALIZER's own real
         lowered type. `_quick_type`/`_infer_simple_expr_ctype` (this
         file's two other "guess a scalar type" helpers) both guess
         `int64_t` for a bare integer literal -- but `_lower_IntLiteral`
         (the REAL lowering `_gen_stmt_VarDecl` actually calls) returns
         plain C `int` instead (confirmed the hard way: an earlier
         draft of this method used `_infer_simple_expr_ctype` here,
         disagreeing with the real declared type). `_local_literal_
         ctype` (right below) mirrors `_lower_IntLiteral`/`_lower_
         FloatLiteral`/`_lower_BoolLiteral`'s exact literal-only rules
         instead of guessing via either of those broader estimators --
         deliberately narrow (bare literal initializers only): a local
         initialized from anything else (a call, another variable, an
         arithmetic expression, ...) is simply left OUT of the
         returned scope rather than risking a second independent guess
         disagreeing with the real one again."""
    scope: dict = {}
    for pname, ptype in (outer_fn.params or []):
        # A `*args` / `**kwds` parameter keeps its asterisked key and its
        # PACKED container type here, exactly as the module_gen closure
        # passes key it: stripping the asterisks first (as this loop did)
        # made `_param_ctype` answer the scalar box for the bare name, so
        # a nested def capturing `args`/`kwds` was threaded an `int64_t`
        # capture while the enclosing parameter (and every consumer of
        # the capture list) is a `MojoList *` / `MojoDict *`.
        # `_compute_nested_closure_captures` normalizes the asterisked
        # key to the bare name the nested body reads.
        if pname.startswith('**'):
            scope[pname] = 'MojoDict *'
            continue
        if pname.startswith('*'):
            scope[pname] = 'MojoList *'
            continue
        pname = pname.lstrip('*')
        # THE SAME resolver the enclosing function's own C signature uses
        # (_gen_cpp_generator_unit's own param loop calls it per param):
        # an annotated param resolves through _resolve_type, an
        # unannotated one through the usage inference and then the
        # whole-module call-site-kind scan. Using it here keeps the
        # capture's declared ctype and the enclosing param's real C ctype
        # in agreement by construction — a second, independent guess is
        # exactly how this method's earlier drafts disagreed with the real
        # declaration. `_param_ctype` is a module function
        # (mojo/middle/funcs_shared.py) exposed on the generator, so call
        # it as a method.
        ctype = gen._param_ctype(pname, ptype, outer_fn)
        if ctype in _GENERATOR_PARAM_CTYPES:
            scope[pname] = ctype
    widened = gen._inferred_var_types.get(outer_fn.name, {})
    for name, ctype in widened.items():
        if ctype in _GENERATOR_PARAM_CTYPES and name not in scope:
            scope[name] = ctype
    # Proven container/scalar kinds beat the widened word: a coro body's
    # parameters cross as int64_t words, so the widened table types a list
    # parameter `int64_t` and the nested frame dispatched its methods
    # dynamically (AttributeError at run time). The container contract
    # (`_param_container_types`, folded from the call-site scan for plain
    # outers and from `_mark_coro_param_elem_kinds` for coro bodies) and
    # the body's own marked str params carry the proof.
    for _pn2, _pct2 in (getattr(gen, '_param_container_types', None) or {}).get(
            outer_fn.name, {}).items():
        _pct2s = gimple_ctypes._as_str(_pct2)
        if _pct2s in _GENERATOR_PARAM_CTYPES:
            scope[gimple_ctypes._as_str(_pn2)] = _pct2s
    for _cn2, _ct2 in (getattr(outer_fn, '_mojo_coro_param_container_kinds', None) or {}).items():
        _ct2s = gimple_ctypes._as_str(_ct2)
        if _ct2s in _GENERATOR_PARAM_CTYPES:
            scope[gimple_ctypes._as_str(_cn2)] = _ct2s
    for _sn2 in (getattr(outer_fn, '_mojo_coro_param_str_params', None) or ()):
        _sns = gimple_ctypes._as_str(_sn2)
        if not (gimple_ctypes.TypeLattice.is_set(scope.get(_sns)) or gimple_ctypes.TypeLattice.is_dict(scope.get(_sns)) or gimple_ctypes.TypeLattice.is_list(scope.get(_sns))):
            scope[_sns] = 'char *'
    for stmt in outer_fn.body:
        if (isinstance(stmt, gimple_ctypes.VarDecl) and isinstance(stmt.name, str)
                and ',' not in stmt.name and stmt.name not in scope
                and stmt.name not in widened and stmt.type_ann is None
                and stmt.value is not None):
            ctype = gimple_exprtypes._local_literal_ctype(stmt.value)
            if ctype is not None:
                scope[stmt.name] = ctype
    for stmt in outer_fn.body:
        if (isinstance(stmt, gimple_ctypes.AssignStmt)
                and isinstance(stmt.target, gimple_ctypes.IdentExpr)
                and isinstance(stmt.target.name, str)
                and ',' not in stmt.target.name
                and stmt.target.name not in scope
                and stmt.value is not None):
            name = stmt.target.name
            from mojo.middle import resolve_shared as _rs
            ctype = _rs._local_value_type(gen, stmt.value)
            # First-bound plain-assignment local: only when it is bound exactly
            # once (no rebind), so the snapshot taken at call time stays equal
            # to Python's read-at-each-resume. Reconsider even names that the
            # widened-type pass recorded, as long as the plain assignment's own
            # lowered type agrees (the widened pass may have recorded a type
            # that the body's declaration does not use).
            if (ctype in _GENERATOR_PARAM_CTYPES
                    and _binding_site_count(outer_fn.body, name) == 1):
                scope[name] = ctype
    return scope


def _mutated_free_names(gen, inner: gimple_ctypes.FunctionDef, candidate_names) -> frozenset:
    """Delegate to the shared middle-end implementation (one copy)."""
    from mojo.middle.closures import mutated_free_names
    return mutated_free_names(inner, candidate_names)


def _gen_cpp_async_unit(gen, fn: gimple_ctypes.FunctionDef, extra_captures: list | None = None,
                        base_name_override: str | None = None,
                        scope_prefix: str | None = None,
                        enclosing_scope: str | None = None,
                        mut_capture_names: frozenset = frozenset(),
                        struct_name: str | None = None) -> tuple[str, str, str, list]:
    """Step B of the compiled-path async/await codegen project (the
    async-function sibling of _gen_cpp_generator_unit, which Step B's
    planning deliberately decided should be a SEPARATE method/promise
    type rather than a parameter/extension of the generator one — see
    this project's plan doc: adding even ONE extra field to the
    generator's existing, already-fragile `_promise` shape corrupted a
    2+-parameter coroutine's frame on this project's GCC 15, confirmed
    via a minimal Mojo-independent repro (see the long comment on
    _gen_cpp_generator_unit's `unhandled_exception()`). A fresh,
    purpose-built promise type for async avoids ever touching that
    shape, at the one-time cost of some structural duplication between
    the two `_gen_cpp_*_unit` methods — an explicitly accepted,
    deliberate exception to this file's usual "consolidate, don't
    duplicate" convention (see CLAUDE.md), not an oversight.

    Returns (cpp_text, value_ctype, base, param_ctypes), mirroring
    _gen_cpp_generator_unit's return shape exactly (param_ctypes is
    always `[]` this step — see _async_quick_eligible's "no parameters
    yet" narrowing — but returned as a list anyway so gen_module's
    pre-pass loop and the extern-declaration emission further down can
    treat both dicts (_generator_api / _async_api) identically instead
    of needing a special case for "generators have params, async
    doesn't, yet").

    Calling convention (opaque handle + 4 extern "C" functions,
    deliberately shaped to match the generator convention's spirit
    without inventing a fifth, redundant driving mechanism):
      <base>_start()        -> MojoAsync*  (constructs, does NOT run any
                                 body code yet -- initial_suspend() is
                                 suspend_always, exactly like the
                                 generator promise, so calling the Mojo-
                                 level async function truly does not run
                                 its body immediately, matching real
                                 Python's "calling an async function
                                 returns a coroutine object" semantics
                                 and this project's own interpreter
                                 MojoCoroutine precedent -- see
                                 myinterpreter.py.)
      <base>_is_done(h)     -> _Bool  (poll: has this coroutine reached
                                 its final suspension point yet? Not
                                 actually consulted by THIS step's own
                                 call-site lowering, which drives
                                 unconditionally to completion in one
                                 shot since there are no suspension
                                 points to poll around yet -- provided
                                 now so a LATER step (real awaits, where
                                 a caller genuinely needs to check
                                 "did this complete or suspend again")
                                 doesn't need a wire-format change.)
      <base>_value(h)       -> value_ctype  (the completed co_return
                                 value; only valid to call once actually
                                 driven to completion.)
      <base>_destroy(h)     -> void  (coroutine_handle::destroy(),
                                 exactly like the generator convention.)
    Deliberately NO `<base>_resume` here (unlike the generator
    convention): this step's shape has no suspension points at all, so
    "resume" would be a redundant synonym for "run it once" -- the
    actual driving mechanism this step uses is Step A's OWN scheduler
    API directly (mojo_async_schedule_ready() +
    mojo_async_run_until_complete()), called straight from the .c call-
    site lowering (see _lower_call's `fname_raw in self._async_api`
    branch) -- reusing Step A's scheduler exactly as built, rather than
    wrapping it in a same-shaped-but-redundant `_resume`.
    """
    # Step H (create_task/Task/TaskGroup/RaisingTask project): scalar
    # parameter support, mirroring _gen_cpp_generator_unit's own
    # identical parameter-support step exactly (see that method's
    # docstring/comments for the full rationale) — a C++20 coroutine's
    # formal parameters are copied into the compiler-allocated
    # coroutine frame automatically, exactly like a generator's, so no
    # promise-side plumbing is needed here either. *args/**kwargs and
    # any non-scalar parameter type are still refused (same as
    # generators). Real Mojo's `create_task`/`RaisingTask` machinery
    # this project rewrites onto this unit (see ast_rewriter.py) always
    # wraps a plain `def`/`async def` with ordinary scalar params (Int/
    # Bool) — no struct/string parameters are needed for either target
    # test file, so this mirrors the generator project's own narrow
    # "small natural extension" scope rather than opening new
    # complexity.
    # Expose the current function for lowering helpers, mirroring
    # _gen_cpp_generator_unit's identical assignment: the athrow tag
    # recovery in cpp_core._cpp_athrow_exc_parts reads the protocol
    # companion parameter (`typ` beside `value` in an `__aexit__`
    # signature) off this node.
    gen._cpp_current_fn_node = fn
    param_ctypes: list[tuple[str, str]] = []
    for pn, pt in (fn.params or []):
        if pn.startswith('**'):
            param_ctypes.append((pn[2:], 'MojoDict *'))
            continue
        if pn.startswith('*'):
            param_ctypes.append((pn[1:], 'MojoList *'))
            continue
        ctype = gen._param_ctype(pn, pt, fn, self_struct=struct_name)
        # See the identical struct-pointer-acceptance note in
        # _gen_cpp_generator_unit — same allow-list, same reasoning,
        # same shared _cpp_expr body-side machinery.
        _is_struct_ptr = (gimple_ctypes.TypeLattice.ends_in_star(ctype)
                          and ctype[:-2] in gen.struct_field_types)
        if _is_struct_ptr:
            gen._cpp_param_struct_names.add(ctype[:-2])
        if not gimple_ctypes.TypeLattice.is_boxable(ctype) and not _is_struct_ptr:
            raise gimple_exprtypes._UnsupportedAsyncShape(
                f"{fn.name}: async function parameter '{pn}' has "
                f"unsupported type {ctype!r} (only int64_t/"
                "double/_Bool/char*/<known struct>* parameters are "
                "supported for compiled async functions)")
        param_ctypes.append((pn, ctype))
    # A NESTED async closure's captured free variable(s) (device_
    # context.mojo's `async def wrapper(...) capturing -> None:`,
    # closing over its enclosing method's `func`/`FuncType` bracket
    # parameter) are threaded through as ordinary trailing parameters,
    # exactly like the general (non-async) closure-capture path's
    # _method_threaded_comptime_params mechanism does for the SAME
    # captured value in the ordinary GIMPLE codegen — a C++20
    # coroutine's formal parameters are copied into the compiler-
    # allocated frame automatically, so this needs no extra promise-
    # side plumbing beyond appending them here; the call site (see the
    # nested-async-closure discovery pass in gen_module) supplies the
    # captured value(s) automatically, exactly as if they were ordinary
    # call arguments, since the Mojo source itself never spells them
    # out at the `wrapper()` call site.
    # `extra_captures` always stores each entry's PLAIN ctype (e.g.
    # "int64_t") -- a comptime bracket parameter (never reassignable)
    # always keeps that plain ctype in the compiled SIGNATURE too, but
    # an entry whose name is in `mut_capture_names` (see this method's
    # own docstring on that parameter) is widened to a POINTER ctype
    # HERE, in the one place that actually builds the C++ function
    # signature -- the caller (gen_module's discovery passes) never
    # bakes " *" into the stored dict itself, so every OTHER consumer
    # of that same captures list (the call-site argument-forwarding in
    # `_lower_call`'s create_task branch) can derive the same pointer
    # type from the identical plain-ctype + mut_capture_names pair,
    # rather than two places independently deciding this.
    for cap_name, cap_ctype in (extra_captures or []):
        # A struct-pointer CAPTURE (`self` of the enclosing method, above
        # all) needs its layout typedef visible in this TU exactly like a
        # struct-pointer ordinary parameter does (the params loop's
        # identical seeding): the capture lands in this unit's signature
        # AND in its closure-env struct, both of which spell the type by
        # name. Without the seed, an enclosing struct reached by NO other
        # route (Lib/contextlib.py's `AsyncContextDecorator`, whose own
        # instances are never constructed here — only subclass instances
        # are) left the preamble typedef BFS without it and g++ rejected
        # every use ("'AsyncDec' does not name a type").
        if (gimple_ctypes.TypeLattice.ends_in_star(cap_ctype)
                and cap_ctype[:-2] in gen.struct_field_types):
            gen._cpp_param_struct_names.add(cap_ctype[:-2])
        if cap_name in mut_capture_names:
            param_ctypes.append((cap_name, f"{cap_ctype} *"))
        else:
            param_ctypes.append((cap_name, cap_ctype))
    # Bare `fn.name` is only unique for a genuinely top-level compiled
    # async function. Two DISTINCT nested shapes need a qualified name
    # instead, mutually exclusive (a caller only ever supplies one):
    #   - A NESTED ASYNC CLOSURE (device_context.mojo's `wrapper` —
    #     struct-method-nested, see gen_module's dedicated discovery
    #     pass) is defined separately inside EACH of several methods
    #     (this exact file has FOUR distinct `wrapper` closures, one per
    #     enqueue_cpu_function/enqueue_cpu_range overload) — a bare-name
    #     `base` collided across all four (`_mojoasync_wrapper_start`
    #     redeclared with different signatures each time — a real,
    #     hand-verified "conflicting types" gcc error, the exact same
    #     class of bug _method_threaded_comptime_params' own struct/
    #     overload-blind keying hit earlier), so the caller supplies a
    #     fully-qualified override name instead (mirroring the ordinary
    #     closure-lifting convention's own `f"{outer}_{inner.name}"`
    #     mangling exactly).
    #   - A NESTED ASYNC FUNCTION (Step I's `@parameter async def
    #     wrapper(): ...` — nested inside an ordinary top-level
    #     function's body, see _compile_nested_async_functions) passes
    #     its own enclosing function's name as `scope_prefix`, mirroring
    #     _gen_cpp_generator_unit's identical `{struct_name}_
    #     {method_name}` qualification for generator METHODS -- needed
    #     for the identical reason: two DIFFERENT enclosing functions
    #     each defining their own same-named nested async def (e.g. two
    #     different tests each with their own local `wrapper()`) would
    #     otherwise collide on identical C++ symbol names.
    # A genuinely top-level async function (neither override supplied)
    # keeps its original, unqualified base exactly as before.
    if base_name_override:
        base = f"_mojoasync_{gimple_ctypes._safe_name(base_name_override)}"
    elif scope_prefix:
        base = f"_mojoasync_{gimple_ctypes._safe_name(scope_prefix)}_{gimple_ctypes._safe_name(fn.name)}"
    else:
        base = f"_mojoasync_{gimple_ctypes._safe_name(fn.name)}"
    # Params are already "declared" locals as far as the body emitter is
    # concerned -- exactly mirrors _gen_cpp_generator_unit's identical
    # `declared` seeding (see that method's docstring for why this
    # ordering, body-emission-before-value_ctype-is-computed, matters
    # for an unannotated return/local that reads a param).
    #
    # A MUTATED capture (`mut_capture_names` -- see `_mutated_free_
    # names`) is threaded through as a POINTER parameter (its entry in
    # `param_ctypes`/`extra_captures` is already e.g. "int64_t *", built
    # by the caller), but `declared` here must record its DEREFERENCED
    # (pointee) type instead -- `declared`/`known` feeds `_infer_
    # simple_expr_ctype` for ordinary scalar type-inference (e.g. `x =
    # counter + 1`), which must see `counter` as `int64_t`, not `int64_t
    # *`, or arithmetic involving it would infer a bogus pointer type.
    # The C++ SIGNATURE itself (built from `param_ctypes`, above,
    # unchanged) still correctly declares the real pointer parameter --
    # only this type-inference-facing dict differs.
    # Reset + seed self._cpp_kw_param_renames for THIS unit's params
    # before the body is lowered below (see _gen_cpp_generator_unit's
    # identical reset for the full rationale — must happen before
    # _cpp_stmt/_cpp_expr are ever called for this function's body,
    # not alongside cpp_sig's later construction).
    gen._cpp_kw_param_renames = {}
    for _pn, _ in param_ctypes:
        if _pn in gimple_ctypes._C_KEYWORDS or _pn in gimple_ctypes._CPP_KEYWORD_FIELDS or _pn in gimple_ctypes._C_PARAM_EXTRA_KEYWORDS:
            gen._cpp_kw_param_renames[_pn] = f"_kw_{_pn}"
    # Per-unit set of this unit's parameter names — the async unit's
    # twin of the generator unit's identical seed (see
    # _gen_cpp_generator_unit), with mutable captures included for the
    # same reason the generator unit's `extra_captures` union exists: a
    # function-valued bracket parameter threaded through as an ordinary
    # trailing `int64_t` capture (e.g. a nested `async def wrapper()
    # capturing: func()` calling the enclosing method's `func`) must be
    # recognised by `_cpp_dyn_call_expr` (which gates on
    # `_cpp_param_names`) for the call to lower through
    # `mojo_dyn_call` instead of falling through to the "unresolved
    # callee" refusal. `param_ctypes` already includes the widened
    # pointer entries for mut-captures, so the plain name set covers
    # them too.
    gen._cpp_param_names = set(gimple_ctypes._as_str(_p[0]) for _p in (param_ctypes or []))
    # Identifiers this body uses through a LIST-ONLY method (`append`/`extend`
    # with one argument, a zero-argument `pop()`) — the async unit's twin of the
    # generator unit's identical record (see `_gen_cpp_generator_unit`). A word
    # local or parameter used that way IS a list at run time, so the call
    # lowers as the real list method on the pointer behind the word. Without
    # this the same method in an async body fell to `_cpx_call_member`'s
    # opaque-scalar stub — a literal `0` — which then made a local bound from
    # it (`f = cbs.pop()`) a call through address 0.
    gen._cpp_list_word_names = gimple_exprtypes._list_method_names(fn)
    # Locals of THIS unit bound from a read whose kind is only known at run
    # time (see cpp_core._cpp_reads_unknown_kind_object). Reset per unit so a
    # previous unit's names can never decide this body's dynamic calls.
    gen._cpp_object_word_locals = set()
    declared: dict[str, str] = {}
    for _pn, _pct in param_ctypes:
        if _pn in mut_capture_names and gimple_ctypes.TypeLattice.ends_in_star(_pct):
            declared[_pn] = _pct[:-2]
        else:
            declared[_pn] = _pct
    # An async METHOD (gen_module's pass-2 loop supplies `struct_name`
    # for one) gets the same self-struct context a generator method
    # gets (see `_gen_cpp_generator_unit`): `self.<field>` reads then
    # resolve against the owning struct's registered field types
    # instead of falling through to the dynamic `mojo_getattr_any`
    # word read -- which cannot see a compiled struct's fields (its
    # per-unit dispatcher only answers dynamic attributes) and raised
    # AttributeError for a field a sync `__init__` had just stored.
    # The `self` PARAMETER keeps its existing word ctype (int64_t) in
    # the signature -- every caller already passes the receiver as a
    # word -- so `_cpx_member_expr` casts it back to the struct
    # pointer for the field read itself. Free functions keep None.
    gen._cpp_gen_self_struct = struct_name
    gen._cpp_gen_self_fields = (gen.struct_field_types.get(struct_name)
                                if struct_name else None)
    gen._cpp_gen_cls_receiver = method_receiver_kind(fn) == 'cls'
    gen._cpp_emit_kind = 'async'
    # See _cpp_expr's IdentExpr case / _cpp_stmt's AssignStmt/
    # AugAssignStmt cases: every read/write of a name in this set is
    # auto-dereferenced (`(*name)` / `*name = ...`) instead of a bare
    # `name` -- the ONE piece of state those methods need to tell a
    # mutated-by-reference capture apart from an ordinary scalar local/
    # parameter, mirroring `_cpp_gen_self_fields`'s identical side-
    # channel technique (this coroutine-body emitter has no `self`-
    # scoped AST annotation to consult instead).
    gen._cpp_mut_capture_names = mut_capture_names
    # `enclosing_scope` (when supplied -- only by gen_module's "Async
    # closures/functions NESTED INSIDE A TOP-LEVEL FUNCTION" pass, the
    # SAME enclosing top-level function name it uses to key
    # self._async_closure_api) is threaded through this side channel
    # (mirroring self._cpp_gen_self_fields' identical technique) so
    # `_cpp_expr`'s AwaitExpr composition case can resolve a SIBLING
    # bracket-parametrized nested async def (`await create_task(
    # test_asyncrt_add[1](a))`, test_asyncrt.mojo's own shape) without
    # relying on self.current_func_name, which this coroutine-body
    # emitter path never sets (unlike ordinary gen_func/gen_stmt
    # compiles) -- see that AwaitExpr case's own comment.
    gen._cpp_async_enclosing_scope = enclosing_scope
    # The name of the function whose body this unit emits (`fn` itself, not
    # its enclosing scope). `_cpx_await_expr` keys a nested `async def` that
    # this body awaits by `<this name>::<nested>` in `_nested_async_api`.
    gen._cpp_async_unit_name = fn.name
    gen._cpp_declared = declared
    # Names this unit declared with C++ `auto` (a self-recursive
    # generator's loop target): they have no ctype in `declared`, but a
    # READ of one must emit the identifier, not the unknown-name zero
    # fallback. See `_cpx_ident_expr` and the self-recursive arm beside
    # `_cp_gen_for_generator`'s `auto {target}` line.
    gen._cpp_auto_locals = set()
    func_decls: list[str] = []
    gen._cpp_func_scope_decls = []
    # The async unit's twin of the generator unit's own map, seeded before
    # body emission for the same reason (a local bound to a module constant
    # read gets that constant's real type) — see the generator unit's own
    # seeding site and `gcc_._cpp_module_global_ctypes`.
    gen._cpp_module_global_ctypes = gcc_._cpp_module_global_ctypes(gen)
    # Nested sync helper `def`s this coroutine calls, compiled exactly as the
    # generator unit compiles them (see `_cpp_compile_nested_sync_helpers`
    # and the generator unit's comment at its own call site): `static` C++
    # functions emitted ahead of `{impl}` and registered on
    # `gen._cpp_nested_helper_syms`. The same pass, the same ordering, so a
    # helper behaves identically whether its enclosing def is a generator or
    # a coroutine (contextlib's AsyncExitStack.__aexit__ calls such a helper).
    gen._cpp_nested_helper_syms = {}
    gen._cpp_nested_helper_defaults = {}
    gen._cpp_nested_helper_captures = {}
    gen._cpp_closure_factory_names = set()
    nested_helper_lines: list[str] = _cpp_compile_nested_sync_helpers(
        gen, fn, base, declared, gen._cpp_gen_self_fields, struct_name)
    gcc_._cpp_reset_unit_state(gen)
    try:
        body_lines: list[str] = []
        for s in fn.body:
            body_lines.extend(render_lines(gen._cpp_stmt(s, declared, '    ')))
        # The single scalar type every `return <expr>` in fn's own body
        # must agree on -- reuses _generator_yield_ctype's exact same
        # walk-and-unify logic (it only ever looks at ReturnStmt/
        # YieldExpr/YieldFromExpr nodes generically via ITS OWN
        # `_walk_ast`-based scan; see that function's body) even though
        # its name says "yield", not duplicated as a second
        # "_async_return_ctype" that would just re-implement the same
        # unify-across-every-site logic. `_generator_yield_ctype` scans
        # for a `return <value>` case too (Milestone B never populated
        # one — no compiled generator returns a value -- so its
        # ReturnStmt branch until this step was pure dead code; Step B
        # is genuinely the first thing to exercise it).
        # Step I: scope self._async_closure_api (keyed by (enclosing top-
        # level function name, callee name)) down to a plain name -> api
        # dict for JUST this unit's own enclosing function, mirroring
        # `async_api`'s bare-name-keyed shape -- see `enclosing_scope`'s
        # own docstring on why this coroutine-body compile can't just
        # use self.current_func_name for the lookup key.
        # Plain loop, not a dict-comprehension-with-tuple-key-unpacking
        # -- this project's OWN self-hosting compiler (`make check-
        # selfhost`) has no translation for that specific comprehension
        # shape (confirmed via a real self-host build failure: "expected
        # expression before '(' token"), mirroring the sibling "Plain
        # for-loops (not comprehensions)" note a few thousand lines down
        # in gen_module for the identical reason.
        _closure_api_scoped = None
        if enclosing_scope:
            _closure_api_scoped = {}
            for _cak, _cav in gen._async_closure_api.items():
                if _cak[0] == enclosing_scope:
                    _closure_api_scoped[_cak[1]] = _cav
        # Struct-pointer-return support (mirrors _gen_cpp_generator_
        # unit's identical widening — see that call site's own comment
        # and _infer_simple_expr_ctype's docstring): a free async
        # function has no `self_fields`; an async METHOD passes its
        # owning struct's fields (see the `struct_name` setup above),
        # so `return self.<field>` infers the field's real type the
        # same way a generator method's does. (`dict_val_types` still
        # has nothing to key from here.) `self_struct_ctype` mirrors
        # the generator unit's identical argument (cpp_async.py's
        # `_gen_cpp_generator_unit` passes `f"{struct_name} *"`) so a
        # bare `return self` — Lib/contextlib.py's `__aenter__` shape —
        # resolves to the receiver's struct pointer instead of None.
        # The EMISSION side casts the word-typed `self` parameter back
        # to that pointer at the `co_return` site (see
        # `_cps_return_stmt_no_finally`'s async arm): the signature
        # keeps `self` as the word every caller already passes.
        value_ctype = gimple_exprtypes._generator_yield_ctype(
            fn, declared, generator_api=None,
            self_fields=(gen.struct_field_types.get(struct_name)
                         if struct_name else None),
            async_api=gen._async_api, closure_api=_closure_api_scoped,
            known_structs=frozenset(gen.struct_field_types.keys()),
            method_return_types=gen.func_return_types,
            self_struct_ctype=(f"{struct_name} *" if struct_name else None),
            module_global_types=getattr(gen, '_cpp_module_global_ctypes', None),
            **_home_generator_context(gen))
        # Step I: an async function whose body NEVER reaches an
        # ordinary `return <expr>` at all (real Mojo's own idiom for an
        # always-raising helper, e.g. `async def failing_async() raises
        # -> Int: raise Error(...)` — see test_raising_asyncrt.mojo) has
        # no ReturnStmt for `_generator_yield_ctype`'s walk to unify a
        # type from at all, so it always came back None here even
        # though the function DOES have a real, resolvable scalar
        # declared return-type annotation (`-> Int`) — fall back to
        # that annotation, but ONLY when there is genuinely no
        # value-carrying return anywhere (if there IS one and it
        # resolved to None, that's a real "can't infer a scalar type"
        # refusal, not this case, so must not be papered over here).
        # Own-body only: a nested helper's `return <value>` is not this
        # unit's return (measured: a nested sync helper returning x+1 in
        # a void async fn wrongly blocked the void promotion below).
        if value_ctype is None and not any(
                isinstance(n, gimple_ctypes.ReturnStmt) and n.value is not None
                for n in gimple_exprtypes._walk_own_body(fn.body)):
            annotated = gen._resolve_type(fn.return_type) if fn.return_type else None
            if (gimple_ctypes.TypeLattice.is_word(annotated) or gimple_ctypes.TypeLattice.is_double(annotated) or gimple_ctypes.TypeLattice.is_bool(annotated)):
                value_ctype = annotated
        func_decls = list(gen._cpp_func_scope_decls)
    finally:
        gen._cpp_emit_kind = 'generator'
        gen._cpp_gen_self_struct = None
        gen._cpp_gen_self_fields = None
        gen._cpp_async_enclosing_scope = None
        gen._cpp_async_unit_name = None
        gen._cpp_declared = None
        gen._cpp_func_scope_decls = None
        gen._cpp_list_local_elem_types = {}
        gen._cpp_list_local_nested_elem_types = {}
        gen._cpp_module_global_ctypes = None
        gen._cpp_mut_capture_names = frozenset()
        gen._cpp_nested_helper_syms = {}
        gen._cpp_nested_helper_defaults = {}
        gen._cpp_nested_helper_captures = {}
        gen._cpp_closure_factory_names = set()
    if value_ctype is None:
        # A genuinely void-returning async function (declared `-> None`
        # or unannotated, with no value-carrying `return` anywhere) —
        # see bugs/CODEGEN_device_context_captured_function_parameter_
        # closures_broken.md's device_context.mojo follow-on: its
        # `async def wrapper(...) capturing -> None:` closures never
        # return a value at all (their entire body is a single call to
        # the captured function). Distinct from the "return present but
        # types disagree / unsupported" case above (still an honest
        # refusal): only promoted to 'void' when there is NO value-
        # carrying `return` anywhere in the body at all.
        _has_value_return = any(
            isinstance(n, gimple_ctypes.ReturnStmt) and n.value is not None
            for n in gimple_exprtypes._walk_own_body(fn.body))
        # Not `in (None, 'None')`: compiled, an absent annotation is the
        # word 0, which that tuple's None member does not match.
        _rt = fn.return_type
        if not _has_value_return and (not _rt or gimple_ctypes._as_str(_rt) == 'None'):
            value_ctype = 'void'
            # A C++20 function is only actually TREATED as a coroutine
            # if its body syntactically contains at least one
            # co_return/co_await/co_yield -- merely defining
            # return_void() on the promise is not enough. Mojo source
            # with no `return`/`await` anywhere at all (e.g. `pass`, or
            # a bare call statement — device_context.mojo's `wrapper()`
            # closures) would otherwise compile as an ordinary (non-
            # coroutine) function falling off the end without ever
            # returning its by-value `_Task` result -- real undefined
            # behavior, which this project's GCC/Clang helpfully
            # compiles to a hard trap instruction rather than silently
            # garbage (confirmed via a hand-written repro: EXC_BREAKPOINT
            # at the very first instruction of the "impl" function).
            # An explicit trailing `co_return;` guarantees the marker
            # exists syntactically, regardless of what's already in
            # body_lines.
            # Defensive re-materialize: after the full `_walk_ast` fix this
            # branch is reached for async units the previously-truncated walk
            # missed, and a latent artifact left `body_lines` NULL here
            # (`mojo_list_append_str(0, ...)` SIGSEGV). `not NULL` is true
            # self-hosted, `not <valid empty list>` is false, so this only
            # kicks in for the broken case and still emits the same
            # `co_return;`.
            if not body_lines:
                body_lines = []
            body_lines.append("    co_return;")
        else:
            raise gimple_exprtypes._UnsupportedAsyncShape(
                f"{fn.name}: every `return` must carry a value of one "
                "consistent supported type")
    # Boxed/non-scalar async return values (pointer-typed results such as
    # MojoList*/MojoDict*/MojoSet*/MojoBytes*, char *, struct pointers,
    # etc.) are stored in the coroutine promise's result slot and read back
    # unchanged by awaiters/consumers.
    if (not gimple_ctypes.TypeLattice.is_void(value_ctype) and gimple_ctypes.TypeLattice.ends_in_star(value_ctype)
            and not (gimple_ctypes.TypeLattice.is_bytes(value_ctype) or gimple_ctypes.TypeLattice.is_voidp(value_ctype) or gimple_ctypes.TypeLattice.is_list(value_ctype) or gimple_ctypes.TypeLattice.is_cstr(value_ctype) or gimple_ctypes.TypeLattice.is_dict(value_ctype) or gimple_ctypes.TypeLattice.is_set(value_ctype))
            and value_ctype[:-2] in gen.struct_field_types):
        gen._cpp_value_struct_names.add(value_ctype[:-2])

    promise, handle_t, task, impl = (
        f"{base}_promise", f"{base}_handle", f"{base}_Task", f"{base}_impl")
    final_awaiter, awaiter = f"{base}_FinalAwaiter", f"{base}_Awaiter"
    cpp_value_ctype = gimple_exprtypes._c_to_cpp_scalar_type(value_ctype)
    # The dyn-ops record's result-kind tag (see `mojo_dyn_async_ops_t`
    # in fire_async_runtime.h): the stack-switch await-through-value
    # helper reads it to refuse non-int results loudly instead of
    # reinterpreting their bits. 'i' is the only kind that word carries
    # faithfully end-to-end (void rides as 0, the known-fn behaviour).
    if gimple_ctypes.TypeLattice.is_void(value_ctype):
        _dyn_kind = 'v'
    elif (gimple_ctypes.TypeLattice.is_double(value_ctype)
            or gimple_ctypes.TypeLattice.is_c_float(value_ctype)
            or gimple_ctypes.TypeLattice.is_fp16(value_ctype)):
        _dyn_kind = 'd'
    elif gimple_ctypes.TypeLattice.ends_in_star(value_ctype):
        _dyn_kind = 'p'
    elif (gimple_ctypes.TypeLattice.is_bool(value_ctype) or gimple_ctypes.TypeLattice.is_cpp_bool(value_ctype)):
        _dyn_kind = 'b'
    else:
        _dyn_kind = 'i'
    # Dynamic-await value word (see the `{base}_dyn_ops` record emitted
    # beside `{base}_start` below): the erased awaiter returns ONE
    # int64_t word, so a pointer result travels as its bits (the same
    # `_mj_w` convention stored handles use), a floating result as its
    # bit pattern, void as 0, and any other scalar by numeric cast.
    if gimple_ctypes.TypeLattice.is_void(value_ctype):
        _dyn_value_lines = ["        return 0;"]
    elif (gimple_ctypes.TypeLattice.is_double(value_ctype)
            or gimple_ctypes.TypeLattice.is_c_float(value_ctype)
            or gimple_ctypes.TypeLattice.is_fp16(value_ctype)):
        _dyn_value_lines = [
            f"        {cpp_value_ctype} _v = h.promise().result;",
            "        int64_t _w = 0;",
            "        memcpy(&_w, &_v, sizeof(_v) < sizeof(_w) ? sizeof(_v) : sizeof(_w));",
            "        return _w;",
        ]
    elif gimple_ctypes.TypeLattice.ends_in_star(value_ctype):
        _dyn_value_lines = [
            "        return (int64_t)(intptr_t)(h.promise().result);"]
    else:
        _dyn_value_lines = [
            "        return (int64_t)(h.promise().result);"]
    # Step H: parameter signature text, shared verbatim between the
    # `impl` coroutine function and the extern "C" `_start` wrapper --
    # mirrors _gen_cpp_generator_unit's identical `cpp_sig`/`call_args`
    # exactly (see that method's comment for why no promise-side
    # plumbing is needed: C++20 coroutine frame allocation copies
    # parameters into the frame itself automatically).
    # Keyword-escaped parameter names were already registered into
    # self._cpp_kw_param_renames earlier, before the body was lowered
    # (see that attribute's own docstring for why it must happen
    # there and not here) — just consult it for this signature text.
    _sig_pn = lambda pn: gen._cpp_kw_param_renames.get(pn, pn)
    # Plain unpack loops, NOT genexprs with a tuple-unpack target joined
    # into a string — the established self-hosted trap.
    _sig_parts = []
    for _spn, _sct in param_ctypes:
        _sig_parts.append(f"{gimple_exprtypes._c_to_cpp_scalar_type(_sct)} {_sig_pn(_spn)}")
    cpp_sig = ', '.join(_sig_parts) or 'void'
    _call_arg_parts = []
    for _cpn, _cpt in param_ctypes:
        _call_arg_parts.append(_sig_pn(_cpn))
    call_args = ', '.join(_call_arg_parts)
    lines = [
        f"struct {promise};",
        f"using {handle_t} = std::coroutine_handle<{promise}>;",
        f"struct {task} {{",
        f"    using promise_type = {promise};",
        f"    {handle_t} h;",
        f"}};",
        # Step D (async-awaits-async composition): a dedicated
        # final-suspend awaiter type PER async function, instead of the
        # bare `std::suspend_always` Step B/C used -- needed because
        # final_suspend must now do one extra thing beyond "stay
        # suspended so <base>_value()/<base>_destroy() can still reach
        # the completed frame" (unchanged from Step B/C, still true
        # below): if ANOTHER coroutine is awaiting THIS one (recorded
        # in the promise's own `continuation` field, set by that
        # OTHER coroutine's own `{base}_Awaiter::await_suspend`, a few
        # lines down), resume it -- specifically by pushing it onto
        # Step A's ready queue (mojo_async_schedule_ready), NOT by
        # resuming it directly/via symmetric transfer here. Routing
        # through the ready queue (rather than a direct
        # `return promise.continuation;`, the more common textbook
        # "symmetric transfer" idiom) keeps every resume in this
        # project driven through ONE place (Step A's
        # mojo_async_run_until_complete loop), exactly matching how
        # Step C's own SleepAwaiter already hands control back to the
        # scheduler rather than ever resuming another coroutine
        # in-line -- one consistent "who drives whom" story across
        # every awaiter this codegen emits, not two different ones.
        # Declared here (forward-declared members only) and DEFINED
        # out-of-line below {promise} itself, since await_suspend's
        # body needs `h.promise().continuation`, and a member function
        # body defined INLINE here would need {promise} to already be
        # a complete type -- impossible, since {promise} itself names
        # this awaiter type in ITS OWN final_suspend() return type,
        # a couple of lines down (the same forward-declare-then-
        # define-out-of-line split proven safe by this project's own
        # GCC-15 promise-field repro -- see this method's docstring
        # and the commit introducing this comment for the hand-written,
        # Mojo-independent confirmation that adding a `continuation`
        # field to this (parameter-less, Step B/C/D's whole scope)
        # promise shape does NOT reproduce Milestone D's generator-
        # promise/2+-param frame-corruption bug: that bug was
        # specifically about a coroutine with real FORMAL PARAMETERS,
        # which no compiled async function has ever had, this step
        # included).
        f"struct {final_awaiter} {{",
        f"    bool await_ready() noexcept {{ return false; }}",
        f"    std::coroutine_handle<> await_suspend({handle_t} h) noexcept;",
        f"    void await_resume() noexcept {{}}",
        f"}};",
        f"struct {promise} {{",
        (f"    {cpp_value_ctype} result{{}};" if not gimple_ctypes.TypeLattice.is_void(value_ctype)
         else "    /* void: no stored return value */"),
        # Step E (exceptions): an exception that escapes this
        # coroutine's own body uncaught is NOT translated straight into
        # the shared mojo_exc_*/mojo_exc_pending globals the way the
        # generator promise's unhandled_exception() does (see
        # _gen_cpp_generator_unit) -- doing that here would be too EARLY
        # for async, because of composition (Step D): if some OTHER
        # coroutine is awaiting this one, the exception needs to
        # surface as a real C++ exception thrown into THAT caller's own
        # body (so its own try/except can catch it, exactly like real
        # Python's `await` propagating an exception), not silently
        # swallowed into global state before the caller even gets a
        # chance to see it. So it's staged here instead, on the promise
        # itself, and only the ONE place that's genuinely the "nobody
        # left awaiting" outermost edge -- the `asyncio.run(...)`
        # bridge in _lower_call, via the `{base}_translate_pending_exc`
        # extern "C" helper below -- ever copies it into the shared
        # globals, reusing the generator's exact translation
        # convention there and ONLY there. Adding these two fields to
        # this promise is safe against Milestone D's GCC-15 promise-
        # field/2+-parameter-coroutine-frame-corruption bug (see
        # {final_awaiter}'s own docstring above): that bug's trigger
        # was specifically a coroutine with real formal PARAMETERS,
        # which no compiled async function has ever had, `continuation`
        # (Step D) included -- verified via this project's own
        # from-scratch hand repro before Step D ever added a field
        # here, and unchanged by adding two more of the same
        # (parameter-less) kind.
        f"    _MojoCppExc exc{{}};",
        f"    bool exc_pending{{}};",
        f"    bool started{{}};",
        # Type-erased (not `{handle_t}`): the coroutine AWAITING this
        # one may be an entirely different async function with its own
        # distinct promise type (e.g. `outer`'s promise stores a
        # continuation of type `_mojoasync_outer_handle`-independent
        # `std::coroutine_handle<>` while awaiting `inner`'s promise,
        # which is `_mojoasync_inner_promise` -- there is no single
        # concrete handle type that could work here across every
        # possible caller). Default-constructed (`{{}}`) is the null/
        # empty handle -- `if (continuation)` below correctly reads as
        # "false" for a coroutine nobody is awaiting (the ordinary
        # `asyncio.run(...)`-driven top-level case, unchanged from
        # Step B/C), exactly like a null function pointer.
        f"    std::coroutine_handle<> continuation{{}};",
        f"    {task} get_return_object() {{ return {task}{{ {handle_t}::from_promise(*this) }}; }}",
        f"    std::suspend_always initial_suspend() noexcept {{ return {{}}; }}",
        # final_suspend() itself still ALWAYS suspends (the {final_
        # awaiter}'s own await_ready() is unconditionally false) --
        # exactly like Step B/C's plain `std::suspend_always`, and for
        # the same reason: `<base>_value()` needs to read `result`
        # back out of the (still-alive) promise AFTER the coroutine has
        # completed, so the frame must not auto-destroy itself the
        # instant co_return runs -- the caller (either the top-level
        # `asyncio.run(...)` bridge, unchanged, or -- Step D -- the
        # AWAITING coroutine's own `{base}_Awaiter::await_resume`, a
        # few lines down) destroys it explicitly, mirroring the
        # generator convention's `_destroy` exactly (not a new cleanup
        # convention). What's NEW in Step D is only what happens
        # DURING that final suspension (see {final_awaiter} above): if
        # some other coroutine is waiting on this one, it gets resumed
        # (via the ready queue) as a side effect of reaching here,
        # instead of nothing happening (Step B/C: nobody could ever be
        # waiting, since composition didn't exist yet).
        f"    {final_awaiter} final_suspend() noexcept {{ return {{}}; }}",
        # Step E: an exception that escapes this coroutine's own body
        # uncaught is caught here (the compiler-generated wrapper
        # around the whole coroutine body invokes this from within its
        # own catch-all), exactly like the generator promise's
        # unhandled_exception() -- but staged on THIS promise's own
        # exc/exc_pending fields instead of written straight to the
        # shared globals (see those fields' own docstring just above
        # for why: composition needs the exception to still be able to
        # surface as a real, catchable C++ exception in an awaiting
        # caller's own body, which writing to global state here, before
        # any caller gets a chance to see it, would foreclose).
        f"    void unhandled_exception() {{",
        f"        try {{ std::rethrow_exception(std::current_exception()); }}",
        f"        catch (_MojoCppExc &__e) {{ exc = __e; exc_pending = true; }}",
        f"        catch (...) {{",
        f"            /* Some other, non-Mojo C++ exception (e.g. a",
        f"               std::bad_alloc) escaped -- tag 0 (untyped) so",
        f"               it's still reported/catchable as SOME pending",
        f"               exception rather than silently discarded,",
        f"               mirroring the generator promise's own",
        f"               unhandled_exception() catch-all exactly. */",
        f"            exc = _MojoCppExc{{ (int64_t)0, nullptr, nullptr }};",
        f"            exc_pending = true;",
        f"        }}",
        f"    }}",
        (f"    void return_value({cpp_value_ctype} v) {{ result = v; }}"
         if not gimple_ctypes.TypeLattice.is_void(value_ctype) else "    void return_void() noexcept {}"),
        f"}};",
        f"inline std::coroutine_handle<> {final_awaiter}::await_suspend({handle_t} h) noexcept {{",
        f"    std::coroutine_handle<> cont = h.promise().continuation;",
        f"    if (cont) mojo_async_schedule_ready(cont.address());",
        f"    return std::noop_coroutine();",
        f"}}",
        # Nested sync helpers this body calls (see the helper pass above):
        # emitted `static` ahead of `{impl}`, as the generator unit does.
        *nested_helper_lines,
        f"static {task} {impl} ({cpp_sig}) {{",
        *(f"    {d}" for d in func_decls),
        *body_lines,
        # Step I: an always-raising function's body (e.g. `raise
        # Error(...)` with no `return` anywhere at all — see the
        # value_ctype fallback above) has NO co_return/co_await/
        # co_yield anywhere in body_lines, which would mean the C++
        # compiler never even recognizes `{impl}` as a coroutine at
        # all (a hard C++20 requirement: at least one of those three
        # keywords must appear textually in the function body for it
        # to BE a coroutine, wired to {promise}/get_return_object()).
        # Unconditionally appending a dummy `co_return 0;` here is safe
        # for EVERY async function this codegen compiles, not just the
        # always-raising case: every reachable normal-exit path already
        # ends in a real `co_return <expr>;` from an explicit `return`
        # (see _cpp_stmt's ReturnStmt case), so this line is simply
        # unreachable dead code there (valid, harmless C++ — no error,
        # unlike a genuinely missing return); the only case where it is
        # NOT dead is exactly the one this fixes.
        f"    co_return ({cpp_value_ctype})0;",
        f"}}",
        # Dynamic await of a STORED handle (`await c` / `await self.c`,
        # where the handle word was produced earlier by `{base}_start`
        # and the await site can no longer name this promise type):
        # `{base}_start` below registers this record of type-erased
        # operations on the new handle in the async runtime's registry
        # (runtime/fire_async_runtime.h's `mojo_dyn_async_ops_t`), and
        # the one generic `_mojoasync_DynAwaiter` in the module preamble
        # drives the stored handle through it -- setting THIS promise's
        # continuation exactly as `{awaiter}`::await_suspend does for a
        # direct composition call, reading the result as one word, and
        # rethrowing a staged exception into the awaiting body exactly
        # as `{awaiter}`::await_resume does. Defined here, between
        # `{impl}` and `{base}_start`, because `{base}_start` is the one
        # creation point every stored-handle path (an ordinary
        # value-consumed call, `create_task`, an `asyncio.run` bridge)
        # goes through; the direct `{impl}().h` composition paths never
        # store the handle as a word and keep using `{awaiter}`.
        f"static bool {base}_dyn_is_done (void *g) {{",
        f"    {handle_t} h = {handle_t}::from_address(g);",
        f"    return h.done();",
        f"}}",
        f"static int64_t {base}_dyn_value_word (void *g) {{",
        f"    {handle_t} h = {handle_t}::from_address(g);",
        *_dyn_value_lines,
        f"}}",
        f"static void {base}_dyn_destroy (void *g) {{",
        f"    {handle_t} h = {handle_t}::from_address(g);",
        f"    if (h) h.destroy();",
        f"}}",
        f"static void {base}_dyn_set_continuation (void *g, void *cont) {{",
        f"    {handle_t} h = {handle_t}::from_address(g);",
        f"    h.promise().continuation = std::coroutine_handle<>::from_address(cont);",
        f"}}",
        f"static bool {base}_dyn_take_exc (void *g, int64_t *tid, char **msg, void **obj) {{",
        f"    {handle_t} h = {handle_t}::from_address(g);",
        f"    if (!h.promise().exc_pending) return false;",
        f"    *tid = h.promise().exc.type_id;",
        f"    *msg = h.promise().exc.msg;",
        f"    *obj = h.promise().exc.obj;",
        f"    return true;",
        f"}}",
        f"static const mojo_dyn_async_ops_t {base}_dyn_ops = {{",
        f"    &{base}_dyn_is_done, &{base}_dyn_value_word, &{base}_dyn_destroy,",
        f"    &{base}_dyn_set_continuation, &{base}_dyn_take_exc, '{_dyn_kind}', 0 }};",
        f'extern "C" MojoAsync *{base}_start ({cpp_sig}) {{',
        f"    {task} __task = {impl} ({call_args});",
        f"    MojoAsync *__h = reinterpret_cast<MojoAsync *>(__task.h.address());",
        f"    mojo_dyn_async_register((void *)__h, &{base}_dyn_ops);",
        f"    return __h;",
        f"}}",
        # 'bool' (not '_Bool' -- see _c_to_cpp_scalar_type's docstring:
        # '_Bool' is valid C99 but not a valid C++ type spelling). The
        # .c-side extern declaration for this same function correctly
        # keeps '_Bool' (see gen_module's preamble emission) -- only the
        # spelling differs per language, same convention as every other
        # scalar crossing this boundary.
        f'extern "C" bool {base}_is_done (MojoAsync *g) {{',
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        f"    return h.done();",
        f"}}",
        f'extern "C" {cpp_value_ctype} {base}_value (MojoAsync *g) {{',
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        ("    (void)h;" if gimple_ctypes.TypeLattice.is_void(value_ctype) else "    return h.promise().result;"),
        f"}}",
        f'extern "C" void {base}_destroy (MojoAsync *g) {{',
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        f"    if (h) h.destroy();",
        f"}}",
        # Step E: the OUTERMOST-edge translation -- called ONLY from the
        # `asyncio.run(...)` bridge in _lower_call, right after
        # mojo_async_run_until_complete() drives this top-level
        # coroutine to completion (genuinely never-suspended ordinary
        # GIMPLE C code at that call site, exactly like the generator
        # convention's own `_resume()` boundary -- see
        # _gen_cpp_generator_unit's unhandled_exception()/fire_runtime.h's
        # long comment on _mojo_exc_pending), never from inside another
        # coroutine's own body (composition's rethrow-into-caller,
        # above, handles that case instead -- this function and that
        # one read the SAME staged exc/exc_pending state, just from two
        # different callers depending on whether anyone is actually
        # awaiting). If this top-level coroutine completed via an
        # uncaught exception, copies it into the shared mojo_exc_type/
        # msg/obj/mojo_exc_pending globals -- the EXACT SAME translation
        # convention the generator promise's own unhandled_exception()
        # used to write directly, reused here rather than reinvented --
        # so ordinary (non-async, non-generator) compiled code calling
        # `asyncio.run(...)` inside its own try/except (a real setjmp-
        # based frame, safe to longjmp into from here since this call
        # site was never itself suspended) observes it the normal way
        # once _lower_call's own mojo_exc_pending_get()/mojo_raise()
        # check (mirroring _emit_generator_pending_exc_check exactly)
        # runs right after this call returns.
        f'extern "C" void {base}_translate_pending_exc (MojoAsync *g) {{',
        f"    {handle_t} h = {handle_t}::from_address(reinterpret_cast<void *>(g));",
        f"    if (h.promise().exc_pending) {{",
        f"        mojo_exc_type_set(h.promise().exc.type_id);",
        f"        mojo_exc_msg_set(h.promise().exc.msg);",
        f"        mojo_exc_obj_set(h.promise().exc.obj);",
        f"        mojo_exc_pending_set(1);",
        f"    }}",
        f"}}",
        # Step D: the awaiter ANOTHER compiled async function's body
        # uses to `await {fn.name}()` -- see GimpleGen._cpp_expr's own
        # AwaitExpr case, which emits exactly
        # `co_await {awaiter}{{{impl} ().h}}` at each such call site.
        # Constructed directly from `{impl} ()` (the internal,
        # strongly-typed constructor function a few lines up), NOT
        # through the `extern "C"`/`MojoAsync *` boundary {base}_start
        # uses -- composition only ever happens between two coroutines
        # in the SAME .cpp translation unit (this whole module's
        # `_generator_cpp_units` are concatenated into one .cpp file --
        # see gen_module), so there is no ABI boundary to cross here,
        # and going through the untyped `void *`/from_address() round
        # trip {base}_start exists for would only add risk (a
        # same-address-different-promise-type reinterpret_cast bug)
        # for zero benefit. `await_suspend` registers the awaiting
        # coroutine as this callee's continuation and pushes the
        # callee onto Step A's ready queue (mirrors the
        # `asyncio.run(...)` bridge's own
        # `mojo_async_schedule_ready`+drive pattern, reused rather than
        # a second scheduling convention) -- the callee genuinely runs
        # as its own independently-scheduled turn of the SAME
        # scheduler loop the caller itself is being driven by, not a
        # direct/inline call, so a callee that itself awaits something
        # real (asyncio.sleep, or a further nested async call) composes
        # correctly: the caller stays suspended until the callee's own
        # {final_awaiter} reschedules it, exactly like every other
        # ready-queue-driven resume in this runtime. `await_resume`
        # reads the completed value back out of the callee's promise
        # and destroys its frame (the callee is never separately
        # `_destroy`-ed by anyone else -- this awaiter, not the
        # `asyncio.run(...)` bridge, owns that callee's whole
        # lifetime, since nothing outside this awaiter ever held a
        # reference to it).
        #
        # Step E: this is the one genuinely NEW piece of design this
        # step adds (not a copy of anything the generator project
        # already built) -- the per-awaiter rethrow. If the callee
        # completed via an uncaught exception rather than an ordinary
        # `co_return` (staged on the callee's OWN promise by its
        # unhandled_exception(), above), `await_resume` -- which runs
        # as part of the AWAITING coroutine's own resumption, right at
        # the point the `co_await` expression is being evaluated --
        # throws a FRESH `_MojoCppExc` built from that staged state,
        # INTO the awaiting coroutine's own body. This is exactly the
        # same "real C++ exception, confined to this translation unit"
        # representation _cpp_raise_stmt/_cpp_try_stmt already use, so
        # an enclosing `try`/`except` the awaiting function's own body
        # wraps around this `await` (translated by the SAME
        # _cpp_try_stmt every other try/except in this coroutine's body
        # already goes through -- no separate/special case needed
        # there) catches it exactly like real Python's `await`
        # propagating an exception through ordinary exception
        # machinery. If nobody awaits this callee at all (the top-level
        # `asyncio.run(...)` case), this awaiter is never constructed
        # for it, so the staged exc/exc_pending is picked up instead by
        # `{base}_translate_pending_exc` below -- the SAME staged state,
        # read from two different places depending on who's actually
        # waiting on it, not two different representations.
        f"struct {awaiter} {{",
        f"    {handle_t} callee_h;",
        f"    bool await_ready() noexcept {{ return false; }}",
        f"    void await_suspend(std::coroutine_handle<> caller_h) noexcept {{",
        f"        callee_h.promise().continuation = caller_h;",
        f"        mojo_async_schedule_ready(callee_h.address());",
        f"    }}",
        f"    {cpp_value_ctype} await_resume() {{",
        f"        if (callee_h.promise().exc_pending) {{",
        f"            _MojoCppExc __e = callee_h.promise().exc;",
        f"            callee_h.destroy();",
        f"            throw __e;",
        f"        }}",
        (f"        {cpp_value_ctype} v = callee_h.promise().result;"
         if not gimple_ctypes.TypeLattice.is_void(value_ctype) else "        callee_h.destroy();"),
        ("        callee_h.destroy();" if not gimple_ctypes.TypeLattice.is_void(value_ctype) else ""),
        ("        return v;" if not gimple_ctypes.TypeLattice.is_void(value_ctype) else "        return;"),
        f"    }}",
        f"}};",
    ]
    # A nested async def that captures enclosing values and is returned
    # AS A VALUE (`return _exit_wrapper` in the enclosing sync factory):
    # its bare `<base>_start` takes the captures as trailing arguments a
    # call through the value cannot supply, so the value form is a
    # heap-boxed closure instead -- an env struct holding the captures
    # plus a trampoline with the bound-method shape
    # `fn(env, own...)` that re-supplies them, wrapped by
    # `mojo_bound_method_new`. `{base}_make_closure(captures...)` is the
    # constructor the value-reference site calls with the capture names
    # read in the enclosing scope (see `_callable_value_symbol`); the
    # runtime's bound-method dispatch (`mojo_fnptr_call_N` /
    # `mojo_dyn_call`) already calls `fn(self, args...)`, so no runtime
    # change is needed. Mutating captures (threaded by pointer) keep
    # the bare `_start` value -- already refusing/misbehaving there
    # today and not widened here.
    #
    # A VARIADIC own signature (`async def inner(*args, **kwds)`) is
    # the exception that proves the rule above: generic dispatch feeds
    # a bound method USER arguments positionally, but `_start` wants
    # the PACKED pair, so `inner(20, 22)` through the word handed `20`
    # to the `MojoList *` slot (contextlib inner part8). The word is
    # therefore a `MojoVarargFn` instead: `_mojo_vararg_invoke` packs
    # the tail itself and calls the trampoline
    # `(env, fixed..., packed, k)` -- exactly the signature the
    # trampoline already builds from `param_ctypes`. Detection reads
    # the RAW `fn.params` names: `param_ctypes` strips the stars when
    # it is built (`pn[1:]` / `pn[2:]`), so the previous guard here,
    # which tested `param_ctypes` names for a leading `*`, could never
    # fire. `n_fixed`/`kind` spell exactly as the GIMPLE path's lifted
    # variadic lambda does (`emit_calls.py`): leading non-star
    # parameters, then kind 0 (`*` only) / 1 (both) / 2 (`**` only).
    # `_mojo_vararg_invoke` caps fixed parameters at 4, so a unit with
    # more keeps today's bound-method emission rather than widening
    # the runtime here.
    _own_n = len(param_ctypes) - len(extra_captures or [])
    _vararg_n_fixed, _vararg_kind = _variadic_param_shape(
        [_pn for _pn, _pt in (fn.params or [])])
    _own_variadic = _vararg_kind >= 0
    _wrap_vararg = _own_variadic and _vararg_n_fixed <= 4
    if extra_captures and not mut_capture_names and (not _own_variadic or _wrap_vararg):
        _env_t = f"{base}_closure_env"
        _cap_sig_parts = []
        _env_field_lines = []
        _cap_assign_lines = []
        for _capn, _capct in param_ctypes[_own_n:]:
            _cpp_ct = gimple_exprtypes._c_to_cpp_scalar_type(_capct)
            _cap_sig_parts.append(f"{_cpp_ct} {_sig_pn(_capn)}")
            _env_field_lines.append(f"    {_cpp_ct} {_sig_pn(_capn)};")
            _cap_assign_lines.append(f"    _e->{_sig_pn(_capn)} = {_sig_pn(_capn)};")
        _tramp_sig_parts = ["void *_env"]
        _tramp_arg_parts = []
        _tramp_conv_lines = []
        for _oi in range(_own_n):
            _opn2, _oct2 = param_ctypes[_oi]
            _tramp_sig_parts.append(f"int64_t _a{_oi}")
            if gimple_ctypes.TypeLattice.is_double(_oct2):
                _tramp_conv_lines.append(f"    double _d{_oi}; memcpy(&_d{_oi}, &_a{_oi}, sizeof(_d{_oi}));")
                _tramp_arg_parts.append(f"_d{_oi}")
            else:
                _tramp_arg_parts.append(
                    f"({gimple_exprtypes._c_to_cpp_scalar_type(_oct2)})(intptr_t)_a{_oi}")
        _tramp_call_parts = list(_tramp_arg_parts)
        for _capn2, _capct2 in param_ctypes[_own_n:]:
            _tramp_call_parts.append(f"_e->{_sig_pn(_capn2)}")
        lines.append(f"struct {_env_t} {{")
        lines.extend(_env_field_lines)
        lines.append("};")
        lines.append(f"static int64_t {base}_tramp ({', '.join(_tramp_sig_parts)}) {{")
        lines.append(f"    {_env_t} *_e = ({_env_t} *)_env;")
        lines.extend(_tramp_conv_lines)
        lines.append(f"    return (int64_t)(intptr_t){base}_start ({', '.join(_tramp_call_parts)});")
        lines.append("}")
        lines.append(f'extern "C" void *{base}_make_closure ({", ".join(_cap_sig_parts)}) {{')
        lines.append(f"    {_env_t} *_e = new {_env_t};")
        lines.extend(_cap_assign_lines)
        if _wrap_vararg:
            lines.append(f"    return mojo_vararg_fn_new ((void *){base}_tramp, (void *)_e, {_vararg_n_fixed}, {_vararg_kind}, 1);")
        else:
            lines.append(f"    return mojo_bound_method_new ((void *){base}_tramp, (void *)_e);")
        lines.append("}")
    return '\n'.join(render_lines(lines)), value_ctype, base, [ct for _, ct in param_ctypes]


def _resolve_and_start_task(gen, inner) -> tuple[str, dict] | None:
    """Resolves `inner` (a bare-name `CallExpr`, e.g. `inc()`, `f(x,
    y)`, OR a bracket-parametrized `CallExpr`, e.g. `test_tracing_add
    [enabled, 1](rhs)` -- test_tracing.mojo's own real shape, a nested
    async def with its OWN comptime bracket params, called via
    `create_task(...)` from the ENCLOSING (non-async, ordinary) code,
    not from inside another coroutine's `await` composition) against
    `self._async_api` / `self._async_closure_api`'s fallback, and if
    resolvable, actually CONSTRUCTS + SCHEDULES the task (`{base}_
    start(...)`, `mojo_async_schedule_ready(...)`) -- forwarding any
    captured free variable(s) as extra trailing arguments (a mutated
    one by ADDRESS, via a proper GIMPLE temp; `-fgimple` forbids a bare
    `&name` as an inline call-argument expression -- see `_gen_cpp_
    async_unit`'s `mut_capture_names` docstring for the by-reference-
    capture design this mirrors) and, for a bracket-parametrized
    callee, its bracket ARGUMENT EXPRESSIONS (lowered at THIS call
    site, not resolved by name -- a comptime bracket param is always
    passed BY VALUE, like an ordinary parameter, never boxed/mutable,
    since this codegen threads every nested async function's comptime
    bracket parameter through as an ordinary trailing runtime
    parameter regardless of its annotated type -- see the "Async
    closures/functions NESTED INSIDE A TOP-LEVEL FUNCTION" gen_module
    pass's own docstring).
    Returns `(handle, api)` on success, `None` if `inner` doesn't
    resolve to a known compiled async unit this way (the caller is
    responsible for its own fallback/refusal in that case -- this
    method never raises for an unresolvable `inner`, only for a
    genuinely malformed argument count mismatch it can't recover from
    by construction).

    Factored out of the free `create_task(...)`/`create_raising_task(
    ...)` call-site lowering (the ONLY call site until `TaskGroup.
    create_task(...)` needed the exact same resolve+construct+schedule
    sequence a second time) -- CLAUDE.md's consolidation principle:
    one shared implementation, not two independently-maintained
    copies of this same, fairly intricate sequence."""
    _bracket_vals: dict = {}
    # A3 stack-switch backend (MOJO_CORO=stackswitch): `create_task(f())`
    # / `tg.create_task(f())` for a nested `@parameter async def` was
    # already rewritten by gimple_gen_coro to a bare `{base}_start(args)`
    # call (with any mutable-closure box handles already threaded onto
    # `args`) -- the qualified base is registered in `gen._generator_api`
    # (keyed by base, since a nested def's bare name is scoped). Construct
    # the coroutine handle via that start call; the task is DRIVEN at
    # `.wait()` time (`__mojo_async_run_gen`), not scheduled on the cpp
    # scheduler, so there is nothing to schedule here.
    if (gimple_gen_coro.enabled() and isinstance(inner, gimple_ctypes.CallExpr)
            and isinstance(inner.func, gimple_ctypes.IdentExpr)
            and inner.func.name.endswith('_start')
            and inner.func.name[:-len('_start')] in getattr(gen, '_generator_api', {})):
        _ss_base = inner.func.name[:-len('_start')]
        _ss_g_api = gen._generator_api[_ss_base]
        _t, _ss_handle = gen.lower_expr(inner)
        return _ss_handle, {'base': _ss_base,
                            'value_ctype': _ss_g_api.get('value_ctype', 'int64_t'),
                            'stackswitch': True}
    if (isinstance(inner, gimple_ctypes.CallExpr) and isinstance(inner.func, gimple_ctypes.SubscriptExpr)
            and isinstance(inner.func.obj, gimple_ctypes.IdentExpr) and not getattr(inner, 'kwargs', None)):
        base_name = inner.func.obj.name
        api = gen._async_closure_api.get((gen.current_func_name, base_name))
        if api is None:
            # Fallback: search all async_closure_api entries for matching name
            for (encl, name), cand in getattr(gen, '_async_closure_api', {}).items():
                if name == base_name:
                    api = cand
                    break
        if api is None:
            return None
        idx = inner.func.index
        elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]
        cp_names = api.get('comptime_params') or []
        if len(elems) != len(cp_names):
            # Arity mismatch against what this callee was actually
            # compiled with -- not this codegen's shape at all (a
            # genuinely malformed/unsupported call); let the caller's
            # own fallback/refusal handle it rather than guessing.
            return None
        for cp_name, cp_expr in zip(cp_names, elems):
            _bracket_vals[cp_name] = gen.lower_expr(cp_expr)
        base = api['base']
        arg_pairs = [gen.lower_expr(a) for a in inner.args]
    elif (isinstance(inner, gimple_ctypes.CallExpr) and isinstance(inner.func, gimple_ctypes.IdentExpr)
            and not getattr(inner, 'kwargs', None)):
        _acl_fallback = gen._async_closure_api.get((gen.current_func_name, inner.func.name))
        api = gen._async_api.get(inner.func.name) or _acl_fallback
        if api is None:
            # Fallback: search all async_closure_api entries for matching name
            for (encl, name), cand in getattr(gen, '_async_closure_api', {}).items():
                if name == inner.func.name:
                    api = cand
                    break
        if api is None:
            return None
        base = api['base']
        arg_pairs = [gen.lower_expr(a) for a in inner.args]
    else:
        return None
    # `api['captures']` always stores each capture's PLAIN
    # (dereferenced) ctype, e.g. "int64_t" -- never the pointer form --
    # so this call site and `_gen_cpp_async_unit`'s own `extra_
    # captures` construction both derive the pointer type (`f"{ctype}
    # *"`) the same way, in exactly one place each, rather than one of
    # them baking "int64_t *" into the stored dict and the other
    # stripping it back off.
    _mut_names = api.get('mut_capture_names') or frozenset()
    for _cap_name, _cap_ctype in (api.get('captures') or []):
        if _cap_name in _bracket_vals:
            # A comptime bracket parameter (`enabled`/`lhs` in
            # `test_tracing_add[enabled, 1](rhs)`) -- its value comes
            # from THIS call site's own bracket argument expression
            # (already lowered above), never from a captured free
            # variable of the same name, and is always passed BY
            # VALUE (never boxed/mutable -- see this method's own
            # docstring).
            arg_pairs.append(_bracket_vals[_cap_name])
        elif _cap_name in _mut_names:
            _ptr_ctype = f"{_cap_ctype} *"
            _boxed = getattr(gen, '_boxed_mut_locals', {})
            _mutptr = getattr(gen, '_gimple_mut_ptr', {})
            if _cap_name in _boxed:
                # `_cap_name` is a heap-boxed local of the CURRENT
                # function (see GimpleGen._seed_mut_captured_local_
                # types's docstring for why boxing, not `&stack_
                # local`) -- it's already a pointer, forward it
                # directly.
                ptr_val = gen._new_val(_ptr_ctype, gen._cname(_cap_name))
                arg_pairs.append((_ptr_ctype, ptr_val))
            elif _cap_name in gen._captures and _cap_name in _mutptr:
                # This call site is itself inside a closure body that
                # ALREADY captured `_cap_name` by reference (gap (1)'s
                # transitive-capture-propagation fix in _scan_for_
                # closures: test_locks.mojo's `test_atomic()` calling
                # `inc()` without itself textually referencing `inc()`'s
                # own captured `lock`/`rawCounter`) -- forward the
                # already-preloaded local pointer (`_gimple_mut_ptr`,
                # see _gen_lifted_closure) instead of taking its
                # address again.
                ptr_val = gen._new_val(_ptr_ctype, _mutptr[_cap_name])
                arg_pairs.append((_ptr_ctype, ptr_val))
            elif _cap_name in gen.var_types:
                # A genuinely plain, never-address-taken-elsewhere
                # local/parameter of the CURRENT function -- safe to
                # take its address directly here (true when this call
                # site is compiled directly inside the SAME enclosing
                # function the callee's capture was resolved against).
                _addr = gen._new_val(_ptr_ctype, f"&{_cap_name}")
                arg_pairs.append((_ptr_ctype, _addr))
            else:
                # `self.var_types` holds every name actually in scope
                # for whichever function is CURRENTLY being generated
                # (params, locals, and a lifted closure's own threaded
                # captures) -- an honest compile-time refusal here (not
                # a raw, confusing gcc "undeclared identifier" error)
                # when `_cap_name` isn't one of them, rather than
                # emitting a reference to a name this function's own C
                # body was never given.
                raise RuntimeError(
                    "cannot compile module: create_task(...)'s callee "
                    f"mutably captures {_cap_name!r}, which isn't in "
                    "scope at this particular call site (calling a "
                    "mutable-capturing async closure from a DIFFERENT "
                    "nested closure than the one that declares the "
                    "captured variable is not yet supported) -- "
                    "falling back to interpreting this module from "
                    "source instead")
        else:
            arg_pairs.append(gen.lower_expr(gimple_ctypes.IdentExpr(name=_cap_name)))
    handle = gen._call_expr('MojoAsync *', f"{base}_start", arg_pairs)
    build.call_void(gen, 'mojo_async_schedule_ready', [handle])
    return handle, api


def _resolve_kwargs_for_known_async_call(gen, call) -> None:
    """Step I (create_task/Task/TaskGroup/RaisingTask project): if
    `call` is a CallExpr using ONLY keyword arguments (e.g.
    `conditional_raise(should_fail=False)` — test_raising_asyncrt.mojo's
    own real shape, in a DIRECT `await conditional_raise(should_fail=
    False)` composition, no create_task/create_raising_task involved at
    all) targeting a top-level async function this module has already
    compiled (self._supported_async holds the real FunctionDef, with
    its real parameter names/order), reorders the keyword arguments
    into positional order matching the callee's own declared parameter
    list, mutating `call.args`/`call.kwargs` in place — every other
    piece of this codegen's async-composition machinery
    (_is_async_call_to_known_fn, the `_cpp_expr` AwaitExpr composition
    call site) is positional-only, matching this whole file's call-
    lowering convention throughout (no keyword-arg support exists for
    ANY call shape here, not just this one), so this is the one place
    that bridges a real Mojo keyword-argument call site onto that
    positional-only machinery, rather than teaching every consumer
    about keyword arguments individually.

    Leaves `call` COMPLETELY UNTOUCHED (no mutation at all) if it
    can't be resolved this way (unknown/not-yet-compiled callee, a
    keyword name that doesn't match any of the callee's real
    parameters, a mix of positional and keyword arguments, ...) — the
    ordinary composition eligibility check
    (_is_async_call_to_known_fn) still correctly refuses a call whose
    kwargs survive unresolved, exactly like any other not-yet-
    supported shape; never guesses at an argument order."""
    if not (isinstance(call, gimple_ctypes.CallExpr) and isinstance(call.func, gimple_ctypes.IdentExpr)):
        return
    if not getattr(call, 'kwargs', None) or call.args:
        return
    callee_fn = gen._supported_async.get(call.func.name)
    if callee_fn is None:
        return
    kwmap = dict(call.kwargs)
    new_args = []
    for pn, _pt in (callee_fn.params or []):
        if pn in kwmap:
            new_args.append(kwmap.pop(pn))
        else:
            return  # a required positional has no matching kwarg -- leave untouched
    if kwmap:
        return  # a leftover, unrecognized kwarg name -- leave untouched
    call.args = new_args
    call.kwargs = []
    _walk_ast_invalidate(call)


def _normalize_await_kwargs(gen, body: list) -> None:
    """Step I: applies _resolve_kwargs_for_known_async_call to every
    `await <call>`'s target anywhere in `body` (any nesting depth —
    `if`/`try`/etc. bodies included, via _walk_ast) — a small, generic
    AST-normalization pass run BEFORE _async_quick_eligible sees the
    body (mirrors _inline_single_use_task_composition's identical
    "must run before eligibility, since the pre-rewrite shape looks
    ineligible" ordering requirement — see both call sites, right next
    to each other in gen_module/_compile_nested_async_functions)."""
    for nd in gimple_exprtypes._walk_ast(body):
        if isinstance(nd, gimple_ctypes.AwaitExpr):
            gen._resolve_kwargs_for_known_async_call(nd.value)


def _inline_single_use_task_composition(gen, body: list) -> list:
    """Step I (create_task/Task/TaskGroup/RaisingTask project): a
    narrow, DOCUMENTED source-level simplification for real Mojo's own
    Phase-3 `RaisingTask` idiom (see test_raising_asyncrt.mojo):

        var task = create_raising_task(add_async(10, 20))
        try:
            return await task^
        except:
            return -1

    This codegen has no general representation for a `Task`/
    `RaisingTask` HANDLE held as a local variable INSIDE a compiled
    coroutine's own body (unlike ordinary, non-coroutine code, where
    `create_task(...)`'s result is a real `MojoAsync *` value tracked
    in self._async_var_api — see _lower_call/_lower_method_call's
    `.wait()` handling) — building that (a whole new ctype category
    for the narrow, scalar-only shared _cpp_stmt/_cpp_expr emitter,
    which _gen_cpp_generator_unit/_gen_cpp_async_unit's own docstrings
    both describe as a deliberately scalar-only whitelist) is a much
    larger, riskier addition than this one specific, very common
    idiom needs.

    Instead: when `var X = create_task(f(...))` / `create_raising_
    task(f(...))` is followed, anywhere later IN THIS SAME BODY, by
    EXACTLY ONE OTHER reference to `X` at all, and that one reference
    is `await X` (`await X^` parses identically — the `^` transfer
    sigil is stripped by the tokenizer), this is semantically IDENTICAL
    to composing `await f(...)` directly (Step D's existing, already-
    verified async-awaits-async composition) — creating a task and
    immediately awaiting it once, with the handle never read, passed,
    or awaited again anywhere else, cannot observably differ from
    inlining the two operations into one `await`. Rewrites the AST IN
    PLACE (mutates the matched AwaitExpr's own `.value` field from the
    bare variable reference to the original inner call expression) and
    drops the now-dead `var X = create_task(...)` declaration
    entirely, so the shared emitter never even sees either
    `create_task`/`create_raising_task` or a bare-variable `await` —
    it only ever sees the ordinary, already-supported `await
    f(...)` shape.

    If the single-use condition does NOT hold (the handle is read,
    reassigned, awaited more than once, or awaited zero times), this
    is left COMPLETELY UNTOUCHED — the un-rewritten `await X` then
    correctly fails _is_async_call_to_known_fn's "target must be a
    CallExpr" check, making the whole function ineligible and falling
    back to the honest whole-module refusal, exactly like any other
    not-yet-supported shape. This is never a silent-miscompilation
    risk: either the narrow, provably-equivalent single-use shape is
    detected and inlined, or nothing here changes at all.

    A keyword-argument inner call (e.g. `conditional_raise(should_fail
    =False)`) is resolved to positional order using the callee's real
    FunctionDef.params (self._supported_async holds the original
    FunctionDef for every top-level async function already compiled by
    the time this runs — see gen_module's pass ordering) — if the
    callee isn't resolvable this way (e.g. a nested callee, or a
    parameter-name mismatch), the kwargs are left as-is, which simply
    makes the inlined call ineligible at the ordinary
    _is_async_call_to_known_fn check (kwargs are refused there) rather
    than guessing at an argument order.

    Called on every async function's body (top-level and nested)
    BEFORE both `_async_quick_eligible` and `_gen_cpp_async_unit` see
    it (see both call sites in `_compile_nested_async_functions` and
    the top-level async pre-pass) — idempotent (a second call is a
    no-op, since the `var X = create_task(...)` statement this matches
    no longer exists after the first rewrite), so re-running it
    defensively at each call site is always safe."""
    result = []
    n = len(body)
    i = 0
    while i < n:
        s = body[i]
        if (isinstance(s, gimple_ctypes.VarDecl) and isinstance(s.value, gimple_ctypes.CallExpr)
                and isinstance(s.value.func, gimple_ctypes.IdentExpr)
                and s.value.func.name in ('create_task', 'create_raising_task')
                and len(s.value.args) == 1 and not getattr(s.value, 'kwargs', None)):
            inner = s.value.args[0]
            # Step I: the inner call's callee may be a bare name
            # (`create_task(f(...))`) OR a bracket call to a sibling
            # comptime-bracket-parametrized nested async def
            # (`create_task(return_value[1]())`, test_asyncrt.mojo's
            # `run_as_group` shape) -- the single-use-handle inlining
            # reasoning above is identical either way (this rewrite
            # only ever moves `inner` verbatim into the matched `await`
            # site; it never inspects `inner.func`'s own shape beyond
            # this check), so both are accepted here. Whether the
            # inlined bracket call itself is actually composable is
            # decided later, by `_async_quick_eligible`/`_cpp_expr`'s
            # AwaitExpr case -- not duplicated here.
            if isinstance(inner, gimple_ctypes.CallExpr) and (
                    isinstance(inner.func, gimple_ctypes.IdentExpr)
                    or (isinstance(inner.func, gimple_ctypes.SubscriptExpr)
                        and isinstance(inner.func.obj, gimple_ctypes.IdentExpr))):
                varname = s.name
                rest = body[i + 1:]
                # `await X` and `await X^` (the `^` transfer sigil —
                # real Mojo's own idiom for `RaisingTask.wait()`/
                # `__await__(deinit self)`'s ownership-transfer
                # requirement, e.g. `return await task^`) must both be
                # recognized here: `X^` parses to
                # `UnaryOp(op='^', operand=IdentExpr(X))`, NOT a bare
                # IdentExpr (confirmed via the parser directly — this
                # is NOT stripped away at the tokenizer level the way
                # some other `^` contexts are). Both shapes reduce to
                # the same rewrite (the `^`'s ownership-transfer has no
                # separate representation to preserve once the
                # `create_task`/`await` pair collapses into one direct
                # `await <call>` — there is no handle left to
                # transfer ownership of).
                def _var_ref_name(node):
                    if isinstance(node, gimple_ctypes.IdentExpr):
                        return node.name
                    if (isinstance(node, gimple_ctypes.UnaryOp) and node.op == '^'
                            and isinstance(node.operand, gimple_ctypes.IdentExpr)):
                        return node.operand.name
                    return None
                all_refs = [nd for stmt in rest for nd in gimple_exprtypes._walk_ast(stmt)
                            if isinstance(nd, gimple_ctypes.IdentExpr) and nd.name == varname]
                await_refs = [nd for stmt in rest for nd in gimple_exprtypes._walk_ast(stmt)
                              if isinstance(nd, gimple_ctypes.AwaitExpr)
                              and _var_ref_name(nd.value) == varname]
                if len(all_refs) == 1 and len(await_refs) == 1:
                    # Reuses the SAME kwarg-to-positional resolution
                    # _normalize_await_kwargs applies to every OTHER
                    # `await <call>` in this module (see
                    # _resolve_kwargs_for_known_async_call's docstring)
                    # — not a second, parallel implementation of the
                    # same logic.
                    gen._resolve_kwargs_for_known_async_call(inner)
                    await_refs[0].value = inner
                    _walk_ast_invalidate(await_refs[0])
                    i += 1
                    continue
        result.append(s)
        i += 1
    return result


def _compile_nested_async_functions(gen, outer_fn: gimple_ctypes.FunctionDef,
                                     async_fns: dict) -> None:
    """Step I (create_task/Task/TaskGroup/RaisingTask project): compile
    any `async def` nested INSIDE an ordinary top-level function's own
    body (e.g. a local `@parameter async def wrapper(): ...` helper
    private to one `def test_xxx():`) via the exact same
    _gen_cpp_async_unit path a top-level `async def` already uses.

    gen_module's own `_walk_ast`-based scan (building `async_fns`)
    already DISCOVERS these, but the original compile-ATTEMPT loop only
    ever iterated top-level `stmts` — a nested async def was therefore
    always left uncompiled, silently tripping the final "unhandled
    async function(s)" whole-module refusal for any module containing
    one at all (which is every real test file `create_task`/`Task`
    needs, since real Mojo's own idiom is `@parameter async def
    wrapper(): ...` scoped inside the test function that uses it, never
    a bare top-level `async def`).

    Called once per ordinary top-level FunctionDef, from gen_module's
    own pre-pass (BEFORE the final "any remaining async_fns is an
    honest whole-module refusal" check — see that check's own
    docstring) — so this must itself decide eligibility/compile right
    here rather than deferring it, and must pop every id it resolves
    out of `async_fns` (the same dict gen_module's own top-level async
    loop already pops into), exactly mirroring that loop's own
    contract.

    Registers each successfully-compiled nested function into
    self._nested_async_api under the QUALIFIED key
    `f"{enclosing_name}::{nested_name}"` — never into self._async_api
    directly (see self._nested_async_api's own docstring for why: two
    different enclosing functions may each define their own same-named
    nested helper, and every compiled async cpp fragment in this module
    lands in ONE shared .cpp translation unit, so both the dict key AND
    the underlying C++ symbol names — see _gen_cpp_async_unit's
    `scope_prefix` — must stay qualified/unique). gen_module's main
    per-statement loop is responsible for temporarily copying the
    entries belonging to whichever function it's about to compile into
    self._async_api under their bare names (a scoped push/pop) right
    around that one `gen_func` call.

    An unsupported nested async def is silently left uncompiled here
    (not an error) — a caller that actually references it (e.g.
    `create_task(it())`) then hits that call site's own honest,
    already-existing refusal instead, exactly like any other
    not-yet-supported shape; nothing here ever emits a dangling/
    unresolved reference.

    Step I (mutable-capture follow-on): also computes this nested
    function's own captured free variable(s) via `_compute_nested_
    closure_captures`, using `_enclosing_scope_with_locals(outer_fn)`
    (params AND top-level local `var`s of `outer_fn` -- see that
    method's own docstring for why locals matter here: test_locks.
    mojo's `inc()` captures `lock`/`rawCounter`/`counter`, all locals
    of `test_basic_lock`, not parameters). A captured name `inc`'s own
    body REASSIGNS (`_mutated_free_names`) is threaded through as a
    by-reference (pointer) parameter instead of the by-value copy
    every other capture already used; see `_gen_cpp_async_unit`'s
    `mut_capture_names` docstring."""
    enclosing_name = outer_fn.name
    body = outer_fn.body
    outer_scope = gen._enclosing_scope_with_locals(outer_fn)
    for n in gimple_exprtypes._walk_ast(body):
        if not (isinstance(n, gimple_ctypes.FunctionDef) and n.is_async and not n.is_generator):
            continue
        if id(n) not in async_fns:
            # Already handled (e.g. also reachable as a top-level
            # statement, or visited by an earlier call to this method
            # for a different enclosing function that happens to share
            # a sub-body reference) — nothing left to do.
            continue
        qualified = f"{enclosing_name}::{n.name}"
        # See _inline_single_use_task_composition's/_normalize_await_
        # kwargs's own docstrings — both must run BEFORE the
        # eligibility check below: a bare `await task` (pre-rewrite)
        # or a keyword-argument await target (pre-normalization) would
        # otherwise make an eligible function look ineligible.
        _nb = gen._inline_single_use_task_composition(gen._get_fn_body(n))
        gen._normalize_await_kwargs(_nb)
        gen._set_fn_body(n, _nb)
        # A nested async def with its OWN comptime bracket parameter(s)
        # (test_asyncrt.mojo's/test_nested_async_generic.py's exact
        # shape: `async def test_asyncrt_add[lhs: Int](rhs: Int) ->
        # Int:`) is deliberately left untouched by THIS pass and instead
        # handled by gen_module's separate, dedicated "Async closures/
        # functions NESTED INSIDE A TOP-LEVEL FUNCTION" pass (registered
        # into self._async_closure_api, keyed by (enclosing_name,
        # n.name), with comptime bracket params threaded through as
        # ordinary trailing parameters — see that pass's own comment
        # and _compute_nested_closure_captures/_gen_cpp_async_unit's
        # `extra_captures`). This method's own _gen_cpp_async_unit call
        # only ever inspects `n.params` (ordinary runtime parameters),
        # never `n.comptime_params` — so calling it directly here for a
        # comptime-bracket-parametrized nested def would silently
        # compile a WRONG unit that simply drops the bracket
        # parameter(s) entirely (a real, hand-verified regression: this
        # exact gap let this pass claim `test_asyncrt_add` before the
        # dedicated pass ever got a chance, registering an incomplete
        # unit under the wrong dict and breaking the comptime-aware
        # asyncio.run(...) call-site lookup). Explicitly deferring here
        # (rather than relying on eligibility/exception behavior to
        # catch it) keeps the two passes' scopes genuinely disjoint:
        # this one owns "no comptime params", the other owns "has
        # comptime params" — for the identical nested-in-ordinary-
        # top-level-function parent shape.
        if n.comptime_params:
            continue
        _captures = gen._compute_nested_closure_captures(n, outer_scope)
        _mut_names = gen._mutated_free_names(n, {_cn for _cn, _ in _captures})
        eligible = gimple_exprtypes._async_quick_eligible(n, frozenset(gen._async_api.keys()))
        # An enclosing parameter/local the scope resolver could not type (a
        # `char *` parameter, say) is not threaded as a capture. Without
        # refusing here the nested body would read that name as an unbound
        # C identifier that silently evaluates to 0. Refuse this nested def
        # honestly instead; it then stays unhandled and the module-wide
        # unhandled-async net reports it.
        _enclosing_names = ({_pn.lstrip('*') for _pn, _ in (outer_fn.params or [])}
                            | gimple_codegen._declared_vars_body(outer_fn.body))
        _own_names = ({_pn.lstrip('*') for _pn, _ in (n.params or [])}
                      | gimple_codegen._declared_vars_body(n.body))
        _captured = {_cn for _cn, _ in _captures}
        _unthreaded = sorted(
            ((gimple_exprtypes._used_idents_deep(n.body) - _own_names) & _enclosing_names) - _captured)
        if _unthreaded and eligible:
            gen._cpp_refusal_reasons.setdefault(n.name, (
                f"nested async function {n.name!r} reads enclosing name(s) "
                f"{_unthreaded} that the closure-capture resolver cannot thread "
                "into its coroutine unit yet"))
            eligible = False
        if eligible:
            try:
                cpp_text, value_ctype, base, param_ctypes = \
                    gen._gen_cpp_async_unit(n, extra_captures=_captures,
                                             scope_prefix=enclosing_name,
                                             enclosing_scope=enclosing_name,
                                             mut_capture_names=_mut_names)
            except gimple_exprtypes._UnsupportedGeneratorShape as e:
                gimple_ctypes._debug_note(f'nested async function {n.name!r} (inside '
                            f'{enclosing_name!r}) not eligible for C++ '
                            'coroutine path, falling back to honest '
                            'refusal', e)
                eligible = False
        if not eligible:
            # DELIBERATE, DOCUMENTED SIMPLIFICATION — see _lower_call's
            # create_task/create_raising_task stub-branch docstring for
            # the full rationale (a genuinely dead, upstream-
            # acknowledged-broken helper like test_raising_asyncrt.
            # mojo's `test_raising_async_error_message_via_wrapper`
            # otherwise hard-refuses the WHOLE module over one
            # provably-unreachable function). Narrowly scoped: only
            # skip adding this failure to the module-wide fatal list
            # (`async_fns` stays untouched, i.e. still counts as
            # "unhandled", UNLESS this exact narrow shape holds) when
            # `body` (this enclosing function's OWN remaining
            # statements) references `n.name` EXACTLY ONCE, and that
            # one reference is a bare `create_task(n.name())`/
            # `create_raising_task(n.name())` call — the EXACT shape
            # _lower_call's stub branch already handles gracefully at
            # its call site. Any OTHER reference shape (a bare call,
            # `await`, passed as a value, referenced more than once,
            # ...) leaves `id(n)` in `async_fns` completely unchanged,
            # so the existing whole-module fatal check still fires
            # exactly as it always has for every other genuinely
            # unhandled async function — this is not a general loosening
            # of that safety net, only a documented carve-out for the
            # one specific shape this codegen now has a real (if
            # degraded) answer for.
            refs = [nd for stmt in body for nd in gimple_exprtypes._walk_ast(stmt)
                    if isinstance(nd, gimple_ctypes.IdentExpr) and nd.name == n.name]
            task_refs = [nd for stmt in body for nd in gimple_exprtypes._walk_ast(stmt)
                         if isinstance(nd, gimple_ctypes.CallExpr) and isinstance(nd.func, gimple_ctypes.IdentExpr)
                         and nd.func.name in ('create_task', 'create_raising_task')
                         and len(nd.args) == 1 and not getattr(nd, 'kwargs', None)
                         and isinstance(nd.args[0], gimple_ctypes.CallExpr)
                         and isinstance(nd.args[0].func, gimple_ctypes.IdentExpr)
                         and nd.args[0].func.name == n.name and not nd.args[0].args
                         and not getattr(nd.args[0], 'kwargs', None)]
            if len(refs) == 1 and len(task_refs) == 1:
                async_fns.pop(id(n), None)
            continue
        _apnames = []
        for _pn2, _pt2 in (n.params or []):
            _apnames.append(_pn2)
        for _cn2, _ct2 in _captures:
            _apnames.append(_cn2)
        gen._nested_async_api[qualified] = {
            'base': base, 'value_ctype': value_ctype, 'params': param_ctypes,
            'param_names': _apnames,
            'nested_name': n.name, 'captures': _captures,
            'mut_capture_names': _mut_names,
        }
        # A CAPTURE-FREE variadic nested def read AS A VALUE in its
        # enclosing body (`return inner` in a sync factory): the value
        # word must be a `MojoVarargFn` wrap of the packed `_start`, not
        # the bare address -- generic dispatch (`mojo_dyn_call`) feeds a
        # plain function pointer loose scalars positionally, so the
        # callee's packed `MojoList *` slot received the first scalar
        # (measured: `len(args)` dispatched on the integer 1 and raised
        # AttributeError, no output, where CPython answers the sum).
        # Register the shape under the `_start` target
        # `_callable_value_symbol`'s variadic arm looks up -- the same
        # registration `coro.register` makes for stack-switch nested
        # defs. Capture-free only: a capturing variadic's value word is
        # `{base}_make_closure`, which wraps itself at emission.
        if not _captures:
            _vnf_n, _vkind_n = _variadic_param_shape(
                [_pn_n for _pn_n, _pt_n in (n.params or [])])
            if _vkind_n >= 0 and _vnf_n <= 4:
                _vs_n = getattr(gen, '_variadic_func_shape', None)
                if _vs_n is None:
                    _vs_n = gen._variadic_func_shape = {}
                _vs_n[f"{base}_start"] = (_vnf_n, _vkind_n)
        gen.func_param_types[f"{base}_start"] = param_ctypes
        gen._generator_cpp_units.append(cpp_text)
        async_fns.pop(id(n), None)


def _gen_cpp_async_generator_unit(gen, fn: gimple_ctypes.FunctionDef) -> tuple[str, str, str, list]:
    """Increment D guard, for the same reason as
    `_gen_cpp_generator_unit`'s: a nested async GENERATOR that captures
    enclosing locals in a shape the A3 capture-box threading cannot reach.
    Recorded by the A3 side, on BOTH backends, into
    `_UNTHREADABLE_NESTED_ASYNC_GENS`. Without this the emitted coroutine
    body referenced the captured name in a scope where it does not exist —
    a hard "'acc' was not declared in this scope" from the generated .cpp,
    blaming generated code rather than the program.
    """
    if getattr(fn, 'name', None) in gimple_gen_coro._UNTHREADABLE_NESTED_ASYNC_GENS:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            "is a nested async generator that "
            "captures enclosing locals which are only read from a "
            "further-nested `async def` sibling's `async for`/await drive "
            "loop; the capture box cannot be threaded into a driven consumer "
            "(threading it through the async-for driver is the remaining work)")
    """Final step of the compiled-path async/await codegen project:
    `async def f(): ... yield ... ...` -- an async GENERATOR (is_async
    AND is_generator both true). A THIRD, distinct promise type, not a
    reuse of either `_gen_cpp_generator_unit`'s or `_gen_cpp_async_unit`'s
    -- it needs customization points from BOTH (yield_value(), from the
    generator side; a continuation field plus a suspend-and-wake
    final_suspend(), from the async side, so an awaiting caller composes
    exactly like Step D's async-awaits-async).

    GCC-15 risk (see _gen_cpp_generator_unit's `unhandled_exception()`
    docstring for Milestone D's original finding, and
    _gen_cpp_async_unit's docstring for how Step B/D each re-confirmed
    their own shape's safety): that bug's confirmed trigger is a
    coroutine with real FORMAL PARAMETERS plus an added/extra promise
    field -- corrupting the frame layout so a later parameter's value
    bled into an unrelated promise field. This step's promise combines
    MORE fields than either predecessor (current_value + continuation +
    exc + exc_pending together) -- verified SAFE via a fresh, minimal,
    Mojo-independent hand-written repro (yield_value + continuation
    field + a 2- and a 3-parameter coroutine, both compiled and RUN, at
    -O0 and -O2, on this project's actual g++-mp-15) before this method
    was written at all, mirroring Step D's own precedent exactly --
    every value came back correct, no corruption reproduced even with
    real parameters. Scope is kept parameter-less anyway (see
    `_async_gen_quick_eligible`), matching every other step in this
    project's own "narrowest shape first" pattern (Milestone B and Step
    B both started at zero parameters too) -- not because the repro
    found trouble, but because there is no need to widen scope beyond
    this step's one target shape (`async for x in f(): ...`) to close
    out the project, and a real compiled generator with parameters
    remains available via the plain (non-async) generator path for
    anyone who needs it.

    Consumption protocol (real Python: an async generator is consumed
    via `async for`, never awaited directly -- `__anext__()` is what's
    awaitable under the hood). Rather than inventing a fourth extern
    "C" calling convention (a `_anext_start`/`_anext_resume`/
    `_anext_is_done`/`_anext_value` quadruplet), this reuses Step D's
    own established pattern EXACTLY: composition only ever happens
    between two coroutines in the SAME .cpp translation unit (every
    function's own `_generator_cpp_units` fragment is concatenated into
    one .cpp file -- see gen_module), so `async for` is lowered
    (GimpleGen._cpp_stmt's own ForStmt case) straight to a `co_await` on
    a dedicated `<base>_AnextAwaiter`, constructed directly from
    `{impl}().h` exactly like Step D's own `<base>_Awaiter` is
    constructed from an inner async call -- no `extern "C"` boundary,
    no new driving mechanism. `<base>_AnextAwaiter::await_suspend`
    registers the awaiting coroutine (the `async for`'s own enclosing
    function) as this generator's continuation and pushes the generator
    onto Step A's ready queue, exactly like `<base>_Awaiter`; the
    generator's OWN yield_value() and final_suspend() BOTH return the
    SAME `<base>_WakeAwaiter` (consolidated -- "suspend, and if
    something is waiting on us, wake it via the ready queue" is
    identical logic whether the coroutine suspended because it yielded
    a value or because it's genuinely done), so the awaiting coroutine
    gets rescheduled at every yield point exactly as it does at
    completion. `<base>_AnextAwaiter::await_resume` reads `h.done()` to
    tell "yielded another value" (false) from "exhausted" (true,
    StopAsyncIteration-equivalent) apart -- exactly the same
    `h.done()` reads-false-at-a-yield-point/true-at-final-suspend
    distinction the PLAIN generator's `_resume()` already relies on,
    reused here rather than a new signal.

    Exceptions: staged on the promise's own exc/exc_pending fields
    (Step E's exact representation, not Milestone D's straight-to-
    globals one -- for the identical reason Step E chose it: a caller
    awaiting this generator's next value must see a real, catchable
    C++ exception in its OWN body, not silently-already-translated
    global state). `<base>_AnextAwaiter::await_resume` rethrows it into
    the awaiting coroutine's body exactly like `<base>_Awaiter`'s own
    await_resume does for plain async-awaits-async composition -- no
    new exception mechanism, straight reuse.

    Returns (cpp_text, value_ctype, base, param_ctypes) mirroring both
    predecessors' return shape (param_ctypes always `[]` this step)."""
    # See _gen_cpp_generator_unit's identical reset for why this must
    # happen up front, before any early exception/refusal.
    gen._cpp_last_tuple_slot_ctypes = None
    gen._cpp_last_mixed_slots = False
    param_ctypes: list[tuple[str, str]] = []
    for pn, pt in (fn.params or []):
        if pn.startswith('**'):
            param_ctypes.append((pn[2:], 'MojoDict *'))
            continue
        if pn.startswith('*'):
            param_ctypes.append((pn[1:], 'MojoList *'))
            continue
        ctype = gen._param_ctype(pn, pt, fn)
        # See the identical struct-pointer-acceptance note in
        # _gen_cpp_generator_unit — same allow-list, same reasoning,
        # same shared _cpp_expr body-side machinery.
        _is_struct_ptr = (gimple_ctypes.TypeLattice.ends_in_star(ctype)
                          and ctype[:-2] in gen.struct_field_types)
        if _is_struct_ptr:
            gen._cpp_param_struct_names.add(ctype[:-2])
        if not gimple_ctypes.TypeLattice.is_boxable(ctype) and not _is_struct_ptr:
            raise gimple_exprtypes._UnsupportedAsyncShape(
                f"{fn.name}: async generator parameter '{pn}' has "
                f"unsupported type {ctype!r} (only int64_t/"
                "double/_Bool/char*/<known struct>* parameters are "
                "supported)")
        param_ctypes.append((pn, ctype))
    base = f"_mojoasyncgen_{gimple_ctypes._safe_name(fn.name)}"
    declared: dict[str, str] = {pn: ct for pn, ct in param_ctypes}
    # Reset self._cpp_kw_param_renames for this unit too (see its own
    # docstring) — this method's own signature emission doesn't
    # currently reuse keyword-collidable parameter names in its
    # extern "C" boundary the way _gen_cpp_generator_unit/_gen_cpp_
    # async_unit's do, but resetting here still matters: without it,
    # a PRIOR sibling unit's own renames (e.g. some earlier generator
    # method's `default` parameter) could otherwise leak into this
    # one's body lowering via _cpp_expr's shared IdentExpr fallback.
    gen._cpp_kw_param_renames = {}
    gen._cpp_gen_self_struct = None
    gen._cpp_gen_self_fields = None
    gen._cpp_gen_cls_receiver = method_receiver_kind(fn) == 'cls'
    gen._cpp_emit_kind = 'async_gen'
    # See _gen_cpp_generator_unit's identical pre-body-emission
    # tuple-slot arity pass for the full rationale — same stash, same
    # `finally` clearing, reused verbatim for the async-generator case.
    _pre_ok, _pre_slots = gimple_exprtypes._generator_tuple_yield_slot_ctypes(
        fn, declared, None, gen._async_api,
        generator_api=gen._generator_api,
        nested_generator_api=getattr(gen, '_nested_generator_api', None),
        outer_fn_name=fn.name,
        **_home_generator_context(gen))
    gen._cpp_pending_tuple_slots = list(_pre_slots) if (_pre_ok and _pre_slots) else None
    # Same per-unit module-constant map as the other two unit emitters
    # (see _gen_cpp_generator_unit's seeding site), so an async GENERATOR
    # body reads `<module marker>.<name>` the same way a plain generator's
    # does.
    gen._cpp_module_global_ctypes = gcc_._cpp_module_global_ctypes(gen)
    # The per-unit declaration context the plain-async and generator
    # emitters both establish (`_gen_cpp_async_unit`/
    # `_gen_cpp_generator_unit`): `_cpp_declared` is the SAME dict
    # `_cpp_stmt` threads through the body, and `_cpx_ident_expr`/
    # `_cps_assign_stmt` read declaration state back through it. Without
    # it every `_cpp_declared is not None` arm (module globals, the
    # `@@FNVALUE` function-as-value arm above, ordinary function values,
    # the unknown-name fallback) silently fell through to the bare
    # identifier — an agen body emitted `f = agen;`/`x = G + y;` — and
    # `_cpp_func_scope_decls` staying None dropped every local's hoisted
    # declaration, so the assignment named a never-declared variable.
    gen._cpp_declared = declared
    gen._cpp_auto_locals = set()
    # Identifiers this body uses through a LIST-ONLY method (`append`/`extend`
    # with one argument, a zero-argument `pop()`) — the async-GENERATOR unit's
    # twin of the generator unit's identical record (see
    # `_gen_cpp_generator_unit`). A word local or parameter used that way IS a
    # list at run time, so the call lowers as the real list method on the
    # pointer behind the word instead of `_cpx_call_member`'s opaque-scalar
    # stub (a literal `0`).
    gen._cpp_list_word_names = gimple_exprtypes._list_method_names(fn)
    # Locals of THIS unit bound from a read whose kind is only known at run
    # time (see cpp_core._cpp_reads_unknown_kind_object). Reset per unit so a
    # previous unit's names can never decide this body's dynamic calls.
    gen._cpp_object_word_locals = set()
    func_decls: list[str] = []
    gen._cpp_func_scope_decls = []
    try:
        body_lines: list[str] = []
        for s in fn.body:
            body_lines.extend(render_lines(gen._cpp_stmt(s, declared, '    ')))
        # Struct-pointer-yield support — mirrors _gen_cpp_generator_
        # unit's/_gen_cpp_async_unit's identical widening (see their own
        # comments): async generator methods aren't struct-scoped here
        # either (self_fields=None, same as _gen_cpp_async_unit), so
        # only the struct-typed-parameter + struct-method-call-chain
        # shape applies.
        value_ctype = gimple_exprtypes._generator_yield_ctype(
            fn, declared, generator_api=gen._generator_api,
            self_fields=None, async_api=gen._async_api,
            known_structs=frozenset(gen.struct_field_types.keys()),
            method_return_types=gen.func_return_types,
            module_global_types=getattr(gen, '_cpp_module_global_ctypes', None),
            **_home_generator_context(gen))
        # See _gen_cpp_generator_unit's identical companion call for
        # the full rationale — same tuple-yield slot-type resolution,
        # reused verbatim for the async-generator (`async for`) case.
        has_tuple_yield, tuple_slot_ctypes = gimple_exprtypes._generator_tuple_yield_slot_ctypes(
            fn, declared, None, gen._async_api,
            generator_api=gen._generator_api,
            nested_generator_api=getattr(gen, '_nested_generator_api', None),
            outer_fn_name=fn.name,
            **_home_generator_context(gen))
        if has_tuple_yield and tuple_slot_ctypes is None:
            value_ctype = None
        gen._cpp_last_tuple_slot_ctypes = tuple_slot_ctypes if has_tuple_yield else None
        body_lines = _cpp_adapt_word_iter_yields(body_lines, value_ctype)
        gen._cpp_last_mixed_slots = bool(getattr(gen, '_cpp_mixed_list_params', None) or getattr(gen, '_cpp_word_iter_locals', None))
        func_decls = list(gen._cpp_func_scope_decls)
    finally:
        gen._cpp_emit_kind = 'generator'
        gen._cpp_gen_self_struct = None
        gen._cpp_gen_self_fields = None
        gen._cpp_declared = None
        gen._cpp_func_scope_decls = None
        gen._cpp_module_global_ctypes = None
    if value_ctype is None:
        raise gimple_exprtypes._UnsupportedGeneratorShape(
            f"{fn.name}: every `yield <value>` must carry a scalar "
            "value (int64_t/double/_Bool), and all of them must agree "
            "on one consistent type")
    if (gimple_ctypes.TypeLattice.ends_in_star(value_ctype) and not (gimple_ctypes.TypeLattice.is_set(value_ctype) or gimple_ctypes.TypeLattice.is_dict(value_ctype) or gimple_ctypes.TypeLattice.is_list(value_ctype))
            and value_ctype[:-2] in gen.struct_field_types):
        gen._cpp_value_struct_names.add(value_ctype[:-2])

    promise, handle_t, task, impl = (
        f"{base}_promise", f"{base}_handle", f"{base}_Task", f"{base}_impl")
    wake_awaiter, anext_awaiter = f"{base}_WakeAwaiter", f"{base}_AnextAwaiter"
    yield_awaiter = f"{base}_YieldAwaiter"
    cpp_value_ctype = gimple_exprtypes._c_to_cpp_scalar_type(value_ctype)
    # Plain unpack loop, NOT `', '.join(f'...' for pn, ct in
    # param_ctypes)` — a genexpr's tuple-unpack target joined into a
    # string is the established self-hosted trap.
    _gen_sig_parts = []
    for _gspn, _gsct in param_ctypes:
        _gen_sig_parts.append(f'{gimple_exprtypes._c_to_cpp_scalar_type(_gsct)} {_gspn}')
    _gen_sig_params_str = ', '.join(_gen_sig_parts) or 'void'
    lines = [
        f"struct {promise};",
        f"using {handle_t} = std::coroutine_handle<{promise}>;",
        f"struct {task} {{",
        f"    using promise_type = {promise};",
        f"    {handle_t} h;",
        f"}};",
        # Shared by both yield_value()'s return and final_suspend()'s
        # return -- see this method's own docstring for why one type
        # correctly serves both suspend points. Forward-declared here,
        # defined out-of-line below {promise} (needs {promise} to be a
        # complete type for `h.promise().continuation`) -- the same
        # split _gen_cpp_async_unit's own {final_awaiter} already uses,
        # proven safe by this project's GCC-15 repro precedent.
        f"struct {wake_awaiter} {{",
        f"    bool await_ready() noexcept {{ return false; }}",
        f"    std::coroutine_handle<> await_suspend({handle_t} h) noexcept;",
        f"    void await_resume() noexcept {{}}",
        f"}};",
        # A yield's own awaiter: the same wake, but its `await_resume` may
        # throw. `aclose()` resumes a suspended yield with GeneratorExit staged
        # (see `{base}_vt_arm_close`), and that throw is what runs the body's
        # `except GeneratorExit` / `finally`. final_suspend keeps the noexcept
        # `{wake_awaiter}` because a finished frame is never resumed.
        f"struct {yield_awaiter} {{",
        f"    {handle_t} h_{{}};",
        f"    bool await_ready() noexcept {{ return false; }}",
        f"    std::coroutine_handle<> await_suspend({handle_t} h) noexcept;",
        f"    void await_resume();",
        f"}};",
        f"struct {promise} {{",
        f"    {cpp_value_ctype} current_value{{}};",
        f"    _MojoCppExc exc{{}};",
        f"    bool exc_pending{{}};",
        f"    bool started{{}};",
        # Set once the generator is closed (aclose, or closed before it ever
        # ran): it never runs again, and `anext` raises StopAsyncIteration.
        f"    bool closed{{}};",
        f"    std::coroutine_handle<> continuation{{}};",
        f"    {task} get_return_object() {{ return {task}{{ {handle_t}::from_promise(*this) }}; }}",
        f"    std::suspend_always initial_suspend() noexcept {{ return {{}}; }}",
        f"    {wake_awaiter} final_suspend() noexcept {{ return {{}}; }}",
        f"    void unhandled_exception() {{",
        f"        try {{ std::rethrow_exception(std::current_exception()); }}",
        f"        catch (_MojoCppExc &__e) {{ exc = __e; exc_pending = true; }}",
        f"        catch (...) {{",
        f"            exc = _MojoCppExc{{ (int64_t)0, nullptr, nullptr }};",
        f"            exc_pending = true;",
        f"        }}",
        f"    }}",
        f"    {yield_awaiter} yield_value({cpp_value_ctype} v) {{ current_value = v; return {{}}; }}",
        f"    void return_void() {{}}",
        f"}};",
        f"inline std::coroutine_handle<> {wake_awaiter}::await_suspend({handle_t} h) noexcept {{",
        f"    std::coroutine_handle<> cont = h.promise().continuation;",
        f"    if (cont) mojo_async_schedule_ready(cont.address());",
        f"    return std::noop_coroutine();",
        f"}}",
        f"inline std::coroutine_handle<> {yield_awaiter}::await_suspend({handle_t} h) noexcept {{",
        f"    h_ = h;",
        f"    return {wake_awaiter}{{}}.await_suspend(h);",
        f"}}",
        f"inline void {yield_awaiter}::await_resume() {{",
        f"    {promise} &__p = h_.promise();",
        f"    if (__p.exc_pending) {{ __p.exc_pending = false; _MojoCppExc __e = __p.exc; throw __e; }}",
        f"}}",
        f"static {task} {impl} ({_gen_sig_params_str}) {{",
        *(f"    {d}" for d in func_decls),
        *body_lines,
        f"    co_return;",
        f"}}",
        # `async for` (GimpleGen._cpp_stmt's own ForStmt case) is this
        # generator's ONLY consumer in this step's scope, and it always
        # constructs `{impl}()` directly (same-translation-unit
        # composition, exactly like `_gen_cpp_async_unit`'s own
        # `_Awaiter`) -- so no `extern "C"` boundary is needed at all
        # for this step's one target shape. `await_suspend` registers
        # the awaiting coroutine as this generator's continuation and
        # schedules it, exactly like `_Awaiter`; `await_resume` reads
        # `h.done()` to tell "yielded" from "exhausted" apart (see
        # `_gen_cpp_generator_unit`'s own `_resume()` for the identical
        # `h.done()` convention on the plain-generator side), and
        # rethrows a staged exception into the awaiting body exactly
        # like `_Awaiter::await_resume` does for composition.
        f"struct {anext_awaiter} {{",
        f"    {handle_t} callee_h;",
        f"    bool await_ready() noexcept {{ return false; }}",
        f"    void await_suspend(std::coroutine_handle<> caller_h) noexcept {{",
        f"        callee_h.promise().continuation = caller_h;",
        f"        mojo_async_schedule_ready(callee_h.address());",
        f"    }}",
        f"    bool await_resume() {{",
        f"        if (callee_h.promise().exc_pending) {{",
        f"            _MojoCppExc __e = callee_h.promise().exc;",
        f"            callee_h.destroy();",
        f"            throw __e;",
        f"        }}",
        f"        return !callee_h.done();",
        f"    }}",
        f"}};",
    ]
    # The VALUE protocol (see runtime/fire_async_runtime.h's MojoAgenVt): a
    # generator value is a word, advanced by `await anext(g)` through a
    # type-erased thunk table. Only an int64_t-yielding generator has one:
    # the word the thunks hand back IS the yielded value, so any other yield
    # type would be silently truncated. Its absence leaves `g = f()` honestly
    # refused rather than handing out a value that cannot be advanced.
    gen._cpp_last_agen_word = gimple_ctypes.TypeLattice.is_word(cpp_value_ctype)
    if gen._cpp_last_agen_word:
        # Plain loop, not a genexpr with a tuple-unpack target joined into a
        # string (the self-hosted trap noted at _gen_sig_params_str above).
        _agen_arg_names = []
        for _agn, _agc in param_ctypes:
            _agen_arg_names.append(_agn)
        _agen_args = ', '.join(_agen_arg_names)
        # The aclose template below throws this fixed message as a `char *`
        # word, so it joins the unit's literal pool like every other literal
        # that can become a word (_cpp_note_str_literal).
        gcc_._cpp_note_str_literal(gen, "async generator ignored GeneratorExit")
        lines += [
            # `arm`: resume the frame (or, if it has finished, resume the
            # awaiter so it sees the exhaustion) with `caller` as continuation.
            f"static void {base}_vt_arm (void *__fp, void *__caller) {{",
            f"    {handle_t} __h = {handle_t}::from_address(__fp);",
            f"    {promise} &__p = __h.promise();",
            f"    if (__p.closed || __h.done()) {{ mojo_async_schedule_ready(__caller); return; }}",
            f"    __p.started = true;",
            f"    __p.continuation = std::coroutine_handle<>::from_address(__caller);",
            f"    mojo_async_schedule_ready(__fp);",
            f"}}",
            # `anext_result`: the step's value, or the exception it staged. A
            # generator that is exhausted (finished, or failed earlier) raises
            # StopAsyncIteration, which the consumer's `try` catches by tag.
            f"static int64_t {base}_vt_result (void *__fp) {{",
            f"    {handle_t} __h = {handle_t}::from_address(__fp);",
            f"    {promise} &__p = __h.promise();",
            f"    if (__p.exc_pending) {{ __p.exc_pending = false; throw __p.exc; }}",
            f"    if (__p.closed || __h.done()) {{ throw _MojoCppExc{{ (int64_t){gen._exc_type_id('StopAsyncIteration')}, nullptr, nullptr }}; }}",
            f"    return (int64_t)__p.current_value;",
            f"}}",
            f"static void {base}_vt_destroy (void *__fp) {{ {handle_t}::from_address(__fp).destroy(); }}",
            # `aclose`, first half: GeneratorExit staged on the promise's own
            # exc/exc_pending channel and the frame resumed, so the throw
            # happens at its suspension point (`{wake_awaiter}::await_resume`)
            # and the body's own `except GeneratorExit` / `finally` run. A
            # closed frame, a finished one, or one never started has no body
            # left to run: it is marked closed and the closer is woken.
            # Never-started frames are NOT destroyed -- `closed` is what stops
            # them, so the frame stays valid for the box's later readers.
            f"static void {base}_vt_arm_close (void *__fp, void *__caller) {{",
            f"    {handle_t} __h = {handle_t}::from_address(__fp);",
            f"    {promise} &__p = __h.promise();",
            f"    if (__p.closed || __h.done() || !__p.started) {{",
            f"        __p.closed = true;",
            f"        mojo_async_schedule_ready(__caller);",
            f"        return;",
            f"    }}",
            f"    __p.exc = _MojoCppExc{{ (int64_t){gen._exc_type_id('GeneratorExit')}, nullptr, nullptr }};",
            f"    __p.exc_pending = true;",
            f"    __p.continuation = std::coroutine_handle<>::from_address(__caller);",
            f"    mojo_async_schedule_ready(__fp);",
            f"}}",
            # `aclose`, second half: the outcome. GeneratorExit escaping the
            # body (or the body finishing) is a clean close; any other
            # exception its cleanup raised propagates; a body that yielded
            # instead of finishing is RuntimeError, as in Python.
            f"static void {base}_vt_close_result (void *__fp) {{",
            f"    {handle_t} __h = {handle_t}::from_address(__fp);",
            f"    {promise} &__p = __h.promise();",
            f"    if (__p.exc_pending) {{",
            f"        __p.exc_pending = false;",
            f"        _MojoCppExc __e = __p.exc;",
            f"        __p.closed = true;",
            f"        if (__e.type_id == (int64_t){gen._exc_type_id('GeneratorExit')}) return;",
            f"        throw __e;",
            f"    }}",
            f"    if (!__p.closed && !__h.done()) {{",
            f"        throw _MojoCppExc{{ (int64_t){gen._exc_type_id('RuntimeError')}, (char *)\"async generator ignored GeneratorExit\", nullptr }};",
            f"    }}",
            f"    __p.closed = true;",
            f"}}",
            # `athrow`, first half: the caller's exception staged on the
            # promise's own exc/exc_pending channel and the frame resumed, so
            # the throw happens at its suspension point
            # (`{yield_awaiter}::await_resume`) and a matching `except` in the
            # body catches it exactly like `aclose`'s GeneratorExit. A frame
            # that never started has no suspension point to throw at: it is
            # closed without running its body and the staged exception is
            # rethrown to the caller by `athrow_result` (CPython's behaviour
            # for `athrow` on a pristine async generator). A finished or
            # closed frame is not resumed; the caller is woken so
            # `athrow_result` reports StopAsyncIteration.
            f"static void {base}_vt_arm_throw (void *__fp, void *__caller, int64_t __type_id, char *__msg, void *__obj) {{",
            f"    {handle_t} __h = {handle_t}::from_address(__fp);",
            f"    {promise} &__p = __h.promise();",
            f"    if (__p.closed || __h.done()) {{ mojo_async_schedule_ready(__caller); return; }}",
            f"    __p.exc = _MojoCppExc{{ __type_id, __msg, __obj }};",
            f"    __p.exc_pending = true;",
            f"    if (!__p.started) {{",
            f"        __p.closed = true;",
            f"        mojo_async_schedule_ready(__caller);",
            f"        return;",
            f"    }}",
            f"    __p.continuation = std::coroutine_handle<>::from_address(__caller);",
            f"    mojo_async_schedule_ready(__fp);",
            f"}}",
            # `athrow`, second half: the outcome, read off the same promise
            # fields `anext_result` uses. A staged exception here is one the
            # generator let escape its body (the injected one, or one its
            # handler raised) -- `unhandled_exception` staged it -- so it is
            # rethrown into the awaiting body. No staged exception and a done
            # frame means the generator caught the throw and returned (or was
            # already finished): StopAsyncIteration, as `anext` raises on
            # exhaustion. Otherwise it yielded from its handler and the
            # yielded word is the result.
            f"static int64_t {base}_vt_athrow_result (void *__fp) {{",
            f"    {handle_t} __h = {handle_t}::from_address(__fp);",
            f"    {promise} &__p = __h.promise();",
            f"    if (__p.exc_pending) {{ __p.exc_pending = false; throw __p.exc; }}",
            f"    if (__p.closed || __h.done()) {{ throw _MojoCppExc{{ (int64_t){gen._exc_type_id('StopAsyncIteration')}, nullptr, nullptr }}; }}",
            f"    return (int64_t)__p.current_value;",
            f"}}",
            f"static const MojoAgenVt {base}_vt = {{ &{base}_vt_arm, &{base}_vt_result, &{base}_vt_destroy, &{base}_vt_arm_close, &{base}_vt_close_result, &{base}_vt_arm_throw, &{base}_vt_athrow_result }};",
            # `{base}_start`: the value constructor, C-ABI so a consumer in
            # any translation unit (or the C side of this one) can call it.
            # The coroutine is created suspended (initial_suspend), so nothing
            # of the body runs until the first `anext`.
            f'extern "C" int64_t {base}_start ({_gen_sig_params_str}) {{',
            f"    {task} __t = {impl} ({_agen_args});",
            f"    return (int64_t)(intptr_t)mojo_agen_new(&{base}_vt, __t.h.address());",
            f"}}",
        ]
    return '\n'.join(render_lines(lines)), value_ctype, base, param_ctypes
