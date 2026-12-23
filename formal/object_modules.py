"""Which module a class or a function of a program in object words is of.

`formal/one_source.py` writes a program and the modules it imports as one file,
where a name of a library may be spelled another way. What Python says of a name
stays what it was: a line

    #: f_of_lib is f of lib

for each variable of a library. A name without one is `__main__`'s own.

`RUNTIME` is what `formal/object_runtime.py` asks for the module of a class. The
class keeps it where it keeps its other variables, under `__module__`; the
program says where that is (`module_slot`), 0 if all are `__main__`'s."""

import re

from formal import model as M

_LINE = re.compile(r"^#: (\w+) is (\w+) of ([\w.]+)$", re.M)


def line(name, own, module) -> str:
    return f"#: {name} is {own} of {module}\n"


def identities(source) -> dict:
    """`{name in the one file: (module, name in it)}`."""
    return {m[1]: (m[3], m[2]) for m in _LINE.finditer(source)}


RUNTIME = r'''
def P_module_of(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 7:
        return P_module_of(P_get(v, 1))
    if k == 10:
        return P_module_of(P_get(v, 1))
    r: Int = 0
    if k == 8:
        if P_is_builtin_class(v):
            return _fire_num_word("builtins")
        if P_module_slot() == 0:
            return _fire_num_word("__main__")
        return P_text(P_get(v, P_module_slot()))
    if k == 9:
        r = P_function_module(P_get(v, 1))
        if r == 0:
            P_die("the module of a lambda is not lowered on this path")
        return r
    if k == 12 or k == 11:
        return _fire_num_word("builtins")
    P_wrong(_fire_num_word("'"), v, _fire_num_word("' object has no attribute '__module__'"), UNBOUND, _fire_num_word(""))
    return 0

def P_qualname_of(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 10:
        return P_qualname_of(P_get(v, 1))
    if k == 9:
        return P_function_qualname(P_get(v, 1))
    if k == 7:
        P_wrong(_fire_num_word("'"), v, _fire_num_word("' object has no attribute '__qualname__'"), UNBOUND, _fire_num_word(""))
    return P_name_of(v)

def P_dotted_name(c: Int) -> Int:
    return P_cat(P_cat(P_module_of(c), _fire_num_word(".")), P_get(c, 1))

def P_shown_name(o: Int) -> Int:
    c: Int = P_get(o, 1)
    if P_is_builtin_class(c) or P_same_text(P_module_of(c), _fire_num_word("__main__")):
        return P_get(c, 1)
    return P_dotted_name(c)
'''


def tables(functions, slot) -> list:
    """What the program says: where a class keeps its module, and of each
    function `{id: (module or None, qualified name)}`."""
    def text(name, answers):
        return f"def {M.OBJECT_PREFIX}{name}(id: Int) -> Int:\n" + "".join(
            f"    if id == {i}:\n        return _fire_num_word(\"{a}\")\n"
            for i, a in answers if a is not None) + "    return 0\n"
    return [f"def {M.OBJECT_PREFIX}module_slot() -> Int:\n    return {slot}\n",
            text("function_module", [(i, m) for i, (m, _q) in
                                     functions.items()]),
            text("function_qualname", [(i, q) for i, (_m, q) in
                                       functions.items()])]
