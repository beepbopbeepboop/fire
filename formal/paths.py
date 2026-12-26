"""A Python value whose struct is known only while the program runs.

`formal/operators.py` calls the method of the struct an operand holds, so it has
to know the struct. Python source has two places where one name stands for
several of them:

    def pick(x):                 if c:
        if x: ...                    x = Q()
                                 else:
    pick(Q()), pick(R())             x = R()
                                 if x: ...

A function whose undeclared parameter is given structs is copied once for each
struct its calls give it, and those calls name the copy. An imported function's
copy is compiled here, since its library cannot see this file's structs and was
built without them; what its body names is imported beside it.

A name that holds one of several structs, or a struct beside a word, gets a
second name that says which: a number set wherever the first is bound, by the
path that binds it. The number follows the value through copies, lists,
parameters and results. An operation on the value then calls a function that
reads the number and does the operation on the one struct it stands for, or the
word's own when the number names no struct.

All of it is source written into the source, before anything is lowered. What it
cannot follow is left as it was, and `formal/operators.py` refuses it by name.
"""

import copy
import re

import fire_compiler as F

from formal import model as M
from formal import module_variables as MV
from formal import operators as OPS
from formal import told_tests as TT
from formal import truth_only as TRUTH

#: The names written here. None of them is a name a program would spell.
_KIND, _RESULT = "_fire_kind_", "_fire_kind_of_result"
#: A list's per-element kind list (distinct from the scalar top-level kind).
_EKIND = "_fire_ekind_"
#: A list's kind number: truth is its length, not its word. 0 is word/None,
#: 1..N are structs, so a negative sentinel cannot collide.
_LIST_KIND = -1
#: Each round settles what the last one made visible, one level at a time.
_ROUNDS = 64


class _Unknown(Exception):
    """Nothing here says which struct the value is."""


def settle(stmts, structs, source_path, foreign=None, modules=None,
           skip_compare=(), library=False, reload=None) -> None:
    """Rewrite a Python source's `stmts` in place. `reload` reads the imported
    functions again, after a copy has imported what its body names."""
    if not str(source_path or "").endswith(".py"):
        return
    carried = Carried(stmts, source_path)
    carried.bring_own_keys()
    counter = [0]
    known: dict = {}
    for _round in range(_ROUNDS):
        found = OPS.unit_of(stmts, structs, source_path, foreign, modules,
                            skip_compare, library)
        if found is None:
            return
        unit, scopes = found
        unit.homes = carried.beside
        unit.statements_of = carried.statements_of
        imports = len(carried.added)
        look = _Look(unit, scopes, stmts, counter, known, carried)
        if not look.run():
            return
        if len(carried.added) != imports and reload is not None:
            foreign, modules = reload()

def _parsed(text) -> list:
    return F.Parser(F.py_tokenize_named(text, "<paths>")).parse_module()


def _number(value):
    return F.IntLiteral(value)


