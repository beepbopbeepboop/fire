# `getattr(obj, "field", None) or {}` / `or ()` where the field is another
# container kind: the local holds whichever was picked and must be read as it.
class G:
    def __init__(self):
        self.seen: set = set()
        self.names: list = []
        self.table: dict = {}


def check(g, k):
    a = getattr(g, 'seen', None) or {}
    b = getattr(g, 'seen', None) or ()
    c = g.seen or []
    d = g.names or {}
    e = g.table or ()
    print(k in a, k in b, k in c, k in d, k in e)
    print(len(a), len(b), len(c), len(d), len(e))


def main():
    g = G()
    check(g, 'x')
    g.seen.add('x')
    g.seen.add('y')
    g.names.append('x')
    g.table['x'] = 1
    check(g, 'x')
    check(g, 'zz')


main()
