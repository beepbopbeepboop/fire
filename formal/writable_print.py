"""`print(x)` where `x` is a struct that writes its own text.

A struct's value is the address of its frame, so handed to `print` it is
refused. When the struct declares `write_to(self, writer)` and that method
does nothing with the writer but write to it, the text is what those writes
say, so this spells the print as them:

* the struct gets a function holding `write_to`'s body with each
  `writer.write(a, b)` as `print(a, b, sep="", end="")`;
* a `print` statement naming such a struct becomes that function's call,
  between prints of the other arguments, the separators and the end.

A statement this cannot spell is left as written, for the refusal.
"""

import copy

import fire_compiler as F

PRINTED = "_formal_write_"       # followed by the struct's name
_WRITES = ("write", "write_string")
#: Field types whose word `print` formats as itself.
_TEXT_OR_NUMBER = frozenset((
    "Int", "UInt", "Bool", "String", "StaticString", "Int8", "Int16",
    "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64", "Float64"))


def _string(value, at):
    return F.StringLiteral(value=value, line=at.line, col=at.col)


def _print(args, at, end=None, sep=None):
    kwargs = []
    if sep is not None:
        kwargs.append(("sep", sep))
    if end is not None:
        kwargs.append(("end", end))
    return F.ExprStmt(value=F.CallExpr(
        func=F.IdentExpr(name="print", line=at.line, col=at.col),
        args=args, kwargs=kwargs, line=at.line, col=at.col))


def _call_printed(struct, obj, at):
    return F.ExprStmt(value=F.CallExpr(
        func=F.IdentExpr(name=PRINTED + struct, line=at.line, col=at.col),
        args=[obj], kwargs=[], line=at.line, col=at.col))


def _head(annotation) -> str:
    return str(annotation or "").split("[", 1)[0].strip()


def _is_pure(e) -> bool:
    """A name, a literal or a field of one: moving it changes nothing."""
    while isinstance(e, F.MemberExpr):
        e = e.obj
    return isinstance(e, (F.IdentExpr, F.IntLiteral, F.StringLiteral,
                          F.FloatLiteral, F.BoolLiteral))


def _fresh(base, used) -> str:
    name, n = base, 1
    while name in used:
        n += 1
        name = f"{base}{n}"
    used.add(name)
    return name


def _writer_of(method) -> str | None:
    """The writer parameter of a `write_to(self, writer)`, or None."""
    params = [p for p in method.params or [] if isinstance(p, (tuple, list))]
    names = [str(p[0]).lstrip("*") for p in params]
    if method.name != "write_to" or len(names) != 2 or names[0] != "self":
        return None
    return names[1]


def _write_statements(body, writer):
    """Every `writer.write(…)` statement under `body`, or None when the writer
    is used any other way."""
    found, spelled = [], 0

    def walk(node):
        nonlocal spelled
        if isinstance(node, (list, tuple)):
            for x in node:
                walk(x)
            return
        if not hasattr(node, "__dataclass_fields__"):
            return
        if isinstance(node, F.IdentExpr) and node.name == writer:
            spelled += 1
        if isinstance(node, F.ExprStmt):
            call = node.value
            if (isinstance(call, F.CallExpr)
                    and isinstance(call.func, F.MemberExpr)
                    and isinstance(call.func.obj, F.IdentExpr)
                    and call.func.obj.name == writer
                    and call.func.member in _WRITES and not call.kwargs):
                found.append(node)
        for name in node.__dataclass_fields__:
            walk(getattr(node, name))

    walk(body)
    return found if found and spelled == len(found) else None