class _Look:
    """One round over a unit."""

    def __init__(self, unit, scopes, stmts, counter, known, carried):
        self.unit, self.scopes, self.stmts = unit, scopes, stmts
        self.counter, self.known, self.carried = counter, known, carried
        self.numbers = {name: i for i, name in enumerate(unit.structs, 1)}
        self.made: list = []             # functions this round adds
        self.split: dict = {}            # id(statement) -> a choice to spell out
        self.plan: dict = {}             # what the operation in hand needs
        self.wanted: dict = {}           # and what those before it did
        self.stands: dict = {}           # id(operation) -> its function
        self.became: dict = {}           # id(statement) -> what replaced it
        self.owners = {id(scope.fn): scope for scope in scopes
                       if scope.fn is not None}

    def run(self) -> bool:
        if self.copies():
            return True                  # the types of the copies' names first
        answers, self.carried.answers = self.carried.answers, []
        for fn in answers:
            try:
                self.need_result(fn)
            except _Unknown:
                raise M.CodegenError(
                    "which struct an operation answers depends on the path "
                    "taken, and its method does not say") from None
        self.wanted.update(self.plan)
        self.plan = {}
        for scope in self.scopes:
            _Sites(self, scope).body(scope.body)
        for item in self.wanted.values():
            for write in item:
                write()
        for key in self.wanted:
            if key[0] == "answer":
                if key[1] not in self.stands:
                    raise M.CodegenError(
                        "which struct an operation answers depends on the path "
                        "taken, and nothing here can follow it")
                self.carried.answers.append(self.stands[key[1]])
        if any(key[0] == "result" for key in self.wanted) \
                and "module" not in self.known:
            self.known["module"] = None
            self.add([F.AssignStmt(F.IdentExpr(_RESULT), _number(0))])
        # The functions are kept, so that an id stays the one it was.
        self.known.update((key, self.owners.get(key[1]))
                          for key in self.wanted)
        for scope in self.scopes:
            self.spell_out(scope.body)
        self.add(self.made)
        return bool(self.made or self.wanted or self.split)

    def add(self, statements):
        """Put `statements` after the file's docstring and imports."""
        at = 0
        while at < len(self.stmts) and (
                isinstance(self.stmts[at], (F.ImportStmt, F.FromImportStmt))
                or isinstance(self.stmts[at], F.ExprStmt)
                and isinstance(self.stmts[at].value, F.StringLiteral)):
            at += 1
        self.stmts[at:at] = statements

    def fresh(self, stem) -> str:
        self.counter[0] += 1
        return f"_fire_{stem}_{self.counter[0]}"

    # ── a copy of a function for the structs it is given ──

    def copies(self) -> bool:
        """Point each call that gives a struct at the copy made for it."""
        unit, made, copied = self.unit, self.carried.copies, set()
        new, told = [], False
        for scope in self.scopes:
            for node in scope.own_nodes():
                if not isinstance(node, F.CallExpr):
                    continue
                if isinstance(node.func, F.IdentExpr):
                    if scope.bound_anywhere(node.func.name) \
                            and unit.functions.get(node.func.name) is None:
                        continue
                    if hasattr(unit.function(node.func.name), "made_for"):
                        continue
                given = list(unit.given_structs(node, scope, through=True))
                if not given:
                    continue
                fn = given[0][0]
                own = unit.functions.get(fn.name) is fn
                if own and all(self.settled(fn, index, held)
                               for _fn, index, _name, _arg, held in given):
                    continue
                early = not own and self.carried.names_variables(fn, node) \
                    and not self.acts(node, given)
                if early and self.tell(node, given):
                    told = True          # and what is left, the next round
                    continue
                if early and (
                        self.carried.answer(node, fn, given, scope)
                        or self.give_fields(node, fn, given)):
                    told = True
                    continue
                key = id(fn), tuple((index, held.none, *(
                    st.name for st in held.structs))
                    for _fn, index, _name, _arg, held in given)
                if key not in made:
                    # The function is kept with it, so that its id stays its.
                    made[key] = fn, self.copied(fn, own, node, given,
                                                scope)
                    if made[key][1] is not None:
                        new.append(made[key][1])
                if made[key][1] is None and not own \
                        and not self.acts(node, given) \
                        and self.tell(node, given):
                    told = True
                    continue
                if made[key][1] is not None:
                    copied.add(id(fn))
                    for _fn, _index, _name, arg, held in given:
                        unit.mark(arg, held)
                    node.func = F.IdentExpr(made[key][1].name)
        self.add(new)
        if copied and not unit.library:
            self.drop_uncalled(copied)
        return told or bool(copied)

    @staticmethod
    def acts(call, given) -> bool:
        """Whether an argument beside the struct could change what its truth is
        found from: `ask(r, r.more())`."""
        structs = [arg for *_ignored, arg, _held in given]
        others = [a for a in [*call.args, *(v for _k, v in call.kwargs or ())]
                  if not any(a is s for s in structs)]
        return not all(map(OPS._simple, others)) or len(structs) > 1 \
            and not all(map(OPS._simple, structs))

    def tell(self, call, given) -> bool:
        """Give an imported function `1 if x else 0` for each struct `x` it
        asks nothing but the truth of."""
        done = False
        for fn, index, _name, arg, held in given:
            if not self.carried.may_be_told(fn, index, call, held, self.unit):
                continue
            truth = F.TernaryExpr(arg, _number(1), _number(0))
            for i, a in enumerate(call.args):
                if a is arg:
                    call.args[i], done = truth, True
            for i, (key, a) in enumerate(call.kwargs or ()):
                if a is arg:
                    call.kwargs[i], done = (key, truth), True
        return done

    def give_fields(self, call, fn, given) -> bool:
        """Give an imported function a field of each struct, where that is what
        the struct's methods make of all it does with one."""
        library = self.carried.home(*self.carried.called(call))[2]
        fields = [TRUTH.field_asked(fn, name, held, self.unit.structs)
                  if TRUTH.stays(held.structs, self.unit.structs, self.stmts,
                                 library, compared=True)
                  else None for _fn, _index, name, _arg, held in given]
        if None in fields or any(held.structs[0].name not in Carried.bindings(
                self.stmts) for *_ignored, held in given):
            return False
        for (_fn, _index, _name, arg, held), field in zip(given, fields):
            # A field is read through a name that declares its struct.
            key = held.structs[0].name, field
            if key not in self.carried.readers:
                self.carried.readers[key] = reader = self.fresh(field)
                self.add([F.FunctionDef(reader, [("held", key[0])], None, [
                    F.ReturnStmt(F.MemberExpr(F.IdentExpr("held"), field))])])
            read = F.CallExpr(F.IdentExpr(self.carried.readers[key]), [arg])
            call.args[:] = [read if a is arg else a for a in call.args]
            call.kwargs = [(k, read if a is arg else a)
                           for k, a in call.kwargs or ()]
        return True

    def settled(self, fn, index, held) -> bool:
        """Whether every call of `fn` gives it this type already."""
        same = self.unit.handed(fn.name, index)
        return isinstance(same, OPS.Obj) and same.none == held.none \
            and {s.name for s in same.structs} == {s.name for s in held.structs}

    def copied(self, fn, own, call, given, scope):
        if getattr(fn, "decorators", None) or any(
                key[1] == id(fn) for key in self.known if key != "module"):
            return None
        out = M.copy_nodes([fn])[0]
        if not own:
            acts = self.acts(call, given)
            if not (acts and self.carried.names_variables(fn, call)
                    and self.carried.passes(out, fn, call, given)) \
                    and not self.carried.asks(out, fn, call, given, scope) \
                    and not self.carried.bring(out, fn, call) \
                    and not (acts and self.carried.passes(
                        out, fn, call, given)):
                return None
        out.name = self.fresh(fn.name + "_for_" + "_".join(
            st.name for *_ignored, held in given for st in held.structs))
        out.made_for = fn.name
        return out

    def drop_uncalled(self, copied):
        """Remove the functions no name reaches now that their calls name a
        copy: a body nothing calls is compiled without a type to read."""
        named = {n.name for n in M.iter_nodes(self.stmts)
                 if isinstance(n, F.IdentExpr)}
        self.stmts[:] = [s for s in self.stmts if not (
            isinstance(s, F.FunctionDef) and id(s) in copied
            and s.name not in named)]

    # ── which struct a value is ──

    def kind(self, scope, node):
        """An expression for the number of the struct `node` holds, read after
        `node` is evaluated; 0 is None or a word, -1 is a list/tuple."""
        held = scope._held(node) if isinstance(node, F.AugAssignStmt) \
            else scope.of(node)
        if held is OPS.NONE or held is OPS.WORD:
            return _number(0)
        if isinstance(held, OPS.Items):
            return _number(_LIST_KIND)
        if isinstance(held, OPS.Tuple):
            return _number(_LIST_KIND)
        elif isinstance(held, OPS.Mixed):
            pass                    # a name's number is kept beside it below
        elif not isinstance(held, OPS.Obj):
            raise _Unknown
        elif len(held.structs) == 1 and not held.none:
            st = held.structs[0]
            if not held.exact and M.struct_derived_names(
                    self.unit.structs.values(), st.name):
                raise _Unknown
            return _number(self.numbers[st.name])
        if isinstance(node, F.IdentExpr):
            self.need_name(scope.home(node.name), node.name)
            return F.IdentExpr(_KIND + node.name)
        if isinstance(node, F.MemberExpr):
            return self.need_field(scope, node)
        if isinstance(node, F.SubscriptExpr) and OPS._simple(node.index) \
                and isinstance(scope.of(node.obj), OPS.Items):
            return F.SubscriptExpr(self._list_kinds(scope, node.obj),
                                   copy.deepcopy(node.index))
        if isinstance(node, F.CallExpr) and isinstance(node.func, F.IdentExpr) \
                and not isinstance(held, OPS.Items):
            fn = self.unit.functions.get(node.func.name)
            if fn is not None and self.top_level(scope, node.func.name):
                self.need_result(fn)
                return F.IdentExpr(_RESULT)
        if self.chooses(scope, node):
            # The call that will stand for it leaves the number, as any
            # function does.
            self.plan["answer", id(node)] = []
            return F.IdentExpr(_RESULT)
        raise _Unknown

    def _list_kinds(self, scope, node):
        """The per-element kind structure of a list value, for indexing."""
        if isinstance(node, OPS._LISTS):
            return F.ListExpr([self.kind(scope, e) for e in node.elements])
        if isinstance(node, F.IdentExpr):
            self.need_name(scope.home(node.name), node.name)
            return F.IdentExpr(_EKIND + node.name)
        if isinstance(node, F.SubscriptExpr) and OPS._simple(node.index) \
                and isinstance(scope.of(node.obj), OPS.Items):
            return F.SubscriptExpr(self._list_kinds(scope, node.obj),
                                   copy.deepcopy(node.index))
        raise _Unknown

    def chooses(self, scope, node) -> bool:
        """Whether `node` is an operation `_Sites` writes as a call."""
        op = getattr(node, "op", None)
        if isinstance(node, F.AugAssignStmt):
            return self.method_chooses(scope.of(node.target), _in_place(op))
        return isinstance(node, F.BinaryOp) and op in M.BINARY_DUNDERS \
            and isinstance(OPS.decide(self.unit, op, scope.of(node.left),
                                      scope.of(node.right)), str)

    def top_level(self, scope, name) -> bool:
        home = scope.home(name)
        return home is not None and home.parent is None

    def need(self, key, find):
        """Plan `find()`, the writes that keep one number, unless it is kept."""
        if key in self.known or key in self.wanted or key in self.plan:
            return
        self.plan[key] = writes = []
        find(writes)

    def need_name(self, scope, name):
        if scope is None:
            raise _Unknown
        self.need(("name", id(scope.fn), name),
                  lambda writes: self.name_writes(scope, name, writes))

    def need_field(self, scope, node):
        """Keep a number beside `<var>.<field>` for the value it holds.

        Only a field of a variable whose struct is known from a construction
        can be followed: its number is set by the construction's argument for
        the parameter `__init__` stores there, and by every store the variable
        itself makes to the field. Anything that could change the field
        through another name or expression is the unknown direction and leaves
        the operation as it was."""
        obj = node.obj
        if not isinstance(obj, F.IdentExpr):
            raise _Unknown
        base = obj.name
        home = scope.home(base)
        if home is None or base in home.params:
            raise _Unknown
        held = scope.of(obj)
        if not isinstance(held, OPS.Obj) or len(held.structs) != 1 \
                or held.none:
            raise _Unknown
        st = held.structs[0]
        if M.init_field_parameter(st, node.member) is None \
                or node.member in M.struct_fields_written_outside_init(st) \
                or node.member in self.unit.unsupported_field_stores:
            raise _Unknown
        places = self.field_places(home, base)
        if not self.field_stores_are_ours(places, base, node.member, st):
            raise _Unknown
        var_key = ("fieldvar", id(home), base, node.member)
        name = self.known.get(var_key)
        if name is None:
            name = self.fresh("kind_" + base + "_" + node.member)
            self.known[var_key] = name
        self.need(("field", id(home.fn), base, node.member),
                  lambda writes: self.field_writes(
                      home, base, node.member, st, name, writes))
        return F.IdentExpr(name)

    def field_places(self, home, base):
        """The scopes whose statements bind `base`: its home and any function
        that declares `global base` and assigns it."""
        places = [home]
        for how in home._bound.get(base, ()):
            if isinstance(how, tuple) and how[0] == "soft" \
                    and all(p is not how[1] for p in places):
                places.append(how[1])
        return places

    def field_stores_are_ours(self, places, base, member, st):
        """Whether every store to `<st>.<member>` in the unit is one this
        variable's own statements make (or `__init__`'s parameter store, which
        the construction's argument already accounts for)."""
        for scope, node in self.unit.field_stores.get(member, ()):
            if getattr(scope.owner, "name", None) == st.name \
                    and scope.fn is not None \
                    and scope.fn.name == "__init__":
                continue
            target = node.target
            obj = target.obj if isinstance(target, F.MemberExpr) else None
            if isinstance(obj, F.IdentExpr) and obj.name == base \
                    and any(scope is place for place in places):
                continue
            held = scope.of(obj) if obj is not None else None
            if isinstance(held, OPS.Obj) and not any(
                    s.name == st.name for s in held.structs):
                continue
            return False
        return True

    def field_writes(self, home, base, member, st, kept, writes):
        """The writes that keep `kept`, the number of `<base>.<member>`."""
        places = self.field_places(home, base)
        bound = len(home._bound.get(base, ()))
        seen = 0
        for place in places:
            for node in place.own_nodes():
                if isinstance(node, F.AssignStmt) \
                        and _names(node.target, base):
                    seen += 1
                    if not isinstance(node.value, F.CallExpr) \
                            or not isinstance(node.value.func, F.IdentExpr) \
                            or self.unit.structs.get(
                                node.value.func.name) is not st \
                            or place.bound_anywhere(node.value.func.name):
                        raise _Unknown
                    arg = M.init_field_argument(st, member, node.value)
                    if arg is None:
                        raise _Unknown
                    number = self.kind(place, arg)
                    writes.append(lambda place=place, node=node, number=number:
                                  self.after(place.body, node, F.AssignStmt(
                                      F.IdentExpr(kept), number)))
                elif isinstance(node, F.AssignStmt) \
                        and isinstance(node.target, F.MemberExpr) \
                        and _names(node.target.obj, base) \
                        and node.target.member == member:
                    number = self.kind(place, node.value)
                    writes.append(lambda place=place, node=node, number=number:
                                  self.after(place.body, node, F.AssignStmt(
                                      F.IdentExpr(kept), number)))
                elif isinstance(node, F.AugAssignStmt) \
                        and isinstance(node.target, F.MemberExpr) \
                        and _names(node.target.obj, base) \
                        and node.target.member == member:
                    raise _Unknown
            if place is not home:
                writes.append(lambda body=place.body: body.insert(
                    0, F.GlobalStmt([kept])))
        if seen != bound:
            raise _Unknown

    def postpone(self, stmt, node):
        """Have `stmt` spelled out for `node`, and the operation wait for it."""
        self.split[id(stmt)] = node
        self.waits = True

    def value_kind(self, scope, stmt, value):
        """`kind` of what `stmt` binds; a choice is spelled out as an `if`
        first, and the operation waits for the next round."""
        if isinstance(value, F.TernaryExpr) or isinstance(value, F.BinaryOp) \
                and value.op in ("and", "or"):
            self.postpone(stmt, stmt)
            return _number(0)
        return self.kind(scope, value)

    def name_writes(self, scope, name, writes):
        kept = _KIND + name
        places = [scope]
        for how in scope._bound[name]:
            if isinstance(how, tuple) and how[0] == "soft" \
                    and all(p is not how[1] for p in places):
                places.append(how[1])
        if len(places) > 1 and all(
                isinstance(how, tuple) and how[1] is not scope
                for how in scope._bound[name]):
            raise _Unknown               # nothing binds it in the module

        if isinstance(scope.name(name), OPS.Items):
            self.check_list(scope, name)
            for other in sorted(scope.aliases(name) - {name}):
                if isinstance(scope.name(other), OPS.Items):
                    self.need_name(scope, other)
        bound = 0
        if name in scope.params:
            bound += self.parameter_writes(scope, name, writes)
        for place in places:
            bound += self.place_writes(place, name, kept, writes)
            if place is not scope:       # a function that says `global`
                writes.append(lambda body=place.body: body.insert(
                    0, F.GlobalStmt([kept])))
                if isinstance(scope.name(name), OPS.Items):
                    ek = _EKIND + name
                    writes.append(lambda body=place.body, ek=ek: body.insert(
                        0, F.GlobalStmt([ek])))
        if bound != len(scope._bound[name]):
            raise _Unknown               # something else binds it too

    def place_writes(self, scope, name, kept, writes) -> int:
        """The writes for the statements of `scope` that bind `name`."""
        elem_kept = _EKIND + name

        def follow(stmt, value):
            number = self.value_kind(scope, stmt, value)
            writes.append(lambda: self.after(
                scope.body, stmt, F.AssignStmt(F.IdentExpr(kept), number)))
            if isinstance(scope.of(value), OPS.Items):
                try:
                    elem_number = self._list_kinds(scope, value)
                except _Unknown:
                    elem_number = None
                if elem_number is not None:
                    writes.append(lambda en=elem_number: self.after(
                        scope.body, stmt, F.AssignStmt(
                            F.IdentExpr(elem_kept), en)))

        bound = 0
        for node in scope.own_nodes():
            if isinstance(node, F.VarDecl) and node.name == name:
                if node.value is None:
                    raise _Unknown
                bound += 1 + (node.type_ann is not None
                              and OPS._is_none(node.value))
                follow(node, node.value)
            elif isinstance(node, F.AssignStmt) and _names(node.target, name):
                bound += 1
                follow(node, node.value)
            elif isinstance(node, F.AssignStmt) \
                    and OPS.unpacks(node.target, node.value) \
                    and any(_names(t, name) for t in node.target.elements):
                bound += sum(_names(t, name) for t in node.target.elements)
                self.postpone(node, node)
            elif isinstance(node, F.MultiAssignStmt):
                hits = sum(_names(t, name) for t in node.targets)
                if hits:
                    if not all(isinstance(t, F.IdentExpr)
                               for t in node.targets):
                        raise _Unknown
                    bound += hits
                    self.postpone(node, node)
            elif isinstance(node, F.AugAssignStmt) \
                    and _names(node.target, name):
                bound += 1
                if isinstance(scope.name(name), OPS.Items):
                    self.list_aug_writes(scope, node, name, writes)
                else:
                    follow(node, node)
            elif isinstance(node, F.Generator) and _names(node.target, name):
                bound += 1
                self.indexed(scope, node)
            elif isinstance(node, F.ForStmt) and _names(node.target, name):
                bound += 1
                self.loop_writes(scope, node, kept, writes)
            else:
                stored, value = OPS.stored_item(node)
                if stored == name:
                    self.stored_writes(scope, node, name, value, writes)
        return bound

    def loop_writes(self, scope, loop, kept, writes):
        """`for x in xs:` reads the numbers of `xs` in step."""
        if loop.is_async:
            raise _Unknown
        numbers = self.kind(scope, OPS.as_list(loop.iterable))
        at = self.fresh("at")
        first = [F.AssignStmt(F.IdentExpr(at), _number(0))]
        kinds = numbers.name if isinstance(numbers, F.IdentExpr) else None
        if kinds is None or any(
                isinstance(n, F.AssignStmt)
                and _names(n.target, loop.iterable.name)
                for n in M.iter_nodes(loop.body)):
            kinds = self.fresh("kinds")
            first.append(F.AssignStmt(F.IdentExpr(kinds), numbers))

        def write():
            self.before(scope.body, loop, first)
            loop.body[:0] = [
                F.AssignStmt(F.IdentExpr(kept), F.SubscriptExpr(
                    F.IdentExpr(kinds), F.IdentExpr(at))),
                F.AssignStmt(F.IdentExpr(at), F.BinaryOp(
                    "+", F.IdentExpr(at), _number(1)))]
        writes.append(write)

    def indexed(self, scope, loop):
        """`[f(x) for x in xs]` reads `xs` by index first, since a number has
        nowhere to be kept inside it. The operation waits for that."""
        loop.iterable = OPS.as_list(loop.iterable)
        self.kind(scope, loop.iterable)
        for stmts in _statement_lists(scope.body):
            for stmt in stmts:
                if isinstance(stmt, (F.AssignStmt, F.VarDecl, F.ReturnStmt,
                                     F.ExprStmt)):
                    for node in M.iter_nodes(stmt):
                        if isinstance(node, F.Comprehension) \
                                and node.generators[0] is loop:
                            self.postpone(stmt, node)
                            return
        raise _Unknown

    def by_index(self, stmt, node) -> list:
        """What replaces `stmt`, with the first loop of `node` over an index."""
        loop, before = node.generators[0], []
        if not isinstance(loop.iterable, F.IdentExpr):
            name = self.fresh("held")
            before = [F.AssignStmt(F.IdentExpr(name), loop.iterable)]
            loop.iterable = F.IdentExpr(name)
        items, at, old = loop.iterable, self.fresh("at"), loop.target
        read = F.SubscriptExpr(copy.deepcopy(items), F.IdentExpr(at))
        loop.target = at
        loop.iterable = F.CallExpr(F.IdentExpr("range"), [F.CallExpr(
            F.IdentExpr("len"), [items], [])], [])
        kept, node.generators = node.generators, [F.Generator(
            g.target, g.iterable if g is not loop else _number(0),
            g.conditions) for g in node.generators]
        _swap(node, {str(old): read})
        for g, changed in zip(kept, node.generators):
            g.conditions = changed.conditions
            if g is not loop:
                g.iterable = changed.iterable
        node.generators = kept
        return [*before, stmt]

    def stored_writes(self, scope, node, name, value, writes):
        """`xs.append(v)` and `xs[i] = v`, done to the numbers as well."""
        if isinstance(value, tuple):
            raise _Unknown
        number = self.kind(scope, value)
        elem_kept = _EKIND + name
        if isinstance(node, F.AssignStmt):
            if not OPS._simple(node.target.index):
                raise _Unknown
            done, stmt = F.AssignStmt(F.SubscriptExpr(
                F.IdentExpr(elem_kept), copy.deepcopy(node.target.index)),
                number), node
        else:
            stmt = next((s for s in scope.own_nodes() if isinstance(
                s, F.ExprStmt) and s.value is node), None)
            if stmt is None or node.func.member != "append":
                raise _Unknown
            done = F.ExprStmt(F.CallExpr(F.MemberExpr(
                F.IdentExpr(elem_kept), "append"), [number], []))
        writes.append(lambda: self.after(scope.body, stmt, done))

    def list_aug_writes(self, scope, node, name, writes):
        """`xs += v` on a list appends the kinds `v` holds to the list's kinds.

        `v` must be a list whose kinds are already written (a display or a list
        name); anything else is left for the unknown direction."""
        if node.op != "+=" or not isinstance(scope.of(node.value), OPS.Items):
            raise _Unknown
        elem_kept = _EKIND + name
        added = self._list_kinds(scope, node.value)
        writes.append(lambda: self.after(scope.body, node, F.AssignStmt(
            F.IdentExpr(elem_kept), F.BinaryOp(
                "+", F.IdentExpr(elem_kept), added))))

    def check_list(self, scope, name):
        """The numbers of a list are right while every change to it is seen: it
        is read, stored into, or given to a function here that does the same.
        An alias of the list is the same list, so its uses are asked the same
        way."""
        group = scope.aliases(name)
        seen, own = 0, 0
        for node in M.iter_nodes(scope.body):
            own += isinstance(node, F.IdentExpr) and node.name in group
        for node in scope.own_nodes():
            if isinstance(node, F.AssignStmt) \
                    and _any_name(node.target, group):
                seen += 1
                if _any_name(node.value, group):
                    seen += 1                  # `ys = xs` reads it too
            elif isinstance(node, F.AugAssignStmt) \
                    and _any_name(node.target, group):
                seen += 1
                if _any_name(node.value, group):
                    seen += 1                  # `xs += xs` reads it too
            elif isinstance(node, F.AugAssignStmt) \
                    and _any_name(node.value, group):
                seen += 1                      # `xs += ys` reads `ys`
            elif isinstance(node, (F.ForStmt, F.Generator)) \
                    and _any_name(node.iterable, group):
                seen += 1
            elif isinstance(node, F.SubscriptExpr) \
                    and _any_name(node.obj, group) \
                    and not isinstance(node.index, F.SliceExpr):
                seen += 1
            elif isinstance(node, F.CallExpr):
                if OPS.stored_item(node)[0] in group:
                    seen += 1
                for index, arg in enumerate(node.args):
                    if not _any_name(arg, group) \
                            or not isinstance(node.func, F.IdentExpr):
                        continue
                    if node.func.name in ("len", "print"):
                        seen += 1
                        continue
                    fn = self.unit.functions.get(node.func.name)
                    names = M.function_param_shape(fn).fixed if fn is not None \
                        and self.top_level(scope, node.func.name) else ()
                    if index < len(names):
                        self.need_name(self.owners[id(fn)], names[index][0])
                        seen += 1
        if seen != own:
            raise _Unknown

    def parameter_writes(self, scope, name, writes) -> int:
        """A parameter's number is one more parameter, given by every call."""
        fn, unit = scope.fn, self.unit
        shape = M.function_param_shape(fn)
        index = [n for n, _ann in shape.fixed].index(name) \
            if name in [n for n, _ann in shape.fixed] else None
        calls = unit.calls.get(fn.name)
        if index is None or shape.vararg or shape.kwarg \
                or unit.library and not hasattr(fn, "made_for") \
                or calls is None or unit.functions.get(fn.name) is not fn \
                or scope.owner is not None or fn.kwonly:
            raise _Unknown
        given = []
        for at, call in calls:
            arg = OPS._argument(call, index, fn)
            if arg is None:
                raise _Unknown
            given.append((call, self.kind(at, arg)))

        def write():
            fn.params.append((_KIND + name, None))
            for call, number in given:
                call.kwargs = [*(call.kwargs or ()), (_KIND + name, number)]
        writes.append(write)
        # An undeclared one is bound by its default as well.
        return 1 + (shape.fixed[index][1] is None
                    and name in (fn.param_defaults or {}))

    def need_result(self, fn):
        self.need(("result", id(fn)),
                  lambda writes: self.result_writes(fn, writes))

    def result_writes(self, fn, writes):
        """`fn` leaves the number of what it returns where its caller reads it
        first thing."""
        scope = self.owners[id(fn)]
        if getattr(fn, "is_async", False) or any(isinstance(
                n, (F.YieldExpr, F.YieldFromExpr)) for n in scope.own_nodes()):
            raise _Unknown

        def leave(number):
            return F.AssignStmt(F.IdentExpr(_RESULT), number)

        for node in scope.own_nodes():
            if not isinstance(node, F.ReturnStmt):
                continue
            if node.value is None:
                writes.append(lambda node=node: self.before(
                    scope.body, node, [leave(_number(0))]))
                continue
            number = self.value_kind(scope, node, node.value)
            if isinstance(number, F.IdentExpr) and number.name == _RESULT:
                continue                 # what it returns left it there

            def write(node=node, number=number):
                first = []
                if not isinstance(node.value, F.IdentExpr):
                    held = self.fresh("held")
                    first = [F.AssignStmt(F.IdentExpr(held), node.value)]
                    node.value = F.IdentExpr(held)
                self.before(scope.body, node, [*first, leave(number)])
            writes.append(write)

        def ends():
            if not fn.body or not isinstance(fn.body[-1], F.ReturnStmt):
                fn.body.append(leave(_number(0)))
            fn.body.insert(0, F.GlobalStmt([_RESULT]))
        writes.append(ends)

    # ── writing statements ──

    def place(self, body, stmt):
        """`(list, index)` of `stmt` in the statements under `body`."""
        for node_list in _statement_lists(body):
            for at, s in enumerate(node_list):
                if s is stmt:
                    return node_list, at
        raise _Unknown

    def after(self, body, stmt, new):
        where, at = self.place(body, self.became.get(id(stmt), stmt))
        where.insert(at + 1, new)

    def before(self, body, stmt, new):
        where, at = self.place(body, stmt)
        where[at:at] = new

    def spell_out(self, body):
        """`x = a if c else b` as the `if` statement it is, `x = a or b` as one
        on `a`, and `x = y = a` as two assignments."""
        for node_list in _statement_lists(body):
            for at in reversed(range(len(node_list))):
                stmt = node_list[at]
                if id(stmt) not in self.split:
                    continue
                asked = self.split[id(stmt)]
                if isinstance(asked, F.Comprehension):
                    node_list[at:at + 1] = self.by_index(stmt, asked)
                    continue
                value = stmt.value
                if OPS.unpacks(getattr(stmt, "target", None), value):
                    # Every value is found before a name is bound.
                    held = [self.fresh("held") for _ in value.elements]
                    node_list[at:at + 1] = [
                        F.AssignStmt(F.IdentExpr(h), v)
                        for h, v in zip(held, value.elements)] + [
                        F.AssignStmt(t, F.IdentExpr(h))
                        for h, t in zip(held, stmt.target.elements)]
                    continue
                if isinstance(stmt, F.MultiAssignStmt):
                    node_list[at:at + 1] = [
                        F.AssignStmt(t, value if i == 0 else copy.copy(
                            stmt.targets[0])) for i, t in
                        enumerate(stmt.targets)]
                    continue

                def bind(node):
                    out = copy.copy(stmt)
                    out.value = node
                    return out
                if isinstance(value, F.TernaryExpr):
                    node_list[at:at + 1] = [F.IfStmt(
                        value.condition, [bind(value.then_val)], [],
                        [bind(value.else_val)])]
                    continue
                first = value.left
                if not isinstance(first, F.IdentExpr):
                    first = F.IdentExpr(self.fresh("held"))
                arms = [bind(copy.copy(first)), bind(value.right)]
                if value.op == "and":
                    arms.reverse()
                node_list[at:at + 1] = [
                    *([F.AssignStmt(copy.copy(first), value.left)]
                      if first is not value.left else ()),
                    F.IfStmt(copy.copy(first), [arms[0]], [], [arms[1]])]

    # ── doing an operation on the struct it turns out to be ──

    def chosen(self, scope, text, operands, methods=(), truth=False,
               node=None):
        """A call that does `text` on `operands`, by the struct each one is; or
        None. `text` spells them `{0}`, `{1}`, and `methods` answer it."""
        held = [scope.of(o) for o in operands]
        mixed = [(isinstance(h, OPS.Obj) and (
            len(h.structs) > 1 or truth and h.none))
            or isinstance(h, OPS.Mixed) for h in held]
        self.plan, self.waits = {}, False
        split = dict(self.split)
        try:
            numbers = [self.kind(scope, o) if m else None
                       for o, m in zip(operands, mixed)]
        except _Unknown:
            self.plan, self.split = {}, split
            return None
        if self.waits:
            self.plan = {}
            return None                  # the next round has the numbers
        self.wanted.update(self.plan)
        self.plan = {}
        name = self.fresh("on")
        names = [f"a{i}" for i in range(len(operands))]
        tail = " -> bool" if truth else self.answer_type(held, methods)
        params = [p for i, m in enumerate(mixed)
                  for p in ([names[i], f"k{i}"] if m else [names[i]])]
        lines = [f"def {name}({', '.join(params)}){tail}:"]
        leaves = []

        def choose(at, picked):
            while at < len(mixed) and not mixed[at]:
                at += 1
            if at == len(mixed):
                leaf = f"{name}_{len(leaves)}"
                leaves.append((leaf, dict(picked)))
                lines.append("    " * (len(picked) + 1)
                             + f"return {leaf}({', '.join(names)})")
                return
            h = held[at]
            for st in h.structs:
                lines.append("    " * (len(picked) + 1)
                             + f"if k{at} == {self.numbers[st.name]}:")
                choose(at + 1, {**picked, at: st})
            if isinstance(h, OPS.Mixed) and h.lists:
                lines.append("    " * (len(picked) + 1)
                             + f"if k{at} == {_LIST_KIND}:")
                choose(at + 1, {**picked, at: _LIST_KIND})
        choose(0, {})
        if truth:
            # What the numbers do not name is a word or None, whose truth is
            # whether it is 0 — None's word is 0 too.
            lines.append("    return %s != 0" % names[0]
                         if any(isinstance(h, OPS.Mixed) for h in held)
                         else "    return False")
        else:
            # None is false, and has no other operation.
            lines.append("    raise TypeError('unsupported operand type')")
        for leaf, picked in leaves:
            typed = []
            list_pick = False
            for i, n in enumerate(names):
                picked_i = picked.get(i)
                if picked_i is _LIST_KIND:
                    typed.append(f"{n}: list")
                    list_pick = True
                elif picked_i is not None:
                    typed.append(f"{n}: {picked_i.name}")
                else:
                    typed.append(n)
            if truth and list_pick:
                body = "return len({0}) != 0".format(*names)
            else:
                body = text.format(*names)
            lines += [f"def {leaf}({', '.join(typed)}){tail}:",
                      *("    " + line for line in body.splitlines())]
        made = _parsed("\n".join(lines) + "\n")
        calls = {n.func.name: n for n in M.iter_nodes(made[0].body)
                 if isinstance(n, F.CallExpr)
                 and isinstance(n.func, F.IdentExpr)}
        for (leaf, picked), fn in zip(leaves, made[1:]):
            fn.holds_exactly = {names[i]: st for i, st in picked.items()
                                if st is not _LIST_KIND}
            for i, st in picked.items():
                if st is not _LIST_KIND and self.unit.framed(st):
                    calls[leaf].args[i].frame_of = st.name
        for fn in made:
            fn.made_for = name
        self.made.extend(made)
        self.stands[id(node)] = made[0]
        args = [a for o, n in zip(operands, numbers)
                for a in ([o] if n is None else [o, n])]
        return F.CallExpr(F.IdentExpr(name), args, [])

    def answer_type(self, held, names) -> str:
        """The return annotation the methods agree on, when it is a word's."""
        said = {M.answer_kind(found[1])
                for h in held if isinstance(h, OPS.Obj) for st in h.structs
                for found in [self.first_method(st, names)]
                if found is not None}
        return f" -> {said.pop()}" if len(said) == 1 and said <= {
            "bool", "int", "float", "str"} else ""

    def first_method(self, st, names):
        for name in names:
            found = M.dunder_owner(st, name, self.unit.structs)
            if found is not None:
                return found
        return None

    # ── which operations have to choose ──

    def truth_chooses(self, held) -> bool:
        """Whether `if x:` is another test for each thing `x` can be."""
        if isinstance(held, OPS.Mixed):
            # A list's truth is its length, not its word. The struct side asks
            # its method, or is true without one; the word side asks whether it
            # is 0. Another test unless every struct's truth is the word's own.
            if held.lists:
                return True
            found = [M.truth_method(st, self.unit.structs)
                     for st in held.structs]
            return any(f is None or self.unit.framed(st)
                       or not M.is_word_truth(f[1], False)
                       for st, f in zip(held.structs, found))
        if not isinstance(held, OPS.Obj):
            return False
        found = [M.truth_method(st, self.unit.structs) for st in held.structs]
        first = found[0]
        if any((f and f[1]) is not (first and first[1]) for f in found):
            return True
        # One struct or None, which one field's word does not tell apart.
        return held.none and not all(map(self.unit.framed, held.structs)) \
            and (first is None or not M.is_word_truth(first[1], False)
                 and M.truth_at_zero(first[1]) is not False)

    def method_chooses(self, held, names) -> bool:
        """Whether the structs of `held` answer `names` with several methods."""
        if not isinstance(held, OPS.Obj) or len(held.structs) < 2:
            return False
        found = [self.first_method(st, names) for st in held.structs]
        return any(found) and any(
            (f and f[1]) is not (found[0] and found[0][1]) for f in found)


