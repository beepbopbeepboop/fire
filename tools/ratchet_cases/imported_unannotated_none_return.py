import _word_none_module as m


def show():
    owner = m.Owner()
    for n in ['a', 'zz']:
        print(m.lookup(owner, n) is not None, m.lookup(owner, n) is None)
        x = m.lookup(owner, n)
        print(x is None, x is not None)


show()
