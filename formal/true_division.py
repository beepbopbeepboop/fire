"""CPython's `/` in a `.py` unit: the quotient is a `float`, whatever divides.

A formal value is one 64-bit word and an integer's word and a double's word are
different things, so an operation has to know which it is given. `a / b` over two
integers is where that starts to matter in ordinary Python: its operands are
integers and its answer is not, and from there the answer travels through
assignments, parameters, returns, fields and containers.

So this is ONE rewrite of the AST both backends compile, made from ONE inference
over the whole unit:

  * `int / int` becomes a call to `_fire_int_truediv` (`_HELPERS`), which gives
    the correctly rounded quotient. Converting both operands first is right only
    while both are exact, up to 2**53; past it the helper divides in integers.
    Two literals are divided here;
  * a mixed `+`, `-`, `*` or `/` converts its integer operand with
    `Float64(n)`. That is what CPython's `float.__add__` and its siblings do, at
    every magnitude: they round the integer to the nearest double first;
  * a comparison of the two is exact in Python, so it is made against zero by
    `_fire_float_vs_int`: rounding keeps the order of two numbers that differ
    after it, and two that do not are compared as integers;
  * a value known to be a `float` says so where the emitters read a kind: in the
    parameter and return annotations, and through `_fire_float_word` (which
    returns its argument) at a read whose kind they could not see.

**What cannot be decided is refused by name.** One word holds one kind, so an
expression that is an `int` on one path and a `float` on another has no
lowering here, and an operand whose type nothing in the source states may not be
divided. The types come from every binding and every call the unit makes. An
annotation is only a hint in Python, so in a program it is used where the calls
do not say; in a library, whose callers are not visible, it is the only evidence.

A `.mojo` unit is not touched. Its `Int` is `Scalar[DType.int]`, whose
`__truediv__` is `pop.div` and yields an `Int` (`std/simd.mojo`), so `9 / 2` is
4 there and the host modules rely on that.
"""

import fire_compiler as F

import math

from formal import model as M

_DIV = "_fire_int_truediv"
_WORD = M.FLOAT_WORD_CALL
_ORDER = "_fire_float_vs_int"
_OURS = (_DIV, _WORD, _ORDER)

#: The callees this rewrite introduces: names of the image, never a capture.
INTRODUCED = frozenset({*_OURS, "Float64"})

_HELPERS = '''\
def _fire_int_truediv(a: Int, b: Int) -> Float64:
    if a <= 9007199254740992 and a >= -9007199254740992 and b <= 9007199254740992 and b >= -9007199254740992:
        return Float64(a) / Float64(b)
    lowest: Int = -9223372036854775807 - 1
    if b == lowest:
        return Float64(a) / -9223372036854775808.0
    if b == 1:
        return Float64(a)
    if b == -1:
        return -Float64(a)
    scale: Float64 = 1.0
    n: Int = a
    if a == lowest:
        n = 4611686018427387904
        scale = 2.0
    elif a < 0:
        n = 0 - a
    d: Int = b
    if b < 0:
        d = 0 - b
    if d == 0:
        return Float64(n) / 0.0
    q: Int = n // d
    r: Int = n - q * d
    while q < 18014398509481984 and (q > 0 or r > 0):
        q = q + q
        if r >= d - r:
            q = q + 1
            r = r - (d - r)
        else:
            r = r + r
        scale = scale * 0.5
    if r > 0:
        q = q | 1
    if (a < 0) != (b < 0):
        return -(Float64(q) * scale)
    return Float64(q) * scale

def _fire_float_word(x: Float64) -> Float64:
    return x

def _fire_float_vs_int(x: Float64, n: Int) -> Float64:
    d: Float64 = Float64(n)
    if x != d:
        return x - d
    if d >= 9223372036854775808.0:
        return 1.0
    return Float64(Int(d) - n)
'''

INT, FLOAT, STR, NONE, TOP = "int", "float", "str", "none", "top"
_I, _FL, _S, _N, _T = (frozenset({a}) for a in (INT, FLOAT, STR, NONE, TOP))
_EMPTY = frozenset()

_INT_ANN = frozenset(
    n for n, (_w, signed) in M.SCALAR_TYPE_WIDTHS.items()
    if signed is not None and n not in ("Float64", "Float32")
) | {"int", "Int", "bool", "Bool"}
_ARITH = ("+", "-", "*", "/")
_COMPARE = ("==", "!=", "<", "<=", ">", ">=", "is", "is not", "in", "not in")
#: The comparison that says the same with its operands exchanged.
_MIRROR = {"==": "==", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}
_DUNDER = {"+": "add", "-": "sub", "*": "mul", "/": "truediv",
           "//": "floordiv", "%": "mod", "**": "pow", "&": "and", "|": "or",
           "^": "xor", "<<": "lshift", ">>": "rshift", "@": "matmul",
           "==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt",
           ">=": "ge"}

#: Builtins that answer an integer, whatever they are given.
_INT_BUILTINS = frozenset({"int", "len", "ord", "hash", "id", "bool",
                           "isinstance", "issubclass", "callable", "any",
                           "all", "hasattr"})
_STR_BUILTINS = frozenset({"str", "repr", "chr", "hex", "bin", "oct", "input",
                           "ascii", "format", "String", M.FORMAT_FIELD_CALL})
_BOXES = frozenset({"list", "tuple", "set", "frozenset", "sorted", "reversed",
                    "iter"})
#: Builtins a float argument reaches with its kind: each emitter lowers it for a
#: double or refuses it by name.
_FLOAT_TAKERS = frozenset({"print", "float", "int", "bool", "str", "repr",
                           "abs", "round", "min", "max", "isinstance",
                           "Float64", M.FORMAT_FIELD_CALL})
#: …and those that read a container of floats without comparing its words.
_BOX_TAKERS = frozenset({"len", "enumerate", "zip", "reversed", "list",
                         "tuple", "isinstance", "iter"})
_BOX_METHODS = frozenset({"append", "insert", "extend", "pop", "clear", "copy",
                          "get", "keys", "values", "items", "reverse",
                          "setdefault", "popitem"})
_STR_TO_INT = frozenset({"find", "rfind", "index", "rindex", "count",
                         "startswith", "endswith", "isdigit", "isalpha",
                         "isalnum", "isspace", "isupper", "islower",
                         "isidentifier", "isnumeric", "isdecimal"})
_STR_TO_BOX = frozenset({"split", "rsplit", "splitlines", "partition",
                         "rpartition"})
_SCOPES = (F.FunctionDef, F.LambdaExpr, F.Comprehension)


def _refuse(why: str):
    from formal.arm64_codegen import CodegenError      # lazy — cycle
    raise CodegenError(why)


def _spell(node) -> str:
    try:
        return M.spelled(node)
    except Exception:                               # a node with no spelling
        return type(node).__name__


def _at(node, cls, **fields):
    return cls(line=getattr(node, "line", 0), col=getattr(node, "col", 0),
               **fields)


def _is_node(x) -> bool:
    return hasattr(x, "__dataclass_fields__")


def _words(types) -> str:
    names = {INT: "an int", FLOAT: "a float", STR: "a str", NONE: "None"}
    out = [names[a] for a in (INT, FLOAT, STR, NONE) if a in types]
    if any(isinstance(a, tuple) for a in types):
        out.append("an object")
    if TOP in types:
        out.append("something the source does not state")
    return " and ".join(out) or "nothing this unit ever stores"


def is_helper(name) -> bool:
    return name in _OURS


def _float_members(st) -> list:
    """The fields and methods another unit's class declares to be floats."""
    return [*getattr(st, "_float_fields", ())] + [
        f.name for f in st.fields
        if getattr(f, "type_ann", None) == "Float64"
        and getattr(f, "name", None)] + [
        m.name for m in M.struct_methods(st) if m.return_type == "Float64"]


class _Box:
    """The elements of one container display, constructor or iterator."""

    __slots__ = ("elem", "key", "items")

    def __init__(self):
        self.elem, self.key, self.items = _EMPTY, _EMPTY, None


class _Scope:
    __slots__ = ("node", "parent", "names", "globals", "nonlocals", "owner")

    def __init__(self, node, parent, owner=None):
        self.node, self.parent, self.owner = node, parent, owner
        self.names, self.globals, self.nonlocals = set(), set(), set()


