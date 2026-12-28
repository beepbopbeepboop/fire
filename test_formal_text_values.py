#!/usr/bin/env python3
"""Strings that Python programs compose, as CPython has them
(`formal/text_values.py`): `str(n)`, f-strings as values, and the characters
of a string as keys, elements and operands.

The expected output is what CPython prints for the same program.

    python3 test_formal_text_values.py [case ...]
"""

import sys

import test_formal_operators as O

PROGRAMS = {
    "str_of_a_number": '''def ask(n):
    s = str(n)
    return s
print(ask(3), ask(-4) + "x", len(str(100)))
d = {str(1): 2}
print("1" in d, d["1"])
''',
    "repr_of_a_string_value": '''x = "ab"
print(f"{x!r}", repr(x), f"{x!s}")
''',
    "f_string_values": '''def ask(n):
    s = f"{n}"
    return s
print(ask(3), ask(-4) + "x", len(f"{100}"))
print(ask(5) == "5")
''',
    "f_string_values_in_a_function": '''n = 5
s = ""
for i in range(3):
    s = s + f"{i}" + ","
print(s)
''',
    "text_of_a_recursion": '''def say(n: Int) -> String:
    if n < 10:
        return "7"
    return say(n // 10) + "8"
print(len(say(100)))
x = say(100)
print(len(x), x)
''',
    "text_of_a_recursion_beside_two": '''def say(n):
    if n == 1:
        return "7"
    return "ab" + "8" + say(1)
print(len(say(100)))
''',
    "characters_in_containers": '''def f(s):
    d = {}
    out = ""
    xs = []
    for c in s:
        d[c] = d.get(c, 0) + 1
        out = c + out
        xs.append(c)
    print(d["a"], d["b"], out, len(xs), xs[0], "n" in d, "z" in d)
    return xs
r = f("banana")
print("".join(r), "-".join(r), r[1] == "a", r[1].upper())
''',
    "characters_returned": '''def first(s):
    return s[0]
def pick(s, k):
    if k:
        return s[0]
    return "none"
print(first("hey"), first("hey") == "h", pick("abc", 1), pick("abc", 0), pick("x", 1) + "y")
w = "word"
c = w[1]
print(c + c, len(c), c * 3, c in w, c in "xyz")
''',
    "words_of_a_line": '''s = "hello world foo"
word = ""
words = []
for ch in s + " ":
    if ch == " ":
        words.append(word)
        word = ""
    else:
        word += ch
print(len(words), words[0], words[1], words[2])
for i, ch in enumerate("ab"):
    print(i, ch, ch.upper(), str(ch) + "!", ord(ch), f"<{ch}>")
x = f"{s[0]}{1 + 2}{True}"
print(x)
''',
    "characters_in_order": '''c = "ab"[0]
print(c)
c = "long"
print(c)
m = ""
for k in "ba":
    if m == "" or k < m:
        m = k
print(m)
def low(c):
    return "a" <= c <= "z"
print(low("a"), low("B"), [1 for c in ["q"] if low(c)][0])
''',
    "a_character_read_back": '''xs = []
for c in "ab":
    xs.append(c)
ys = [xs[0], xs[1]]
zs = [ys[0], "long"]
x = ys[1]
print(x + x, zs[0], zs[1], len(ys[0]), {xs[0]: 5}["a"], "".join(ys))
''',
    "case_of_an_element": '''xs = ["ab", "c"]
print(xs[0].upper())
print("z")
xs = ["ab", "c"]
xs.append("q")
print(xs[0].upper())
s = xs[1].upper()
print(s)
''',
    "none_and_bools": '''b = True
s = f"{b} {not b} {1 < 2} {None}"
print(s)
def g(k):
    if k:
        return "yes"
    return None
v = g(0)
w = g(1)
print(f"{v}" + ".", str(w) + ".")
t = f"<{v} {w}>"
print(t)
''',
    "characters_asked_twice": '''w = "a b"
k = 0
for c in w:
    if c == " " or c in "xyz":
        k += 1
    elif c.isalpha():
        k += 10
print(k, [ord(c) for c in w][2], max([ord(c) for c in w]))
t = "".join([c.upper() for c in w])
print(t)
''',
    "a_loop_left_early": '''s = "abc"
c = "zz"
r = [c for c in s]
print(c, r[1])
d = {"a": 1}
k = "q"
t = [k + "x" for k in d.keys()]
print(k, t[0])
for c in s:
    if c == "b":
        break
else:
    print("never")
print(c)
''',
    "a_declared_string": '''def f(s) -> str:
    return s[1]
print(f("abc"), f("abc") + "x")
''',
    "slices_of_a_string": '''s = "hello"
print(s[1:3], s[:2], s[::-1], s[-3:], s[1:-1])
print(s[9:], s[-9:2], s[::2], s[4:1:-2], s[3:1])
def f(t, k):
    return t[:k] + "|" + t[k:]
print(f(s, 2), f(s, -1), f("", 3))
if s[:2] == "he":
    print("y")
print(len(s[1:]), s[1:].upper())
''',
    "split": '''s = "a,b,c"
ps = s.split(",")
print(ps, len(ps))
for p in ps:
    print(p.upper())
print("x" in s, s.replace("a", "z"), s.startswith("a"), s.find("b"), s.count(","))
def f(line):
    out = {}
    for w in line.split():
        out[w] = out.get(w, 0) + 1
    print(out)
    a, b = "k=v".split("=")
    print(a, b, line.split(), "--".join(line.split()))
f(" the cat  the dog ")
print("a||b||".split("||"), "".split(","), "".split(), "abc".split("x")[0])
''',
    "split_edges": '''print("a||b||".split("||"), "".split(","), "".split(), "abc".split("x")[0])
''',
    "palindromes": '''def rev(s):
    return s[::-1]
def is_pal(s):
    t = "".join(c.lower() for c in s if c.isalpha())
    return t == t[::-1]
print(rev("abc"), is_pal("A man, a plan"), is_pal("Never odd or even"))
''',
    "counted_words": '''def count_words(text):
    counts = {}
    for word in text.lower().split():
        word = word.strip(".,!")
        if word not in counts:
            counts[word] = 0
        counts[word] += 1
    return counts
c = count_words("The cat. the dog, the end!")
for k in sorted(c):
    print(f"{k}: {c[k]}")
''',
    "filled_in": '''print("%d items" % 3, "a" * 3, "%s=%d%%" % ("x", 4), "%s" % True)
n = 5
s = "%i|%s|" % (n, "zz"[0])
print(s)
print(chr(n + 60), chr(65), [chr(97 + i) for i in range(3)])
print(-7 // 2)
''',
    "stripped": '''print("..a.b,.".strip(".,"), "xxax".rstrip("x"), "".strip("x") + "|", " a ".strip() + "|", "--".strip("-") + "|")
''',
    "letters_of_numbers": '''def caesar(s, k):
    out = ""
    for c in s:
        if c.isupper():
            out += chr((ord(c) - 65 + k) % 26 + 65)
        else:
            out += c
    return out
print(caesar("HELLO, W", 3))
''',
}

