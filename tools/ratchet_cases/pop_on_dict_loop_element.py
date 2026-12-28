# A loop element that is a dict keeps dict methods (not the list-only path).
class Gen:
    def __init__(self):
        self.types: dict[str, list] = {}
        self.tagged: dict = {}
        self.slots: dict[str, list] = {}


def note(gen, tname, v):
    for tbl in (gen.types, gen.tagged, gen.slots):
        if v in tbl:
            tbl[tname] = tbl[v]
        else:
            tbl.pop(tname, None)


def main():
    g = Gen()
    g.types["a"] = [1]
    g.tagged["x"] = [2]
    note(g, "x", "a")
    print(sorted(g.types), sorted(g.tagged), sorted(g.slots))


main()