class _Unit:
    """The inference. A type is a set of atoms: the scalars above,
    `("box", id)`, `("obj", class)`, `("cls", class)` and `("fn", id)`.
    Sets only grow, so the walk is repeated until none does."""

    def __init__(self, stmts, library, imported, modules, module_functions,
                 foreign_structs=()):
        self.stmts, self.library = stmts, library
        self.foreign: dict = {}
        self.foreign_floats: set = set()        # fields and methods, by name
        for st in foreign_structs or ():
            self.foreign[st.name] = st
            self.foreign_floats.update(_float_members(st))
        self.imported = imported or {}
        self.modules = modules
        self.module_functions = module_functions or {}
        self.functions: dict = {}
        self.structs: dict = {}
        self.methods: dict = {}
        self.defs: dict = {}
        self.boxes: dict = {}
        self.vars: dict = {}
        self.types: dict = {}
        self.scopes: dict = {}
        self.module = _Scope(None, None)
        self.called: set = set()
        self.changed = False
        self.foreign_float = False
        self.temporaries = 0
        self._declare(stmts, self.module, None)
        if library:
            for fid, fn in self.defs.items():
                self._open(fid, fn)
        self._solve()
        # What nothing in the program calls never runs with a value of its own;
        # an entry function is handed integers by the startup stub.
        for fid, fn in self.defs.items():
            if fid not in self.called:
                for name, ann in self._params(fn):
                    if not self.vars.get((fid, name)):
                        self._join((fid, name), self._annotation(ann) or _I)
        self._solve()

    # ── declarations ──

    def _declare(self, body, scope, owner):
        """Collect each scope's own names, without entering nested scopes."""
        for node in self._own(body):
            if isinstance(node, F.FunctionDef):
                scope.names.add(node.name)
                self._function(node, scope, None)
                if scope is self.module:
                    self.functions[node.name] = id(node)
            elif isinstance(node, F.StructDef):
                scope.names.add(node.name)
                self.structs[node.name] = node
                inner = _Scope(node, scope)
                for m in M.struct_methods(node):
                    self._function(m, scope, node)
                    self.methods.setdefault(m.name, []).append(id(m))
                self._declare([getattr(f, "value", None)
                               for f in node.fields], inner, None)
                self.scopes[id(node)] = inner
            elif isinstance(node, F.LambdaExpr):
                self._function(node, scope, owner)
            elif isinstance(node, F.Comprehension):
                inner = _Scope(node, scope)
                self.scopes[id(node)] = inner
                for g in node.generators:
                    inner.names.update(self._target_names(g.target))
                self._declare([node.element, node.value, node.generators],
                              inner, owner)
            elif isinstance(node, F.GlobalStmt):
                scope.globals.update(node.names)
                self.module.names.update(node.names)
            elif isinstance(node, F.NonlocalStmt):
                scope.nonlocals.update(node.names)
            elif isinstance(node, (F.AssignStmt, F.AugAssignStmt)):
                scope.names.update(self._target_names(node.target))
            elif isinstance(node, F.MultiAssignStmt):
                for t in node.targets:
                    scope.names.update(self._target_names(t))
            elif isinstance(node, (F.VarDecl, F.WalrusExpr)):
                scope.names.add(node.name)
            elif isinstance(node, F.ComptimeVarStmt):
                scope.names.add(node.target)
            elif isinstance(node, (F.ForStmt, F.ComptimeForStmt)):
                scope.names.update(self._target_names(node.target))
            elif isinstance(node, F.WithItem) and node.alias is not None:
                scope.names.update(self._target_names(node.alias))
            elif isinstance(node, F.TryStmt):
                scope.names.update(h.name for h in node.handlers or []
                                   if getattr(h, "name", None))

    def _function(self, fn, parent, owner):
        scope = _Scope(fn, parent, owner)
        self.defs[id(fn)] = fn
        self.scopes[id(fn)] = scope
        scope.names.update(n for n, _a in self._params(fn))
        self._declare(fn.body, scope, owner)

    @staticmethod
    def _params(fn):
        """`[(name, annotation)]`; a lambda's second slot is a default."""
        if isinstance(fn, F.LambdaExpr):
            return [(p[0].lstrip("*"), None) for p in fn.params or []]
        return [(p[0].lstrip("*"), p[1] if len(p) > 1 else None)
                for p in fn.params]

    def _own(self, body):
        """Nodes of `body` in source order, stopping at nested scopes."""
        if isinstance(body, (list, tuple)):
            for x in body:
                yield from self._own(x)
        elif isinstance(body, dict):
            yield from self._own(list(body.values()))
        elif _is_node(body):
            yield body
            if isinstance(body, F.FunctionDef):
                yield from self._own(body.param_defaults)
            elif isinstance(body, F.LambdaExpr):
                yield from self._own([p[1] for p in body.params or []
                                      if len(p) > 1 and _is_node(p[1])])
            elif isinstance(body, F.Comprehension):
                # The first iterable is evaluated outside; names in it are
                # found by falling through the inner scope.
                pass
            elif isinstance(body, F.StructDef):
                pass
            else:
                for name in M._node_field_names(body):
                    yield from self._own(getattr(body, name))

    def _target_names(self, target):
        if isinstance(target, F.IdentExpr):
            return [target.name]
        if isinstance(target, (F.TupleExpr, F.ListExpr)):
            return [n for e in target.elements for n in self._target_names(e)]
        if isinstance(target, F.UnaryOp):
            return self._target_names(target.operand)
        if isinstance(target, str):
            tree = M.for_target_tree(target)
            return self._tree_names(tree) if tree is not None else []
        return []

    def _tree_names(self, tree):
        if isinstance(tree, list):
            return [n for t in tree for n in self._tree_names(t)]
        return [tree.lstrip("*").strip()]

    def _open(self, fid, fn):
        """Callers this unit cannot see: the annotation is what there is."""
        self.called.add(fid)
        method = self.scopes[fid].owner is not None and isinstance(
            fn, F.FunctionDef)
        for i, (name, ann) in enumerate(self._params(fn)):
            if method and i == 0:
                continue
            # Python lets an int through `: float`, and a caller passing one
            # hands over an integer's word.
            known = _EMPTY if ann == "float" else self._annotation(ann)
            self._join((fid, name), known or _T)

    # ── the lattice ──

    def _join(self, key, types):
        old = self.vars.get(key, _EMPTY)
        if not types <= old:
            self.vars[key] = old | types
            self.changed = True

    def _box(self, node, tag=""):
        key = (id(node), tag)
        if key not in self.boxes:
            self.boxes[key] = _Box()
        return key

    def _fill(self, key, elem=_EMPTY, k=_EMPTY):
        box = self.boxes[key]
        if not elem <= box.elem:
            box.elem |= elem
            self.changed = True
        if not k <= box.key:
            box.key |= k
            self.changed = True
        return frozenset({("box", key)})

    def _made(self, node, elem, k=_EMPTY, tag=""):
        return self._fill(self._box(node, tag), elem, k)

    def holds_floats(self, types) -> bool:
        """Whether a container among `types` has a float in it, at any depth."""
        seen, todo = set(), list(self._boxes_of(types))
        while todo:
            box = todo.pop()
            if id(box) in seen:
                continue
            seen.add(id(box))
            held = box.elem | box.key
            if FLOAT in held:
                return True
            todo += self._boxes_of(held)
        return False

    def _boxes_of(self, types):
        return [self.boxes[a[1]] for a in types
                if isinstance(a, tuple) and a[0] == "box"]

    def _elements(self, types, node=None):
        """What iterating a value of `types` binds."""
        out = _EMPTY
        for a in types:
            if a == STR:
                out |= _S
            elif isinstance(a, tuple) and a[0] == "box":
                box = self.boxes[a[1]]
                out |= box.key or box.elem
            elif a != NONE:
                out |= _T
        return out

    def _annotation(self, ann):
        """The atoms an annotation states, or the empty set."""
        if not isinstance(ann, str) or not ann.strip():
            return _EMPTY
        text = ann.strip()
        if "|" in text and "[" not in text:
            parts = [self._annotation(p) for p in text.split("|")]
            return frozenset().union(*parts) if all(parts) else _EMPTY
        if text in _INT_ANN:
            return _I
        if text in ("float", "Float64"):
            return _FL
        if text in ("str", "String"):
            return _S
        if text == "None":
            return _N
        if text in self.structs:
            return frozenset({("obj", text)})
        head = M._strip_type_args(text)
        args = M._split_type_args(text) if "[" in text else []
        if head == "Optional" and len(args) == 1:
            inner = self._annotation(args[0])
            return inner | _N if inner else _EMPTY
        if head in ("list", "List", "set", "Set", "dict", "Dict", "tuple") \
                and args:
            key = ("annotation", text)
            if key not in self.boxes:
                self.boxes[key] = _Box()
                box = self.boxes[key]
                known = [self._annotation(a) or _T for a in args]
                box.elem = frozenset().union(*known)
                if head in ("dict", "Dict") and len(known) == 2:
                    box.key, box.elem = known
                if head == "tuple" and args[-1] != "...":
                    box.items = known
            return frozenset({("box", key)})
        return _EMPTY

    def _solve(self):
        while True:
            self.changed = False
            self._block(self.stmts, self.module)
            for fid, fn in self.defs.items():
                self._define(fid, fn)
            for st in self.structs.values():
                self._class(st)
            if not self.changed:
                return

    def _define(self, fid, fn):
        scope = self.scopes[fid]
        if isinstance(fn, F.LambdaExpr):
            for p in fn.params or []:
                if len(p) > 1 and _is_node(p[1]):
                    self._join((fid, p[0]), self.eval(p[1], scope.parent))
            body = fn.body[0] if isinstance(fn.body, list) else fn.body
            if isinstance(body, F.ReturnStmt):
                body = body.value
            self._join((fid, "return"), self.eval(body, scope))
            return
        for name, value in (fn.param_defaults or {}).items():
            if _is_node(value):
                self._join((fid, name.lstrip("*")),
                           self.eval(value, scope.parent))
        params = self._params(fn)
        if scope.owner is not None and params and not any(
                "staticmethod" in str(d) for d in fn.decorators):
            kind = "cls" if any("classmethod" in str(d)
                                for d in fn.decorators) else "obj"
            self._join((fid, params[0][0]),
                       frozenset({(kind, scope.owner.name)}))
        for p in fn.params:
            if p[0].startswith("*") and p[0] != "*":
                k = _S if p[0].startswith("**") else _EMPTY
                self._join((fid, p[0].lstrip("*")),
                           self._made(fn, _T, k, p[0]))
        if fn.name.startswith("__") and fn.name != "__init__" \
                and fn.name[2:-2].lstrip("ri") not in _DUNDER.values() \
                and fn.name[2:-2] not in _DUNDER.values():
            self._open_params(fid)             # called by syntax not read here
        self._block(fn.body, scope)
        if not M.returns_on_every_path(fn.body):
            self._join((fid, "return"), _N)

    def _open_params(self, fid):
        self.called.add(fid)
        fn = self.defs[fid]
        skip = self.scopes[fid].owner is not None \
            and isinstance(fn, F.FunctionDef)
        for name, _ann in self._params(fn)[1 if skip else 0:]:
            self._join((fid, name), _T)

    def _class(self, st):
        scope = self.scopes[id(st)]
        for f in st.fields:
            name = getattr(f, "name", None) or getattr(
                getattr(f, "target", None), "name", None)
            if name is None:
                continue
            value = getattr(f, "value", None)
            if value is not None:
                self._join(("attr", name), self.eval(value, scope))
            elif self.library:
                self._join(("attr", name), self._annotation(
                    getattr(f, "type_ann", None)) or _T)
        if self.library:
            for f in st.fields:
                name = getattr(f, "name", None) or getattr(
                    getattr(f, "target", None), "name", None)
                if name is not None:
                    self._join(("attr", name), self._annotation(
                        getattr(f, "type_ann", None)) or _T)

    # ── names ──

    def _home(self, name, scope):
        """The scope that binds `name` as `scope` sees it, or None."""
        if name in scope.globals:
            return self.module
        s = scope.parent if name in scope.nonlocals else scope
        while s is not None:
            if name in s.names and name not in s.globals \
                    and name not in s.nonlocals \
                    and not isinstance(s.node, F.StructDef):
                return s
            if name in s.globals:
                return self.module
            s = s.parent
        return None

    def _key(self, name, scope):
        home = self._home(name, scope)
        if home is None:
            return None
        return (id(home.node) if home.node is not None else "module", name)

    def _bind(self, target, types, scope):
        if isinstance(target, F.IdentExpr):
            self._join(self._key(target.name, scope) or ("module",
                                                         target.name), types)
        elif isinstance(target, (F.TupleExpr, F.ListExpr)):
            self._unpack(target.elements, types, scope, target)
        elif isinstance(target, F.UnaryOp):
            self._bind(target.operand, self._made(
                target, self._elements(types)), scope)
        elif isinstance(target, F.MemberExpr):
            self.eval(target.obj, scope)
            self._join(("attr", target.member), types)
        elif isinstance(target, F.SubscriptExpr):
            obj = self.eval(target.obj, scope)
            index = self.eval(target.index, scope)
            for a in obj:
                if isinstance(a, tuple) and a[0] == "box":
                    box = self.boxes[a[1]]
                    self._fill(a[1], types, index if box.key or a[1][1]
                               == "dict" else _EMPTY)
        elif isinstance(target, str):
            tree = M.for_target_tree(target)
            if tree is not None:
                self._bind_tree(tree, types, scope, target)
        elif target is not None and _is_node(target):
            self.eval(target, scope)

    def _bind_tree(self, tree, types, scope, node):
        if isinstance(tree, list):
            self._unpack(tree, types, scope, node)
        elif tree.startswith("*"):
            self._join(self._key(tree[1:].strip(), scope), self._made(
                scope.node or self, self._elements(types), tag=tree))
        else:
            self._join(self._key(tree, scope), types)

    def _unpack(self, targets, types, scope, node):
        def one(t, value):
            if isinstance(t, (str, list)):
                self._bind_tree(t, value, scope, node)
            else:
                self._bind(t, value, scope)
        starred = any((isinstance(t, str) and t.startswith("*"))
                      or isinstance(t, F.UnaryOp) for t in targets)
        for i, t in enumerate(targets):
            value = _EMPTY
            for a in types:
                box = self.boxes[a[1]] if isinstance(a, tuple) \
                    and a[0] == "box" else None
                if box is not None and box.items is not None and not starred \
                        and len(box.items) == len(targets):
                    value |= box.items[i]
                else:
                    value |= self._elements(frozenset({a}))
            if isinstance(t, str) and t.startswith("*") \
                    or isinstance(t, F.UnaryOp):
                value = types if value else _EMPTY
            one(t, value)

    # ── statements ──

    def _block(self, stmts, scope):
        for s in stmts or []:
            self._stmt(s, scope)

    def _stmt(self, s, scope):
        if isinstance(s, (F.FunctionDef, F.StructDef)):
            return
        if isinstance(s, F.AssignStmt):
            self._bind(s.target, self._declared(s, scope), scope)
        elif isinstance(s, F.VarDecl):
            if s.value is not None:
                self._join(self._key(s.name, scope), self._declared(s, scope))
        elif isinstance(s, F.ComptimeVarStmt):
            self._join(self._key(s.target, scope), self.eval(s.value, scope))
        elif isinstance(s, F.MultiAssignStmt):
            value = self.eval(s.value, scope)
            for t in s.targets:
                self._bind(t, value, scope)
        elif isinstance(s, F.AugAssignStmt):
            left = self.eval(s.target, scope)
            right = self.eval(s.value, scope)
            self._bind(s.target, self._binary(
                s.op.rstrip("=") or s.op, left, right, s), scope)
        elif isinstance(s, F.ReturnStmt):
            fn = scope
            while fn is not None and not isinstance(fn.node, (F.FunctionDef,
                                                              F.LambdaExpr)):
                fn = fn.parent
            value = self.eval(s.value, scope) if s.value is not None else _N
            if fn is not None:
                self._join((id(fn.node), "return"), value)
        elif isinstance(s, (F.ForStmt, F.ComptimeForStmt)):
            self._bind(s.target, self._elements(
                self.eval(s.iterable, scope)), scope)
            self._block(s.body, scope)
            self._block(getattr(s, "else_body", None), scope)
        elif isinstance(s, F.WithStmt):
            for item in s.items or []:
                held = self.eval(item.expr, scope)
                if item.alias is not None:
                    alias = item.alias
                    self._bind(alias, _T | held, scope)
            self._block(s.body, scope)
        elif isinstance(s, F.TryStmt):
            for h in s.handlers or []:
                if getattr(h, "name", None):
                    self._join(self._key(h.name, scope), _T)
                self._block(h.body, scope)
            self._block(s.body, scope)
            self._block(s.else_body, scope)
            self._block(s.finally_body, scope)
        else:
            self._children(s, scope)

    def _declared(self, s, scope):
        """A binding's value; its annotation only when the value says nothing."""
        value = self.eval(s.value, scope)
        if TOP in value:
            return (value - _T) | (self._annotation(s.type_ann) or _T)
        return value

    def _children(self, node, scope):
        for name in M._node_field_names(node):
            self._any(getattr(node, name), scope)

    def _any(self, value, scope):
        if isinstance(value, (list, tuple)):
            for v in value:
                self._any(v, scope)
        elif isinstance(value, dict):
            for v in value.values():
                self._any(v, scope)
        elif _is_node(value):
            if type(value).__name__.endswith("Stmt") \
                    or isinstance(value, (F.VarDecl, F.FunctionDef,
                                          F.StructDef)):
                self._stmt(value, scope)
            else:
                self.eval(value, scope)

    # ── expressions ──

    def eval(self, node, scope):
        types = self._eval(node, scope)
        self.types[id(node)] = types
        return types

    def of(self, node):
        return self.types.get(id(node), _T)

    def _eval(self, node, scope):
        if node is None:
            return _EMPTY
        if isinstance(node, (F.IntLiteral, F.BoolLiteral)):
            return _I
        if isinstance(node, F.FloatLiteral):
            return _FL
        if isinstance(node, F.StringLiteral):
            return _S
        if M.is_none_expr(node):
            return _N
        if isinstance(node, F.IdentExpr):
            return self._name(node.name, scope)
        if isinstance(node, F.BinaryOp):
            left = self.eval(node.left, scope)
            right = self.eval(node.right, scope)
            if node.op in ("and", "or"):
                return left | right
            return self._binary(node.op, left, right, node)
        if isinstance(node, F.UnaryOp):
            inner = self.eval(node.operand, scope)
            if node.op == "not":
                return _I
            if node.op in ("-", "+", "~"):
                return frozenset(a if a in (INT, FLOAT) else TOP
                                 for a in inner if a != NONE)
            return inner if node.op == "^" else _T
        if isinstance(node, F.CompareChain):
            for o in node.operands:
                self.eval(o, scope)
            return _I
        if isinstance(node, F.TernaryExpr):
            self.eval(node.condition, scope)
            return self.eval(node.then_val, scope) \
                | self.eval(node.else_val, scope)
        if isinstance(node, F.WalrusExpr):
            value = self.eval(node.value, scope)
            self._join(self._key(node.name, scope), value)
            return value
        if isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr)):
            items = [self.eval(e, scope) for e in node.elements]
            made = self._made(node, frozenset().union(*items))
            if isinstance(node, F.TupleExpr) and not any(
                    isinstance(e, F.UnaryOp) and e.op == "*"
                    for e in node.elements):
                self.boxes[(id(node), "")].items = items
            return made
        if isinstance(node, F.DictExpr):
            pairs = [(self.eval(k, scope) if k is not None else _T,
                      self.eval(v, scope)) for k, v in node.pairs]
            return self._made(node, frozenset().union(*[v for _k, v in pairs]),
                              frozenset().union(*[k for k, _v in pairs]),
                              "dict")
        if isinstance(node, F.Comprehension):
            inner = self.scopes[id(node)]
            for g in node.generators:
                self._bind(g.target, self._elements(
                    self.eval(g.iterable, inner)), inner)
                for c in g.conditions or []:
                    self.eval(c, inner)
            elem = self.eval(node.element, inner)
            if node.kind == "dict":
                return self._made(node, self.eval(node.value, inner), elem,
                                  "dict")
            return self._made(node, elem)
        if isinstance(node, F.LambdaExpr):
            return frozenset({("fn", id(node))})
        if isinstance(node, F.SubscriptExpr):
            return self._subscript(node, scope)
        if isinstance(node, F.SliceExpr):
            held = self.eval(node.obj, scope)
            for part in (node.start, node.stop, node.step):
                self.eval(part, scope)
            return self._copy(node, held)
        if isinstance(node, F.MemberExpr):
            return self._member(node, self.eval(node.obj, scope), scope)
        if isinstance(node, F.CallExpr):
            return self._call(node, scope)
        self._children(node, scope)
        return _T

    def _copy(self, node, types):
        out = frozenset(a for a in types if a in (STR, TOP))
        if any(isinstance(a, tuple) for a in types):
            out |= self._made(node, self._elements(types), tag="copy")
        return out

    def _name(self, name, scope):
        home = self._home(name, scope)
        if home is not None:
            if home is self.module or home.node is not None:
                key = self._key(name, scope)
                held = self.vars.get(key, _EMPTY)
                fid = None
                if home is self.module and name in self.functions:
                    fid = self.functions[name]
                elif home is not self.module:
                    fid = next((i for i, f in self.defs.items()
                                if isinstance(f, F.FunctionDef)
                                and f.name == name
                                and self.scopes[i].parent is home), None)
                if fid is not None:
                    held |= frozenset({("fn", fid)})
                if name in self.structs:
                    held |= frozenset({("cls", name)})
                ann = self._annotated_param(home, name)
                if ann and (TOP in held):
                    held = (held - _T) | ann
                return held
        return _T

    def _annotated_param(self, home, name):
        if isinstance(home.node, F.FunctionDef) and not self.library:
            return self._annotation(dict(self._params(home.node)).get(name))
        return _EMPTY

    def _subscript(self, node, scope):
        held = self.eval(node.obj, scope)
        self.eval(node.index, scope)
        out = _EMPTY
        at = node.index.value if isinstance(node.index, F.IntLiteral) else None
        for a in held:
            if a == STR:
                out |= _S
            elif isinstance(a, tuple) and a[0] == "box":
                box = self.boxes[a[1]]
                if isinstance(node.index, F.SliceExpr):
                    out |= self._copy(node, frozenset({a}))
                elif box.items is not None and isinstance(at, int) \
                        and 0 <= at < len(box.items):
                    out |= box.items[at]
                else:
                    out |= box.elem
            elif a != NONE:
                out |= _T
        return out

    def _member(self, node, held, scope):
        out = _EMPTY
        for a in held:
            if isinstance(a, tuple) and a[0] in ("obj", "cls"):
                out |= self.vars.get(("attr", node.member), _EMPTY)
                for fid in self.methods.get(node.member, ()):
                    fn = self.defs[fid]
                    if any("property" in str(d) for d in fn.decorators):
                        self.called.add(fid)
                        out |= self.vars.get((fid, "return"), _EMPTY)
                    else:
                        self._open_params(fid)
                        out |= _T
                if ("attr", node.member) not in self.vars \
                        and node.member not in self.methods:
                    out |= _T
            elif isinstance(a, tuple) and a[0] == "ext":
                st = self.foreign[a[1]]
                ann = next((f.type_ann for f in st.fields
                            if getattr(f, "name", None) == node.member), None)
                out |= self._stated(
                    getattr(st, "_float_fields", {}).get(node.member)
                    or self._annotation(ann) or _T)
            elif a != NONE:
                out |= self._unknown_member(node.member)
        return out

    def _stated(self, types):
        """`types`, which another unit's declaration states."""
        self.foreign_float |= FLOAT in types or self.holds_floats(types)
        return types

    def _unknown_member(self, name):
        """What `x.name` may be for an `x` of no known class: a class of another
        unit that declares a float by that name may be the one."""
        return self._stated(_T | _FL if name in self.foreign_floats else _T)

    def _binary(self, op, left, right, node):
        if op in _COMPARE:
            self._dunder(op, left, right, reflected=False)
            return _I
        left, right = left - _N, right - _N
        if not left or not right:
            return _EMPTY
        out = _T if TOP in left | right else _EMPTY
        left, right = left - _T, right - _T
        l_obj, r_obj = (frozenset(a for a in side if isinstance(a, tuple)
                                  and a[0] == "obj") for side in (left, right))
        if left and right and (l_obj or r_obj):
            # Methods are found by name, so one call answers for every class.
            own = self._dunder(op, left if r_obj else l_obj,
                               right if l_obj else r_obj)
            if own is not None:
                out |= own
                left, right = left - l_obj, right - r_obj
        boxes = frozenset(a for a in left | right
                          if isinstance(a, tuple) and a[0] == "box")
        if boxes and left and right and op in ("+", "*", "|", "&", "-", "^"):
            out |= self._made(node, self._elements(boxes), tag="joined")
            if left <= boxes or right <= boxes:
                return out
            left, right = left - boxes, right - boxes
        for a in left:
            for b in right:
                out |= self._pair(op, a, b)
        return out

    def _dunder(self, op, left, right, reflected=True):
        """What a unit's own operator methods answer; None if there are none."""
        if not any(isinstance(a, tuple) and a[0] == "obj"
                   for a in left | right):
            return None
        base = _DUNDER.get(op)
        out, found = _EMPTY, False
        names = [f"__{base}__", f"__i{base}__"] if base else []
        for name, arg in [(n, right) for n in names] + (
                [(f"__r{base}__", left)] if base and reflected else []):
            for fid in self.methods.get(name, ()):
                found = True
                self._apply(fid, [arg], [], bound=True)
                out |= self.vars.get((fid, "return"), _EMPTY)
        return out if found else None

    @staticmethod
    def _pair(op, a, b):
        number = (INT, FLOAT)
        if a in number and b in number:
            return _FL if FLOAT in (a, b) or op == "/" else _I
        if a == STR and (op == "%" or op == "+" and b == STR
                         or op == "*" and b == INT) \
                or a == INT and b == STR and op == "*":
            return _S
        return _T

    # ── calls ──

    def _call(self, node, scope):
        args = [self.eval(a, scope) for a in node.args]
        kwargs = [(k, self.eval(v, scope)) for k, v in node.kwargs]
        spread = any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                     for a in node.args) or any(
                         k is None or str(k).startswith("*")
                         for k, _v in kwargs)
        f = node.func
        if isinstance(f, F.MemberExpr):
            return self._method_call(node, f, args, kwargs, spread, scope)
        if not isinstance(f, F.IdentExpr):
            held = self.eval(f, scope)
        elif is_helper(f.name):
            return _FL
        elif self._home(f.name, scope) is not None:
            held = self._name(f.name, scope)
            self.types[id(f)] = held
        elif f.name in self.imported:
            return self._foreign(self.imported[f.name], args, kwargs)
        elif f.name in self.foreign:
            self._escape(args + [v for _k, v in kwargs])
            return frozenset({("ext", f.name)})
        else:
            return self._builtin(node, f.name, args, kwargs)
        return self._reach(held, args, kwargs, spread)

    def _reach(self, held, args, kwargs, spread):
        out = _EMPTY
        for a in held:
            kind = a[0] if isinstance(a, tuple) else None
            if kind == "fn":
                self._apply(a[1], args, kwargs, spread)
                out |= self.vars.get((a[1], "return"), _EMPTY)
            elif kind == "cls":
                self._construct(a[1], args, kwargs, spread)
                out |= frozenset({("obj", a[1])})
            elif a != NONE:
                self._escape(args + [v for _k, v in kwargs])
                out |= _T
        return out

    def _apply(self, fid, args, kwargs, spread=False, bound=False):
        self.called.add(fid)
        if spread:
            self._open_params(fid)
            return
        fn = self.defs[fid]
        raw = [p[0] for p in fn.params or []]
        if bound and raw and not any("staticmethod" in str(d) for d in
                                     getattr(fn, "decorators", ())):
            raw = raw[1:]
        rest = next((i for i, p in enumerate(raw) if p.startswith("*")),
                    len(raw))
        for name, value in zip(raw[:rest], args):
            self._join((fid, name), value)
        for name, value in kwargs:
            if name in raw:
                self._join((fid, name), value)

    def _construct(self, name, args, kwargs, spread):
        seen, todo = set(), [name]
        while todo:
            st = self.structs.get(todo.pop(0))
            if st is None or st.name in seen:
                continue
            seen.add(st.name)
            inits = [m for m in M.struct_methods(st) if m.name == "__init__"
                     and not getattr(m, "_synthesized", False)]
            if inits:
                for m in inits:
                    if id(m) in self.defs:
                        self._apply(id(m), args, kwargs, spread, bound=True)
                return
            todo += [str(b) for b in st.bases or []]
        # A dataclass or NamedTuple: the fields, in declaration order.
        st = self.structs.get(name)
        fields = [getattr(f, "name", None) or getattr(
            getattr(f, "target", None), "name", None) for f in st.fields]
        for field, value in [*zip(fields, args), *kwargs]:
            self._join(("attr", field), _T if spread else value)

    def _escape(self, values):
        """Values handed to code this unit cannot see."""
        for types in values:
            for a in types:
                if isinstance(a, tuple) and a[0] == "fn":
                    self._open_params(a[1])
                elif isinstance(a, tuple) and a[0] == "box" \
                        and TOP not in self.boxes[a[1]].elem:
                    self._fill(a[1], _T)

    def _foreign(self, fn, args, kwargs):
        self._escape(args + [v for _k, v in kwargs])
        return self._stated(
            self._annotation(getattr(fn, "return_type", None)) or _T)

    def _method_call(self, node, f, args, kwargs, spread, scope):
        name = f.member
        values = args + [v for _k, v in kwargs]
        if isinstance(f.obj, F.IdentExpr) \
                and self._home(f.obj.name, scope) is None:
            held = self.module_functions.get(f.obj.name) or {}
            if name in held:
                return self._foreign(held[name], args, kwargs)
            if name in self.foreign:
                self._escape(values)
                return frozenset({("ext", name)})
        inherited = isinstance(f.obj, F.CallExpr) and isinstance(
            f.obj.func, F.IdentExpr) and f.obj.func.name == "super"
        recv = self.eval(f.obj, scope)
        out = _EMPTY
        for a in recv:
            kind = a[0] if isinstance(a, tuple) else None
            if kind in ("obj", "cls") or inherited or a == TOP:
                found = self.methods.get(name, ())
                for fid in found:
                    # `Base.m(self, …)` passes the receiver itself.
                    self._apply(fid, args, kwargs, spread,
                                bound=kind != "cls" or not self._first_is_self(
                                    fid, args))
                    out |= self.vars.get((fid, "return"), _EMPTY)
                held = self.vars.get(("attr", name))
                if held and kind in ("obj", "cls"):
                    out |= self._reach(held, args, kwargs, spread)
                if a == TOP and not inherited or not found and not held:
                    self._escape(values)
                    out |= _T
            elif kind == "box":
                out |= self._box_method(node, a, name, args)
            elif a == STR:
                self._escape([v for v in values if v & _T])
                out |= (_I if name in _STR_TO_INT else self._made(
                    node, _S) if name in _STR_TO_BOX else _S)
            elif a == FLOAT and name == "is_integer":
                out |= _I
            elif kind == "ext":
                fn = next((m for m in M.struct_methods(self.foreign[a[1]])
                           if m.name == name), None)
                self._escape(values)
                out |= self._foreign(fn, [], []) if fn is not None else _T
            elif a != NONE:
                out |= self._unknown_member(name)
        return out

    def _first_is_self(self, fid, args):
        fn = self.defs[fid]
        return bool(args) and len(args) == len(fn.params) or bool(
            args and any(isinstance(a, tuple) and a[0] == "obj"
                         for a in args[0]))

    def _box_method(self, node, atom, name, args):
        box = self.boxes[atom[1]]
        me = frozenset({atom})
        if name in ("append", "add", "appendleft") and args:
            self._fill(atom[1], args[-1])
            return _N
        if name == "insert" and len(args) == 2:
            self._fill(atom[1], args[1])
            return _N
        if name in ("extend", "update", "union") and args:
            for b in self._boxes_of(args[0]):
                self._fill(atom[1], b.elem, b.key)
            if not self._boxes_of(args[0]):
                self._fill(atom[1], self._elements(args[0]))
            return me if name == "union" else _N
        if name in ("pop", "popleft"):
            return box.elem | (args[1] if len(args) > 1 else _EMPTY)
        if name == "get":
            return box.elem | (args[1] if len(args) > 1 else _N)
        if name == "setdefault" and len(args) == 2:
            self._fill(atom[1], args[1], args[0])
            return box.elem
        if name == "keys":
            return self._made(node, box.key, tag="keys")
        if name == "values":
            return self._made(node, box.elem, tag="values")
        if name in ("items", "popitem"):
            pair = self._made(node, box.key | box.elem, tag="pair")
            self.boxes[(id(node), "pair")].items = [box.key, box.elem]
            return pair if name == "popitem" else self._made(
                node, pair, tag="items")
        if name in ("copy", "difference", "intersection"):
            return self._made(node, box.elem, box.key, tag="copy")
        if name in ("index", "count"):
            return _I
        if name in ("clear", "remove", "discard", "sort", "reverse"):
            return _N
        self._escape([me] + args)
        return _T

    def _builtin(self, node, name, args, kwargs):
        if name in _INT_BUILTINS or name in _INT_ANN:
            return _I
        if name in ("float", "Float64"):
            return _FL
        if name in _STR_BUILTINS:
            return _S
        if name == "print":
            return _N
        if name == "range":
            return self._made(node, _I)
        if name in _BOXES:
            return self._made(node, self._elements(args[0])
                              if args else _EMPTY)
        if name == "dict" and not args and not kwargs:
            return self._made(node, _EMPTY, tag="dict")
        if name == "enumerate" and args:
            pair = self._made(node, _I | self._elements(args[0]), tag="pair")
            self.boxes[(id(node), "pair")].items = [_I, self._elements(args[0])]
            return self._made(node, pair)
        if name == "zip" and args:
            items = [self._elements(a) for a in args]
            pair = self._made(node, frozenset().union(*items), tag="pair")
            self.boxes[(id(node), "pair")].items = items
            return self._made(node, pair)
        if name == "abs" and args:
            return frozenset(a if a in (INT, FLOAT) else TOP for a in args[0])
        if name == "round" and args:
            return args[0] if len(args) > 1 else _I
        if name in ("min", "max") and args:
            if len(args) == 1:
                return self._elements(args[0])
            return frozenset().union(*args)
        if name == "sum" and args:
            # `sum([])` is the integer it starts from, whatever the elements.
            held = self._elements(args[0])
            return held | (args[1] if len(args) > 1 else _I)
        self._escape(args + [v for _k, v in kwargs])
        return _T


