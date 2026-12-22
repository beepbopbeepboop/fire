"""`Optional[T]` for a payload with no spare word: `None` is 0, `Some(v)` is the
address of an immutable 8-byte cell holding `v`.

A formal value is one 64-bit word, and `model.optional_none_word` spells `None`
as a word the payload cannot be. `Int`, `UInt`, `Int64`, `UInt64` and `Float64`
leave no such word, so for them (`model.optional_cell_payload`) the word is a
reference instead. It still travels through fields, parameters, returns and
library boundaries as the one word everything else here does; what changes is
that a payload has to be boxed on the way in and unboxed on the way out.

**It is used only by a program that needs it.** Without it the word is the bare
payload, which is right for a program that never looks for a `None`, and every
program that does look is refused (`model.optional_no_niche_refusal`). So a build
is tried that way first and repeated with cells only if that was the refusal
(`retrying_with_cells`). The choice covers the whole link closure, since the word
crosses library boundaries; a library's file name and manifest record it.

The SEMANTICS are the source language's. In a `.mojo` file an `Optional` is true
when it has a value and is opened by its methods (`std/collections/optional.mojo`).
In a `.py` file the annotation is `int | None`: 0 is false, and an operator
applies to the value itself, where CPython raises `TypeError` for `None`.

That is done HERE, as one rewrite of the AST both backends compile, by calls to
the small functions in `_HELPERS`. A cell is never written after it is built, so
copying the word is copying the `Optional`; like every other block this path
allocates, it is not freed.

**The rewrite is typed and fails closed.** A payload and a cell address are both
plain words, so one missed conversion is a wrong answer nothing downstream can
see. Hence two rules, each a refusal by name:

  * a value reaching an `Optional` slot must be `None`, that same `Optional`, or
    an expression whose DECLARED type is the payload's;
  * an `Optional`-typed expression may stand only where the table in
    `_Unit.rewrite` gives it a meaning. Anywhere else (arithmetic, `print`, a
    container element, a callee this unit cannot name) it is refused, and so is
    a read whose receiver's type is unknown when a visible struct declares a
    field or method of that name as such an `Optional`.

Calls into another library are checked again once the link line exists, by
`check_boundary_calls`: the marks this pass leaves on converted nodes are what
says the caller knew the parameter was a cell.
"""

import copy
import functools
import re

import fire_compiler as F

from formal import model as M

_MARK = "_optional_cell"
_PREFIX = M.OPTIONAL_CELL_PREFIX

_HELPERS = '''\
def _fire_optional_some_{T}(value: {T}) -> UnsafePointer[{T}]:
    var cell: UnsafePointer[{T}] = malloc(8)
    if cell == 0:
        external_call["abort", Int]()
    cell[0] = value
    return cell

def _fire_optional_value_{T}(cell: UnsafePointer[{T}]) -> {T}:
    if cell == 0:
        external_call["abort", Int]()
    return cell[0]

def _fire_optional_or_{T}(cell: UnsafePointer[{T}], default: {T}) -> {T}:
    if cell == 0:
        return default
    return cell[0]

def _fire_optional_true_{T}(cell: UnsafePointer[{T}]) -> Bool:
    if cell == 0:
        return False
    return cell[0] != 0

def _fire_optional_eq_{T}(a: UnsafePointer[{T}], b: UnsafePointer[{T}]) -> Bool:
    if a == 0:
        return b == 0
    if b == 0:
        return False
    return a[0] == b[0]
'''

_INT_FAMILY = frozenset(
    n for n, (width, signed) in M.SCALAR_TYPE_WIDTHS.items()
    if signed is not None and n != "Float64")
_FLOAT_FAMILY = frozenset({"Float64", "float"})
_EQUALITY = ("==", "!=", "is", "is not")
_OPERATORS = ("+", "-", "*", "/", "//", "%", "**", "&", "|", "^", "<<", ">>",
              "<", "<=", ">", ">=")
_ORDERING = ("<", "<=", ">", ">=", "in", "not in")
_NONE = "None"
_NESTED = (F.FunctionDef, F.LambdaExpr, F.StructDef)


def _refuse(why: str):
    from formal.arm64_codegen import CodegenError      # lazy — cycle
    raise CodegenError(
        f"{why}. `None` of this type is the word 0 and a value is the address "
        f"of a cell holding it (formal/optional_cells.py), so a word whose type "
        f"is not known here cannot be told from its address")


def _spell(node) -> str:
    try:
        return M._construction_arg_spelling(node)
    except Exception:                               # a node with no spelling
        return type(node).__name__


def _text(ann):
    """An annotation without its conventions, or None."""
    if not isinstance(ann, str) or not ann.strip():
        return None
    text = ann.strip()
    return "Self" if text == "Self" else M._strip_type_decorations(text, None)


def _cell(ann):
    """The payload when `ann` is an `Optional` held as a cell, else None."""
    payload = M.optional_cell_payload(M.optional_payload_annotation(ann))
    return "Int" if payload == "int" else payload


def _family(ann):
    text = _text(ann)
    if text in _INT_FAMILY:
        return "int"
    return "float" if text in _FLOAT_FAMILY else None


