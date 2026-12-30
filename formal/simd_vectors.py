"""Integer `SIMD[D, n]` values on the formal path, as a source-level rewrite.

A formal value is one word, so a vector has no register representation. It does
have an exact one in what the path already lowers: **an immutable n-tuple of its
lanes, each held as the scalar `D`**. A tuple cannot be stored through, so the
value semantics of a vector (a copy, never an alias) hold with no work, and both
backends already build, pass and index one.

    SIMD[DType.uint32, 4](a, b, c, d)   (UInt32(a), ..., UInt32(d))
    v[i]                                UInt32(v[i])
    v.length                            4
    v.to_bits()                         (UInt32(v[0]), ..., UInt32(v[3]))
    size_of[v.dtype]()                  4

**Everything else done with a vector is refused**, because a tuple answers it
differently: `v + v` would concatenate and `print(v)` would print parentheses.

A parameter spelled `SIMD[_, _]` whose body asks the shape (`p.dtype`,
`p.length`, `p.to_bits()`) is a template: it gets one instantiation per calling
`(dtype, length)` and no unbound copy. A scalar argument is the one-lane vector,
since `Scalar[D]` is `SIMD[D, 1]`. An IMPORTED struct's template is
instantiated in the calling image, lifted as a method (not as a free function,
which would lose a one-field receiver's `mut self` store).
"""

import dataclasses

import fire_compiler as F
from formal import model as M
from formal.diagnostics import CodegenError

#: dtype name -> (scalar constructor, constructor of the same width's bits, bytes)
_DTYPES = {
    "int8": ("Int8", "UInt8", 1), "uint8": ("UInt8", "UInt8", 1),
    "int16": ("Int16", "UInt16", 2), "uint16": ("UInt16", "UInt16", 2),
    "int32": ("Int32", "UInt32", 4), "uint32": ("UInt32", "UInt32", 4),
    "int64": ("Int64", "UInt64", 8), "uint64": ("UInt64", "UInt64", 8),
    "int": ("Int", "UInt64", 8), "uint": ("UInt", "UInt64", 8),
}
_DTYPE_OF_CTOR = {ctor: name for name, (ctor, _b, _s) in _DTYPES.items()}
_DTYPE_OF_CTOR["UInt"] = "uint"

#: The free names a template body may use and still be instantiated in another
#: module's image: they mean the same thing in every unit.
_PORTABLE_NAMES = frozenset(_DTYPE_OF_CTOR) | {
    "max", "min", "range", "len", "size_of", "type_of", "DType"}


def _refuse(why: str):
    raise CodegenError(why)


def _call(name: str, args: list, at):
    return F.CallExpr(func=F.IdentExpr(name=name, line=at.line, col=at.col),
                      args=args, kwargs=[], line=at.line, col=at.col)


def _subscript(obj, index: int, at):
    return F.SubscriptExpr(
        obj=obj, index=F.IntLiteral(value=index, line=at.line, col=at.col),
        line=at.line, col=at.col)


def _tuple(elements: list, at):
    return F.TupleExpr(elements=elements, line=at.line, col=at.col)


def _children(node):
    if isinstance(node, (list, tuple)):
        return node
    if dataclasses.is_dataclass(node):
        return [getattr(node, f.name) for f in dataclasses.fields(node)]
    return ()


def _walk(node):
    yield node
    for child in _children(node):
        yield from _walk(child)


def _dtype_name(e) -> str | None:
    """`DType.uint32` / `.uint32` -> `uint32`, for an integer dtype."""
    if isinstance(e, F.MemberExpr) and isinstance(e.obj, F.IdentExpr) \
            and e.obj.name == "DType":
        name = e.member
    elif isinstance(e, F.DottedLiteral):
        name = e.path
    else:
        return None
    return name if name in _DTYPES else None


def _annotation_shape(ann, one_lane: bool = False):
    """`(dtype, n)` for `SIMD[DType.uint32, 4]` (and, for an instantiation,
    `SIMD[DType.uint32, 1]`), else None."""
    if not isinstance(ann, str) or M.annotation_base_name(ann) != "SIMD":
        return None
    args = M._split_type_args(ann)
    if len(args) != 2:
        return None
    dtype = args[0].strip().removeprefix("DType").lstrip(".")
    length = args[1].strip()
    if dtype not in _DTYPES or not length.isdigit():
        return None
    n = int(length)
    return (dtype, n) if n > 1 or (n == 1 and one_lane) else None


