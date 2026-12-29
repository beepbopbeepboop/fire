# Capture-free nested generators (one over a method call, one recursive) move to
# module level; a bool-valued yield over an untypable parameter is accepted; and
# `not` over a word local that holds a list asks its length.


NAMES = ("ab", "zz")


def read(p):
    return "x ab " + p


def has(paths):
    out = []
    for p in paths:
        text = read(p)
        if any(n in text for n in NAMES):
            out.append(p)
    return out


def words(missing):
    def calls(fn):
        for part in fn.split():
            yield part

    def upto(k):
        for i in range(k):
            yield i

    def walk(k):
        yield k
        if k > 0:
            for v in walk(k - 1):
                yield v

    for name in calls("a b"):
        print(name)
    print(list(upto(3)), list(walk(3)))
    print(any(n in missing for n in calls("c d")))


def pick(table, names):
    out = []
    for name in names:
        caps = set(x for x in table if x == name)
        kept = {"caps": caps}
        caps = sorted(kept["caps"])
        if not caps and not name == "q":
            out.append("empty:" + name)
        print(not caps)
        caps = kept["caps"]
    return out


print(has(["q", "r"]))
words("d")
print(pick(["a", "b"], ["a", "zz"]))