class _Sites:
    """Finds the operations of one scope that have to choose, innermost first,
    and has `look` write each one."""

    def __init__(self, look, scope):
        self.look, self.scope = look, scope

    def of(self, node):
        return self.scope.of(node)

    def truth(self, node):
        if isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
            node.left, node.right = self.truth(node.left), self.truth(node.right)
            return node
        node = self.expr(node)
        if not self.look.truth_chooses(self.of(node)):
            return node
        if isinstance(node, F.TernaryExpr):
            node.then_val = self.truth(node.then_val)
            node.else_val = self.truth(node.else_val)
            return node
        return self.look.chosen(
            self.scope, "return True if {0} else False", [node],
            truth=True) or node

    def expr(self, node):
        if isinstance(node, list):
            node[:] = [self.expr(n) for n in node]
            return node
        if isinstance(node, tuple):
            return tuple(self.expr(n) for n in node)
        if not hasattr(node, "__dataclass_fields__") \
                or isinstance(node, (F.FunctionDef, F.StructDef, F.LambdaExpr)):
            return node
        if isinstance(node, F.UnaryOp) and node.op == "not":
            node.operand = self.truth(node.operand)
            return node
        if isinstance(node, F.TernaryExpr):
            node.condition = self.truth(node.condition)
            node.then_val = self.expr(node.then_val)
            node.else_val = self.expr(node.else_val)
            return node
        if isinstance(node, F.Generator):
            node.iterable = self.expr(node.iterable)
            node.conditions = [self.truth(c) for c in node.conditions or []]
            return node
        for name in M._node_subtree_fields(node):
            value = getattr(node, name)
            if isinstance(value, (list, tuple)) or hasattr(
                    value, "__dataclass_fields__"):
                setattr(node, name, self.expr(value))
        return self.operation(node) or node

    def operation(self, node):
        look, chosen = self.look, self.look.chosen
        if isinstance(node, F.BinaryOp):
            left, right = self.of(node.left), self.of(node.right)
            if node.op in ("in", "not in"):
                if not look.method_chooses(right, ("__contains__",)):
                    return None
                out = chosen(self.scope, "return {0} in {1}",
                             [node.left, node.right], ("__contains__",))
                return F.UnaryOp("not", out) if out is not None \
                    and node.op == "not in" else out
            if node.op in ("and", "or"):
                return self.choice(node, left)
            names = M.COMPARE_DUNDERS.get(node.op) or tuple(
                f"__{r}{M.BINARY_DUNDERS.get(node.op)}__" for r in ("", "r"))
            if node.op in ("==", "!=") or not (
                    node.op in M.COMPARE_DUNDERS or node.op in M.BINARY_DUNDERS) \
                    or not any(isinstance(h, OPS.Obj) and len(h.structs) > 1
                               for h in (left, right)) \
                    or not isinstance(OPS.decide(look.unit, node.op, left,
                                                 right), str):
                return None
            return chosen(self.scope, f"return {{0}} {node.op} {{1}}",
                          [node.left, node.right], names, node=node)
        if isinstance(node, F.UnaryOp):
            name = M.UNARY_DUNDERS.get(node.op)
            return chosen(self.scope, f"return {node.op}{{0}}", [node.operand],
                          (name,)) if name is not None and look.method_chooses(
                self.of(node.operand), (name,)) else None
        if isinstance(node, F.SubscriptExpr):
            return chosen(self.scope, "return {0}[{1}]", [node.obj, node.index],
                          ("__getitem__",)) if node.attrs is None \
                and not isinstance(node.index, F.SliceExpr) \
                and look.method_chooses(self.of(node.obj), ("__getitem__",)) \
                else None
        if isinstance(node, F.CallExpr) and isinstance(node.func, F.IdentExpr) \
                and not self.scope.bound_anywhere(node.func.name) \
                and node.func.name not in look.unit.functions:
            return self.builtin(node)
        return None

    def builtin(self, node):
        name = node.func.name
        if name == "print":
            node.args = [self.done(a, "str", M.PRINT_DUNDERS) or a
                         for a in node.args]
            return None
        if len(node.args) != 1 or node.kwargs:
            return None
        if name == "bool":
            asked = self.truth(node.args[0])
            return asked if asked is not node.args[0] else None
        return self.done(node.args[0], name, M.BUILTIN_DUNDERS.get(name) or ())

    def done(self, arg, name, methods):
        if not self.look.method_chooses(self.of(arg), methods):
            return None
        return self.look.chosen(self.scope, f"return {name}({{0}})", [arg],
                                methods)

    def choice(self, node, left):
        """`a or b` as a value: one of its operands, chosen by `a`'s truth."""
        if not self.look.truth_chooses(left) or not OPS._simple(node.left):
            return None
        test = self.truth(copy.deepcopy(node.left))
        if not isinstance(test, F.CallExpr):
            return None
        a, b = node.left, node.right
        return F.TernaryExpr(test, a, b) if node.op == "or" \
            else F.TernaryExpr(test, b, a)

    def body(self, stmts):
        if isinstance(stmts, list):
            stmts[:] = [self.stmt(s) for s in stmts]

    def stmt(self, s):
        if isinstance(s, (F.FunctionDef, F.StructDef)):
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
            s.value = self.expr(s.value)
            return self.in_place(s) or s
        for name in M._node_subtree_fields(s):
            value = getattr(s, name)
            if name in ("body", "else_body", "finally_body"):
                self.body(value)
            elif name in ("handlers", "cases"):
                for part in value or []:
                    if getattr(part, "guard", None) is not None:
                        part.guard = self.truth(part.guard)
                    self.body(part.body)
            elif isinstance(value, (list, tuple)) or hasattr(
                    value, "__dataclass_fields__"):
                setattr(s, name, self.expr(value))
        return s

    def in_place(self, s):
        """`x += v` as `x = x + v`, or as the `__iadd__` some of them have."""
        op = s.op[:-1] if s.op.endswith("=") else s.op
        held = self.of(s.target)
        if not isinstance(s.target, F.IdentExpr) or op not in M.BINARY_DUNDERS:
            return None
        names = _in_place(op)
        if not self.look.method_chooses(held, names):
            return None
        out = self.look.chosen(self.scope, f"{{0}} {op}= {{1}}\nreturn {{0}}",
                               [s.target, s.value], names, node=s)
        if out is None:
            return None
        self.look.became[id(s)] = F.AssignStmt(copy.deepcopy(s.target), out)
        return self.look.became[id(s)]