def is_vector_arguments(args) -> bool:
    """Whether the bracket arguments `args` (as monomorph spells them) name an
    integer vector of more than one lane."""
    if len(args) != 2:
        return False
    dtype, length = (str(a).strip() for a in args)
    return (dtype.removeprefix("DType").lstrip(".") in _DTYPES
            and length.isdigit() and int(length) > 1)


def is_vector_ctor(node) -> bool:
    return _ctor_shape(node) is not None


def _ctor_shape(e):
    """`(dtype, n)` for a `SIMD[D, n](...)` construction, else None."""
    if not (isinstance(e, F.CallExpr) and isinstance(e.func, F.SubscriptExpr)):
        return None
    f = e.func
    if not (isinstance(f.obj, F.IdentExpr) and f.obj.name == "SIMD"
            and isinstance(f.index, F.TupleExpr)
            and len(f.index.elements) == 2):
        return None
    dtype = _dtype_name(f.index.elements[0])
    length = f.index.elements[1]
    if dtype is None or not isinstance(length, F.IntLiteral) \
            or length.value < 2:
        return None
    return (dtype, length.value)


def _is_unbound(ann) -> bool:
    return isinstance(ann, str) and "".join(ann.split()) == "SIMD[_,_]"


def _template_params(fn) -> list:
    """Indices of the `SIMD[_, _]` parameters whose shape the body asks for."""
    unbound = {p[0]: i for i, p in enumerate(fn.params or [])
               if len(p) > 1 and _is_unbound(p[1])}
    if not unbound:
        return []
    asked = {node.obj.name for node in _walk(fn.body)
             if isinstance(node, F.MemberExpr)
             and node.member in ("dtype", "length", "to_bits")
             and isinstance(node.obj, F.IdentExpr)}
    return sorted(i for name, i in unbound.items() if name in asked)


