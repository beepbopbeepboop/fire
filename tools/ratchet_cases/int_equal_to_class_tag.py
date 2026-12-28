# An int that equals a class type tag still prints as a number -- from a
# local, a struct field, a container element and an `-> int` result, the four
# sources the int-equal-to-class-tag printing bug named (the class handle
# representation closed the collision at the word level; before
# it, every one of these printed <class 'AssertStmt'>).
from _int_tag_module import tag_of


class AssertStmt:
    def __init__(self):
        self.x = 1


class Holder:
    def __init__(self, n):
        self.n = n


def mine() -> int:
    return 1936898126


def main():
    a = AssertStmt()
    t = tag_of('AssertStmt')
    v = 1936898126
    h = Holder(1936898126)
    xs = [1936898126]
    print(f"{mine()} {t} {a.x}")
    print(mine(), str(t))
    print(v, repr(v))
    print(h.n, f"{h.n}")
    print(xs[0], repr(xs[0]))


main()
