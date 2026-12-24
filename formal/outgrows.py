"""Whether a container may need more room than this build gives it.

A container of the typed build is a block of one size. Where the source does not
say how long it gets, the emitters reserve 64 elements for each part of unknown
length, and 256 for what loops add to the containers of a function; more than
that stops the program. The build with object words (`formal/python_objects.py`)
has no such limit, so a program that has it to turn to gives way (`gives_way`)
unless the lengths found here fit.

A length is an upper bound: of the display a container was made by, of what it
was copied from, of the range a loop runs over. `formal/true_division.py` knows
which containers an expression may be, through variables, calls and fields.
None is a length nothing here says."""

import fire_compiler as F

from formal import model as M
from formal import true_division as TD

_PART, _LOOPED = M.BLOB_ESTIMATE_FALLBACK, 256
_COPIES = ("list", "tuple", "set", "sorted", "reversed", "enumerate", "zip")
_ADDS = ("append", "add", "insert", "appendleft", "setdefault")
_MERGES = ("extend", "update", "union")
_LOOPS = (F.ForStmt, F.WhileStmt)


def _most(lengths):
    lengths = list(lengths)
    return None if None in lengths else max(lengths, default=0)


class _Lengths:
    def __init__(self, stmts, unit):
        self.unit = unit
        self.nodes = {}
        self.loops = {}                 # {id(node): the loops it runs in}
        self.owner = {}                 # {id(node): the function it is in}
        self.grown = {}                 # {box: [the nodes that add to it]}
        self.asked = {}
        self._walk(stmts, (), None)
        for n in self.nodes.values():
            to = None
            if isinstance(n, F.CallExpr) and isinstance(n.func, F.MemberExpr) \
                    and n.func.member in _ADDS + _MERGES:
                to = n.func.obj
            elif isinstance(n, (F.AssignStmt, F.AugAssignStmt)):
                to = n.target.obj if isinstance(n.target, F.SubscriptExpr) \
                    else n.target if isinstance(n, F.AugAssignStmt) else None
            if to is not None:
                for box in self._boxes(to) or ():
                    self.grown.setdefault(box, []).append(n)

    def _walk(self, x, loops, owner):
        if isinstance(x, (list, tuple)):
            for y in x:
                self._walk(y, loops, owner)
            return
        if isinstance(x, dict):
            self._walk(list(x.values()), loops, owner)
            return
        if not TD._is_node(x):
            return
        self.nodes[id(x)] = x
        self.loops[id(x)], self.owner[id(x)] = loops, owner
        if isinstance(x, (F.FunctionDef, F.LambdaExpr)):
            loops, owner = (), x
        for name in M._node_field_names(x):
            inside = isinstance(x, _LOOPS) and name in ("body", "condition") \
                or isinstance(x, F.Comprehension) and name != "generators"
            self._walk(getattr(x, name), loops + (x,) if inside else loops,
                       owner)

    def _boxes(self, node):
        """The containers `node` may be; None if it may be another thing."""
        types = self.unit.of(node) - {TD.NONE}
        if any(not isinstance(a, tuple) or a[0] != "box" for a in types):
            return None
        return [a[1] for a in types]

    def of(self, node):
        """The most elements the value of `node` has."""
        if isinstance(node, F.StringLiteral):
            return len(node.value)
        boxes = self._boxes(node)
        return _most(map(self._box, boxes)) if boxes else None

    def _box(self, key):
        if key not in self.asked:
            self.asked[key] = None      # of a container made from itself
            made = self._made(key)
            if made is not None:
                for n in self.grown.get(key, ()):
                    more = self._added(n, self.nodes.get(key[0]))
                    made = None if more is None else made + more
                    if made is None:
                        break
            self.asked[key] = made
        return self.asked[key]

    def _made(self, key):
        node, tag = self.nodes.get(key[0]), key[1]
        if tag == "pair":
            return None
        if isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr)):
            total = 0
            for e in node.elements:
                star = isinstance(e, F.UnaryOp) and e.op == "*"
                n = self.of(e.operand) if star else 1
                if n is None:
                    return None
                total += n
            return total
        if isinstance(node, F.DictExpr):
            return None if any(k is None for k, _v in node.pairs) \
                else len(node.pairs)
        if isinstance(node, F.Comprehension):
            return self.product(g.iterable for g in node.generators)
        if isinstance(node, F.SliceExpr):
            return self.of(node.obj)
        if isinstance(node, F.BinaryOp):
            left, right = self.of(node.left), self.of(node.right)
            if node.op in ("+", "|", "^") and None not in (left, right):
                return left + right
            if node.op in ("&", "-"):
                return left
            count = M.integer_literal_value(
                node.right if left is not None else node.left)
            held = left if left is not None else right
            if node.op == "*" and None not in (count, held):
                return held * max(count, 0)
            return None
        if isinstance(node, F.CallExpr):
            if isinstance(node.func, F.MemberExpr):
                return self.of(node.func.obj) if node.func.member in (
                    "copy", "keys", "values", "items", "difference",
                    "intersection") else None
            name = getattr(node.func, "name", None)
            if name == "range":
                return self._range(node)
            if name in _COPIES and not node.args:
                return 0
            if name in _COPIES:
                return self.of(node.args[0])
            if name == "dict" and not node.args and not node.kwargs:
                return 0
        return None

    @staticmethod
    def _range(node):
        ends = [M.integer_literal_value(a) for a in node.args]
        if None in ends or not 1 <= len(ends) <= 3:
            return None
        if len(ends) == 1:
            ends.insert(0, 0)
        try:
            return len(range(*ends))
        except ValueError:
            return None

    def product(self, iterables):
        total = 1
        for x in iterables:
            n = self.of(x)
            if n is None:
                return None
            total *= n
        return total

    def _added(self, n, maker):
        """The elements the statement `n` adds while one container of `maker`
        is there."""
        if maker is None or self.owner[id(maker)] is not self.owner[id(n)]:
            return None
        around = self.loops[id(maker)]
        inner = [x for x in self.loops[id(n)] if x not in around]
        if any(not isinstance(x, F.ForStmt) for x in inner):
            return None
        times = self.product(x.iterable for x in inner)
        each = 1
        if isinstance(n, F.CallExpr) and n.func.member in _MERGES:
            each = self.of(n.args[0]) if len(n.args) == 1 else None
        elif isinstance(n, F.AugAssignStmt) \
                and not isinstance(n.target, F.SubscriptExpr):
            each = self.of(n.value) if n.op in ("+=", "|=", "+", "|") else None
        elif isinstance(n, F.AssignStmt) \
                and isinstance(n.target.index, F.StringLiteral):
            return each                 # the same key each time
        return None if None in (times, each) else times * each

    def fits(self) -> bool:
        """Whether every block of unknown length is long enough."""
        filled = {}
        for box, sites in self.grown.items():
            maker = self.nodes.get(box[0])
            if maker is None or self.unit.shapes.get(box) == "list" \
                    and not isinstance(maker, F.ListExpr):
                continue
            if any(self.loops[id(n)] for n in sites):
                filled.setdefault(id(self.owner[id(maker)]), []).append(box)
        for boxes in filled.values():
            room = _LOOPED // len(boxes)
            if any((self._box(b) or room + 1) > room for b in boxes):
                return False
        return all(self._has_room(n) for n in self.nodes.values())

    def _has_room(self, n) -> bool:
        if isinstance(n, F.Comprehension):
            each = [self.of(g.iterable) for g in n.generators]
            if None in each or self.product(
                    g.iterable for g in n.generators) > _LOOPED:
                return False
            return all(m <= _PART or self._is_spelled(g.iterable)
                       for m, g in zip(each, n.generators))
        if isinstance(n, F.SliceExpr):
            parts = [n.obj] if self._may_be_box(n.obj) else []
        elif isinstance(n, F.BinaryOp) and n.op in ("+", "|", "^", "&", "-"):
            parts = [n.left, n.right] if self._may_be_box(n) else []
        elif isinstance(n, F.CallExpr) and n.args \
                and getattr(n.func, "name", None) in _COPIES:
            parts = [n.args[0]]
        else:
            return True
        return all((self.of(p) or 0) <= _PART and self.of(p) is not None
                   or self._is_spelled(p) for p in parts)

    def _may_be_box(self, node) -> bool:
        return any(isinstance(a, tuple) and a[0] == "box"
                   for a in self.unit.of(node))

    def _is_spelled(self, node) -> bool:
        """Whether the emitters read the length off the expression itself."""
        return isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr)) \
            or isinstance(node, F.CallExpr) \
            and getattr(node.func, "name", None) == "range" \
            and self._range(node) is not None \
            or isinstance(node, F.Comprehension) or isinstance(
                node, F.BinaryOp) and node.op in ("+", "|")


def gives_way(stmts, whole) -> None:
    """End this build if a container of it may outgrow its block and another
    build of the program has none."""
    if M.other_is_there() and not _Lengths(stmts, whole.unit()).fits():
        M.give_way()
