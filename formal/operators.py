"""An operation on a struct is a call of the struct's own method.

`b + c`, `if b:`, `k in b`, `b[k]`, `len(b)` and `print(b)` each name a method
of `b`'s type. A struct's value is one word on this path, the address of a frame
or the one field, and the emitters have a machine operation for every one of
these on a word; so an operation nobody rewrote ran and answered from an
address. This module finds the struct each operand holds and writes the call;
`formal/model/operators.py` decides which method it is.

It is asked twice, with one rewriter and two ways to know a name's type:

  * `lower`, over the source's own statements, before anything has been lifted
    or converted. It reads bindings, declarations and results. A method that
    changes its receiver has to be called from here, because the receiver of a
    one-field struct is handed back through its call sites;
  * `lower_held`, inside the holder analysis, which also knows what callers
    pass to a parameter that declares nothing. What is left on a struct after
    it has settled is refused (`refuse_left`).

What no method answers is refused, since CPython raises TypeError there. Truth
is the exception: a value with neither `__bool__` nor `__len__` is true.
"""

import copy

import fire_compiler as F

from formal import model as M

#: The callee of an operation that has no method, with the reason in `why`.
REFUSED = "_fire_no_operator"

WORD, NONE, BOTTOM = "word", "none", "bottom"

_LITERALS = (F.IntLiteral, F.FloatLiteral, F.BoolLiteral, F.StringLiteral)
_LISTS = (F.ListExpr, F.ListLiteral)
_TUPLES = (F.TupleExpr, F.TupleLiteral)
_WORD_CALLS = frozenset(("len", "ord", "hash", "id", "round", "input", "chr",
                         "bool", "Bool", "str", "String", "repr", "isinstance"))
_MEMBERS = frozenset(("Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"))
_ROOTS = frozenset(("object", "Generic", "Protocol", "ABC"))


_is_none = M.is_none_expression


class Obj:
    """A value of one of `structs`; `none` when it can also be None.

    `soft` when it came through a `global` or an unpacking: an operation no
    method can be found for is left to the word there, as it is where nothing
    says what a value is, because a program that is right that way is right."""

    __slots__ = ("structs", "none", "exact", "soft")

    def __init__(self, structs, none=False, exact=False, soft=False):
        self.structs, self.none, self.exact = tuple(structs), none, exact
        self.soft = soft


class Items:
    """A list whose elements are `item`."""

    __slots__ = ("item",)

    def __init__(self, item):
        self.item = item


class Tuple:
    """A tuple display whose elements are `items`, by position.

    What an unpacking reads: `(a, b), c = three()` asks the tuple `three()`
    answers for the type of each name, the way `a, b = x, y` reads the display
    beside the target. It is a value of `of` and of `Unit.returned` and nothing
    else: no operation is spelled on a tuple, so everywhere else it is the None
    it was before."""

    __slots__ = ("items",)

    def __init__(self, items):
        self.items = tuple(items)


class Mixed:
    """A value that is one of `structs` on some paths and a word on others.

    A name bound to a struct in one place and a number in another: `if v:`
    asks the struct's method on one path and the word's truth on the other,
    and no compile-time fact says which. `formal/paths.py` keeps a number per
    binding and an operation calls a function that reads it. Everywhere else
    a `Mixed` is the None it replaces: no operation is spelled on one.

    `lists` is true when a list or tuple is among the possibilities: its truth
    is its length, not its word, so the dispatch needs its own branch."""

    __slots__ = ("structs", "lists")

    def __init__(self, structs, lists=False):
        self.structs, self.lists = tuple(structs), lists


def _join(a, b):
    if a is BOTTOM:
        return b
    if b is BOTTOM:
        return a
    if a is None or b is None:
        return None
    if a is NONE or b is NONE:
        other = b if a is NONE else a
        if isinstance(other, Obj):
            return Obj(other.structs, True, other.exact, other.soft)
        if isinstance(other, Mixed):
            return other              # None's word is 0, on Mixed's word side
        return NONE if other is NONE else None
    if isinstance(a, Obj) and isinstance(b, Obj):
        return Obj({s.name: s for s in (*a.structs, *b.structs)}.values(),
                   a.none or b.none, a.exact and b.exact, a.soft or b.soft)
    if isinstance(a, Mixed) or isinstance(b, Mixed) \
            or isinstance(a, Obj) and b is WORD \
            or isinstance(b, Obj) and a is WORD \
            or isinstance(a, (Obj, Mixed)) and isinstance(b, (Items, Tuple)) \
            or isinstance(b, (Obj, Mixed)) and isinstance(a, (Items, Tuple)) \
            or isinstance(a, (Items, Tuple)) and b is WORD \
            or isinstance(b, (Items, Tuple)) and a is WORD:
        # A struct on one side and a word on the other, or two sides that
        # each mix the two, or a list/tuple mixed in: an operation has to
        # choose at run time, which the numbers `formal/paths.py` keeps beside
        # a name do. A list's truth is its length, not its word, so the list
        # side is carried and not collapsed into the word.
        structs = {s.name: s for side in (a, b)
                   if isinstance(side, (Obj, Mixed)) for s in side.structs}
        lists = any(isinstance(side, (Items, Tuple)) for side in (a, b)) \
            or any(isinstance(side, Mixed) and side.lists for side in (a, b))
        return Mixed(structs.values(), lists=lists) if structs or lists else None
    if isinstance(a, Items) and isinstance(b, Items):
        return Items(_join(a.item, b.item))
    if isinstance(a, Tuple) and isinstance(b, Tuple):
        return Tuple([_join(x, y) for x, y in zip(a.items, b.items)]) \
            if len(a.items) == len(b.items) else None
    return a if a is b else None


