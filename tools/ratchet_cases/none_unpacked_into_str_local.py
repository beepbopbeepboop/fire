# `a, b = None, None` into a local declared `char *` stored the None box's
# address cast to a string: `repr` showed '\x01' and `is None` still held.
class Handler:
    name: str = ''

    def __init__(self, name: str):
        self.name = name


def ident(word: str) -> str:
    return word.strip()


def parse(words):
    exc_type, exc_name = None, None
    if len(words) > 1:
        exc_type = words[0]
        exc_name = ident(words[1])
    return Handler(name=exc_name)


def main():
    h = parse(['a'])
    print(h.name is None, repr(h.name))
    print(repr(parse(['a', ' b ']).name))


main()
