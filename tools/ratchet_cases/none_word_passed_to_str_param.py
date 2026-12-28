def sib(m):
    return {'a': 2}, m.replace('.', '_')


def reg_sym(name, qual: str):
    print(f"{qual}_{name}" if qual else name)


def register(mods):
    for m in mods:
        q = None
        if m.startswith('s'):
            exports, q = sib(m)
        else:
            exports = {'b': 1}
        for k in exports:
            reg_sym(k, q)


def main():
    register(['std', 'sys.x', 'other'])


main()