class Unit:
    """What one compile knows: its structs, its functions and those it calls."""

    def __init__(self, structs_by_name, functions, python, foreign=None,
                 modules=None, skip_compare=(), local=()):
        self.local = frozenset(local)
        self.stored: dict = {}          # name -> [(scope, value put in it)]
        self.constructions: dict = {}   # struct name -> [(scope, call)]
        self.field_stores: dict = {}    # field name -> [(scope, assign)]
        self.unsupported_field_stores: set = set()
        self._fields_reading: set = set()
        self.structs = structs_by_name
        self.python = python
        self.foreign = foreign or {}
        self.modules = modules or {}
        self.skip_compare = skip_compare
        self.functions = functions
        self.scopes: dict = {}
        self.handed_none: set = set()
        self.calls: dict = {}           # function -> [(scope, call)] seen here
        self.library = False            # and others may call it
        self._trials: dict = {}
        self.homes = lambda fn: {}      # the functions beside an imported one
        self.statements_of = lambda fn: None  # and their module's statements
        self._overloads: dict = {}
        self.enter_function = None      # takes one more function of the unit
        self.source = (), None          # its statements, and their file
        self._framed: dict = {}
        self._natural: dict = {}
        self._asked: set = set()

    def obj(self, st, none=False, exact=False):
        return WORD if M.is_native_struct(st) or not self.plain(st) \
            else Obj((st,), none, exact)

    def plain(self, st) -> bool:
        """Whether every base of `st` is here to be asked. An enum's member is
        its value, and a class derived from `dict` has methods nothing shows."""
        if st.name not in self._natural:
            bases = [b for b in (getattr(st, "bases", None) or ())
                     if b != st.name]
            self._natural[st.name] = not any(
                str(b).rsplit(".", 1)[-1] in _MEMBERS for b in bases) and (
                not self.python or all(b in _ROOTS or b in self.structs
                                       and self.plain(self.structs[b])
                                       for b in bases))
        return self._natural[st.name]

    def mark(self, node, held):
        """Say on `node` that it is a frame: no holder table lists an element
        of a list, or a parameter given only constructions."""
        if isinstance(held, Obj) and not held.none \
                and len(held.structs) == 1 and self.framed(held.structs[0]):
            node.frame_of = held.structs[0].name

    def framed(self, st) -> bool:
        if st.name not in self._framed:
            self._framed[st.name] = M.struct_is_framed(st)
        return self._framed[st.name]

    def instantiation(self, template, ann):
        """The instantiation of the generic struct `template` that the
        annotation `ann` (`Box[Int]`) names, when the unit holds it."""
        params = [str(name).lstrip("*") for name, *_ in
                  getattr(template, "bracket_param_info", None) or ()]
        args = [a.strip() for a in M._split_type_args(str(ann))] \
            if params else []
        if len(args) != len(params) or not args:
            return template
        import monomorphize                       # lazy — middle tier
        return self.structs.get(monomorphize.mangle(
            template.name, dict(zip(params, args))), template)

    def declared(self, ann, owner=None):
        """The type an annotation states, or None."""
        if ann is None:
            return None
        base = M.annotation_base_name(
            ann, self_type=getattr(owner, "name", None))
        if base in M.CONTAINER_TYPE_NAMES:
            elem = self.structs.get(M.annotation_type_arg_base(
                ann, self_type=getattr(owner, "name", None)) or "")
            return Items(self.obj(elem)) if elem is not None else None
        st = self.structs.get(base) if base else None
        if st is not None:
            return self.obj(self.instantiation(st, ann))
        if base and (M.type_constructor_kind(base) is not None
                     or base in ("Bool", "bool", "String", "str")):
            return WORD
        return None

    def enter(self, scope):
        """Record what `scope` calls by name, and what it only mentions."""
        for node in scope.own_nodes():
            if isinstance(node, F.CallExpr) and isinstance(
                    node.func, F.IdentExpr):
                self.calls.setdefault(node.func.name, []).append((scope, node))
                if node.func.name in self.structs \
                        and not scope.bound_anywhere(node.func.name):
                    self.constructions.setdefault(
                        node.func.name, []).append((scope, node))
            elif isinstance(node, F.AssignStmt):
                target = node.target
                if isinstance(target, F.MemberExpr):
                    self.field_stores.setdefault(
                        target.member, []).append((scope, node))
                else:
                    self.unsupported_field_stores.update(
                        m.member for m in M.iter_nodes(target)
                        if isinstance(m, F.MemberExpr))
            elif isinstance(node, (F.AugAssignStmt, F.MultiAssignStmt)):
                targets = [node.target] if isinstance(
                    node, F.AugAssignStmt) else node.targets
                self.unsupported_field_stores.update(
                    m.member for t in targets for m in M.iter_nodes(t)
                    if isinstance(m, F.MemberExpr))

    def escapes(self, nodes):
        """A function that is a value somewhere has callers nothing lists."""
        named: dict = {}
        for node in nodes:
            if isinstance(node, F.IdentExpr):
                named[node.name] = named.get(node.name, 0) + 1
        for name, calls in self.calls.items():
            if named.get(name, 0) != len(calls):
                self.calls[name] = None

    def handed(self, name, index):
        """What the calls of the function `name` pass as parameter `index`."""
        # Another file can call a library's functions, but not what
        # `formal/paths.py` made for one call.
        calls = None if self.library and not hasattr(
            self.function(name), "made_for") else self.calls.get(name)
        out = BOTTOM
        for scope, call in calls or ():
            arg = _argument(call, index, self.function(name))
            out = _join(out, None if arg is None else scope.of(arg))
        return None if out is BOTTOM else out

    def function(self, name):
        found = self.functions.get(name)
        return found[0] if isinstance(found, tuple) else found

    def answers(self, fn, param, held, through=False) -> bool:
        """Whether an operation in `fn` on its undeclared `param` is a method's
        when it is given a value of `held`: `fn` is compiled without knowing.
        `through` also asks the functions `fn` hands it on to."""
        key = (id(fn), param, tuple(s.name for s in held.structs), held.none,
               through)
        if key not in self._trials:
            self._trials[key] = False        # a call of itself adds nothing
            counts = []
            for how in (None, held):
                body = copy.deepcopy(fn.body)
                scope = Scope(self, body, fn)
                scope._bound[param] = [how]
                trial = Rewriter(scope, lifted=False)
                trial.trial = True
                trial.through = self.siblings(fn) if through else None
                trial.body(body)
                counts.append(trial.moved)
            self._trials[key] = counts[0] != counts[1]
        return self._trials[key]

    def overload(self, owner, taking):
        """The name of a function that is the one method of `taking`, made here
        since the overloads of a method share a symbol; None when it cannot be.
        """
        if len(taking) != 1 or self.enter_function is None:
            return None
        method = taking[0]
        if id(method) not in self._overloads:
            from formal import paths                 # lazy: it reads this module
            self._overloads[id(method)] = made = paths.method_function(
                self, owner, method, len(self._overloads))
            if made is not None:
                self.functions[made.name] = made
                self.enter_function(made)
        made = self._overloads[id(method)]
        return made.name if made is not None else None

    def siblings(self, fn) -> dict:
        """The functions the body of `fn` calls by name."""
        return self.functions if self.functions.get(fn.name) is fn \
            else self.homes(fn)

    def given_structs(self, node, scope, through=False, named=None):
        """`(function, index, name, argument, type)` for each undeclared
        parameter the call `node` gives a struct whose methods answer there."""
        func = node.func
        if isinstance(func, F.IdentExpr):
            fn = named.get(func.name) if named is not None else (
                self.functions.get(func.name) or self.foreign.get(func.name))
        elif isinstance(func, F.MemberExpr) and isinstance(
                func.obj, F.IdentExpr) and named is None:
            fn = (self.modules.get(func.obj.name) or {}).get(func.member)
        else:
            return
        fn = fn[0] if isinstance(fn, tuple) else fn
        if not isinstance(fn, F.FunctionDef):
            return
        for index, (name, ann) in enumerate(M.function_param_shape(fn).fixed):
            if ann is not None and not through:
                continue
            arg = _argument(node, index, fn)
            held = None if arg is None else scope.of(arg)
            if ann is not None:
                held = self.like_none(fn, ann, held)
            if isinstance(held, Obj) and held.soft \
                    and self.functions.get(fn.name) is not fn:
                continue
            if isinstance(held, Obj) and (
                    self.answers(fn, name, held, through)
                    or through and self.asks_truth_through_variable(
                        fn, name, held)):
                yield fn, index, name, arg, held

    def asks_truth_through_variable(self, fn, name, held) -> bool:
        """Whether `fn`'s only use of its undeclared parameter `name` is a
        module variable every use of asks only for its truth."""
        if not self.python:
            return False
        stmts = self.statements_of(fn)
        if stmts is None:
            return False
        from formal import truth_only as TRUTH            # lazy — cycle
        return TRUTH.is_all_that_is_asked(fn, name, stmts) and TRUTH.stays(
            held.structs, self.structs, self.source[0], stmts)

    def like_none(self, fn, ann, held):
        """What an imported function is given for a parameter that declares a
        struct, when its library reads the word as None or as a value and it is
        the other: None itself, or a value that is always true and can be 0."""
        said = self.declared(ann)
        if self.functions.get(fn.name) is fn or not isinstance(said, Obj) \
                or self.framed(said.structs[0]):
            return None
        if held is NONE or isinstance(held, Obj) and held.none:
            return Obj(said.structs, True)
        return held if isinstance(held, Obj) and M.truth_method(
            said.structs[0], self.structs) is None else None

    def returned(self, fn, owner=None):
        """The type `fn` returns: declared, or what its returns agree on."""
        scope = self.scopes.get(id(fn))
        if fn.return_type is not None:
            held = self.declared(fn.return_type, owner)
            if self.python and isinstance(held, Obj) and any(
                    isinstance(n, F.ReturnStmt)
                    and _is_none(n.value)
                    for n in (scope.own_nodes() if scope is not None
                              else _own_nodes(fn.body))):
                return Obj(held.structs, True)
            return held
        if scope is None or id(fn) in self._asked:
            return None
        self._asked.add(id(fn))
        try:
            out = BOTTOM
            for node in scope.own_nodes():
                if isinstance(node, F.ReturnStmt):
                    out = _join(out, NONE if node.value is None
                                else scope.of(node.value))
            return None if out is BOTTOM else out
        finally:
            self._asked.discard(id(fn))


def _own_nodes(body):
    """The nodes of a body, without those of the scopes nested in it."""
    stack = list(reversed(list(body or [])))
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(reversed(node))
            continue
        if not hasattr(node, "__dataclass_fields__"):
            continue
        yield node
        if isinstance(node, (F.FunctionDef, F.StructDef, F.LambdaExpr)):
            continue
        stack.extend(getattr(node, f) for f in
                     reversed(M._node_subtree_fields(node)))


