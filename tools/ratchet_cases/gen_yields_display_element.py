"""A generator re-yielding the elements of a tuple of tuples yields lists."""


def names():
    for parts in (('a', 'b', 'c'), ('d',), ('e', 'f')):
        yield parts


def rows():
    for row in [['a'], ['b', 'c']]:
        for cell in row:
            yield cell


for p in names():
    print(p)
for c in rows():
    print(c)
