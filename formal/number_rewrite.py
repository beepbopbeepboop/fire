"""The rewrite `formal/true_division.py` makes from its inference.

Each name, result, parameter, field and container element has one kind of word:

  * RAW: this path's own word, for one that is never a float or an `int |
    None`;
  * DOUBLE: for one that always is a float;
  * TAGGED: `formal/number_words.py`'s word, for one that is a float and
    something else, or an `int` and `None`, depending on the path or the call.

A value is converted where it enters one of another kind, and every use of a
TAGGED word is a helper call. An expression that has no lowering, or that CPython
raises for, stops the run with its reason: the code around it may be right, and
nothing here says whether the expression is ever reached."""

import copy
import math

import fire_compiler as F

from formal import model as M
from formal import module_variables as MV
from formal import number_words as NW
from formal.true_division import (
    DOUBLE, FLOAT, NONE, RAW, STR, TAGGED, _ARITH, _BOX_TAKERS, _COMPARE,
    _DUNDER, _EMPTY, _FL, _I, _N, _S, _T, _abi_of, _at, _is_node, _refuse,
    _spell, _words, is_helper, order, rep, scalars, split_augmented)

_NUM = NW.PREFIX
_PLAIN = (F.IdentExpr, F.IntLiteral, F.FloatLiteral, F.StringLiteral,
          F.BoolLiteral)
_BITS = ("&", "|", "^", "<<", ">>")
#: Methods of a container of floats that this path has a lowering for.
_BOX_METHODS = frozenset({"append", "insert", "extend", "pop", "clear", "copy",
                          "get", "keys", "values", "items", "reverse",
                          "setdefault", "popitem", "add"})


def _boxed(types) -> bool:
    return any(isinstance(a, tuple) and a[0] == "box" for a in types)