class Scope:
    """One function's names, or the module's."""

    def __init__(self, unit, body, fn=None, owner=None, parent=None):
        self.unit, self.body, self.fn = unit, body, fn
        self.owner, self.parent = owner, parent
        self.params: set = set()
        self._bound: dict = {}
        self._types: dict = {}
        self._reading: set = set()
        #: The names that are the module's here.
        self.globals = {name for node in self.own_nodes()
                        if isinstance(node, F.GlobalStmt)
                        for name in node.names} \
            if parent is not None and unit.python else set()
        if fn is not None:
            self._bind_params()
        self._bind_body()

    def own_nodes(self):
        return _own_nodes(self.body)

    def aliases(self, name):
        """The names in this scope bound to the same value as `name` through
        direct `other = name` assignments, transitively.

        A list's element kinds are changed through any name that stands for
        the same list: `xs = [1]; ys = xs; ys.append(R(1))` appends an `R` to
        `xs` as well as to `ys`, so both names' types have to see the store.
        """
        neighbours: dict = {}
        for other, hows in self._bound.items():
            for how in hows:
                if isinstance(how, F.IdentExpr):
                    neighbours.setdefault(other, set()).add(how.name)
                    neighbours.setdefault(how.name, set()).add(other)
        found, stack = {name}, [name]
        while stack:
            for other in neighbours.get(stack.pop(), ()):
                if other not in found:
                    found.add(other)
                    stack.append(other)
        return found

    def _add(self, name, how):
        if name in self.globals:
            self.module()._add(name, ("soft", self, how))
            return
        self._bound.setdefault(name, []).append(how)

    def _bind_params(self):
        shape = M.function_param_shape(self.fn)
        first = shape.fixed[0][0] if shape.fixed else None
        decorators = M._decorator_names(self.fn)
        defaults = self.fn.param_defaults if isinstance(
            self.fn.param_defaults, dict) else {}
        for index, (name, ann) in enumerate(shape.fixed):
            self.params.add(name)
            if self.owner is not None and name == first:
                self._add(name, None if {"staticmethod", "classmethod"}
                          & set(decorators) else self.unit.obj(self.owner))
                continue
            held = self.unit.declared(ann, self.owner)
            if isinstance(held, Obj) and self.unit.python and (
                    _is_none(defaults.get(name))
                    or self.fn.name in self.unit.handed_none):
                held = Obj(held.structs, True)
            if ann is None and self.unit.python and self.owner is None:
                held = ("handed", self.fn.name, index)
                if name in defaults:
                    self._add(name, defaults[name])
            stated = getattr(self.fn, "holds_exactly", {}).get(name)
            if stated is not None:
                held = self.unit.obj(stated, exact=True)
            self._add(name, held)
        for name in (shape.vararg, shape.kwarg):
            if name:
                self._add(name, None)

    def module(self):
        scope = self
        while scope.parent is not None:
            scope = scope.parent
        return scope

    def _bind_target(self, target, value):
        if isinstance(target, F.IdentExpr):
            self._add(target.name, value)
        elif self.unit.python and (unpacks(target, value)
                or _call_return_tuple_elements(self.unit, target, value) is not None):
            _elems = (value.elements if unpacks(target, value)
                      else _call_return_tuple_elements(self.unit, target, value))
            for elem, item in zip(target.elements, _elems):
                self._add(elem.name, ("soft", self, item))
        elif self.unit.python and isinstance(target, (*_TUPLES, *_LISTS)) \
                and _target_paths(target) is not None:
            # A target every leaf of which is a plain name — `x, y = pair()`,
            # `(a, b), c = three()`: each name reads the element at its path
            # out of the tuple the value answers, resolved when the name is
            # read because the callee's own scope is not built yet. A display
            # written beside the target was taken by `unpacks` above.
            for name, path in _target_paths(target):
                self._add(name, ("split", self, value, path))
        elif isinstance(target, str):
            self._add(target, value)
        elif isinstance(target, (*_TUPLES, *_LISTS)):
            for elem in target.elements:
                self._bind_target(elem, None)
        elif not isinstance(target, (F.MemberExpr, F.SubscriptExpr)):
            for node in M.iter_nodes(target):
                if isinstance(node, F.IdentExpr):
                    self._add(node.name, None)

    def _bind_body(self):
        for node in self.own_nodes():
            if isinstance(node, F.VarDecl):
                held = self.unit.declared(node.type_ann, self.owner)
                self._add(node.name, node.value if held is None else held)
                if held is not None and _is_none(node.value):
                    self._add(node.name, node.value)
            elif isinstance(node, F.AssignStmt):
                self._bind_target(node.target, node.value)
            elif isinstance(node, F.MultiAssignStmt):
                for target in node.targets:
                    self._bind_target(target, node.value)
            elif isinstance(node, F.AugAssignStmt):
                if isinstance(node.target, F.IdentExpr):
                    self._add(node.target.name, node)
            elif isinstance(node, (F.ForStmt, F.Generator)):
                self._bind_target(node.target, ("each", node.iterable))
            elif isinstance(node, F.WalrusExpr):
                self._bind_target(node.name, node.value)
            elif isinstance(node, F.WithItem):
                self._bind_target(node.alias, None)
            elif isinstance(node, F.ExceptHandler):
                self._bind_target(node.name, None)
            elif isinstance(node, (F.GlobalStmt, F.NonlocalStmt)):
                for name in node.names:
                    if name in self.globals:
                        continue
                    self._add(name, None)
                    if self.parent is not None:
                        self.parent._add(name, None)
            elif isinstance(node, (F.FunctionDef, F.StructDef)):
                self._add(node.name, None)
            elif isinstance(node, (F.ComptimeVarStmt, F.ComptimeForStmt)):
                self._bind_target(node.target, None)
            name, value = stored_item(node)
            if name is not None:
                self.unit.stored.setdefault(name, []).append((self, value))

    def home(self, name):
        """The scope whose name `name` is here, or None."""
        scope = self.module() if name in self.globals else self
        while scope is not None and name not in scope._bound:
            scope = scope.parent
        return scope

    def bound_anywhere(self, name) -> bool:
        """A module's own `def` or class is what its name means."""
        scope = self
        while scope.parent is not None:
            if name in scope._bound:
                return True
            scope = scope.parent
        return any(how is not None for how in scope._bound.get(name, ()))

    def name(self, name):
        if name in self.globals:
            return self.module().name(name)
        if name not in self._bound:
            return self.parent.name(name) if self.parent is not None else None
        if name in self._types:
            return self._types[name]
        if name in self._reading:
            return BOTTOM
        self._reading.add(name)
        out = BOTTOM
        for how in self._bound[name]:
            out = _join(out, self._binding_held(name, how, out))
            if out is None:
                break
        if isinstance(out, Items):
            for other in self.aliases(name):
                for scope, value in self.unit.stored.get(other, ()):
                    if scope.home(other) is self:
                        out = _join(out, Items(scope._held(value)))
        self._reading.discard(name)
        if not self._reading:
            self._types[name] = out
        return out

    def _binding_held(self, name, how, before):
        """What binding `how` of `name` holds, given what `before` says it held.

        An augmented assignment to the name itself reads what earlier bindings
        left in it, not the value of the name being resolved now (`name` is
        still on `_reading`): `xs = [1]; xs += [R(1)]` holds a list of the
        numbers and the struct's instances. A `soft` binding is the same store
        written inside a function that declares the name `global`.
        """
        scope, inner = (how[1], how[2]) if isinstance(how, tuple) \
            and how[0] == "soft" else (self, how)
        if isinstance(inner, F.AugAssignStmt) \
                and isinstance(inner.target, F.IdentExpr) \
                and inner.target.name == name:
            held = self._in_place(inner.op.rstrip("="), before,
                                  scope.of(inner.value))
            if scope is not self and isinstance(held, Obj):
                return Obj(held.structs, held.none, held.exact, True)
            return held
        return self._held(how)

    def _in_place(self, op, left, right):
        """The type `left op= right` leaves, asking `op=` where it has one."""
        out = BOTTOM
        for one in _each(left):
            out = _join(out, one if isinstance(one, Obj) and _method(
                self.unit, one, f"__i{M.BINARY_DUNDERS.get(op)}__")
                else self._operation(op, one, right))
        return out

    def _held(self, how):
        if how is None or how is WORD or isinstance(how, (Obj, Items)):
            return how
        if isinstance(how, tuple):
            if how[0] == "handed":
                return self.unit.handed(*how[1:])
            if how[0] == "soft":
                held = how[1]._held(how[2])
                return Obj(held.structs, held.none, held.exact, True) \
                    if isinstance(held, Obj) else held
            if how[0] == "split":
                # An unpacked name: the element at `how[3]`'s path out of the
                # tuple the value answers, soft as the display's own names are.
                held = how[1]._held(how[2])
                for index in how[3]:
                    if isinstance(held, Items):
                        # A list answers its element kind at any position.
                        held = held.item
                    elif isinstance(held, Tuple) \
                            and index < len(held.items):
                        held = held.items[index]
                    else:
                        return None
                return Obj(held.structs, held.none, held.exact, True) \
                    if isinstance(held, Obj) else held
            held = self.of(as_list(how[1]))
            return held.item if isinstance(held, Items) else (
                BOTTOM if held is BOTTOM else None)
        if isinstance(how, F.AugAssignStmt):
            return self._in_place(how.op.rstrip("="), self.of(how.target),
                                  self.of(how.value))
        return self.of(how)

    def _operation(self, op, left, right):
        if left is BOTTOM or right is BOTTOM:
            return BOTTOM
        if op in M.COMPARE_DUNDERS or op in ("in", "not in", "is", "is not"):
            return WORD
        if op == "+" and isinstance(left, Items) and isinstance(right, Items):
            # List concatenation (and `+=` on a list) holds the elements of
            # both sides: `[1] + [R(1)]` is a list of a word and R.
            return Items(_join(left.item, right.item))
        if not isinstance(left, Obj) and not isinstance(right, Obj):
            return WORD if left is right is WORD else None
        found = decide(self.unit, op, left, right)
        if not isinstance(found, str):
            return self.unit.returned(found[1], found[0]) if found else None
        out = BOTTOM                         # each by its own method
        for a in _each(left):
            for b in _each(right):
                out = _join(out, self._operation(op, a, b))
        return out

    def of(self, node):
        """The type of an expression, None when nothing says."""
        held = getattr(node, "field_struct", BOTTOM)
        if held is not BOTTOM:
            return WORD if held is None else self.unit.obj(held)
        if _is_none(node):
            return NONE
        if isinstance(node, F.IdentExpr):
            return self.name(node.name)
        if isinstance(node, _LITERALS):
            return WORD
        if isinstance(node, F.CallExpr):
            return self._call(node)
        if isinstance(node, F.MemberExpr):
            return self._field(self.of(node.obj), node.member)
        if isinstance(node, F.SubscriptExpr):
            held = self.of(node.obj)
            if isinstance(held, Items):
                return held.item
            if isinstance(held, Tuple):
                # `x = t[0]` on a returned or displayed tuple: the element at
                # a literal position carries that element's own type, so a
                # lowered starred unpack (`tmp = value; x = tmp[0]`) keeps the
                # struct type `if x:` asks.
                index = M.integer_literal_value(node.index)
                if isinstance(index, int) \
                        and not isinstance(index, bool) \
                        and -len(held.items) <= index < len(held.items):
                    return held.items[index]
                return None
            found = _method(self.unit, held, "__getitem__")
            return self.unit.returned(found[1], found[0]) if found else None
        if isinstance(node, F.SliceExpr):
            # A slice of a list/tuple is a list of the same element type; a
            # lowered starred unpack binds `rest = tmp[i:]` this way.
            held = self.of(node.obj)
            if isinstance(held, Items):
                return Items(held.item)
            if isinstance(held, Tuple):
                out = BOTTOM
                for item in held.items:
                    out = _join(out, item)
                return Items(out)
            return None
        if isinstance(node, F.TernaryExpr):
            return _join(self.of(node.then_val), self.of(node.else_val))
        if isinstance(node, F.BinaryOp):
            left, right = self.of(node.left), self.of(node.right)
            return _join(left, right) if node.op in ("and", "or") \
                else self._operation(node.op, left, right)
        if isinstance(node, F.CompareChain):
            return WORD
        if isinstance(node, F.UnaryOp):
            held = self.of(node.operand)
            if node.op == "not" or held is WORD:
                return WORD
            found = _method(self.unit, held, M.UNARY_DUNDERS.get(node.op))
            return self.unit.returned(found[1], found[0]) if found else None
        if isinstance(node, _LISTS):
            out = BOTTOM
            for elem in node.elements:
                out = _join(out, self.of(elem))
            return Items(out)
        if isinstance(node, _TUPLES):
            return Tuple([self.of(elem) for elem in node.elements])
        return None

    def _call(self, node):
        func, unit = node.func, self.unit
        if isinstance(func, F.IdentExpr):
            if self.bound_anywhere(func.name):
                return None
            st = unit.structs.get(func.name)
            if st is not None:
                return unit.obj(st, exact=True)
            fn = unit.functions.get(func.name) or unit.foreign.get(func.name)
            if fn is not None:
                return unit.returned(*fn) if isinstance(fn, tuple) \
                    else unit.returned(fn)
            return WORD if M.type_constructor_kind(func.name) is not None \
                or func.name in _WORD_CALLS else None
        if not isinstance(func, F.MemberExpr):
            return None
        if isinstance(func.obj, F.IdentExpr) \
                and not self.bound_anywhere(func.obj.name) \
                and func.obj.name in unit.modules:
            if func.member in unit.structs:
                return unit.obj(unit.structs[func.member], exact=True)
            fn = unit.modules[func.obj.name].get(func.member)
            return unit.returned(fn) if fn is not None else None
        found = _method(unit, self.of(func.obj), func.member)
        return unit.returned(found[1], found[0]) if found else None

    def _field(self, held, name):
        if not isinstance(held, Obj) or len(held.structs) != 1:
            return None
        st, unit = held.structs[0], self.unit
        base = M.struct_field_type(st, name, unit.structs)[0]
        inner = unit.structs.get(base) if base else None
        if inner is None and base is None:
            inner = M.init_stores_a_parameter_struct(st, name, unit.structs)
        out = unit.obj(inner) if inner is not None \
            else unit.declared(base) if base else None
        if out is None:
            out = self._field_from_values(st, name)
        return Obj(out.structs, out.none, out.exact, True) \
            if held.soft and isinstance(out, Obj) else out

    def _field_from_values(self, st, name):
        """The type of `st.<name>` read from the values stored there.

        A field an undeclared `__init__` parameter fills (`self.r = r`) has no
        declared type and no `struct_init_field_types` row: the parameter's
        annotation is the only static statement of its type and it has none.
        What every construction `H(arg)` passes for that parameter and every
        explicit store `<obj>.<name> = value` do state is the field's value,
        so joining those is the same lattice answer `Scope.name` gives names.
        The join of a construction's argument type and a store's word is a
        `Mixed`, which `formal/paths.py` dispatches per value at run time.
        """
        if M.init_field_parameter(st, name) is None \
                or name in M.struct_fields_written_outside_init(st):
            return None
        unit = self.unit
        calls = unit.constructions.get(st.name, ())
        if not calls:
            return None
        key = (st.name, name)
        if key in unit._fields_reading:
            return None
        unit._fields_reading.add(key)
        try:
            out = BOTTOM
            for scope, call in calls:
                arg = M.init_field_argument(st, name, call)
                if arg is None:
                    return None
                held = scope.of(arg)
                if held is None or held is BOTTOM:
                    return None
                out = _join(out, held)
                if out is None:
                    return None
            for scope, node in unit.field_stores.get(name, ()):
                if getattr(scope.owner, "name", None) == st.name \
                        and scope.fn is not None \
                        and scope.fn.name == "__init__":
                    continue                 # the constructor's own store
                base = scope.of(node.target.obj)
                if not isinstance(base, Obj) or st.name not in {
                        s.name for s in base.structs}:
                    continue
                value = scope.of(node.value)
                if value is None or value is BOTTOM:
                    return None
                out = _join(out, value)
                if out is None:
                    return None
            return None if out is BOTTOM else out
        finally:
            unit._fields_reading.discard(key)


