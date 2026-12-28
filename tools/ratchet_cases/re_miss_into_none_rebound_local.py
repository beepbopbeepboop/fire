import re


def check(src: str) -> None:
    a = re.search(r'(?m)^\s*T\s*=(?!=)', src)
    if a is not None:
        prefix = src[:a.start()]
        if prefix.count('(') > prefix.count(')'):
            a = None
    print(a is None, bool(a))


def main():
    check("struct X:\n    pass\n")
    check("f(\n T = 1)\n")
    check("T = 1\n")


main()
