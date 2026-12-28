import re

PREFIX = r'(?:fn|def)'


def head(src: str, kinds: str = r'(?:fn|def|struct)'):
    m = re.compile(r'\b(' + kinds + r')\s+(\w+)\s*\[').search(src)
    print(kinds, m.group(1), m.group(2))


def show(text: str = 'a?\tb "q" \\n', prefix=PREFIX):
    print(text, prefix, len(text))


def main():
    head("struct _ListIter[T]")
    show()


main()
