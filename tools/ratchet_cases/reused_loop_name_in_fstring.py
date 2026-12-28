# A name bound to a string and then to the elements of a locally built list
# is held as a boxed word; an f-string must read the box, not cast it to text
# (the self-hosted compiler emitted `_funcptr_` with no function name).


class Gen:
    def __init__(self):
        self.tables = {}


def as_s(e: object) -> str:
    return e


def emit(gen, names, parts):
    for n in names:
        cn = as_s(n)
        if gen.tables.get(cn):
            parts.append("first " + cn)
    picked = []
    for n in names:
        cn = as_s(n)
        if gen.tables.get(cn):
            picked.append(cn)
    if picked:
        for cn in picked:
            parts.append(f"  set (_funcptr_{cn}, 'b');")


def main():
    g = Gen()
    g.tables["main_lambda_1"] = "bool"
    parts = []
    emit(g, sorted(set(["main_lambda_1", "q"])), parts)
    for p in parts:
        print(p)


main()
