"""A Python program whose operators on objects are written as calls.

    class R:
        def __bool__(self): return self.n > 3
    if x: ...

`formal/python_objects.py` compiles values that say what they are, but not a
class whose methods Python itself asks: its runtime works on the built-in kinds.
Here such a method gets an ordinary name, and each expression that may ask it a
function that looks: is the value an object of a class that has the method, then
call it, else the operation as it was.

    def _truth(x):
        if isinstance(x, (R,)): return x._bool()
        return bool(x)
    if _truth(x): ...

Only the operations some class of the program defines are rewritten. `plainly`
answers None where a method would be missed: one it does not know, or one that a
built-in asks which has no such function here (the elements of a set, `.index`
of a list)."""

import ast

_BINARY = {ast.Add: ("add", "+"), ast.Sub: ("sub", "-"), ast.Mult: ("mul", "*"),
           ast.Div: ("truediv", "/"), ast.FloorDiv: ("floordiv", "//"),
           ast.Mod: ("mod", "%"), ast.Pow: ("pow", "**"),
           ast.LShift: ("lshift", "<<"), ast.RShift: ("rshift", ">>"),
           ast.BitAnd: ("and", "&"), ast.BitOr: ("or", "|"),
           ast.BitXor: ("xor", "^")}
_COMPARED = {ast.Lt: ("lt", "<", "gt"), ast.LtE: ("le", "<=", "ge"),
             ast.Gt: ("gt", ">", "lt"), ast.GtE: ("ge", ">=", "le"),
             ast.Eq: ("eq", "==", "eq"), ast.NotEq: ("ne", "!=", "ne")}
_UNARY = {ast.USub: ("neg", "-"), ast.UAdd: ("pos", "+"),
          ast.Invert: ("invert", "~")}
_KEPT = ("__init__", "__repr__", "__str__")
_NAMES = {f"__{n}__" for n, _s in _BINARY.values()} \
    | {f"__r{n}__" for n, _s in _BINARY.values()} \
    | {f"__{n[0]}__" for n in (*_COMPARED.values(), *_UNARY.values())} \
    | {"__bool__", "__len__", "__contains__", "__getitem__", "__setitem__"}
_P = "_asks_"


class _Declined(Exception):
    pass


def _name(n):
    return ast.Name(n, ast.Load())


def _call(f, *args):
    return ast.Call(_name(_P + f), list(args), [])


def _is_simple(node) -> bool:
    """Whether reading it twice is reading it once."""
    return isinstance(node, (ast.Name, ast.Constant)) \
        or isinstance(node, ast.UnaryOp) and _is_simple(node.operand)


