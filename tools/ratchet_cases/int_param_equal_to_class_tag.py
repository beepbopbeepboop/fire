# An `int` parameter that equals a class type tag is still spelled as a number.
class AssertStmt:
    def __init__(self):
        self.x = 1


def spell(v: int) -> str:
    print(v)
    print(f"{v} {v!r}")
    print(repr(v), "%s" % v)
    return str(v)


def main():
    a = AssertStmt()
    print(spell(1936898126), a.x)


main()
