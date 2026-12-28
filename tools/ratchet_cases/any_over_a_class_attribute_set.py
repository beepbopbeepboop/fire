"""`any(w in name for w in obj.SET)` over a class-attribute frozenset, read
through an untyped receiver."""


class Gen:
    SKIP = frozenset({
        'Dict', 'List', 'Set', 'Array',
        'Map', 'Tuple', 'Pointer',
    })


def skipped(gen, nm):
    return any(w in nm for w in gen.SKIP)


def walk(gen, names):
    out = []
    for nm in names:
        if (nm.startswith('_') or any(w in nm for w in gen.SKIP)):
            continue
        out.append(nm)
    return out


def main():
    g = Gen()
    print(skipped(g, "R123"), skipped(g, "MyList"))
    print(walk(g, ["R1", "_x", "DictThing", "Q"]))
    print(len(g.SKIP), 'Map' in g.SKIP)


main()
