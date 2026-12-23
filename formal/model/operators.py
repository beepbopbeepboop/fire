from . import *

import fire_compiler as F

#: An operator over a struct is a call of the struct's own method. A struct's
#: value here is a frame address or its one field, so the machine operator on it
#: always has an answer and never the right one: `b + b` added two addresses.
#: These tables and `operator_method` are the one decision about WHICH method;
#: `formal/operators.py` finds the structs and makes the call.
BINARY_DUNDERS = {
    "+": "add", "-": "sub", "*": "mul", "/": "truediv", "//": "floordiv",
    "%": "mod", "**": "pow", "@": "matmul", "&": "and", "|": "or", "^": "xor",
    "<<": "lshift", ">>": "rshift"}
#: `(method, the reflected operand's method)`.
COMPARE_DUNDERS = {
    "<": ("__lt__", "__gt__"), "<=": ("__le__", "__ge__"),
    ">": ("__gt__", "__lt__"), ">=": ("__ge__", "__le__"),
    "==": ("__eq__", "__eq__"), "!=": ("__ne__", "__ne__")}
UNARY_DUNDERS = {"-": "__neg__", "+": "__pos__", "~": "__invert__"}
#: What a builtin of one argument calls, in the order it is tried.
BUILTIN_DUNDERS = {
    "len": ("__len__",), "abs": ("__abs__",),
    "int": ("__int__", "__index__", "__trunc__"), "Int": ("__int__",),
    "float": ("__float__", "__index__"), "Float64": ("__float__",),
    "str": ("__str__", "__repr__"), "String": ("__str__",),
    "repr": ("__repr__",)}
PRINT_DUNDERS = ("__str__", "__repr__")


def dunder_methods(struct_def, name: str) -> list:
    """The methods called `name` that `struct_def` declares, in order. The last
    is what a call reaches: Python rebinds the name, and two Mojo overloads of a
    method are one symbol here."""
    return [m for m in struct_methods(struct_def) if m.name == name
            and "staticmethod" not in _decorator_names(m)
            and (getattr(m, "params", None) or [])]


def overloads_taking(owner, name: str, others) -> list:
    """The `owner` methods called `name` that take these operands."""
    return [m for m in dunder_methods(owner, name)
            if len(function_param_shape(m).fixed) == len(others) + 1
            and all(_accepts(owner, m, o, i) for i, o in enumerate(others, 1))]


def reaches_method(owner, method, others) -> bool:
    """Whether a call of `owner`'s overloaded method with these operands is
    answered by the one a call reaches, and by no other."""
    several = dunder_methods(owner, method.name)
    return len(several) < 2 or overloads_taking(
        owner, method.name, others) == [several[-1]]


def dunder_owner(struct_def, name: str, structs_by_name: dict):
    """`(struct, method)` for the `name` a value of `struct_def` has, its own or
    a base's, or None."""
    seen, queue = set(), [struct_def]
    while queue:
        st = queue.pop(0)
        if st is None or st.name in seen:
            continue
        seen.add(st.name)
        found = dunder_methods(st, name)
        if found:
            return st, found[-1]
        queue.extend((structs_by_name or {}).get(b)
                     for b in (getattr(st, "bases", None) or ())
                     if isinstance(b, str))
    return None


def is_native_struct(struct_def) -> bool:
    """Whether a value of this struct is one the machine operators are for.

    std declares `Int` and `SIMD` as structs with methods of their own; here
    their values are the words and lanes those methods would work on."""
    name = getattr(struct_def, "name", "") or ""
    return (type_constructor_kind(name) is not None
            or name in ("SIMD", "Scalar", "Bool", "bool", "DType", "Pointer",
                        "UnsafePointer", "OpaquePointer", "StringLiteral",
                        "String", "List", "Dict", "Set", "Tuple", "Optional")
            or name.startswith("SIMD_"))


def _accepts(owner, method, other, index=1) -> bool:
    """Whether `method` of `owner` takes the operand `other`: a struct, or a
    plain word (None), or `...` for one nothing types. Only a declaration that
    says otherwise rules one out."""
    params = function_param_shape(method).fixed
    if len(params) <= index:
        return False
    want = annotation_base_name(params[index][1], self_type=owner.name)
    if want is None or other is ...:
        return True
    if other is None:
        return want != owner.name
    return type_constructor_kind(want) is None and want not in ("Bool", "bool")


def operator_method(op: str, left, right, structs_by_name: dict):
    """`(owner, method, reflected, negate)` for `left op right`, or None.

    `left` and `right` are what `_accepts` takes for `other`. The
    left operand's method, unless its parameter cannot be the right operand;
    then the right operand's reflected one, as CPython asks them. A class
    derived from the left operand's is asked first, also as CPython does."""
    if op in COMPARE_DUNDERS:
        names = [(COMPARE_DUNDERS[op], False)]
        if op == "!=":
            names.append((COMPARE_DUNDERS["=="], True))
    else:
        base = BINARY_DUNDERS.get(op)
        if base is None:
            return None
        names = [((f"__{base}__", f"__r{base}__"), False)]
    for (own, other), negate in names:
        order = [(left, right, own, False), (right, left, other, True)]
        typed = not any(s is None or s is ... for s in (left, right))
        if typed and left is not right \
                and right.name in struct_derived_names(
                    (structs_by_name or {}).values(), left.name) \
                and dunder_receiver_method(right, other) is not None:
            order.reverse()
        for side, against, name, reflected in order:
            if side is None or side is ... or reflected and left is right \
                    and op not in COMPARE_DUNDERS:
                continue
            found = dunder_owner(side, name, structs_by_name)
            if found is None:
                continue
            for method in reversed(dunder_methods(found[0], name)):
                if _accepts(found[0], method, against):
                    return found[0], method, reflected, negate
    return None


