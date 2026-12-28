"""An object read through a `str`-typed place, passed on to a tagged parameter.

`d.get(k, "text")` over a dict of objects is typed `char *`, so the stored
object went on inside a str box:
isinstance saw through it, and the field read printed the box as text. The
self-built compiler died on `xs[i]` of a list element this way."""
class Ty:
    def __init__(self, name: str):
        self.name: str = name


class Gen:
    def __init__(self):
        self.tab: dict[str, Ty] = {}


def put(gen, key, value):
    if value is None:
        gen.tab.pop(key, None)
        return
    if isinstance(value, Ty):
        gen.tab[key] = value
        return
    if isinstance(value, str):
        gen.tab[key] = Ty(value)


def inherit(gen, dst, src):
    put(gen, dst, gen.tab.get(src, "int64_t"))


def main():
    g = Gen()
    g.tab["a"] = Ty("list")
    inherit(g, "b", "a")
    inherit(g, "c", "zz")
    put(g, "a", None)
    put(g, "d", "set")
    put(g, "e", Ty("x"))
    v = g.tab["b"]
    print(v.name)
    print(g.tab["c"].name)
    # the default itself, used directly, is still text
    miss = g.tab.get("zz", "none")
    print(miss, miss == "none", isinstance(miss, str))
    k = "q" + str(len(g.tab))
    print(f"<{g.tab.get('zz', k)}>", len(g.tab.get("zz", k)))


main()
