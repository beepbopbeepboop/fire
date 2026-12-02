enum Mistyped:
    a, b

    comptime _enum_is_exhaustive = 5


def main():
    var value: Mistyped = Mistyped.b
    return 0