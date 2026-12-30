# The element kind of a display of displays is merged as a string. A set of
# ('list', kind) tuples keeps one entry per object compiled, so two equal inner
# lists never merged and the self-hosted compiler left the loop variable of
# `for x in (['a'], ['b'])` untyped.
class Lst:
    def __init__(self, elements):
        self.elements = elements


class Str:
    def __init__(self):
        self.elements = []


def as_str(v) -> str:
    return v


def display_elem_kind(expr) -> str:
    scalars: set = set()
    inners: set = set()
    for e in expr.elements:
        if isinstance(e, Lst):
            ik = display_elem_kind(e)
            if ik:
                inners.add('*' if ik.startswith('[') else ik)
        else:
            k = literal_kind(e)
            if k:
                scalars.add(as_str(k))
    if len(scalars) == 1 and not inners:
        return as_str(list(scalars)[0])
    if len(inners) == 1 and not scalars:
        ik = as_str(list(inners)[0])
        return '' if ik == '*' else '[' + ik
    return ''


def literal_kind(expr) -> str | None:
    if isinstance(expr, Str):
        return 'p'
    if isinstance(expr, Lst):
        k = display_elem_kind(expr)
        if not k:
            return None
        if k.startswith('['):
            return ('list', ('list', k[1:]))
        return ('list', k)
    return None


def loop_kind(it) -> str:
    env: dict = {}
    ek = None
    if isinstance(it, Lst):
        dk: str = display_elem_kind(it)
        if dk.startswith('['):
            env['x'] = ('list', dk[1:])
        elif dk:
            ek = dk
    if isinstance(ek, str):
        env['x'] = ek
    if 'x' not in env:
        return 'none'
    v = env['x']
    if isinstance(v, tuple):
        return as_str(v[0])
    return as_str(v)


def main():
    a = Lst([Str()])
    b = Lst([Str()])
    print(display_elem_kind(Lst([a, b])))
    print(loop_kind(Lst([a])))
    print(loop_kind(Lst([a, b])))
    print(loop_kind(Lst([Str(), Str()])))
    print(repr(display_elem_kind(Lst([a, Str()]))))


main()
