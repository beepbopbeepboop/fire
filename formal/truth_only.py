"""When a function asks nothing of a parameter but whether it is true.

`if x:` in an imported function whose `x` declares no type tests the word it is
given, which for a struct is not what `x.__bool__()` says. Such a function can
be given `1 if x else 0` instead, and nothing of it has to be compiled again:
`formal/paths.py` asks here whether it may.

The truth is then found once, before the call, and not where each test is. That
is the same program when the method that answers does nothing else and gives one
answer for as long as the call lasts.
"""

import re

import fire_compiler as F

from formal import model as M


def is_all_that_is_asked(fn, name, stmts, seen=None) -> bool:
    """Whether every use of the parameter `name` in `fn`, a function of the
    module `stmts`, is a test of its truth."""
    seen = set() if seen is None else seen
    if (fn.name, name) in seen:
        return True
    seen.add((fn.name, name))
    return _Asked(name, stmts, seen, fn=fn).value(fn.body)


def _param_names(fn) -> set:
    shape = M.function_param_shape(fn)
    return {n for n in shape.names if n} | {
        n for n in (shape.vararg, shape.kwarg) if n}


def _plain_word(node) -> bool:
    """Whether `node` is written out of literals and words alone, so no
    struct can be what it holds or is made by it."""
    if node is None or isinstance(node, (
            F.IntLiteral, F.FloatLiteral, F.BoolLiteral, F.NoneLiteral)) \
            or M.is_none_expression(node) \
            or isinstance(node, F.IdentExpr) and node.name in ("True", "False"):
        return True
    if isinstance(node, F.UnaryOp) and node.op in ("+", "-", "not", "~"):
        return _plain_word(node.operand)
    if isinstance(node, F.BinaryOp) and node.op in (
            "+", "-", "*", "//", "%", "**", "&", "|", "^", "<<", ">>",
            "and", "or", "==", "!=", "<", "<=", ">", ">=", "is", "is not"):
        return _plain_word(node.left) and _plain_word(node.right)
    return False