LIBRARY = {
    "lib_text.py": '''def is_vowel(c):
    return c in "aeiou"
def name(n: int) -> str:
    return f"n{1+1}"
def lab() -> str:
    return str(41 + 1)
''',
    "p.py": '''from lib_text import name, lab, is_vowel
print(is_vowel("b"), name(3), lab(), lab() + "x")
''',
}

EDGES = """def f(n):
    return str(n)


for n in (0, 7, 10, -1, -10, 100, 9223372036854775807, -9223372036854775807):
    print(f(n) + ".", len(str(n)))
print(f(-9223372036854775807 - 1) + "!")
s = "ab"
print(s * 0 + "|", s * -1 + "|", 2 * s, "" < "a", "b" > "abc", "ab" <= "ab")
for c in "":
    print(c)
for c in s:
    s = s + c
print(s)
"""


FIELDS = {
    "lib_fields.py": '''XS=[1]
def ask(n):
    s = f"{XS[0]}"
    return s
''',
    "p.py": '''from lib_fields import ask
print(ask(3), ask(-4) + "x")
''',
}

#: A library that declares nothing, given strings and numbers.
UNDECLARED = {
    "glib.py": '''def first(s):
    return s[0]
def each(s):
    n = 0
    for c in s:
        if c == "a":
            n += 1
    return n
def twice(s):
    s += s
    return s
def same(a, b):
    return a == b
def mid(s):
    return s[1:3]
def add(a, b):
    return a + b
def add3(a, b, c):
    return add(add(a, b), c)
def tell(x, r="k"):
    print(r)
    return r + x
def pad(s, k=" "):
    while len(s) < 3:
        s = k + s
    return f"<{s}>"
''',
    "p.py": '''from glib import (add, add3, each, first, mid, pad, same, tell,
                  twice)
print(first("xy"), each("banana"), twice("ab"), same("a" + "b", "ab"), mid("abcd"))
print(first([4, 5]), same(1, 1), twice(4))
print(add("a", "b"), add(1, 2), add(1.5, 2), add3("x", "y", "z"), add3(1, 2, 3))
print(tell("3"), tell("a", "z"), pad("x"), pad("x", "-"))
''',
}


def cases():
    for name, text in {**PROGRAMS, "edges": EDGES}.items():
        files = {"p.py": text}
        yield name, files, "p.py", O.runs_first, O.by_cpython(files, "p.py")
    yield "a_library", LIBRARY, "p.py", O.runs, O.by_cpython(LIBRARY, "p.py")
    yield ("a_library_that_declares_nothing", UNDECLARED, "p.py", O.runs,
           O.by_cpython(UNDECLARED, "p.py"))
    yield ("a_library_of_f_strings", FIELDS, "p.py", O.runs,
           O.by_cpython(FIELDS, "p.py"))


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal text values"))
