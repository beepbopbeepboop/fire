"""What `print` and an f-string field write, where only the inference knows it.

A bool is the word 0 or 1 and a string is an address, so a value read out of a
container, a field or another name has a word that does not say how CPython
prints it. The emitters decide from the function's own source; what they cannot
see there, the inference in `formal/true_division.py` finds over the whole unit
and its libraries, and it is said here on the operands themselves.
"""

import fire_compiler as F

from formal import model as M

#: The operands whose own shape does not say it.
_READS = (F.IdentExpr, F.CallExpr, F.SubscriptExpr, F.MemberExpr, F.BinaryOp,
          F.TernaryExpr)


def _shown(n) -> list:
    if not isinstance(n, F.CallExpr) or not isinstance(n.func, F.IdentExpr):
        return []
    return n.args if n.func.name in ("print", "str", "format") \
        else n.args[:1] if n.func.name == M.FORMAT_FIELD_CALL else []


class _Bound:
    """What each name holds where it is printed: the inference has one answer
    for a name, and `for x in names: …` may be followed by `for x in flags: …`.
    A name is followed through the blocks of one body for as long as one
    assignment or one loop is known to be the last that bound it."""

    def __init__(self, TD, unit, shared):
        self.TD, self.unit, self.shared = TD, unit, shared
        self.found = {}                          # {id(printed node): types}
        self.returns, self.gave, self.here = {}, {}, None

    def body(self, fn, body) -> None:
        self.here = id(fn)
        self.returns.pop(self.here, None)
        self.walk(body, {})
        if fn is not None and self.here in self.returns:
            self.gave[self.here] = self.returns[self.here] | (
                self.TD._EMPTY if M.returns_on_every_path(body) else self.TD._N)

    def _names(self, nodes) -> set:
        """Every name bound somewhere in `nodes`."""
        out = set()
        for n in self.TD._everything(nodes):
            out.update(self.unit._target_names(getattr(n, "target", None)))
            for t in getattr(n, "targets", None) or ():
                out.update(self.unit._target_names(t))
            if isinstance(n, F.LambdaExpr):
                out.update(name for name, _d in self.unit._params(n))
            for name in (None if isinstance(n, F.IdentExpr)
                         else getattr(n, "name", None),
                         getattr(n, "alias", None)):
                out.update([name] if isinstance(name, str)
                           else self.unit._target_names(name))
        return out

    def _of(self, node, held):
        if isinstance(node, F.IdentExpr) and node.name in held:
            return held[node.name]
        if isinstance(node, F.CallExpr) and isinstance(node.func, F.IdentExpr):
            fns = self.unit.types.get(id(node.func), self.TD._T)
            if all(isinstance(a, tuple) and a[0] == "fn" and a[1] in self.gave
                   for a in fns):
                by_call = self.unit.of(node)
                if by_call and by_call != self.TD._T:
                    return by_call
                if all(getattr(self.unit.defs.get(a[1]), "_from_library", False)
                       for a in fns):
                    return by_call
                return frozenset().union(*[self.gave[a[1]] for a in fns])
        return self.unit.of(node)

    def _look(self, node, held) -> None:
        inner = self._names([node])              # a comprehension's, a lambda's
        held = {k: v for k, v in held.items() if k not in inner}
        for n in self.TD._everything(node):
            for a in _shown(n):
                if isinstance(a, (F.IdentExpr, F.CallExpr)):
                    self.found[id(a)] = self._of(a, held)

    def _set(self, held, name, types) -> None:
        held.pop(name, None)
        if name not in self.shared and types and not types & self.TD._T:
            held[name] = types

    def walk(self, body, held) -> None:
        for s in body or []:
            self._step(s, held)

    def _step(self, s, held) -> None:
        if isinstance(s, (F.FunctionDef, F.StructDef)):
            held.pop(s.name, None)
            return
        if isinstance(s, (F.AssignStmt, F.VarDecl, F.ExprStmt, F.ReturnStmt)):
            value = getattr(s, "value", None)
            self._look(value, held)
            name = s.name if isinstance(s, F.VarDecl) else getattr(
                getattr(s, "target", None), "name", None)
            types = self._of(value, held) if value is not None else None
            if isinstance(s, F.ReturnStmt):
                self.returns[self.here] = self.returns.get(
                    self.here, self.TD._EMPTY) | (types or self.TD._N)
            for bound in self._names([s]):
                held.pop(bound, None)
            if isinstance(name, str) and types is not None:
                self._set(held, name, types)
            return
        if "Import" in type(s).__name__:
            held.clear()
            return
        bound = self._names([s])
        if isinstance(s, F.IfStmt):
            self._look(s.condition, held)
            ends = []
            for body in [s.then_body, *[b for _c, b in s.elifs or []],
                         s.else_body]:
                ends.append(dict(held))
                self.walk(body, ends[-1])
            self._join(held, ends, bound)
            return
        if isinstance(s, (F.ForStmt, F.WhileStmt)):
            self._loop(s, held, bound)
            return
        for name in bound:
            held.pop(name, None)
        for name in getattr(s, "__dataclass_fields__", ()):
            part = getattr(s, name)
            if isinstance(part, list) and name.endswith("body"):
                self.walk(part, dict(held))
            else:
                self._look(part, held)

    @staticmethod
    def _join(held, ends, bound) -> None:
        """What `bound` may hold where the ways out of a statement meet."""
        for name in bound:
            types = {end.get(name) for end in ends}
            held.pop(name, None)
            if None not in types:
                held[name] = frozenset().union(*types)

    def _loop(self, s, held, bound) -> None:
        target = getattr(s, "target", None)
        name = target if isinstance(target, str) else getattr(
            target, "name", None)
        each = None
        if isinstance(s, F.ForStmt):
            self._look(s.iterable, held)
            each = self.unit._elements(self._of(s.iterable, held))
        leaves = any(isinstance(n, (F.BreakStmt, F.ContinueStmt))
                     for n in self.TD._everything(s.body))
        if leaves:
            for one in bound:
                held.pop(one, None)
        before = None
        while before != held:
            before = dict(held)
            inside = dict(held)
            if each is not None and name is not None and name.isidentifier():
                self._set(inside, name, each)
            else:
                self._look(getattr(s, "condition", None), inside)
            self.walk(s.body, inside)
            self._join(held, [{} if leaves else held.copy(), inside], bound)
        self.walk(s.else_body, held)