class _Asked:
    """Whether every use of one name is a truth test.

    `name` is a parameter of `fn`, or with `var` a module variable: every use
    of a module variable in the module is then a truth test too, and the only
    values stored in it are words, or parameters asked the same of."""

    def __init__(self, name, stmts, seen, fn=None, var=False):
        self.name, self.stmts, self.seen = name, stmts, seen
        self.var, self.current_fn = var, None
        self.functions = {s.name: s for s in stmts
                          if isinstance(s, F.FunctionDef)}
        self.here = _param_names(fn) if fn is not None else set()
        if not var:
            from formal import module_variables as MV  # lazy — cycle
            self.module_vars = MV.module_variable_names(stmts)

    def named(self, node) -> bool:
        return isinstance(node, F.IdentExpr) and node.name == self.name

    def variable_ok(self, var) -> bool:
        return _variable_truth_only(var, self.stmts, self.seen)

    def test(self, node) -> bool:
        if isinstance(node, F.IdentExpr):
            return True
        if isinstance(node, F.UnaryOp) and node.op == "not":
            return self.test(node.operand)
        if isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
            return self.test(node.left) and self.test(node.right)
        return self.value(node)

    def handed(self, call) -> bool:
        """`helper(x)`, which asks no more of it."""
        to = self.functions.get(call.func.name)
        if to is None or call.func.name in self.here or to.decorators:
            return False
        fixed = M.function_param_shape(to).fixed
        for i, arg in enumerate(call.args):
            if self.named(arg):
                if i >= len(fixed) or fixed[i][1] is not None \
                        or not is_all_that_is_asked(to, fixed[i][0], self.stmts,
                                                    self.seen):
                    return False
            elif not self.value(arg):
                return False
        return all(self.value(v) for _k, v in call.kwargs)

    def _param_handoff(self, name) -> bool:
        fn = self.current_fn
        return fn is not None and name in _param_names(fn) \
            and is_all_that_is_asked(fn, name, self.stmts, self.seen)

    def write_ok(self, rhs) -> bool:
        """Whether storing `rhs` in a truth-only module variable is a word or
        hands over a parameter that is itself only asked for its truth."""
        if _plain_word(rhs):
            return True
        if isinstance(rhs, F.IdentExpr):
            return self._param_handoff(rhs.name)
        names = {n.name for n in M.iter_nodes([rhs])
                 if isinstance(n, F.IdentExpr)}
        builtins = {"bool", "True", "False", "None"}
        params = _param_names(self.current_fn) if self.current_fn else set()
        if not names or not (names - builtins) <= params:
            return False
        return all(n in builtins or self._param_handoff(n) for n in names)

    def value(self, node) -> bool:
        if isinstance(node, (list, tuple)):
            return all(map(self.value, node))
        if isinstance(node, dict):
            return all(map(self.value, node.values()))
        if isinstance(node, str) or not hasattr(node, "__dataclass_fields__"):
            return True
        if self.named(node):
            return False
        if isinstance(node, F.StringLiteral):
            return not node.is_interpolated or not re.search(
                rf"\b{re.escape(self.name)}\b", node.value)
        if isinstance(node, (F.FunctionDef, F.LambdaExpr, F.StructDef)):
            return not any(map(self.named, M.iter_nodes([node])))
        if isinstance(node, (F.GlobalStmt, F.NonlocalStmt)):
            return True if self.var else self.name not in node.names
        if isinstance(node, (F.WalrusExpr, F.VarDecl, F.ExceptHandler)) \
                and node.name == self.name:
            return False
        for target in ("target", "alias"):
            bound = getattr(node, target, None)
            if isinstance(bound, str) and self.name in re.findall(r"\w+", bound):
                return False
        if isinstance(node, F.AssignStmt):
            if self.var and isinstance(node.target, F.IdentExpr) \
                    and node.target.name == self.name:
                rhs = node.value
                if isinstance(rhs, F.IdentExpr) \
                        and self._param_handoff(rhs.name):
                    return True
                return self.write_ok(rhs) and self.value(rhs)
            if not self.var and isinstance(node.target, F.IdentExpr) \
                    and node.target.name != self.name \
                    and node.target.name in self.module_vars \
                    and any(map(self.named, M.iter_nodes([node.value]))):
                if not self.variable_ok(node.target.name):
                    return False
                if isinstance(node.value, F.IdentExpr) \
                        and self.named(node.value):
                    return True
                return self.value(node.value)
        tests = ()
        if isinstance(node, (F.IfStmt, F.WhileStmt, F.TernaryExpr)):
            tests = [node.condition]
            if isinstance(node, F.IfStmt):
                tests += [c for c, _body in node.elifs]
                if not all(self.value(body) for _c, body in node.elifs):
                    return False
        elif isinstance(node, F.AssertStmt):
            tests = [node.value]
        elif isinstance(node, F.Generator):
            tests = node.conditions
        elif isinstance(node, F.UnaryOp) and node.op == "not":
            tests = [node.operand]
        elif isinstance(node, F.CallExpr) and isinstance(
                node.func, F.IdentExpr):
            if node.func.name == "bool" and "bool" not in self.functions \
                    and len(node.args) == 1 and not node.kwargs:
                tests = node.args
            elif any(map(self.named, node.args)):
                return self.handed(node)
        done = {id(t) for t in tests}
        return all(map(self.test, tests)) and all(
            self.value([v for v in held if id(v) not in done]
                       if isinstance(held, list) else held)
            for field in M._node_subtree_fields(node)
            if field != "elifs" or not isinstance(node, F.IfStmt)
            for held in [getattr(node, field)] if id(held) not in done)


def _shadows(fn, var) -> bool:
    """Whether `fn` binds `var` itself, so its uses are not the module's."""
    from formal import module_variables as MV        # lazy — cycle
    from formal import operators as OPS              # lazy — cycle
    if var in _param_names(fn):
        return True
    if var in MV.globals_of([fn]):
        return False
    return any(var in MV._bound_by(node) or (
        isinstance(node, (F.FunctionDef, F.StructDef))
        and node.name == var) for node in OPS._own_nodes(fn.body))


def _variable_in_function(fn, check) -> bool:
    from formal import module_variables as MV        # lazy — cycle
    if MV.is_added(getattr(fn, "name", "")) or _shadows(fn, check.name):
        return True
    check.current_fn = fn
    try:
        return check.value(fn.body)
    finally:
        check.current_fn = None


def _variable_truth_only(var, stmts, seen) -> bool:
    """Whether every use of the module variable `var` in `stmts` is a truth
    test, and every value stored in it is a word or a parameter asked this."""
    key = ("variable", var)
    if key in seen:
        return True
    seen.add(key)
    check = _Asked(var, stmts, seen, var=True)
    for s in stmts:
        if isinstance(s, F.FunctionDef):
            if not _variable_in_function(s, check):
                return False
        elif isinstance(s, F.StructDef):
            for method in M.struct_methods(s):
                if not _variable_in_function(method, check):
                    return False
            for field in M._node_subtree_fields(s):
                if field != "methods" and not check.value(getattr(s, field)):
                    return False
        elif not check.value(s):
            return False
    return True