class _Rewriter(ast.NodeTransformer):
    def __init__(self, tree):
        self.classes = [n for n in ast.walk(tree)
                        if isinstance(n, ast.ClassDef)]
        #: `{method: the classes that define it}`
        self.having = {}
        own = {c.name for c in self.classes}
        for c in self.classes:
            mine = {s.name: s for s in c.body
                    if isinstance(s, ast.FunctionDef)}
            for n, s in mine.items():
                if not (n.startswith("__") and n.endswith("__")) \
                        or n in _KEPT:
                    continue
                if n not in _NAMES or s.decorator_list:
                    raise _Declined
                self.having.setdefault(n, []).append(c.name)
                # An object of a derived class is asked before one of its base.
                if any(getattr(b, "id", None) in own for b in c.bases) and (
                        n.startswith("__r") and n != "__rshift__"
                        or n in ("__eq__", "__ne__", "__lt__", "__le__",
                                 "__gt__", "__ge__")):
                    raise _Declined
        self.used = set()
        self.truths = bool({"__bool__", "__len__"} & set(self.having))
        self.equal = bool({"__eq__", "__ne__"} & set(self.having))
        self.ordered = bool({"__lt__", "__gt__"} & set(self.having))
        self.methods = {s.name for c in self.classes for s in c.body
                        if isinstance(s, ast.FunctionDef)}

    def has(self, *names) -> bool:
        return any(f"__{n}__" in self.having for n in names)

    def ask(self, helper, *args):
        self.used.add(helper)
        return _call(helper, *args)

    # What a truth test asks.
    def test(self, node):
        if not self.truths:
            return self.visit(node)
        if isinstance(node, ast.BoolOp):
            return ast.BoolOp(node.op, [self.test(v) for v in node.values])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return ast.UnaryOp(node.op, self.test(node.operand))
        made = self.visit(node)
        if self._is_truth(node):
            return made
        return self.ask("truth", made)

    def _is_truth(self, node) -> bool:
        """Whether the value of `node` is a bool or a number for certain."""
        return isinstance(node, ast.Constant) \
            or isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) \
            or isinstance(node, ast.Compare) and all(
                isinstance(o, (ast.Is, ast.IsNot, ast.In, ast.NotIn))
                or not self.has(*_COMPARED[type(o)][::2]) for o in node.ops) \
            or isinstance(node, ast.Call) and getattr(
                node.func, "id", None) in ("isinstance", "len", "bool", "any",
                                           "all")

    def _tested(self, node):
        test = self.test(node.test)
        node.test = ast.Constant(None)
        node = self.generic_visit(node)
        node.test = test
        return node

    visit_If = visit_While = visit_IfExp = visit_Assert = _tested

    def visit_comprehension(self, node):
        node.iter = self.visit(node.iter)
        node.target = self.visit(node.target)
        node.ifs = [self.test(x) for x in node.ifs]
        return node

    def visit_BoolOp(self, node):
        if not self.truths:
            return self.generic_visit(node)
        out = self.visit(node.values[-1])
        kind = "both" if isinstance(node.op, ast.And) else "either"
        for v in reversed(node.values[:-1]):
            if self._is_truth(v):
                out = ast.BoolOp(node.op, [self.visit(v), out])
            else:
                if any(isinstance(x, (ast.NamedExpr, ast.Await, ast.Yield))
                       for x in ast.walk(out)):
                    raise _Declined
                out = self.ask(kind, self.visit(v), ast.Lambda(
                    ast.arguments([], [], None, [], [], None, []), out))
        return out

    # Operators.
    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not):
            return ast.UnaryOp(node.op, self.test(node.operand))
        node = self.generic_visit(node)
        name = _UNARY[type(node.op)][0]
        return self.ask(name, node.operand) if self.has(name) else node

    def visit_BinOp(self, node):
        node = self.generic_visit(node)
        name = _BINARY[type(node.op)][0]
        return self.ask(name, node.left, node.right) \
            if self.has(name, "r" + name) else node

    def _compared(self, op, a, b):
        if isinstance(op, (ast.In, ast.NotIn)):
            if not (self.has("contains") or self.equal):
                return ast.Compare(a, [op], [b])
            made = self.ask("within", a, b)
            return made if isinstance(op, ast.In) \
                else ast.UnaryOp(ast.Not(), made)
        if isinstance(op, (ast.Is, ast.IsNot)):
            return ast.Compare(a, [op], [b])
        name, _s, back = _COMPARED[type(op)]
        if self.equal if name in ("eq", "ne") else self.has(name, back):
            return self.ask(name, a, b)
        return ast.Compare(a, [op], [b])

    def visit_Compare(self, node):
        node = self.generic_visit(node)
        left, parts = node.left, []
        if len(node.ops) > 1 and not all(map(_is_simple,
                                             node.comparators[:-1])):
            raise _Declined
        for op, right in zip(node.ops, node.comparators):
            parts.append(self._compared(op, left, right))
            left = right
        if len(parts) == 1:
            return parts[0]
        if self.truths:
            parts = [self.ask("truth", p) for p in parts]
        return ast.BoolOp(ast.And(), parts)

    def visit_AugAssign(self, node):
        name = _BINARY.get(type(node.op), (None,))[0]
        t = node.target
        item = isinstance(t, ast.Subscript) and self.has("getitem", "setitem")
        if not item and not self.has(name, "r" + name):
            return self.generic_visit(node)
        if not (isinstance(t, ast.Name)
                or isinstance(t, ast.Attribute) and _is_simple(t.value)
                or isinstance(t, ast.Subscript) and _is_simple(t.value)
                and _is_simple(t.slice)):
            raise _Declined
        read = ast.parse(ast.unparse(t), mode="eval").body
        self.used.add(name)
        return self.visit_Assign(ast.Assign([t], _Made(_call(
            "i" + name, self.visit(read), self.visit(node.value)))))

    def visit__Made(self, node):
        return node.value

    def visit_Assign(self, node):
        for t in node.targets:
            for n in ast.walk(t):
                if isinstance(n, ast.Subscript) and self.has("setitem") \
                        and isinstance(n.ctx, ast.Store) \
                        and (n is not t or len(node.targets) > 1):
                    raise _Declined
        t = node.targets[0]
        node.value = self.visit(node.value)
        if isinstance(t, ast.Subscript) and self.has("setitem") \
                and not isinstance(t.slice, ast.Slice):
            return ast.Expr(self.ask("put", node.value, self.visit(t.value),
                                     self.visit(t.slice)))
        node.targets = [self.visit(t) for t in node.targets]
        return node

    def visit_Subscript(self, node):
        node = self.generic_visit(node)
        if isinstance(node.ctx, ast.Load) and self.has("getitem") \
                and not isinstance(node.slice, ast.Slice):
            return self.ask("item", node.value, node.slice)
        return node

    # Built-ins that ask.
    def visit_Call(self, node):
        name = getattr(node.func, "id", None)
        plain = not node.keywords and not any(
            isinstance(a, ast.Starred) for a in node.args)
        one = plain and len(node.args) == 1
        if name == "bool" and one and self.truths:
            return ast.Call(_name("bool"), [self.test(node.args[0])], [])
        if name in ("any", "all") and one and self.truths:
            of = node.args[0]
            if not isinstance(of, ast.GeneratorExp):
                of = ast.GeneratorExp(_name("v"), [ast.comprehension(
                    ast.Name("v", ast.Store()), of, [], 0)])
            of.elt = _Made(self.test(of.elt))
            return ast.Call(node.func, [self.visit(of)], [])
        if name == "len" and one and self.has("len"):
            return self.ask("len", self.visit(node.args[0]))
        if name == "filter" and self.truths:
            raise _Declined
        if name == "sum" and plain and node.args and self.has("add", "radd"):
            args = [self.visit(a) for a in node.args]
            return self.ask("sum", *args, *([ast.Constant(0)] * (
                2 - len(args))))
        if self.ordered and (name in ("sorted", "min", "max")
                             or getattr(node.func, "attr", None) == "sort"
                             and "sort" not in self.methods):
            return self._sorted(node, name, plain)
        return self.generic_visit(node)

    def _sorted(self, node, name, plain):
        given = {k.arg: self.visit(k.value) for k in node.keywords}
        args = [self.visit(a) for a in node.args]
        if set(given) - {"key", "reverse"} or name in ("min", "max") \
                and not plain or any(isinstance(a, ast.Starred) for a in args):
            raise _Declined
        self.used.update(("lt", "sorted"))
        if name in ("min", "max"):
            return self.ask(name, args[0] if len(args) == 1
                            else ast.List(args, ast.Load()))
        if name is None:
            args = [self.visit(node.func.value)]
        return self.ask(name or "sort", *args,
                        given.get("key", ast.Constant(None)),
                        given.get("reverse", ast.Constant(False)))

    # Names.
    def visit_Attribute(self, node):
        if node.attr.startswith("__") and node.attr.endswith("__"):
            of = node.value
            if node.attr in _NAMES and isinstance(of, ast.Call) \
                    and getattr(of.func, "id", None) == "super":
                node.attr = _method(node.attr)
            elif node.attr not in (*_KEPT, "__name__", "__class__"):
                raise _Declined
        elif self.equal and node.attr in ("index", "count", "remove") \
                and node.attr not in self.methods:
            raise _Declined
        return self.generic_visit(node)

    def visit_Name(self, node):
        if node.id == "NotImplemented":
            node.id = _P + "no"
        elif node.id.startswith(_P):
            raise _Declined
        return node

    def visit_FunctionDef(self, node):
        inside = node.body
        node.body = []
        defaults = node.args.defaults
        node.args.defaults = [self.visit(d) for d in defaults]
        node.args.kw_defaults = [d and self.visit(d)
                                 for d in node.args.kw_defaults]
        node.decorator_list = [self.visit(d) for d in node.decorator_list]
        node.body = self._all(inside)
        return node

    def visit_AnnAssign(self, node):
        if node.value is None or not isinstance(node.target, ast.Name):
            raise _Declined
        node.value = self.visit(node.value)
        return node

    def visit_ClassDef(self, node):
        if node.keywords or node.decorator_list:
            raise _Declined
        node.body = self._all(node.body)
        for s in node.body:
            if isinstance(s, ast.FunctionDef) and s.name in _NAMES:
                s.name = _method(s.name)
        return node

    def _all(self, body):
        return [self.visit(s) for s in body]

    # The functions that look.
    def helpers(self) -> str:
        def of(*names):
            found = list(dict.fromkeys(
                c for n in names for c in self.having.get(f"__{n}__", ())))
            return "(" + "".join(c + ", " for c in found) + ")"

        def when(name, value, answer):
            return f"    if isinstance({value}, {of(name)}):\n" \
                   f"        r = {answer}\n" \
                   f"        if r is not {_P}no:\n            return r\n" \
                if self.has(name) else ""

        def wrong(sign):
            return f"    if isinstance(a, {self._all_classes()}) or " \
                   f"isinstance(b, {self._all_classes()}):\n" \
                   f"        raise TypeError(\"{sign}\")\n"
        out = [f'{_P}no = ["NotImplemented"]\n']
        if self.truths:
            out.append(
                f"def {_P}truth(x):\n"
                + (f"    if isinstance(x, {of('bool')}):\n"
                   f"        return x._bool()\n" if self.has("bool") else "")
                + (f"    if isinstance(x, {of('len')}):\n"
                   f"        return x._len() != 0\n" if self.has("len") else "")
                + "    return bool(x)\n"
                f"def {_P}both(x, f):\n"
                f"    return f() if {_P}truth(x) else x\n"
                f"def {_P}either(x, f):\n"
                f"    return x if {_P}truth(x) else f()\n")
        if self.has("len"):
            out.append(f"def {_P}len(x):\n    if isinstance(x, {of('len')}):\n"
                       f"        return x._len()\n    return len(x)\n")
        for name, sign in _BINARY.values():
            if not self.has(name, "r" + name):
                continue
            looks = when(name, "a", f"a._{name}(b)") \
                + when("r" + name, "b", f"b._r{name}(a)") + wrong(sign)
            out.append(f"def {_P}{name}(a, b):\n{looks}    return a {sign} b\n"
                       f"def {_P}i{name}(a, b):\n{looks}    a {sign}= b\n"
                       f"    return a\n")
        for name, sign in _UNARY.values():
            if self.has(name):
                out.append(f"def {_P}{name}(a):\n"
                           f"    if isinstance(a, {of(name)}):\n"
                           f"        return a._{name}()\n    return {sign}a\n")
        for name, sign, back in _COMPARED.values():
            if name in ("eq", "ne"):
                continue
            if self.has(name, back) or name == "lt" and "lt" in self.used:
                out.append(f"def {_P}{name}(a, b):\n"
                           + when(name, "a", f"a._{name}(b)")
                           + when(back, "b", f"b._{back}(a)")
                           + wrong(sign) + f"    return a {sign} b\n")
        yes = f"{_P}truth(%s)" if self.truths else "%s"
        if self.equal:
            same = yes % f"{_P}eq(x, y)"
            out.append(
                f"def {_P}eq(a, b):\n"
                + when("eq", "a", "a._eq(b)") + when("eq", "b", "b._eq(a)")
                + f"""    if isinstance(a, list) and isinstance(b, list) or \
isinstance(a, tuple) and isinstance(b, tuple):
        if len(a) != len(b):
            return False
        i = 0
        while i < len(a):
            if not {_P}same(a[i], b[i]):
                return False
            i += 1
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        if len(a) != len(b):
            return False
        for k in a:
            if k not in b or not {_P}same(a[k], b[k]):
                return False
        return True
    return a == b
def {_P}same(x, y):
    return x is y or bool({same})
def {_P}ne(a, b):
"""
                + when("ne", "a", "a._ne(b)") + when("ne", "b", "b._ne(a)")
                + f"    return not {yes % f'{_P}eq(a, b)'}\n")
        if self.has("contains") or self.equal:
            held = yes % "b._contains(a)"
            out.append(
                f"def {_P}within(a, b):\n"
                + (f"    if isinstance(b, {of('contains')}):\n"
                   f"        return bool({held})\n"
                   if self.has("contains") else "")
                + (f"    if isinstance(b, list) or isinstance(b, tuple):\n"
                   f"        for x in b:\n"
                   f"            if {_P}same(x, a):\n"
                   f"                return True\n"
                   f"        return False\n" if self.equal else "")
                + "    return a in b\n")
        if self.has("getitem"):
            out.append(f"def {_P}item(a, i):\n"
                       f"    if isinstance(a, {of('getitem')}):\n"
                       f"        return a._getitem(i)\n    return a[i]\n")
        if self.has("setitem"):
            out.append(f"def {_P}put(v, a, i):\n"
                       f"    if isinstance(a, {of('setitem')}):\n"
                       f"        a._setitem(i, v)\n        return\n"
                       f"    a[i] = v\n")
        if "sum" in self.used:
            out.append(f"def {_P}sum(xs, t):\n    for x in xs:\n"
                       f"        t = {_P}add(t, x)\n    return t\n")
        if "sorted" in self.used:
            less = yes % f"{_P}lt(%s, %s)"
            out.append(f"""def {_P}sorted(xs, key, reverse):
    if reverse:
        turned = {_P}sorted(list(xs)[::-1], key, False)
        return turned[::-1]
    out = []
    keys = []
    for x in xs:
        k = x if key is None else key(x)
        low = 0
        high = len(out)
        while low < high:
            mid = (low + high) // 2
            if {less % ('k', 'keys[mid]')}:
                high = mid
            else:
                low = mid + 1
        out.insert(low, x)
        keys.insert(low, k)
    return out
def {_P}sort(xs, key, reverse):
    out = {_P}sorted(xs, key, reverse)
    xs.clear()
    xs.extend(out)
def {_P}min(xs):
    first = True
    best = None
    for x in xs:
        if first or {less % ('x', 'best')}:
            best = x
            first = False
    if first:
        raise ValueError("min() iterable argument is empty")
    return best
def {_P}max(xs):
    first = True
    best = None
    for x in xs:
        if first or {(yes % f'{_P}gt(x, best)')
                     if self.has('gt', 'lt') else 'x > best'}:
            best = x
            first = False
    if first:
        raise ValueError("max() iterable argument is empty")
    return best
""")
        return "".join(out)

    def _all_classes(self) -> str:
        return "(" + "".join(c.name + ", " for c in self.classes) + ")"


class _Made(ast.AST):
    """An expression that is rewritten already."""
    _fields = ("value",)

    def __init__(self, value):
        self.value = value


def _method(name) -> str:
    return name[1:-2]                   # `__bool__` is `_bool`


def plainly(source):
    """The program `source` without a method that Python asks, or None: it has
    none, or one that this does not know how to ask."""
    try:
        tree = ast.parse(source)
        rewriter = _Rewriter(tree)
        if not rewriter.having or not all(c in tree.body
                                          for c in rewriter.classes) \
                or {_method(n) for n in rewriter.having} & {
                    getattr(n, "attr", getattr(n, "name", None))
                    for n in ast.walk(tree)}:
            return None
        body = rewriter._all(tree.body)
    except (_Declined, SyntaxError, ValueError, RecursionError):
        return None
    text = ast.unparse(ast.fix_missing_locations(ast.Module(body, [])))
    return rewriter.helpers() + text + "\n"
