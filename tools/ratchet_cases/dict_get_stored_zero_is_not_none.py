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


# The four shapes the 2026-12-29 fix left open -- the dict-read-of-zero-
# is-None remainder (unknown value domain, field, module global, int
# parameter), each measured with a dict {'a': 0} -- plus the class-body
# dict literal it wrote up as a separate defect. One function per item.

# 1. Unknown value domain: an unannotated dict attribute, read through an
#    untyped parameter -- the self-built compiler's own shape.
class Gen:
    def __init__(self):
        self.u = {}
        self.u['a'] = 0

    def check(self, g):
        v = g.u.get('a')
        return v is None

    def show(self, g):
        print(g.u.get('a'), g.u.get('z'))


def unknown_domain():
    g = Gen()
    print(g.check(g))
    g.show(g)


# 2. Field: a dict read stored into a field, then the field tested -- both
#    the `self.<f> = ...` store and the bare-receiver one.
class G2:
    def __init__(self):
        self.d = {'a': 0}

    def store_in(self):
        self.slot = self.d.get('a')

    def check_slot(self):
        return self.slot is None


def field_read():
    g = G2()
    g.store_in()
    print(g.check_slot(), g.slot is None, g.slot)
    h = G2()
    h.d = {'a': 0}
    h.slot = h.d.get('a')
    print(h.slot is None, h.slot)
    h2 = G2()
    h2.d = {'a': 0}
    h2.slot = h2.d.get('z')
    print(h2.slot is None, h2.slot)


# 3. Module global: a toplevel dict read, tested inside a function.
M2 = {'a': 0}
top2 = M2.get('a')


def use_top2():
    return top2 is None


def show_top2():
    print(top2)


def module_global():
    print(use_top2(), top2 is None)
    show_top2()


# 4. An `x: int` parameter handed a missing read: the annotation is wrong in
#    the source, but CPython still answers True.
def take_int(x: int):
    return x is None


def int_param():
    d = {'a': 0}
    print(take_int(d.get('z')), take_int(d.get('a')), take_int(5),
          take_int(None))


# The class-body dict literal: empty at run time, `C2.d['b']` raised KeyError.
class C2:
    d: dict[str, int] = {'a': 0, 'b': 2}


class E2:
    e = {'n': None, 's': 'x', 'f': 1.5, 't': True}


def classattr_dict():
    print(len(C2.d), C2.d['b'], C2.d['a'], C2.d.get('z') is None,
          C2.d.get('a') is None)
    print(len(E2.e), E2.e['n'], E2.e['s'], E2.e['f'], E2.e['t'],
          E2.e['n'] is None, E2.e.get('z') is None)


field()
local()
loop({'a': 0, 'b': 3})
print(ret({'a': 0}, 'a'), ret({'a': 0}, 'a') is None, ret({'a': 0}, 'z'), ret({'a': 0}, 'z') is None)
defaults()
unknown_domain()
field_read()
module_global()
int_param()
classattr_dict()
