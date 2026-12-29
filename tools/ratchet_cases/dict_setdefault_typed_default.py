class G:
    def __init__(self):
        self.u = {}


def probe(g):
    print(g.u.setdefault('k'))
    print(g.u['k'] is None)
    print(g.u.setdefault('n', None))
    print(g.u['n'] is None)
    print(g.u.setdefault('f', 1.5))
    print(g.u.setdefault('z', 0.0))
    v = g.u.setdefault('w', 0.0)
    print(v is None, v)


probe(G())