class _Rewrite:
    """The rewrite, from a finished inference."""

    def __init__(self, unit, strict):
        self.unit, self.strict = unit, strict
        self.used: set = set()
        self.first: list = []

    def run(self):
        u = self.unit
        self._block(u.stmts, u.module)
        for st in u.structs.values():
            for f in st.fields:
                if _is_node(getattr(f, "value", None)):
                    f.value = self.value(f.value, u.scopes[id(st)])
        for fid, fn in list(u.defs.items()):
            self._define(fid, fn)
        for body, stmt in self.first:
            body.insert(0, stmt)

    def _define(self, fid, fn):
        u, scope = self.unit, self.unit.scopes[fid]
        result = u.vars.get((fid, "return"), _EMPTY)
        floats = {n for n, _a in u._params(fn)
                  if u.vars.get((fid, n)) == _FL}
        if isinstance(fn, F.LambdaExpr):
            fn._float_params = floats
            fn._float_result = result == _FL
            fn.params = [(p[0], self.value(p[1], scope.parent))
                         if len(p) > 1 and _is_node(p[1]) else p
                         for p in fn.params or []]
            if isinstance(fn.body, list):
                self._block(fn.body, scope)
            else:
                fn.body = self.value(fn.body, scope)
            return
        for name, value in (fn.param_defaults or {}).items():
            if _is_node(value):
                fn.param_defaults[name] = self.value(value, scope.parent)
        fn.params = [(p[0], "Float64") + tuple(p[2:])
                     if p[0] in floats else p for p in fn.params]
        if result == _FL and fn.return_type in (None, "", "float"):
            fn.return_type = "Float64"
        elif self.strict and FLOAT in result:
            if result - _FL - _N:
                self._mixed(f"the result of `{fn.name}`", result)
            if self.unit.library and not fn.name.startswith("_"):
                _refuse(f"`{fn.name}` answers a float or None, and a unit that "
                        f"imports it reads one word that does not say which")
            if fn.return_type == "float":
                fn.return_type = None
        if self.unit.library and self.strict and not fn.name.startswith("_") \
                and u.holds_floats(result) and not u.holds_floats(
                    u._annotation(fn.return_type)):
            _refuse(f"`{fn.name}` answers a container that holds floats, and a "
                    f"unit that imports it is not told: it would read them as "
                    f"integers. Declare it (`-> list[float]`)")
        self._block(fn.body, scope)

    def _mixed(self, what, types):
        _refuse(f"{what} is {_words(types)}, depending on the path or the "
                f"call. One 64-bit word holds one kind on this path and nothing "
                f"in it says which, so the two would be read as each other. "
                f"`/` answers a float in Python: make the other side one as "
                f"well (`0.0`, `float(n)`)")

    # ── statements ──

    def _block(self, body, scope):
        if body:
            for i, s in enumerate(body):
                body[i] = self._stmt(s, scope)

    def _stmt(self, s, scope):
        if isinstance(s, (F.FunctionDef, F.StructDef)):
            return s
        if isinstance(s, F.AugAssignStmt):
            return self._augmented(s, scope)
        for name in M._node_field_names(s):
            if name in ("target", "targets"):
                setattr(s, name, self._target(getattr(s, name), scope))
            else:
                setattr(s, name, self._any(getattr(s, name), scope))
        return s

    def _any(self, value, scope):
        if isinstance(value, list):
            for i, v in enumerate(value):
                value[i] = self._any(v, scope)
            return value
        if isinstance(value, tuple):
            return tuple(self._any(v, scope) for v in value)
        if not _is_node(value):
            return value
        if type(value).__name__.endswith("Stmt") or isinstance(
                value, (F.VarDecl, F.FunctionDef, F.StructDef)):
            return self._stmt(value, scope)
        if isinstance(value, F.IdentExpr) and scope is None:
            return value
        if type(value).__name__ in ("WithItem", "ExceptHandler", "MatchCase",
                                    "MatchCaseIf", "Generator"):
            for name in M._node_field_names(value):
                if name not in ("alias", "target", "name", "exc_type"):
                    setattr(value, name, self._any(getattr(value, name),
                                                   scope))
            return value
        return self.value(value, scope)

    def _target(self, target, scope):
        """An assignment target: only what it reads is rewritten."""
        if isinstance(target, list):
            return [self._target(t, scope) for t in target]
        if isinstance(target, (F.TupleExpr, F.ListExpr)):
            target.elements = [self._target(t, scope)
                               for t in target.elements]
        elif isinstance(target, F.MemberExpr):
            target.obj = self.value(target.obj, scope)
        elif isinstance(target, F.SubscriptExpr):
            self._no_float_index(target)
            target.obj = self.value(target.obj, scope)
            target.index = self.value(target.index, scope)
        return target

    def _augmented(self, s, scope):
        u, op = self.unit, s.op.rstrip("=") or s.op
        left, right = u.of(s.target), u.of(s.value)
        if FLOAT not in left | right and op != "/":
            s.target = self._target(s.target, scope)
            s.value = self.value(s.value, scope)
            return s
        from formal.optional_cells import rereadable
        t = s.target
        if not (isinstance(t, F.IdentExpr)
                or isinstance(t, F.MemberExpr) and rereadable(t)
                or isinstance(t, F.SubscriptExpr) and rereadable(t.obj)
                and rereadable(t.index)):
            _refuse(f"`{_spell(t)} {op}= …` divides or adds a float in place, "
                    f"and its target would be evaluated twice; bind the "
                    f"container and the index to names first")
        return self._stmt(self.split_augmented(s, u), scope)

    @staticmethod
    def split_augmented(s, unit):
        """`t op= v` as `t = t op v`, with the types the inference gave it."""
        import copy
        op = s.op.rstrip("=") or s.op
        read = copy.deepcopy(s.target)
        for old, new in zip(M.iter_nodes(s.target), M.iter_nodes(read)):
            unit.types[id(new)] = unit.of(old)
        value = _at(s, F.BinaryOp, op=op, left=read, right=s.value)
        unit.types[id(value)] = unit._binary(op, unit.of(read),
                                             unit.of(s.value), value)
        unit.keep = getattr(unit, "keep", []) + [value]
        return _at(s, F.AssignStmt, target=s.target, value=value)

    # ── expressions ──

    def value(self, node, scope):
        """`node` rewritten, and saying what it holds where that is a float."""
        if not _is_node(node):
            return self._any(node, scope)
        types = self.unit.of(node)
        if self.strict and FLOAT in types and types - _FL - _N:
            self._mixed(f"`{_spell(node)}`", types)
        new = self._expr(node, types, scope)
        if self.strict and types == _FL and self._kind_is_lost(node, new,
                                                               scope):
            self.used.add(_WORD)
            return _at(node, F.CallExpr, func=_at(
                node, F.IdentExpr, name=_WORD), args=[new])
        return new

    def _kind_is_lost(self, node, new, scope):
        """Whether the emitters may not see that this read is a double."""
        if isinstance(new, F.CallExpr):
            return not (isinstance(new.func, F.IdentExpr) and (
                is_helper(new.func.name)
                or new.func.name in ("float", "Float64")))
        if isinstance(new, (F.MemberExpr, F.SubscriptExpr, F.WalrusExpr)):
            return True
        if not isinstance(node, F.IdentExpr):
            return False
        home = self.unit._home(node.name, scope)
        if home is None or not isinstance(home.node, F.FunctionDef) \
                or home is not scope:
            return True
        params = {n for n, _a in self.unit._params(home.node)}
        return node.name not in params | self._plainly_bound(home)

    def _plainly_bound(self, scope):
        """Names every binding of which is `name = value`."""
        plain, other = set(), set()
        for s in self.unit._own(scope.node.body):
            if isinstance(s, F.AssignStmt) and isinstance(s.target,
                                                          F.IdentExpr):
                plain.add(s.target.name)
            elif isinstance(s, F.VarDecl):
                plain.add(s.name)
            elif isinstance(s, (F.AssignStmt, F.ForStmt)):
                other.update(self.unit._target_names(s.target))
            elif isinstance(s, F.MultiAssignStmt):
                for t in s.targets:
                    other.update(self.unit._target_names(t))
            elif isinstance(s, F.WalrusExpr):
                other.add(s.name)
        return plain - other

    def _expr(self, node, types, scope):
        if isinstance(node, F.BinaryOp):
            return self._binary(node, scope)
        if isinstance(node, F.LambdaExpr):
            return node                                  # `_define` has it
        if isinstance(node, F.UnaryOp) and node.op == "+" and types == _FL:
            return self.value(node.operand, scope)
        if isinstance(node, F.Comprehension):
            inner = self.unit.scopes[id(node)]
            for g in node.generators:
                g.iterable = self.value(g.iterable, inner)
                g.conditions = [self.value(c, inner)
                                for c in g.conditions or []]
            node.element = self.value(node.element, inner)
            if node.value is not None:
                node.value = self.value(node.value, inner)
            return node
        if isinstance(node, F.CallExpr):
            return self._call(node, scope)
        if isinstance(node, F.CompareChain):
            return self._chain(node, scope)
        if isinstance(node, F.SubscriptExpr):
            self._no_float_index(node)
        if isinstance(node, F.SliceExpr):
            for part in (node.start, node.stop, node.step):
                if part is not None and FLOAT in self.unit.of(part):
                    self._not_an_int(part, f"a bound of `{_spell(node)}`")
        for name in M._node_field_names(node):
            setattr(node, name, self._any(getattr(node, name), scope))
        return node

    def _chain(self, node, scope):
        """`a < f() < b`: the middle is read by two links and made once."""
        u = self.unit
        floats = self.strict and any(FLOAT in u.of(o) for o in node.operands)
        operands = [self.value(o, scope) for o in node.operands]
        node.operands = operands
        if not floats or all(isinstance(o, (F.IdentExpr, F.FloatLiteral,
                                            F.IntLiteral))
                             for o in operands[1:-1]):
            return node
        if isinstance(scope.node, (F.LambdaExpr, F.Comprehension)):
            _refuse(f"`{_spell(node)}` compares a computed float twice, and has "
                    f"no statement here to bind it in; write the two "
                    f"comparisons out in a function")
        chained, left = None, operands[0]
        for i, op in enumerate(node.ops):
            right, again = operands[i + 1], operands[i + 1]
            if i + 1 < len(node.ops) and not isinstance(
                    right, (F.IdentExpr, F.FloatLiteral, F.IntLiteral)):
                u.temporaries += 1
                name = f"_fire_chained_{u.temporaries}"
                again = _at(right, F.IdentExpr, name=name)
                # The read-before-store check does not follow an `and`.
                self.first.append((
                    scope.node.body if scope.node is not None else u.stmts,
                    _at(node, F.AssignStmt, target=_at(
                        node, F.IdentExpr, name=name),
                        value=_at(node, F.FloatLiteral, value=0.0))))
                if u.of(node.operands[i + 1]) == _FL or isinstance(
                        right, F.CallExpr) and isinstance(
                            right.func, F.IdentExpr) and is_helper(
                                right.func.name):
                    self.used.add(_WORD)
                    again = _at(right, F.CallExpr, func=_at(
                        right, F.IdentExpr, name=_WORD), args=[again])
                right = _at(right, F.WalrusExpr, name=name, value=right)
            link = _at(node, F.BinaryOp, op=op, left=left, right=right)
            chained = link if chained is None else _at(
                node, F.BinaryOp, op="and", left=chained, right=link)
            left = again
        return chained

    def _no_float_index(self, node):
        u = self.unit
        if FLOAT not in u.of(node.index):
            return
        held = u.of(node.obj)
        if held and all(a == STR or isinstance(a, tuple) and a[0] == "box"
                        and not u.boxes[a[1]].key and a[1][1] != "dict"
                        for a in held):
            self._not_an_int(node.index, f"the index in `{_spell(node)}`")
        self._float_key(node.index, node)

    def _float_key(self, key, node):
        _refuse(f"`{_spell(key)}` is a float used as a key in `{_spell(node)}`, "
                f"and this path compares keys as words: 2 and 2.0 are one key in "
                f"Python and their words differ")

    def _not_an_int(self, node, where):
        _refuse(f"`{_spell(node)}` is a float and {where} takes an integer: "
                f"CPython raises `TypeError` for it. `/` always answers a "
                f"float; `//` answers an integer from two integers")

    def _binary(self, node, scope):
        u, op = self.unit, node.op
        left, right = u.of(node.left) - _N, u.of(node.right) - _N
        l_none, r_none = NONE in u.of(node.left), NONE in u.of(node.right)
        if op == "/":
            self._can_divide(node, left, right)
        if op in ("is", "is not", "==", "!=") and self.strict:
            for side in (node.left, node.right):
                if {FLOAT, NONE} <= u.of(side) and (
                        l_none and r_none or op.startswith("is")):
                    _refuse(f"`{_spell(node)}`: `{_spell(side)}` is a float or "
                            f"None, and this path holds None as the word of "
                            f"0.0, so the test cannot tell them apart. Say "
                            f"which it is with a bool beside it")
        if op in _COMPARE and self.strict:
            for side in (left, right):
                if any(FLOAT in b.elem | b.key for b in u._boxes_of(side)) \
                        and (op not in ("in", "not in") or left != _FL):
                    _refuse(f"`{_spell(node)}` compares the elements of a "
                            f"container of floats, which this path compares as "
                            f"words: 2 and 2.0 are equal and theirs differ")
        folded = self._quotient(node) if op == "/" else None
        if folded is not None:
            return folded
        node.left = self.value(node.left, scope)
        node.right = self.value(node.right, scope)
        if op == "/" and left == _I and right == _I:
            self.used.add(_DIV)
            args = [_at(a, F.BinaryOp, op="+", left=a, right=_at(
                a, F.IntLiteral, value=0)) if none else a
                    for a, none in ((node.left, l_none), (node.right, r_none))]
            return _at(node, F.CallExpr, func=_at(
                node, F.IdentExpr, name=_DIV), args=args)
        if op in _MIRROR and {left, right} == {_I, _FL}:
            if right == _FL:
                node.left, node.right = node.right, node.left
                node.op = op = _MIRROR[op]
            if isinstance(node.right, F.IntLiteral) \
                    and int(node.right.value) <= 1 << 53:
                node.right = self._double(node.right)
            else:
                self.used.add(_ORDER)
                node.left = _at(node, F.CallExpr, func=_at(
                    node, F.IdentExpr, name=_ORDER),
                    args=[node.left, node.right])
                node.right = _at(node, F.FloatLiteral, value=0.0)
            return node
        if op in _ARITH and {left, right} == {_I, _FL}:
            if left == _I:
                node.left = self._double(node.left)
            else:
                node.right = self._double(node.right)
        return node

    @staticmethod
    def _quotient(node):
        """Two integer literals, divided here. A zero divisor stops the run."""
        a, b = (M.fold_literal_expr(n) if isinstance(
            n, (F.IntLiteral, F.UnaryOp)) else None
            for n in (node.left, node.right))
        if type(a) is not int or type(b) is not int or b == 0:
            return None
        try:
            q = a / b
        except OverflowError:
            return None
        lit = _at(node, F.FloatLiteral, value=abs(q))
        # The sign of `0 / -5`, which is -0.0, is not one `<` can see.
        return lit if math.copysign(1.0, q) > 0 else _at(node, F.UnaryOp, op="-",
                                           operand=lit)

    @staticmethod
    def _double(node):
        if isinstance(node, F.IntLiteral):
            return _at(node, F.FloatLiteral, value=float(int(node.value)))
        return _at(node, F.CallExpr, func=_at(
            node, F.IdentExpr, name="Float64"), args=[node])

    def _can_divide(self, node, left, right):
        """Refuse a `/` whose operands are not known to be numbers."""
        if any(isinstance(a, tuple) and a[0] == "obj" for a in left | right):
            _refuse(f"`{_spell(node)}` divides an object of this unit, which is "
                    f"a call to its class's `__truediv__`, and this path does "
                    f"not make an operator a method call. Call the method by "
                    f"name")
        for side, types in ((node.left, left), (node.right, right)):
            if types in (_I, _FL):
                continue
            if types == _I | _FL:
                self._mixed(f"`{_spell(side)}` in `{_spell(node)}`", types)
            hint = ("Annotate it, or divide what `int(...)` or `float(...)` "
                    "answers")
            if self.unit.library:
                hint += (". The callers of a library are not visible to it, and "
                         "`: float` also admits an int")
            _refuse(f"`{_spell(node)}`: `{_spell(side)}` is {_words(types)}, "
                    f"and `/` divides integers one way and doubles another. "
                    f"{hint}")

    def _call(self, node, scope):
        u = self.unit
        f = node.func
        args = list(node.args) + [v for _k, v in node.kwargs]
        name = f.name if isinstance(f, F.IdentExpr) else None
        if self.strict and not is_helper(name):
            builtin = name is not None and u._home(name, scope) is None \
                and name not in u.imported
            for a in args:
                self._argument(node, a, builtin, name, scope)
        if isinstance(f, F.MemberExpr):
            if self.strict and f.member not in _BOX_METHODS and any(
                    FLOAT in b.elem | b.key
                    for b in u._boxes_of(u.of(f.obj))):
                _refuse(f"`{_spell(f)}` compares or prints the elements of a "
                        f"container of floats, which this path holds as words")
            f.obj = self.value(f.obj, scope)
        elif name is None:
            node.func = self.value(f, scope)
        node.args = [self.value(a, scope) for a in node.args]
        node.kwargs = [(k, self.value(v, scope)) for k, v in node.kwargs]
        return node

    def _argument(self, call, arg, builtin, name, scope):
        """Refuse a float handed to something that would read it as a word."""
        u, types = self.unit, self.unit.of(arg)
        floats_inside = any(FLOAT in b.elem | b.key for b in u._boxes_of(types))
        if builtin:
            if FLOAT in types and name not in _FLOAT_TAKERS:
                if name in ("range", "chr", "hex", "bin", "oct", "len", "ord"):
                    self._not_an_int(arg, f"`{name}`")
                _refuse(f"`{_spell(call)}`: `{_spell(arg)}` is a float, and "
                        f"`{name}` is not known here to take one")
            if name in ("print", M.FORMAT_FIELD_CALL, "str", "repr") \
                    and types == _FL | _N and not (
                        isinstance(arg, F.CallExpr) and isinstance(
                            arg.func, F.IdentExpr)
                        and arg.func.name in u.functions):
                _refuse(f"`{_spell(arg)}` is a float or None, and this path "
                        f"holds None as the word of 0.0, so it cannot say which "
                        f"to print. Keep a bool beside it that says")
            if floats_inside and name not in _BOX_TAKERS:
                _refuse(f"`{_spell(call)}`: `{_spell(arg)}` is a container of "
                        f"floats, and `{name}` would read its elements as "
                        f"integers")
            return
        if not (FLOAT in types or floats_inside):
            return
        f = call.func
        fn = None
        if name in u.imported and u._home(name, scope) is None:
            fn = u.imported[name]
        elif isinstance(f, F.MemberExpr):
            if u._boxes_of(u.of(f.obj)):
                return                                   # `_call` asks those
            if isinstance(f.obj, F.IdentExpr) \
                    and u._home(f.obj.name, scope) is None:
                fn = (u.module_functions.get(f.obj.name) or {}).get(f.member)
            if fn is None and f.member in u.methods \
                    and TOP not in u.of(f.obj):
                return
        elif name is not None and u._home(name, scope) is not None \
                and TOP not in u._name(name, scope):
            return
        elif name is None and TOP not in u.of(f):
            return
        if fn is not None and FLOAT in types:
            declared = {p[0]: p[1] if len(p) > 1 else None for p in fn.params}
            key = next((k for k, v in call.kwargs if v is arg), None)
            at = next((i for i, v in enumerate(call.args) if v is arg), None)
            ann = declared.get(key) if key is not None else (
                list(declared.values())[at]
                if at is not None and at < len(declared) else None)
            if ann == "Float64":
                return
        _refuse(f"`{_spell(call)}`: `{_spell(arg)}` is "
                + ("a float" if FLOAT in types else "a container of floats")
                + f", and `{_spell(f)}` is not declared here to take one, so it "
                f"would read the word as an integer")


