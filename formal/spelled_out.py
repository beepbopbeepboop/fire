"""Loops and lookups of Python code written as what the emitters lower.

`for i, x in enumerate(xs)` counts beside a loop over `xs`, `for k, v in
d.items()` reads each value by its key, `for c in s` over a string reads one
character after another, `sum(xs)` and `sep.join(xs)` call a loop, and `d.get(k, other)` is a call of

    def get(d, k, other):
        return d[k] if k in d else other

which evaluates all three once, as the method does. `d` has to be a dict in
every run (`formal/true_division.py`), and a `get` has to answer one kind of
value: `None` is the word 0, so it may stand beside a string or a container and
not beside a number.
"""

import re

import fire_compiler as F

from formal import model as M
from formal import shown_containers as SC

_COUNT, _KEY, _GET = "_fire_count_", "_fire_key_of_", "_fire_found_"
_TEXT, _PLACE = "_fire_text_walked_", "_fire_place_"


#: Functions of one container, as the function each stands for: its body and
#: the kinds of element it is written for.
_FOLDS = {
    "sum": """(xs, n):
    for x in xs:
        n = n + x
    return n
""",
    "max": """(xs):
    n = 0
    best = 0
    for x in xs:
        if n == 0 or x > best:
            best = x
        n = 1
    if n == 0:
        nothing_to_choose_the_largest_from = [0]
        return nothing_to_choose_the_largest_from[n + 1]
    return best
""",
    "any": """(xs):
    for x in xs:
        if x:
            return True
    return False
""",
    "all": """(xs):
    for x in xs:
        if not x:
            return False
    return True
""",
    "join": """(sep, xs):
    text = ""
    n = 0
    for x in xs:
        if n:
            text = text + sep
        text = text + x
        n = 1
    return text
"""}
_FOLDS["min"] = _FOLDS["max"].replace("x > best", "x < best").replace(
    "the_largest", "the_smallest")
#: And `a == b` of two containers, by what they are.
_SAME = {
    "": """(a, b):
    if len(a) != len(b):
        return False
    for i in range(len(a)):
        if a[i] != b[i]:
            return False
    return True
""",
    "dict": """(a, b):
    if len(a) != len(b):
        return False
    for k in a:
        if k not in b:
            return False
        if a[k] != b[k]:
            return False
    return True
""",
    "set": """(a, b):
    if len(a) != len(b):
        return False
    for x in a:
        if x not in b:
            return False
    return True
"""}
#: And `a <= b` (or `a < b`, by length) of two sets, element by element.
_SUBSET = {
    "le": """(a, b):
    if len(a) > len(b):
        return False
    for x in a:
        if x not in b:
            return False
    return True
""",
    "lt": """(a, b):
    if len(a) >= len(b):
        return False
    for x in a:
        if x not in b:
            return False
    return True
"""}
_COPIES = frozenset({"list", "set", "dict", "sorted"})
#: A list of its own, put in order where it is.
_IN_ORDER = """(xs):
    i = 1
    while i < len(xs):
        x = xs[i]
        j = i
        while j > 0 and x < xs[j - 1]:
            xs[j] = xs[j - 1]
            j = j - 1
        xs[j] = x
        i = i + 1
    return xs
"""
_FORWARDS = """(s: str, i, j):
    n = len(s)
    if i < 0:
        i = i + n
    if i < 0:
        i = 0
    if j < 0:
        j = j + n
    if j > n:
        j = n
    text = ""
    while i < j:
        text = text + s[i]
        i = i + BY
    return text
"""
_BACKWARDS = """(s: str, i, j):
    n = len(s)
    if i < 0:
        i = i + n
    if i >= n:
        i = n - 1
    if j < 0:
        j = j + n
    if j < -1:
        j = -1
    text = ""
    while i > j:
        text = text + s[i]
        i = i + BY
    return text
"""
_PIECE = """(s: str, sep, k):
    n = len(s)
    m = len(sep)
    text = ""
    i = 0
    while i < n:
        j = 0
        while j < m and i + j < n and s[i + j] == sep[j]:
            j = j + 1
        if j == m:
            if k == 0:
                return text
            k = k - 1
            i = i + m
        else:
            if k == 0:
                text = text + s[i]
            i = i + 1
    return text
"""
_STRIPPED = """(s: str, chars, both):
    i = 0
    n = len(s)
    if both:
        while i < n and s[i] in chars:
            i = i + 1
    while n > i and s[n - 1] in chars:
        n = n - 1
    text = ""
    while i < n:
        text = text + s[i]
        i = i + 1
    return text
"""
_WORD = """(s: str, k):
    text = ""
    inside = 0
    for c in s:
        if c.isspace():
            if inside:
                if k == 0:
                    return text
                k = k - 1
            inside = 0
        else:
            inside = 1
            if k == 0:
                text = text + c
    return text
"""
_WORDS = """(s: str):
    n = 0
    inside = 0
    for c in s:
        if c.isspace():
            inside = 0
        elif not inside:
            inside = 1
            n = n + 1
    return n
"""
_SET_METHODS = {"union": "|", "intersection": "&", "difference": "-",
                "symmetric_difference": "^"}
