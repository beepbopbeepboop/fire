"""Overloaded free functions on the formal path: one name per overload, and the
call-site selection that says which one a call means.

`doc/ABI.md` ("Functions and methods") gives every overload of a free function
its own symbol — the base name plus `overload_suffix_for`'s hash of the C
parameter types — and until 2026-12-21 the formal path published none of them,
because a manifest and a call site carry a NAME and two overloads share one.
This module supplies the missing name. Both sides of a boundary compute it with
the same function over the same declaration (`reflect.overload_rows`, read from
the DEFINING module's source), so the library's export row and the importer's
rewritten callee cannot disagree:

  * the defining library's concrete overloads are renamed apart
    (`select_in_module`), and `formal/build.py::_export_entries` publishes
    the public ones under those names;
  * an importer's `f(…)` is rewritten to the name of the ONE overload it
    selects, together with an import of that name from the module that declares
    it (`rewrite_imported_calls`), so everything downstream — the alias table,
    the declaration reader, the bind audit — sees an ordinary import of an
    ordinary function.

**The selection is exact or it is not made** (`_Resolver.select`). An overload is
chosen when the call's shape (argument count, keywords, literal kinds) fits no
other, or when it is the closest: on every argument it is declared like each
other candidate or matches the argument's known type exactly where that one does
not (`_closer`). Anything else leaves the callee spelled as the source spelled
it and records why (`OVERLOAD_WHY`), and since no library publishes the bare name
of an overloaded function the call is then refused rather than bound to a
neighbour.

An overload whose own node says no single body exists for it — bracket
parameters, a `*rest`, a `Some[…]` parameter — is not named here at all: each
instantiation is its symbol, and `formal/monomorph.py` publishes those.
"""

import os
import functools
import re

import fire_compiler as F
from formal import template_overloads as TO

#: Attribute a callee node carries when its call could not be given one
#: overload: the sentence the refusal prints.
OVERLOAD_WHY = "_overload_why"

_UNKNOWN = None


# ── the names ──────────────────────────────────────────────────────────────


def is_concrete(fn) -> bool:
    """`fn` is one body with one symbol: no bracket parameters, not variadic
    (`*rest` or `**kwargs`), not existential.

    Narrower than `monomorph._instantiation_dependent_shape`, which also counts
    a parameter written unbound (`num: Scalar`). That one asks whether a body
    nobody demands may be left out. Such a function does have an original body,
    compiled once under its own name, and that is what a call here selects."""
    from formal import monomorph as MM            # lazy — pulls the middle tier
    params = getattr(fn, "params", None) or []
    return (not getattr(fn, "comptime_params", None)
            and not any(str(p[0]).startswith("*")
                        or MM.annotation_is_existential(p[1]) for p in params))


_ROWS: dict = {}


class _Rows:
    """What one module's source says about its overloaded free functions."""

    __slots__ = ("names", "groups", "published")

    def __init__(self, stmts):
        import reflect                              # lazy — pulls the backend
        self.names: dict = {}       # (base, signature key) -> name of overload
        self.groups: dict = {}      # base -> [FunctionDef, …], every overload
        self.published: set = set()  # overload names a library exports
        for base, defs, rows in reflect.overload_rows(stmts, is_concrete):
            self.groups[base] = defs
            for fn, name, published in rows:
                self.names[(base, _key(fn))] = name
                if published:
                    self.published.add(name)

    def name_of(self, fn):
        """The overload name of `fn`, or None when it is not a concrete one."""
        return self.names.get((fn.name, _key(fn)))


def _key(fn):
    from mojo.backend_gimple.emit_funcs import dup_def_signature_key
    return repr(dup_def_signature_key(fn))


def rows_for(path: str) -> _Rows:
    """`_Rows` for the module at `path`, once per (path, content)."""
    from formal import imports as I               # lazy — cycle
    from formal import model as M
    stmts = I.module_statements(path)
    key = (os.path.abspath(path), I.module_statements_digest(path))
    hit = _ROWS.get(key)
    if hit is None:
        hit = _ROWS[key] = _Rows(stmts)
    return hit


def boundary_overloaded_names(path: str) -> set:
    """The overloaded names of which `path`'s library publishes at least one
    overload — names an import edge can bind a symbol through."""
    rows = rows_for(path)
    return {base for (base, _k), name in rows.names.items()
            if name in rows.published}


_CANONICAL: dict = {}


def canonical_statements(path: str) -> list:
    """`module_statements(path)` with overload selection done: the module's
    concrete overloads under their own names, its calls naming the overload
    they select, and an import for each one that is another module's.

    The same list when no overload is involved. Otherwise a copy, since the
    memoised parse is shared with every reader in the process."""
    from formal import imports as I               # lazy — cycle
    from formal import model as M
    stmts = I.module_statements(path)
    key = (os.path.abspath(path), I.module_statements_digest(path))
    hit = _CANONICAL.get(key)
    if hit is None:
        rows = rows_for(path)
        resolver = _Resolver(path, own=rows)
        hit = stmts
        if rows.names or resolver.imported or resolver.templated():
            hit = M.copy_nodes(stmts)
            _rename_definitions(hit, rows)
            _rename_value_templates(hit, resolver)
            resolver.rewrite(hit, hit)
        _CANONICAL[key] = hit
    return hit


def _rename_definitions(stmts, rows) -> None:
    """Give each concrete overload its name. One overload written twice keeps
    its LAST definition, the one `reflect.overload_rows` names."""
    seen = set()
    for i in range(len(stmts) - 1, -1, -1):
        st = stmts[i]
        name = rows.name_of(st) if isinstance(st, F.FunctionDef) else None
        if name is None:
            continue
        if name in seen:
            del stmts[i]
            continue
        seen.add(name)
        st.name = name