class Rewrite:
    def __init__(self, unit, used=()):
        self.unit = unit
        self.used: set = set(used)
        self.first: list = []           # (body, statement to open it with)
        self.made: list = []            # functions built for one display
        self.count = 0
        self.into_name = self.rows = None
        self.rebound: set = set()
        self.storing = _EMPTY
        #: The value of the statement in hand, and what goes before it.
        self.top, self.before = None, []

    def run(self):
        u = self.unit
        self.block(u.stmts, u.module)
        for st in u.structs.values():
            for f in st.fields:
                if _is_node(getattr(f, "value", None)):
                    f.value = self.into(f.value, u.scopes[id(st)],
                                        self.field(f))
                if rep(self.field(f)) != RAW \
                        and getattr(f, "type_ann", None) is not None:
                    f.type_ann = "Float64"
        for fid, fn in list(u.defs.items()):
            self.define(fid, fn)
        for body, stmt in self.first:
            body.insert(0, stmt)
        return NW.definitions(self.used) + self.made

    # ── small makers ──

    def helper(self, name, at, *args):
        self.used.add(name)
        return _at(at, F.CallExpr, func=_at(at, F.IdentExpr, name=name),
                   args=list(args), kwargs=[])

    def num(self, name, at, *args):
        return self.helper(_NUM + name, at, *args)

    def number(self, n, at):
        lit = _at(at, F.IntLiteral, value=abs(n))
        return lit if n >= 0 else _at(at, F.UnaryOp, op="-", operand=lit)

    def spare(self, at):
        self.count += 1
        return f"_fire_held_{self.count}"

    def hold(self, node, types, scope):
        """`(a := node, a)`: the statement-less way to read a value twice."""
        if isinstance(scope.node, (F.LambdaExpr, F.Comprehension, F.StructDef)):
            _refuse(f"`{_spell(node)}` is read twice here, and there is no "
                    f"statement to hold it in; bind it to a name first")
        name = self.spare(node)
        # The read-before-store check does not follow an `and`.
        self.first.append((
            scope.node.body if scope.node is not None else self.unit.stmts,
            _at(node, F.AssignStmt, target=_at(node, F.IdentExpr, name=name),
                value=_at(node, F.IntLiteral, value=0) if rep(types) == RAW
                else _at(node, F.FloatLiteral, value=0.0))))
        return (_at(node, F.WalrusExpr, name=name, value=node),
                lambda: self.read(name, types, node))

    def read(self, name, types, at):
        got = _at(at, F.IdentExpr, name=name)
        return got if rep(types) == RAW else self.helper(NW.WORD, at, got)

    def field(self, f):
        name = getattr(f, "name", None) or getattr(
            getattr(f, "target", None), "name", None)
        return self.unit.slot(("attr", name))

    # ── conversions ──

    def to(self, node, types, want, at=None):
        """`node`, a value of `types` in its own kind of word, as a `want`."""
        types = scalars(types)
        have = rep(types)
        if have == want or want == TAGGED and have == DOUBLE or not types:
            return node
        if want == TAGGED:
            return self._tagged(node, types)
        if want == DOUBLE:
            return self.double(node) if have == RAW \
                else self.num("to_float", node, node)
        return self.num("as_int", node, node) if have == TAGGED \
            else self.num("whole", node, node)

    def into(self, node, scope, slot):
        """The value of `node` as a word of the slot whose types are `slot`."""
        new, types = self.expr(node, scope)
        return self.to(new, types, rep(slot))

    @staticmethod
    def is_literal(node):
        return isinstance(node, (F.IntLiteral, F.BoolLiteral, F.FloatLiteral,
                                 F.UnaryOp)) and type(
            M.fold_literal_expr(node)) in (int, bool, float) \
            or M.is_none_expr(node)

    def _tagged(self, node, types):
        known, value = True, None
        if isinstance(node, F.BoolLiteral):
            value = bool(node.value)
        elif isinstance(node, (F.IntLiteral, F.UnaryOp)):
            value = M.fold_literal_expr(node)
            known = type(value) is int
        elif not M.is_none_expr(node):
            known = False
        word = NW.small_word(value) if known else None
        if word is not None:
            return self.helper(NW.WORD, node, self.number(word, node))
        if types == _N:
            return self.num("none_of", node, node)
        none = "_or_none" if NONE in types else ""
        if STR in types:
            if types - _S - _N:
                _refuse(f"`{_spell(node)}` is {_words(types)}, and its word does "
                        f"not say which, where a float may stand as well")
            return self.num("of_text" + none, node, node)
        if any(isinstance(a, tuple) for a in types):
            return self.num("of_address_or_none", node, node)
        if none:
            return self.num("of_int_or_none", node, node)
        if isinstance(node, F.CompareChain) or isinstance(node, F.BinaryOp) \
                and node.op in _COMPARE \
                or isinstance(node, F.UnaryOp) and node.op == "not" \
                or isinstance(node, F.CallExpr) and isinstance(
                    node.func, F.IdentExpr) and node.func.name in (
                        "bool", _NUM + "truth", _NUM + "eq", _NUM + "is_none"):
            return self.num("of_bool", node, node)
        return self.num("of_int", node, node)

    @staticmethod
    def double(node):
        if isinstance(node, F.IntLiteral):
            return _at(node, F.FloatLiteral, value=float(int(node.value)))
        return _at(node, F.CallExpr, func=_at(
            node, F.IdentExpr, name="Float64"), args=[node])

    def integer(self, node, scope, where):
        """`node` where only an integer will do."""
        new, types = self.expr(node, scope)
        if rep(types) == DOUBLE and self.unit.python:
            # What CPython does.
            return self.num("not_an_int", node, new, F.StringLiteral(
                f"TypeError: a float is {where}, which takes an integer\\n"))
        return self.to(new, types, RAW)

    def truth(self, node, scope):
        """`node` as a condition."""
        if isinstance(node, F.UnaryOp) and node.op == "not":
            node.operand = self.truth(node.operand, scope)
            return node
        if isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
            node.left = self.truth(node.left, scope)
            node.right = self.truth(node.right, scope)
            return node
        new, types = self.expr(node, scope)
        if rep(types) == RAW:
            return new
        if rep(types) == DOUBLE:
            return _at(node, F.BinaryOp, op="!=", left=new,
                       right=_at(node, F.FloatLiteral, value=0.0))
        return self.num("truth", node, new)

    # ── definitions ──

    def define(self, fid, fn):
        u, scope = self.unit, self.unit.scopes[fid]
        result = u.slot((fid, "return"))
        kinds = {n: rep(u.slot((fid, n))) for n, _a in u._params(fn)}
        if isinstance(fn, F.LambdaExpr):
            fn._float_params = {n for n, k in kinds.items() if k != RAW}
            fn._float_result = rep(result) != RAW
            fn.params = [(p[0], self.into(p[1], scope.parent,
                                          u.slot((fid, p[0]))))
                         if len(p) > 1 and _is_node(p[1]) else p
                         for p in fn.params or []]
            if isinstance(fn.body, list):
                self.block(fn.body, scope)
            else:
                fn.body = self.into(fn.body, scope, result)
            return
        for name, value in (fn.param_defaults or {}).items():
            if _is_node(value):
                fn.param_defaults[name] = self.into(
                    value, scope.parent, u.slot((fid, name.lstrip("*"))))
        fn.params = [(p[0], "Float64") + tuple(p[2:])
                     if kinds.get(p[0], RAW) != RAW else p for p in fn.params]
        self.block(fn.body, scope)
        if rep(result) != RAW:
            fn.return_type = "Float64"
            if NONE in result and not M.returns_on_every_path(fn.body):
                fn.body.append(_at(fn, F.ReturnStmt, value=self.to(
                    _at(fn, F.NoneLiteral), _N, TAGGED)))
        elif fn.return_type == "float":
            fn.return_type = None

    # ── statements ──

    def block(self, body, scope):
        if body:
            out = []
            for s in body:
                held, self.before = self.before, []
                self.top = s.value if isinstance(
                    s, (F.AssignStmt, F.ReturnStmt)) else None
                made = self.stmt(s, scope)
                out += self.before
                self.before = held
                out += made if isinstance(made, list) else [made]
            body[:] = out

    def _nested(self, s, scope, names):
        for name in names:
            held = getattr(s, name, None)
            if isinstance(held, list):
                self.block(held, scope)
            elif _is_node(held):
                held = [held]
                self.block(held, scope)
                setattr(s, name, held)

    def stmt(self, s, scope):
        u = self.unit
        if isinstance(s, (F.FunctionDef, F.StructDef)):
            return s
        if isinstance(s, F.AugAssignStmt):
            return self._augmented(s, scope)
        if isinstance(s, F.AssignStmt):
            return self._assign(s, scope)
        if isinstance(s, F.VarDecl):
            if s.value is not None:
                slot = u.slot(u._key(s.name, scope))
                s.value = self.into(s.value, scope, slot)
                if rep(slot) != RAW and s.type_ann is not None:
                    s.type_ann = "Float64"
            return s
        if isinstance(s, F.MultiAssignStmt):
            return self._several(s, scope)
        if isinstance(s, F.ReturnStmt):
            return self._return(s, scope)
        if isinstance(s, F.IfStmt):
            s.condition = self.truth(s.condition, scope)
            self.block(s.then_body, scope)
            elifs = []
            for cond, body in s.elifs or []:
                cond = self.truth(cond, scope)
                self.block(body, scope)
                elifs.append((cond, body))
            s.elifs = elifs
            self._nested(s, scope, ("else_body",))
            return s
        if isinstance(s, F.WhileStmt):
            s.condition = self.truth(s.condition, scope)
            self._nested(s, scope, ("body", "else_body"))
            return s
        if isinstance(s, F.AssertStmt):
            for name in M._node_field_names(s):
                held = getattr(s, name)
                if _is_node(held):
                    setattr(s, name, self.truth(held, scope) if name != "msg"
                            else self.expr(held, scope)[0])
            return s
        if isinstance(s, (F.ForStmt, F.ComptimeForStmt)):
            return self._for(s, scope)
        if isinstance(s, F.MatchStmt):
            return self._match(s, scope)
        if isinstance(s, F.DelStmt):
            s.targets = [self._place(t, scope) for t in s.targets]
            return s
        if isinstance(s, F.ExprStmt):
            if self._prints(s.value, scope):
                return self._print(s, scope)
            s.value = self.expr(s.value, scope)[0]
            return s
        for name in M._node_field_names(s):
            if name not in ("target", "targets"):
                setattr(s, name, self._any(getattr(s, name), scope))
        return s

    def _any(self, value, scope):
        if isinstance(value, list) and value and all(
                self._statement(v) for v in value):
            self.block(value, scope)
            return value
        if isinstance(value, list):
            return [self._any(v, scope) for v in value]
        if isinstance(value, tuple):
            return tuple(self._any(v, scope) for v in value)
        if not _is_node(value):
            return value
        if self._statement(value):
            return self.stmt(value, scope)
        if type(value).__name__ in ("WithItem", "ExceptHandler"):
            for name in M._node_field_names(value):
                if name not in ("alias", "name", "exc_type"):
                    setattr(value, name, self._any(getattr(value, name),
                                                   scope))
            return value
        new, types = self.expr(value, scope)
        if rep(types) == TAGGED:
            _refuse(f"`{_spell(value)}` is {_words(types)}, and what reads it "
                    f"here has no lowering for that")
        return new

    @staticmethod
    def _statement(value) -> bool:
        return type(value).__name__.endswith("Stmt") or isinstance(
            value, (F.VarDecl, F.FunctionDef, F.StructDef))

    def _return(self, s, scope):
        fn = scope
        while fn is not None and not isinstance(fn.node, (F.FunctionDef,
                                                          F.LambdaExpr)):
            fn = fn.parent
        if fn is None:
            return s
        slot = self.unit.slot((id(fn.node), "return"))
        if s.value is None:
            if rep(slot) != RAW:
                s.value = self.to(_at(s, F.NoneLiteral), _N, TAGGED)
            return s
        if isinstance(s.value, (F.DictExpr, F.SetExpr)):
            name = self.spare(s)
            self.into_name, self.rows = name, None
            value = self.expr(s.value, scope)[0]
            rows, self.rows, self.into_name = self.rows, None, None
            if rows is not None:
                fn = scope.node
                box = self.unit._boxes_of(self.unit.of(rows[0]))[0]
                if isinstance(fn, F.FunctionDef) and not fn.return_type \
                        and rep(box.elem) == RAW:
                    # A name says less than the display it stands for.
                    fn.return_type = "Dict[Int, Int]" if rows[1] == "dict" \
                        else "Set[Int]"
                given = _at(s, F.AssignStmt, target=_at(
                    s, F.IdentExpr, name=name), value=value)
                s.value = _at(s, F.IdentExpr, name=name)
                return [*self._row_by_row(given, value, *rows), s]
            s.value = value
            return s
        s.value = self.into(s.value, scope, slot)
        return s

    def _assign(self, s, scope):
        """`target = value`, and the statements it takes."""
        t, u = s.target, self.unit
        if isinstance(t, (F.TupleExpr, F.ListExpr)):
            return self._unpack(s, scope)
        self.into_name = t.name if isinstance(t, F.IdentExpr) and not any(
            isinstance(n, F.IdentExpr) and n.name == t.name
            for n in M.iter_nodes([s.value])) else None
        self.rows = None
        value, types = self.expr(s.value, scope)
        rows, self.rows, self.into_name = self.rows, None, None
        self.storing = types
        slot = self._slot(t, scope)
        if rows is not None:
            return self._row_by_row(s, value, *rows)
        if slot is not None:
            value = self.to(value, types, rep(slot))
            if rep(slot) != RAW and s.type_ann is not None:
                s.type_ann = "Float64"
        elif rep(types) != RAW:
            _refuse(f"`{_spell(t)}` is given a float, and what it is a place in "
                    f"is not stated")
        if isinstance(t, F.MemberExpr) and _literal_word(value) is not None:
            # An `__init__` that only stores literals and its parameters is
            # inlined where the object is made.
            value = value.args[0]
        s.target, s.value = self._place(t, scope), value
        return s

    def _slot(self, t, scope):
        """The types of the place `t` names, or None where nothing says."""
        u = self.unit
        if isinstance(t, F.IdentExpr):
            return u.slot(u._key(t.name, scope) or ("module", t.name))
        if isinstance(t, F.MemberExpr):
            for a in u.of(t.obj):
                if isinstance(a, tuple) and a[0] == "ext":
                    abi = _abi_of(u.foreign[a[1]])
                    if rep(abi.fields.get(t.member, _T)) == RAW \
                            and rep(self.storing) != RAW:
                        self._unseen(t, [t.member], abi)
                    return abi.fields.get(t.member, _T)
            return u.slot(("attr", t.member))
        if isinstance(t, F.SubscriptExpr):
            boxes = u._boxes_of(u.of(t.obj))
            if isinstance(t.index, F.SliceExpr):
                return _EMPTY
            if boxes:
                self._own_words(t.obj, boxes)
                return frozenset().union(*[b.elem for b in boxes])
            return _T
        return None

    def _own_words(self, node, boxes):
        for b in boxes:
            if b.native is not None and b.native != b.words():
                _refuse(f"`{_spell(node)}` is given a float, and its other "
                        f"elements were made by code that stores other words")

    def _place(self, t, scope):
        """An assignment target: only what it reads is rewritten."""
        if isinstance(t, F.MemberExpr):
            t.obj = self.object(t.obj, scope)
        elif isinstance(t, F.SubscriptExpr):
            self._subscript(t, scope)
        elif isinstance(t, (F.TupleExpr, F.ListExpr)):
            t.elements = [self._place(e, scope) for e in t.elements]
        return t

    def _several(self, s, scope):
        value, types = self.expr(s.value, scope)
        plain = all(isinstance(t, F.IdentExpr) for t in s.targets)
        slots = [self._slot(t, scope) for t in s.targets]
        if all(slot is None or rep(slot) == rep(types) for slot in slots) \
                and (rep(types) == RAW or plain):
            s.value = value
            s.targets = [self._place(t, scope) for t in s.targets]
            return s
        name = self.spare(s)
        out = [_at(s, F.AssignStmt, target=_at(s, F.IdentExpr, name=name),
                   value=value)]
        for t, slot in zip(s.targets, slots):
            if slot is None:
                _refuse(f"`{_spell(t)}` is unpacked from a float")
            out.append(_at(s, F.AssignStmt, target=self._place(t, scope),
                           value=self.to(self.read(name, types, s), types,
                                         rep(slot))))
        return out

    def _unpack(self, s, scope):
        """`a, b = value`, by way of temporaries where a word changes kind."""
        u = self.unit
        value, types = self.expr(s.value, scope)
        s.value = value
        if rep(types) != RAW:
            _refuse(f"`{_spell(s.value)}` may be a float, and it is unpacked")
        after = []
        s.target = self._leaves(s.target, types, scope, after, s)
        return [s, *after] if after else s

    def _leaves(self, t, types, scope, after, at):
        u = self.unit
        if isinstance(t, (F.TupleExpr, F.ListExpr)):
            starred = any(isinstance(e, F.UnaryOp) for e in t.elements)
            parts = u.parts(types, len(t.elements), starred)
            t.elements = [self._leaves(e, part, scope, after, at)
                          for e, part in zip(t.elements, parts)]
            return t
        if isinstance(t, F.UnaryOp):
            if any(FLOAT in b.elem for b in u._boxes_of(types)):
                _refuse(f"`{_spell(t)}` gathers floats, and this path has no "
                        f"lowering for that")
            return t
        slot = self._slot(t, scope)
        if slot is None or rep(slot) == RAW and rep(types) == RAW:
            return self._place(t, scope)
        name = self.spare(at)
        after.append(_at(at, F.AssignStmt, target=self._place(t, scope),
                         value=self.to(self.read(name, types, at), types,
                                       rep(slot))))
        return _at(at, F.IdentExpr, name=name)

    def _augmented(self, s, scope):
        u, op, t = self.unit, s.op.rstrip("=") or s.op, s.target
        left, right = u.of(t), u.of(s.value)
        slot = self._slot(t, scope) or _EMPTY
        if op in ("|", "&", "-", "^") and any(
                FLOAT in b.elem for b in u._boxes_of(left | right)):
            if not isinstance(t, F.IdentExpr) or (
                    t.name not in scope.names or scope.node is not None
                    and t.name in {n for n, _a in u._params(scope.node)}):
                _refuse(f"`{_spell(t)} {s.op} …` changes a set that holds a "
                        f"float, and something else may hold that set")
            new = split_augmented(s, u)
            self.top = new.value
            return self._assign(new, scope)
        if FLOAT not in left | right | slot and (op != "/" or not u.python):
            s.target = self._place(t, scope)
            s.value = self.expr(s.value, scope)[0]
            return s
        from formal.optional_cells import rereadable
        before = []

        def once(node):
            if rereadable(node):
                return node
            name = self.spare(node)
            types = u.of(node)
            new, types = self.expr(node, scope)
            before.append(_at(s, F.AssignStmt, target=_at(
                s, F.IdentExpr, name=name), value=new))
            u.vars[u._key(name, scope) or self._own(name, scope)] = types
            got = _at(node, F.IdentExpr, name=name)
            u.types[id(got)] = types
            u.keep = getattr(u, "keep", []) + [got]
            return got

        if isinstance(t, F.MemberExpr):
            t.obj = once(t.obj)
        elif isinstance(t, F.SubscriptExpr):
            t.obj, t.index = once(t.obj), once(t.index)
        made = self.stmt(split_augmented(s, u), scope)
        return before + (made if isinstance(made, list) else [made])

    def _own(self, name, scope):
        """Bind a name this rewrite makes in the function `scope` is in."""
        while scope.node is not None and not isinstance(scope.node,
                                                        F.FunctionDef):
            scope = scope.parent
        scope.names.add(name)
        return (id(scope.node) if scope.node is not None else "module", name)

    def _for(self, s, scope):
        u = self.unit
        held = u.of(s.iterable)
        s.iterable, types = self.expr(s.iterable, scope)
        if rep(types) != RAW:
            _refuse(f"`{_spell(s.iterable)}` may be a float, and it is iterated")
        after = []
        # The emitters count in the loop's own variable, and Python does not.
        self.rebound = {
            n for b in u._own(s.body) if isinstance(b, (
                F.AssignStmt, F.AugAssignStmt)) for n in u._target_names(
                    b.target)}
        tree = M.for_target_tree(s.target) if isinstance(s.target, str) else None
        if tree is not None:
            new = self._tree(tree, u._elements(held), scope, after, s)
            if after:
                s.target = self._spelled(new, True)
        self._nested(s, scope, ("body", "else_body"))
        s.body[:0] = after
        return s

    def _tree(self, tree, types, scope, after, at):
        u = self.unit
        if isinstance(tree, list):
            starred = any(isinstance(t, str) and t.startswith("*")
                          for t in tree)
            return [self._tree(t, p, scope, after, at) for t, p in
                    zip(tree, u.parts(types, len(tree), starred))]
        if tree.startswith("*"):
            if any(FLOAT in b.elem for b in u._boxes_of(types)):
                _refuse(f"`{tree}` gathers floats, and this path has no "
                        f"lowering for that")
            return tree
        slot = u.slot(u._key(tree, scope))
        if rep(slot) == rep(types) and tree not in self.rebound:
            return tree
        name = self.spare(at)
        after.append(_at(at, F.AssignStmt, target=_at(
            at, F.IdentExpr, name=tree), value=self.to(
                self.read(name, types, at), types, rep(slot))))
        return name

    def _spelled(self, tree, top=False):
        if isinstance(tree, str):
            return tree
        return "(" + ", ".join(self._spelled(t) for t in tree) + (
            ",)" if len(tree) == 1 else ")")

    def _match(self, s, scope):
        """`match x`: an integer the patterns do not name stands for a value
        none of them equals."""
        new, types = self.expr(s.subject, scope)
        if rep(types) == RAW:
            s.subject = new
        else:
            seen = {0}
            for case in s.cases:
                for p in case.patterns:
                    for part in self._alternatives(p):
                        n = M.fold_literal_expr(part) if isinstance(
                            part, (F.IntLiteral, F.UnaryOp)) else None
                        if type(n) is int:
                            seen.add(n)
                        elif not (isinstance(part, F.IdentExpr)
                                  and part.name == "_"):
                            _refuse(f"`case {_spell(p)}` is matched against a "
                                    f"float; only integer patterns are lowered "
                                    f"for one here")
            s.subject = self.num("case", s, new, self.number(max(seen) + 1, s))
        for case in s.cases:
            if case.guard is not None:
                case.guard = self.truth(case.guard, scope)
            self.block(case.body, scope)
        return s

    def _alternatives(self, p):
        if isinstance(p, F.BinaryOp) and p.op == "|":
            return self._alternatives(p.left) + self._alternatives(p.right)
        return [p]

    # ── print ──

    def _prints(self, node, scope) -> bool:
        """Whether this is a `print` that has to ask a word what it is."""
        if not (isinstance(node, F.CallExpr)
                and isinstance(node.func, F.IdentExpr)
                and node.func.name == "print"
                and self.unit._home("print", scope) is None):
            return False
        return any(rep(self.unit.of(self._field(a))) == TAGGED
                   or self._listed(a) for a in node.args)

    @staticmethod
    def _field(arg):
        """The operand of a formatted field, or the argument itself."""
        if isinstance(arg, F.CallExpr) and isinstance(arg.func, F.IdentExpr) \
                and arg.func.name == M.FORMAT_FIELD_CALL and arg.args:
            return arg.args[0]
        return arg

    def _listed(self, arg):
        """Whether `arg` is one list, tuple or set of numbers, some a float."""
        types = self.unit.of(arg)
        boxes = self.unit._boxes_of(types)
        return bool(boxes) and all(
            isinstance(a, tuple) and a[0] == "box" and a[1][1] != "dict"
            for a in types) and all(
                FLOAT in b.elem and not b.key and not _boxed(b.elem)
                and STR not in b.elem for b in boxes)

    def _print(self, s, scope):
        """One `print` for each run of arguments whose text is known here, and
        a test of the word for each that is not."""
        call, out, items = s.value, [], []
        for a in call.args:
            if isinstance(a, F.UnaryOp) and a.op in ("*", "**"):
                _refuse(f"`{_spell(a)}` is printed one element at a time, and "
                        f"some are floats")
            field = self._field(a)
            listed = self._listed(a)
            new, types = self.expr(field, scope)
            if not isinstance(new, _PLAIN) and not (
                    is_helper(getattr(getattr(new, "func", None), "name", None))
                    and all(isinstance(x, _PLAIN) for x in new.args)):
                # Every argument is evaluated before the first is written.
                name = self.spare(a)
                out.append(_at(s, F.AssignStmt, target=_at(
                    s, F.IdentExpr, name=name), value=new))
                read = (lambda name=name, types=types:
                        self.read(name, types, s))
            else:
                read = lambda new=new: copy.deepcopy(new)       # noqa: E731
            items.append((a if field is not a else None, read, types, listed))
        kwargs = [(k, self.expr(v, scope)[0]) for k, v in call.kwargs]
        ends = dict(kwargs)
        for k in ("sep", "end"):
            if M.is_none_expr(ends.get(k)):
                ends.pop(k)
            if k in ends and not isinstance(ends[k], F.StringLiteral):
                name = self.spare(s)
                out.append(_at(s, F.AssignStmt, target=_at(
                    s, F.IdentExpr, name=name), value=ends[k]))
                ends[k] = _at(s, F.IdentExpr, name=name)
        sep = ends.pop("sep", None) or F.StringLiteral(" ")
        end = ends.pop("end", None) or F.StringLiteral("\\n")

        def write(args, last):
            new = copy.copy(call)
            new.args = args
            new.kwargs = [("sep", copy.deepcopy(sep)),
                          ("end", copy.deepcopy(last)),
                          *copy.deepcopy(list(ends.items()))]
            return _at(s, F.ExprStmt, value=new)

        run = []
        for i, (field, read, types, listed) in enumerate(items):
            last = end if i + 1 == len(items) else sep
            if not listed and rep(types) != TAGGED:
                value = read()
                if field is not None:
                    value = self._format(field, value)
                run.append(value)
                if i + 1 == len(items):
                    out.append(write(run, last))
                continue
            if run:
                out.append(write(run, sep))
                run = []
            if listed:
                out += self._print_list(s, items[i], write, last, scope)
            else:
                out.append(self._which(s, field, read, types, write, last))
        return out

    def _format(self, field, value):
        new = copy.copy(field)
        new.args = [value, *field.args[1:]]
        return new

    def _which(self, s, field, read, types, write, last):
        """`print` of one word, by what the word says it is."""
        spec = field.args[1].value if field is not None else ""

        def text(value):
            return write([value if field is None
                          else self._format(field, value)], last)
        if spec and spec[-1] in "eEfFgG%":
            return text(self.num("to_float", s, read()))
        if spec and spec[-1] in "bcdoxXn":
            return text(self.num("as_int", s, read()))
        arms = [(self.num("is_float", s, read()),
                 [text(self.helper(NW.WORD, s, read()))])]
        if NONE in types:
            arms.append((self.num("is_none", s, read()), [
                write([F.StringLiteral("None")], last)]
                if not spec else [_at(s, F.ExprStmt, value=self.num(
                    "stop", s, F.StringLiteral("TypeError: unsupported format "
                                               "string passed to None\\n")))]))
        if STR in types:
            arms.append((self.num("is_text", s, read()), [text(self.num(
                "text", s, self.num("text_word", s, read())))]))
        if types & (_I | _T):
            arms.append((self.num("is_bool", s, read()), [
                text(_at(s, F.BinaryOp, op="!=", left=self.num(
                    "show", s, read()), right=_at(s, F.IntLiteral, value=0)))
                if not spec else text(self.num("show", s, read()))]))
        return _at(s, F.IfStmt, condition=arms[0][0], then_body=arms[0][1],
                   elifs=arms[1:], else_body=[text(self.num(
                       "show", s, read()))])

    def _print_list(self, s, item, write, last, scope):
        """`[1, 2.5]`, element by element."""
        _field, read, types, _listed = item
        boxes = self.unit._boxes_of(types)
        self._own_words(s.value, boxes)
        elem = frozenset().union(*[b.elem for b in boxes])
        shapes = {self.unit.shapes.get(a[1]) for a in types}
        if shapes == {"tuple"}:
            return self._print_tuple(s, read, boxes, write, last)
        if shapes != {"list"}:
            _refuse(f"`{_spell(s.value)}` prints a container that holds a float")
        one, count = self.spare(s), self.spare(s)
        nothing = F.StringLiteral("")
        many = _at(s, F.IfStmt, condition=_at(
            s, F.BinaryOp, op="!=", left=_at(s, F.IdentExpr, name=count),
            right=_at(s, F.IntLiteral, value=0)),
            then_body=[write([F.StringLiteral(", ")], nothing)], elifs=[],
            else_body=None)
        body = [many,
                self._one(s, lambda: self.read(one, elem, s), elem, write,
                          nothing),
                _at(s, F.AssignStmt, target=_at(s, F.IdentExpr, name=count),
                    value=_at(s, F.IntLiteral, value=1))]
        return [write([F.StringLiteral("[")], nothing),
                _at(s, F.AssignStmt, target=_at(s, F.IdentExpr, name=count),
                    value=_at(s, F.IntLiteral, value=0)),
                _at(s, F.ForStmt, target=one, iterable=read(), body=body),
                write([F.StringLiteral("]")], last)]

    def _one(self, s, read, types, write, last):
        if rep(types) == TAGGED:
            return self._which(s, None, read, types, write, last)
        return write([read()], last)

    def _print_tuple(self, s, read, boxes, write, last):
        items = boxes[0].items
        if any(b.items != items for b in boxes) or items is None:
            _refuse(f"`{_spell(s.value)}` prints a tuple whose length this path "
                    f"does not know, and it holds a float")
        nothing = F.StringLiteral("")
        out = [write([F.StringLiteral("(")], nothing)]
        for i, types in enumerate(items):
            def one(i=i, types=types):
                got = _at(s, F.SubscriptExpr, obj=read(), index=_at(
                    s, F.IntLiteral, value=i))
                return got if rep(types) == RAW \
                    else self.helper(NW.WORD, s, got)
            out.append(self._one(s, one, types, write, nothing))
            if i + 1 < len(items) or len(items) == 1:
                out.append(write([F.StringLiteral(
                    "," if len(items) == 1 else ", ")], nothing))
        out.append(write([F.StringLiteral(")")], last))
        return out

    # ── expressions ──

    def expr(self, node, scope):
        """`(node rewritten, the types whose kind of word it now is)`."""
        if not _is_node(node):
            return self._any(node, scope), _EMPTY
        types = scalars(self.unit.of(node))
        from formal.arm64_codegen import CodegenError  # lazy — cycle
        top, row = self.top, self.into_name
        try:
            new, types = self._expr(node, types, scope)
        except CodegenError as why:
            self.top, self.into_name = top, row
            self.rows = None
            return self.num("stop" if rep(types) == RAW else "halt", node,
                            F.StringLiteral(self._reason(why))), types
        if rep(types) != RAW and self._kind_is_lost(node, new, scope):
            new = self.helper(NW.WORD, node, new)
        return new, types

    @staticmethod
    def _reason(why):
        text = " ".join(str(why).split())
        return "formal: " + text.replace("\\", "").replace('"', "'") + "\\n"

    def object(self, node, scope):
        """`node` where a member or an element of it is read."""
        new, types = self.expr(node, scope)
        if rep(types) != RAW:
            if types == _FL:
                return new
            _refuse(f"`{_spell(node)}` is {_words(types)}, depending on the "
                    f"path, and a part of it is read. One 64-bit word holds "
                    f"both here, and nothing states which class the part is of")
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
        u = self.unit
        if isinstance(node, F.BinaryOp):
            if node.op in ("and", "or"):
                return self._either(node, types, scope)
            return self._binary(node, types, scope)
        if isinstance(node, F.LambdaExpr):
            return node, types                           # `define` has it
        if isinstance(node, F.UnaryOp):
            return self._unary(node, types, scope)
        if isinstance(node, F.TernaryExpr):
            node.condition = self.truth(node.condition, scope)
            node.then_val = self.into(node.then_val, scope, types)
            node.else_val = self.into(node.else_val, scope, types)
            return node, types
        if isinstance(node, F.WalrusExpr):
            slot = u.slot(u._key(node.name, scope))
            node.value = self.into(node.value, scope, slot)
            return node, slot if rep(slot) != RAW else types
        if isinstance(node, F.Comprehension):
            return self._comprehension(node, types)
        if isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr)):
            return self._display(node, scope), types
        if isinstance(node, F.DictExpr):
            return self._dict(node, scope), types
        if isinstance(node, F.CallExpr):
            return self._call(node, types, scope)
        if isinstance(node, F.CompareChain):
            return self._chain(node, scope), _I
        if isinstance(node, F.SubscriptExpr):
            self._subscript(node, scope)
            return node, types
        if isinstance(node, F.SliceExpr):
            if node.obj is not None:
                node.obj = self.object(node.obj, scope)
            self._bounds(node, scope)
            return node, types
        if isinstance(node, F.MemberExpr):
            held = u.of(node.obj)
            node.obj = self.object(node.obj, scope)
            ext = [a[1] for a in held if isinstance(a, tuple) and a[0] == "ext"]
            if ext and node.member in u.either_fields:
                return self._handed(node, _abi_of(u.foreign[ext[0]]).fields.get(
                    node.member, _T)), types
            return node, types
        if type(node).__name__ in ("YieldExpr", "YieldStmt", "YieldFromExpr"):
            for name in M._node_field_names(node):
                held = getattr(node, name)
                if _is_node(held) and rep(u.of(held)) != RAW:
                    _refuse(f"`{_spell(node)}` yields a float, and what iterates "
                            f"the generator would read it as an integer")
        for name in M._node_field_names(node):
            setattr(node, name, self._any(getattr(node, name), scope))
        return node, types

    def _bounds(self, node, scope):
        for name in ("start", "stop", "step"):
            part = getattr(node, name, None)
            if part is not None:
                setattr(node, name, self.integer(
                    part, scope, "a bound of a slice"))

    def _unary(self, node, types, scope):
        if node.op == "not":
            node.operand = self.truth(node.operand, scope)
            return node, _I
        if node.op == "~":
            node.operand = self.integer(node.operand, scope, "the operand of `~`")
            return node, _I
        node.operand, held = self.expr(node.operand, scope)
        if rep(held) == RAW:
            return node, types
        if node.op == "+":
            return node.operand, held
        if node.op == "-" and rep(held) == TAGGED:
            return self.num("neg", node, node.operand), held - _N
        if node.op not in ("-", "+"):
            _refuse(f"`{_spell(node)}` reads a float where this path has no "
                    f"lowering for one")
        return node, held

    def _comprehension(self, node, types):
        u, inner = self.unit, self.unit.scopes[id(node)]
        box = u._boxes_of(types)[0]
        for g in node.generators:
            held = u.of(g.iterable)
            g.iterable = self.object(g.iterable, inner)
            for name in u._target_names(g.target):
                key = u._key(name, inner)
                if rep(u.slot(key)) == TAGGED and any(
                        b.native for b in u._boxes_of(held)):
                    _refuse(f"`{name}` is a float and an int in `{_spell(node)}`")
            g.conditions = [self.truth(c, inner) for c in g.conditions or []]
        if node.kind == "dict":
            if rep(box.key) != RAW:
                self._float_key(node.element, node)
            node.element = self.into(node.element, inner, box.key)
            node.value = self.into(node.value, inner, box.elem)
            return node, types
        if node.kind == "set" and rep(box.elem) != RAW:
            self._float_key(node.element, node)
        node.element = self.into(node.element, inner, box.elem)
        return node, types

    def _display(self, node, scope):
        u, whole = self.unit, self.into_name
        self.into_name = None
        box = u.boxes[(id(node), "")]
        items = box.items if box.items is not None \
            else [box.elem] * len(node.elements)
        new = []
        for e, item in zip(node.elements, items):
            if isinstance(e, F.UnaryOp) and e.op == "*":
                if any(rep(b.elem) != rep(box.elem)
                       for b in u._boxes_of(u.of(e.operand))):
                    _refuse(f"`{_spell(e)}` in `{_spell(node)}` would mix words "
                            f"of floats and of integers")
                e.operand = self.object(e.operand, scope)
                new.append(e)
            else:
                new.append(self.into(e, scope, item))
        node.elements, self.into_name = new, whole
        if isinstance(node, F.SetExpr) and rep(box.elem) != RAW:
            return self._built(node, "set", [[n] for n in new])
        return node

    def _dict(self, node, scope):
        box, whole = self.unit.boxes[(id(node), "dict")], self.into_name
        self.into_name = None
        pairs = []
        for k, v in node.pairs:
            if k is None:
                if rep(box.key) != RAW or rep(box.elem) != RAW:
                    _refuse(f"`{_spell(node)}` spreads a dictionary beside a "
                            f"float")
                pairs.append((k, self.expr(v, scope)[0]))
            else:
                pairs.append((self.into(k, scope, box.key),
                              self.into(v, scope, box.elem)))
        node.pairs, self.into_name = pairs, whole
        if rep(box.key) != RAW:
            if STR in box.key:
                self._float_key(node, node)
            return self._built(node, "dict", [[k, v] for k, v in pairs])
        return node

    def _built(self, node, kind, rows):
        """A set or dictionary with a float key, made one key at a time: an
        equal key is the one already there."""
        words = [_literal_word(row[0]) for row in rows]
        if len(rows) < 2 or None not in words and len(set(words)) == len(rows):
            for row in rows:
                row[0] = self.num("word", node, row[0])
            if kind == "set":
                node.elements = [r[0] for r in rows]
            else:
                node.pairs = [tuple(r) for r in rows]
            return node
        if self.into_name is not None:
            self.rows = (node, kind, rows)
            return node
        self.count += 1
        name = f"_fire_made_{self.count}"
        double = kind == "dict" and rep(self.unit.boxes[
            (id(node), "dict")].elem) != RAW
        ann = "Float64" if double else "Int"
        head = ", ".join([f"k{i}: Int" + (f", v{i}: {ann}" if kind == "dict"
                                          else "") for i in range(len(rows))])
        text = [f"def {name}({head}) -> " + (
            "Set[Int]:" if kind == "set" else f"Dict[Int, {ann}]:"),
                "    held = {k0" + (": v0}" if kind == "dict" else "}")]
        for i in range(1, len(rows)):
            key = f"{_NUM}key_{kind}(held, k{i})"
            text.append(f"    held[{key}] = v{i}" if kind == "dict"
                        else f"    held.add({key})")
        text.append("    return held")
        self.used |= {f"{_NUM}key_{kind}", _NUM + "word"}
        self.made += F.Parser(F.py_tokenize(
            "\n".join(text) + "\n")).parse_module()
        args = []
        for row in rows:
            args += [self.num("word", node, row[0]), *row[1:]]
        made = _at(node, F.CallExpr, func=_at(node, F.IdentExpr, name=name),
                   args=args, kwargs=[])
        return self.set_of(made) if kind == "set" else made

    def _row_by_row(self, s, value, node, kind, rows):
        """`_built` where the display is the whole value of a name."""
        if value is not node:
            self._float_key(node, node)
        name = s.target.name
        for row in rows:
            row[0] = self.num("word", node, row[0])
        if kind == "set":
            node.elements = [rows[0][0]]
        else:
            node.pairs = [tuple(rows[0])]
        out = [s]
        for row in rows[1:]:
            held = _at(s, F.IdentExpr, name=name)
            key = self.num(f"key_{kind}", node, copy.deepcopy(held), row[0])
            out.append(_at(s, F.AssignStmt, target=_at(
                s, F.SubscriptExpr, obj=held, index=key), value=row[1])
                if kind == "dict" else _at(s, F.ExprStmt, value=_at(
                    s, F.CallExpr, func=_at(s, F.MemberExpr, obj=held,
                                            member="add"),
                    args=[key], kwargs=[])))
        return out

    def _float_key(self, key, node):
        _refuse(f"`{_spell(key)}` is a float used as a key in `{_spell(node)}`, "
                f"and this path compares keys as words: 2 and 2.0 are one key in "
                f"Python and their words differ")

    # ── a container's element ──

    def _subscript(self, node, scope):
        """`node.obj[node.index]`, read or stored, with the index it takes."""
        u = self.unit
        held = u.of(node.obj)
        if isinstance(node.index, F.SliceExpr):
            node.obj = self.object(node.obj, scope)
            self._bounds(node.index, scope)
            return
        keyed = [a for a in held if isinstance(a, tuple) and a[0] == "box"
                 and (u.boxes[a[1]].key or a[1][1] == "dict")]
        if not keyed:
            if any(isinstance(a, tuple) and a[0] in ("obj", "cls")
                   for a in held):
                fids = [f for f in u.methods.get("__getitem__", ())]
                new, types = self.expr(node.index, scope)
                if fids and rep(types) != RAW:
                    _refuse(f"`{_spell(node)}` hands a float to `__getitem__`")
                node.index = new
            else:
                node.index = self.integer(node.index, scope,
                                          "the index of a sequence")
            node.obj = self.object(node.obj, scope)
            return
        node.obj, node.index = self._keyed(node.obj, node.index, held, node,
                                           scope)

    def _keyed(self, obj, index, held, node, scope):
        """`(obj, key)`: the key as the word the dictionary holds it in."""
        u = self.unit
        kept = frozenset().union(*[b.key for b in u._boxes_of(held)])
        new, types = self.expr(index, scope)
        obj = self.object(obj, scope)
        if rep(kept) == RAW and rep(types) == RAW:
            return obj, new
        from formal.optional_cells import rereadable
        if STR in kept | types or not rereadable(obj):
            self._float_key(index, node)
        raw = "raw_" if rep(kept) == RAW else ""
        return obj, self.num(f"{raw}key_dict", index, copy.deepcopy(obj),
                             self.to(new, types, TAGGED))

    def _contains(self, node, scope):
        """`x in container`."""
        u = self.unit
        held = u.of(node.right)
        left, types = self.expr(node.left, scope)
        boxes = u._boxes_of(held)
        kept = frozenset().union(*[b.key or b.elem for b in boxes])
        node.right = self.object(node.right, scope)
        if rep(types) == RAW and rep(kept) == RAW:
            node.left = left
            return node
        kinds = {self._kind(a) for a in held}
        if kinds == {"tuple"}:
            return self._in_tuple(node, left, types, boxes, scope)
        if len(kinds) != 1 or None in kinds or _boxed(types | kept) \
                or rep(kept) == RAW and STR in kept:
            _refuse(f"`{_spell(node)}` looks for a float, and this path compares "
                    f"the words of this container: 2 and 2.0 are equal and "
                    f"theirs differ")
        for b in boxes:
            self._own_words(node.right, [b])
        raw = "raw_" if rep(kept) == RAW else ""
        found = self.num(f"{raw}in_{kinds.pop()}", node, node.right,
                         self.to(left, types, TAGGED))
        return found if node.op == "in" else _at(node, F.UnaryOp, op="not",
                                                 operand=found)

    def _in_tuple(self, node, left, types, boxes, scope):
        """`x in (a, b)` as `x == a or x == b`."""
        from formal.optional_cells import rereadable
        t = node.right
        items = boxes[0].items
        if any(b.items != items for b in boxes) or items is None \
                or not isinstance(t, F.TupleExpr) and not rereadable(t):
            _refuse(f"`{_spell(node)}` looks for a float in a tuple whose "
                    f"length is not known here")
        first, again = (left, lambda: copy.deepcopy(left)) \
            if isinstance(left, _PLAIN) else self.hold(left, types, scope)
        found = None
        for i, held in enumerate(items):
            item = t.elements[i] if isinstance(t, F.TupleExpr) else _at(
                t, F.SubscriptExpr, obj=copy.deepcopy(t),
                index=_at(t, F.IntLiteral, value=i))
            if rep(held) != RAW and not isinstance(t, F.TupleExpr):
                item = self.helper(NW.WORD, t, item)
            if i == 0 and isinstance(first, F.WalrusExpr) \
                    and rep(types) != RAW:
                first = self.helper(NW.WORD, node, first)
            same = self._compare(_at(node, F.BinaryOp, op="==", left=first,
                                     right=item), first, types, item, held)
            first = again()
            found = same if found is None else _at(
                node, F.BinaryOp, op="or", left=found, right=same)
        return found if node.op == "in" else _at(node, F.UnaryOp, op="not",
                                                 operand=found)

    def _kind(self, atom):
        """list, dict or set, for a container this unit makes; else None."""
        if not (isinstance(atom, tuple) and atom[0] == "box"):
            return None
        key = atom[1]
        return self.unit.shapes.get(key)

    # ── operators ──

    def _either(self, node, types, scope):
        """`a and b`, `a or b` as a value: one of the two."""
        if rep(types) == RAW:
            node.left = self.expr(node.left, scope)[0]
            node.right = self.expr(node.right, scope)[0]
            return node, types
        left, held = self.expr(node.left, scope)
        want = rep(types)
        if isinstance(node.left, _PLAIN):
            first, again = left, lambda: copy.deepcopy(left)
        else:
            first, again = self.hold(left, held, scope)
        if rep(held) == RAW:
            test = first
        elif rep(held) == DOUBLE:
            if isinstance(first, F.WalrusExpr):
                first = self.helper(NW.WORD, node, first)
            test = _at(node, F.BinaryOp, op="!=", left=first,
                       right=_at(node, F.FloatLiteral, value=0.0))
        else:
            test = self.num("truth", node, first)
        one = self.to(again(), held, want)
        two = self.into(node.right, scope, types)
        if node.op == "and":
            one, two = two, one
        return _at(node, F.TernaryExpr, condition=test, then_val=one,
                   else_val=two), types

    def _chain(self, node, scope):
        """`a < f() < b`: the middle is read by two links and made once."""
        u = self.unit
        if not any(rep(u.of(o)) != RAW for o in node.operands):
            node.operands = [self.expr(o, scope)[0] for o in node.operands]
            return node
        chained, left = None, node.operands[0]
        for i, op in enumerate(node.ops):
            right = again = node.operands[i + 1]
            if i + 1 < len(node.ops):
                if isinstance(right, _PLAIN):
                    again = copy.deepcopy(right)
                    u.types[id(again)] = u.of(right)
                else:
                    types = u.of(right)
                    if isinstance(scope.node, (F.LambdaExpr, F.Comprehension)):
                        _refuse(f"`{_spell(node)}` compares a computed float "
                                f"twice, and has no statement here to bind it "
                                f"in; write the two comparisons out in a "
                                f"function")
                    name = self.spare(node)
                    u.vars[self._own(name, scope)] = types
                    self.first.append((
                        scope.node.body if scope.node is not None else u.stmts,
                        _at(node, F.AssignStmt, target=_at(
                            node, F.IdentExpr, name=name),
                            value=_at(node, F.IntLiteral, value=0)
                            if rep(types) == RAW else
                            _at(node, F.FloatLiteral, value=0.0))))
                    again = _at(right, F.IdentExpr, name=name)
                    u.types[id(again)] = types
                    right = _at(right, F.WalrusExpr, name=name, value=right)
                    u.types[id(right)] = types
            link = _at(node, F.BinaryOp, op=op, left=left, right=right)
            u.types[id(link)] = _I
            u.keep = getattr(u, "keep", []) + [link, again]
            new = self._binary(link, _I, scope)[0]
            chained = new if chained is None else _at(
                node, F.BinaryOp, op="and", left=chained, right=new)
            left = again
        return chained

    def _binary(self, node, types, scope):
        u, op = self.unit, node.op
        of_left, of_right = scalars(u.of(node.left)), scalars(u.of(node.right))
        for (fid, bound) in list(u.sites.get((id(node), op), {}).items()):
            return self._operator(node, types, scope)
        if op in ("in", "not in"):
            return self._contains(node, scope), _I
        if op == "/" and not (u.python or FLOAT in of_left | of_right):
            node.left = self.expr(node.left, scope)[0]
            node.right = self.expr(node.right, scope)[0]
            return node, types
        if op == "/":
            self._can_divide(node, of_left - _N, of_right - _N)
            folded = self._quotient(node)
            if folded is not None:
                return folded, _FL
        if op in ("|", "&", "-", "^") and any(
                FLOAT in b.elem for b in u._boxes_of(of_left | of_right)):
            return self._sets(node, scope), types
        left, l_types = self.expr(node.left, scope)
        right, r_types = self.expr(node.right, scope)
        kinds = {rep(l_types), rep(r_types)}
        if op not in _COMPARE and op not in ("+", "*") and any(
                FLOAT in b.elem | b.key
                for b in u._boxes_of(l_types | r_types)):
            _refuse(f"`{_spell(node)}` compares the elements of a container of "
                    f"floats, which this path compares as words: 2 and 2.0 are "
                    f"equal and theirs differ")
        if op in _COMPARE:
            return self._compare(node, left, l_types, right, r_types), _I
        node.left, node.right = left, right
        if kinds == {RAW}:
            if op != "/":
                return node, types
            return self.helper(NW.DIV, node, *[
                _at(a, F.BinaryOp, op="+", left=a, right=_at(
                    a, F.IntLiteral, value=0)) if NONE in t else a
                for a, t in ((left, l_types), (right, r_types))]), _FL
        for side, held in ((node.left, l_types), (node.right, r_types)):
            if any(isinstance(a, tuple) or a == STR for a in held):
                _refuse(f"`{_spell(node)}`: `{_spell(side)}` is {_words(held)}, "
                        f"beside a float")
        if op in _BITS or op == "@":
            for side, held in (("left", l_types), ("right", r_types)):
                held = held if rep(held) == RAW else _I | _FL
                setattr(node, side, self.to(getattr(node, side), held, RAW))
            return node, _I
        name = {"+": "add", "-": "sub", "*": "mul", "/": "div", "//":
                "floordiv", "%": "mod", "**": "pow"}[op]
        if DOUBLE not in kinds:
            made = self.num(name, node, self.to(left, l_types, TAGGED),
                            self.to(right, r_types, TAGGED))
            return made, _FL if op == "/" else _I | _FL
        node.left = self.to(left, l_types - _N or l_types, DOUBLE)
        node.right = self.to(right, r_types - _N or r_types, DOUBLE)
        if op in _ARITH:
            return node, _FL
        return self.num("float_" + name, node, node.left, node.right), _FL

    def _sets(self, node, scope):
        """`a | b` for sets that hold a float: an equal element is one element,
        and the one that stays is the left one's."""
        from formal.optional_cells import rereadable
        u, whole = self.unit, node is self.top
        for side in ("left", "right"):
            held = getattr(node, side)
            if {self._kind(a) for a in u.of(held)} != {"set"} \
                    or node.op not in ("|", "&", "-") \
                    or not whole and not rereadable(held):
                _refuse(f"`{_spell(node)}` compares the elements of a container "
                        f"of floats, which this path compares as words: 2 and "
                        f"2.0 are equal and theirs differ. Give each set a name "
                        f"and the result one")
            if rereadable(held):
                setattr(node, side, self.object(held, scope))
                continue
            name, types = self.spare(node), u.of(held)
            u.vars[self._own(name, scope)] = types
            made = self.stmt(_at(node, F.AssignStmt, target=_at(
                node, F.IdentExpr, name=name), value=held), scope)
            self.before += made if isinstance(made, list) else [made]
            setattr(node, side, _at(node, F.IdentExpr, name=name))
        name = self.spare(node)
        each = _at(node, F.IdentExpr, name=name)
        left, right = node.left, node.right
        if node.op == "|":
            node.right = _at(node, F.Comprehension, kind="set", element=self.num(
                "key_set", node, copy.deepcopy(left), each), value=None,
                generators=[_at(node, F.Generator, target=name, iterable=right,
                                conditions=[])])
            return node
        test = self.num("in_set", node, right, copy.deepcopy(each))
        if node.op == "-":
            test = _at(node, F.UnaryOp, op="not", operand=test)
        return _at(node, F.Comprehension, kind="set", element=each, value=None,
                   generators=[_at(node, F.Generator, target=name,
                                   iterable=left, conditions=[test])])

    def set_of(self, node):
        """`{e for e in node}`: what the emitters read a set in."""
        name = self.spare(node)
        return _at(node, F.Comprehension, kind="set", element=_at(
            node, F.IdentExpr, name=name), value=None, generators=[
                _at(node, F.Generator, target=name, iterable=node,
                    conditions=[])])

    def _operator(self, node, types, scope):
        """An operator that is a method of this unit's own class."""
        u, op = self.unit, node.op
        site = u.sites[(id(node), op)]
        base = _DUNDER[op]
        of_left = u.of(node.left)
        mine = any(isinstance(a, tuple) and a[0] == "obj" for a in of_left)
        name = f"__{base}__" if mine else f"__r{base}__"
        fids = [f for f in site if u.defs[f].name == name]
        me, other = (node.left, node.right) if mine else (node.right, node.left)
        if not fids:
            _refuse(f"`{_spell(node)}`: no class here has `{name}`")
        fn = u.defs[fids[0]]
        arg = self.into(other, scope, u.slot((fids[0], u._params(fn)[1][0]))) \
            if len(fn.params) > 1 else self.expr(other, scope)[0]
        me = self.object(me, scope)
        if op != "/" and rep(types) == RAW and rep(u.of(other)) == RAW:
            node.left, node.right = (me, arg) if mine else (arg, me)
            return node, types
        if op in _COMPARE or not mine and not isinstance(other, _PLAIN):
            _refuse(f"`{_spell(node)}` is a call to `{name}` with a float in it, "
                    f"and this path does not make this operator a method call. "
                    f"Call the method by name")
        return _at(node, F.CallExpr, func=_at(
            node, F.MemberExpr, obj=me, member=name), args=[arg], kwargs=[]), \
            u.slot((fids[0], "return"))

    def _compare(self, node, left, l_types, right, r_types):
        u, op = self.unit, node.op
        kinds = (rep(l_types), rep(r_types))
        for side in (l_types, r_types):
            if any(FLOAT in b.elem | b.key for b in u._boxes_of(side)) \
                    and not op.startswith("is") and not (l_types == _N
                                                         or r_types == _N):
                _refuse(f"`{_spell(node)}` compares the elements of a container "
                        f"of floats, which this path compares as words: 2 and "
                        f"2.0 are equal and theirs differ")
        node.left, node.right = left, right
        if op.startswith("is") and (_N == l_types or _N == r_types):
            other_types = r_types if l_types == _N else l_types
            ask = op == "is"
            if NONE not in other_types:
                # One side is the literal `None` and the other can never be
                # it: `x is None` is False for every value of an `int` dtype.
                return _at(node, F.BoolLiteral, value=not ask)
            if kinds == (RAW, RAW):
                return node
            other = left if r_types == _N else right
            found = self.num("is_none", node, other)
            return found if ask else _at(node, F.UnaryOp, op="not",
                                         operand=found)
        if kinds == (RAW, RAW):
            return node
        if op.startswith("is"):
            _refuse(f"`{_spell(node)}` asks which object a number is; "
                    f"compare it with `==`")
        plain = [t if rep(t) == TAGGED else t - _N
                 for t in (l_types, r_types)]
        if TAGGED not in kinds and plain[0] == l_types and plain[1] == r_types \
                and not any(isinstance(a, tuple) or a == STR
                            for a in l_types | r_types):
            if kinds == (DOUBLE, DOUBLE):
                return node
            if order(node, kinds == (RAW, DOUBLE)):
                self.used.add(NW.ORDER)
            return node
        left = self.to(left, l_types, TAGGED)
        right = self.to(right, r_types, TAGGED)
        if op in ("==", "!="):
            found = self.num("eq", node, left, right)
            return found if op == "==" else _at(node, F.UnaryOp, op="not",
                                                operand=found)
        node.left = self.num("cmp", node, left, right)
        node.right = _at(node, F.FloatLiteral, value=0.0)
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
        return lit if math.copysign(1.0, q) > 0 else _at(
            node, F.UnaryOp, op="-", operand=lit)

    def _can_divide(self, node, left, right):
        """Refuse a `/` with an operand that is not a number on any path."""
        for side, types in ((node.left, left), (node.right, right)):
            if any(isinstance(a, tuple) or a == STR for a in types):
                _refuse(f"`{_spell(node)}`: `{_spell(side)}` is {_words(types)}, "
                        f"and `/` divides integers one way and doubles another. "
                        f"Divide what `int(...)` or `float(...)` answers")

    # ── calls ──

    def _call(self, node, types, scope):
        u, f = self.unit, node.func
        name = f.name if isinstance(f, F.IdentExpr) else None
        if is_helper(name):
            node.args = [self.expr(a, scope)[0] for a in node.args]
            return node, types
        if name is not None and u._home(name, scope) is None \
                and name not in u.imported and name not in u.foreign:
            return self._builtin(node, name, types, scope)
        site = u.sites.get(id(node))
        if site:
            return self._own_call(node, site, types, scope)
        fn = u.callee(node, scope)
        if isinstance(f, F.MemberExpr):
            boxes = u._boxes_of(u.of(f.obj))
            if boxes and all(isinstance(a, tuple) and a[0] == "box"
                             for a in u.of(f.obj)):
                return self._method(node, f, boxes, types, scope)
            f.obj = self.object(f.obj, scope)
        elif name is None:
            node.func = self.object(f, scope)
        return self._foreign(node, fn, types, scope)

    def _own_call(self, node, site, types, scope):
        """A call of this unit's functions: each argument as its parameter."""
        u, f = self.unit, node.func
        fid, bound = next(iter(site.items()))
        fn = u.defs[fid]
        raw = [p[0] for p in fn.params or []]
        if bound and raw and not any("staticmethod" in str(d) for d in
                                     getattr(fn, "decorators", ())):
            raw = raw[1:]
        rest = next((i for i, p in enumerate(raw) if p.startswith("*")),
                    len(raw))

        def slot(i, key):
            if key is None and i >= rest:
                if rest < len(raw) and raw[rest] != "*" \
                        and not raw[rest].startswith("**"):
                    return u.boxes[(id(fn), raw[rest])].elem
                return _T
            return u.slot((fid, raw[i] if key is None else key))

        args = []
        for i, a in enumerate(node.args):
            if isinstance(a, F.UnaryOp) and a.op in ("*", "**"):
                if u.holds_floats(u.of(a.operand)):
                    _refuse(f"`{_spell(node)}` spreads a container that holds a "
                            f"float over parameters")
                a.operand = self.object(a.operand, scope)
                args.append(a)
                continue
            args.append(self.into(a, scope, slot(i, None)))
        node.args = args
        node.kwargs = [(k, self.into(v, scope, slot(0, k)) if k is not None
                        and not str(k).startswith("*")
                        else self.object(v, scope)) for k, v in node.kwargs]
        if isinstance(f, F.MemberExpr):
            f.obj = self.object(f.obj, scope)
        elif not isinstance(f, F.IdentExpr):
            node.func = self.object(f, scope)
        return node, types

    def _foreign(self, node, fn, types, scope):
        """A call of another unit, which reads each argument as the word its
        own source states."""
        u, f = self.unit, node.func
        made = getattr(f, "name", None) or getattr(f, "member", None)
        if made in u.foreign and any(isinstance(a, tuple) and a[0] == "ext"
                                     for a in types):
            return self._foreign_object(node, made, types, scope)
        abi = _abi_of(fn)
        params = [p for p in getattr(fn, "params", None) or []]
        if abi.is_method(fn):
            params = params[1:]
        names = [p[0].lstrip("*") for p in params]
        stated = {p[0].lstrip("*"): p[1] if len(p) > 1 else None
                  for p in params}

        def one(arg, name):
            new, held = self.expr(arg, scope)
            inside = u.holds_floats(held)
            if inside and MV.is_accessor(getattr(fn, "name", None)) \
                    and self._same_words(held, abi.result(fn)[0]):
                return new
            if MV.is_accessor(getattr(fn, "name", None)) and not inside \
                    and not (fn.name.startswith(MV.PUT) and name == "k"):
                kept = rep(abi.result(fn)[0])      # the variable's own word
                if kept != RAW:
                    return self.to(new, held, kept)
            if rep(held) == RAW and not inside:
                return new
            if stated.get(name) == "Float64":
                return self.to(new, held, DOUBLE)
            if fn is None or name not in stated:
                _refuse(f"`{_spell(node)}`: `{_spell(arg)}` is "
                        f"{_words(held) if not inside else 'a container of floats'}"
                        f", and `{_spell(f)}` is not declared here to take one, "
                        f"so it would read the word as an integer")
            if (fn.name, name) in abi.shown:
                _refuse(f"`{_spell(node)}`: `{_spell(arg)}` may be a float, and "
                        f"`{_spell(f)}`, which was compiled to take integers, "
                        f"prints it or asks its type")
            if inside:
                return self._whole_list(node, arg, new, held, fn, name)
            return self.num("whole", arg, new)

        args = [one(a, names[i] if i < len(names) else None)
                for i, a in enumerate(node.args)]
        node.args = args
        node.kwargs = [(k, one(v, k)) for k, v in node.kwargs]
        if id(node) in u.either:
            return self._handed(node, abi.result(fn)[0]), types
        if rep(types) == TAGGED and abi.known(fn) and not abi.strict:
            return self.num("of_float_or_none", node, self.num(
                "word", node, node)), types
        return node, types

    def _same_words(self, held, there) -> bool:
        """Whether a container made here has the words another unit reads out
        of its own: `there` is what `_Abi` describes."""
        mine = self.unit._boxes_of(held)
        boxes = [a for a in there if isinstance(a, tuple) and a[0] == "box"]
        if len(mine) != len(held) or len(boxes) != len(there) or not boxes:
            return False
        return all(
            rep(b.elem) == rep(elem) and rep(b.key) == rep(k) and all(
                not self.unit.holds_floats(x) or self._same_words(
                    frozenset(a for a in x if isinstance(a, tuple)),
                    frozenset(a for a in y if isinstance(a, tuple)))
                for x, y in ((b.elem, elem), (b.key, k)))
            for b in mine for _box, _shape, elem, k, _items in boxes)

    @staticmethod
    def _unseen(node, fields, abi):
        for name in fields:
            if ("attr", name) in abi.shown:
                _refuse(f"`{_spell(node)}` may be a float, and `.{name}` is "
                        f"printed or asked its type by a library that was "
                        f"compiled to take integers")

    def _handed(self, node, held):
        """A word of another unit made of an integer that was a float here."""
        kind = rep(frozenset(a for a in held if isinstance(a, str)))
        if kind == DOUBLE:
            return node
        return self.num("of_either" if kind == RAW else "either", node, node)

    def _foreign_object(self, node, made, types, scope):
        """A construction of another unit's class, whose stores are made here."""
        u = self.unit
        st = u.foreign[made]
        abi = _abi_of(st)
        fields = abi.fields if u._maker(st) is None else {}
        plan = {id(v): (p, f) for p, f, v in u.given(
            made, node.args, node.kwargs)}

        def one(arg):
            param, into = plan.get(id(arg), (None, ()))
            new, held = self.expr(arg, scope)
            if rep(held) != RAW and param not in fields:
                self._unseen(arg, into, abi)
            if u.holds_floats(held):
                _refuse(f"`{_spell(node)}`: `{_spell(arg)}` is a container of "
                        f"floats, and `{made}` was compiled to take integers")
            if param in fields:
                return self.to(new, held, rep(fields[param]))
            return new if rep(held) == RAW else self.num("whole", arg, new)

        node.args = [one(a) for a in node.args]
        node.kwargs = [(k, one(v)) for k, v in node.kwargs]
        return node, types

    def _whole_list(self, node, arg, new, held, fn, name):
        """`[n / 2, 3]` handed to code that sums integers."""
        u = self.unit
        reads = all(isinstance(a, tuple) and a[0] == "box"
                    and u.shapes.get(a[1]) == "list"
                    and not _boxed(u.boxes[a[1]].elem) for a in held)
        if not reads or not _only_reads(fn, name):
            _refuse(f"`{_spell(node)}`: `{_spell(arg)}` is a container of "
                    f"floats, and `{fn.name}` was compiled to take integers")
        elem = frozenset().union(*[b.elem for b in u._boxes_of(held)])
        name = self.spare(node)
        return _at(node, F.Comprehension, kind="list", element=self.num(
            "whole", node, self.read(name, elem, node)), value=None,
            generators=[_at(node, F.Generator, target=name, iterable=new,
                            conditions=[])])

    def _method(self, node, f, boxes, types, scope):
        """A method of a container this unit makes."""
        u, name = self.unit, f.member
        elem = frozenset().union(*[b.elem for b in boxes])
        k = frozenset().union(*[b.key for b in boxes])
        held = u.of(f.obj)
        if FLOAT in elem | k:
            if name not in _BOX_METHODS:
                _refuse(f"`{_spell(f)}` compares or prints the elements of a "
                        f"container of floats, which this path holds as words")
            self._own_words(f.obj, boxes)
        if k and name in ("get", "pop", "setdefault") and node.args and (
                rep(k) != RAW or rep(u.of(node.args[0])) != RAW):
            if rep(k) == RAW:
                f.obj, node.args[0] = self._keyed(f.obj, node.args[0], held,
                                                  node, scope)
                node.args[1:] = [self.into(a, scope, elem)
                                 for a in node.args[1:]]
                return node, types
            self._float_key(node.args[0], node)
        f.obj = self.object(f.obj, scope)
        if rep(elem) == RAW:
            node.args = [self.object(a, scope) if name != "add"
                         else self.expr(a, scope)[0] for a in node.args]
        elif name == "add":
            from formal.optional_cells import rereadable
            if not rereadable(f.obj) or STR in elem:
                self._float_key(node.args[0], node)
            node.args = [self.num("key_set", node, copy.deepcopy(f.obj),
                                  self.into(node.args[0], scope, _I | _FL))]
        else:
            last = len(node.args) - 1
            node.args = [self.into(a, scope, elem) if i == last and name in (
                "append", "insert", "setdefault", "get") and (
                    i or name == "append") else self.object(a, scope)
                for i, a in enumerate(node.args)]
        node.kwargs = [(key, self.object(v, scope)) for key, v in node.kwargs]
        return node, types

    def _builtin(self, node, name, types, scope):
        u, args = self.unit, node.args
        held = [scalars(u.of(a)) for a in args]
        kinds = [rep(t) for t in held]
        if name in ("int", "Int", "float", "Float64", "bool", "Bool") \
                and len(args) == 1:
            new = self.expr(args[0], scope)[0]
            if name in ("bool", "Bool") and kinds[0] != RAW:
                return self.num("truth", node, new), _I
            if kinds[0] == TAGGED:
                return self.num("to_int" if name in ("int", "Int") else
                                "to_float", node, new), types
            node.args = [new]
            return node, types
        if name in ("min", "max") and len(args) > 1 and rep(types) != RAW:
            if node.kwargs or any(t & _S or any(
                    isinstance(a, tuple) for a in t) for t in held):
                _refuse(f"`{_spell(node)}` compares a float with something "
                        f"else, by more than its value")
            best = self.into(args[0], scope, _I | _FL)
            for a in args[1:]:
                best = self.num(name, node, best,
                                self.into(a, scope, _I | _FL))
            return best, types
        if name in ("range", "chr", "hex", "bin", "oct"):
            node.args = [self.integer(a, scope, f"handed to `{name}`") for a in args]
            return node, types
        if name == "abs" and kinds == [TAGGED]:
            _refuse(f"`{_spell(node)}`: `{_spell(args[0])}` is "
                    f"{_words(held[0])}, depending on the path, and `abs` has "
                    f"no lowering here for that")
        new = []
        for a, t, k in zip(args, held, kinds):
            inside = any(FLOAT in b.elem | b.key for b in u._boxes_of(t))
            if inside and name not in _BOX_TAKERS:
                _refuse(f"`{_spell(node)}`: `{_spell(a)}` is a container of "
                        f"floats, and `{name}` would read its elements as "
                        f"integers")
            if inside and name in ("set", "frozenset"):
                self._float_key(a, node)
            if k == TAGGED or k == DOUBLE and name not in (
                    "print", "str", "repr", "abs", "round", "min", "max",
                    "isinstance", M.FORMAT_FIELD_CALL):
                _refuse(f"`{_spell(node)}`: `{_spell(a)}` is {_words(t)}, and "
                        f"`{name}` is not known here to take one")
            new.append(self.expr(a, scope)[0])
        node.args = new
        node.kwargs = [(key, self._any(v, scope)) for key, v in node.kwargs]
        return node, types


