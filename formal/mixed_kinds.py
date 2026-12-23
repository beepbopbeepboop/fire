"""Whether a Python program keeps values of different kinds in one place.

A formal value is a word that does not say what it is, and an operation on one
is compiled for the kind the source gives it. `def g(a, b): return a + b` has
one body, so `g(1, 2)` and `g("a", "b")` cannot both be right in it: the second
adds two addresses. The same holds for a result, a variable, an element, a
default and an attribute that is a number here and a string there, or `None`,
which is the word of 0.

`formal/python_objects.py` compiles such a program with words that do say it.
This module only answers whether there is reason to. What each place holds is
asked of the inference in `formal/true_division.py`, over the whole program."""

import fire_compiler as F

from formal import model as M
from formal import true_division as TD

BOOL = "bool"
_B = frozenset({BOOL})
_BOOL_BUILTINS = frozenset({"bool", "isinstance", "issubclass", "callable",
                            "any", "all", "hasattr"})
_BOOL_METHODS = frozenset({"startswith", "endswith", "is_integer"}) | {
    n for n in TD._STR_TO_INT if n.startswith("is")}
#: What writes the text of what it is given, and what looks into containers.
_WRITES = frozenset({"str", "repr", "format"})
_LOOKS_IN = _WRITES | {"print", "sorted", "min", "max", "sum"}
_NUMBERS = {TD.INT, TD.FLOAT}


def _fields(node) -> list:
    """The expressions an f-string writes out, the same ones each time."""
    if not hasattr(node, "_kind_fields"):
        node._kind_fields = [e for e in (
            M._field_expression(text.rstrip("=")) for kind, text, *_ in
            M.interpolated_literal_segments(node.value) if kind == "field")
            if e is not None]
    return node._kind_fields


class _Kinds(TD._Unit):
    """The inference, with a truth value told from an integer."""

    def __init__(self, stmts):
        #: Containers that something was added to after they were made.
        self.grown: set = set()
        #: What the fields of the f-strings are.
        self.written: list = []
        #: The variables of a function that an inner one reads.
        self.captured: set = set()
        super().__init__(stmts, False, None, (), None)

    def _declare(self, body, scope, owner):
        super()._declare(body, scope, owner)
        fields = [e for n in self._own(body) if isinstance(
            n, F.StringLiteral) and M.is_interpolated_literal(n)
            for e in _fields(n)]
        if fields:
            self._declare(fields, scope, owner)

    def _box_method(self, node, atom, name, args):
        if name in ("append", "add", "insert", "extend", "update"):
            self.grown.add(atom[1])
        return super()._box_method(node, atom, name, args)

    def _eval(self, node, scope):
        out = super()._eval(node, scope)
        if isinstance(node, F.IdentExpr):
            home = self._home(node.name, scope)
            if home not in (None, self.module, scope):
                self.captured.add(self._key(node.name, scope))
        if isinstance(node, F.StringLiteral) \
                and M.is_interpolated_literal(node):
            for field in _fields(node):
                self.eval(field, scope)
                self.written.append(field)
        if isinstance(node, (F.BoolLiteral, F.CompareChain)) \
                or isinstance(node, F.UnaryOp) and node.op == "not" \
                or isinstance(node, F.BinaryOp) and node.op in TD._COMPARE \
                and out == TD._I:
            return _B
        if isinstance(node, F.UnaryOp) and node.op in ("-", "+", "~") \
                and BOOL in self.of(node.operand):
            return out - TD._T | TD._I
        return out

    def _binary(self, op, left, right, node):
        def number(side):
            return side - _B | TD._I if BOOL in side else side
        if op in ("&", "|", "^") and left == right == _B:
            return _B
        return super()._binary(op, number(left), number(right), node)

    def _builtin(self, node, name, args, kwargs):
        out = super()._builtin(node, name, args, kwargs)
        return _B if name in _BOOL_BUILTINS else out

    def _method_call(self, node, f, args, kwargs, spread, scope):
        out = super()._method_call(node, f, args, kwargs, spread, scope)
        return _B if f.member in _BOOL_METHODS and out == TD._I else out


def _kinds(unit, types) -> set:
    """The kinds of value among `types`; what is not known is left out."""
    out = set()
    for a in types:
        if a == TD.TOP:
            continue
        if isinstance(a, tuple) and a[0] == "box":
            out.add(unit.shapes.get(a[1]) or "container")
        else:
            out.add(a[:2] if isinstance(a, tuple) and a[0] == "obj" else
                    a[0] if isinstance(a, tuple) else a)
    return out


