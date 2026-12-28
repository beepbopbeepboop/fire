"""An object that came out of a dict by `.get`, through a function that may also
answer None, is still an instance of its class."""


class Type:
    def __init__(self, name: str):
        self.kind: str = "int"
        self.name: str = name


def _type_name(t: Type) -> str:
    return t.name


def spelling_of(v) -> str:
    if isinstance(v, Type):
        return _type_name(v)
    return ''


def elem_name(elem) -> str:
    sp = spelling_of(elem)
    if sp:
        return sp
    return str(elem)


class Gen:
    def __init__(self):
        self.types = {}

    def stored(self, name: str):
        return self.types.get(name)

    def elem_of(self, name: str) -> str:
        if name not in self.types:
            return 'none'
        v = self.stored(name)
        if not v:
            return 'empty'
        return elem_name(v)


def put(gen, name, value):
    gen.types[name] = value


def main():
    gen = Gen()
    gen.types["a"] = Type("int64_t")
    gen.types["s"] = "char *"
    put(gen, "p", Type("size_t"))
    put(gen, "q", "double")
    for key in ["a", "c", "s", "p", "q"]:
        print(gen.elem_of(key))
    print(elem_name("char *"))
    print(elem_name(7))


main()
