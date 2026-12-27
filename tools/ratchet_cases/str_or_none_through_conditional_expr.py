"""A local that is a string or None, carried through `x if x is not None else x`,
stays that string when it reaches a `str` parameter."""


def as_str(v) -> str:
    return v


class Gen:
    def __init__(self):
        self.types = {"a": "char *"}
        self.out = []

    def elem_of(self, name: str) -> str:
        if name not in self.types:
            return 'int64_t'
        return self.types[name]

    def declare(self, name: str, ctype: str):
        self.out.append(f"{ctype} {name};")


def loop(gen, it_val, var, is_tuple, shared):
    elem = None if is_tuple else gen.elem_of(it_val)
    if not is_tuple and not shared:
        unknown = elem is None or as_str(elem) == ''
        if unknown:
            solved = as_str(gen.types.get(it_val, ''))
            if solved and solved.endswith('*'):
                elem = solved
    if is_tuple:
        gen.declare(var, 'tuple')
    else:
        ctype = as_str(elem) if elem is not None else elem
        if shared and ctype is None:
            ctype = as_str(gen.types.get(var)) or 'int64_t'
        gen.declare(var, ctype)


def main():
    gen = Gen()
    loop(gen, "a", "item", False, False)
    loop(gen, "b", "other", False, False)
    loop(gen, "b", "pair", True, False)
    print(gen.out)


main()
