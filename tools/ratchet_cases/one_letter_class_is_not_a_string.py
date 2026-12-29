# A `class P` must not make the string "P" read as an instance of it.
class P:
    pass


class Holder:
    def __init__(self, v):
        self.v = v


def show(items):
    for it in items:
        print(repr(it), isinstance(it, P))


show(["P", "Q", 1])
show([P().__class__.__name__])