def note_variables(stmts, whole) -> None:
    """Say on a module's statements which of its variables are always floats: a
    function that reads one does not say what it was. `R += x` there is written
    out, because the emitters add the words of a variable that is not a local."""
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python or not TD._has_float(stmts):
        return
    floats = set()
    for s in stmts:
        name = s.name if isinstance(s, F.VarDecl) else getattr(
            getattr(s, "target", None), "name", None) \
            if isinstance(s, F.AssignStmt) else None
        if name and whole.unit().vars.get(("module", name)) == TD._FL:
            M.note_holds(s, M.FLOAT_KIND)
            floats.add(name)
    if not floats:
        return
    _write_out(whole.unit()._own(stmts), floats, stmts)
    for fn in TD._everything(stmts):
        if isinstance(fn, F.FunctionDef):
            _write_out(M.iter_nodes(fn.body), floats & {
                name for n in M.iter_nodes(fn.body)
                if isinstance(n, F.GlobalStmt) for name in n.names}, fn.body)


def _write_out(nodes, names, body=None) -> None:
    """`x += v` as `x = x + v` for these names, in the bodies of `nodes`."""
    bodies = [body or []] + [
        part for n in list(nodes) for name in M._node_field_names(n)
        for held in [getattr(n, name)] if isinstance(held, list)
        for part in [held, *[x for t in held if isinstance(t, tuple)
                             for x in t if isinstance(x, list)]]]
    for part in bodies:
        for i, s in enumerate(part):
            if isinstance(s, F.AugAssignStmt) and isinstance(
                    s.target, F.IdentExpr) and s.target.name in names:
                part[i] = F.AssignStmt(
                    target=s.target, line=s.line, col=s.col,
                    value=F.BinaryOp(
                        op=s.op.rstrip("=") or s.op,
                        left=F.IdentExpr(name=s.target.name, line=s.line,
                                         col=s.col),
                        right=s.value, line=s.line, col=s.col))
                M.note_holds(part[i], M.FLOAT_KIND)


def note(stmts, whole) -> None:
    """Say on what `stmts` print whether it is text or a bool."""
    from formal import true_division as TD                     # lazy — cycle
    nodes = list(TD._everything(stmts))
    shown = [a for n in nodes for a in _shown(n) if isinstance(a, _READS)]
    if not whole.python or not shown:
        return
    unit = whole.unit()
    last = _Bound(TD, unit, {name for n in nodes if isinstance(
        n, (F.GlobalStmt, F.NonlocalStmt)) for name in n.names} | {
            n.name for n in nodes if isinstance(n, F.WalrusExpr)})
    functions = [n for n in nodes if isinstance(n, F.FunctionDef)
                 and not n.is_generator and not n.is_async]
    for _ in range(2):                  # a result may be of one further down
        for fn in functions:
            last.body(fn, fn.body)
    last.body(None, stmts)
    for node in shown:
        held = last.found.get(id(node), unit.of(node))
        if held == TD._B:
            M.note_shown(node, M.SHOWN_BOOL)
        elif held == TD._C:
            M.note_shown(node, M.SHOWN_CHARACTER)
        elif held == TD._I:
            M.note_shown(node, M.SHOWN_NUMBER)
        elif held == TD._N and isinstance(node, (F.IdentExpr, F.CallExpr)):
            M.note_shown(node, M.SHOWN_NONE)
        elif held == TD._B | TD._N:
            M.note_shown(node, M.SHOWN_BOOL_OR_NONE)
        elif held == TD._I | TD._N:
            M.note_shown(node, M.SHOWN_NUMBER_OR_NONE)
        elif TD.STR in held and held <= TD._S | TD._N:
            M.note_shown(node, M.SHOWN_TEXT if held == TD._S
                         else M.SHOWN_TEXT_OR_NONE)
        elif TD.BYTES in held and held <= TD._S | TD._N | TD._BY:
            # A `bytes` is the text its word is, and prints as the `str` of
            # the same characters. CPython spells one that is not a literal
            # `b'...'`, which a runtime value has no spelling to; the bare
            # text is what this path wrote for it before the inference told
            # a `bytes` from a `str` per value, and the literals and the
            # names their bindings resolve keep their spelling (`is_bytes`
            # in the print lowering, asked before any of these notes).
            M.note_shown(node, M.SHOWN_TEXT_OR_NONE
                         if TD.NONE in held else M.SHOWN_TEXT)