def _rename_value_templates(stmts, resolver) -> None:
    """Give each value template that shares its name with another template a
    name of its own: a value specialization is not instantiated, so the image
    needs one definition per name."""
    for i, st in enumerate(stmts):
        if not isinstance(st, F.FunctionDef):
            continue
        for n, decl in enumerate(resolver.template_group(st.name)[1]):
            if decl.value_only() and TO.key(st) == TO.key(decl.fn):
                st.name = _value_template_name(st.name, n)


def _value_template_name(base, index) -> str:
    return f"{base}__vt{index + 1}"


# ── the two rewrites ───────────────────────────────────────────────────────


def select_in_module(stmts, path, module_path, refuse=False,
                     leave_out=False, resolver=None) -> None:
    """Name overloads apart in one source of the library for `module_path`, in
    place: `path` itself, or a template body published beside it. Idempotent,
    because a renamed definition and a rewritten call match no overload.

    With `leave_out` a function whose call selects none is marked as one the
    library is built without (`formal/uncompiled.py`) instead of raising."""
    rows = rows_for(module_path)
    resolver = resolver or _Resolver(module_path, own=rows)
    if rows.groups or resolver.imported or resolver.templated():
        if path == module_path:
            _rename_definitions(stmts, rows)
            _rename_value_templates(stmts, resolver)
        resolver.rewrite(stmts, stmts, refuse=refuse, leave_out=leave_out)



def canonicalize_library(source_paths, statements, prefixes, parse,
                         leave_out=False) -> dict:
    """`{source: statements}` for a library build, with overloads named apart.

    Every concrete overload a source declares is renamed to its own name and
    each call that selects one is rewritten to it, whether the overload is this
    module's or an imported one. Sources that share a module prefix are one
    module — the instantiated template bodies `formal/imports.py` publishes
    beside the module that declares them — so a body written out as an extra
    source resolves its calls in the declaring module's scope.

    `statements` is returned unchanged for a source with nothing to do, and a
    source it does not carry is parsed fresh: the rewrite edits in place, and
    the memoised parse is not this function's to edit.
    """
    statements = dict(statements or {})
    from formal import imports as I               # lazy — cycle
    home: dict = {}
    for path in source_paths:
        home.setdefault((prefixes or {}).get(path, path), path)
    # One per module, not per source: `std.simd` has 300 instantiated bodies.
    resolvers = {main: _Resolver(main, own=rows_for(main))
                 for main in home.values()}
    for path in source_paths:
        main = home[(prefixes or {}).get(path, path)]
        rows, resolver = rows_for(main), resolvers[main]
        if not (rows.groups or resolver.imported or resolver.templated()):
            continue
        stmts = statements.get(path)
        if stmts is None:
            stmts = parse(I.module_source_text(path), filename=path)
        select_in_module(stmts, path, main, refuse=True, leave_out=leave_out,
                         resolver=resolver)
        statements[path] = stmts
    return statements


def rewrite_imported_calls(source_path: str, stmts: list) -> None:
    """Point `stmts`' calls to imported overloaded functions at the overload
    each one selects, in place.

    The executable's half. Its OWN overloads are left alone: one image keeps
    one body per name on this path (`arm64_codegen`'s `_entry_labels` note), a
    rule that is not about the boundary."""
    from formal.arm64_codegen import CodegenError
    from formal.imports import ImportBuildError
    resolver = _Resolver(source_path, own=None)
    if resolver.imported or resolver.templated():
        _rename_value_templates(stmts, resolver)
        try:
            resolver.rewrite(stmts, stmts, refuse=True)
        except CodegenError as e:
            raise ImportBuildError(str(e)) from None


# ── selection ──────────────────────────────────────────────────────────────


#: Literal node -> the type it materializes to, and the family it belongs to.
_LITERALS = {
    "IntLiteral": ("Int", "number"),
    "FloatLiteral": ("Float64", "number"),
    "BoolLiteral": ("Bool", "number"),
    "StringLiteral": ("StringLiteral", "string"),
}

_STRINGS = frozenset({"String", "StringLiteral", "StringSlice", "StaticString"})


def _strip(text) -> str:
    return re.sub(r"\s+", "", text) if isinstance(text, str) else ""


def _normal(text) -> str:
    """One spelling per type: the scalar aliases and `SIMD[d, 1]` decompose to
    `Scalar[DType.d]`, so `Byte`, `UInt8` and `Scalar[.uint8]` are one type."""
    from formal import monomorph as MM            # lazy — pulls the middle tier
    t = _strip(text)
    if t in MM._SCALAR_ALIAS_DTYPES:
        return f"Scalar[{MM._SCALAR_ALIAS_DTYPES[t]}]"
    m = re.match(r"^(?:Scalar\[([^\[\],]+)\]|SIMD\[([^\[\],]+),1\])$", t)
    if m:
        d = m.group(1) or m.group(2)
        return f"Scalar[{'DType' + d if d.startswith('.') else d}]"
    return t


def _family(text) -> str:
    """"number", "string" or "" (anything else) — the two families of builtin
    scalars no implicit conversion crosses between."""
    t = _normal(text)
    if t.startswith("Scalar[") or t == "Bool":
        return "number"
    return "string" if t.split("[", 1)[0] in _STRINGS else ""


