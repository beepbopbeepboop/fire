# `ast_rewriter._field_call_init_false`'s shape: the keyword whose value is a
# `False` literal node, found in a list of pairs.
from dataclasses import dataclass


@dataclass
class BoolLit:
    value: bool
    line: int = 0


@dataclass
class Name:
    name: str
    line: int = 0


def init_false(kwargs):
    for kw in kwargs:
        kname = kw[0]
        kval = kw[1]
        if kname == 'init' and isinstance(kval, BoolLit) and not kval.value:
            return True
    return False


def lit_value(node):
    return True if getattr(node, 'value', None) else False


print(lit_value(BoolLit(True)), lit_value(BoolLit(False)))
print(init_false([('init', BoolLit(False, 1)), ('compare', BoolLit(False, 1))]))
print(init_false([('default', Name('None', 1)), ('init', BoolLit(True, 1))]))
