def cut(module_src: str, start: int):
    lines = module_src.splitlines(keepends=True)
    return ''.join(lines[start:])


def main():
    print(repr(cut("a\nb\n  c\n", 1)))
    s = "x\r\ny\n\nz"
    print(s.splitlines(keepends=True))
    print(s.splitlines(True))
    print(s.splitlines(False))
    print(s.splitlines())


main()
