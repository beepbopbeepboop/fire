class Kind:
    NAME = 'kind'


Alias = Kind
plain = len('abc')


def f(rows):
    out = []
    for m, group in rows.items():
        out.append(''.join(f"{s}.{m};" for s in group))
    return out


print(Alias.NAME, plain, f({'a': ['x', 'y']}))
