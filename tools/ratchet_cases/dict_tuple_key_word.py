# A TUPLE dict key held in an untyped variable is keyed by its CONTENT and
# reads back as the tuple. The word-key path used to store the tuple's repr
# TEXT while the literal/`_kw` paths store `mojo_dict_key_for`'s content
# key: one logical key, two domains — the literal read missed the
# word-stored entry, and iteration yielded the text instead of the tuple.
# The word key now rides the `_kw` twins, and `_kw_kind` covers the box
# kinds (str box, None box, boxed container, bytes) the text spelling used
# to answer, so no key changes domain by the routing.
def store_word(d, k, v):
    d[k] = v


def main():
    d = {}
    store_word(d, ('a', 1), 'v')
    print(d[('a', 1)])
    print(('a', 1) in d)
    for k in d:
        print(k, type(k))
    d[('b', 2)] = 'w'
    print(len(d))
    print(d.get(('b', 2), 'miss'))
    d2 = {}
    store_word(d2, ('x', 2), 1)
    store_word(d2, ('x', 2), 2)
    print(len(d2), d2[('x', 2)])
    dn = {}
    store_word(dn, (('x', 1), 2), 'deep')
    print(dn[(('x', 1), 2)])
    m = {}
    s = 3000000000
    s = 'sk'
    store_word(m, s, 6)
    print(m['sk'])
    store_word(m, None, 'n')
    print(m[None])
    store_word(m, 5, 'five')
    print(m[5])
    store_word(m, '5', 'strfive')
    print(len(m))
    for k in m:
        print(repr(k))


main()