def _in_place(op) -> tuple:
    """The methods `x op= v` asks for, in order."""
    base = M.BINARY_DUNDERS.get(op[:-1] if op.endswith("=") else op)
    return f"__i{base}__", f"__{base}__"


def _names(node, name) -> bool:
    return node == name if isinstance(node, str) else (
        isinstance(node, F.IdentExpr) and node.name == name)


def _any_name(node, names) -> bool:
    return isinstance(node, F.IdentExpr) and node.name in names


def _statement_lists(body):
    """`body` and every list of statements inside it, functions apart."""
    stack = [body]
    while stack:
        stmts = stack.pop()
        yield stmts
        for s in stmts:
            if isinstance(s, (F.FunctionDef, F.StructDef)):
                continue
            if isinstance(s, F.IfStmt):
                stack += [b for b in (s.then_body, *(b for _c, b in s.elifs or []),
                                      s.else_body) if b]
                continue
            stack += [b for b in (getattr(s, "body", None),
                                  getattr(s, "else_body", None),
                                  getattr(s, "finally_body", None),
                                  *(p.body for p in (
                                      getattr(s, "handlers", None) or
                                      getattr(s, "cases", None) or ())))
                      if isinstance(b, list) and b]


def method_function(unit, owner, method, number):
    """A function of this unit that is `owner`'s `method`, or None."""
    mutates = (method.param_convs or {}).get(method.params[0][0]) not in (
        None, "read", "ref", "borrowed")
    if owner.bracket_params or owner.type_param_names or method.comptime_params \
            or mutates and not unit.framed(owner):
        return None                      # a word is not handed back
    stmts, source_path = unit.source
    out = M.copy_nodes([method])[0]
    out.name = f"_fire_{owner.name}_{method.name.strip('_')}_{number}"
    out.decorators = []
    out.params[0] = (out.params[0][0], owner.name, *out.params[0][2:])
    out.params = [(p[0], _said(p[1], owner.name), *p[2:]) for p in out.params]
    out.return_type = _said(out.return_type, owner.name)
    for node in M.iter_nodes(out.body):
        if isinstance(getattr(node, "type_ann", None), str):
            node.type_ann = _said(node.type_ann, owner.name)
    _swap(out, {"Self": F.IdentExpr(owner.name)})
    path = None if owner.name in unit.local \
        else getattr(owner, "_declaring_path", None)
    if owner.name in unit.local or path is not None and Carried(
            stmts, source_path).bring_from(path, out, unit.structs):
        return out
    return None


