# A string aliased inside an `elif` body must not be freed with the loop local.
def a(text: str, at: int) -> bool:
    i: int = 0
    quote: str = ''
    while i < at:
        ch: str = text[i:i + 1]
        if quote != '':
            if ch == quote:
                quote = ''
        elif ch == '"' or ch == "'":
            quote = ch
        i = i + 1
    return quote != ''


def b(text: str, at: int) -> bool:
    quote: str = ''
    quote = text[0:1]
    return quote != ''


def c(text: str, at: int) -> bool:
    quote: str = ''
    for i in range(at):
        if text[i:i + 1] == '"':
            quote = '"'
    return quote != ''


def d(text: str, at: int) -> bool:
    quote: str = ''
    i: int = text.rfind('\n', 0, at) + 1
    print('  start', i)
    while i < at:
        ch = text[i:i + 1]
        if ch == '"':
            quote = ch
        i = i + 1
    print('  quote', repr(quote), quote != '')
    return quote != ''


def main():
    for f in [a, b, c, d]:
        print(f('"ab hash', 4))
    print(a('"ab hash', 4), b('"x', 1), c('"ab', 2), d('"ab hash', 4))


main()