class _Type:
    """A declared type: its text, and the module whose scope the text is in."""

    __slots__ = ("text", "path")

    def __init__(self, text, path):
        self.text, self.path = text, path


class _Resolver:
    """Selects overloads for the calls of ONE module's scope.

    `own` is that module's `_Rows` on the library path and None on the
    executable's; `imported` maps a local callee spelling (`f`, `g` for
    `f as g`, `m.f` for `import m`) to `(declaring module's path, its base
    name)` for every imported name the declaring module overloads."""

    def __init__(self, path: str, own):
        from formal import imports as I           # lazy — cycle
        self.path = path
        self.own = own
        self.stmts = I.module_statements(path)
        self.imported: dict = {}
        self.functions = {st.name: st for st in self.stmts
                          if isinstance(st, F.FunctionDef)}
        self.overloaded_here = {
            n for n in self.functions
            if sum(1 for s in self.stmts if isinstance(s, F.FunctionDef)
                   and s.name == n) > 1}
        self._returns: dict = {}      # id(call) -> _Type of a selected call
        self._templates: dict = {}    # spelling -> (path, [Decl, …])
        self._bracket_names: dict = {}   # enclosing bracket parameters
        self._declared_here: set = set()  # types of the statements rewritten
        self._modules: dict = {}      # path -> template_overloads.Module
        self._bindings = I.imported_bindings(self.stmts)
        for local, (module, name) in self._bindings.items():
            self._bind(local, module, name)
        for local, module in I.imported_module_bindings(self.stmts).items():
            dep = self._resolve(module)
            if dep is None:
                continue
            for name in self._names_of(dep):
                self._bind(f"{local}.{name}", module, name)
        for module in I.star_imported_modules(self.stmts):
            dep = self._resolve(module)
            for name in (self._names_of(dep) if dep else ()):
                if (name not in self._bindings and name not in self.functions
                        and not name.startswith("_")):
                    self._bind(name, module, name)

    def templated(self) -> bool:
        """This module or one it imports from declares two templates of one
        name, so a bracketed call may need telling which it means."""
        return any(
            len(self.template_group(name)[1]) > 1
            for name in [*self.functions, *self._bindings])

    def template_group(self, spelled) -> tuple:
        """`(path, declarations)` of the templates a callee spelled `spelled`
        can mean."""
        from formal import imports as I
        hit = self._templates.get(spelled)
        if hit is None:
            path, name = self.path, spelled
            if spelled not in self.functions:
                module, _, name = spelled.rpartition(".")
                if not module:
                    module, name = self._bindings.get(spelled, (None, None))
                else:
                    module = I.imported_module_bindings(self.stmts).get(module)
                found = module and self.definer(module, name, self.path)
                path, name = found if found else (None, name)
            decls = TO.declarations(I.module_source_text(path), name) \
                if path else []
            hit = self._templates[spelled] = (path, decls)
        return hit

    def _resolve(self, module, relative_to=None):
        from formal import imports as I
        base = relative_to or self.path
        return I.resolve_module_path(module, relative_to=base,
                                     project_root=self.path)

    @staticmethod
    def _names_of(dep) -> set:
        """Names a module can hand over that may be overloaded: its own
        overloads and whatever it re-exports."""
        from formal import imports as I
        return set(rows_for(dep).groups) | set(
            I.imported_bound_names(I.module_statements(dep)))

    def _bind(self, local, module, name):
        found = self.definer(module, name, self.path)
        if found is None:
            return
        path, base = found
        if base in rows_for(path).groups:
            self.imported.setdefault(local, (path, base))

    def definer(self, module, name, relative_to):
        """`(path, name there)` of the module that DECLARES what `module` calls
        `name`, following re-exports, or None."""
        from formal import imports as I
        return I.declaring_module(module, name, relative_to, self.path)

    # ── types ──

    def _same_type(self, arg: _Type, param: _Type) -> bool:
        """The two spellings are one type. A nominal type is one type only if
        both scopes reach the same declaration: an importer's own `struct A`
        is not the library's `A`."""
        if _normal(arg.text) != _normal(param.text):
            return False
        if arg.path == param.path:
            return True
        for word in set(re.findall(r"[A-Za-z_]\w*", _strip(arg.text))):
            a = self._nominal(word, arg.path)
            b = self._nominal(word, param.path)
            if a != b and (a and b or a == arg.path or b == param.path):
                return False
        return True

    def _nominal(self, word, path):
        """The path of the module declaring type `word` as seen from `path`, or
        "" for a name that scope neither declares nor imports (the prelude)."""
        from formal import imports as I
        stmts = I.module_statements(path)
        if any(isinstance(s, (F.StructDef, F.TraitDef)) and s.name == word
               for s in stmts):
            return path
        target = I.imported_bindings(stmts).get(word)
        if target is None:
            return ""
        found = self.definer(target[0], target[1], path)
        return found[0] if found else ""

    def _function_return(self, name):
        """The declared `->` of the one function `name` means here, or None."""
        from formal import imports as I
        fn, path = self.functions.get(name), self.path
        if fn is None:
            target = self._bindings.get(name)
            found = target and self.definer(target[0], target[1], self.path)
            if not found:
                return _UNKNOWN
            path = found[0]
            defs = [s for s in I.module_statements(path)
                    if isinstance(s, F.FunctionDef) and s.name == found[1]]
            if len(defs) != 1:
                return _UNKNOWN
            fn = defs[0]
        elif name in self.overloaded_here:
            return _UNKNOWN
        ret = getattr(fn, "return_type", None)
        if not is_concrete(fn) or not isinstance(ret, str) or not ret.strip():
            return _UNKNOWN
        return _Type(ret, path)

    def type_of(self, expr, scope):
        """The type of an argument, or None when no declaration states it."""
        kind = type(expr).__name__
        if kind in _LITERALS:
            return _Type(_LITERALS[kind][0], self.path)
        if isinstance(expr, F.IdentExpr):
            return scope.type_of(expr.name)
        if isinstance(expr, F.CallExpr):
            if id(expr) in self._returns:
                return self._returns[id(expr)]
            callee = expr.func
            if isinstance(callee, F.SubscriptExpr):
                return self._cast_type(callee, scope)
            if not isinstance(callee, F.IdentExpr) or scope.binds(callee.name):
                return _UNKNOWN
            name = callee.name
            if _family(name) == "number" or name == "String":
                return _Type(name, self.path)
            if name == "len" and name not in self.functions \
                    and name not in self._bindings:
                return _Type("Int", self.path)      # every `len` returns it
            if self._nominal(name, self.path):
                # A constructor of a struct with no bracket parameters. One
                # with them has a type the bare name does not spell.
                return _Type(name, self.path) \
                    if not self._is_parametric(name) else _UNKNOWN
            return self._function_return(name)
        if isinstance(expr, F.MemberExpr):
            return self._field_type(expr, scope)
        if isinstance(expr, F.UnaryOp) and expr.op in ("^", "-", "+"):
            return self.type_of(expr.operand, scope)
        if isinstance(expr, F.UnaryOp) and expr.op == "not":
            return _Type("Bool", self.path)
        if isinstance(expr, F.BinaryOp):
            left = self.type_of(expr.left, scope)
            right = self.type_of(expr.right, scope)
            # Only same-typed arithmetic on builtin scalars, where the result
            # type is the operands' — `monomorph._declared_type_of_expr`'s rule.
            if (left and right and _family(left.text) == "number"
                    and self._same_type(left, right)):
                if expr.op in ("==", "!=", "<", "<=", ">", ">="):
                    return _Type("Bool", self.path)
                if expr.op in ("+", "-", "*", "&", "|", "^"):
                    return left
        return _UNKNOWN

    def _cast_type(self, callee, scope):
        """`x.cast[.int8]()` on a scalar is a scalar of the dtype it names."""
        if not isinstance(callee.obj, F.MemberExpr) \
                or callee.obj.member != "cast":
            return _UNKNOWN
        value = self.type_of(callee.obj.obj, scope)
        if value is None or not _normal(value.text).startswith("Scalar["):
            return _UNKNOWN
        index = callee.index
        dtype = f"DType.{index.path}" if isinstance(index, F.DottedLiteral) \
            else _chain(index)
        return _Type(f"Scalar[{dtype}]", self.path) if dtype else _UNKNOWN

    def _field_type(self, expr, scope):
        """The declared type of `value.field`. A parametric struct's field is
        read through `self` only: elsewhere its annotation is in terms of
        parameters the value's type has already bound."""
        from formal import imports as I
        owner = self.type_of(expr.obj, scope)
        if owner is None:
            return _UNKNOWN
        path = self._nominal(_strip(owner.text), owner.path)
        through_self = isinstance(expr.obj, F.IdentExpr) \
            and expr.obj.name == "self"
        if not path or (self._is_parametric(owner.text, owner.path)
                        and not through_self):
            return _UNKNOWN
        for st in I.module_statements(path):
            if isinstance(st, F.StructDef) and st.name == _strip(owner.text):
                for field in st.fields or []:
                    if isinstance(field, F.VarDecl) \
                            and field.name == expr.member \
                            and _strip(field.type_ann):
                        return _Type(field.type_ann, path)
        return _UNKNOWN

    def _is_parametric(self, name, scope_path=None) -> bool:
        from formal import imports as I
        from formal import monomorph as MM
        path = self._nominal(name, scope_path or self.path)
        return name in MM.template_struct_names(I.module_source_text(path))

    # ── the call ──

    @staticmethod
    def _bind_arguments(fn, call):
        """`[(argument, annotation), …]` if the call's shape fits `fn`."""
        params = [p for p in (getattr(fn, "params", None) or [])]
        kwonly = set(getattr(fn, "kwonly", None) or ())
        defaults = getattr(fn, "param_has_default", None) or {}
        rest = next((p for p in params if p[0].startswith("*")
                     and not p[0].startswith("**")), None)
        kwrest = any(p[0].startswith("**") for p in params)
        named = [p for p in params if not p[0].startswith("*")]
        positional = [p for p in named if p[0] not in kwonly]
        if rest is not None:
            cut = params.index(rest)
            positional = [p for p in positional if params.index(p) < cut]
        args = list(call.args or [])
        if len(args) > len(positional) and rest is None:
            return None
        bound = {p[0]: (a, p[1]) for p, a in zip(positional, args)}
        pairs = list(bound.values()) + [
            (a, rest[1]) for a in args[len(positional):]]
        by_name = {p[0]: p for p in named}
        for key, value in (call.kwargs or []):
            if key in by_name and key not in bound:
                bound[key] = (value, by_name[key][1])
                pairs.append(bound[key])
            elif key in bound or not kwrest:
                return None
        if any(p[0] not in bound and not defaults.get(p[0]) for p in named):
            return None
        return pairs

    @staticmethod
    def _parameters_inferable(fn) -> bool:
        """A bare call can reach the template `fn`: every bracket parameter is
        defaulted or named by a runtime parameter's annotation. A required
        `[subarch: StaticString]` on `f()` has nothing to be inferred from."""
        if getattr(fn, "variadic_bracket_params", None):
            return True
        annotations = " ".join(str(p[1]) for p in (fn.params or []))
        defaults = getattr(fn, "comptime_param_defaults", None) or {}
        for param in (getattr(fn, "comptime_params", None) or ()):
            name = re.match(r"\W*(\w*)", str(param)).group(1)
            if name and name not in defaults and not re.search(
                    rf"\b{re.escape(name)}\b", annotations):
                return False
        return True

    def select(self, defs, path, call, scope):
        """`(definition, None)`, `(None, why)`, or `(None, None)` when only
        templates fit and the choice is `formal/monomorph.py`'s to make."""
        if any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
               for a in (call.args or [])):
            return None, ("the call spreads its arguments, so how many it "
                          "passes is not in the source")
        fits = []
        for fn in defs:
            pairs = self._bind_arguments(fn, call)
            if pairs is None or not self._parameters_inferable(fn):
                continue
            matches = {id(arg): (self._match(arg, _Type(ann, path), scope),
                                 _normal(ann)) for arg, ann in pairs}
            if "never" not in [how for how, _t in matches.values()]:
                fits.append((fn, matches))
        # Of two overloads that take the arguments alike, the one without a
        # `*rest` is the closer (the manual's second overload-resolution rule).
        fits = [(fn, m) for fn, m in fits if not (_is_variadic(fn) and any(
            not _is_variadic(other) and _types(m) == _types(o)
            for other, o in fits))]
        if not fits:
            return None, "no overload takes the arguments this call passes"
        if not any(is_concrete(fn) for fn, _m in fits):
            return None, None
        best = [fn for fn, m in fits if is_concrete(fn) and all(
            other is fn or _closer(m, o, is_concrete(other))
            for other, o in fits)]
        if len(best) == 1:
            return best[0], None
        fits = [fn for fn, _m in fits]
        return None, (
            f"{len(fits)} overloads fit this call and the types of its "
            f"arguments do not single one out ("
            + "; ".join(_signature(fn) for fn in fits[:4])
            + (" …" if len(fits) > 4 else "")
            + "), so binding either would be a guess. Annotate the argument "
              "with one overload's exact parameter type")

    def _match(self, arg, param, scope) -> str:
        """How `arg` meets a parameter declared `param`: "equal", "literal" (a
        literal at the type it materializes to), "maybe" (unknown, or an
        implicit conversion this path does not read), or "never"."""
        known = self.type_of(arg, scope)
        if known is None or not _strip(param.text):
            return "maybe"
        want, literal = _strip(param.text), type(arg).__name__
        if literal in _LITERALS:
            if want == literal:
                return "equal"
        elif want in ("IntLiteral", "FloatLiteral", "StringLiteral"):
            # Only a literal has a literal's type.
            return "equal" if _strip(known.text) == want else "never"
        if {_family(known.text), _family(want)} == {"number", "string"}:
            return "never"
        if want == "Scalar" and _normal(known.text).startswith("Scalar["):
            return "equal"
        # `Ptr[...]` and `Span[_]` leave every parameter unbound, so any `Ptr`
        # is one.
        open_head = re.match(r"^(\w+)\[(?:\.\.\.|_)\]$", want)
        if open_head:
            head = _Type(_strip(known.text).split("[", 1)[0], known.path)
            param = _Type(open_head.group(1), param.path)
            return "equal" if self._same_type(head, param) else "maybe"
        if not self._same_type(known, param):
            return "maybe"
        return "literal" if literal in _LITERALS else "equal"

    # ── the walk ──

    def rewrite(self, stmts, sink, refuse=False, leave_out=False):
        """Rewrite every call in `stmts`; imports the rewrite needs are added
        to `sink` (the same list, or a throwaway)."""
        self._added: dict = {}
        # Instantiated structs exist only in the statements being rewritten.
        self._declared_here = {
            st.name for st in stmts
            if isinstance(st, (F.StructDef, F.TraitDef))}
        self._refuse = refuse
        self._leave_out = leave_out
        self._body = None               # the outermost function being visited
        self._generic = 0
        self._visit(stmts, _Scope(self, stmts, None, module=True), None)
        if self._added:
            at = max((i + 1 for i, s in enumerate(sink)
                      if isinstance(s, (F.ImportStmt, F.FromImportStmt))),
                     default=0)
            sink[at:at] = [
                F.FromImportStmt(module=module, names=[
                    (name, None if local == name else local)])
                for local, (module, name, _path) in self._added.items()]

    def _visit(self, node, scope, fn):
        if isinstance(node, (list, tuple)):
            for x in node:
                self._visit(x, scope, fn)
            return
        if isinstance(node, dict):
            for x in node.values():
                self._visit(x, scope, fn)
            return
        if not hasattr(node, "__dataclass_fields__"):
            return
        inner = scope
        if isinstance(node, F.FunctionDef):
            # Decorators belong to the enclosing scope.
            self._visit(node.decorators, scope, fn)
            # A template's own body is compiled per instantiation, and each
            # instantiated body comes through here again with its types known.
            generic = not is_concrete(node)
            self._generic += generic
            names, self._bracket_names = self._bracket_names, {
                **self._bracket_names, **self._bracket_kinds(node)}
            # A default's names are resolved in the enclosing scope, but the
            # function's own bracket parameters are in scope there too
            # (`alignment: Int = align_of[type]()`).
            self._visit(node.param_defaults, scope, fn)
            outer, self._body = self._body, self._body or node
            self._visit(node.body, _Scope(self, node.body, scope,
                                          params=node.params), node)
            self._bracket_names = names
            self._generic -= generic
            self._body = outer
            return
        if isinstance(node, F.StructDef):
            inner = _Scope(self, [], scope, params=[("self", node.name)])
        elif isinstance(node, F.LambdaExpr):
            inner = _Scope(self, [], scope, params=[
                (p if isinstance(p, (list, tuple)) else (p, None))
                for p in (node.params or [])])
        generic = isinstance(node, F.StructDef) and bool(node.bracket_params)
        self._generic += generic
        names = self._bracket_names
        if isinstance(node, F.StructDef):
            self._bracket_names = {**names, **self._struct_bracket_kinds(node)}
        for name in node.__dataclass_fields__:
            self._visit(getattr(node, name), inner, fn)
        self._bracket_names = names
        self._generic -= generic
        if isinstance(node, F.CallExpr):
            self._call(node, scope, fn)

    def _call(self, call, scope, fn):
        callee = call.func
        bracketed = isinstance(callee, F.SubscriptExpr)
        spelled = _chain(callee.obj if bracketed else callee)
        if not spelled or scope.binds(spelled.split(".", 1)[0]):
            return
        if bracketed and len(self.template_group(spelled)[1]) > 1:
            self._bracketed_template(spelled, call, scope, fn)
            return
        own = (self.own is not None and "." not in spelled
               and spelled in self.own.groups)
        if own:
            rows, path, base = self.own, self.path, spelled
        elif spelled in self.imported and spelled not in self.functions:
            path, base = self.imported[spelled]
            rows = rows_for(path)
        else:
            return
        if bracketed:
            self._template_call(rows.groups[base], path, call, scope, fn)
            return
        chosen, why = self.select(rows.groups[base], path, call, scope)
        if chosen is None:
            if why is None:
                self._template_call(rows.groups[base], path, call, scope, fn)
                return
            setattr(callee, OVERLOAD_WHY, why)
            if own and self._refuse and not self._generic:
                self._refuse_own(base, why, fn)
            return
        name = rows.names[(base, _key(chosen))]
        if isinstance(chosen.return_type, str) and chosen.return_type.strip():
            self._returns[id(call)] = _Type(chosen.return_type, path)
        if own:
            callee.name = name
            return
        if name not in rows.published:
            setattr(callee, OVERLOAD_WHY, (
                f"the overload it selects ({_signature(chosen)}) has no symbol "
                f"of its own: another overload has the same C parameter types, "
                f"or the name is private or a C library's"))
            return
        call.func = F.IdentExpr(self._import(name, path, spelled),
                                line=getattr(callee, "line", 0),
                                col=getattr(callee, "col", 0))

    def _template_call(self, defs, path, call, scope, fn):
        """A call that means one of `defs`' templates.

        `formal/monomorph.py` instantiates a template by NAME, and the body it
        takes for an overloaded one is the first
        (`monomorph._fn_template_source`). A call whose arguments the first
        cannot take means another one, and is refused: it built, and ran the
        first template's body, before this was asked.

        A call that fits the first AND another is left as it was. Deciding it
        needs the bracket parameters' kinds and constraints (`size_of[T]()`
        beside `size_of[dtype]()`), which this resolver does not read."""
        templates = [d for d in defs if not is_concrete(d)]
        if len(templates) < 2 or not self._refuse or self._generic:
            return
        first = templates[0]
        if isinstance(call.func, F.SubscriptExpr):
            # Brackets can only be written to a template that declares some.
            templates = [d for d in templates
                         if getattr(d, "comptime_params", None)]
        fits = []
        for d in templates:
            pairs = self._bind_arguments(d, call)
            if pairs is not None and "never" not in [
                    self._match(arg, _Type(ann, path), scope)
                    for arg, ann in pairs]:
                fits.append(d)
        if any(d is first for d in fits):
            return
        self._refused(
            (f"{fn.name}: " if fn is not None else "")
            + f"`{first.name}` is an overloaded template ("
            + "; ".join(_signature(d) for d in templates[:4])
            + ") and this call "
            + ("fits none of them" if not fits else
               "means " + " or ".join(_signature(d) for d in fits))
            + ". An instantiation is compiled by the template's name, and that "
              f"name's body here is the first one's ({_signature(first)}), so "
              "the call would run a body it did not ask for")

    def _module(self, path):
        from formal import imports as I
        hit = self._modules.get(path)
        if hit is None:
            hit = self._modules[path] = TO.Module(I.module_statements(path))
            hit.elsewhere = functools.partial(self._kind_elsewhere, path=path)
            hit.declared_elsewhere = functools.partial(
                self._struct_elsewhere, path=path)
        return hit

    def _struct_elsewhere(self, name, path):
        """`(module, name there)` of the struct the module at `path` imports as
        `name`, or None."""
        from formal import imports as I
        target = I.imported_bindings(I.module_statements(path)).get(name)
        found = target and self.definer(target[0], target[1], path)
        if not found:
            return None
        module = self._module(found[0])
        return (module, found[1]) if found[1] in module.structs else None

    def _kind_elsewhere(self, name, path, seen=()) -> str:
        """The kind of a bracket argument `name` that the module at `path`
        neither declares as a type nor as a constant.

        An imported name answers for its declaration. A name nothing declares
        or imports is a type: a value a bracket can name is a `comptime`
        constant or a value parameter, and both are declared; what is left is
        a prelude type (`Byte`) or the name an instantiation gave one."""
        from formal import imports as I
        if name in self._declared_here:
            return "type"
        target = I.imported_bindings(I.module_statements(path)).get(name)
        if target is None:
            return "type"
        found = self.definer(target[0], target[1], path)
        if not found or found in seen:
            return ""
        for st in I.module_statements(found[0]):
            if isinstance(st, (F.StructDef, F.TraitDef)) and st.name == found[1]:
                return "type"
            if isinstance(st, F.ComptimeVarStmt) and st.target == found[1]:
                literal = TO.Module([st]).constants[found[1]]
                if literal or not isinstance(st.value, F.IdentExpr):
                    return literal
                alias = st.value.name
                there = TO.Module(I.module_statements(found[0]))
                there.elsewhere = functools.partial(
                    self._kind_elsewhere, path=found[0],
                    seen=(*seen, found))
                return there.argument_kind(alias, {})
        return ""

    def _bracket_kinds(self, fn) -> dict:
        """`{name: kind of value or "type"}` for `fn`'s bracket parameters and
        the literal comptime constants it declares."""
        from formal import model as M            # lazy — cycle
        annotations = getattr(fn, "comptime_param_annotations", None) or {}
        module = self._module(self.path)
        out = TO.Module(list(M.iter_nodes(fn.body))).constants
        for n in (getattr(fn, "comptime_params", None) or ()):
            out[str(n).lstrip("*")] = module.bound_kind(
                str(annotations.get(n, "")))
        return out

    def _struct_bracket_kinds(self, struct) -> dict:
        """The bracket parameters of a generic struct, as `_bracket_kinds`."""
        module = self._module(self.path)
        return {str(name).lstrip("*"): module.bound_kind(str(ann or ""))
                for name, ann, _default in struct.bracket_param_info or []}

    def _bracketed_template(self, spelled, call, scope, fn):
        """`name[…](…)` where `name` has several templates: check it means one,
        and name that one when a value specialization is what binds it."""
        from formal import monomorph as MM            # lazy — pulls the middle tier
        path, decls = self.template_group(spelled)
        args = MM._bracket_all_args(call.func)
        module, names = self._module(path), self._bracket_names
        fitting = set()
        for i, d in enumerate(decls):
            pairs = self._bind_arguments(d.fn, call)
            if pairs is not None and "never" not in [
                    self._match(arg, _Type(ann, path), scope)
                    for arg, ann in pairs]:
                fitting.add(i)
        chosen, rivals = TO.select(decls, args, module, names, among=fitting)
        said = (f"{fn.name}: " if fn is not None else "") + (
            f"`{spelled}[{', '.join(args)}]` ")
        listed = "; ".join(
            f"[{', '.join(f'{n}: {b}' for n, b, _v in d.params)}]"
            + _signature(d.fn)[len(d.fn.name):] for d in decls[:4])
        why = None
        unknown = TO.undecided([decls[i] for i in sorted(fitting)], args,
                               module, names)
        if unknown:
            why = (f"could mean any of the overloaded templates ({listed}): "
                   f"nothing here says whether `{unknown}` is a type or a value")
        elif chosen is None:
            why = f"fits none of the overloaded templates of that name ({listed})"
        elif rivals:
            why = (f"is ambiguous between overloaded templates ({listed}): "
                   f"each takes it, and neither is more specific")
        elif decls[chosen].value_only():
            callee = call.func.obj
            if isinstance(callee, F.IdentExpr) and path == self.path:
                callee.name = _value_template_name(callee.name, chosen)
            return
        else:
            # An instantiation is made from the declaration the brackets alone
            # select (`monomorph._fn_template_source`).
            # `monomorph` sees only the source text, so ask what it sees.
            from formal import imports as I
            made, _r = TO.select(
                decls, args, TO.Module(I.module_statements(path)))
            if made != chosen:
                why = (f"means an overloaded template its brackets do not tell "
                       f"apart from another ({listed}), and the instantiation "
                       f"would be made from the other one")
        if why is not None and self._refuse and not self._generic:
            self._refused(said + why)

    def _refuse_own(self, base, why, fn):
        """A call this module makes to its own overloads, unresolved. Every
        overload is renamed, so there is no body under the bare name to reach
        and leaving the call would bind whatever library publishes it."""
        who = f"{fn.name}: " if fn is not None else ""
        self._refused(
            f"{who}`{base}` is overloaded in this module and this call does "
            f"not select one of its overloads: {why}")

    def _refused(self, why):
        from formal import model as M            # lazy — cycle
        if not self._leave_out or self._body is None:
            raise M.CodegenError(why)
        if not M.is_left_out(self._body):
            M.leave_out(self._body, why)

    def _import(self, name, path, spelled) -> str:
        """The local name `name` of the module at `path` is imported under."""
        for local, (_m, n, p) in self._added.items():
            if n == name and p == path:
                return local
        local, n = name, 2
        while local in self._added or local in self._bindings:
            local, n = f"{name}_{n}", n + 1
        self._added[local] = (self._spelling(path, spelled), name, path)
        return local

    def _spelling(self, path, spelled) -> str:
        """A spelling of the module at `path` that resolves to it from here.

        The absolute identity when it does, since the export tables are keyed
        by it; otherwise what the source wrote, followed to the declaring
        module."""
        from formal import imports as I
        identity = I.own_module_identity(path, self.path)
        dep = identity and self._resolve(identity)
        if dep and os.path.realpath(dep) == os.path.realpath(path):
            return identity
        module, name = self._bindings.get(spelled, (None, None))
        if module is None:
            module, _, name = spelled.rpartition(".")
            module = I.imported_module_bindings(self.stmts).get(module, module)
        return I._reexport_defining_module(
            module, name, _from_path=self.path) or module