def _mentions_float(ann) -> bool:
    return isinstance(ann, str) and "float" in ann.lower()


def _divides(stmts) -> bool:
    return any(isinstance(n, F.BinaryOp) and n.op == "/"
               or isinstance(n, F.AugAssignStmt) and n.op in ("/", "/=")
               for n in _everything(stmts))


def _everything(node):
    """`M.iter_nodes`, and the defaults and lambda bodies it may not enter."""
    if isinstance(node, (list, tuple)):
        for x in node:
            yield from _everything(x)
    elif isinstance(node, dict):
        yield from _everything(list(node.values()))
    elif _is_node(node):
        yield node
        for name in M._node_field_names(node):
            yield from _everything(getattr(node, name))


def _converts(unit, stmts) -> bool:
    """Whether the unit makes a float this path did not use to make: an integer
    `/`, a mixed operation, or a call to another unit that answers one."""
    if unit.foreign_float:
        return True
    for n in _everything(stmts):
        if isinstance(n, F.BinaryOp):
            op, left, right = n.op, unit.of(n.left), unit.of(n.right)
        elif isinstance(n, F.AugAssignStmt):
            op, left, right = (n.op.rstrip("=") or n.op, unit.of(n.target),
                               unit.of(n.value))
        else:
            continue
        if op == "/" and not (left == _FL and right == _FL):
            return True
        if op in _ARITH and {left - _N, right - _N} == {_I, _FL}:
            return True
    return False


