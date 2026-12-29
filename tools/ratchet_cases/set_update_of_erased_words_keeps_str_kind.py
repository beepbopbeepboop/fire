# `setdefault(k, set()).update(got)` over an erased receiver: the strings added
# must stay strings, so membership finds them. The compiler's own
# `alias_multi_kind_locals` is this shape.
class G:
    pass


def alias(gen, key, name):
    tbl = getattr(gen, '_t', None)
    if tbl is None:
        return
    got = tbl.get(name)
    if got:
        tbl.setdefault(key, set()).update(got)


g = G()
g._t = {}
g._t["a"] = {"x", "y"}
alias(g, "B_a", "a")
alias(g, "B_a", "a")
print(sorted(g._t["B_a"]))
k = "x"
s = g._t["B_a"]
print(k in s, "x" in s, len(s), "".join(["x"]) in s)
