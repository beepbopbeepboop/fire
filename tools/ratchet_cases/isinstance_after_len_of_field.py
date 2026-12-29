"""A parameter the compiler types as `list` (here by annotation, self-built by
evidence) can hold a class instance; `isinstance` on it must read its own tag."""


class Tup:
    def __init__(self, elements):
        self.elements = elements


class Name:
    def __init__(self, name):
        self.name = name


def ctype(value: list):
    if isinstance(value, Tup) and len(value.elements) > 0 and all(isinstance(e, Name) for e in value.elements):
        return 'list'
    return 'none'


class Holder:
    def __init__(self):
        self.pairs = [('a', Tup([Name('x'), Name('y')])), ('b', Name('z'))]


def main():
    for pair in Holder().pairs:
        print(pair[0], ctype(pair[1]))
    print(ctype(Tup([])))


main()