def _literal_word(node):
    """The number in a call `_tagged` made of a literal, or None."""
    if isinstance(node, F.CallExpr) and node.func.name == NW.WORD:
        value = M.fold_literal_expr(node.args[0])
        return value if type(value) is int else None
    return None


def _only_reads(fn, name) -> bool:
    """Whether `fn` does no more with its parameter `name` than walk, index,
    measure and search it."""
    allowed = set()
    for n in M.iter_nodes(fn.body):
        held = []
        if isinstance(n, F.ForStmt):
            held = [n.iterable]
        elif isinstance(n, F.Generator):
            held = [n.iterable]
        elif isinstance(n, F.CallExpr) and isinstance(n.func, F.IdentExpr) \
                and n.func.name in ("len", "sum", "min", "max", "enumerate"):
            held = n.args
        elif isinstance(n, F.SubscriptExpr):
            held = [n.obj]
        elif isinstance(n, F.BinaryOp) and n.op in ("in", "not in"):
            held = [n.right]
        elif isinstance(n, (F.IfStmt, F.WhileStmt, F.TernaryExpr)):
            held = [n.condition]
        elif isinstance(n, F.UnaryOp) and n.op == "not":
            held = [n.operand]
        allowed |= {id(h) for h in held if isinstance(h, F.IdentExpr)}
        if isinstance(n, (F.AssignStmt, F.AugAssignStmt)) and isinstance(
                n.target, F.SubscriptExpr):
            allowed.discard(id(n.target.obj))
            if getattr(n.target.obj, "name", None) == name:
                return False
    return all(id(n) in allowed for n in M.iter_nodes(fn.body)
               if isinstance(n, F.IdentExpr) and n.name == name)
