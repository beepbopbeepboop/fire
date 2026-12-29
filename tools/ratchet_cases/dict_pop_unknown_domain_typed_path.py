# An unknown-domain `.pop` with no default took the typed path: a miss
# answered 0 instead of raising KeyError (exit 0 where CPython exits 1), and
# the raw slot word it answered read a stored 0 as None (`v is None` took the
# generic identity arm, and a stored None's raw word IS 0). The fix gives the
# unknown domain the `.get` precedent's shape: a boxed read that answers the
# hit by the slot's own kind and RAISES the real catchable KeyError on a
# miss, with FLAG_INT_READ on the result word so the `is None` test asks the
# box's kind. The same shape for the unknown domain's scalar setdefault, whose
# typed spelling conflated a stored None with the integer 0 the same way.
# (Doc deleted with the fix.)
class Gen:
    def __init__(self):
        self.u = {}
        self.u['a'] = 0

    def miss(self, g):
        v = g.u.pop('z')                # CPython: KeyError: 'z'
        return 'no-raise', v

    def pop_look(self, g):
        v = g.u.pop('a')
        return v is None, v

    def sd_look(self, g):
        v = g.u.setdefault('b', 0)
        return v is None, v


class Domains:
    # The same no-default pop over the other three key domains of an
    # unobserved dict: the None key (keykind 3), the bytes key domain and an
    # integer word key (the `_kw` twin), each raising its own KeyError
    # spelling on a miss and answering the stored value on a hit.
    def __init__(self):
        self.u = {}

    def hits(self, g):
        g.u['a'] = 0
        g.u[None] = 5
        g.u[b'k'] = 7
        g.u[3] = 9
        print(g.u.pop('a'))
        print(g.u.pop(None))
        print(g.u.pop(b'k'))
        print(g.u.pop(3))
        print(len(g.u))

    def kinds(self, g):
        # A stored None pops as None, a stored 0 does not.
        g.u['n'] = None
        g.u['z'] = 0
        v = g.u.pop('n')
        w = g.u.pop('z')
        print(v is None, w is None, v, w)

    def sd(self, g):
        # The unknown-domain setdefault: a stored None hits as None, a miss
        # inserts the default and answers it.
        g.u['e'] = None
        print(g.u.setdefault('e', 1) is None)
        print(g.u.setdefault('m', 0))
        print(g.u['m'])

    def wordkey(self, g, i):
        try:
            g.u.pop(i)
        except KeyError as e:
            print('caught', e)

    def catch(self, g):
        try:
            g.u.pop('nope')
        except KeyError as e:
            print('caught', e)
        try:
            g.u.pop(None)
        except KeyError as e:
            print('caught', e)
        try:
            g.u.pop(b'nope')
        except KeyError as e:
            print('caught', e)


def main():
    g = Gen()
    # The two non-raising rows first: the doc's miss row ends the program in
    # both engines (the ratchet compares stdout and the exit code, and a raise
    # after these two lines still compares equal -- the miss row must RAISE).
    print(g.pop_look(g))
    print(g.sd_look(g))
    d = Domains()
    d.hits(d)
    d.kinds(d)
    d.sd(d)
    d.wordkey(d, 42)
    d.catch(d)
    print(g.miss(g))


main()
