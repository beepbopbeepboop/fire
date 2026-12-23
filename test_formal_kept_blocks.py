#!/usr/bin/env python3
"""A container a module variable holds, or a library answers, is not lost with
the frame of the call that made it (`formal/kept_blocks.py`).

`clob` writes over the stack below the call that made each one. The expected
output is what CPython prints for the same program.

    python3 test_formal_kept_blocks.py [case ...]
"""

import sys

import test_formal_operators as O

LIB = '''def get():
    return {"ab": 5, "cd": 6}


def lst():
    return [4, 5, 6]


def nested():
    return [[1], [2, 3]]


def tup():
    a = (8, 9)
    return a


def comp(n):
    return [i for i in range(n)]


D = {"a": 1, "b": 4}
KEPT = [0]


def rebind(x):
    global D
    D = {"a": 8, "b": 9}
    if x:
        return D["a"]
    return 0


def both():
    return D["a"] * 10 + D["b"]


def put(xs):
    global KEPT
    KEPT = xs
    return 0


def kept(i: int) -> int:
    return KEPT[i]
'''

PROGRAMS = {
    "what_a_call_leaves_behind": '''from lib_kept import get, lst, nested, tup, comp
def show(n: int) -> int:
    print(n)
    return 0


G = [0]
H = {}
N = [[0], [1]]
Q = [0, 0]


def deep(n):
    global G, H, N
    if n > 0:
        return deep(n - 1)
    G = [7, 8, 9]
    H = {"a": 1, "b": 2}
    N = [[1, 2], [3, 4, 5]]
    Q[1] = 5
    return 0


def alias(n):
    global G
    if n > 0:
        return alias(n - 1)
    a = [n, 2]
    G = a
    a.append(5)
    a[0] = 11
    return 0


def compr(n):
    global G, N
    if n > 0:
        return compr(n - 1)
    G = [i * i for i in range(4)]
    N = [[i, i + 1] for i in range(3)]
    return 0


def joined(n):
    global G
    if n > 0:
        return joined(n - 1)
    G = [1, 2] + [3, n]
    return 0


def clob(n):
    a = [90, 91, 92, 93, 94, 95, 96, 97]
    if n > 0:
        return clob(n - 1) + a[n % 8]
    return a[0]


deep(3)
clob(30)
show(G[0])
show(G[1])
show(G[2])
show(len(G))
show(H["a"])
show(H["b"])
show(len(H))
show(Q[1])
show(N[0][1])
show(N[1][2])
show(len(N[1]))
alias(3)
clob(30)
show(G[0])
show(G[1])
show(G[2])
show(len(G))
compr(3)
clob(30)
show(G[3])
show(len(G))
show(N[2][1])
show(N[0][0])
joined(2)
clob(30)
show(G[0])
show(G[3])
show(len(G))
d = get()
x = lst()
y = nested()
t = tup()
z = comp(4)
clob(30)
show(d["ab"])
show(d["cd"])
show(x[0])
show(x[2])
show(y[1][0])
show(t[1])
show(z[3])
show(z[1])
''',
    # `rebind` is copied here, where the method of `R` is known.
    "a_store_in_another_library": '''import lib_kept
from lib_kept import rebind, both, put, kept


class R:
    def __init__(self, n):
        self.n = n

    def __bool__(self):
        print("asked")
        return self.n > 3


def clob(n):
    a = [90, 91, 92, 93, 94, 95, 96, 97]
    if n > 0:
        return clob(n - 1) + a[n % 8]
    return a[0]


def deep(n):
    if n > 0:
        return deep(n - 1)
    xs = [4, 5, 6]
    put(xs)
    xs[1] = 7
    return 0


def by_name(n):
    if n > 0:
        return by_name(n - 1)
    return lib_kept.put(xs=[1, 2, 3])


print(rebind(R(9)), both())
clob(30)
print(both())
deep(3)
clob(30)
print(kept(0), kept(1), kept(2))
by_name(3)
clob(30)
print(kept(0), kept(1), kept(2))
''',
    # The next block is made from the one it replaces.
    "one_after_another": '''G = [0, 1]


def step(i):
    global G
    G = [i, G[0] + 1]


for i in range(2000):
    step(i)
print(G[0], G[1])
''',
}


def cases():
    for name, text in PROGRAMS.items():
        files = {"lib_kept.py": LIB, "p.py": text}
        yield name, files, "p.py", O.runs, O.by_cpython(files, "p.py")


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal kept blocks"))
