"""A parameter whose default is one kind of container and that the body binds to
another: `roots=()` and then `roots = set(roots or ())`."""
def names(stmt, roots=()):
    roots = set(roots or ())
    if stmt in roots:
        return "seen", sorted(roots)
    return len(roots), sorted(roots)
def table(x=()):
    x = {1: 2, "k": x}
    return x
def rows(x={}):
    if not x:
        x = [("a", 1)]
    return list(x)
class C:
    def of(self, stmt, roots=()):
        roots = set(roots or ())
        return stmt in roots, len(roots)
    def twice(self, roots=[]):
        return self.of(1, roots), self.of(1)
print(names(1), names(1, (2, 3)), names(2, [5, 2]), names("a", {"a"}))
print(table(), table((1,)), rows(), rows({5: 6}))
print(C().of(1), C().of(1, (1, 2)), C().twice(), C().twice([1]))
def kept(k, r=()):
    if k:
        r = {"a": k}
    return r
print(kept(0), kept(3), kept(0, 7), kept(0, "s"), kept(3)["a"], len(kept(0)))
if kept(0):
    print("never")
