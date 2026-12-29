# The unify of per-yield-site slot kinds (mojo/middle/coro.py): a None kind
# inside a tuple, read back through a typed row.
def kind(x):
    if x == "nm":
        return 'p'
    if x == "one":
        return 'i'
    return None


def shapes_of(sites: list):
    shapes = []
    for names in sites:
        shapes.append(tuple(kind(e) for e in names))
    return shapes or None


def unify(shapes):
    ar = 0
    for s in shapes:
        if len(s) > ar:
            ar = len(s)
    out: list = []
    for i in range(ar):
        slot: str = ''
        for s in shapes:
            row: list[str] = s
            if i < len(row):
                kk: str = row[i]
                if kk:
                    if slot and slot != kk:
                        return None
                    slot = kk
        out.append(slot)
    return out


TABLE = {'p': 'char *', 'i': 'int', None: 'word'}


def show(kinds):
    if kinds is None:
        print("none")
        return
    for k in range(len(kinds)):
        ks: str = kinds[k]
        print(TABLE[ks] if len(ks) else 'word')


show(unify(shapes_of([["nm", "X", "one"], ["X", "X"]])))
show(unify(shapes_of([["nm"], ["one"]])))