def _unpack_floats(unit) -> bool:
    """`p, q = n / 2, n` as one assignment per name, by way of temporaries: a
    name bound out of a tuple has the tuple's kind, not its element's."""
    changed = False
    for body in list(_bodies(unit.stmts)):
        i = 0
        while i < len(body):
            s, i = body[i], i + 1
            if not (isinstance(s, F.AssignStmt)
                    and isinstance(s.target, (F.TupleExpr, F.ListExpr))
                    and isinstance(s.value, (F.TupleExpr, F.ListExpr))):
                continue
            names, values = s.target.elements, s.value.elements
            if len(names) != len(values) \
                    or not all(isinstance(n, F.IdentExpr) for n in names) \
                    or any(isinstance(v, F.UnaryOp) and v.op == "*"
                           for v in values) \
                    or not any(FLOAT in unit.of(v) for v in values):
                continue
            changed = True
            held, given = [], []
            for name, value in zip(names, values):
                unit.temporaries += 1
                spare = f"_fire_unpacked_{unit.temporaries}"
                held.append(_at(s, F.AssignStmt, target=_at(
                    s, F.IdentExpr, name=spare), value=value))
                given.append(_at(s, F.AssignStmt, target=name, value=_at(
                    s, F.IdentExpr, name=spare)))
            body[i - 1:i] = held + given
            i += 2 * len(names) - 1
    return changed


