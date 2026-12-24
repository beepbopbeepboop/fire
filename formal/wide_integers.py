"""Whether a Python program can be seen to make an integer past 64 bits.

The build that reads kinds from the source keeps an integer in one word: a
literal outside it wraps, and arithmetic that leaves it stops the program by
name. `formal/python_objects.py` has integers of any size, and is slower. So a
program goes there first only for something that is known beforehand:

* a constant expression outside the range, wherever it stands; or
* a value outside it when the program is followed from its first statement, a
  bounded number of steps, as far as it only computes with numbers, strings and
  containers of them. `fact(30)` is seen and `fact(10)` is not one.

What is not understood here is left out, and what it binds is unknown from
there on. A wrong answer costs time or a stop, never another result: both
builds print what CPython prints, or stop."""

import ast
import operator

_LOW, _HIGH = -(1 << 63), (1 << 63) - 1
_STEPS, _DEPTH, _ROOM = 60000, 60, 10000
_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.BitAnd: operator.and_, ast.BitOr: operator.or_,
    ast.BitXor: operator.xor, ast.RShift: operator.rshift,
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.Is: operator.is_, ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos,
          ast.Invert: operator.invert, ast.Not: operator.not_}
_BUILTINS = {f.__name__: f for f in (
    len, abs, min, max, sum, int, str, bool, float, divmod, sorted, list,
    tuple, set, dict, enumerate, zip, reversed, range, repr, ord, chr, any,
    all, round, bin, hex, isinstance)}
_METHODS = {
    list: ("append", "pop", "extend", "insert", "index", "count", "reverse",
           "sort", "copy", "clear", "remove"),
    dict: ("get", "items", "keys", "values", "setdefault", "pop"),
    set: ("add", "discard"),
    str: ("join", "split", "strip", "upper", "lower", "replace", "find",
          "startswith", "endswith", "zfill", "rjust", "ljust", "count")}
_VALUES = (int, float, str, bytes, tuple, list, dict, set, type(None), range,
           enumerate, zip, reversed, type(iter([])), type)
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
#: The operations whose result is a `UInt64` when an operand is one.
_SAME_KIND = (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod, ast.BitAnd,
              ast.BitOr, ast.BitXor)
_ORDER = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)
#: What an operation on known values can raise in the program itself.
_ERRORS = (ArithmeticError, ValueError, TypeError, LookupError)


class _Unknown(Exception):
    """Something this module does not follow."""


class _Leaves(Exception):
    """An integer that 64 bits do not hold."""


class _Return(Exception):
    pass


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


def wraps_a_literal(source: str) -> bool:
    """Whether a literal of `source` is one the first build has another number
    for. A mask of 64 bits is not: its word has the bits that `&` asks for.
    Nor is a literal of 64 bits that a function reads as a declared `UInt64`,
    the one type whose word the first build compares, divides and prints
    unsigned."""
    tree = _tree(source)
    if tree:
        _mark_declared(tree)
    try:
        for n in ast.walk(tree) if tree else ():
            _literal(n)
    except _Leaves:
        return True
    return False


def _declared(annotation) -> bool:
    return isinstance(annotation, ast.Name) and annotation.id == "UInt64"


def _parameters(fn):
    return fn.args.posonlyargs + fn.args.args


def _own_nodes(fn):
    """The nodes of a function's body without those of functions in it."""
    todo = list(fn.body)
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, _FUNCTIONS + (ast.Lambda, ast.ClassDef)):
            todo.extend(ast.iter_child_nodes(n))


