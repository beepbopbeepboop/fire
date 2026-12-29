# A builtin called as a bare statement takes the builtin lowering. The
# compiler's own table of builtin names must be built in a way the compiled
# compiler can evaluate, so both shapes are here.
NAMES = frozenset((
    'abs hash id iter '
    'setattr sorted'
).split())


def go(x, o):
    abs(x)
    hash(x)
    callable(o)
    sorted(o)
    iter(o)


class P:
    def __init__(self):
        self.a = 0


p = P()
go(1, [2])
setattr(p, "a", 3)
print(p.a, "hash" in NAMES, "setattr" in NAMES, "zip" in NAMES, len(NAMES))