def _types(matches) -> dict:
    return {arg: text for arg, (_how, text) in matches.items()}


def _closer(a, b, b_concrete) -> bool:
    """The overload matched as `a` is a better fit than the one matched as `b`:
    no worse on any argument and better on one.

    Two parameters declared alike are a tie whatever the argument is, known or
    not. Otherwise an exact type beats anything short of one. A literal at the
    type it materializes to beats only another CONCRETE overload: it converts to
    its parameter's type and a template takes it as it stands, so which of those
    is closer is not decided here."""
    better = False
    for arg, (how, text) in a.items():
        other_how, other_text = b.get(arg, ("", ""))
        if text == other_text:
            continue
        if how == other_how or other_how == "equal" or not (
                how == "equal" or (how == "literal" and b_concrete)):
            return False
        better = True
    return better


def _is_variadic(fn) -> bool:
    return any(str(p[0]).startswith("*") for p in (fn.params or []))


def _signature(fn) -> str:
    return fn.name + "(" + ", ".join(
        f"{n}: {t}" if _strip(t) else str(n) for n, t in (fn.params or [])) + ")"


def _chain(expr) -> str:
    """`f` or `a.b.f` for a callee made only of names, else ""."""
    if isinstance(expr, F.IdentExpr):
        return expr.name
    if isinstance(expr, F.MemberExpr):
        base = _chain(expr.obj)
        return f"{base}.{expr.member}" if base else ""
    return ""


