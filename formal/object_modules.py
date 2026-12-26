"""Which module a class or a function of a program in object words is of.

`formal/one_source.py` writes a program and the modules it imports as one file,
where a name of a library may be spelled another way. What Python says of a name
stays what it was: a line

    #: f_of_lib is f of lib

for each variable of a library. A name without one is `__main__`'s own.

`RUNTIME` is what `formal/object_runtime.py` asks for the module of a class. The
class keeps it where it keeps its other variables, under `__module__`; the
program says where that is (`module_slot`), 0 if all are `__main__`'s.

An instance of a class that holds a dict or a tuple in place of being one
(`formal/python_collections.py`) is turned into that by `held`, and
`builtin_base` is the kind of it, -1 for any other class."""

import re

from formal import model as M
from formal.python_classes import ABSTRACT, CACHED
from formal.python_collections import BASE, HELD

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

def P_held(v: Int) -> Int:
    if P_held_slot() == 0 or P_kind(v) != 7:
        return v
    if P_builtin_base(P_get(v, 1)) == -1:
        return v
    return P_get(v, P_held_slot())

def P_mapping(v: Int) -> Int:
    # An object that has `keys` is one: what it has for each of them, in a dict.
    if P_keys_slot() == 0 or P_kind(v) != 7:
        return v
    if P_find_in_class(P_get(v, 1), P_keys_slot()) == UNBOUND:
        return v
    d: Int = P_dict()
    it: Int = P_iter(P_call_attribute(v, P_keys_slot(), "keys", 0, P_block(1), 0))
    e: Int = P_next(it)
    while e != STOP:
        P_dict_put(d, e, P_at(v, e))
        e = P_next(it)
    return d

def P_builtin_base(c: Int) -> Int:
    if P_base_slot() == 0:
        return -1
    b: Int = P_find_in_class(c, P_base_slot())
    if b == UNBOUND:
        return -1
    return P_get(b, 1)

def P_copy_held(o: Int) -> Int:
    if P_held_slot() != 0:
        if P_get(o, P_held_slot()) != UNBOUND:
            P_set(o, P_held_slot(), P_copied(P_get(o, P_held_slot())))
    return o

