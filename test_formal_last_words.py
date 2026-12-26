"""The last line of a Python program that ends with an error, and the text of a
float (`formal/last_words.py`, `_emit_float_repr_helper`): the first build
alone, for both architectures, against CPython."""

import math
import os
import random
import struct
import subprocess
import sys
import tempfile

PROGRAMS = {
    "lit": r'''def f(n):
    if n > 2:
        raise ValueError("boom")
    return n
print(f(1))
print(f(3))
''',
    "bare": r'''print(1)
raise ValueError
''',
    "empty": r'''print(1)
raise ValueError()
''',
    "num": r'''def f(n):
    raise ValueError(n)
f(7)
''',
    "fstr": r'''def f(n):
    raise ValueError(f"bad {n} here")
print(2)
f(7)
''',
    "conc": r'''def f(s):
    raise RuntimeError("bad " + s)
f("x")
''',
    "pct": r'''def f(n):
    raise RuntimeError("bad %d" % n)
f(4)
''',
    "strn": r'''def f(n):
    raise RuntimeError("bad " + str(n))
f(4)
''',
    "key": r'''raise KeyError("k")
''',
    "key2": r'''d = {"a": 1}
print(d["a"])
print(d["b"])
''',
    "key3": r'''d = {1: 1}
print(d[1])
print(d[5])
''',
    "key5": r'''def f(d, k):
    del d[k]
    return len(d)
print(f({3: 1, 4: 2}, 3))
f({3: 1}, 77)
''',
    "two": r'''raise ValueError("a", 3)
''',
    "own": r'''class E(Exception):
    pass
def f():
    raise E("mine")
print(1)
f()
''',
    "own0": r'''class E(Exception):
    pass
def f():
    raise E
print(1)
f()
''',
    "own00": r'''class E(Exception):
    pass
def f():
    raise E()
print(1)
f()
''',
    "ownf": r'''class E(Exception):
    def __init__(self, n):
        self.n = n
def f():
    raise E(4)
print(1)
f()
''',
    "fin": r'''def f(n):
    try:
        raise ValueError("boom")
    finally:
        print("fin")
f(1)
''',
    "finc": r'''def f(n):
    try:
        raise ValueError(n)
    finally:
        print("fin")
f(1)
''',
    "zdiv": r'''def f(a, b):
    return a // b
print(f(4, 2))
print(f(4, 0))
''',
    "zmod": r'''def f(a, b):
    return a % b
print(f(4, 2))
print(f(4, 0))
''',
    "ztru": r'''def f(a, b):
    return a / b
print(f(4, 2))
print(f(4, 0))
''',
    "zflt": r'''def f(a, b):
    return a / b
print(f(4.0, 2.0))
print(f(4.0, 0.0))
''',
    "idx": r'''xs = [1, 2, 3]
def f(i):
    return xs[i]
print(f(1))
print(f(5))
''',
    "idx2": r'''def f(i):
    xs = [1, 2, 3]
    return xs[i]
print(f(1))
print(f(5))
''',
    "sidx": r'''def f(s, i):
    return s[i]
print(f("abc", 1))
print(f("abc", 5))
''',
    "asrt": r'''def f(n):
    assert n > 2, "too small"
    return n
print(f(3))
print(f(1))
''',
    "asrt0": r'''def f(n):
    assert n > 2
    return n
print(f(3))
print(f(1))
''',
    "asrtf": r'''def f(n):
    assert n > 2, f"got {n}"
    return n
print(f(3))
print(f(1))
''',
    "asrtn": r'''def f(n):
    assert n > 2, n
    return n
print(f(3))
print(f(1))
''',
    "int": r'''def f(s):
    return int(s)
print(f("12"))
print(f("zz"))
''',
    "pop": r'''xs = [1]
print(xs.pop())
print(xs.pop())
''',
    "unpk": r'''def f(xs):
    a, b = xs
    return a
print(f([1, 2]))
print(f([1, 2, 3]))
''',
    "sexit": r'''print(1)
raise SystemExit("bye")
''',
    "sexit3": r'''print(1)
raise SystemExit(3)
''',
    "nl": r'''raise ValueError("a\nb")
''',
    "uni": r'''raise ValueError("caf\u00e9")
''',
    "shift": r'''def f(n):
    return 1 << n
print(f(3))
print(f(-1))
''',
    "float1": r'''def f(x):
    raise ValueError(x)
f(1.5)
''',
    "none1": r'''raise ValueError(None)
''',
    "from": r'''def f():
    raise ValueError("a") from None
f()
''',
    "chr": r'''print(chr(65))
print(chr(-5))
''',
    "max": r'''xs = []
print(max(xs))
''',
    "rng2": r'''def f(a, b, n):
    t = 0
    for i in range(a, b, n):
        print(i)
        t += i
    else:
        print("end", t)
    return t
print(f(5, 0, -2), f(0, 5, 2), f(0, 5, -1), f(5, 0, 1))
def g(a, b, n):
    for i in range(a, b, n):
        for j in range(b, a, 0 - n):
            if j == 2:
                continue
            print(i, j)
    return i
print(g(0, 3, 1), g(3, 0, -1))
f(1, 2, 0)
''',
    "rng3": r'''def f(a, b, n):
    xs = list(range(a, b, n))
    return len(xs)
print(f(5, 0, -2), f(0, 5, 2), f(0, 5, -1))
print(f(0, 5, 0))
''',
    "st0": r'''def f(xs, d, k, s):
    if k == 0:
        return xs[9]
    if k == 1:
        xs[9] = 1
    if k == 2:
        del xs[9]
    if k == 3:
        xs[9] += 1
    if k == 4:
        return d[s]
    return 0
import_ = 1
xs = [1, 2]
print(f(xs, {"a": 1}, 5, "a"))
f(xs, {"a": 1}, 0, "it's")
''',
    "st1": r'''def f(xs, d, k, s):
    if k == 0:
        return xs[9]
    if k == 1:
        xs[9] = 1
    if k == 2:
        del xs[9]
    if k == 3:
        xs[9] += 1
    if k == 4:
        return d[s]
    return 0
import_ = 1
xs = [1, 2]
print(f(xs, {"a": 1}, 5, "a"))
f(xs, {"a": 1}, 1, "it's")
''',
    "st2": r'''def f(xs, d, k, s):
    if k == 0:
        return xs[9]
    if k == 1:
        xs[9] = 1
    if k == 2:
        del xs[9]
    if k == 3:
        xs[9] += 1
    if k == 4:
        return d[s]
    return 0
import_ = 1
xs = [1, 2]
print(f(xs, {"a": 1}, 5, "a"))
f(xs, {"a": 1}, 2, "it's")
''',
    "st3": r'''def f(xs, d, k, s):
    if k == 0:
        return xs[9]
    if k == 1:
        xs[9] = 1
    if k == 2:
        del xs[9]
    if k == 3:
        xs[9] += 1
    if k == 4:
        return d[s]
    return 0
import_ = 1
xs = [1, 2]
print(f(xs, {"a": 1}, 5, "a"))
f(xs, {"a": 1}, 3, "it's")
''',
    "st4": r'''def f(xs, d, k, s):
    if k == 0:
        return xs[9]
    if k == 1:
        xs[9] = 1
    if k == 2:
        del xs[9]
    if k == 3:
        xs[9] += 1
    if k == 4:
        return d[s]
    return 0
import_ = 1
xs = [1, 2]
print(f(xs, {"a": 1}, 5, "a"))
f(xs, {"a": 1}, 4, "it's")
''',
    "raiseg": r'''N = 5
def f(a, b):
    try:
        if a > b:
            raise OverflowError(a - b)
        return a
    finally:
        a = 100
        print("fin", a)
print(f(1, 2))
f(10, N)
''',
    "raiseh": r'''def why(n):
    print("why")
    return n * 1.5
def f(n):
    assert n < 3, why(n)
    return n
print(f(2))
f(4)
''',
    "raisei": r'''def f(b):
    raise RuntimeError(b > 2)
f(3)
''',
    "exitf": r'''def f(x):
    raise SystemExit("bad " + x)
print(1)
f("one")
''',
    "unp2": r'''def f():
    return 1, 2, 3
def g(k):
    if k:
        a, b = f()
    a, b, c = f()
    return a + b + c
print(g(0))
g(1)
''',
    "no_base": r'''class MyErr:
    pass

def main():
    print("before")
    raise MyErr()

main()
''',
    "own_init_of_the_base": r'''class A(Exception):
    def __init__(self, x):
        print("init", x)
        self.x = x

class B(A):
    pass

def f(n):
    raise B(n)

print("before")
f(4)
''',
}
#: What one of the two refuses by name, which object words then answer.
REFUSED = {("rng2", "arm64"), ("own_init_of_the_base", "arm64"),
           ("own_init_of_the_base", "x86_64")}