def _said(ann, name):
    return re.sub(r"\bSelf\b", name, ann) if isinstance(ann, str) else ann


class Carried:
    """What a copy of an imported function needs imported beside it."""

    def __init__(self, stmts, source_path):
        self.stmts, self.source_path = stmts, source_path
        self.added: list = []            # the imports this put into `stmts`
        self.readers: dict = {}          # (struct, field) -> its function
        self.copies: dict = {}           # what was copied, and for what
        self.answers: list = []          # functions whose results are followed
        self._homes: dict = {}

    def path(self, module, relative_to=None):
        from formal.imports import resolve_module_path   # lazy — cycle
        return resolve_module_path(
            module, relative_to=relative_to or self.source_path,
            project_root=self.source_path)

    def home(self, module, name, depth=0):
        """`(module as this file spells it, its path, its statements, name)` of
        the module that defines what `module` calls `name`."""
        from formal.imports import _from_import_bindings
        from formal.overloads import canonical_statements
        path = self.path(module)
        if not path or depth > 8:
            return None
        stmts = canonical_statements(path)
        for bound, original, dep in _from_import_bindings(stmts):
            if bound == name:
                spelled = self.spelled(module, path, dep)
                return self.home(spelled, original, depth + 1) \
                    if spelled else None
        return module, path, stmts, name

    def spelled(self, module, path, dep):
        """How this file spells the module that `path` spells `dep`."""
        out = dep
        if dep.startswith("."):
            base = module.split(".") if path.rsplit("/", 1)[-1].startswith(
                "__init__.") else module.split(".")[:-1]
            dots = len(dep) - len(dep.lstrip("."))
            if dots > 1:
                base = base[:1 - dots]
            out = ".".join([*base, dep.lstrip(".")])
        found = self.path(out) if out else None
        return out if found and found == self.path(dep, path) else None

    def called(self, call):
        """`(module, name)` this file's import gives the callee of `call`."""
        from formal.imports import _from_import_bindings
        func = call.func
        if isinstance(func, F.MemberExpr):
            for st in self.stmts:
                if isinstance(st, F.ImportStmt):
                    for module, alias in ((st.module, st.alias),
                                          *(st.extra or ())):
                        if (alias or module) == func.obj.name:
                            return module, func.member
            return None
        for bound, original, module in _from_import_bindings(self.stmts):
            if bound == func.name:
                return module, original
        return None

    def beside(self, fn) -> dict:
        """`{name: function}` for what the body of the imported `fn` calls."""
        from formal.imports import (_from_import_bindings, _function_def)
        if id(fn) not in self._homes:
            for module in dict.fromkeys(
                    [m for _b, _o, m in _from_import_bindings(self.stmts)]
                    + [s.module for s in self.stmts
                       if isinstance(s, F.ImportStmt)]):
                self.note(fn, self.path(module))
        if id(fn) not in self._homes:
            return {}
        path, stmts = self._homes[id(fn)]
        out = {s.name: s for s in stmts if isinstance(s, F.FunctionDef)}
        for bound, original, module in _from_import_bindings(stmts):
            dep = self.path(module, path)
            found = _function_def(dep, original, self.source_path) \
                if dep else None
            if found is not None:
                self.note(found, dep)
                out.setdefault(bound, found)
        for s in out.values():
            self._homes.setdefault(id(s), (path, stmts))
        return out

    def statements_of(self, fn):
        """The statements of the module that defines `fn`, or None when this
        file's own statements are what define it."""
        if id(fn) not in self._homes:
            self.beside(fn)
        found = self._homes.get(id(fn))
        return found[1] if found is not None else None

    def note(self, fn, path):
        """Remember the module that defines `fn`, which `path` reaches."""
        from formal.imports import _from_import_bindings
        from formal.overloads import canonical_statements
        if id(fn) in self._homes:
            return
        seen, queue = set(), [path]
        while queue:
            at = queue.pop(0)
            if not at or at in seen:
                continue
            seen.add(at)
            stmts = canonical_statements(at)
            if any(s is fn for s in stmts):
                self._homes[id(fn)] = at, stmts
                return
            queue += [self.path(dep, at) for _b, _o, dep
                      in _from_import_bindings(stmts)]

    # ── the names of a copied body ──

    def names_variables(self, fn, call) -> bool:
        """Whether the body of the imported `fn` names what a copy of it here
        has no way to hold itself."""
        found = self.called(call)
        found = found and self.home(*found)
        if not found:
            return False
        theirs, inside = self.bindings(found[2]), _bound_inside(fn)
        return any(name in theirs and not is_carried(
            found[2], theirs[name], name)
            for name in [*_named_by(fn), *MV.globals_of(fn)]
            if name not in inside) or _writes_out(fn, set(theirs) - inside)

    def may_be_told(self, fn, index, call, held, unit) -> bool:
        """Whether the imported `fn` can be given the truth of the struct that
        `call` gives its parameter `index`, because that is all it asks of it.
        Its library's own body then runs, with the variables it names."""
        found = self.called(call)
        found = found and self.home(*found)
        shape = M.function_param_shape(fn)
        if not found or not any(s is fn for s in found[2]) \
                or fn.is_generator or fn.decorators:
            return False
        name, ann = shape.fixed[index]
        said = unit.declared(ann) if ann is not None else None
        if ann is not None and (not isinstance(said, OPS.Obj) or M.truth_method(
                said.structs[0], unit.structs) is not None):
            return False                 # its library asks the method
        return TRUTH.is_all_that_is_asked(fn, name, found[2]) \
            and TRUTH.stays(held.structs, unit.structs, self.stmts, found[2])

    def told(self, fn, call, given, scope):
        """`(alias, module, path, stmts, params, tests)` for the form of `fn`
        that is told the answers to its tests (`formal/told_tests.py`), when its
        library has one and it can take each struct in `given`."""
        from formal.imports import module_source_text
        unit = scope.unit
        found = self.called(call)
        found = found and self.home(*found)
        if not found or not any(s is fn for s in found[2]):
            return None
        module, path, stmts, name = found
        told = TT.TOLD + name
        form = next((s for s in stmts if isinstance(s, F.FunctionDef)
                     and s.name == told), None)
        if form is None:
            return None
        params, tested, tests = TT.tests_of(module_source_text(path), name)
        if any(n not in tested or not TRUTH.stays(
                held.structs, unit.structs, self.stmts, stmts, compared=True)
                or n not in params       # and what is left asks a field of it
                and TRUTH.field_asked(form, n, held, unit.structs) is None
                for _fn, _index, n, _arg, held in given):
            return None
        # `x and x < 3` with None: the comparison is found all the same.
        lacks = {n for _fn, _index, n, _arg, held in given if held.none}
        words = {n for _fn, _index, n, _arg, held in given} | {
            n for i, (n, _ann) in enumerate(M.function_param_shape(fn).fixed)
            if scope.of(OPS._argument(call, i, fn)) is OPS.WORD}
        found = []
        for test in map(_expression, tests):
            names = _names_in([test])
            if isinstance(test, (F.BinaryOp, F.CompareChain)) \
                    and not _is_identity(test):
                if not names <= words:
                    return None
                for n in sorted(names & lacks):
                    test = F.BinaryOp("and", F.BinaryOp(
                        "is not", F.IdentExpr(n), F.NoneLiteral()), test)
            found.append(test)
        tests = found
        return _alias(module, told), module, path, stmts, params, tests

    def bring_own_keys(self):
        """Import `M.MODULE_KEY` of each module this file imports that has one."""
        wanted = {}
        for s in self.stmts:
            for module in [s.module, *(m for m, _alias in getattr(
                    s, "extra", None) or ())] if isinstance(
                        s, (F.ImportStmt, F.FromImportStmt)) else ():
                # Only a Python module has one: do not read the others for it.
                if not str(module and self.path(module)).endswith(".py"):
                    continue
                found = self.home(module, M.MODULE_KEY)
                if found and any(isinstance(d, F.FunctionDef)
                                 and d.name == M.MODULE_KEY for d in found[2]):
                    wanted[module] = _from_import(
                        module, M.MODULE_KEY, _alias(module, M.MODULE_KEY))
        self.place(list(wanted.values()))

    def bring_told(self, found):
        alias, module, *_rest = found
        if alias not in self.bindings(self.stmts):
            self.place([_from_import(
                module, alias[len(_alias(module, "")):], alias)])

    def answer(self, call, fn, given, scope) -> bool:
        """Make `call` give the answers itself, where each argument may be
        evaluated where they are."""
        found = self.told(fn, call, given, scope)
        fixed = M.function_param_shape(fn).fixed
        named = {key for key, _v in call.kwargs or ()}
        if not found or len(call.args) > len(fixed) \
                or any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                       for a in call.args) \
                or not named <= {n for n, _ann in fixed}:
            return False
        alias, _module, _path, _stmts, params, tests = found
        uses = {}
        for n in params:
            uses[n] = sum(isinstance(i, F.IdentExpr) and i.name == n
                          for i in M.iter_nodes(tests))
        given = {n: OPS._argument(call, i, fn)
                 for i, (n, _ann) in enumerate(fixed)}
        # The answers are found first, so at most one argument does anything,
        # and it is the one an answer is made of.
        busy = [n for n, a in given.items() if not OPS._simple(a)]
        tested = _names_in(tests)
        if any(given[n] is None for n in tested) or len(busy) > 1 \
                or any(n not in params or uses[n] != 1 for n in busy):
            return False
        self.bring_told(found)
        rest = [(i, n) for i, (n, _ann) in enumerate(fixed) if n not in params]
        call.func = F.IdentExpr(alias)
        call.kwargs = [(k, v) for k, v in call.kwargs or () if k not in params]
        call.args = [F.TernaryExpr(_with(t, {n: given[n] for n in tested}),
                                   _number(1), _number(0)) for t in tests] \
            + [call.args[i] for i, _n in rest if i < len(call.args)]
        return True

    def signature(self, out, fn, given, module, path, stmts) -> bool:
        """Give `out` the parameters of `fn`, for a body that names nothing
        else of its module."""
        said = M.copy_nodes([fn])[0]
        said.body = [F.PassStmt()]
        if not self.bring_names(module, path, stmts, said):
            return False
        # A frame's fields are read through a name that declares its struct.
        declared = {n: held.structs[0].name for _f, _i, n, _arg, held in given
                    if len(held.structs) == 1 and not held.none}
        out.params = [(n, declared.get(n, ann)) for n, ann in said.params]
        out.param_defaults = said.param_defaults
        out.return_type = said.return_type
        return True

    def passes(self, out, fn, call, given) -> bool:
        """Make `out` hand its parameters on to `fn`, so that every argument is
        evaluated before anything is asked of one."""
        found = self.called(call)
        found = found and self.home(*found)
        shape = M.function_param_shape(fn)
        if not found or not any(s is fn for s in found[2]) or shape.vararg \
                or shape.kwarg or fn.kwonly:
            return False
        module, path, stmts, name = found
        if not self.signature(out, fn, given, module, path, stmts):
            return False
        self.bring_told((_alias(module, name), module))
        out.body = [F.ReturnStmt(F.CallExpr(F.IdentExpr(_alias(module, name)), [
            F.IdentExpr(n) for n, _ann in shape.fixed]))]
        return True

    def asks(self, out, fn, call, given, scope) -> bool:
        """Make `out`, a copy of `fn`, find the answers and give them."""
        found = self.told(fn, call, given, scope)
        if not found:
            return False
        alias, module, path, stmts, params, tests = found
        if not self.signature(out, fn, given, module, path, stmts):
            return False
        self.bring_told(found)
        out.body = [F.ReturnStmt(F.CallExpr(F.IdentExpr(alias), [
            *(F.TernaryExpr(t, _number(1), _number(0))
              for t in tests),
            *(F.IdentExpr(n) for n, _ann in
              M.function_param_shape(fn).fixed if n not in params)]))]
        return True

    def bring(self, out, fn, call) -> bool:
        """Import what `out`, a copy of `fn`, names in its own module; False
        when some of it cannot be, and then nothing is changed."""
        found = self.called(call)
        found = found and self.home(*found)
        if not found or not any(s is fn for s in found[2]):
            return False
        module, path, stmts, _name = found
        return self.bring_names(module, path, stmts, out)

    def bring_from(self, path, out, structs) -> bool:
        """The same for a method of the module at `path`, once this file's
        imports are resolved: only what needs none is brought."""
        from formal.overloads import canonical_statements
        return self.bring_names(None, path, canonical_statements(path), out,
                                structs)

    def bring_names(self, module, path, stmts, out, structs=None) -> bool:
        mine = self.bindings(self.stmts)
        theirs = self.bindings(stmts)
        inside = _bound_inside(out)
        wanted, swaps, variables = [], {}, []
        for name in dict.fromkeys([*_named_by(out), *MV.globals_of(out)]):
            if name in inside:
                continue
            if name not in theirs:
                if name in mine:
                    return False         # a builtin there, and not one here
                continue
            how = theirs[name]
            if structs is not None:
                if isinstance(how, F.StructDef) and structs.get(name) is how:
                    continue
                if isinstance(how, F.AssignStmt) and not _is_display(how.value):
                    swaps[name] = how.value
                    continue
                return False
            if isinstance(how, F.FunctionDef):
                origin = module, name
            elif isinstance(how, F.StructDef):
                origin = module, name
            elif isinstance(how, F.ImportStmt):
                if self.path(how.module) != self.path(how.module, path):
                    return False
                if name in mine and not (
                        isinstance(mine[name], F.ImportStmt)
                        and mine[name].module == how.module):
                    return False
                if name not in mine:
                    wanted.append(F.ImportStmt(how.module, how.alias))
                continue
            elif isinstance(how, tuple):
                spelled = self.spelled(module, path, how[0])
                if not spelled:
                    return False
                origin = spelled, how[1]
            elif isinstance(how, F.AssignStmt) and is_carried(
                    stmts, how, name):
                if not _is_display(how.value):
                    swaps[name] = how.value
                else:
                    alias = _alias(module, name)
                    swaps[name] = F.IdentExpr(alias)
                    if alias not in mine:
                        wanted.append(F.AssignStmt(
                            F.IdentExpr(alias), copy.deepcopy(how.value)))
                continue
            else:
                variables.append(name)
                continue
            real = self.home(*origin)
            if name in mine:
                same = isinstance(mine[name], tuple) \
                    and self.home(*mine[name])
                if same and real and (same[1], same[3]) == (real[1], real[3]):
                    continue
                if not real or not any(isinstance(s, F.FunctionDef)
                                       and s.name == real[3] for s in real[2]):
                    return False         # two classes of one name
                alias = _alias(real[0], real[3])
                swaps[name] = F.IdentExpr(alias)
                if alias in mine:
                    continue
                wanted.append(_from_import(origin[0], origin[1], alias))
                continue
            wanted.append(_from_import(origin[0], origin[1],
                                       None if origin[1] == name else name))
        if _writes_out(out, set(theirs) - inside):
            return False
        if variables:
            put, get, add = (
                {name: _alias(module, prefix + name)
                 for name in variables if prefix + name in theirs}
                for prefix in (M.MODULE_VARIABLE_SET, M.MODULE_VARIABLE_GET,
                               M.MODULE_VARIABLE_PUT))
            try:
                MV.replace(out, variables, get, put, add, stmts)
            except MV.CannotReach:
                return False
            wanted += [_from_import(module, prefix + name, bound[name])
                       for prefix, bound in ((M.MODULE_VARIABLE_SET, put),
                                             (M.MODULE_VARIABLE_GET, get),
                                             (M.MODULE_VARIABLE_PUT, add))
                       for name in bound if bound[name] not in mine]
        _swap(out, swaps)
        self.place(wanted)
        return True

    def place(self, wanted):
        """Put imports and the constants beside them into this file."""
        at = 0
        while at < len(self.stmts) and isinstance(
                self.stmts[at], (F.ImportStmt, F.FromImportStmt)) \
                and self.stmts[at].module == "__future__":
            at += 1
        imports = [s for s in wanted if not isinstance(s, F.AssignStmt)]
        self.stmts[at:at] = imports
        self.added += imports
        while at < len(self.stmts) and isinstance(self.stmts[at], (
                F.ImportStmt, F.FromImportStmt)):
            at += 1
        self.stmts[at:at] = [s for s in wanted if isinstance(s, F.AssignStmt)]

    @staticmethod
    def bindings(stmts) -> dict:
        """`{name: what a module binds it to}`: a definition, an import, the
        assignment of a constant, or None for a variable."""
        from formal.imports import _from_import_bindings
        out: dict = {}
        written = set(MV.globals_of(stmts))
        for s in stmts:
            if isinstance(s, (F.FunctionDef, F.StructDef)):
                out[s.name] = s if s.name not in out else None
            elif isinstance(s, F.ImportStmt):
                for module, alias in ((s.module, s.alias), *(s.extra or ())):
                    out[alias or module.split(".")[0]] = \
                        F.ImportStmt(module, alias)
            elif isinstance(s, F.FromImportStmt):
                for bound, original, module in _from_import_bindings([s]):
                    out[bound] = module, original
        for node in OPS._own_nodes(stmts):
            names = []
            if isinstance(node, (F.AssignStmt, F.AugAssignStmt, F.ForStmt)):
                names = [n.name for n in M.iter_nodes(node.target)
                         if isinstance(n, F.IdentExpr)]
            elif isinstance(node, F.MultiAssignStmt):
                names = [n.name for n in M.iter_nodes(node.targets)
                         if isinstance(n, F.IdentExpr)]
            elif isinstance(node, (F.VarDecl, F.WalrusExpr)):
                names = [node.name]
            elif isinstance(node, F.ComptimeVarStmt):
                names = [n.name for n in _targets(node.target)] \
                    if not isinstance(node.target, str) else [node.target]
            for name in names:
                constant = isinstance(node, F.AssignStmt) \
                    and _names(node.target, name) \
                    and _is_constant(node.value) \
                    and any(s is node for s in stmts) \
                    and name not in written and name not in out
                out[name] = node if constant else None
        for name in written:
            out.setdefault(name)         # bound by a function alone
        return out