def _mark_declared(tree) -> None:
    """Mark the literals that a declared `UInt64` of a function takes: what is
    bound to one, returned as one, passed or defaulted to a parameter that is
    one, and what stands in an operation or a comparison with one."""
    functions = [n for n in ast.walk(tree) if isinstance(n, _FUNCTIONS)]
    #: The functions of the module, by name; None for a name defined twice.
    called = {}
    for fn in tree.body:
        if isinstance(fn, _FUNCTIONS):
            called[fn.name] = None if fn.name in called else fn

    def mark(node):
        if _is_mask(node):
            node.in_a_word = True

    for fn in functions:
        params = _parameters(fn)
        every = params + fn.args.kwonlyargs
        for p, d in list(zip(params[::-1], fn.args.defaults[::-1])) \
                + list(zip(fn.args.kwonlyargs, fn.args.kw_defaults)):
            if _declared(p.annotation):
                mark(d)
        nodes = list(_own_nodes(fn))
        outer = {name for n in nodes
                 if isinstance(n, (ast.Global, ast.Nonlocal))
                 for name in n.names}
        names = {p.arg for p in every if _declared(p.annotation)} | {
            n.target.id for n in nodes if isinstance(n, ast.AnnAssign)
            and isinstance(n.target, ast.Name) and _declared(n.annotation)}
        names -= outer

        def unsigned(node):
            if isinstance(node, ast.Name):
                return node.id in names
            return isinstance(node, ast.BinOp) \
                and isinstance(node.op, _SAME_KIND) \
                and (unsigned(node.left) or unsigned(node.right))

        for n in nodes:
            if isinstance(n, ast.AnnAssign) and unsigned(n.target):
                mark(n.value)
            elif isinstance(n, ast.Assign) and all(map(unsigned, n.targets)):
                mark(n.value)
            elif isinstance(n, ast.AugAssign) and unsigned(n.target) \
                    and isinstance(n.op, _SAME_KIND):
                mark(n.value)
            elif isinstance(n, ast.Return) and _declared(fn.returns):
                mark(n.value)
            elif isinstance(n, ast.BinOp) and unsigned(n):
                mark(n.left)
                mark(n.right)
            elif isinstance(n, ast.Compare) and len(n.ops) == 1 \
                    and isinstance(n.ops[0], _ORDER) \
                    and (unsigned(n.left) or unsigned(n.comparators[0])):
                mark(n.left)
                mark(n.comparators[0])
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) \
                    and called.get(n.func.id):
                takes = _parameters(called[n.func.id])
                if not any(isinstance(a, ast.Starred) for a in n.args):
                    for p, a in zip(takes, n.args):
                        if _declared(p.annotation):
                            mark(a)
                for k in n.keywords:
                    if any(p.arg == k.arg and _declared(p.annotation)
                           for p in takes + called[n.func.id].args.kwonlyargs):
                        mark(k.value)


def _tree(source):
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


#: What ends the following of a program without an answer.
_NO_VALUE = _ERRORS + (_Unknown,)
#: A RuntimeError is also what a container says that changes in its own loop.
_NOT_FOLLOWED = _NO_VALUE + (RuntimeError, MemoryError, _Return, _Break,
                             _Continue)


def leaves_a_word(source: str) -> bool:
    """Whether the program `source` makes an integer outside 64 bits."""
    tree = _tree(source)
    if tree is None:
        return False
    try:
        for n in ast.walk(tree):
            _constant(n)
        _Followed(tree).run()
    except _Leaves:
        return True
    except _NOT_FOLLOWED:
        pass
    return False


def _is_mask(node) -> bool:
    """A literal of 64 bits, whose word is right as an operand of `&`."""
    return isinstance(node, ast.Constant) and type(node.value) is int \
        and _HIGH < node.value < 1 << 64


def _checked(value):
    if type(value) is int and not _LOW <= value <= _HIGH:
        raise _Leaves
    if not isinstance(value, _VALUES):
        raise _Unknown
    if isinstance(value, (str, bytes, list, tuple)) and len(value) > _ROOM:
        raise _Unknown
    return value


