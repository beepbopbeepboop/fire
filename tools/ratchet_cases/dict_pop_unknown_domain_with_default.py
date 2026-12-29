# An unknown-domain `.pop(key, default)` used to answer an UNMARKED word:
# a 0/NULL literal default read as None (`v is None` took the generic
# identity arm, because the bare 0 is also the None/NULL word). The fix
# routes the unknown-domain scalar pop to the tagged spelling, which answers
# a hit by the slot's own kind (a kind-4 None slot answers the shared None
# box) and the default boxed by its own kind on a miss, and marks the result
# word FLAG_INT_READ so `is None` asks the box's kind. (Doc deleted with
# the fix.)
class Gen:
    def __init__(self):
        self.u = {}


def main():
    g = Gen()
    # miss row: a miss answers the default, which is a value, not None.
    v = g.u.pop('z', 0)
    print(v is None, v)
    # stored-None hit row.
    g.u['n'] = None
    w = g.u.pop('n', 1)
    print(w is None, w)
    # stored-0 hit row.
    g.u['z'] = 0
    x = g.u.pop('z', 1)
    print(x is None, x)
    # guard: a None default must stay None on both a hit (typed value) and a miss.
    g.u['a'] = 5
    y = g.u.pop('a', None)
    print(y is None, y)
    z = g.u.pop('missing', None)
    print(z is None, z)


main()
