# `d.get(k) if c else None` over a dict of dicts: a miss is None too.

class G:
    def __init__(self):
        self.api: dict[str, dict] = {}

def f(g, v, t):
    x = g.api.get(v)
    print(x is None, x is not None)
    y = (g.api.get(v) if t else None)
    print(y is None, y is not None)

def main():
    g = G()
    g.api['a'] = {'base': 'bb'}
    f(g, 'a', True)
    f(g, 'z', True)
    f(g, 'z', False)

main()
