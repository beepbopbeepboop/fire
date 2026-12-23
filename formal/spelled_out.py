"""Loops and lookups of Python code written as what the emitters lower.

`for i, x in enumerate(xs)` counts beside a loop over `xs`, `for k, v in
d.items()` reads each value by its key, and `d.get(k, other)` is a call of

    def get(d, k, other):
        return d[k] if k in d else other

which evaluates all three once, as the method does. `d` has to be a dict in
every run (`formal/true_division.py`), and a `get` has to answer one kind of
value: `None` is the word 0, so it may stand beside a string or a container and
not beside a number.
"""

import fire_compiler as F

from formal import model as M

_COUNT, _KEY, _GET = "_fire_count_", "_fire_key_of_", "_fire_found_"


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


def _binds(nodes) -> set:
    from formal.module_variables import _bound_by              # lazy — cycle
    return {name for n in nodes for name in _bound_by(n)}


class _Writer:
    def __init__(self, whole, nodes):
        from formal import true_division as TD                 # lazy — cycle
        from formal.dict_walks import _Walks
        self.whole, self.TD, self.nodes = whole, TD, nodes
        self._walks_class, self._known = _Walks, None
        self.changed, self.added, self.many = False, [], 0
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
            return []
        parts, func = _targets(s.target), call.func
        if getattr(func, "name", None) == "enumerate" \
                and "enumerate" not in self.own and len(parts) == 2 \
                and parts[0].isidentifier() and len(call.args) in (1, 2) \
                and (len(call.args) == 1
                     or isinstance(call.args[1], F.IntLiteral)):
            count = self.name(_COUNT)
            first = call.args[1].value if len(call.args) == 2 else 0
            s.target, s.iterable = parts[1], call.args[0]
            s.body[0:0] = self._at(s, f"{count} = {count} + 1\n"
                                      f"{parts[0]} = {count}\n")
            return self._at(s, f"{count} = {first - 1}\n")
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
            name = self.name(_GET)
            self.added += self._at(
                n, f"def {name}(d, k, other):\n"
                   f"    return d[k] if k in d else other\n")
            n.args = [n.func.obj, n.args[0],
                      n.args[1] if len(n.args) == 2
                      else self._at(n, "None")[0].value]
            n.func = F.IdentExpr(name, line=n.line, col=n.col)


def write(stmts, whole) -> bool:
    """Rewrite `stmts` in place; whether anything changed."""
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python or any(str(getattr(s, "name", "")).startswith(_GET)
                               for s in stmts):
        return False
    nodes = list(TD._everything(stmts))
    if not any(isinstance(n, F.CallExpr) and (
            getattr(n.func, "name", None) == "enumerate"
            or getattr(n.func, "member", None) in (
                "get", "keys", "values", "items")) for n in nodes):
        return False
    writer = _Writer(whole, nodes)
    writer.gets()
    writer.loops(stmts)
    stmts += writer.added
    return writer.changed