class _Reasons:
    """The places of a program where a word is read as one kind of several."""

    def __init__(self, stmts):
        self.stmts, self.unit = stmts, _Kinds(stmts)
        #: Whether `formal/true_division.py` rewrites the program, and an
        #: integer or a float is then in a word that says which.
        self.told = TD._converts(self.unit, stmts)
        #: What each container holds: its elements, and the keys of a dict.
        self.boxes = {k: (b.elem, b.key) for k, b in dict.items(
            self.unit.boxes)}
        #: The module variables that a function binds.
        self.rebound = {name for n in M.iter_nodes(stmts)
                        if isinstance(n, F.GlobalStmt) for name in n.names}
        #: The containers that are elements of another.
        self.inner = {a[1] for sides in self.boxes.values()
                      for held in sides for a in held
                      if isinstance(a, tuple) and a[0] == "box"}

    def several(self, kinds) -> bool:
        """Whether one word cannot tell these apart."""
        return len(kinds) > 1 and not (self.told and kinds == _NUMBERS)

    def loses_kind(self, key) -> bool:
        """Whether the first build does not know what `key` holds: a variable
        an inner function reads, or what a lambda answers. An integer is what
        it takes such a word for."""
        return key in self.unit.captured or key[1] == "return" \
            and isinstance(self.unit.defs.get(key[0]), F.LambdaExpr)

    def kinds(self, node) -> set:
        return _kinds(self.unit, self.unit.of(node))

    def found(self) -> bool:
        return any(self.several(_kinds(self.unit, types))
                   for held in (self.unit.vars, self.unit.types)
                   for types in dict.values(held)) \
            or any(_kinds(self.unit, types) >= _NUMBERS
                   for key, types in dict.items(self.unit.vars)
                   if key[0] == "attr") \
            or any(self.loses_kind(key)
                   and _kinds(self.unit, types) - {TD.INT, "fn"}
                   for key, types in dict.items(self.unit.vars)) \
            or any(not _kinds(self.unit, held) <= {TD.INT}
                   for k in self.unit.grown for held in self.boxes[k]) \
            or any(self.is_written(e) for e in self.unit.written) \
            or any(self.reads_wrong(n) for n in TD._everything(self.stmts))

    def is_written(self, node) -> bool:
        """An integer or a float, whose text differs, and a truth value or a
        container, whose text is not its word's."""
        return self.kinds(node) >= _NUMBERS or BOOL in self.kinds(node) \
            or self.holds_several(node) or isinstance(node, F.IdentExpr) \
            and node.name in self.rebound

    def holds_several(self, node) -> bool:
        """Whether the elements of the container `node` have to be looked at to
        read them: they are of several kinds, or containers, or the container
        is itself an element, whose kind is lost."""
        for a in self.unit.of(node):
            if isinstance(a, tuple) and a[0] == "box":
                if a[1] in self.inner:
                    return True
                for side in self.boxes[a[1]]:
                    held = _kinds(self.unit, side)
                    if len(held) > 1 or held - _NUMBERS - {TD.STR}:
                        return True
        return False

    def is_tested(self, node) -> bool:
        """A truth test asks a container for its length and `==` for its
        elements, by its kind; where one of several containers may be there,
        the first build does not know it."""
        return self.holds_several(node) or sum(
            isinstance(a, tuple) and a[0] == "box"
            for a in self.unit.of(node)) > 1

    def gives_keys(self, node) -> bool:
        """Whether a loop over `node` reads the keys of a dict, which the first
        build takes for its values, and not all of either are integers."""
        return any(_kinds(self.unit, a_key) and _kinds(
            self.unit, a_key | an_element) != {TD.INT}
            for a in self.unit.of(node) if isinstance(a, tuple)
            and a[0] == "box" for an_element, a_key in [self.boxes[a[1]]])

    def reads_wrong(self, n) -> bool:
        if isinstance(n, (F.ForStmt, F.Generator)):
            return self.gives_keys(n.iterable)
        if isinstance(n, F.BinaryOp) and n.op in ("is", "is not"):
            # `None` is the word of 0, of False and of 0.0.
            for a, b in ((n.left, n.right), (n.right, n.left)):
                if M.is_none_expr(a) and self.kinds(b) & {*_NUMBERS, BOOL}:
                    return True
        if isinstance(n, F.TernaryExpr) and self.kinds(n) >= _NUMBERS:
            return True              # its arms are not made number words
        if isinstance(n, F.BinaryOp) and n.op in ("and", "or", "==", "!="):
            return self.is_tested(n.left) or self.is_tested(n.right)
        if isinstance(n, F.BinaryOp) and n.op in TD._COMPARE:
            return self.holds_several(n.left) or self.holds_several(n.right)
        if isinstance(n, F.UnaryOp):
            return self.is_tested(n.operand) if n.op == "not" \
                else self.kinds(n.operand) >= _NUMBERS
        if isinstance(n, (F.IfStmt, F.WhileStmt, F.TernaryExpr)):
            return self.is_tested(n.condition)
        if isinstance(n, F.CallExpr) and isinstance(n.func, F.IdentExpr):
            if n.func.name in _WRITES and any(map(self.is_written, n.args)):
                return True
            return n.func.name in _LOOKS_IN | {"bool", "len"} and any(
                map(self.holds_several, n.args))
        return False


def in_one_place(stmts) -> bool:
    """Whether the program `stmts` keeps values of several kinds in one place,
    or one whose word is another kind's."""
    return _Reasons(stmts).found()