class Held(Scope):
    """A function's names inside the holder analysis: what it holds a frame or
    a one-field struct for, and what the bindings say of the rest."""

    def __init__(self, unit, fn, owner, frames, words):
        self.frames, self.words = frames, words
        self._numbers: dict = {}
        super().__init__(unit, fn.body, fn, owner)

    def is_a_number_too(self, name) -> bool:
        """Whether some binding of `name` is a plain number: `for x in [1, 2]:`
        after `x = S(3)`."""
        if name not in self._numbers:
            self._numbers[name] = False
            self._numbers[name] = any(
                self._held(how) is WORD and not _is_zero(how)
                for how in self._bound.get(name, ()))
        return self._numbers[name]

    def name(self, name):
        # A one-field struct whose field is a frame is in both tables, and the
        # frame is the field's.
        cands = self.words.get(name) or self.frames.get(name)
        if not cands:
            return super().name(name)
        kept = [st for st in cands if not M.is_native_struct(st)]
        if len(kept) != len(cands) or not all(map(self.unit.plain, kept)):
            return WORD
        if self.is_a_number_too(name):
            return None
        known = super().name(name)
        return Obj(kept, not isinstance(known, Obj) or known.none,
                   isinstance(known, Obj) and known.exact)


def _target_paths(target):
    """`(name, path)` for each name of a tuple/list target, None otherwise.

    A path is the sequence of element indices from the value's root to the
    name; only a target every leaf of which is a plain name has one."""
    if isinstance(target, F.IdentExpr):
        return [(target.name, ())]
    if isinstance(target, (*_TUPLES, *_LISTS)):
        out = []
        for index, elem in enumerate(target.elements):
            sub = _target_paths(elem)
            if sub is None:
                return None
            out.extend((name, (index,) + path) for name, path in sub)
        return out
    return None


