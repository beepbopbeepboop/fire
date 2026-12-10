#!/usr/bin/env python3
"""`@dataclass` value equality and struct-valued set membership, compiled.

A `@dataclass` is plain Python source, so the compiled path used to get no
synthesized `__eq__`/`__hash__`: `==` compared pointers and a set compared
addresses. CPython's dataclass rules are the contract:

* eq=True (the default) gets field-wise `__eq__` over the merged field list;
* `__hash__` is the field hash when `frozen=True` (or `unsafe_hash=True`),
  and `None` (a TypeError from `hash()`) for a mutable eq=True class;
* set membership, `len`, iteration and add/discard use that value equality.

The struct-valued set path matters beyond this test: it is what
`Tools/cases_generator/analyzer.py`'s `check_escaping_calls` needs
(`calls = {e.call for e in escapes.values()}` over frozen `Token`s, then
`tkn in calls`, including inside a nested `visit`).

Builds the embedded program, runs the compiled binary, and requires its
stdout and exit status to equal CPython's on the same source. FAILS before
the fix (compiled `True False True False` for the `==` line, `False` for the
equal-token membership, and the closure branch takes the wrong arm).

Run: `python3 test_dataclass_value_eq_set_membership.py`   (~5-10 s warm)
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

SRC = '''from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class Token:
    filename: str
    kind: str
    text: str
    begin: tuple[int, int]
    end: tuple[int, int]


@dataclass(frozen=True)
class Pair:
    x: int
    y: str


@dataclass
class Mutable:
    x: int


def main() -> None:
    a = Token("f", "IDENTIFIER", "foo", (1, 0), (1, 3))
    b = Token("f", "IDENTIFIER", "bar", (2, 0), (2, 3))
    c = Token("f", "IDENTIFIER", "foo", (3, 0), (3, 3))
    d = Token("f", "IDENTIFIER", "foo", (1, 0), (1, 3))   # equal to a

    print(a == d, a == c, a != b, a != d)
    print(hash(a) == hash(d), hash(a) == hash(b))

    calls = {a}
    hits = 0
    for t in [a, b, c, d]:
        if t in calls:
            hits += 1
    print(hits)
    print(b in calls, a in calls, c in calls, d in calls)
    print(len(calls))

    def visit(t):
        if t in calls:
            return "hit"
        return "miss"
    print(visit(d), visit(b))

    toks = [a, b, c, d]
    uniq = {t for t in toks}
    print(len(uniq))

    s = set()
    s.add(b)
    s.add(d)
    s.add(a)
    print(len(s), a in s, b in s)
    s.discard(b)
    print(len(s), b in s, a in s)
    total = 0
    for t in s:
        total += t.begin[0]
    print(total)

    other_set = {c, a}
    print(len(calls | other_set), len(calls & other_set), len(calls - other_set))
    print(calls.issubset(other_set), calls.issuperset({a}))
    cp = calls.copy()
    print(len(cp), d in cp)
    print(len(set([a, d, b])))

    def drop(t):
        s.discard(t)
    drop(d)
    print(len(s), a in s)

    p = Pair(1, "f")
    other = {p}
    print(p in other, a in other)
    print(p)
    print(a)
    print(p, 7)

    try:
        hash(Mutable(1))
    except TypeError as e:
        print("TypeError", e)


main()
'''

EXPECTED = '''True False True False
True False
2
False True False True
1
hit miss
3
2 True True
1 False True
1
2 1 0
True True
1 True
2
0 False
True False
Pair(x=1, y='f')
Token(filename='f', kind='IDENTIFIER', text='foo', begin=(1, 0), end=(1, 3))
Pair(x=1, y='f') 7
TypeError unhashable type: 'Mutable'
'''


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'dataclass_eq_set.py')
        with open(src, 'w') as f:
            f.write(SRC)
        exe = os.path.join(tmp, 'dataclass_eq_set_bin')

        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'dataclass-eq-set-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build',
             '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, timeout=600)
        out = build.stdout + build.stderr
        errors = [ln for ln in out.splitlines() if 'error:' in ln]
        if build.returncode != 0 or errors:
            print(f'FAIL  dataclass-eq-set build exit {build.returncode}, '
                  f'{len(errors)} error line(s); first: {errors[:1]}')
            return 1

        compiled = subprocess.run([exe], capture_output=True, text=True,
                                  timeout=120)
        ref = subprocess.run([sys.executable, src], capture_output=True,
                             text=True, cwd=tmp, timeout=120)
        if ref.returncode != 0:
            print(f'FAIL  CPython exit {ref.returncode}: {ref.stderr[:500]}')
            return 1
        if compiled.returncode != 0:
            print(f'FAIL  compiled exit {compiled.returncode}: '
                  f'{compiled.stderr[:500]}')
            return 1
        if compiled.stdout != EXPECTED or ref.stdout != EXPECTED:
            print('FAIL  output differs from CPython/expected:\n'
                  f'--- compiled ---\n{compiled.stdout}'
                  f'--- CPython ---\n{ref.stdout}'
                  f'--- expected ---\n{EXPECTED}')
            return 1
        print('PASS  dataclass value equality and struct set membership match CPython')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