def field_asked(fn, name, held, by_name):
    """The field `f` for which every use `fn` makes of its parameter `name` is,
    by the methods of the struct it is given, the same use of `name.f`."""
    if held.none or len(held.structs) != 1 or M.struct_derived_names(
            by_name.values(), held.structs[0].name):
        return None
    st, fields, uses = held.structs[0], set(), 0

    def named(node) -> bool:
        return isinstance(node, F.IdentExpr) and node.name == name

    def through(method_name, op):
        """The field for a method that is `return self.f op other`."""
        found = M.dunder_owner(st, method_name, by_name)
        method = M.dunder_methods(found[0], method_name)[-1] if found else None
        params = method and M.function_param_shape(method).names
        value = method and not method.decorators and len(method.body) == 1 \
            and isinstance(method.body[0], F.ReturnStmt) \
            and method.body[0].value
        if not isinstance(value, F.BinaryOp) or value.op != op \
                or len(params) != 2 or not isinstance(
                    value.right, F.IdentExpr) or value.right.name != params[1]:
            return None
        return read_of(value.left, params[0])

    def read_of(node, me):
        return node.member if isinstance(node, F.MemberExpr) and isinstance(
            node.obj, F.IdentExpr) and node.obj.name == me else None

    def truth():
        found = M.dunder_owner(st, "__bool__", by_name)
        method = M.dunder_methods(found[0], "__bool__")[-1] if found else None
        if method is None or method.decorators or len(method.body) != 1 \
                or not isinstance(method.body[0], F.ReturnStmt):
            return None
        value, me = method.body[0].value, M.function_param_shape(
            method).names[0]
        if isinstance(value, F.BinaryOp) and value.op == "!=" and isinstance(
                value.right, F.IntLiteral) and value.right.value == 0:
            value = value.left
        elif isinstance(value, F.CallExpr) and isinstance(
                value.func, F.IdentExpr) and value.func.name == "bool" \
                and len(value.args) == 1:
            value = value.args[0]
        return read_of(value, me)

    for node in M.iter_nodes(fn.body):
        if isinstance(node, (F.FunctionDef, F.LambdaExpr)):
            return None
        if isinstance(node, F.StringLiteral) and node.is_interpolated:
            return None
        if named(node):
            uses += 1
        if isinstance(node, F.BinaryOp) and named(node.left) \
                and not named(node.right):
            base = M.BINARY_DUNDERS.get(node.op)
            method = M.COMPARE_DUNDERS[node.op][0] \
                if node.op in M.COMPARE_DUNDERS else base and f"__{base}__"
            fields.add(through(method, node.op) if method else None)
            uses -= 1
        elif isinstance(node, (F.IfStmt, F.WhileStmt, F.TernaryExpr)):
            for test in [node.condition, *(c for c, _b in getattr(
                    node, "elifs", None) or ())]:
                if named(test):
                    fields.add(truth())
                    uses -= 1
    if uses or len(fields) != 1:         # a target's name is a use as well
        return None
    return fields.pop()


#: Operations that cannot stop a program.
_SAFE = frozenset({"+", "-", "*", "&", "|", "^", "and", "or", "==", "!=", "<",
                   "<=", ">", ">=", "is", "is not", "in", "not in"})


def stays(structs, by_name, caller, library, compared=False) -> bool:
    """Whether the truth of an object of `structs`, and with `compared` what a
    comparison of one answers, is the same before a call of a function of the
    module `library` and inside it, and finding it early does nothing else."""
    every = {st.name: st for st in structs}
    for st in structs:
        for name in M.struct_derived_names(by_name.values(), st.name):
            every[name] = by_name[name]
    seen: set = set()
    beside = _Beside(caller, library)
    for st in every.values():
        if not _answers_quietly(st, by_name, compared, seen, beside):
            return False
    # Only a module that knows the struct can change a field of one.
    return all(any(s is st for s in caller) for st in every.values()) \
        or not _stores_a_field(library)


class _Beside:
    """What a method can name in the file that defines its struct."""

    def __init__(self, caller, library):
        self.caller, self.library = caller, library

    def file(self, st):
        if any(s is st for s in self.caller):
            return self.caller
        return self.library if any(
            isinstance(s, F.StructDef) and s.name == st.name
            for s in self.library) else ()

    def holds(self, st, name) -> bool:
        """Whether nothing the library runs can bind `name` again. It has no
        way to a name of the file that calls it."""
        from formal import paths                     # lazy — cycle
        stmts = self.file(st)
        if stmts is self.library or not stmts:
            return isinstance(paths.Carried.bindings(stmts).get(name),
                              F.AssignStmt)
        return any(isinstance(s, F.AssignStmt) and paths._names(s.target, name)
                   for s in stmts)

    def function(self, st, name):
        """The one function of that file called `name`."""
        found = [s for s in self.file(st)
                 if getattr(s, "name", None) == name]
        return found[0] if len(found) == 1 and isinstance(
            found[0], F.FunctionDef) and not found[0].is_generator else None