def unpacks(target, value) -> bool:
    """Whether `a, b = x, y` binds each name to the expression beside it."""
    return isinstance(target, _TUPLES) and isinstance(value, _TUPLES) \
        and len(target.elements) == len(value.elements) \
        and all(isinstance(t, F.IdentExpr) for t in target.elements) \
        and not any(isinstance(v, F.UnaryOp) and v.op == "*"
                    for v in value.elements)


def _call_return_tuple_elements(unit, target, value):
    if not (isinstance(target, _TUPLES) and isinstance(value, F.CallExpr)
            and isinstance(value.func, F.IdentExpr)):
        return None
    if not all(isinstance(t, F.IdentExpr) for t in target.elements):
        return None
    fn = getattr(unit, "functions", {}).get(value.func.name)
    if fn is None:
        return None
    returns = [st for st in (getattr(fn, "body", None) or [])
               if isinstance(st, F.ReturnStmt)]
    if len(returns) != 1:
        return None
    rv = returns[0].value
    if not isinstance(rv, _TUPLES) or len(rv.elements) != len(target.elements):
        return None
    return list(rv.elements)


def as_list(node):
    """What a loop goes over, a tuple written there as the list it reads as."""
    return F.ListExpr(node.elements) if isinstance(node, _TUPLES) else node


def stored_item(node):
    """`(list, value)` when `node` puts `value` into the list a name holds;
    `("each", values)` for a list of them."""
    if isinstance(node, F.AssignStmt) and isinstance(
            node.target, F.SubscriptExpr) and isinstance(
            node.target.obj, F.IdentExpr):
        return node.target.obj.name, node.value
    if isinstance(node, F.CallExpr) and isinstance(node.func, F.MemberExpr) \
            and isinstance(node.func.obj, F.IdentExpr) and (
                node.func.member, len(node.args)) in (("append", 1),
                                                      ("insert", 2)):
        return node.func.obj.name, node.args[-1]
    if isinstance(node, F.CallExpr) and isinstance(node.func, F.MemberExpr) \
            and isinstance(node.func.obj, F.IdentExpr) \
            and node.func.member == "extend" and len(node.args) == 1:
        return node.func.obj.name, ("each", node.args[0])
    return None, None


def _is_zero(how) -> bool:
    """Whether a binding is the literal 0 or False, which stands for no struct
    as None does."""
    return isinstance(how, (F.IntLiteral, F.BoolLiteral)) and not how.value


def _each(held) -> list:
    """The types `held` is one of."""
    return [Obj((st,), False, held.exact, held.soft) for st in held.structs] \
        if isinstance(held, Obj) else [held]


def _method(unit, held, name):
    """`(owner, method)` of the one method `name` a value of `held` has."""
    if not isinstance(held, Obj) or not name:
        return None
    found = [M.dunder_owner(st, name, unit.structs) for st in held.structs]
    first = found[0]
    return first if first is not None and all(
        f is not None and f[1] is first[1] for f in found) else None


def decide(unit, op, left, right):
    """`(owner, method, reflected, negate)`; None when the operands' types do
    not say yet; or the text of the refusal."""
    lefts = left.structs if isinstance(left, Obj) else (
        None if left is WORD else ...,)
    rights = right.structs if isinstance(right, Obj) else (
        None if right is WORD else ...,)
    found = [M.operator_method(op, a, b, unit.structs)
             for a in lefts for b in rights]
    first = found[0]
    if first is not None and all(
            f is not None and f[1:] == first[1:] and f[0] is first[0]
            for f in found):
        return first
    if any(f is not None for f in found):
        return "which method answers it depends on the path taken"
    return None


def _argument(call, index, fn):
    """What `call` passes as `fn`'s parameter `index`; None when it is not
    written there."""
    if any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
           for a in call.args):
        return None
    if index < len(call.args):
        return call.args[index]
    params = M.function_param_shape(fn).fixed if fn is not None else ()
    name = params[index][0] if index < len(params) else None
    for key, value in call.kwargs or ():
        if key == name:
            return value
    defaults = fn.param_defaults if fn is not None and isinstance(
        fn.param_defaults, dict) else {}
    return defaults.get(name)


def _simple(node) -> bool:
    """Whether evaluating `node` twice, or after its neighbour, is the same."""
    while isinstance(node, F.MemberExpr):
        node = node.obj
    return isinstance(node, (F.IdentExpr, F.NoneLiteral, *_LITERALS))


