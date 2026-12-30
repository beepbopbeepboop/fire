# A no-default `.pop` on a KNOWN- or MIXED-domain dict answered the domain's
# zero on a miss instead of raising KeyError (exit 0 where CPython exits 1,
# and a `try`/`except KeyError` never fired). The fix routes every no-default
# pop to a raising spelling: the known domain keeps its typed hit word
# (`mojo_dict_pop_<kind>_raise`), the mixed domain its boxed hit word
# (`mojo_dict_pop_boxed_raise`), and only the miss differs -- it raises the
# real catchable KeyError the subscript and `del` families raise.
# (Doc deleted with the fix.)
class Known:
    def __init__(self):
        self.d = {"a": 0}

    def hit(self, g):
        # The hit row: unchanged by the fix, CPython prints `0`.
        print(g.d.pop("a"))

    def miss(self, g):
        # The doc's own miss row: CPython raises `KeyError: 'z'` here, and the
        # compiled path used to print `0` and carry on.
        print(g.d.pop("z"))


class Mixed:
    def __init__(self):
        self.m = {None: 1, "x": ""}

    def hit(self, g):
        # The mixed hit rows: the boxed word the slot's own kind answers.
        print(g.m.pop("x"))
        print(g.m.pop(None))

    def miss(self, g):
        # The doc's mixed miss row: CPython raises `KeyError: 'zz'` and never
        # reaches the `len` row; the compiled path printed `0` and `2`.
        print(g.m.pop("zz"))
        print(len(g.m))


def main():
    k = Known()
    m = Mixed()
    # The hit rows first: nothing a hit sees changes.
    k.hit(k)
    m.hit(m)
    # The other key domains of a known dict: the None key (keykind 3) and the
    # bytes-key domain, each raising its own KeyError spelling on a miss.
    nd = {}
    nd[None] = 5
    print(nd.pop(None))
    bd = {}
    bd[b"k"] = 7
    print(bd.pop(b"k"))
    wk = {}
    wk[3] = 9
    print(wk.pop(3))
    # The catch rows pin the raise is the real catchable KeyError, in every
    # key domain and both dict domains.
    try:
        k.d.pop("nope")
    except KeyError as e:
        print("caught", e)
    try:
        nd.pop(None)
    except KeyError as e:
        print("caught", e)
    try:
        bd.pop(b"nope")
    except KeyError as e:
        print("caught", e)
    try:
        wk.pop(4)
    except KeyError as e:
        print("caught", e)
    try:
        m.miss(m)
    except KeyError as e:
        print("caught", e)
    # The miss row last, uncaught: it ends the program in BOTH engines (the
    # ratchet compares stdout and the exit code, and a raise after the hit
    # rows still compares equal -- the miss row must RAISE).
    k.miss(k)


main()
