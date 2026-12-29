# A nested def's unannotated parameter that the body only iterates and measures,
# fed a str, is still a str. Today it is inferred from the body alone, and a
# literal reaching it as a word is iterated as a list (SIGSEGV).
class Part:
    def __init__(self, text: str):
        self.text: str = text


def parse(s: str) -> list:
    return [Part(s), Part(s + "!")]


def lower(fmt: str, prefix: str) -> list:
    parts = parse(fmt)

    def lit(text):
        body = prefix
        for ch in text:
            body += "\\%03o" % (ord(ch) & 0xFF)
        return body + str(len(text))

    out = [lit(fmt)]
    for p in parts:
        out.append(lit(p.text))
    return out


print(lower("ab", ">"))