def struct_mentions_cell(st) -> bool:
    """Whether `st`'s fields or constructors use this representation."""
    return any(_cell(getattr(f, "type_ann", None)) for f in st.fields) or any(
        _cell(p[1]) for m in M.struct_methods(st) for p in m.params
        if len(p) > 1)


def _params(fn, bound: bool) -> list:
    """`[(name, annotation)]` a call's positionals fill, receiver dropped."""
    out = [(p[0], p[1] if len(p) > 1 else None) for p in fn.params]
    receiver = M.method_receiver_name(fn)
    if bound and out and receiver and out[0][0] == receiver:
        out = out[1:]
    return out


def _accepts(fn, call, bound: bool) -> bool:
    """`call`'s shape fits `fn`'s parameter list."""
    params = _params(fn, bound)
    if any(n.startswith("*") for n, _a in params):
        return True
    kwonly = set(fn.kwonly or ())
    positional = [n for n, _a in params if n not in kwonly]
    names = {n for n, _a in params}
    given = set(positional[:len(call.args)]) | {k for k, _v in call.kwargs}
    return (len(call.args) <= len(positional)
            and all(k in names for k, _v in call.kwargs)
            and all(n in given or n in fn.param_has_default for n in names))


# ── which representation a build uses ──────────────────────────────────────

_WANTED = re.compile(r"is an `Optional\[(\w+)\]`, and this target has no word")
_BUILDING = [0]


def asks_for_cells(exc) -> bool:
    """Whether `exc` is the refusal that makes the build start again with cells,
    which no library on the way may answer for itself."""
    wanted = _WANTED.search(str(exc))
    return bool(wanted) and not M.optional_cells_published() \
        and M.full_word_payload(wanted.group(1)) is not None


def retrying_with_cells(build):
    """`build`, repeated with cells if the plain word was refused for a `None`.

    Only the outermost build decides: a library or a comptime image built on the
    way belongs to its closure. What a process remembers about finished builds
    is set aside for the second one, which makes different libraries."""
    @functools.wraps(build)
    def run(*args, **kwargs):
        _BUILDING[0] += 1
        try:
            try:
                return build(*args, **kwargs)
            except Exception as e:
                if _BUILDING[0] > 1 or not asks_for_cells(e):
                    raise
            from formal import comptime_runner, imports, monomorph
            tables = (imports._BUILT, imports._REFUSED,
                      comptime_runner._BUILT, comptime_runner._MEMO,
                      monomorph._FAILED_DEMANDS)
            saved = [dict(t) for t in tables]
            for t in tables:
                t.clear()
            M.publish_optional_cells(True)
            try:
                return build(*args, **kwargs)
            finally:
                M.publish_optional_cells(False)
                for t, old in zip(tables, saved):
                    t.clear()
                    t.update(old)
        finally:
            _BUILDING[0] -= 1
    return run


def _full_word(ann) -> bool:
    return M.full_word_payload(M.optional_payload_annotation(ann)) is not None


def library_words(source):
    """What a library's manifest says its full-word `Optional`s are, or None
    when nothing `source` declares has one."""
    if not source:
        return None
    from formal.imports import module_statements
    try:
        stmts = module_statements(source)
    except (OSError, SyntaxError):
        return None
    for node in M.iter_nodes(stmts):
        anns = [getattr(node, "type_ann", None),
                getattr(node, "return_type", None)]
        anns += [p[1] for p in getattr(node, "params", None) or ()
                 if isinstance(p, tuple) and len(p) > 1]
        if any(_full_word(a) for a in anns):
            return "cell" if M.optional_cells_published() else "payload"
    return None


def library_words_refusal(dylib, words):
    """Why a library built the other way cannot be linked here, or None."""
    mine = "cell" if M.optional_cells_published() else "payload"
    if words is None or words == mine:
        return None
    if words == "cell":
        # `retrying_with_cells` reads this as the request it is.
        return f"{dylib}: " + M.optional_no_niche_refusal("Int")
    return (f"{dylib} was built holding `Optional[Int]` as its bare payload, "
            f"and this program needs one that can be `None`: rebuild the "
            f"library together with a use of `None`, or pass its source")


class _Unit:
    """The declarations one compilation unit can see."""

    def __init__(self, functions, structs, stmts, imported, modules,
                 module_functions, python):
        self.python = python
        self.structs = structs
        self.modules = modules
        self.functions: dict = {}
        self.module_functions = module_functions or {}
        lifted = set(M.method_owner_names(list(structs.values())))
        for fn in functions:
            if fn.name not in lifted:
                self.functions.setdefault(fn.name, []).append(fn)
        for name, fn in (imported or {}).items():
            self.functions.setdefault(name, [fn])
        self.cell_fields = {f.name for st in structs.values()
                            for f in st.fields
                            if isinstance(f, F.VarDecl) and _cell(f.type_ann)}
        self.cell_methods: dict = {}
        for st in structs.values():
            for m in M.struct_methods(st):
                self._note(self.cell_methods, m.name, m)
        self.globals: dict = {}
        for node in stmts:
            name = getattr(node, "name", None)
            if isinstance(node, F.AssignStmt) \
                    and isinstance(node.target, F.IdentExpr):
                name = node.target.name
            elif isinstance(node, F.ComptimeVarStmt):
                name = node.target
            if isinstance(name, str) and hasattr(node, "value"):
                self.globals[name] = (getattr(node, "type_ann", None)
                                      or _literal_type(node.value))

    @staticmethod
    def _note(table, name, fn):
        if _cell(fn.return_type) or any(_cell(a) for _n, a in
                                        _params(fn, False)):
            table.setdefault(name, []).append(fn)

    def struct_of(self, ann):
        text = _text(ann)
        return self.structs.get(M._strip_type_args(text)) if text else None


