# An `id()` key read back out of `.items()` / iteration must still be found
# by `in` (module_gen splits its refusal lists by generator / async id).
class F:
    def __init__(self, name):
        self.name = name


def cats(fns):
    gen: dict = {}
    asy: dict = {}
    for f, g, a in fns:
        if g:
            gen[id(f)] = f
        if a:
            asy[id(f)] = f
    only = []
    for i, f in sorted(gen.items(), key=lambda x: (str(x[1].name), x[0])):
        if i not in asy:
            only.append(f.name)
    both = []
    for i, f in gen.items():
        if i in asy:
            both.append(f.name)
    again = []
    for i in gen:
        again.append(i in gen)
    print(only, both, again)


cats([(F("a"), True, False), (F("b"), True, True), (F("c"), False, True)])
