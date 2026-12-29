# An index or needle that reaches its use as an untyped word may be a box: a
# str box for `list.index`, an int box (the zero in an unpacked tuple) for a
# subscript.


def position(names, pairs):
    have = list(names.get('f') or [])
    if len(have) != 2:
        have = ['_p' + str(i) for i in range(2)]
    for key, value in pairs:
        if key in have:
            print(have.index(key), value)


def blocks(node):
    out = [(node, 'body', -1)]
    for i in range(len(node)):
        out.append((node, 'arms', i))
    return out


def main():
    position({'f': [''.join(['o', 'ne']), 'items']},
             [(''.join(['it', 'ems']), 1)])
    for owner, attr, idx in blocks(['c', 'd']):
        if attr == 'arms':
            arms = list(owner)
            if idx < len(arms):
                print(idx, arms[idx])


main()
