class Gen:
    def __init__(self):
        self.inferred: dict = {}


def _as_dict(x) -> dict:
    return x


def inferred_of(gen, key, pname):
    _all = getattr(gen, 'inferred', None) or {}
    _fn_types = _as_dict(_all).get(key)
    _ct = _as_dict(_fn_types).get(pname) if _fn_types is not None else None
    if isinstance(_ct, str):
        return _ct
    return 'plain'


g = Gen()
g.inferred['_children'] = {'ppid': 'MojoDict *'}
print(inferred_of(g, '_children', 'ppid'), inferred_of(g, 'nope', 'ppid'),
      inferred_of(g, '_children', 'q'))