def _writes_out(fn, names) -> bool:
    """Whether an f-string in `fn`, which is text until it is lowered, names
    one of `names`."""
    return any(isinstance(node, F.StringLiteral) and node.is_interpolated
               and names & set(re.findall(r"[A-Za-z_]\w*", node.value))
               for node in M.iter_nodes([fn]))


def is_carried(stmts, how, name) -> bool:
    """Whether a copy in another file has what `how` binds `name` to by an
    import or by writing it out. The rest is a variable."""
    if not isinstance(how, F.AssignStmt):
        return how is not None
    if _makes_one(how.value):
        return False
    return not _is_display(how.value) or _only_read(stmts, name) \
        and not any(map(_is_display, how.value.elements))


def _expression(text):
    """The expression `text`."""
    return F.Parser(F.py_tokenize(f"held = ({text})\n")).parse_module()[
        0].value


def _names_in(nodes) -> set:
    return {i.name for i in M.iter_nodes(nodes)
            if isinstance(i, F.IdentExpr)} - {"None", "True", "False"}


def _is_identity(node) -> bool:
    """`x is None`, `x == 0`: an answer for any `x`."""
    return isinstance(node, F.BinaryOp) and node.op in ("is", "is not", "==",
                                                        "!=")


def _with(node, given):
    """`node` with each name in `given` written as what it stands for."""
    if isinstance(node, F.IdentExpr):
        return copy.deepcopy(given.get(node.name, node))
    _swap(node, given)
    return node