class _Unit:
    def __init__(self, structs):
        self.writable = {}           # name -> (struct, method, writer)
        for st in structs:
            for method in st.methods or []:
                writer = _writer_of(method) \
                    if isinstance(method, F.FunctionDef) else None
                if writer and _write_statements(method.body, writer):
                    self.writable[st.name] = (st, method, writer)

    def field_type(self, struct, field) -> str:
        for f in struct.fields or []:
            if getattr(f, "name", None) == field:
                return _head(getattr(f, "type_ann", None))
        return ""

    def scalar_field(self, e, scope) -> bool:
        if not isinstance(e, F.MemberExpr):
            return False
        owner = self.writable.get(self.type_of(e.obj, scope))
        return bool(owner) and self.field_type(
            owner[0], e.member) in _TEXT_OR_NUMBER

    def type_of(self, e, scope) -> str:
        """The writable struct `e` is shown to hold, or ""."""
        if isinstance(e, F.IdentExpr):
            name = scope.get(e.name, "")
        elif isinstance(e, F.CallExpr) and isinstance(e.func, F.IdentExpr):
            name = e.func.name
        elif isinstance(e, F.MemberExpr):
            owner = self.writable.get(self.type_of(e.obj, scope))
            name = self.field_type(owner[0], e.member) if owner else ""
        else:
            name = ""
        return name if name in self.writable else ""

    def spelled(self, args, scope, at, sep, end, used):
        """The statements that print `args`, or None when none is writable or
        holds a field, or they cannot be spelled apart."""
        kinds = [self.type_of(a, scope) for a in args]
        if not any(kinds) and not any(
                self.scalar_field(a, scope) for a in args):
            return None
        before, out, plain = [], [], []
        for i, (arg, kind) in enumerate(zip(args, kinds)):
            if not _is_pure(arg):
                # Only a construction moves ahead of the text before it.
                if not (kind and isinstance(arg, F.CallExpr)
                        and all(_is_pure(a) for a in arg.args)):
                    return None
                name = _fresh("printed_value", used)
                before.append(F.VarDecl(name, None, arg))
                arg = F.IdentExpr(name=name, line=at.line, col=at.col)
            if i and not (isinstance(sep, F.StringLiteral) and not sep.value):
                out.append(_print([copy.deepcopy(sep)], at,
                                  end=_string("", at)))
            if kind:
                out.append(_call_printed(kind, arg, at))
                continue
            stmt = _print([arg], at, end=_string("", at))
            # A one-field struct's field read is later the struct's own word;
            # this says the print means the field, not the struct.
            if self.scalar_field(arg, scope):
                stmt.value._prints_a_field = True
            out.append(stmt)
        if not (isinstance(end, F.StringLiteral) and not end.value):
            out.append(_print([], at) if isinstance(end, F.StringLiteral)
                       and end.value == "\n"
                       else _print([end], at, end=_string("", at)))
        return before + out

    def rewrite(self, fn, owner: str):
        """Respell the prints in `fn`, a method of `owner` when not ""."""
        scope = {"self": owner} if owner else {}
        for p in fn.params or []:
            if isinstance(p, (tuple, list)) and len(p) > 1 and p[1]:
                scope[str(p[0]).lstrip("*")] = _head(p[1])
        bound: dict = {}
        used: set = set(scope)

        def collect(node):
            if isinstance(node, (list, tuple)):
                for x in node:
                    collect(x)
                return
            if not hasattr(node, "__dataclass_fields__"):
                return
            if isinstance(node, F.IdentExpr):
                used.add(node.name)
            name = value = ann = None
            if isinstance(node, F.VarDecl):
                name, value, ann = node.name, node.value, node.type_ann
            elif isinstance(node, F.AssignStmt) \
                    and isinstance(node.target, F.IdentExpr):
                name, value, ann = node.target.name, node.value, node.type_ann
            if name:
                used.add(name)
                head = _head(ann) if ann else (
                    value.func.name if isinstance(value, F.CallExpr)
                    and isinstance(value.func, F.IdentExpr) else "?")
                bound.setdefault(name, set()).add(head)
            for f in node.__dataclass_fields__:
                collect(getattr(node, f))

        collect(fn.body)
        for name, heads in bound.items():
            if len(heads) == 1:
                scope[name] = next(iter(heads))
            else:
                scope.pop(name, None)

        def block(stmts):
            out = []
            for s in stmts:
                call = s.value if isinstance(s, F.ExprStmt) else None
                if (isinstance(call, F.CallExpr)
                        and isinstance(call.func, F.IdentExpr)
                        and call.func.name == "print"):
                    kw = dict(call.kwargs or [])
                    if set(kw) <= {"sep", "end"}:
                        new = self.spelled(
                            call.args, scope, call,
                            kw.get("sep", _string(" ", call)),
                            kw.get("end", _string("\n", call)), used)
                        if new is not None:
                            out.extend(new)
                            continue
                for f in getattr(s, "__dataclass_fields__", ()):
                    v = getattr(s, f)
                    if isinstance(v, list) and v and hasattr(
                            v[0], "__dataclass_fields__") \
                            and type(v[0]).__name__.endswith(("Stmt", "Decl")):
                        v[:] = block(v)
                    elif f == "elifs":
                        for pair in v or []:
                            pair[1][:] = block(pair[1])
                out.append(s)
            return out

        fn.body[:] = block(fn.body)

    def function_for(self, name):
        """`def <printer>(self: <name>)` holding `write_to`'s body."""
        _struct, method, writer = self.writable[name]
        printed = copy.deepcopy(method)
        printed.name = PRINTED + name
        printed.params = [("self", name)]
        for stmt in _write_statements(printed.body, writer):
            call = stmt.value
            call.func = F.IdentExpr(name="print", line=call.line, col=call.col)
            call.kwargs = [("sep", _string("", call)),
                           ("end", _string("", call))]
        for attr in ("param_convs", "param_defaults"):
            table = getattr(printed, attr, None)
            if isinstance(table, dict):
                table.pop(writer, None)
                table.pop("self", None)
        self.rewrite(printed, name)
        return printed


def lower(stmts, extra_structs=()) -> None:
    """Respell, in `stmts`, the prints of structs that write their own text.

    `extra_structs` are declarations this unit imports: their printers are
    compiled here from the `write_to` the declaration carries. A second call
    over one list adds only what the first did not."""
    structs = [s for s in stmts if isinstance(s, F.StructDef)]
    local = {s.name for s in structs}
    imported = [s for s in extra_structs or () if s.name not in local]
    unit = _Unit(structs + imported)
    if not unit.writable:
        return
    prints = any(
        isinstance(n, F.CallExpr) and isinstance(n.func, F.IdentExpr)
        and n.func.name == "print"
        for n in _nodes(stmts))
    if not prints:
        return
    have = {s.name for s in stmts if isinstance(s, F.FunctionDef)}
    added = [unit.function_for(name) for name in unit.writable
             if PRINTED + name not in have]
    for fn in [s for s in stmts if isinstance(s, F.FunctionDef)]:
        unit.rewrite(fn, "")
    for st in structs:
        for method in st.methods or []:
            if isinstance(method, F.FunctionDef):
                unit.rewrite(method, st.name)
    # Only what a print reaches: `write_to` itself stays for its callers.
    by_name = {fn.name: fn for fn in added}
    used, todo = set(), list(stmts)
    while todo:
        for node in _nodes(todo.pop()):
            name = node.name if isinstance(node, F.IdentExpr) else None
            if name in by_name and name not in used:
                used.add(name)
                todo.append(by_name[name])
    stmts.extend(fn for fn in added if fn.name in used)


def _nodes(tree):
    todo = [tree]
    while todo:
        node = todo.pop()
        if isinstance(node, (list, tuple)):
            todo.extend(node)
        elif hasattr(node, "__dataclass_fields__"):
            yield node
            todo.extend(getattr(node, f) for f in node.__dataclass_fields__)
