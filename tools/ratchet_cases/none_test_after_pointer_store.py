# `x = None`, then a pointer-returning call, then `x is None`: the NULL is None.
class Node:
    def __init__(self, name: str):
        self.name = name


class Table:
    def __init__(self):
        self.items: list = [Node('a')]

    def find(self, name: str):
        for n in self.items:
            if n.name == name:
                return n
        return None


def look(t, name, stmts):
    found = None
    for s in stmts:
        if s.name == name:
            found = s
            break
    if found is None:
        try:
            found = t.find(name)
        except Exception:
            found = None
    if found is None:
        print('missing', name)
        return
    print('found', found.name, found is not None)


def main():
    t = Table()
    look(t, 'a', [])
    look(t, 'b', [])
    look(t, 'c', [Node('c')])


main()