def _alias(module, name) -> str:
    return f"_fire_{re.sub('[^0-9A-Za-z_]', '_', module)}_{name}"


def _is_display(node) -> bool:
    return isinstance(node, (*OPS._LISTS, *OPS._TUPLES))


def _makes_one(node) -> bool:
    """`[0] * 8`: an object, where each evaluation is another."""
    return isinstance(node, F.BinaryOp) and any(
        map(_is_display, M.iter_nodes([node])))


def _is_constant(node) -> bool:
    """Whether `node` is written out of literals alone."""
    if _is_display(node):
        return all(map(_is_constant, node.elements))
    if isinstance(node, F.UnaryOp):
        return _is_constant(node.operand)
    if isinstance(node, F.BinaryOp):
        return _is_constant(node.left) and _is_constant(node.right)
    return isinstance(node, OPS._LITERALS)


def _only_read(stmts, name) -> bool:
    """Whether a module does nothing to the list `name` holds but read it."""
    reads = own = 0
    for node in M.iter_nodes(stmts):
        own += isinstance(node, F.IdentExpr) and node.name == name
        if isinstance(node, (F.ForStmt, F.Generator)):
            reads += _names(node.iterable, name)
        elif isinstance(node, F.SubscriptExpr):
            reads += _names(node.obj, name)
        elif isinstance(node, F.BinaryOp) and node.op in ("in", "not in"):
            reads += _names(node.right, name)
        elif isinstance(node, F.CallExpr) and isinstance(
                node.func, F.IdentExpr) and node.func.name in ("len", "print"):
            reads += sum(_names(a, name) for a in node.args)
        if isinstance(node, (F.AssignStmt, F.AugAssignStmt)):
            reads += _names(node.target, name)
            for part in M.iter_nodes(node.target):
                if isinstance(part, F.SubscriptExpr) and _names(part.obj, name):
                    return False         # `xs[i] = v`
    return reads == own