def _literal_type(node):
    if isinstance(node, F.BoolLiteral):
        return "Bool"
    if isinstance(node, F.IntLiteral):
        return "Int"
    if isinstance(node, F.FloatLiteral):
        return "Float64"
    if isinstance(node, F.StringLiteral):
        return "String"
    return _NONE if node is not None and M.is_none_expr(node) else None


class _Function:
    """The rewrite of one function body."""

    def __init__(self, unit, fn, owner):
        self.unit, self.fn, self.owner = unit, fn, owner
        self.returns = fn.return_type
        path = getattr(owner, "_declaring_path", None) \
            if fn.name == "__init__" else None
        self.python = path.endswith(".py") if path else unit.python
        self.receiver = M.method_receiver_name(fn) if owner is not None else None
        self.types: dict = {}
        self.locals: set = set()
        for p in fn.params:
            name = p[0].lstrip("*")
            self.locals.add(name)
            self.types[name] = (p[1] if len(p) > 1
                                and not p[0].startswith("*") else None)
        if self.receiver:
            self.types[self.receiver] = owner.name
        self._bind_locals()

    # ── types ──

    def _bind_locals(self):
        declared: dict = {}
        inferred: dict = {}
        for node in _own_nodes(self.fn.body):
            if isinstance(node, F.VarDecl):
                name, ann = node.name, node.type_ann
            elif isinstance(node, F.AssignStmt) \
                    and isinstance(node.target, F.IdentExpr):
                name, ann = node.target.name, node.type_ann
            elif isinstance(node, F.ComptimeVarStmt):
                name, ann = node.target, node.type_ann
            elif isinstance(node, F.ForStmt) \
                    and isinstance(node.target, str) \
                    and isinstance(node.iterable, F.CallExpr) \
                    and isinstance(node.iterable.func, F.IdentExpr) \
                    and node.iterable.func.name == "range" \
                    and "range" not in self.unit.functions:
                name, ann = node.target, None
            else:
                # A loop, tuple or `with` target: bound, of no stated type.
                target = getattr(node, "target", None)
                found = list(_strings(target)) if not hasattr(
                    target, "__dataclass_fields__") else [
                    n.name for n in M.iter_nodes(target)
                    if isinstance(n, F.IdentExpr)
                    and not isinstance(target, (F.MemberExpr, F.SubscriptExpr))]
                self.locals.update(found)
                continue
            fresh = name not in self.locals
            self.locals.add(name)
            if ann is None and (not fresh or name in self.types):
                # A name nothing declares holds a stated type only while every
                # binding agrees on it: Python lets the next one differ.
                if name in inferred and not _cell(self.types[name]):
                    new = self._bound_type(node)
                    if _text(new) != _text(self.types[name]) and not (
                            _family(new)
                            and _family(new) == _family(self.types[name])):
                        self.types[name] = None
                continue
            if ann is None:
                inferred[name] = True
            new = ann if ann is not None else self._bound_type(node)
            old = declared.setdefault(name, new)
            if (_cell(old) or _cell(new)) and _text(old) != _text(new):
                _refuse(f"{self.fn.name}: `{name}` is declared both "
                        f"`{old}` and `{new}`")
            self.types[name] = new

    def _bound_type(self, node):
        """What an unannotated binding gives its name; a `for` is over a range."""
        return "Int" if isinstance(node, F.ForStmt) else self.type_of(node.value)

    def cell_of(self, node):
        return _cell(self.type_of(node))

    def type_of(self, node):
        """The declared type of `node` as annotation text, or None."""
        lit = _literal_type(node)
        if lit:
            return lit
        if isinstance(node, F.IdentExpr):
            if node.name in self.locals or node.name in self.types:
                ann = self.types.get(node.name)
                return self.owner.name if ann == "Self" and self.owner else ann
            ann = self.unit.globals.get(node.name)
            # A module-level cell is refused where it is read (`rewrite`).
            return None if _cell(ann) else ann
        if isinstance(node, F.MemberExpr):
            st = self.unit.struct_of(self.type_of(node.obj))
            return self._own(st, M.struct_field_declared_type(st, node.member)[1]
                             ) if st is not None else None
        if isinstance(node, F.CallExpr):
            return self._call_type(node)
        if isinstance(node, F.SubscriptExpr):
            text = _text(self.type_of(node.obj))
            args = M._split_type_args(text) if text else []
            # An element that is itself such an `Optional` was never boxed:
            # nothing this pass admits stores one there.
            if args and M._strip_type_args(text) in (
                    "List", "Span", "UnsafePointer", "Pointer") \
                    and not _cell(args[0]):
                return args[0]
            return None
        if isinstance(node, F.UnaryOp):
            if node.op == "not":
                return "Bool"
            inner = self.type_of(node.operand)
            return inner if node.op == "^" or _family(inner) else None
        if isinstance(node, F.BinaryOp):
            if node.op in _EQUALITY + _ORDERING:
                return "Bool"
            left, right = self.type_of(node.left), self.type_of(node.right)
            if self._is_default(node):
                return right
            if node.op in ("and", "or"):
                return left if _text(left) == _text(right) else None
            if _family(left) and _family(left) == _family(right) \
                    and (node.op != "/" or _family(left) == "float"):
                return right if isinstance(node.left, F.IntLiteral) else left
            return None
        if isinstance(node, F.TernaryExpr):
            a, b = self.type_of(node.then_val), self.type_of(node.else_val)
            if a == b or _cell(a):
                return a
            return b if _cell(b) else None
        return None

    def _is_default(self, node) -> bool:
        """Python's `x or d`, which is a payload whichever side it is."""
        payload = self.cell_of(node.left) if (
            self.python and node.op == "or") else None
        return bool(payload) and _family(payload) == _family(
            self.type_of(node.right)) and rereadable(node.left)

    def _own(self, st, ann):
        return st.name if _text(ann) == "Self" and st is not None else ann

    def _constructed(self, call):
        """`(is `Optional(...)`, its annotation)` for a spelled construction."""
        f = call.func
        head = f.obj if isinstance(f, F.SubscriptExpr) else f
        if not isinstance(head, F.IdentExpr) or head.name != "Optional" \
                or "Optional" in self.unit.structs:
            return None
        if isinstance(f, F.SubscriptExpr):
            return (f"Optional[{f.index.name}]"
                    if isinstance(f.index, F.IdentExpr) else None)
        if len(call.args) == 1 and not call.kwargs:
            inner = self.type_of(call.args[0])
            ann = f"Optional[{_text(inner)}]"
            return ann if _cell(ann) else None
        return None

    def _callees(self, call):
        """`(definitions, bound, struct)` this call may reach.

        `definitions` is None when nothing here says what is called, `bound`
        is whether a receiver fills the first parameter, and `struct` is the
        struct a construction builds or a method belongs to."""
        f = call.func
        if isinstance(f, F.IdentExpr):
            if f.name in self.locals:
                return None, False, None
            name = self.owner.name if f.name == "Self" and self.owner else f.name
            st = self.unit.structs.get(name)
            if st is not None:
                return [m for m in M.struct_methods(st)
                        if m.name == "__init__"], True, st
            return self.unit.functions.get(name), False, None
        if isinstance(f, F.MemberExpr):
            st = None
            bound = True
            if isinstance(f.obj, F.IdentExpr) \
                    and f.obj.name not in self.locals:
                held = self.unit.module_functions.get(f.obj.name) or {}
                if f.member in held:
                    return [held[f.member]], False, None
                name = (self.owner.name if f.obj.name == "Self" and self.owner
                        else f.obj.name)
                st, bound = self.unit.structs.get(name), False
            if st is None:
                st, bound = self.unit.struct_of(self.type_of(f.obj)), True
            if st is not None:
                return [m for m in M.struct_methods(st)
                        if m.name == f.member], bound, st
        return None, False, None

    def _call_type(self, call):
        made = self._constructed(call)
        if made is not None:
            return made
        f = call.func
        if isinstance(f, F.MemberExpr):
            recv = self.type_of(f.obj)
            payload = _cell(recv)
            if payload:
                return recv if f.member == "copy" else (
                    payload if f.member in _UNWRAPS else None)
        defs, _bound, st = self._callees(call)
        if st is not None and isinstance(f, F.IdentExpr):
            return st.name
        if defs:
            fits = [d for d in defs if _accepts(d, call, _bound)]
            answers = {_text(self._own(st, d.return_type)) for d in fits}
            return answers.pop() if len(answers) == 1 else None
        if defs is None and isinstance(f, F.IdentExpr) \
                and f.name not in self.locals:
            if f.name in M.SCALAR_TYPE_WIDTHS or f.name == "String":
                return f.name
            if f.name in ("len", "ord"):
                return "Int"
            if f.name in ("min", "max", "abs") and call.args:
                kinds = {_family(self.type_of(a)) for a in call.args}
                if len(kinds) == 1:
                    return self.type_of(call.args[-1])
        return None

    # ── the rewrite ──

    def run(self):
        self._refuse_other_scopes()
        for name, ann in _params(self.fn, False):
            default = self.fn.param_defaults.get(name)
            if _cell(ann) and default is not None \
                    and not M.is_none_expr(default):
                _refuse(f"{self.fn.name}: the default of `{name}: {ann}` is "
                        f"`{_spell(default)}`, and only `None` is lowered there")
        self._body(self.fn.body)

    def _refuse_other_scopes(self):
        cells = {n for n, a in self.types.items() if _cell(a)}
        for node in M.iter_nodes(self.fn.body):
            if isinstance(node, _NESTED):
                for inner in M.iter_nodes(node):
                    anns = [getattr(inner, "type_ann", None),
                            getattr(inner, "return_type", None)]
                    anns += [p[1] for p in getattr(inner, "params", None) or ()
                             if isinstance(p, tuple) and len(p) > 1]
                    if any(_cell(a) for a in anns) or (
                            isinstance(inner, F.IdentExpr)
                            and inner.name in cells) or (
                            isinstance(inner, F.MemberExpr)
                            and inner.member in self.unit.cell_fields):
                        _refuse(f"{self.fn.name}: a nested function uses an "
                                f"`Optional` whose payload fills the word")
            elif not isinstance(node, (F.IdentExpr, F.VarDecl, F.MemberExpr,
                                       F.StringLiteral)):
                for field in M._node_field_names(node):
                    value = getattr(node, field, None)
                    if isinstance(node, F.CallExpr) and field == "kwargs":
                        continue
                    if any(s in cells for s in _strings(value)):
                        _refuse(f"{self.fn.name}: a {type(node).__name__} binds "
                                f"an `Optional` whose payload fills the word")

    def _body(self, body):
        body[:] = [r for s in body for r in self._statement(s) or [s]]

    def _statement(self, s):
        """Rewrite one statement in place, or return the list replacing it."""
        if isinstance(s, _NESTED):
            return
        if isinstance(s, F.VarDecl):
            if s.value is not None:
                s.value = self.into(s.value, self.types.get(s.name),
                                    f"`{s.name}`")
        elif isinstance(s, F.ComptimeVarStmt):
            s.value = self.plain(s.value)
        elif isinstance(s, F.AssignStmt):
            target = self.type_of(s.target)
            if isinstance(s.target, F.IdentExpr):
                if s.target.name in self.unit.globals \
                        and s.target.name not in self.locals:
                    target = None
            else:
                s.target = self.rewrite(s.target)
            s.value = self.into(s.value, target, f"`{_spell(s.target)}`")
        elif isinstance(s, F.ReturnStmt):
            if s.value is not None:
                s.value = self.into(s.value, self.returns,
                                    f"the result of `{self.fn.name}`")
        elif isinstance(s, F.ExprStmt) and self._prints_a_cell(s.value):
            return self._print(s)
        elif isinstance(s, F.ExprStmt):
            s.value = self.rewrite(s.value)
        else:
            self._children(s)

    def _children(self, node):
        """Rewrite every child of a node that gives an `Optional` no meaning.

        Descends lists and tuples in place (`IfStmt.elifs` holds tuples)."""
        condition = isinstance(node, (F.IfStmt, F.WhileStmt, F.AssertStmt,
                                      F.TernaryExpr))

        def visit(value, truth):
            if isinstance(value, list):
                if value and isinstance(value[0], _STATEMENTS):
                    self._body(value)
                else:
                    value[:] = [visit(v, truth) for v in value]
                return value
            if isinstance(value, tuple):
                return tuple(visit(v, truth) for v in value)
            if not hasattr(value, "__dataclass_fields__"):
                return value
            if isinstance(value, _STATEMENTS):
                self._statement(value)
                return value
            return self.truth(value) if truth else self.plain(value)

        for name in M._node_field_names(node):
            value = getattr(node, name)
            truth = condition and (name in ("condition", "elifs") or (
                name == "value" and isinstance(node, F.AssertStmt)))
            setattr(node, name, visit(value, truth))

    def _prints_a_cell(self, call) -> bool:
        return (isinstance(call, F.CallExpr)
                and isinstance(call.func, F.IdentExpr)
                and call.func.name == "print"
                and "print" not in self.unit.functions
                and "print" not in self.locals
                and any(self.cell_of(a) for a in call.args))

    def _print(self, s):
        """`print(…, x, …)`: the value, or the word `None`, chosen at run time.

        One `if` per `Optional`, since the two arms print different kinds."""
        call, first = s.value, []
        for j, a in enumerate(call.args):
            # Read twice below, so a call is made once, in its place among the
            # arguments, before the `if`.
            if self.cell_of(a) and not rereadable(a):
                name = f"_optional_printed_{len(self.locals)}"
                bind = _at(a, F.VarDecl, name=name,
                           type_ann=_text(self.type_of(a)), value=a)
                self.locals.add(name)
                self.types[name] = bind.type_ann
                first += self._statement(bind) or [bind]
                call.args[j] = _at(a, F.IdentExpr, name=name)
        i = next(i for i, a in enumerate(call.args) if self.cell_of(a))
        if not all(rereadable(a) for a in call.args):
            _refuse(f"{self.fn.name}: `print` of an `Optional` beside or in an "
                    f"expression with an effect; bind it to a name first")
        payload = self.cell_of(call.args[i])

        def arm(value):
            c = _at(call, F.CallExpr, func=call.func,
                    args=[copy.deepcopy(a) for a in call.args],
                    kwargs=list(call.kwargs))
            c.args[i] = value
            stmt = _at(s, F.ExprStmt, value=c)
            return self._statement(stmt) or [stmt]

        test = copy.deepcopy(call.args[i])
        value = self._helper("value", payload, call,
                             copy.deepcopy(call.args[i]))
        return first + [_at(s, F.IfStmt, condition=self.truth(test, has=True),
                   then_body=arm(value), elifs=[],
                   else_body=arm(_at(call, F.StringLiteral, value="None")))]

    def _value(self, node):
        """The payload of an `Optional` a Python operator is applied to."""
        payload = self.cell_of(node) if self.python else None
        if payload is None:
            return self.plain(node)
        return self._helper("value", payload, node, self.rewrite(node))

    def plain(self, node):
        """`node` where an `Optional` has no meaning."""
        if self.cell_of(node):
            _refuse(f"{self.fn.name}: `{_spell(node)}` is an "
                    f"`{_text(self.type_of(node))}` used where only its payload "
                    f"or a test for `None` is lowered; write `.value()`, "
                    f"`.or_else(...)` or `is None`")
        return self.rewrite(node)

    def truth(self, node, has=False):
        """`node` where only its truth is read, or whether it `has` a value."""
        if isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
            node.left, node.right = self.truth(node.left), self.truth(node.right)
            return node
        payload = self.cell_of(node)
        if payload and self.python and not has:
            return self._helper("true", payload, node, self.rewrite(node))
        if payload:
            return _at(node, F.BinaryOp, op="!=", left=self.rewrite(node),
                       right=F.IntLiteral(value=0))
        return self.rewrite(node)

    def into(self, node, ann, where):
        """`node` as the value a slot declared `ann` takes."""
        payload = _cell(ann)
        if payload is None:
            if _family(ann) and M.is_none_expr(node):
                _refuse(f"{self.fn.name}: {where} is given `None` and holds "
                        f"`{_text(ann)}`")
            return self.plain(node)
        if M.is_none_expr(node):
            return _marked(_at(node, F.IntLiteral, value=0))
        if isinstance(node, F.SetExpr) and len(node.elements) == 1:
            return self.into(node.elements[0], ann, where)     # `{v}`
        if isinstance(node, F.TernaryExpr):
            node.condition = self.truth(node.condition)
            node.then_val = self.into(node.then_val, ann, where)
            node.else_val = self.into(node.else_val, ann, where)
            return _marked(node)
        have = self.type_of(node)
        if _cell(have) == payload:
            return _marked(self.rewrite(node))
        if _cell(have) or _family(have) is None \
                or _family(have) != _family(payload):
            _refuse(f"{self.fn.name}: {where} is an `{_text(ann)}` and is given "
                    f"`{_spell(node)}`, whose type is "
                    + (f"`{have}`" if have else "not stated here (bind it to a "
                       f"`var x: {payload}` first)"))
        return self._helper("some", payload, node, self.rewrite(node))

    def _helper(self, what, payload, at, *args):
        return _marked(_at(at, F.CallExpr, func=_at(
            at, F.IdentExpr, name=f"{_PREFIX}{what}_{payload}"),
            args=list(args)))

    def rewrite(self, node):
        """`node` with every conversion inside it made explicit."""
        if node is None or not hasattr(node, "__dataclass_fields__"):
            return node
        if isinstance(node, _NESTED) or M.is_optional_cell_call(node):
            return node
        if isinstance(node, F.IdentExpr):
            if node.name not in self.locals \
                    and _cell(self.unit.globals.get(node.name)):
                _refuse(f"{self.fn.name}: `{node.name}` is a module-level "
                        f"`{self.unit.globals[node.name]}`, which is not "
                        f"lowered; pass it as an argument")
            return node
        if isinstance(node, F.MemberExpr):
            self._known_receiver(node, node.member in self.unit.cell_fields)
            node.obj = self.plain(node.obj)
            return node
        if isinstance(node, F.CallExpr):
            return self._call(node)
        if isinstance(node, F.BinaryOp) and self._is_default(node):
            payload, read = self.cell_of(node.left), self.rewrite(node.left)
            return _at(node, F.TernaryExpr,
                       condition=self._helper("true", payload, node, read),
                       then_val=self._helper("value", payload, node,
                                             copy.deepcopy(read)),
                       else_val=self.rewrite(node.right))
        if self.python and isinstance(node, F.BinaryOp) and (
                node.op in _OPERATORS):
            node.left, node.right = self._value(node.left), \
                self._value(node.right)
            return node
        if isinstance(node, F.UnaryOp):
            if node.op in ("-", "+", "~"):
                node.operand = self._value(node.operand)
                return node
            if node.op == "not" and self.cell_of(node.operand) \
                    and not self.python \
                    and not isinstance(node.operand, F.BinaryOp):
                return _at(node, F.BinaryOp, op="==",
                           left=self.rewrite(node.operand),
                           right=F.IntLiteral(value=0))
            node.operand = (self.truth if node.op == "not" else
                            self.rewrite if node.op == "^" else
                            self.plain)(node.operand)
            return node
        if isinstance(node, F.BinaryOp) and node.op in _EQUALITY:
            return self._equality(node)
        if isinstance(node, F.TernaryExpr) and self.cell_of(node):
            return self.into(node, self.type_of(node), "a conditional")
        self._children(node)
        return node

    def _known_receiver(self, node, cell: bool):
        if not cell or self.type_of(node.obj) is not None or (
                isinstance(node.obj, F.IdentExpr)
                and node.obj.name not in self.locals
                and node.obj.name in self.unit.modules):
            return
        _refuse(f"{self.fn.name}: `{_spell(node)}` reads a name some struct "
                f"here declares as an `Optional` whose payload fills the word, "
                f"and the type of `{_spell(node.obj)}` is not stated")

    def _equality(self, node):
        payload = self.cell_of(node.left) or self.cell_of(node.right)
        if not payload:
            node.left, node.right = self.plain(node.left), self.plain(node.right)
            return node
        negated = node.op in ("!=", "is not")
        for side, other in ((node.left, node.right), (node.right, node.left)):
            if M.is_none_expr(other):
                return _at(node, F.BinaryOp, op="!=" if negated else "==",
                           left=self.rewrite(side),
                           right=F.IntLiteral(value=0))
        if node.op in ("is", "is not"):
            _refuse(f"{self.fn.name}: `{node.op}` between two `Optional`s "
                    f"compares identities, which this path does not keep")
        ann = f"Optional[{payload}]"
        same = self._helper("eq", payload, node,
                            self.into(node.left, ann, "a comparison"),
                            self.into(node.right, ann, "a comparison"))
        return _at(node, F.UnaryOp, op="not", operand=same) if negated else same

    def _call(self, call):
        made = self._constructed(call)
        if _cell(made):
            if len(call.args) > 1 or call.kwargs:
                _refuse(f"{self.fn.name}: `{made}(...)` takes one value here")
            if not call.args:
                return _marked(_at(call, F.IntLiteral, value=0))
            return self.into(call.args[0], made, f"`{made}(...)`")
        f = call.func
        if isinstance(f, F.IdentExpr) and f.name == "Bool" \
                and len(call.args) == 1 and self.cell_of(call.args[0]):
            return self.truth(call.args[0])
        if isinstance(f, F.MemberExpr) and self.cell_of(f.obj):
            return self._method(call, f)
        defs, bound, st = self._callees(call)
        fits = [d for d in defs or () if _accepts(d, call, bound)]
        if defs is None:
            self._unresolved(call)
        elif len({_cell(d.return_type) for d in fits}) > 1 or (
                not fits and any(_cell(d.return_type) or any(
                    _cell(a) for _n, a in _params(d, bound)) for d in defs)):
            _refuse(f"{self.fn.name}: `{_spell(call)}` names no one declaration "
                    f"of its callee, and one of them has an `Optional` whose "
                    f"payload fills the word")
        if st is not None and isinstance(f, F.IdentExpr) and not defs:
            names = M.struct_field_names(st)
            table = [[(n, M.struct_field_declared_type(st, n)[1])
                      for n in names]]
        else:
            table = [_params(d, bound) for d in fits]
        if isinstance(f, F.MemberExpr):
            f.obj = self.plain(f.obj)
        elif not isinstance(f, F.IdentExpr):
            call.func = self.plain(f)
        call.args[:] = [self._argument(call, a, [
            t[i] if i < len(t) else (None, None) for t in table])
            for i, a in enumerate(call.args)]
        call.kwargs[:] = [(k, self._argument(call, v, [
            (k, dict(t).get(k)) for t in table])) for k, v in call.kwargs]
        return _marked(call) if fits and _cell(self._call_type(call)) else call

    def _argument(self, call, arg, params):
        cells = {_cell(ann) for _n, ann in params}
        if cells <= {None}:
            if M.is_none_expr(arg) and params:
                return self.into(arg, params[0][1],
                                 f"parameter `{params[0][0]}`")
            return self.plain(arg)
        if len(cells) > 1:
            _refuse(f"{self.fn.name}: `{_spell(call)}` fits several declarations "
                    f"of its callee, and they disagree about whether "
                    f"`{_spell(arg)}` is an `Optional`")
        return self.into(arg, params[0][1],
                         f"parameter `{params[0][0]}` of `{_spell(call.func)}`")

    def _unresolved(self, call):
        """Refuse a call that may reach a declaration this pass converts for."""
        f = call.func
        if isinstance(f, F.MemberExpr):
            self._known_receiver(f, f.member in self.unit.cell_methods)

    def _method(self, call, f):
        if self.python:
            _refuse(f"{self.fn.name}: `{_spell(call.func)}()` calls a method "
                    f"of an `int | None`, which has none by that name here")
        recv, payload = f.obj, self.cell_of(f.obj)
        want = 1 if f.member in _DEFAULTED else 0
        if len(call.args) != want or call.kwargs:
            _refuse(f"{self.fn.name}: `{_spell(call.func)}()` takes {want} "
                    f"argument(s) here")
        if f.member in _DEFAULTED:
            default = call.args[0]
            if _family(self.type_of(default)) != _family(payload):
                _refuse(f"{self.fn.name}: the default `{_spell(default)}` of "
                        f"`{f.member}()` is not stated to be `{payload}`")
            return self._helper("or", payload, call, self.rewrite(recv),
                                self.rewrite(default))
        if f.member in _UNWRAPS:
            return self._helper("value", payload, call, self.rewrite(recv))
        if f.member == "copy":
            return self.rewrite(recv)
        if f.member == "__bool__":
            return self.truth(recv)
        _refuse(f"{self.fn.name}: `{f.member}()` on an `Optional[{payload}]` "
                f"is not lowered")


