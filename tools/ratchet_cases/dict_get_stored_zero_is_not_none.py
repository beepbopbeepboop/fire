# A stored 0 read out of a dict[str, int] is not None: `.get(k) is None` answered
# True for it (local, field, parameter and return value), and `.get(k, None)`
# answered 0 for a missing key.
class G:
    def __init__(self):
        self.d: dict[str, int] = {'a': 0}

    def look(self, k):
        v = self.d.get(k)
        return v is None

    def look_dflt(self, k):
        return self.d.get(k, None) is None


def take(x):
    print('take', x, x is None)


def field():
    g = G()
    print(g.d.get('a') is None, g.d.get('a') is not None, g.d.get('z') is None)
    print(g.look('a'), g.look('z'), g.look_dflt('a'), g.look_dflt('z'))
    n = g.d.get('a')
    m = g.d.get('z')
    print(n is None, n, m is None, m)
    take(n)
    take(m)
    print(n == None, m == 0, n == 0, n + 1, not n, not m)


def local():
    d = {'a': 0}
    v = d.get('a')
    w = d.get('z', None)
    print(v is None, v, w is None, w, d.get('a', None) is None)
    o: int | None = d.get('a')
    print(o is None, o)


def loop(d: dict[str, int]):
    tot = 0
    for k in ['a', 'b', 'c']:
        v = d.get(k)
        if v is not None:
            tot += v
            print('got', k, v)
        else:
            print('none', k)
    print(tot)


def ret(d: dict[str, int], k):
    return d.get(k)


def defaults():
    d = {'a': 0}
    s = d.setdefault('a', 7)
    t = d.get('a', 5)
    p = d.pop('a', None)
    q = d.pop('a', None)
    print(s is None, s, t is None, t, p is None, p, q is None, q)
    e = {'a': 0}
    r = e.pop('a', 3)
    print(r is None, r)


field()
local()
loop({'a': 0, 'b': 3})
print(ret({'a': 0}, 'a'), ret({'a': 0}, 'a') is None, ret({'a': 0}, 'z'), ret({'a': 0}, 'z') is None)
defaults()
