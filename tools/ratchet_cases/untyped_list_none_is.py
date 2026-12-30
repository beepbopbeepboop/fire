"""`found = [None]` read inside a nested def: `found[0] is None` must be True."""


def first_of(items):
    found = [None]

    def scan():
        for item in items:
            if found[0] is None:
                found[0] = item
            elif found[0] != item:
                found[0] = '<conflict>'

    scan()
    return found[0]


def flags():
    cell = [None]

    def show():
        print(cell[0] is None, cell[0] is not None, cell[0] == None)

    show()
    cell[0] = 'x'
    show()


print(first_of(['a']))
print(first_of(['a', 'b']))
print(first_of([]))
flags()