class Rewriter:
    """Rewrites one scope. `final` refuses what an operand's struct has no
    method for; before that it is left for a later look."""

    def __init__(self, scope, lifted, final=False):
        self.scope, self.unit = scope, scope.unit
        self.lifted, self.final = lifted, final
        self.moved = 0
        # `through`: the functions a trial's calls name, when it asks them too.
        self.trial, self.through = False, None

    # ── making calls ──

    def call(self, owner, method, receiver, *args):
        others = self.operands(args)
        if not self.unit.python and not self.lifted \
                and len(M.dunder_methods(owner, method.name)) > 1:
            name = self.unit.overload(owner, M.overloads_taking(
                owner, method.name, others))
            if name is not None:
                self.moved += 1
                self.settled(receiver)
                return F.CallExpr(F.IdentExpr(name), [receiver, *args], [])
        if not self.unit.python and not M.reaches_method(owner, method, others):
            return self.refused(
                receiver, [], (), receiver, *args, why=f"`{owner.name}` "
                f"declares several `{method.name}`, and a call of a method on "
                f"this path does not choose between them")
        self.moved += 1
        self.settled(receiver)
        if self.lifted:
            return F.CallExpr(F.IdentExpr(M.method_function_name(
                owner.name, method.name)), [receiver, *args], [])
        out = F.CallExpr(F.MemberExpr(receiver, method.name), list(args), [])
        out.operator_struct = owner
        return out

    def operands(self, args) -> list:
        """What `M.overloads_taking` asks about each operand."""
        return [a.structs[0] if isinstance(a, Obj) else
                None if a is WORD else ... for a in map(self.scope.of, args)]

    def settled(self, receiver):
        if not self.lifted:
            self.unit.mark(receiver, self.scope.of(receiver))

    def on_the_word(self, owner, name, op, other, same) -> bool:
        """Whether each overload that could answer is `op` on the one field, so
        that the word's own operation is the answer whichever it is."""
        taking = [] if self.unit.python or self.unit.framed(owner) \
            or len(M.dunder_methods(owner, name)) < 2 \
            else M.overloads_taking(owner, name, self.operands([other]))
        return bool(taking) and all(same(m) for m in taking)

    def refused(self, node, held, wanted, *operands, why=None):
        if any(isinstance(h, Obj) and h.soft for h in held):
            raise _Wait()
        names = [st.name for h in held if isinstance(h, Obj)
                 for st in h.structs]
        why = f"`{M.expr_spelling(node)}`: {why}" if why else \
            M.no_operator_refusal(M.expr_spelling(node), names, wanted)
        if self.lifted:
            raise M.CodegenError(why) if self.final else _Wait()
        self.moved += 1
        out = F.CallExpr(F.IdentExpr(REFUSED), list(operands), [])
        out.why = why
        return out

    def overridden(self, held, name) -> bool:
        """Whether the value can be of a derived struct with its own `name`."""
        return not held.exact and any(
            M.dunder_receiver_method(self.unit.structs[d], name) is not None
            for st in held.structs
            for d in M.struct_derived_names(self.unit.structs.values(), st.name))

    # ── truth ──

    def truth(self, node):
        """`node` as a condition."""
        if getattr(node, "word_truth", False):
            return node
        if isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
            node.left, node.right = self.truth(node.left), self.truth(node.right)
            return node
        node = self.expr(node)
        held = self.scope.of(node)
        if not isinstance(held, Obj):
            return node
        if isinstance(node, F.TernaryExpr) and len(held.structs) > 1:
            node.then_val = self.truth(node.then_val)
            node.else_val = self.truth(node.else_val)
            return node
        try:
            out = self._truth_of(node, held)
        except _Wait:
            return node
        if out is None:
            # Decided: the word is its own truth, whoever asks next.
            node.word_truth = True
            return node
        return out

    def _truth_of(self, node, held):
        """The truth of a value of `held`, None when its word already is it."""
        found = [M.truth_method(st, self.unit.structs) for st in held.structs]
        first = found[0]
        if any(f is None for f in found) != all(f is None for f in found) \
                or first is not None and any(f[1] is not first[1] for f in found):
            return self.refused(node, [held], (), node, why="which `__bool__` "
                                "answers it depends on the path taken")
        framed = all(map(self.unit.framed, held.structs))
        if first is not None and not framed and M.is_word_truth(
                first[1], self.trial):
            return None
        if first is None:
            if self.overridden(held, "__bool__") \
                    or self.overridden(held, "__len__"):
                return self._derived(node, held, "__bool__")
            if framed or self.through is None and (
                    held.none or self.trial or self.from_outside(node)):
                return None                  # an address is not 0, and None is
            if _simple(node):
                self.moved += 1
                return F.BoolLiteral(True)
            node.word_truth = True
            return F.BinaryOp("or", node, F.BoolLiteral(True))
        owner, method = first
        if self.overridden(held, method.name):
            return self._derived(node, held, method.name)
        out = self.call(owner, method, node)
        if method.name == "__len__":
            out = F.BinaryOp("!=", out, F.IntLiteral(0))
        if held.none and self.unit.python:
            if self.lifted and not self._says_none(node):
                return out
            at_zero = None if framed else M.truth_at_zero(method)
            if at_zero is False:
                return out               # None's word and the value 0 agree
            if at_zero or not _simple(node):
                return self.refused(
                    node, [held], (), node, why="the value can be None, and "
                    "this path cannot tell None from the value 0 here")
            word = copy.copy(node)
            word.word_truth = True
            out = F.BinaryOp("and", word, out)
        return out

    def from_outside(self, node) -> bool:
        """Whether `node` is a parameter a caller in another file gives: it can
        be None there, whatever the annotation says."""
        scope = self.scope
        return self.unit.library and self.unit.python \
            and isinstance(node, F.IdentExpr) and node.name in scope.params \
            and not hasattr(scope.fn, "made_for") and (
                scope.owner is None or node.name
                != M.function_param_shape(scope.fn).fixed[0][0])

    def _says_none(self, node) -> bool:
        known = Scope.name(self.scope, node.name) if isinstance(
            node, F.IdentExpr) else self.scope.of(node)
        return isinstance(known, Obj) and known.none

    def _derived(self, node, held, name):
        return self.refused(
            node, [held], (), node, why=f"a struct derived from "
            f"`{held.structs[0].name}` has its own `{name}`, and nothing here "
            f"says which of them the value is")

    # ── expressions ──

    def expr(self, node):
        """`node` as a value, with every operation in it rewritten."""
        try:
            return self._expr(node)
        except _Wait:
            return node

    def _expr(self, node):
        if isinstance(node, list):
            node[:] = [self.expr(n) for n in node]
            return node
        if isinstance(node, tuple):
            return tuple(self.expr(n) for n in node)
        if not hasattr(node, "__dataclass_fields__") \
                or isinstance(node, (F.FunctionDef, F.StructDef, F.LambdaExpr)):
            return node
        if isinstance(node, F.UnaryOp):
            return self._unary(node)
        if isinstance(node, F.TernaryExpr):
            node.condition = self.truth(node.condition)
            node.then_val = self.expr(node.then_val)
            node.else_val = self.expr(node.else_val)
            return node
        if isinstance(node, F.Generator):
            node.iterable = self.expr(node.iterable)
            node.conditions = [self.truth(c) for c in node.conditions or []]
            return node
        if isinstance(node, F.CallExpr) and isinstance(
                node.func, F.SubscriptExpr):
            # The brackets of a callee are parameters, not an index.
            node.func.obj = self.expr(node.func.obj)
        else:
            for name in M._node_subtree_fields(node):
                value = getattr(node, name)
                if isinstance(value, (list, tuple)) or hasattr(
                        value, "__dataclass_fields__"):
                    setattr(node, name, self.expr(value))
        if isinstance(node, F.CallExpr):
            if isinstance(node.func, F.SubscriptExpr):
                node.args, node.kwargs = self.expr(node.args), [
                    (k, self.expr(v)) for k, v in node.kwargs or []]
            return self._builtin(node)
        if isinstance(node, F.BinaryOp):
            return self._binary(node)
        if isinstance(node, F.CompareChain):
            return self._chain(node)
        if isinstance(node, F.SubscriptExpr) and node.attrs is None:
            return self._index(node)
        return node

    def _unary(self, node):
        if node.op == "not":
            node.operand = self.truth(node.operand)
            return node
        node.operand = self.expr(node.operand)
        name, held = M.UNARY_DUNDERS.get(node.op), self.scope.of(node.operand)
        if name is None or not isinstance(held, Obj):
            return node
        found = _method(self.unit, held, name)
        if found is None:
            return self.refused(node, [held], (name,), node.operand)
        if self.overridden(held, name):
            return self._derived(node, held, name)
        return self.call(*found, node.operand)

    def _binary(self, node):
        op = node.op
        left, right = self.scope.of(node.left), self.scope.of(node.right)
        if op in ("in", "not in"):
            found = _method(self.unit, right, "__contains__")
            if found is None:
                return node                  # refused where a membership test is
            if self.overridden(right, "__contains__"):
                return self._derived(node, right, "__contains__")
            out = self._swapped(node, found, node.right, node.left)
            return F.UnaryOp("not", out) if op == "not in" \
                else self._flag(out, *found)
        if op in ("and", "or"):
            return self._choice(node, left)
        if not isinstance(left, Obj) and not isinstance(right, Obj) \
                or left is BOTTOM or right is BOTTOM \
                or hasattr(node, "on_the_word"):
            return node
        compares = op in M.COMPARE_DUNDERS
        if not compares and op not in M.BINARY_DUNDERS:
            return node
        same = op in ("==", "!=")
        sides = [h for h in (left, right) if isinstance(h, Obj)]
        if compares and any(st.name in self.unit.skip_compare
                            for h in sides for st in h.structs):
            return node
        if same and (NONE in (left, right) or any(
                h.none and not self.lifted for h in sides)
                or len(sides) == 2 and (self.lifted or any(
                    len(h.structs) > 1 for h in sides))):
            # Two structs are `_rewrite_eq_on_frame_receivers`' by then.
            return node
        found = decide(self.unit, op, left, right)
        if found is None:
            if same or len(sides) == 1 and not self.final and (
                    left is None or right is None):
                return node
            if compares and self.unit.framed(sides[0].structs[0]) \
                    or self._own_word(node.left) or self._own_word(node.right):
                return node        # the first is refused where it is lowered
            if op == "%" and isinstance(node.left, F.StringLiteral):
                return node                  # text formatting
            own = [f"__{M.BINARY_DUNDERS[op]}__"] if not compares \
                else [M.COMPARE_DUNDERS[op][0]]
            return self.refused(node, sides, own, node.left, node.right)
        if isinstance(found, str):
            return self.refused(node, sides, (), node.left, node.right,
                                why=found)
        owner, method, reflected, negate = found
        if self.trial and not self.unit.framed(owner) \
                and M.is_word_operation(owner, method, op) \
                and not (compares and self.through is not None):
            return node                  # but a comparison answers a `bool`
        held = right if reflected else left
        if self.overridden(held, method.name):
            return self._derived(node, held, method.name)
        receiver, other = (node.right, node.left) if reflected \
            else (node.left, node.right)
        moved = self.moved
        out = self._swapped(node, (owner, method), receiver, other) \
            if reflected else self.call(owner, method, receiver, other)
        if _is_refusal(out) and not reflected and self.on_the_word(
                owner, method.name, op, other,
                lambda m: M.is_word_operation(owner, m, op)):
            self.moved = moved
            node.on_the_word = True          # decided, whoever asks next
            return node
        return F.UnaryOp("not", out) if negate else self._flag(
            out, owner, method) if compares else out

    def _flag(self, call, owner, method):
        """The answer of another unit's method, saying that it is a `Bool` or a
        string: nothing at the call does."""
        kind = M.answer_kind(method) if self.unit.python \
            else M.annotation_base_name(method.return_type)
        if owner.name not in self.unit.local:
            if kind in ("Bool", "bool"):
                return F.BinaryOp("!=", call, F.IntLiteral(0))
            if kind in ("String", "str"):
                return F.CallExpr(F.IdentExpr(kind), [call], [])
        return call

    def _own_word(self, node) -> bool:
        """Whether `node` is the receiver of a one-field struct's method in
        Mojo code, which spells the field's own operations that way:
        `self = self & rhs` in `Bool.__iand__`."""
        owner = self.scope.owner
        return owner is not None and not self.unit.python \
            and isinstance(node, F.IdentExpr) and not self.unit.framed(owner) \
            and node.name == M.function_param_shape(self.scope.fn).fixed[0][0]

    def _swapped(self, node, found, receiver, other):
        """A call whose receiver the source evaluates second."""
        if not _simple(receiver) and not _simple(other):
            return self.refused(node, [self.scope.of(receiver)], (), receiver,
                                other, why="its operands are both calls, and "
                                "the method takes them in the other order")
        return self.call(*found, receiver, other)

    def _choice(self, node, left):
        """`a or b` as a value: one of its operands, chosen by `a`'s truth."""
        if not isinstance(left, Obj) or getattr(node.left, "word_truth", False):
            return node
        if not _simple(node.left):
            if M.truth_method(left.structs[0], self.unit.structs) is None \
                    and self.unit.framed(left.structs[0]):
                return node
            return self.refused(node, [left], (), node.left, node.right,
                                why="its left operand is a call, and it is both "
                                "asked for its truth and the answer")
        test = self._truth_of(copy.deepcopy(node.left), left)
        if test is None:
            return node
        a, b = node.left, node.right
        return F.TernaryExpr(test, a, b) if node.op == "or" \
            else F.TernaryExpr(test, b, a)

    def _chain(self, node):
        held = [self.scope.of(o) for o in node.operands]
        if not any(isinstance(h, Obj) for h in held) \
                or set(node.ops) <= {"==", "!="}:
            return node
        if not all(map(_simple, node.operands[1:-1])):
            return self.refused(node, held, (), *node.operands, why="an operand "
                                "that is compared twice is a call")
        links = [self._binary(F.BinaryOp(op, *(copy.deepcopy(o) for o in pair)))
                 for op, pair in zip(node.ops,
                                     zip(node.operands, node.operands[1:]))]
        out = links[0]
        for link in links[1:]:
            out = F.BinaryOp("and", out, link)
        return out

    def _index(self, node):
        held = self.scope.of(node.obj)
        found = _method(self.unit, held, "__getitem__")
        if found is None or isinstance(node.index, F.SliceExpr):
            return node                      # refused where a subscript is
        if self.overridden(held, "__getitem__"):
            return self._derived(node, held, "__getitem__")
        return self.call(*found, node.obj, *self._indices(node.index))

    def _indices(self, index) -> list:
        return list(index.elements) if isinstance(index, _TUPLES) \
            and not self.unit.python else [index]

    def _handed(self, node):
        """Refuse a struct given to a function compiled without its type whose
        operations on it are the struct's methods."""
        for fn, _index, name, arg, held in self.unit.given_structs(
                node, self.scope, self.through is not None, self.through):
            self.refused(arg, [held], (), why=f"`{fn.name}` is compiled "
                         f"without knowing the type of its parameter "
                         f"`{name}`, and an operation it does on it is a "
                         f"method of `{held.structs[0].name}`; declare the "
                         f"parameter's type")

    def _builtin(self, node):
        func = node.func
        if self.unit.python and (self.final or self.through is not None):
            self._handed(node)
        if not isinstance(func, F.IdentExpr) or node.kwargs and \
                func.name != "print" or self.scope.bound_anywhere(func.name) \
                or func.name in self.unit.functions \
                or func.name in self.unit.structs \
                and not M.is_native_struct(self.unit.structs[func.name]):
            return node
        if func.name == "print":
            node.args = [self._text(a, M.PRINT_DUNDERS if self.unit.python
                                    else M.PRINT_DUNDERS[:1])
                         for a in node.args]
            return node
        if len(node.args) != 1:
            return node
        held = self.scope.of(node.args[0])
        if not isinstance(held, Obj):
            return node
        if func.name in ("bool", "Bool"):
            self.moved += 1
            asked = self.truth(node.args[0])
            return asked if isinstance(asked, F.BoolLiteral) \
                else F.UnaryOp("not", F.UnaryOp("not", asked))
        names = M.BUILTIN_DUNDERS.get(func.name)
        if names is None:
            return node
        for name in names:
            found = _method(self.unit, held, name)
            if found is not None:
                return self._derived(node, held, name) \
                    if self.overridden(held, name) \
                    else self._flag(self.call(*found, node.args[0]), *found)
        # `len`, `str` and `repr` of a frame are refused where they are lowered.
        return node if func.name in ("len", "str", "String", "repr") \
            else self.refused(node, [held], names, node.args[0])

    def _text(self, node, names):
        held = self.scope.of(node)
        for name in names:
            found = _method(self.unit, held, name)
            if found is not None:
                return self._derived(node, held, name) \
                    if self.overridden(held, name) \
                    else self._flag(self.call(*found, node), *found)
        return node

    # ── statements ──

    def body(self, stmts):
        if isinstance(stmts, list):
            stmts[:] = [self.stmt(s) for s in stmts]

    def stmt(self, s):
        if isinstance(s, (F.FunctionDef, F.StructDef, F.ComptimeIfStmt)):
            if isinstance(s, F.ComptimeIfStmt):
                self.body(s.then_body)
                for _cond, body in s.elifs or []:
                    self.body(body)
                self.body(s.else_body)
            return s
        if isinstance(s, F.IfStmt):
            s.condition = self.truth(s.condition)
            self.body(s.then_body)
            s.elifs = [(self.truth(c), b) for c, b in s.elifs or []]
            for _cond, body in s.elifs:
                self.body(body)
            self.body(s.else_body)
            return s
        if isinstance(s, F.WhileStmt):
            s.condition = self.truth(s.condition)
            self.body(s.body)
            self.body(s.else_body)
            return s
        if isinstance(s, F.AssertStmt) and not s.is_comptime:
            s.value, s.msg = self.truth(s.value), self.expr(s.msg)
            return s
        if isinstance(s, F.AugAssignStmt):
            try:
                return self._augmented(s)
            except _Wait:
                return s
        if isinstance(s, F.AssignStmt):
            s.value = self.expr(s.value)
            try:
                return self._store(s, s.target, s.value) or s
            except _Wait:
                return s
        for name in M._node_subtree_fields(s):
            value = getattr(s, name)
            if name in ("body", "else_body", "finally_body"):
                self.body(value)
            elif name in ("handlers", "cases"):
                for part in value or []:
                    if getattr(part, "guard", None) is not None:
                        part.guard = self.truth(part.guard)
                    self.body(part.body)
            elif name == "target":
                self._place(value)
            elif isinstance(value, (list, tuple)) or hasattr(
                    value, "__dataclass_fields__"):
                setattr(s, name, self.expr(value))
        return s

    def _place(self, target):
        """The expressions inside a store's target."""
        if isinstance(target, F.MemberExpr):
            target.obj = self.expr(target.obj)
        elif isinstance(target, F.SubscriptExpr):
            target.obj, target.index = (self.expr(target.obj),
                                        self.expr(target.index))

    def _store(self, s, target, value):
        """`x[k] = v` as the call it is, or None."""
        self._place(target)
        if not isinstance(target, F.SubscriptExpr) or target.attrs is not None:
            return None
        held = self.scope.of(target.obj)
        found = _method(self.unit, held, "__setitem__")
        if not isinstance(held, Obj) or isinstance(target.index, F.SliceExpr):
            return None
        if found is None:
            return None                      # refused where a subscript is
        if self.overridden(held, "__setitem__"):
            return F.ExprStmt(self._derived(target, held, "__setitem__"))
        return F.ExprStmt(self._changing(
            target, held, found, target.obj, *self._indices(target.index),
            value))

    def _changing(self, node, held, found, receiver, *args):
        """A call that can store into its receiver. The word of a one-field
        struct is handed back where the call is planned, before lifting."""
        if self.lifted and not self.unit.framed(held.structs[0]):
            return self.refused(node, [held], (), why="the method changes a "
                                "value whose type is known too late here; "
                                "declare the name's type")
        return self.call(*found, receiver, *args)

    def _augmented(self, s):
        op = s.op[:-1] if s.op.endswith("=") else s.op
        s.value = self.expr(s.value)
        self._place(s.target)
        left, right = self.scope.of(s.target), self.scope.of(s.value)
        if not isinstance(left, Obj) and not isinstance(right, Obj) \
                or op not in M.BINARY_DUNDERS or hasattr(s, "on_the_word"):
            return s
        name = f"__i{M.BINARY_DUNDERS[op]}__"
        found = _method(self.unit, left, name)
        if found is not None:
            if self.overridden(left, name):
                return F.ExprStmt(self._derived(s.target, left, name))
            moved = self.moved
            done = self._changing(s.target, left, found, s.target, s.value)
            if _is_refusal(done) and self.on_the_word(
                    found[0], name, op, s.value,
                    lambda m: M.is_word_update(m, op)):
                self.moved = moved
                s.on_the_word = True
                return s
            return F.ExprStmt(done) if not self.unit.python \
                or _returns_receiver(found[1]) \
                else F.AssignStmt(copy.deepcopy(s.target), done)
        if not _simple(s.target) and not (
                isinstance(s.target, F.SubscriptExpr)
                and _simple(s.target.obj) and _simple(s.target.index)):
            return F.ExprStmt(self.refused(
                s.target, [left, right], (), s.value, why="the target of an "
                "in-place operation on a struct is evaluated twice"))
        node = F.BinaryOp(op, copy.deepcopy(s.target), s.value)
        value = self._binary(node)
        if value is node:
            return s
        out = F.AssignStmt(s.target, value)
        try:
            return self._store(out, s.target, value) or out
        except _Wait:
            return out


