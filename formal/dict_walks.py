"""Which names are dicts and strings, and which walks are over something else.

A block does not say whether it holds pairs, so an emitter that meets an
undeclared parameter reads it as a list:

    def value(d, k):
        return d[k]

    value({1: 5, 7: 8}, 7)

And a store of a new key inside a `for` stops the program, as CPython does when
the loop is over that dict. The emitters know only that there is a loop. In

    def count(words):
        seen = {}
        for w in words:
            seen[w] = 1

it is over another container. Both are said here on the nodes, from the
inference in `formal/true_division.py`, for Python code.
"""

import fire_compiler as F

from formal import model as M

#: The methods whose answer is walked as the dict itself is, and the functions
#: that walk what they are given while their own answer is walked.
_VIEWS = frozenset({"keys", "values", "items"})
_WALKERS = frozenset({"enumerate", "zip", "reversed", "iter", "map", "filter"})


class _Walks:
    def __init__(self, unit, nodes):
        from formal import true_division as TD                 # lazy — cycle
        self.unit, self.TD = unit, TD
        self.lazy = {id(n) for n in nodes if isinstance(n, F.CallExpr)
                     and getattr(n.func, "name", None) in _WALKERS
                     or isinstance(n, F.Comprehension)
                     and n.kind == "generator"}

    def of(self, node):
        return self.unit.types.get(id(node), self.TD._T)

    def is_pairs(self, key) -> bool:
        return key[1] in ("dict", "copy") \
            and self.unit.shapes.get(key, "dict") == "dict" \
            or self.unit.shapes.get(key) == "dict" \
            or key[0] == "annotation" and key[1].lower().startswith("dict")

    def shape(self, held):
        """"list", "tuple", "set" or "dict", where the types `held` are only
        containers of that one kind; else None."""
        shapes = set()
        for a in held:
            key = a[1] if isinstance(a, tuple) and a[0] == "box" else (0, "pair")
            shapes.add(None if key[0] in self.lazy or key[1] in (
                *_VIEWS, "pair") else self.unit.shapes.get(
                    key, "dict" if key[1] == "dict" else None))
        shape = shapes.pop() if len(shapes) == 1 else None
        return shape if shape in ("list", "tuple", "set", "dict") else None

    def is_dict(self, node) -> bool:
        """Whether `node` is one in every run, and no declaration says it."""
        held = self.of(node) - self.TD._N
        return bool(held) and all(
            isinstance(a, tuple) and a[0] == "box" and a[1][1] != "copy"
            and a[1][0] != "annotation" and self.is_pairs(a[1]) for a in held)

    # ── a store while something is walked ──

    def _walked(self, node) -> list:
        """The expressions whose containers a walk over `node` is over."""
        if isinstance(node, F.CallExpr):
            func = node.func
            if isinstance(func, F.MemberExpr) and func.member in _VIEWS:
                return self._walked(func.obj)
            if getattr(func, "name", None) in _WALKERS:
                return [x for a in node.args for x in self._walked(a)]
        return [node]

    def _apart(self, walked, store, own) -> bool:
        """Whether `walked` is never the dict `store` puts a pair in. `own` are
        the nodes of the function they are in."""
        TD, held = self.TD, self.of(store.obj)
        for a in self.of(walked):
            if a == TD.TOP:
                # A dict this call has made and shown to nobody.
                if not all(isinstance(b, tuple) and b[0] == "box"
                           and b[1][0] in own and b not in self.unit.escaped
                           for b in held):
                    return False
            elif not isinstance(a, tuple):
                continue                                      # a string
            elif a[0] != "box" or a[1][1] in _VIEWS or a[1][0] in self.lazy:
                return False
            elif a in held or self.is_pairs(a[1]) and any(
                    not isinstance(b, tuple) or b[0] != "box"
                    or "annotation" in (a[1][0], b[1][0]) for b in held):
                return False
        return True

    def note_stores(self, stmts, walked, own) -> None:
        for s in stmts:
            if isinstance(s, F.FunctionDef):
                self.note_stores(s.body, [], {id(n) for n in M.iter_nodes(
                    s.body)})
                continue
            if isinstance(s, F.StructDef):
                self.note_stores(M.struct_methods(s), [], own)
                continue
            target = getattr(s, "target", None)
            targets = [target] if isinstance(s, F.AssignStmt) else [
                n for n in M.iter_nodes([s])
                if isinstance(n, F.SubscriptExpr)] \
                if isinstance(s, F.DelStmt) else []
            for t in targets:
                if walked and isinstance(t, F.SubscriptExpr) and all(
                        self._apart(w, t, own) for w in walked):
                    M.note_apart(t)
            inside = walked + self._walked(s.iterable) \
                if isinstance(s, F.ForStmt) else walked
            for name in M._node_field_names(s):
                part = getattr(s, name)
                if isinstance(part, list):
                    self._blocks(part, inside, own)

    def _blocks(self, part, walked, own) -> None:
        """The statements in the list `part`: a body, or `elif`s, or cases."""
        for x in part:
            if isinstance(x, (list, tuple)):
                self._blocks(x, walked, own)
            elif hasattr(x, "__dict__"):
                self.note_stores([x], walked, own)