def floats() -> list:
    """Programs that print every power of two and thousands of other floats."""
    pick = random.Random(11)
    xs = []
    while len(xs) < 3000:
        x = struct.unpack("<d", struct.pack("<Q", pick.getrandbits(64)))[0]
        if math.isfinite(x):
            xs.append(x)
    xs += [pick.uniform(-1000, 1000) for _ in range(500)]
    xs += [round(pick.uniform(0, 1e6), pick.randrange(8)) for _ in range(500)]
    xs += [math.nextafter(2.0 ** e, s) for e in range(-1070, 1023, 9)
           for s in (0, math.inf)]
    xs += [2.0 ** 53 + 2, 1e15, 1e16, 1e17, 1e22, 1e23, 5e-324, 1e-4, 1e-5,
           sys.float_info.max, sys.float_info.min, 9.999999999999999e22]
    powers = """def go(m, n):
    x = 1.0
    k = 0
    while k < n:
        print(x, -x)
        x = x * m
        k = k + 1

go(2.0, 1024)
go(0.5, 1076)
"""
    return [powers] + ["".join(f"print({x!r})\n" for x in xs[i:i + 600])
                       for i in range(0, len(xs), 600)]


def ended(command):
    r = subprocess.run(command, capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout, r.stderr.splitlines()[-1:]


def main():
    count, failed = 0, []
    programs = {**PROGRAMS, **{f"floats_{i}": t
                               for i, t in enumerate(floats())}}
    for name, text in programs.items():
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.py")
            with open(path, "w") as f:
                f.write(text)
            want = ended([sys.executable, path])
            for arch in ("arm64", "x86_64"):
                count += 1
                image = os.path.join(folder, arch)
                built = subprocess.run(
                    [sys.executable, "-m", "formal.first_build", arch, image,
                     path], capture_output=True, text=True)
                if built.returncode:
                    wrong = None if (name, arch) in REFUSED \
                        else built.stderr[-400:]
                else:
                    got = ended([image])
                    wrong = None if got == want else \
                        f"{str(got)[-600:]}, want {str(want)[-600:]}"
                print(f"{'FAIL' if wrong else 'PASS'}: {name} {arch}"
                      + (f": {wrong}" if wrong else ""), flush=True)
                if wrong:
                    failed.append((name, arch))
    print(f"\n{count - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