def _is_refusal(node) -> bool:
    return isinstance(node, F.CallExpr) and isinstance(
        node.func, F.IdentExpr) and node.func.name == REFUSED


def _returns_receiver(method) -> bool:
    """Whether every way out of `method` hands back its receiver, as an
    `__iadd__` that changes the object does."""
    first = M.function_param_shape(method).fixed[0][0]
    returns = [n.value for n in _own_nodes(method.body)
               if isinstance(n, F.ReturnStmt)]
    return bool(returns) and isinstance(method.body[-1], F.ReturnStmt) and all(
        isinstance(v, F.IdentExpr) and v.name == first for v in returns)


class _Wait(Exception):
    """A refusal before the holder analysis has settled."""


def _handed_none(nodes) -> set:
    """The names of the functions some call passes None to."""
    out = set()
    for node in nodes:
        if isinstance(node, F.CallExpr) and any(
                _is_none(a) for a in
                [*(node.args or ()), *(v for _k, v in node.kwargs or ())]):
            func = node.func
            name = func.name if isinstance(func, F.IdentExpr) else getattr(
                func, "member", None)
            st = name
            out.add("__init__" if st and st[:1].isupper() else name)
    return out


def _has_operators(structs) -> bool:
    return any(not M.is_native_struct(st) for st in structs)