def _bodies(stmts):
    """`stmts` and every statement list under it."""
    yield stmts
    for n in _everything(stmts):
        for name in M._node_field_names(n):
            held = getattr(n, name)
            if isinstance(held, list) and held and all(
                    type(x).__name__.endswith("Stmt")
                    or isinstance(x, (F.VarDecl, F.FunctionDef, F.StructDef))
                    for x in held):
                yield held


def _split_rebound(unit) -> bool:
    """Give a name one kind at a time: `x = 9; x = x / 2` binds two names.

    Only a binding that is itself a statement of the function's body splits the
    name: everything after it runs after it, and everything before it before."""
    changed = False
    captured: dict = {}
    for scope in unit.scopes.values():
        for node in unit._own(getattr(scope.node, "body", None)
                              if not isinstance(scope.node, F.Comprehension)
                              else [scope.node.element, scope.node.value,
                                    scope.node.generators]):
            if isinstance(node, F.IdentExpr):
                home = unit._home(node.name, scope)
                if home is not None and home is not scope:
                    captured.setdefault(id(home), set()).add(node.name)
        for name in scope.globals | scope.nonlocals:
            captured.setdefault(id(unit.module), set()).add(name)
            home = unit._home(name, scope)
            if home is not None:
                captured.setdefault(id(home), set()).add(name)
    homes = [(s, s.node.body) for s in unit.scopes.values()
             if isinstance(s.node, F.FunctionDef)]
    if not unit.library:
        homes.append((unit.module, unit.stmts))
    for scope, body in homes:
        names = {n for n in scope.names - scope.globals - scope.nonlocals
                 - captured.get(id(scope), set())
                 if FLOAT in unit.vars.get(unit._key(n, scope), _EMPTY)
                 and {INT, NONE} & unit.vars[unit._key(n, scope)]}
        for s in unit._own(body):
            # A name bound any other way keeps its one slot.
            if isinstance(s, (F.ForStmt, F.ComptimeForStmt)):
                names -= set(unit._target_names(s.target))
            elif isinstance(s, F.AssignStmt) and not isinstance(
                    s.target, F.IdentExpr):
                names -= set(unit._target_names(s.target))
            elif isinstance(s, F.MultiAssignStmt):
                for t in s.targets:
                    names -= set(unit._target_names(t))
            elif isinstance(s, (F.WalrusExpr, F.FunctionDef, F.StructDef)):
                names.discard(s.name)
            elif isinstance(s, F.ComptimeVarStmt):
                names.discard(s.target)
            elif isinstance(s, F.WithItem) and s.alias is not None:
                names -= set(unit._target_names(s.alias))
            elif isinstance(s, F.TryStmt):
                names -= {getattr(h, "name", None) for h in s.handlers or []}
            elif isinstance(s, F.DelStmt):
                for t in s.targets:
                    names -= set(unit._target_names(t))
        for name in sorted(names):
            changed |= _split_name(unit, scope, body, name)
    return changed