def _applied(op, a, b):
    if type(op) in (ast.Pow, ast.LShift):
        if type(a) is not int or type(b) is not int or b < 0:
            if type(op) is ast.LShift:
                raise _Unknown
            return _checked(a ** b)
        grows = (abs(a) > 1 and (abs(a).bit_length() - 1) * b > 63
                 if type(op) is ast.Pow else a and b > 63)
        if grows:
            raise _Leaves
        return _checked(a ** b if type(op) is ast.Pow else a << b)
    if type(op) not in _OPERATORS:
        raise _Unknown
    if type(op) is ast.Mult and (not isinstance(a, (int, float))
                                 or not isinstance(b, (int, float))) \
            and max(x if isinstance(x, int) else len(x) if hasattr(
                x, "__len__") else 0 for x in (a, b)) > _ROOM:
        raise _Unknown
    if type(op) is ast.Mod and isinstance(a, (str, bytes)):
        raise _Unknown
    return _checked(_OPERATORS[type(op)](a, b))


def _literal(node):
    """Raise `_Leaves` if `node` is a literal that does not fit where it is.
    What is around a node comes before it."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
        for n in (node.left, node.right):
            n.in_a_word = _is_mask(n)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) \
            and getattr(node.operand, "value", None) == _HIGH + 1:
        node.operand.in_a_word = True
    if isinstance(node, ast.Constant) and type(node.value) is int \
            and node.value > _HIGH and not getattr(node, "in_a_word", False):
        raise _Leaves


def _constant(node):
    """The same for a constant expression, and for a product or a shift under
    a mask of 64 bits, which is there because of them."""
    _literal(node)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd) and (
            _is_mask(node.left) or _is_mask(node.right)) and any(
                isinstance(m, ast.BinOp) and isinstance(
                    m.op, (ast.Mult, ast.LShift, ast.Pow))
                for m in ast.walk(node)):
        raise _Leaves
    if isinstance(node, (ast.BinOp, ast.UnaryOp)):
        try:
            _folded(node)
        except _NO_VALUE:
            pass


def _folded(node):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.UnaryOp):
        return _checked(_UNARY[type(node.op)](_folded(node.operand)))
    if isinstance(node, ast.BinOp):
        return _applied(node.op, _folded(node.left), _folded(node.right))
    raise _Unknown


class _Followed:
    """The program, followed from its first statement."""

    def __init__(self, tree):
        self.tree, self.steps, self.depth = tree, 0, 0
        self.module: dict = {}
        self.bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
                      and not isinstance(n.ctx, ast.Load)}

    def run(self):
        self.block(self.tree.body, self.module)

    def home(self, name, env) -> dict:
        """Where `name` is bound by a function: `env`, or the module for one
        it declares `global`."""
        return self.module if name in env.get(ast.Global, ()) else env

    # ── statements ──

    def block(self, body, env):
        for s in body:
            try:
                self.statement(s, env)
            except _Unknown:
                self.forget(s, env)

    def forget(self, s, env):
        """`s` was not followed: what it changes is unknown. If it can go
        somewhere else, so is what comes after it."""
        if self.steps > _STEPS:
            raise _Unknown
        if isinstance(s, (ast.FunctionDef, ast.ClassDef)):
            env[s.name] = _Unknown
            return
        for n in ast.walk(s):
            if isinstance(n, (ast.Return, ast.Break, ast.Continue, ast.Raise)):
                raise _Unknown
            if isinstance(n, ast.Name) and (
                    not isinstance(n.ctx, ast.Load)
                    or isinstance(env.get(n.id, self.module.get(n.id)),
                                  (list, dict, set))):
                self.home(n.id, env)[n.id] = _Unknown

    def statement(self, s, env):
        self.steps += 1
        if self.steps > _STEPS:
            raise _Unknown
        handle = getattr(self, "_" + type(s).__name__, None)
        if handle is None:
            raise _Unknown
        handle(s, env)

    def _Pass(self, s, env):
        pass

    def _Global(self, s, env):
        env[ast.Global] = {*env.get(ast.Global, ()), *s.names}

    def _Expr(self, s, env):
        self.value(s.value, env)

    def _FunctionDef(self, s, env):
        if env is not self.module or s.decorator_list:
            raise _Unknown
        env[s.name] = s

    def _Return(self, s, env):
        raise _Return(self.value(s.value, env) if s.value else None)

    def _Break(self, s, env):
        raise _Break

    def _Continue(self, s, env):
        raise _Continue

    def _Assign(self, s, env):
        value = self.value(s.value, env)
        for t in s.targets:
            self.bind(t, value, env)

    def _AnnAssign(self, s, env):
        if s.value is not None:
            self.bind(s.target, self.value(s.value, env), env)

    def _AugAssign(self, s, env):
        held = self.value(s.target, env)
        value = self.value(s.value, env)
        if isinstance(held, (list, set, dict)):
            raise _Unknown
        self.bind(s.target, _applied(s.op, held, value), env)

    def _If(self, s, env):
        self.block(s.body if self.value(s.test, env) else s.orelse, env)

    def _While(self, s, env):
        while self.value(s.test, env):
            self.steps += 1
            if self.steps > _STEPS:
                raise _Unknown
            try:
                self.block(s.body, env)
            except _Break:
                return
            except _Continue:
                pass
        self.block(s.orelse, env)

    def _For(self, s, env):
        for x in self.through(s.iter, env):
            self.bind(s.target, x, env)
            try:
                self.block(s.body, env)
            except _Break:
                return
            except _Continue:
                pass
        self.block(s.orelse, env)

    def _Try(self, s, env):
        if s.finalbody or s.orelse:
            raise _Unknown
        try:
            self.block(s.body, env)
        except _ERRORS as e:
            for h in s.handlers:
                names = [None] if h.type is None else h.type.elts \
                    if isinstance(h.type, ast.Tuple) else [h.type]
                if any(n is None or getattr(n, "id", "") in {
                        c.__name__ for c in type(e).__mro__} for n in names):
                    if h.name:
                        env[h.name] = _Unknown
                    return self.block(h.body, env)
            raise

    def bind(self, target, value, env):
        if isinstance(target, ast.Name):
            self.home(target.id, env)[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            values = list(value)
            if len(values) != len(target.elts) or any(
                    isinstance(t, ast.Starred) for t in target.elts):
                raise _Unknown
            for t, v in zip(target.elts, values):
                self.bind(t, v, env)
        elif isinstance(target, ast.Subscript):
            self.value(target.value, env)[
                self.value(target.slice, env)] = value
        else:
            raise _Unknown

    # ── expressions ──

    def through(self, node, env):
        held = self.value(node, env)
        for x in held:
            self.steps += 1
            if self.steps > _STEPS:
                raise _Unknown
            yield _checked(x)

    def value(self, node, env):
        handle = getattr(self, "_of_" + type(node).__name__, None)
        if handle is None:
            raise _Unknown
        return handle(node, env)

    def known(self, node, env):
        """The value of `node`, or `_Unknown` as one: a function can do a lot
        without asking for an argument."""
        try:
            return self.value(node, env)
        except _Unknown:
            return _Unknown

    def _of_Constant(self, node, env):
        if not isinstance(node.value, _VALUES):
            raise _Unknown
        return node.value

    def _of_Name(self, node, env):
        value = env.get(node.id, self.module.get(node.id, _Unknown))
        if value is _Unknown or isinstance(value, ast.AST):
            raise _Unknown
        return value

    def _of_BinOp(self, node, env):
        return _applied(node.op, self.value(node.left, env),
                        self.value(node.right, env))

    def _of_UnaryOp(self, node, env):
        if isinstance(node.op, ast.USub) and isinstance(
                node.operand, ast.Constant):
            return _checked(-node.operand.value)
        return _checked(_UNARY[type(node.op)](self.value(node.operand, env)))

    def _of_BoolOp(self, node, env):
        for v in node.values:
            held = self.value(v, env)
            if bool(held) is isinstance(node.op, ast.Or):
                break
        return held

    def _of_IfExp(self, node, env):
        return self.value(node.body if self.value(node.test, env)
                          else node.orelse, env)

    def _of_Compare(self, node, env):
        left = self.value(node.left, env)
        for op, right in zip(node.ops, node.comparators):
            right = self.value(right, env)
            if not _OPERATORS[type(op)](left, right):
                return False
            left = right
        return True

    def _of_Tuple(self, node, env):
        return tuple(self.value(x, env) for x in node.elts)

    def _of_List(self, node, env):
        return [self.value(x, env) for x in node.elts]

    def _of_Set(self, node, env):
        return {self.value(x, env) for x in node.elts}

    def _of_Dict(self, node, env):
        return {self.value(k, env): self.value(v, env)
                for k, v in zip(node.keys, node.values)}

    def _of_Subscript(self, node, env):
        return _checked(self.value(node.value, env)[
            self.value(node.slice, env)])

    def _of_Slice(self, node, env):
        return slice(*(x and self.value(x, env)
                       for x in (node.lower, node.upper, node.step)))

    def _of_JoinedStr(self, node, env):
        for v in node.values:
            if isinstance(v, ast.FormattedValue):
                self.value(v.value, env)
        raise _Unknown

    def _of_ListComp(self, node, env):
        inner, out = dict(env), []
        self.gather(node, node.generators, inner, out)
        return out

    _of_GeneratorExp = _of_ListComp

    def gather(self, node, generators, env, out):
        if not generators:
            out.append(self.value(node.elt, env))
            return
        g, *rest = generators
        for x in self.through(g.iter, env):
            self.bind(g.target, x, env)
            if all(self.value(c, env) for c in g.ifs):
                self.gather(node, rest, env, out)

    def _of_Call(self, node, env):
        self.steps += 1
        if any(isinstance(a, ast.Starred) for a in node.args):
            raise _Unknown
        f = node.func
        if isinstance(f, ast.Name) and f.id == "print" \
                and "print" not in self.bound:
            for a in node.args:
                self.known(a, env)
            return None
        if isinstance(f, ast.Attribute):
            held = self.value(f.value, env)
            if node.keywords or f.attr not in _METHODS.get(type(held), ()):
                raise _Unknown
            return _checked(getattr(held, f.attr)(
                *(self.value(a, env) for a in node.args)))
        if not isinstance(f, ast.Name) or node.keywords:
            raise _Unknown
        fn = env.get(f.id, self.module.get(f.id))
        if isinstance(fn, ast.FunctionDef):
            return self.call(fn, [self.known(a, env) for a in node.args])
        args = [self.value(a, env) for a in node.args]
        if fn is not None or f.id in self.bound:
            raise _Unknown
        if f.id == "pow" and len(args) == 2:
            return _applied(ast.Pow(), *args)
        if f.id == "pow" and len(args) == 3:
            return _checked(pow(*args))
        if f.id not in _BUILTINS or any(
                isinstance(a, range) and len(a) > _ROOM for a in args) \
                and f.id != "len":
            raise _Unknown
        return _checked(_BUILTINS[f.id](*args))

    def call(self, fn, args):
        a = fn.args
        names = [x.arg for x in (*a.posonlyargs, *a.args)]
        if a.vararg or a.kwarg or a.kwonlyargs or len(args) > len(names) \
                or self.depth >= _DEPTH or any(
                    isinstance(n, (ast.Yield, ast.YieldFrom,
                                   ast.Nonlocal, ast.Await))
                    for n in ast.walk(fn)):
            raise _Unknown
        env = dict(zip(names, args))
        for name, default in zip(reversed(names), reversed(a.defaults)):
            if name not in env:
                env[name] = self.value(default, self.module)
        if len(env) != len(names):
            raise _Unknown
        self.depth += 1
        try:
            self.block(fn.body, env)
        except _Return as r:
            return r.args[0]
        finally:
            self.depth -= 1
        return None
