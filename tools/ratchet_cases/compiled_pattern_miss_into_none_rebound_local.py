import re

PAT = re.compile('T')


def check(src: str) -> None:
    a = PAT.search(src)
    if a is not None:
        if a.start() > 3:
            a = None
    print(a is None, bool(a))
    p = re.compile('T')
    b = p.match(src)
    if b is not None:
        b = None
    print(b is None, bool(b))


def main():
    check("xx")
    check("T = 1\n")


main()