#: `Optional` methods that end in the payload, and those of them taking a default.
_DEFAULTED = frozenset({"or_else", "value_or", "or"})
_UNWRAPS = _DEFAULTED | {"value", "unsafe_value"}

_STATEMENTS = tuple(
    c for n, c in vars(F).items()
    if isinstance(c, type) and hasattr(c, "__dataclass_fields__")
    and (n.endswith("Stmt") or n in ("VarDecl", "FunctionDef", "StructDef")))


def rereadable(node) -> bool:
    """Whether evaluating `node` again gives the same value and does nothing.

    A field chain over a name is that, though `is_pure_expression` has no row
    for one."""
    if M.is_optional_cell_call(node):               # an arm of an outer `print`
        return all(rereadable(a) for a in node.args)
    while isinstance(node, F.MemberExpr):
        node = node.obj
    return isinstance(node, F.IdentExpr) or M.is_pure_expression(node)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _own_nodes(body):
    """`iter_nodes` without the bodies of nested functions, in source order."""
    if isinstance(body, (list, tuple)):
        for x in body:
            yield from _own_nodes(x)
    elif hasattr(body, "__dataclass_fields__") and not isinstance(body, _NESTED):
        yield body
        for name in M._node_field_names(body):
            yield from _own_nodes(getattr(body, name))


