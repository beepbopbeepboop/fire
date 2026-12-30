# The walk that finds walrus binds inside an expression must descend AST
# dataclasses through `dataclasses.fields`: the compiler's own copy asked
# `hasattr(node, "__dataclass_fields__")`, which is False compiled, so a
# walrus in a call argument bound nothing in the self-hosted compiler.
import dataclasses
from dataclasses import dataclass


@dataclass
class Walrus:
    name: str
    value: object


@dataclass
class Call:
    func: object
    args: list


def walk(bound, expr):
    if expr is None:
        return
    if isinstance(expr, Walrus):
        bound.add(expr.name)
        walk(bound, expr.value)
        return
    if isinstance(expr, list):
        for e in expr:
            walk(bound, e)
        return
    if dataclasses.is_dataclass(expr):
        for f in dataclasses.fields(expr):
            walk(bound, getattr(expr, f.name if hasattr(f, 'type') else f, None))


bound = set()
walk(bound, Call(None, [Walrus('a', Call(None, [Walrus('b', None)]))]))
print(sorted(bound))