def _answers_quietly(st, by_name, compared, seen, beside) -> bool:
    if (st.name, compared) in seen:
        return True
    seen.add((st.name, compared))
    asked = [M.truth_method(st, by_name)]
    if compared:
        asked += [(owner, method) for name in _COMPARED
                  for owner, _last in [M.dunder_owner(st, name, by_name)
                                       or (None, None)] if owner
                  for method in M.dunder_methods(owner, name)]
    return all(_only_reads(*found, by_name, seen, beside)
               for found in asked if found is not None)


_COMPARED = tuple(dict.fromkeys(
    name for pair in M.COMPARE_DUNDERS.values() for name in pair))


def _only_reads(owner, method, by_name, seen, beside, depth=0) -> bool:
    if method.decorators:
        return False
    known = {n for n in M.function_param_shape(method).names if n}
    methods = {m.name for m in M.struct_methods(owner)}
    # `self` for a method; a helper's own first parameter is any value.
    me = M.function_param_shape(method).names[0] if any(
        m is method for m in M.struct_methods(owner)) else None

    def reads(node) -> bool:
        if isinstance(node, (list, tuple)):
            return all(map(reads, node))
        if node is None or isinstance(node, (
                F.IntLiteral, F.FloatLiteral, F.BoolLiteral, F.NoneLiteral,
                F.PassStmt)):
            return True
        if isinstance(node, F.StringLiteral):
            return not node.is_interpolated
        if isinstance(node, F.IdentExpr):
            return node.name in known or node.name in (
                "NotImplemented", "True", "False", "None") \
                or beside.holds(owner, node.name)
        if isinstance(node, F.MemberExpr):
            if node.member in methods or not reads(node.obj):
                return False
            held = by_name.get(M.struct_field_type(
                owner, node.member, by_name)[0])
            return held is None or _answers_quietly(
                held, by_name, True, seen, beside)
        if isinstance(node, F.BinaryOp):
            return node.op in _SAFE and reads(
                [node.left, node.right]) or node.op in ("//", "%") \
                and isinstance(node.right, F.IntLiteral) \
                and node.right.value > 0 and reads(node.left)
        if isinstance(node, F.UnaryOp):
            return node.op in ("not", "-") and reads(node.operand)
        if isinstance(node, F.CompareChain):
            return reads(node.operands)
        if isinstance(node, F.TernaryExpr):
            return reads([node.condition, node.then_val, node.else_val])
        if isinstance(node, F.CallExpr):
            if node.kwargs or not reads(node.args[:1] if isinstance(
                    node.func, F.IdentExpr) and node.func.name == "isinstance"
                    else node.args):
                return False
            if isinstance(node.func, F.MemberExpr) and isinstance(
                    node.func.obj, F.IdentExpr) and node.func.obj.name == me:
                found = M.dunder_owner(owner, node.func.member, by_name)
                return found is not None and depth < 8 and _only_reads(
                    *found, by_name, seen, beside, depth + 1)
            if not isinstance(node.func, F.IdentExpr):
                return False
            helper = beside.function(owner, node.func.name)
            if helper is not None:
                return depth < 8 and _only_reads(
                    owner, helper, by_name, seen, beside, depth + 1)
            return node.func.name in ("len", "bool", "isinstance")
        if isinstance(node, (F.ReturnStmt, F.ExprStmt)):
            return reads(node.value)
        if isinstance(node, F.IfStmt):
            return reads([node.condition, node.then_body, node.elifs,
                          node.else_body])
        if isinstance(node, F.AssignStmt) and isinstance(
                node.target, F.IdentExpr) and reads(node.value):
            known.add(node.target.name)
            return True
        return False

    return reads(method.body)


def _stores_a_field(stmts) -> bool:
    for fn in M.iter_nodes(stmts):
        if isinstance(fn, F.FunctionDef) and fn.name != "__init__":
            for node in M.iter_nodes(fn.body):
                if isinstance(node, (F.AssignStmt, F.AugAssignStmt,
                                     F.MultiAssignStmt)):
                    targets = getattr(node, "targets", None) or [node.target]
                    if any(isinstance(n, F.MemberExpr)
                           for n in M.iter_nodes(targets)):
                        return True
    return False