def _at(node, cls, **fields):
    return cls(line=getattr(node, "line", 0), col=getattr(node, "col", 0),
               **fields)


def _marked(node):
    setattr(node, _MARK, True)
    return node


def _uses_cells(functions, structs, stmts) -> bool:
    """Whether anything the unit can see spells such an `Optional`."""
    for fn in functions:
        if _cell(fn.return_type) or any(_cell(a) for _n, a in
                                        _params(fn, False)):
            return True
        for node in M.iter_nodes(fn.body):
            if _cell(getattr(node, "type_ann", None)) or (
                    isinstance(node, F.CallExpr) and isinstance(
                        getattr(node.func, "obj", node.func), F.IdentExpr)
                    and getattr(node.func, "obj", node.func).name
                    == "Optional"):
                return True
    return any(_cell(getattr(s, "type_ann", None)) for s in stmts) or any(
        struct_mentions_cell(st) or any(_cell(m.return_type)
                                        for m in M.struct_methods(st))
        for st in structs)


def lower(functions, structs_by_name, method_owners, stmts, imported=None,
          modules=(), module_functions=None, as_dylib=False,
          source_path=None) -> list:
    """Box and unbox every such `Optional` of the unit; return the helpers used.

    Constructors are rewritten on the StructDef as well as in `functions`,
    because a construction runs the declaration's `__init__` body in place at
    the site (`model.init_body_steps`), in this unit even when the struct is
    another module's."""
    if not M.optional_cells_published():
        return []
    visible = list(functions) + list((imported or {}).values()) + [
        fn for held in (module_functions or {}).values()
        for fn in held.values()]
    if not _uses_cells(visible, structs_by_name.values(), stmts):
        return []
    unit = _Unit(functions, structs_by_name, stmts, imported, set(modules),
                 module_functions, str(source_path or "").endswith(".py"))
    if as_dylib:
        for name, ann in unit.globals.items():
            if _cell(ann):
                _refuse(f"module-level `{name}: {ann}` in a library is read by "
                        f"importers as a bare word")
    for st in structs_by_name.values():
        for f in st.fields:
            if isinstance(f, F.VarDecl) and _cell(f.type_ann) \
                    and f.value is not None and not M.is_none_expr(f.value):
                _refuse(f"{st.name}.{f.name}: the default of an "
                        f"`{f.type_ann}` field is `{_spell(f.value)}`, and only "
                        f"`None` is lowered there")
    bodies = [(fn, method_owners.get(fn.name)) for fn in functions]
    bodies += [(m, st) for st in structs_by_name.values()
               for m in M.struct_methods(st)
               if m.name == "__init__" and struct_mentions_cell(st)]
    for fn, owner in bodies:
        if not getattr(fn, "_optional_cells_lowered", False):
            _Function(unit, fn, owner).run()
            fn._optional_cells_lowered = True
    used = {node.name for fn, _o in bodies for node in M.iter_nodes(fn.body)
            if isinstance(node, F.IdentExpr) and node.name.startswith(_PREFIX)}
    out = []
    for payload in sorted({n.rpartition("_")[2] for n in used}):
        parsed = F.Parser(F.py_tokenize(
            _HELPERS.replace("{T}", payload))).parse_module()
        out += [fn for fn in parsed if fn.name in used]
    return out


def check_boundary_call(call, fdef, annotations, spelled, receivers=0):
    """Refuse a call into another library whose cells this unit did not convert.

    `fdef` is the callee's own declaration, `annotations` its `Optional`
    parameters by argument index, and `receivers` how many leading arguments are
    the receiver, which those indices leave out."""
    for i, arg in enumerate((call.args or ())[receivers:]):
        if _cell(annotations.get(i)) and not getattr(arg, _MARK, False) \
                and not M.is_none_expr(arg):
            _refuse(f"argument {i + 1} of `{spelled}` is an "
                    f"`{annotations[i]}` in the library that declares it, and "
                    f"this module passed `{_spell(arg)}` without knowing that")
    if _cell(getattr(fdef, "return_type", None)) \
            and not getattr(call, _MARK, False):
        _refuse(f"`{spelled}` returns an `{fdef.return_type}`, and this module "
                f"used the result without knowing that")