def _split_name(unit, scope, body, name) -> bool:
    params = {n for n, _a in unit._params(scope.node)} \
        if scope.node is not None else set()
    current, count, bound = name, 0, name in params
    for i, s in enumerate(body):
        if isinstance(s, F.AugAssignStmt) and isinstance(s.target, F.IdentExpr) \
                and s.target.name == name:
            s = body[i] = _Rewrite.split_augmented(s, unit)
        target = s.target if isinstance(s, F.AssignStmt) else None
        here = isinstance(target, F.IdentExpr) and target.name == name \
            or isinstance(s, F.VarDecl) and s.name == name
        reads = s.value if here else s
        for node in unit._own([reads]):
            if isinstance(node, F.IdentExpr) and node.name == name:
                node.name = current
            elif isinstance(node, F.VarDecl) and node.name == name:
                node.name = current
        if here:
            if bound:
                count += 1
                current = f"{name}__rebound{count}"
                while current in scope.names:
                    current += "_"
            bound = True
            if target is not None:
                target.name = current
            else:
                s.name = current
        elif any(isinstance(n, (F.AssignStmt, F.AugAssignStmt))
                 and isinstance(n.target, F.IdentExpr)
                 and n.target.name == current
                 or isinstance(n, F.VarDecl) and n.name == current
                 for n in unit._own([s])):
            bound = True
    return count > 0