def _note_kinds(nodes, whole, TD) -> None:
    """What `len` is asked of, which loops bind a string, and which operators
    and methods are a string's."""
    reads = (F.IdentExpr, F.MemberExpr, F.SubscriptExpr, F.CallExpr)
    words = any(isinstance(n, F.StringLiteral) for n in nodes)
    blobs = any(isinstance(n, (F.ListExpr, F.TupleExpr, F.SetExpr,
                               F.Comprehension)) for n in nodes)
    walks = _Walks(whole.unit(), nodes) if blobs else None
    for n in nodes:
        if blobs and isinstance(n, F.BinaryOp) \
                and n.op in ("|", "&", "-", "^", "+", "*"):
            _note_made(n, walks, TD)
        if isinstance(n, F.CallExpr) and len(n.args) == 1 and not n.kwargs \
                and getattr(n.func, "name", None) == "len" \
                and isinstance(n.args[0], reads):
            held = whole.unit().of(n.args[0]) - TD._N
            if held in (TD._S, TD._BY):
                M.note_length(n.args[0], M.STR_KIND)
            elif _all_boxes(held):
                M.note_length(n.args[0], M.LIST_PREFIX)
        elif words and isinstance(n, F.CallExpr) \
                and isinstance(n.func, F.MemberExpr) \
                and M.is_string_method(n.func.member):
            for text in (n.func.obj, *n.args):
                if isinstance(text, reads) \
                        and whole.unit().of(text) in (TD._S, TD._BY):
                    M.note_text(text)
        elif words and isinstance(n, F.BinaryOp) and n.op in (
                "+", "==", "!="):
            for side in (n.left, n.right, *([n] if n.op == "+" else ())):
                if isinstance(side, (*reads, F.BinaryOp)) \
                        and whole.unit().of(side) in (TD._S, TD._BY):
                    M.note_text(side)
        elif words and isinstance(n, (F.ForStmt, F.Generator)) \
                and isinstance(n.iterable, reads):
            held = whole.unit().of(n.iterable)
            if _all_boxes(held) \
                    and whole.unit()._elements(held) in (TD._S, TD._BY):
                M.note_items(n.iterable, M.STR_KIND)


def _note_made(n, walks, TD) -> None:
    """`n` adds two lists or two tuples, repeats one, or combines two sets."""
    sides = [walks.of(x) for x in (n.left, n.right)]
    if n.op == "*":
        many = [x for x, held in zip((n.left, n.right), sides)
                if walks.shape(held) in ("list", "tuple")]
        if len(many) == 1:
            M.note_container(many[0])
        return
    if all(held and held <= TD._I | TD._B | TD._FL | TD._S for held in sides):
        M.note_scalar(n)
    shape = walks.shape(sides[0])
    if shape != walks.shape(sides[1]) or shape not in (
            ("list", "tuple") if n.op == "+" else ("set",)):
        return
    if shape == "set":
        M.note_set(n.left)
        M.note_set(n.right)
    each = walks.unit._elements(sides[0] | sides[1])
    M.note_made(n, M.list_kind(
        M.STR_KIND if each == TD._S else M.INT_KIND
        if each <= TD._I | TD._B else None))


def _all_boxes(held) -> bool:
    return bool(held) and all(isinstance(a, tuple) and a[0] == "box"
                              and a[1][1] not in _VIEWS for a in held)


def note(stmts, whole) -> None:
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python:
        return
    nodes = list(TD._everything(stmts))
    _note_kinds(nodes, whole, TD)
    if not any(isinstance(n, F.DictExpr) or isinstance(n, F.Comprehension)
               and n.kind == "dict" or isinstance(n, F.CallExpr)
               and getattr(n.func, "name", None) == "dict" for n in nodes):
        return
    walks = _Walks(whole.unit(), nodes)
    for n in nodes:
        # A METHOD CALL's receiver joins the walked shapes: `d.update(o)` in a
        # library function the inference follows from its call sites is the
        # same question `d[k]` and `k in d` ask of `d`, and the answer has to
        # reach the emitter's dict-method guard the same way — a note on the
        # NODE, read by `is_dict_value`'s `is_noted_dict` arm. Measured on the
        # part19 program (`def go(d): d.update({"cd": 5})`, called
        # `go({"ab": 1})`): the unit answers `d` a dict box in the unit that
        # sees the call site, and without this arm the note never lands on the
        # receiver node, so `is_dict_value` reads None and `update` is refused
        # for want of an evidence the inference already has.
        held = n.obj if isinstance(n, F.SubscriptExpr) else n.right \
            if isinstance(n, F.BinaryOp) and n.op in ("in", "not in") \
            else n.iterable if isinstance(n, (F.ForStmt, F.Generator)) \
            else n.func.obj if isinstance(n, F.CallExpr) \
            and isinstance(n.func, F.MemberExpr) \
            else None
        if held is not None and not isinstance(held, F.DictExpr) \
                and walks.is_dict(held):
            M.note_dict(held)
        # A METHOD CALL's ARGUMENTS join the same shapes, for the same reason
        # and through the same reader: `d.update(o)` asks "is o a dict" of
        # exactly the evidence the receiver question uses, and a note on the
        # argument NODE is what carries it — measured on the self-merge
        # (`d.update(d)`, which CPython answers as the no-op it is): the
        # receiver node is noted and passes the guard, the argument node is a
        # different node of the same name and was not, so the very call the
        # receiver guard admitted was refused at its argument.
        if isinstance(n, F.CallExpr) and isinstance(n.func, F.MemberExpr):
            for a in (getattr(n, "args", None) or ()):
                if not isinstance(a, F.DictExpr) and walks.is_dict(a):
                    M.note_dict(a)
    walks.note_stores(stmts, [], {id(n) for n in walks.unit._own(stmts)}
                      if not whole.library else set())