def _from_import(module, name, alias):
    out = F.FromImportStmt(module, [(name, alias)])
    out.name_alias_strs = [name if alias is None else f"{name}|{alias}"]
    return out


def _named_by(fn) -> list:
    """The names a function reads, its annotations' included, in order."""
    out: dict = {}
    for node in M.iter_nodes([fn, list((fn.param_defaults or {}).values())]):
        if isinstance(node, F.IdentExpr):
            out.setdefault(node.name)
        notes = [ann for _n, ann in M.function_param_shape(node).fixed] \
            + [node.return_type] if isinstance(node, F.FunctionDef) else [
            getattr(node, "type_ann", None)]
        for ann in notes:
            if isinstance(ann, str):
                for name in re.findall(r"[A-Za-z_]\w*", ann):
                    out.setdefault(name)
    return list(out)


def _bound_inside(fn) -> set:
    out, elsewhere = set(), set()
    for node in M.iter_nodes([fn]):
        if isinstance(node, F.FunctionDef):
            shape = M.function_param_shape(node)
            out.update(n for n in shape.names if n)
            out.update(n for n in (shape.vararg, shape.kwarg) if n)
            if node is not fn:
                out.add(node.name)
        elif isinstance(node, F.GlobalStmt):
            elsewhere.update(node.names)
        elif isinstance(node, (F.VarDecl, F.WalrusExpr)):
            out.add(node.name)
        elif isinstance(node, F.Generator):
            out.update(re.findall(r"[A-Za-z_]\w*", node.target)
                       if isinstance(node.target, str) else ())
        elif isinstance(node, F.ExceptHandler):
            if isinstance(node.name, str):
                out.add(node.name)
        for name in ("target", "targets", "alias"):
            target = getattr(node, name, None)
            if isinstance(target, str):
                out.add(target)
            elif target is not None:
                out.update(n.name for n in _targets(target))
    return out - elsewhere


def _targets(target):
    if isinstance(target, F.IdentExpr):
        yield target
    elif isinstance(target, (list, tuple)):
        for t in target:
            yield from _targets(t)
    elif isinstance(target, (*OPS._TUPLES, *OPS._LISTS)):
        yield from _targets(target.elements)


def _swap(fn, swaps):
    """Put `swaps[name]` for each `name` the function reads."""
    if not swaps:
        return

    def walk(node):
        if isinstance(node, list):
            node[:] = [walk(n) for n in node]
            return node
        if isinstance(node, tuple):
            return tuple(walk(n) for n in node)
        if isinstance(node, dict):
            for key in node:
                node[key] = walk(node[key])
            return node
        if not hasattr(node, "__dataclass_fields__"):
            return node
        if isinstance(node, F.IdentExpr):
            return copy.deepcopy(swaps.get(node.name, node))
        for name in M._node_subtree_fields(node):
            value = getattr(node, name)
            if isinstance(value, (list, tuple, dict)) or hasattr(
                    value, "__dataclass_fields__"):
                setattr(node, name, walk(value))
        return node
    walk(fn)