class _Scope:
    """The names one function (or the module) binds, with their types.

    A name bound more than once has a type only if every binding agrees: two
    blocks may each declare `var x` at different types, and this table does not
    know which block a call is in."""

    def __init__(self, resolver, body, outer, params=(), module=False):
        self.resolver, self.outer, self.module = resolver, outer, module
        self.bindings: dict = {}
        for p in params or ():
            name = str(p[0]).lstrip("*")
            ann = p[1] if len(p) > 1 and not str(p[0]).startswith("*") else None
            self.bindings[name] = [("type", ann)]
        self.declared = set(self.bindings)
        self._collect(body)
        self._busy: set = set()

    def _add(self, name, how):
        self.bindings.setdefault(name, []).append(how)

    def _target(self, target):
        """A binder with no type of its own: a loop variable, `with … as x`."""
        if isinstance(target, str):
            for part in re.findall(r"[A-Za-z_]\w*", target):
                self._add(part, ("type", None))
        elif isinstance(target, F.IdentExpr):
            self._add(target.name, ("type", None))
        elif isinstance(target, (list, tuple)):
            for t in target:
                self._target(t)
        elif isinstance(target, (F.TupleExpr, F.TupleLiteral, F.ListExpr,
                                 F.ListLiteral)):
            self._target(target.elements)

    def _collect(self, node):
        if isinstance(node, (list, tuple)):
            for x in node:
                self._collect(x)
            return
        if not hasattr(node, "__dataclass_fields__"):
            return
        if isinstance(node, (F.FunctionDef, F.StructDef, F.TraitDef)):
            # A module's own functions and structs are not locals that hide an
            # import or an overload set; the resolver has them already.
            if not self.module:
                self._add(node.name, ("type", None))
            return
        if isinstance(node, F.LambdaExpr):
            return
        if isinstance(node, (F.VarDecl, F.ComptimeVarStmt)):
            name = node.name if isinstance(node, F.VarDecl) else node.target
            if isinstance(name, str):
                self._add(name, ("type", node.type_ann)
                          if _strip(node.type_ann) else ("value", node.value))
                self.declared.add(name)
        elif isinstance(node, F.AssignStmt):
            target = node.target
            if isinstance(target, F.IdentExpr):
                if _strip(node.type_ann):
                    self._add(target.name, ("type", node.type_ann))
                    self.declared.add(target.name)
                elif target.name not in self.declared:
                    self._add(target.name, ("value", node.value))
            else:
                self._target(target)
        elif isinstance(node, (F.ForStmt, F.ComptimeForStmt)):
            self._target(node.target)
        elif isinstance(node, F.MultiAssignStmt):
            self._target(node.targets)
        elif isinstance(node, (F.ExceptHandler, F.WalrusExpr)):
            self._target(node.name)
        elif isinstance(node, F.WithStmt):
            for item in node.items or []:
                if isinstance(item, (list, tuple)) and len(item) > 1:
                    self._target(item[1])
        elif isinstance(node, F.Comprehension):
            for gen in node.generators or []:
                self._target(gen[0] if isinstance(gen, (list, tuple))
                             else getattr(gen, "target", None))
        for name in node.__dataclass_fields__:
            self._collect(getattr(node, name))

    def binds(self, name) -> bool:
        """A LOCAL (or module variable) called `name` hides any function."""
        return name in self.bindings or (
            self.outer is not None and self.outer.binds(name))

    def type_of(self, name):
        found = self.bindings.get(name)
        if found is None:
            return self.outer.type_of(name) if self.outer else _UNKNOWN
        if name in self._busy:
            return _UNKNOWN
        self._busy.add(name)
        try:
            types = [
                (_Type(how, self.resolver.path) if _strip(how) else _UNKNOWN)
                if kind == "type" else self.resolver.type_of(how, self)
                for kind, how in found]
        finally:
            self._busy.discard(name)
        first = types[0]
        if first is None or any(
                t is None or not self.resolver._same_type(first, t)
                for t in types[1:]):
            return _UNKNOWN
        return first
