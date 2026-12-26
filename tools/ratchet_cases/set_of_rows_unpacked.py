"""A `for` or a comprehension that takes the elements of a SET apart: the two names
were written as one C name, `module, _name = mojo_set_iter_val_int (...)`."""
s = {(1, "x"), (2, "y")}
print(sorted(v * k for k, v in s))
n = 0
for a, b in s:
    n += a
print(n)
t = ""
for a, b in frozenset([("p", 1), ("p", 1)]):
    t += a * b
print(t)
for (a,) in {(9,)}:
    print(a)
print({b for a, b in {(1, 2), (3, 2)}})
def g(rows):
    for a, *rest in rows:
        print(a, rest)
g({(1, 2, 3)})
for a, b in {"xy"}:
    print(a, b)
for (a, b), c in {((1, 2), 3)}:
    print(a, b, c)
try:
    for a, b in {1}:
        print(a)
except TypeError as e:
    print("TypeError")
try:
    for a, b in {(1, 2, 3)}:
        print(a)
except ValueError:
    print("ValueError")
for a, b in set():
    print("never")
def f(pairs, k):
    module = None
    for p in pairs:
        module = str(p) if k else None
        if module is not None:
            k = 0
    out = set()
    for p in pairs:
        out.add(p)
    return sorted({module for module, _name in out}), k
print(f([(1, 2), (3, 4)], 1))
def h(out):
    return sorted([a for a, b in out]), sorted([a + b for (a, b) in out if a > 1]), {a: b for a, b in out} == {1: 2, 3: 4}
print(h({(1, 2), (3, 4)}))