def truth_method(struct_def, structs_by_name: dict):
    """`(owner, method)` that says whether a value of `struct_def` is true, or
    None for a value that always is."""
    return (dunder_owner(struct_def, "__bool__", structs_by_name)
            or dunder_owner(struct_def, "__len__", structs_by_name))


#: What Python makes of the answer of these, whatever the method says.
_ANSWERS = {"__str__": "str", "__repr__": "str", "__bool__": "bool",
            "__contains__": "bool"}


def answer_kind(method) -> str | None:
    """The type name of what `method` answers: declared, fixed by its name, or
    `bool` when all it returns are tests."""
    if method.return_type is not None:
        return annotation_base_name(method.return_type)
    if method.name in _ANSWERS:
        return _ANSWERS[method.name]

    def tests(node) -> bool:
        if isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
            return tests(node.left) and tests(node.right)
        return isinstance(node, (F.BoolLiteral, F.CompareChain)) \
            or isinstance(node, F.UnaryOp) and node.op == "not" \
            or isinstance(node, F.BinaryOp) and (
                node.op in COMPARE_DUNDERS
                or node.op in ("in", "not in", "is", "is not")) \
            or isinstance(node, F.CallExpr) and isinstance(
                node.func, F.IdentExpr) and node.func.name in (
                "bool", "isinstance")
    returns = [n.value for n in iter_nodes(method.body)
               if isinstance(n, F.ReturnStmt)]
    return "bool" if returns and all(map(tests, returns)) else None


_COMPARED = {"==": int.__eq__, "!=": int.__ne__, "<": int.__lt__,
             "<=": int.__le__, ">": int.__gt__, ">=": int.__ge__}


def _returned_word(method):
    """What a method of one statement returns, without a construction or a
    `bool` around it, or None."""
    body = [s for s in method.body if not (isinstance(s, F.ExprStmt)
                                           and isinstance(s.value, F.StringLiteral))]
    value = body[0].value if len(body) == 1 and isinstance(
        body[0], F.ReturnStmt) else None
    if isinstance(value, F.CallExpr) and isinstance(value.func, F.IdentExpr) \
            and len(value.args) == 1 and not value.kwargs:
        return value.func.name, value.args[0]
    return None, value


def _field_of(node, name) -> bool:
    return isinstance(node, F.MemberExpr) and isinstance(node.obj, F.IdentExpr) \
        and node.obj.name == name


def is_word_truth(method, wrapped: bool) -> bool:
    """Whether a one-field struct's truth `method` is the truth of the field, so
    that testing the word is the same. `wrapped` allows a `bool` around it,
    which is the word's own truth when the field is no text."""
    first = function_param_shape(method).fixed[0][0]
    wrap, value = _returned_word(method)
    if isinstance(value, F.BinaryOp) and value.op == "!=" \
            and fold_literal_expr(value.right) == 0:
        value = value.left
    return (wrap is None or wrapped and wrap in ("bool", "Bool")) \
        and _field_of(value, first)


def is_word_operation(owner, method, op: str) -> bool:
    """Whether a one-field struct's operator `method` is `op` on the field."""
    params = [p for p, _ann in function_param_shape(method).fixed]
    wrap, value = _returned_word(method)
    return wrap in (None, owner.name) and len(params) == 2 \
        and isinstance(value, F.BinaryOp) and value.op == op \
        and _field_of(value.left, params[0]) and (
            _field_of(value.right, params[1]) or isinstance(
                value.right, F.IdentExpr) and value.right.name == params[1])


def is_word_update(method, op: str) -> bool:
    """Whether a one-field struct's `__iadd__` is `op=` on the field."""
    params = [p for p, _ann in function_param_shape(method).fixed]
    only = method.body[0] if len(method.body) == 1 else None
    return isinstance(only, F.AugAssignStmt) and len(params) == 2 \
        and only.op.rstrip("=") == op and _field_of(only.target, params[0]) \
        and (_field_of(only.value, params[1]) or isinstance(
            only.value, F.IdentExpr) and only.value.name == params[1])


def truth_at_zero(method):
    """What a one-field struct's truth `method` says of the value 0, which is
    the word None has too: True, False, or None when its body does not tell."""
    first = function_param_shape(method).fixed[0][0]

    def word(node):
        if isinstance(node, F.MemberExpr) and isinstance(
                node.obj, F.IdentExpr) and node.obj.name == first:
            return 0
        if isinstance(node, F.CallExpr) and isinstance(node.func, F.IdentExpr) \
                and node.func.name in ("bool", "Bool") and len(node.args) == 1:
            return word(node.args[0])
        if isinstance(node, F.BinaryOp) and node.op in _COMPARED:
            sides = word(node.left), word(node.right)
            return int(_COMPARED[node.op](*sides)) if all(
                isinstance(v, int) for v in sides) else None
        return fold_literal_expr(node)

    body = [s for s in method.body if not (isinstance(s, F.ExprStmt)
                                           and isinstance(s.value, F.StringLiteral))]
    if len(body) != 1 or not isinstance(body[0], F.ReturnStmt):
        return None
    value = word(body[0].value)
    return None if value is None else bool(value)


def no_operator_refusal(spelled: str, names, wanted) -> str:
    """Why an operator on a struct with no method for it is not lowered."""
    who = " and ".join(sorted({f"`{n}`" for n in names}))
    return (f"`{spelled}` is an operation on {who}, which has no "
            f"{' or '.join(f'`{w}`' for w in wanted)} that takes these "
            f"operands. The operation is that method, so there is nothing to "
            f"call: Python raises TypeError here. A value of a struct is a frame "
            f"address or its one field on this path, and working on that word "
            f"would print a number the program does not have")
