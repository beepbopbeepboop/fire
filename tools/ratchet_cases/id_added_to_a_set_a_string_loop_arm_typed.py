# `for cid in handles[hn]` compiles a file-lines arm whose `cid` is a str, so the
# set was typed `str` and the `id()` words the other arms add went in as the text
# at those addresses.
class N:
    def __init__(self, name):
        self.name = name


def run(items):
    handles = {}
    for n in items:
        handles.setdefault(n.name, []).append(id(n))
    seen = set()
    for hn in handles:
        if len(handles[hn]) != 1:
            continue
        for cid in handles[hn]:
            seen.add(cid)
    for n in items:
        print(id(n) in seen)
    print(len(seen))


run([N("a"), N("b"), N("c"), N("c")])