class _Unit:
    def __init__(self, stmts, imported, scalar_type_of):
        self.scalar_type_of = scalar_type_of
        self.functions = {s.name: s for s in stmts
                          if isinstance(s, F.FunctionDef)}
        self.stmts = stmts
        self.structs = {s.name: s for s in stmts if isinstance(s, F.StructDef)}
        self.imported = {s.name: s for s in imported
                         if s.name not in self.structs}
        self.copied = {}            # imported struct name -> private copy
        self.lifted = []            # imported instantiations, as functions
        self.clones = {}            # (owner, name, shapes) -> clone name
        self.lowered = {}           # id(fn) -> None, or why it cannot be
        self.signatures = {}        # id(fn) -> (template indices, shapes)

    def struct(self, name):
        return (self.copied.get(name) or self.structs.get(name)
                or self.imported.get(name))

    def method(self, owner: str, name: str):
        st = self.struct(owner)
        for m in (getattr(st, "methods", None) or []) if st else []:
            if m.name == name:
                return m
        return None

    def signature(self, fn) -> tuple:
        """`(template parameter indices, declared vector shape per
        parameter)`, read once, before lowering respells the annotations."""
        if id(fn) not in self.signatures:
            self.signatures[id(fn)] = (
                _template_params(fn),
                [_annotation_shape(p[1] if len(p) > 1 else None)
                 for p in fn.params or []])
        return self.signatures[id(fn)]

    # ── one function ──────────────────────────────────────────────────

    def vector_env(self, fn, one_lane: bool) -> dict:
        """`{name: (dtype, n)}` for every vector `fn` binds."""
        env = {}
        for p in fn.params or []:
            shape = _annotation_shape(p[1] if len(p) > 1 else None, one_lane)
            if shape:
                env[p[0]] = shape
        bindings = []
        for node in _walk(fn.body):
            if isinstance(node, F.VarDecl):
                bindings.append((node.name, node.type_ann, node.value))
            elif isinstance(node, F.AssignStmt) \
                    and isinstance(node.target, F.IdentExpr):
                bindings.append((node.target.name, node.type_ann, node.value))
        changed = True
        while changed:
            changed = False
            for name, ann, value in bindings:
                shape = _annotation_shape(ann) or self.shape_of(value, env)
                if shape is None:
                    continue
                if name not in env:
                    env[name] = shape
                    changed = True
                elif env[name] != shape:
                    _refuse(f"`{name}` in `{fn.name}` is bound to two vector "
                            f"shapes, {env[name]} and {shape}")
        return env

    def shape_of(self, e, env):
        if isinstance(e, F.IdentExpr):
            return env.get(e.name)
        shape = _ctor_shape(e)
        if shape:
            return shape
        if isinstance(e, F.CallExpr) and isinstance(e.func, F.MemberExpr) \
                and e.func.member == "to_bits" and not e.args:
            inner = self.shape_of(e.func.obj, env)
            if inner:
                return (_DTYPES[inner[0]][1].lower(), inner[1])
        return None

    def involved(self, fn) -> str:
        """"" (untouched), "annotated", or "constructs" (must lower)."""
        answer = "annotated" if any(self.signature(fn)[1]) else ""
        for node in _walk(fn.body):
            if _ctor_shape(node):
                return "constructs"
            if isinstance(node, F.CallExpr) and self.callee(fn, node, None):
                return "constructs"
        return answer

    def lower(self, fn, owner=None, clone=False):
        """Rewrite `fn` in place. Returns None, or why it was left alone."""
        key = id(fn)
        if key in self.lowered:
            return self.lowered[key]
        fn._simd_owner = owner
        kind = "constructs" if clone else self.involved(fn)
        self.lowered[key] = None
        if not kind:
            return None
        body = M.copy_nodes(fn.body)
        try:
            env = self.vector_env(fn, clone)
            fn.body = self.rewrite(fn, body, env)
        except CodegenError as e:
            # A definition that only DECLARES a vector keeps the reading it had
            # before this pass; one that builds a vector has no other.
            if kind == "constructs":
                raise
            self.lowered[key] = str(e)
            return str(e)
        params = []
        for p in fn.params or []:
            if p[0] in env and len(p) > 1:
                dtype, n = env[p[0]]
                p = type(p)([p[0], f"Tuple[{', '.join([_DTYPES[dtype][0]] * n)}]",
                             *p[2:]])
            params.append(p)
        fn.params = params
        return None

    # ── calls ─────────────────────────────────────────────────────────

    def receiver_struct(self, fn, obj) -> str | None:
        """The struct name `fn` states for the receiver `obj`, or None."""
        if not isinstance(obj, F.IdentExpr):
            return None
        if obj.name == "self":
            return getattr(fn, "_simd_owner", None)
        found = set()
        for p in fn.params or []:
            if p[0] == obj.name and len(p) > 1 and isinstance(p[1], str):
                found.add(M.annotation_base_name(p[1]))
        for node in _walk(fn.body):
            if isinstance(node, F.VarDecl) and node.name == obj.name:
                ann, value = node.type_ann, node.value
            elif isinstance(node, F.AssignStmt) \
                    and isinstance(node.target, F.IdentExpr) \
                    and node.target.name == obj.name:
                ann, value = node.type_ann, node.value
            else:
                continue
            if isinstance(ann, str):
                found.add(M.annotation_base_name(ann))
            elif isinstance(value, F.CallExpr) \
                    and isinstance(value.func, F.IdentExpr):
                found.add(value.func.name)
            else:
                found.add(None)
        name = found.pop() if len(found) == 1 else None
        return name if name and self.struct(name) else None

    def callee(self, fn, node, env):
        """`(owner, definition)` when `node` calls something whose parameters
        include a vector or a vector template, else None."""
        f = node.func
        owner = target = None
        if isinstance(f, F.IdentExpr):
            target = self.functions.get(f.name)
        elif isinstance(f, F.MemberExpr):
            owner = self.receiver_struct(fn, f.obj)
            target = self.method(owner, f.member) if owner else None
        if target is None:
            return None
        templated, shapes = self.signature(target)
        return (owner, target) if templated or any(shapes) else None

    def rewrite_call(self, fn, node, env, owner, target):
        if node.kwargs:
            _refuse(f"`{target.name}` takes a vector, and a call to it with "
                    f"keyword arguments is not lowered")
        params_at = 1 if owner and target.params \
            and target.params[0][0] == "self" else 0
        params = list(target.params or [])[params_at:]
        if len(node.args) != len(params):
            _refuse(f"`{target.name}` takes a vector, and this call does not "
                    f"pass each of its {len(params)} parameters positionally")
        indices, declared_shapes = self.signature(target)
        templated = [i - params_at for i in indices]
        shapes, args = {}, []
        for i, (param, arg) in enumerate(zip(params, node.args)):
            declared = declared_shapes[i + params_at]
            shape = self.shape_of(arg, env)
            if i in templated:
                if shape is None:
                    ctor = self.scalar_type_of(fn, arg)
                    dtype = _DTYPE_OF_CTOR.get(ctor)
                    if dtype is None:
                        _refuse(f"`{target.name}` is instantiated per vector "
                                f"shape, and the dtype and length of its "
                                f"argument `{param[0]}` are not stated here")
                    shape = (dtype, 1)
                    value = self.rewrite(fn, arg, env)
                    args.append(_tuple([_call(ctor, [value], node)], node))
                else:
                    args.append(self.vector(fn, arg, env))
                shapes[param[0]] = shape
            elif declared:
                if shape != declared:
                    _refuse(f"`{target.name}`'s parameter `{param[0]}` is a "
                            f"vector of shape {declared}, and the argument is "
                            f"{'not a vector' if shape is None else shape}")
                args.append(self.vector(fn, arg, env))
            elif shape is not None:
                _refuse(f"a vector is passed to `{target.name}`'s parameter "
                        f"`{param[0]}`, which does not declare one")
            else:
                args.append(self.rewrite(fn, arg, env))
        node.args = args
        if shapes:
            name = self.instantiate(owner, target, shapes)
            if isinstance(node.func, F.MemberExpr):
                node.func.member = name
                node.func.obj = self.rewrite(fn, node.func.obj, env)
            else:
                node.func.name = name
        else:
            why = self.lower(target, owner)
            if why is not None:
                _refuse(why)
        return node

    def instantiate(self, owner, target, shapes: dict) -> str:
        key = (owner, target.name, tuple(sorted(shapes.items())))
        if key in self.clones:
            return self.clones[key]
        tag = "_".join(f"{d}x{n}" for d, n in
                       (shapes[p[0]] for p in target.params if p[0] in shapes))
        name = f"{target.name}__simd_{owner + '_' if owner else ''}{tag}"
        self.clones[key] = name
        clone = M.copy_nodes(target)
        clone.name = name
        clone.params = [
            type(p)([p[0], "SIMD[DType.%s, %d]" % shapes[p[0]], *p[2:]])
            if p[0] in shapes else p for p in clone.params]
        if owner is None:
            self.functions[name] = clone
            self.stmts.append(clone)
            self.lower(clone, clone=True)
        elif owner in self.structs:
            self.structs[owner].methods.append(clone)
            self.lower(clone, owner, clone=True)
        else:
            self.check_portable(owner, target)
            st = self.copied.get(owner)
            if st is None:
                st = self.copied[owner] = M.copy_nodes(self.imported[owner])
            st.methods.append(clone)
            self.lower(clone, owner, clone=True)
            lifted = M.copy_nodes(clone)
            lifted.name = M.method_function_name(owner, name)
            self.lifted.append(lifted)
        return name

    def check_dropped_names(self, templates):
        """Dispatch is by method NAME, so dropping one struct's template would
        leave another struct's method of that name as the only candidate for a
        call whose receiver is not stated. Refuse that call."""
        dropped = {id(m) for _st, m in templates}
        names = {m.name for _st, m in templates}
        others = {m.name for st in [*self.structs.values(),
                                    *self.imported.values()]
                  for m in st.methods or []
                  if m.name in names and id(m) not in dropped}
        if not others:
            return
        units = [(None, f) for f in self.functions.values()]
        units += [(st.name, m) for st in self.structs.values()
                  for m in st.methods or []]
        for owner, fn in units:
            if id(fn) in dropped:
                continue
            fn._simd_owner = owner
            for node in _walk(fn.body):
                if isinstance(node, F.CallExpr) \
                        and isinstance(node.func, F.MemberExpr) \
                        and node.func.member in others \
                        and self.receiver_struct(fn, node.func.obj) is None:
                    _refuse(f"`.{node.func.member}(…)` names a `SIMD[_, _]` "
                            f"template of one struct and a method of another, "
                            f"and the receiver's type is not stated here")

    def check_portable(self, owner, fn):
        """Refuse an imported body that names something of its own module."""
        local = {p[0] for p in fn.params or []}
        for node in _walk(fn.body):
            if isinstance(node, F.VarDecl):
                local.add(node.name)
            for target in (getattr(node, "target", None),):
                if isinstance(target, F.IdentExpr):
                    local.add(target.name)
                elif isinstance(target, str):
                    local.add(target)
        for node in _walk(fn.body):
            if isinstance(node, F.IdentExpr) and node.name not in local \
                    and node.name not in _PORTABLE_NAMES:
                _refuse(f"`{owner}.{fn.name}` is instantiated in the calling "
                        f"image, and its body names `{node.name}`, which is "
                        f"the declaring module's")

    # ── the rewrite ───────────────────────────────────────────────────

    def vector(self, fn, e, env):
        """`e`, known to be a vector, as the tuple expression it is."""
        if isinstance(e, F.IdentExpr):
            return e
        shape = _ctor_shape(e)
        if shape:
            dtype, n = shape
            ctor = _DTYPES[dtype][0]
            if e.kwargs:
                _refuse("a SIMD construction with keyword arguments is not "
                        "lowered")
            if len(e.args) == 1 and self.shape_of(e.args[0], env) is not None:
                source = self.vector(fn, e.args[0], env)
                if self.shape_of(e.args[0], env)[1] != n:
                    _refuse("a SIMD converted from another length")
                return _tuple([_call(ctor, [self.lane(source, i, e)], e)
                               for i in range(n)], e)
            args = [self.rewrite(fn, a, env) for a in e.args]
            if not args:
                args = [F.IntLiteral(value=0, line=e.line, col=e.col)] * n
            elif len(args) == 1:
                if not isinstance(args[0], (F.IdentExpr, F.IntLiteral)):
                    _refuse("a SIMD splat of an expression would evaluate it "
                            "once per lane; bind it to a name first")
                args = args * n
            if len(args) != n:
                _refuse(f"SIMD[DType.{dtype}, {n}] takes {n} lanes, not "
                        f"{len(args)}")
            return _tuple([_call(ctor, [M.copy_nodes(a)], e) for a in args], e)
        # `x.to_bits()`: the same lanes read as the unsigned type of that width.
        source = self.vector(fn, e.func.obj, env)
        dtype, n = self.shape_of(e.func.obj, env)
        return _tuple([_call(_DTYPES[dtype][1], [self.lane(source, i, e)], e)
                       for i in range(n)], e)

    def lane(self, source, i: int, at):
        if isinstance(source, F.TupleExpr):
            return source.elements[i]
        return _subscript(M.copy_nodes(source), i, at)

    def rewrite(self, fn, node, env):
        if isinstance(node, list):
            return [self.rewrite(fn, n, env) for n in node]
        if isinstance(node, tuple):
            return tuple(self.rewrite(fn, n, env) for n in node)
        if not dataclasses.is_dataclass(node):
            return node
        if isinstance(node, (F.AssignStmt, F.AugAssignStmt)):
            for part in _walk(node.target):
                if isinstance(part, F.SubscriptExpr) \
                        and self.shape_of(part.obj, env):
                    _refuse("a store to a SIMD vector's lane is not lowered: "
                            "the lanes are an immutable tuple")
        if isinstance(node, (F.VarDecl, F.AssignStmt)):
            name = node.name if isinstance(node, F.VarDecl) else (
                node.target.name
                if isinstance(node.target, F.IdentExpr) else None)
            if name in env:
                if self.shape_of(node.value, env) != env[name]:
                    _refuse(f"`{name}` holds a vector, and is bound here to "
                            f"something that is not one of its shape")
                node.value = self.vector(fn, node.value, env)
                node.type_ann = None
                return node
        if isinstance(node, F.SubscriptExpr):
            shape = self.shape_of(node.obj, env)
            if shape:
                source = self.vector(fn, node.obj, env)
                node.obj = source
                node.index = self.rewrite(fn, node.index, env)
                return _call(_DTYPES[shape[0]][0], [node], node)
        if isinstance(node, F.MemberExpr) and node.member == "length":
            shape = self.shape_of(node.obj, env)
            if shape:
                return F.IntLiteral(value=shape[1], line=node.line,
                                    col=node.col)
        if isinstance(node, F.CallExpr):
            f = node.func
            if isinstance(f, F.SubscriptExpr) and isinstance(f.obj, F.IdentExpr) \
                    and f.obj.name == "size_of" and not node.args \
                    and isinstance(f.index, F.MemberExpr) \
                    and f.index.member == "dtype":
                shape = self.shape_of(f.index.obj, env)
                if shape:
                    return F.IntLiteral(value=_DTYPES[shape[0]][2],
                                        line=node.line, col=node.col)
            found = self.callee(fn, node, env)
            if found:
                return self.rewrite_call(fn, node, env, *found)
            if self.shape_of(node, env):
                _refuse("a vector value is used where this path cannot hold "
                        "one: bind it to a name, index it, or pass it to a "
                        "function of this unit that declares it")
        if isinstance(node, F.IdentExpr) and node.name in env:
            _refuse(f"`{node.name}` is a SIMD vector, and only its lanes "
                    f"(`{node.name}[i]`), `.length`, `.to_bits()`, its "
                    f"dtype's size and passing it on are lowered; any other "
                    f"use would read its tuple of lanes as a different value")
        for field in dataclasses.fields(node):
            old = getattr(node, field.name)
            if isinstance(old, (list, tuple)) or dataclasses.is_dataclass(old):
                setattr(node, field.name, self.rewrite(fn, old, env))
        return node