def lower(stmts, source_path=None, library=False, imported=None, modules=(),
          module_functions=None, foreign_structs=()) -> None:
    """Rewrite `stmts` in place; a unit that is not Python is left alone."""
    if not str(source_path or "").endswith(".py"):
        return
    if any(isinstance(s, F.FunctionDef) and is_helper(s.name) for s in stmts):
        return                                       # this parse has been here
    divides = _divides(stmts)
    foreign = list((imported or {}).values()) + [
        fn for held in (module_functions or {}).values()
        for fn in held.values()]
    if not divides and not any(
            isinstance(n, F.FloatLiteral) for n in _everything(stmts)) \
            and not any(_mentions_float(fn.return_type) for fn in foreign) \
            and not any(_float_members(st) for st in foreign_structs or ()):
        return

    def infer():
        return _Unit(stmts, library, imported, modules, module_functions,
                     foreign_structs)

    unit = infer()
    if _converts(unit, stmts):
        if _unpack_floats(unit):
            unit = infer()
        if _split_rebound(unit):
            unit = infer()
    strict = _converts(unit, stmts)
    work = _Rewrite(unit, strict)
    work.run()
    for n in _everything(stmts):
        if isinstance(n, F.BinaryOp) and n.op == "/" \
                and id(n) not in unit.types:
            _refuse(f"`{_spell(n)}` is written where this path does not read "
                    f"types, so nothing says what it divides")
    if work.used:
        parsed = F.Parser(F.py_tokenize(_HELPERS)).parse_module()
        stmts += [fn for fn in parsed if fn.name in work.used]


def declare_results(stmts, path) -> None:
    """Say `-> Float64` on each function of a library that answers a float.

    An importer reads the library's declarations, not its bodies, and Python
    source need not declare what `return n / 2` makes."""
    if not path.endswith(".py") or not _divides(stmts):
        return
    unit = _Unit(stmts, True, None, (), None)
    for fid, fn in unit.defs.items():
        if isinstance(fn, F.FunctionDef) \
                and unit.vars.get((fid, "return")) == _FL \
                and fn.return_type in (None, "", "float"):
            fn.return_type = "Float64"
    fields = {key[1]: frozenset(a if isinstance(a, str) else TOP for a in held)
              for key, held in unit.vars.items()
              if key[0] == "attr" and FLOAT in held}
    for st in unit.structs.values():
        st._float_fields = fields