def unit_of(stmts, structs, source_path=None, foreign=None, modules=None,
            skip_compare=(), library=False):
    """`(Unit, [Scope])` of a source's own statements, or None when it has no
    struct whose operations are methods."""
    structs_by_name: dict = {}
    for st in structs:
        structs_by_name.setdefault(st.name, st)
    if not _has_operators(structs_by_name.values()):
        return None
    functions = {s.name: s for s in stmts if isinstance(s, F.FunctionDef)}
    unit = Unit(structs_by_name, functions,
                str(source_path or "").endswith(".py"), foreign, modules,
                skip_compare,
                [s.name for s in stmts if isinstance(s, F.StructDef)])
    unit.handed_none = _handed_none(M.iter_nodes(stmts))
    unit.library = library
    scopes = []

    def enter(body, fn, owner, parent):
        scope = Scope(unit, body, fn, owner, parent)
        if fn is not None:
            unit.scopes[id(fn)] = scope
        scopes.append(scope)
        unit.enter(scope)
        for node in scope.own_nodes():
            if isinstance(node, F.FunctionDef):
                enter(node.body, node, None, scope)
            elif isinstance(node, F.StructDef):
                for m in M.struct_methods(node):
                    enter(m.body, m, node, scope)

    enter(stmts, None, None, None)
    unit.escapes(M.iter_nodes(stmts))
    unit.source = stmts, source_path
    unit.enter_function = lambda fn: enter(fn.body, fn, None, scopes[0])
    return unit, scopes


def lower(*args, **kwargs) -> None:
    """Rewrite the operations in a unit's statements, in place; `unit_of` says
    what it takes."""
    unit, scopes = unit_of(*args, **kwargs) or (None, ())
    for scope in scopes:                 # `Unit.overload` adds to them
        Rewriter(scope, lifted=False).body(scope.body)
    if unit is not None:
        unit.source[0].extend(
            fn for fn in unit._overloads.values() if fn is not None)


def lower_held(functions, structs_by_name, python, frames, words, owners,
               foreign=None, modules=None, skip_compare=(),
               refuse=None, library=False) -> int:
    """Rewrite what the holder analysis can type; how many it rewrote.

    `frames` and `words` give `{name: [struct]}` for a function, by its frames
    and its one-field structs. `refuse` is the `Together` of the last look, when
    an operation on a struct that is still there has no method."""
    if not _has_operators(structs_by_name.values()):
        return 0
    by_name = {fn.name: (fn, owners.get(fn.name)) for fn in functions}
    for st in structs_by_name.values():
        for m in M.struct_methods(st):
            by_name.setdefault(M.method_function_name(st.name, m.name), (m, st))
    unit = Unit(structs_by_name, by_name, python, foreign, modules,
                skip_compare, {st.name for st in owners.values()
                               if st is not None})
    unit.handed_none = _handed_none(
        n for fn in functions for n in M.iter_nodes(fn.body))
    for fn in functions:
        unit.scopes[id(fn)] = Held(unit, fn, owners.get(fn.name), frames(fn),
                                   words(fn))
        unit.enter(unit.scopes[id(fn)])
    unit.library = library
    unit.escapes(n for fn in functions for n in M.iter_nodes(fn.body))
    moved = 0

    def look(fn):
        rewriter = Rewriter(unit.scopes[id(fn)], lifted=True,
                            final=refuse is not None)
        if refuse is not None:
            for node in M.iter_nodes(fn.body):
                if isinstance(node, F.CallExpr) and isinstance(
                        node.func, F.IdentExpr) and node.func.name == REFUSED:
                    raise M.CodegenError(node.why)
        rewriter.body(fn.body)
        return rewriter.moved

    if refuse is not None:
        for fn in refuse.each(functions):
            with refuse:
                moved += look(fn)
        return moved
    for fn in M.each_function(functions):
        moved += look(fn)
    return moved
