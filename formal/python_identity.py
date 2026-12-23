"""Which objects `is` compares, for `formal/python_objects.py`.

A number in object words is its value, so two equal ones cannot be told apart
when the program runs. `relation` says from the source whether the two operands
are one object, two, or that it does not know:

- a variable is itself, and so is one that was given another's value;
- equal constants of a program are one object, which the compiler of CPython
  keeps once;
- what an operator makes is a new object, unlike every parameter, constant and
  result of another operator."""

import fire_compiler as F

from formal import model as M

ONE, OTHER, UNKNOWN = "one", "other", ""
_MAKES = frozenset(("+", "-", "*", "/", "//", "%", "**", "<<", ">>", "&", "|",
                    "^", "@"))
_FUNCTIONS = (F.FunctionDef, F.LambdaExpr, F.StructDef)
_LOOPS = (F.ForStmt, F.WhileStmt)
#: Builtins whose answer is a number nobody has yet.
_COUNTS = frozenset(("len", "ord"))


def smallest_and_largest() -> tuple:
    """The integers this Python keeps one object of."""
    low, high = 0, 0
    while int(str(low - 1)) is int(str(low - 1)):
        low -= 1
    while int(str(high + 1)) is int(str(high + 1)):
        high += 1
    return low, high


class Origins:
    """What the variables of one function hold, `params` its parameters."""

    def __init__(self, body, params, bound_elsewhere, binds):
        self.params = set(params)
        self.times = {p: 1 for p in params}
        self.values, self.repeated = {}, set()
        for name in bound_elsewhere:
            self.times[name] = 2
        self._read(body, False, binds)

    def _read(self, nodes, in_loop, binds):
        for n in nodes:
            for name in binds(n):
                self.times[name] = self.times.get(name, 0) + 1
            if isinstance(n, F.AssignStmt) \
                    and isinstance(n.target, F.IdentExpr):
                self.values[n.target.name] = n.value
                if in_loop:
                    self.repeated.add(n.target.name)
            inner = [] if isinstance(n, _FUNCTIONS) else [
                x for held in _held(n) for x in held]
            self._read(inner, in_loop or isinstance(n, _LOOPS), binds)

    def of(self, node) -> tuple:
        """`(kind, which, whether a loop may have made another since)`."""
        if _constant(node):
            return "constant", None, False
        if isinstance(node, F.IdentExpr):
            name = node.name
            if self.times.get(name) != 1:
                return UNKNOWN, None, False
            if name in self.params:
                return "parameter", name, False
            if name not in self.values:
                return UNKNOWN, None, False
            kind, which, again = self.of(self.values[name])
            return kind, which, again or name in self.repeated
        if isinstance(node, F.BinaryOp) and node.op in _MAKES \
                or isinstance(node, F.CallExpr) \
                and (getattr(node.func, "name", None) in _COUNTS
                     or getattr(node.func, "name", None) in ("int", "float")
                     and node.args and isinstance(node.args[0],
                                                  F.StringLiteral)):
            return "new", id(node), False
        return UNKNOWN, None, False

    def relation(self, a, b) -> str:
        if isinstance(a, F.IdentExpr) and isinstance(b, F.IdentExpr) \
                and a.name == b.name:
            return ONE
        (j, x, again), (k, y, more) = self.of(a), self.of(b)
        if UNKNOWN in (j, k):
            return UNKNOWN
        if j == k == "constant":
            return ONE
        if (j, x) == (k, y):
            return UNKNOWN if again or more else ONE
        return OTHER if "new" in (j, k) else UNKNOWN


def _held(n) -> list:
    """The nodes right under `n`, a list for each field."""
    out = []
    for key in getattr(n, "__dataclass_fields__", ()):
        todo, found = [getattr(n, key)], []
        while todo:
            x = todo.pop()
            if isinstance(x, (list, tuple)):
                todo += x
            elif isinstance(x, dict):
                todo += x.values()
            elif hasattr(x, "__dataclass_fields__"):
                found.append(x)
        out.append(found)
    return out


def _constant(node) -> bool:
    """Whether CPython has the value of `node` when it compiles it."""
    if isinstance(node, F.StringLiteral):
        return not M.is_interpolated_literal(node)
    if isinstance(node, F.TupleExpr):
        return all(map(_constant, node.elements))
    if isinstance(node, F.UnaryOp):
        return node.op in "+-~" and _constant(node.operand)
    if isinstance(node, F.BinaryOp):
        return node.op in _MAKES and _constant(node.left) \
            and _constant(node.right)
    return isinstance(node, (F.IntLiteral, F.FloatLiteral))