def lower(stmts: list, extra_structs: list, scalar_type_of) -> tuple:
    """Lower this unit's vectors in place.

    Returns `(extra_structs, lifted)`: the imported declarations, those that
    gained an instantiation replaced by a private copy, and the instantiated
    imported methods as functions this unit compiles.
    `scalar_type_of(fn, expr)` answers the scalar constructor `expr` holds.
    """
    extra_structs = list(extra_structs or [])
    # A unit that declares its own `SIMD` means that one.
    if any(isinstance(s, F.StructDef) and s.name == "SIMD" for s in stmts):
        return extra_structs, []
    unit = _Unit(stmts, extra_structs, scalar_type_of)
    # Templates are never lowered or compiled unbound.
    templates = [(None, s) for s in unit.functions.values()
                 if _template_params(s)]
    templates += [(st, m) for st in unit.structs.values()
                  for m in (st.methods or []) if _template_params(m)]
    dropped = {id(fn) for _o, fn in templates}
    for owner, fn in ([(None, s) for s in list(unit.functions.values())]
                      + [(st.name, m) for st in list(unit.structs.values())
                         for m in list(st.methods or [])]):
        if id(fn) not in dropped and not M.is_left_out(fn):
            try:
                unit.lower(fn, owner)
            except CodegenError as refusal:
                # Named, so an imported module is built without this one body
                # (`uncompiled`) rather than refused whole.
                refusal.definition = fn.name if owner is None \
                    else M.method_function_name(owner, fn.name)
                raise
    unit.check_dropped_names([(o, m) for o, m in templates if o])
    stmts[:] = [s for s in stmts if id(s) not in dropped]
    for st in unit.structs.values():
        if any(id(m) in dropped for m in (st.methods or [])):
            st.methods = [m for m in st.methods if id(m) not in dropped]
    return ([unit.copied.get(s.name, s) for s in extra_structs], unit.lifted)
