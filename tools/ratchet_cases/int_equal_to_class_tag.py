# An int that equals a class type tag still prints as a number.
from _int_tag_module import tag_of


class AssertStmt:
    def __init__(self):
        self.x = 1


def mine() -> int:
    return 1936898126


def main():
    a = AssertStmt()
    t = tag_of('AssertStmt')
    print(f"{mine()} {t} {a.x}")
    print(mine(), str(t))


main()