_NAMES = frozenset({*_COPIES, "print", "str", "repr", "enumerate", "zip", "reversed", *_FOLDS})


def _parsed(source) -> list:
    return F.Parser(F.py_tokenize(source)).parse_module()


def _targets(target) -> list:
    """The parts of a loop's target `(a, (b, c))`, as they are written."""
    if not isinstance(target, str):
        return []
    text, depth, parts = target.strip(), 0, [""]
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1]
    for c in text:
        depth += (c in "([") - (c in ")]")
        if c == "," and not depth:
            parts.append("")
        else:
            parts[-1] += c
    parts = [p.strip() for p in parts]
    return parts if depth == 0 and all(p and "*" not in p for p in parts) \
        else []


def _may_be_text(node) -> bool:
    return isinstance(node, (F.IdentExpr, F.StringLiteral, F.SubscriptExpr,
                             F.MemberExpr, F.BinaryOp)) \
        or isinstance(node, F.CallExpr) \
        and getattr(node.func, "name", None) != "range"


def _binds(nodes) -> set:
    from formal.module_variables import _bound_by              # lazy — cycle
    return {name for n in nodes for name in _bound_by(n)}


class _Writer:
    def __init__(self, whole, nodes, stmts):
        from formal import true_division as TD                 # lazy — cycle
        from formal.dict_walks import _Walks
        self.whole, self.TD, self.nodes = whole, TD, nodes
        self.stmts = stmts
        self._walks_class, self._known = _Walks, None
        self.changed, self.added = False, []
        # What an earlier round has made keeps its names.
        self.many = max([0, *(int(m[1]) for n in nodes for name in (
            getattr(n, "name", None), getattr(n, "target", None))
            if isinstance(name, str)
            for m in [re.fullmatch(r"_fire_\w*_(\d+)", name)] if m)])
        self.wide = bool(M.non_ascii_strings_in(stmts))
        self.own = _binds(nodes) | {n.name for n in nodes if isinstance(
            n, (F.FunctionDef, F.StructDef))}

    @property
    def walks(self):
        if self._known is None:
            self._known = self._walks_class(self.whole.unit(), self.nodes)
        return self._known

    def name(self, start) -> str:
        self.many += 1
        self.changed = True
        return f"{start}{self.many}"

    # ── loops ──

    def loops(self, holder) -> None:
        """Rewrite the loops in the statement lists under `holder`."""
        if isinstance(holder, list):
            i = 0
            while i < len(holder):
                s = holder[i]
                before = self._loop(s) if isinstance(s, F.ForStmt) else []
                holder[i:i] = before
                i += len(before) + 1
                self.loops(s)
        elif isinstance(holder, tuple):
            for x in holder:
                self.loops(x)
        elif hasattr(holder, "__dict__") and not isinstance(
                holder, (F.CallExpr, F.BinaryOp)):
            for field in M._node_field_names(holder):
                part = getattr(holder, field)
                if isinstance(part, (list, tuple)):
                    self.loops(part)

    def _loop(self, s) -> list:
        """What goes before the loop `s`, which is changed in place."""
        call = s.iterable
        if s.is_async or not isinstance(call, F.CallExpr) or call.kwargs:
            return self._loop_over(s)
        parts, func = _targets(s.target), call.func
        if getattr(func, "name", None) == "enumerate" \
                and "enumerate" not in self.own and len(parts) == 2 \
                and parts[0].isidentifier() and len(call.args) in (1, 2) \
                and (len(call.args) == 1
                     or isinstance(call.args[1], F.IntLiteral)):
            count = self.name(_COUNT)
            first = call.args[1].value if len(call.args) == 2 else 0
            s.target, s.iterable = parts[1], call.args[0]
            before = self._characters(s) or []
            s.body[0:0] = self._at(s, f"{count} = {count} + 1\n"
                                      f"{parts[0]} = {count}\n")
            return before + self._at(s, f"{count} = {first - 1}\n")
        return self._loop_over(s)

    def _characters(self, s):
        """What goes before the loop `s` over a string, now one over its
        places; None when it is not one."""
        unit = self.walks.unit
        if not s.target.isidentifier() or self.wide \
                or self.walks.of(s.iterable) != self.TD._S \
                or unit.character != self.TD._C:
            return None
        text, at = self.name(_TEXT), self.name(_PLACE)
        before = self._at(s, f"{text} = 0\nfor {at} in range(len({text})):\n"
                             f"    {s.target} = {text}[{at}]\n")
        before[0].value = s.iterable
        s.target, s.iterable = at, before[1].iterable
        s.body[0:0] = before[1].body
        return before[:1]

    def _loop_over(self, s) -> list:
        call = s.iterable
        if not s.is_async and isinstance(s.target, str) \
                and (not isinstance(call, F.CallExpr)
                     or getattr(call.func, "name", None) != "range"):
            before = self._characters(s)
            if before is not None:
                return before
        if not isinstance(call, F.CallExpr):
            return []
        parts, func = _targets(s.target), call.func
        before = self._side_by_side(s, call, parts)
        if before:
            return before
        if isinstance(func, F.MemberExpr) and not call.args \
                and func.member in ("keys", "values", "items") \
                and isinstance(func.obj, F.IdentExpr) \
                and func.obj.name not in _binds(M.iter_nodes(s.body)) \
                and func.obj.name not in _binds([s]) \
                and self.walks.is_dict(func.obj):
            held = func.obj
            if func.member == "keys":
                self.changed = True
            elif func.member == "values" and s.target.isidentifier():
                key = self.name(_KEY)
                s.body[0:0] = self._at(s, f"{s.target} = {held.name}[{key}]\n")
                s.target = key
            elif func.member == "items" and len(parts) == 2 \
                    and all(p.isidentifier() for p in parts) \
                    and parts[0] != parts[1]:
                self.changed = True
                s.body[0:0] = self._at(
                    s, f"{parts[1]} = {held.name}[{parts[0]}]\n")
                s.target = parts[0]
            else:
                return []
            s.iterable = held
        return []

    def _side_by_side(self, s, call, parts) -> list:
        """`for a, b in zip(xs, ys)` and `for x in reversed(xs)` over lists and
        tuples, by their places."""
        name = getattr(call.func, "name", None)
        if name not in ("zip", "reversed") or name in self.own or call.kwargs \
                or s.is_async or not call.args \
                or not all(self._has_places(a) for a in call.args):
            return []
        if name == "reversed":
            parts = [s.target] if len(call.args) == 1 else []
        if len(parts) != len(call.args) or not all(
                p.isidentifier() for p in parts):
            return []
        held = [self.name(_TEXT) for _a in call.args]
        at = self.name(_PLACE)
        before = self._at(s, "".join(f"{h} = 0\n" for h in held))
        for b, a in zip(before, call.args):
            b.value = a
        if name == "reversed":
            loop = self._at(s, f"for {at} in range(len({held[0]})):\n    "
                f"{parts[0]} = {held[0]}[len({held[0]}) - 1 - {at}]\n")[0]
        else:
            many = self.name(_COUNT)
            before += self._at(s, f"{many} = len({held[0]})\n" + "".join(
                f"if len({h}) < {many}:\n    {many} = len({h})\n"
                for h in held[1:]))
            loop = self._at(s, f"for {at} in range({many}):\n" + "".join(
                f"    {p} = {h}[{at}]\n" for p, h in zip(parts, held)))[0]
        s.target, s.iterable = at, loop.iterable
        s.body[0:0] = loop.body
        return before

    def _has_places(self, node) -> bool:
        return self.walks.shape(self.walks.of(node)) in ("list", "tuple")

    # ── comprehensions ──

    def comprehensions(self) -> None:
        """The same loops in a comprehension, where nothing can go before one:
        each name is written as what it stands for."""
        for n in self.nodes:
            if isinstance(n, F.Comprehension):
                for g in n.generators:
                    self._generator(n, g)

    def _generator(self, made, g) -> None:
        call, parts = g.iterable, _targets(g.target)
        func, unit = getattr(call, "func", None), self.walks.unit
        if not all(p.isidentifier() for p in parts):
            return
        key, name = self._KEYS, getattr(func, "name", None)
        named = isinstance(call, F.CallExpr) and not call.kwargs
        args = call.args if named and name not in self.own else []
        if isinstance(call, F.IdentExpr) and len(parts) == 1 \
                and not self.wide and self.walks.of(call) == self.TD._S \
                and unit.character == self.TD._C:
            stands, over = [f"{call.name}[{key}]"], f"range(len({call.name}))"
        elif named and not call.args and isinstance(func, F.MemberExpr) \
                and isinstance(func.obj, F.IdentExpr) \
                and self.walks.is_dict(func.obj):
            d = over = func.obj.name
            stands = {"items": [key, f"{d}[{key}]"], "keys": [key],
                      "values": [f"{d}[{key}]"]}.get(func.member, [])
        elif name == "enumerate" and len(args) == 1 \
                and self._is_listed(args[0]):
            xs = args[0].name
            stands, over = [key, f"{xs}[{key}]"], f"range(len({xs}))"
        elif name == "reversed" and len(args) == 1 \
                and self._is_listed(args[0]):
            xs = args[0].name
            stands = [f"{xs}[len({xs}) - 1 - {key}]"]
            over = f"range(len({xs}))"
        elif name == "zip" and args and all(map(self._is_listed, args)):
            stands = [f"{a.name}[{key}]" for a in args]
            many = f"len({args[0].name})"
            for a in args[1:]:
                many = f"({many} if {many} < len({a.name}) else len({a.name}))"
            over = f"range({many})"
        else:
            return
        where = [x for x in (made.element, made.value, *(
            y for o in made.generators for y in (
                *o.conditions, *([o.iterable] if o is not g else []))))
            if x is not None]
        inside = list(M.iter_nodes(where))
        if len(stands) != len(parts) or len(set(parts)) != len(parts) \
                or set(parts) & (_binds(inside) | {
                    p for o in M.iter_nodes(made.generators + where)
                    if isinstance(o, F.Generator) and o is not g
                    for p in _targets(o.target)}) \
                or any(isinstance(x, F.LambdaExpr) for x in inside):
            return
        at = self.name(_PLACE)
        for part, text in zip(parts, stands):
            for x in inside:
                if isinstance(x, F.IdentExpr) and x.name == part:
                    new = self._at(x, text.replace(key, at))[0].value
                    x.__class__, x.__dict__ = new.__class__, new.__dict__
        g.iterable = self._at(made, over)[0].value
        g.target = at

    _KEYS = "@"

    def _is_listed(self, node) -> bool:
        return isinstance(node, F.IdentExpr) and self._has_places(node)

    def _at(self, node, source) -> list:
        """The statements of `source`, at the line of `node`."""
        made = _parsed(source)
        for n in M.iter_nodes(made):
            if hasattr(n, "line"):
                n.line, n.col = node.line, node.col
        return made

    # ── lookups ──

    def _one_kind(self, held, other) -> bool:
        """Whether a word for `held`, what the dict has, or `other` is read the
        same way for both."""
        TD = self.TD
        both = held | other
        if both - TD._N <= TD._S or all(
                a in TD._N or isinstance(a, tuple) and a[0] == "box"
                for a in both):
            return True
        return both in (TD._I, TD._B, TD._FL)

    def _asked(self, n, name, source, *args) -> None:
        """Make `n` a call of a function of its own, `source`."""
        name = self.name(name)
        self.added += self._at(n, f"def {name}{source}")
        n.func = F.IdentExpr(name, line=n.line, col=n.col)
        n.args = list(args)

    def folds(self) -> None:
        """`sum(xs)`, `max(xs)`, `any(xs)`, `sep.join(xs)` and their like."""
        TD = self.TD
        for n in self.nodes:
            if not isinstance(n, F.CallExpr) or n.kwargs or not n.args:
                continue
            joins = isinstance(n.func, F.MemberExpr) \
                and n.func.member == "join" \
                and self.walks.of(n.func.obj) == TD._S
            name = "join" if joins else getattr(n.func, "name", None)
            if name in ("max", "min") and name not in self.own \
                    and len(n.args) > 1:
                self._choice(n, name)
                continue
            if name not in _FOLDS or name in self.own or len(n.args) > (
                    2 if name == "sum" else 1):
                continue
            xs = n.args[0] = self._viewed(n.args[0])
            each = self.walks.unit._elements(self.walks.of(xs))
            if not self._is_walked(xs, name) or not each <= (
                    TD._S if joins else TD._I | TD._B):
                continue
            if isinstance(xs, F.Comprehension):
                xs.kind = "list"
            if name == "sum":
                start = n.args[1] if len(n.args) == 2 else F.IntLiteral(0)
                if len(n.args) == 2 and self.walks.of(start) != TD._I:
                    continue
                self._asked(n, _GET, _FOLDS[name], xs, start)
            elif joins:
                self._asked(n, _GET, _FOLDS[name], n.func.obj, xs)
            else:
                self._asked(n, _GET, _FOLDS[name], xs)

    def _choice(self, n, name) -> None:
        """`max(a, b, c)`, each evaluated once and in order."""
        kinds = [self.walks.of(a) for a in n.args]
        if not all(kinds) or any(isinstance(a, F.UnaryOp) and a.op in (
                "*", "**") for a in n.args) or not any(
                    all(k <= kind for k in kinds)
                    for kind in (self.TD._I, self.TD._S)):
            return
        names = [f"x{i}" for i in range(len(n.args))]
        sign = ">" if name == "max" else "<"
        self._asked(n, _GET, f"({', '.join(names)}):\n" + "".join(
            f"    if {x} {sign} x0:\n        x0 = {x}\n"
            for x in names[1:]) + "    return x0\n", *n.args)

    def copies(self) -> None:
        """`list(xs)`, `set(xs)` and `dict(d)` as comprehensions, `sorted(xs)`
        as a copy put in order, and the set methods that are operators."""
        TD, unit = self.TD, self.walks.unit
        for n in self.nodes:
            if not isinstance(n, F.CallExpr) or n.kwargs or len(n.args) != 1:
                continue
            name, xs = getattr(n.func, "name", None), n.args[0]
            if isinstance(n.func, F.MemberExpr):
                op = _SET_METHODS.get(n.func.member)
                if op and all(self._is_set(x) for x in (n.func.obj, xs)):
                    self.changed = True
                    new = F.BinaryOp(op, n.func.obj, xs, line=n.line,
                                     col=n.col)
                    n.__class__, n.__dict__ = new.__class__, new.__dict__
                continue
            if name not in _COPIES or name in self.own:
                continue
            ranged = isinstance(xs, F.CallExpr) \
                and getattr(xs.func, "name", None) == "range"
            view = isinstance(xs, F.CallExpr) and isinstance(
                xs.func, F.MemberExpr) and not xs.args \
                and xs.func.member in ("keys", "values", "items") \
                and isinstance(xs.func.obj, F.IdentExpr) \
                and self.walks.is_dict(xs.func.obj)
            text = self.walks.of(xs) == TD._S and isinstance(xs, F.IdentExpr) \
                and unit.character == TD._C and not self.wide
            each = unit._elements(self.walks.of(xs))
            if name == "dict":
                if not isinstance(xs, F.IdentExpr) \
                        or not self.walks.is_dict(xs):
                    continue
            elif view and xs.func.member == "items":
                if name != "list":
                    continue
            elif not (ranged or text) and not (
                    (view or not isinstance(xs, F.Comprehension)
                     and self._is_walked(xs, name))
                    and each and (each <= TD._S or each <= TD._I | TD._B)):
                continue
            x = self.name(_KEY)
            made = f"{{{x} for {x} in y}}" if name == "set" \
                else f"[{x} for {x} in y]"
            if name == "dict":
                made = f"{{{x}: {xs.name}[{x}] for {x} in y}}"
            elif view and xs.func.member == "items":
                xs = xs.func.obj
                made = f"[({x}, {xs.name}[{x}]) for {x} in y]"
            new = self._at(n, made)[0].value
            new.generators[0].iterable = xs
            if name == "sorted":
                self._asked(n, _GET, _IN_ORDER, new)
            else:
                n.__class__, n.__dict__ = new.__class__, new.__dict__

    def slices(self) -> None:
        """`s[i:j]` and `s[::-1]` of a string."""
        TD = self.TD
        if self.wide or self.walks.unit.character != TD._C:
            return
        for n in self.nodes:
            if not isinstance(n, F.SliceExpr) or self.walks.of(n.obj) != TD._S:
                continue
            step = n.step.operand if isinstance(n.step, F.UnaryOp) \
                and n.step.op == "-" else n.step
            if step is not None and (not isinstance(step, F.IntLiteral)
                                     or not step.value) or not all(
                    x is None or self.walks.of(x) == TD._I
                    for x in (n.start, n.stop)):
                continue
            by = 1 if step is None else int(step.value)
            by, down = (-by, True) if step is not n.step else (by, False)
            far = F.IntLiteral((1 << 62) - 1, line=n.line, col=n.col)
            none = F.UnaryOp("-", F.IntLiteral((1 << 62) - 1), line=n.line,
                             col=n.col)
            first, last = (far, none) if down else (
                F.IntLiteral(0, line=n.line, col=n.col), far)
            call = F.CallExpr(None, [], [], line=n.line, col=n.col)
            self._asked(call, _GET, (_BACKWARDS if down else _FORWARDS)
                        .replace("BY", str(by)), n.obj,
                        first if n.start is None else n.start,
                        last if n.stop is None else n.stop)
            n.__class__, n.__dict__ = call.__class__, dict(call.__dict__)

    def splits(self) -> None:
        """`s.split(",")` and `s.split()` as a list of the pieces, each found
        by its number."""
        TD = self.TD
        if self.wide or self.walks.unit.character != TD._C:
            return
        for n in self.nodes:
            if not isinstance(n, F.CallExpr) or n.kwargs or len(n.args) > 1 \
                    or getattr(n.func, "member", None) != "split" \
                    or not self._same_again(n.func.obj) \
                    or self.walks.of(n.func.obj) != TD._S or n.args and not (
                        isinstance(n.args[0], F.StringLiteral)
                        and not M.is_interpolated_literal(n.args[0])
                        and F.decoded_literal(n.args[0])):
                continue
            one, at = self.name(_GET), self.name(_PLACE)
            sources = [f"def {one}" + (_PIECE if n.args else _WORD)]
            many = "s.count(sep) + 1"
            if not n.args:
                count = self.name(_GET)
                sources.append(f"def {count}" + _WORDS)
                many = f"{count}(s)"
            for source in sources:
                self.added += self._at(n, source)
            new = self._at(n, f"[{one}(s, {'sep, ' if n.args else ''}{at}) "
                              f"for {at} in range({many})]")[0].value
            for x in list(M.iter_nodes([new])):
                part = {"s": n.func.obj, "sep": (n.args or [None])[0]}.get(
                    getattr(x, "name", None))
                if part is not None:
                    x.__class__, x.__dict__ = part.__class__, dict(
                        part.__dict__)
            n.__class__, n.__dict__ = new.__class__, new.__dict__

    def strips(self) -> None:
        """`s.strip(chars)` and `s.rstrip(chars)`."""
        TD = self.TD
        for n in self.nodes:
            if not self.wide and self.walks.unit.character == TD._C \
                    and isinstance(n, F.CallExpr) and len(n.args) == 1 \
                    and not n.kwargs \
                    and getattr(n.func, "member", None) in ("strip", "rstrip") \
                    and self.walks.of(n.func.obj) == TD._S \
                    and self.walks.of(n.args[0]) == TD._S:
                self._asked(n, _GET, _STRIPPED, n.func.obj, n.args[0],
                            F.IntLiteral(int(n.func.member == "strip"),
                                         line=n.line, col=n.col))

    def _same_again(self, node) -> bool:
        """Whether `node` can be evaluated for each piece."""
        from formal.text_items import _again                   # lazy — cycle
        return _again(node) or isinstance(node, F.CallExpr) \
            and isinstance(node.func, F.MemberExpr) and not node.kwargs \
            and node.func.member in ("lower", "upper", "strip", "lstrip",
                                     "rstrip", "replace") \
            and self._same_again(node.func.obj) and all(map(_again, node.args))

    def _is_set(self, node) -> bool:
        return self.walks.shape(self.walks.of(node)) == "set"

    def equals(self) -> None:
        """`a == b` and `a != b` of two lists, tuples or dicts, and the set
        comparisons by their elements."""
        TD, unit = self.TD, self.walks.unit
        for n in self.nodes:
            if not isinstance(n, F.BinaryOp) or n.op not in (
                    "==", "!=", "<", "<=", ">", ">="):
                continue
            sides = [self.walks.of(x) for x in (n.left, n.right)]
            shape = [self.walks.shape(held) for held in sides]
            if shape[0] is None or shape[0] != shape[1]:
                continue
            if shape[0] == "set":
                self._set_comparison(n, sides)
                continue
            if n.op not in ("==", "!="):
                continue
            each = [unit._elements(held) for held in sides]
            words = [each] if shape[0] != "dict" else [each, [
                frozenset().union(*(unit.boxes[a[1]].elem for a in held))
                for held in sides]]
            if not all(a <= kind and b <= kind for a, b in words
                       for kind in [TD._S if a <= TD._S else TD._I | TD._B]):
                continue
            call = F.CallExpr(None, [], [], line=n.line, col=n.col)
            self._asked(call, _GET, _SAME[
                "dict" if shape[0] == "dict" else ""], n.left, n.right)
            other = call if n.op == "==" else F.UnaryOp(
                "not", call, line=n.line, col=n.col)
            n.__class__, n.__dict__ = other.__class__, dict(other.__dict__)

    def _set_comparison(self, n, sides) -> None:
        """`a == b`, `a <= b` and their kin between two sets, by their
        elements: `>` and `>=` read the same helpers with the sides swapped."""
        TD = self.TD
        each = [self.walks.unit._elements(h) for h in sides]
        if not all(a <= kind and b <= kind for a, b in [each]
                   for kind in [TD._S if a <= TD._S else TD._I | TD._B]):
            return
        op = n.op
        if op in ("==", "!="):
            call = F.CallExpr(None, [], [], line=n.line, col=n.col)
            self._asked(call, _GET, _SAME["set"], n.left, n.right)
            other = call if op == "==" else F.UnaryOp(
                "not", call, line=n.line, col=n.col)
            n.__class__, n.__dict__ = other.__class__, dict(other.__dict__)
            return
        swapped = op in (">", ">=")
        args = (n.right, n.left) if swapped else (n.left, n.right)
        call = F.CallExpr(None, [], [], line=n.line, col=n.col)
        self._asked(call, _GET, _SUBSET["lt" if op in ("<", ">") else "le"],
                    *args)
        n.__class__, n.__dict__ = call.__class__, dict(call.__dict__)

    def _viewed(self, xs):
        """`d.values()` as a list of them, and `d.keys()` as `d`."""
        func = getattr(xs, "func", None)
        if not isinstance(xs, F.CallExpr) or xs.args or xs.kwargs \
                or not isinstance(func, F.MemberExpr) \
                or not isinstance(func.obj, F.IdentExpr) \
                or func.member not in ("keys", "values") \
                or not self.walks.is_dict(func.obj):
            return xs
        self.changed = True
        if func.member == "keys":
            return func.obj
        name, key = func.obj.name, self.name(_KEY)
        return self._at(xs, f"[{name}[{key}] for {key} in {name}]")[0].value

    def _is_walked(self, xs, name) -> bool:
        """Whether `xs` is a container a function can be given, or a generator
        that can be one: `any` and `all` may leave the rest of it unasked."""
        if isinstance(xs, F.Comprehension):
            return xs.kind in ("list", "set") or xs.kind == "generator" and (
                name not in ("any", "all") or not any(
                    isinstance(c, (F.CallExpr, F.SubscriptExpr, F.WalrusExpr))
                    or isinstance(c, F.BinaryOp) and c.op in ("/", "//", "%")
                    for c in M.iter_nodes([xs.element, *[
                        c for g in xs.generators for c in g.conditions]])))
        return self.walks.shape(self.walks.of(xs)) is not None

    def gets(self) -> None:
        for n in self.nodes:
            if not isinstance(n, F.CallExpr) or n.kwargs \
                    or not isinstance(n.func, F.MemberExpr) \
                    or n.func.member != "get" or len(n.args) not in (1, 2) \
                    or any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                           for a in n.args) \
                    or not self.walks.is_dict(n.func.obj):
                continue
            unit = self.walks.unit
            held = frozenset().union(*(
                unit.boxes[a[1]].elem for a in self.walks.of(n.func.obj)
                if isinstance(a, tuple)))
            other = self.walks.of(n.args[1]) if len(n.args) == 2 \
                else self.TD._N
            if not self._one_kind(held, other):
                continue
            other = n.args[1] if len(n.args) == 2 \
                else self._at(n, "None")[0].value
            self._asked(n, _GET, """(d, k, other):
    return d[k] if k in d else other
""", n.func.obj, n.args[0], other)


def write(stmts, whole) -> bool:
    """Rewrite `stmts` in place; whether anything changed."""
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python:
        return False
    nodes = list(TD._everything(stmts))
    if not any(isinstance(n, F.CallExpr) and (
            getattr(n.func, "name", None) in _NAMES
            or getattr(n.func, "member", None) in (
                "get", "keys", "values", "items", "join", "split", "strip", "rstrip", *_SET_METHODS))
            or isinstance(n, F.BinaryOp) and n.op in (
                "==", "!=", "<", "<=", ">", ">=")
            or isinstance(n, F.SliceExpr)
            or isinstance(n, F.RaiseStmt) and isinstance(n.value, F.CallExpr)
            and n.value.args
            or isinstance(n, (F.ForStmt, F.Generator))
            and _may_be_text(n.iterable)
            for n in nodes):
        return False
    writer = _Writer(whole, nodes, stmts)
    writer.gets()
    writer.folds()
    writer.copies()
    writer.slices()
    writer.splits()
    writer.strips()
    writer.equals()
    SC.write(writer)
    writer.comprehensions()
    writer.loops(stmts)
    stmts += writer.added
    return writer.changed
