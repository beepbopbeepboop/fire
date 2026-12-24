"""Whether an operation is left whose method nothing asks.

`formal/operators.py` and `formal/paths.py` have made a call of every operation
on an object they could follow by now. What is left works on the word: `if x:`
asks whether it is 0. That is right for a number, and for an object a silent
wrong answer. So a Python program that has another build to turn to
(`M.other_build`) gives way where an operand may be an object whose class has
the method, or a value nothing is known of while some class has it."""

import fire_compiler as F

from formal import model as M
from formal import true_division as TD

_COMPARED = {"==": ("eq",), "!=": ("ne", "eq"), "<": ("lt", "gt"),
             ">": ("gt", "lt"), "<=": ("le", "ge"), ">=": ("ge", "le")}
_BINARY = {"+": "add", "-": "sub", "*": "mul", "/": "truediv",
           "//": "floordiv", "%": "mod", "**": "pow", "<<": "lshift",
           ">>": "rshift", "&": "and", "|": "or", "^": "xor"}
_TRUTH = ("bool", "len")


def _operations(node):
    """`(operand, the methods it is asked)` of one node."""
    if isinstance(node, (F.IfStmt, F.WhileStmt, F.TernaryExpr)):
        yield node.condition, _TRUTH
        for branch in getattr(node, "elifs", None) or ():
            yield branch[0], _TRUTH
    elif isinstance(node, F.AssertStmt):
        yield node.value, _TRUTH
    elif isinstance(node, F.Comprehension):
        for g in node.generators:
            for c in g.conditions or ():
                yield c, _TRUTH
    elif isinstance(node, F.UnaryOp) and node.op == "not":
        yield node.operand, _TRUTH
    elif isinstance(node, F.CallExpr) and len(node.args) == 1 \
            and getattr(node.func, "name", None) == "bool":
        yield node.args[0], _TRUTH
    elif isinstance(node, F.BinaryOp) and node.op in ("and", "or"):
        yield node.left, _TRUTH
    elif isinstance(node, F.BinaryOp) and node.op in _BINARY:
        name = _BINARY[node.op]
        yield node.left, (name,)
        yield node.right, ("r" + name,)
    elif isinstance(node, (F.BinaryOp, F.CompareChain)):
        ops = [node.op] if isinstance(node, F.BinaryOp) else node.ops
        operands = [node.left, node.right] if isinstance(node, F.BinaryOp) \
            else node.operands
        for i, op in enumerate(ops):
            for x in operands[i:i + 2]:
                if op in _COMPARED:
                    yield x, _COMPARED[op]


def _misses(stmts, unit, structs) -> bool:
    having = {}
    for st in structs:
        for m in M.struct_methods(st):
            if m.name.startswith("__") and m.name.endswith("__"):
                having.setdefault(m.name[2:-2], set()).add(st.name)
    if not having:
        return False
    for node in M.iter_nodes(stmts):
        for operand, names in _operations(node):
            asked = set().union(*(having.get(n, ()) for n in names))
            if asked and operand is not None and any(
                    a == TD.TOP or isinstance(a, tuple) and (
                        a[0] == "obj" and a[1] in asked or a[0] == "par")
                    for a in unit.of(operand)):
                return True
    return False


def gives_way(stmts, whole, structs) -> None:
    if M.other_is_there() and _misses(stmts, whole.unit(), structs):
        M.give_way()
