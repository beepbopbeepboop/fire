"""`isinstance(x, accessor().Class)` was silently False: the class operand's
qualifier is a call, so no class name was taken from it."""
from _lazy_module_nodes import Ident, Other

_M = None


def lazy():
    global _M
    if _M is None:
        import _lazy_module_nodes as M
        _M = M
    return _M


def kind(p):
    if isinstance(p, lazy().Ident):
        return "ident " + p.name
    if isinstance(p, (lazy().Ident, lazy().Other)):
        return "tuple " + p.name
    return "value"


print(kind(Ident("a")))
print(kind(Other("b")))
print(kind(3))