def P_qualname_of(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 10:
        return P_qualname_of(P_get(v, 1))
    if k == 9:
        return P_function_qualname(P_get(v, 1))
    if k == 7:
        P_wrong(_fire_num_word("'"), v, _fire_num_word("' object has no attribute '__qualname__'"), UNBOUND, _fire_num_word(""))
    if k == 8 and P_qualname_slot() != 0:
        if P_get(v, P_qualname_slot()) != UNBOUND:
            return P_text(P_get(v, P_qualname_slot()))
    return P_name_of(v)

def P_said_type(v: Int) -> Int:
    # A type of a C module has the module in its name where an error says it.
    n: Int = P_type_name(v)
    if P_module_slot() != 0 and P_kind(v) == 7:
        if P_same_text(P_module_of(v), _fire_num_word("collections")) and not P_same_text(n, _fire_num_word("Counter")):
            return P_dotted_name(P_get(v, 1))
    return n

def P_dotted_name(c: Int) -> Int:
    return P_cat(P_cat(P_module_of(c), _fire_num_word(".")), P_qualname_of(c))

def P_shown_name(o: Int) -> Int:
    c: Int = P_get(o, 1)
    if P_is_builtin_class(c) or P_same_text(P_module_of(c), _fire_num_word("__main__")):
        return P_qualname_of(c)
    return P_dotted_name(c)

def P_property(f: Int) -> Int:
    # Its getter, setter and deleter, and where an instance keeps the value of
    # a `cached_property`, 0 for any other.
    p: Int = P_new(15, 4)
    P_set(p, 1, f)
    P_set(p, 2, UNBOUND)
    P_set(p, 3, UNBOUND)
    return P_set(p, 4, 0)

def P_property_of(p: Int, o: Int) -> Int:
    slot: Int = P_get(p, 4)
    if slot == 0:
        return P_call_one(P_get(p, 1), o)
    if P_get(o, slot) == UNBOUND:
        P_set(o, slot, P_call_one(P_get(p, 1), o))
    return P_get(o, slot)

def P_not_abstract(c: Int) -> Int:
    if P_abstract_slot() == 0:
        return 0
    names: Int = P_find_in_class(c, P_abstract_slot())
    if names == UNBOUND:
        return 0
    if P_kind(names) == 0:
        return 0
    return P_raise(_fire_num_word("TypeError"), P_cat(P_cat(P_cat(_fire_num_word("Can't instantiate abstract class "), P_get(c, 1)), _fire_num_word(" without an implementation for abstract method")), P_text(names)))

def P_keeps_out(o: Int, slot: Int, name: Int, verb: Int, v: Int) -> Bool:
    # A property without a setter, and a named tuple, which has no `__dict__`.
    c: Int = P_get(o, 1)
    held: Int = P_find_in_class(c, slot)
    if held != UNBOUND:
        if P_kind(held) == 15:
            if P_get(held, 4) != 0:
                return False
            args: Int = P_block(2)
            P_store(args, 0, o)
            P_store(args, 1, v)
            if v != UNBOUND and P_get(held, 2) != UNBOUND:
                P_call(P_get(held, 2), 2, args, 0)
                return True
            if v == UNBOUND and P_get(held, 3) != UNBOUND:
                P_call(P_get(held, 3), 1, args, 0)
                return True
            if P_is_field(c, name):
                P_raise(_fire_num_word("AttributeError"), P_cat(P_cat(_fire_num_word("can't "), verb), _fire_num_word(" attribute")))
                return True
            verb = P_cat(verb, _fire_num_word("ter"))
            if P_same_text(verb, _fire_num_word("deleteter")):
                verb = _fire_num_word("deleter")
            P_raise(_fire_num_word("AttributeError"), P_cat(P_cat(P_cat(P_cat(P_cat(_fire_num_word("property '"), P_get(P_get(held, 1), 2)), _fire_num_word("' of '")), P_name_of(c)), _fire_num_word("' object has no ")), verb))
            return True
    if P_base_slot() == 0 or slot == P_held_slot():
        return False
    if P_get(c, P_base_slot()) == UNBOUND or P_builtin_base(c) != 6:
        return False
    t: Int = P_cat(_fire_num_word("'"), P_name_of(c))
    if held != UNBOUND:
        P_raise(_fire_num_word("AttributeError"), P_cat(P_cat(P_cat(t, _fire_num_word("' object attribute '")), name), _fire_num_word("' is read-only")))
        return True
    P_raise(_fire_num_word("AttributeError"), P_cat(P_cat(P_cat(t, _fire_num_word("' object has no attribute '")), name), _fire_num_word("' and no __dict__ for setting new attributes")))
    return True

def P_is_field(c: Int, name: Int) -> Bool:
    if P_fields_slot() == 0:
        return False
    fields: Int = P_find_in_class(c, P_fields_slot())
    if P_builtin_base(c) != 6 or fields == UNBOUND:
        return False
    return P_in(P_lit(name), fields)
'''


def property_part(method, properties):
    """What `method` is a part of: `(property, 2 or 3)` for the setter or the
    deleter of a property of its class above it, None for another method."""
    for i, part in ((2, "setter"), (3, "deleter")):
        if [str(d) for d in method.decorators] == [f"{method.name}.{part}"] \
                and method.name in properties:
            return properties[method.name], i
    return None


def is_cached(method) -> bool:
    return [str(d) for d in method.decorators] == [CACHED]


def tables(functions, slots) -> list:
    """What the program says: where a class keeps its module and the rest, by
    the `slots` of its names, and of each function `{id: (module or None, qualified name)}`."""
    def text(name, answers):
        return f"def {M.OBJECT_PREFIX}{name}(id: Int) -> Int:\n" + "".join(
            f"    if id == {i}:\n        return _fire_num_word(\"{a}\")\n"
            for i, a in answers if a is not None) + "    return 0\n"
    return [*(f"def {M.OBJECT_PREFIX}{name}_slot() -> Int:\n"
              f"    return {slots.get(key, 0)}\n" for name, key in (
                  ("module", "__module__"), ("base", BASE), ("held", HELD),
                  ("fields", "_fields"), ("abstract", ABSTRACT),
                  ("keys", "keys"),
                  ("qualname", "__qualname__"))),
            text("function_module", [(i, m) for i, (m, _q) in
                                     functions.items()]),
            text("function_qualname", [(i, q) for i, (_m, q) in
                                       functions.items()])]
