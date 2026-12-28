# A re.sub() CALLBACK receives the MATCH object, as CPython's does:
# `m.group(n)`, `.start()`/`.end()` inside the callback. Before the fix the
# callback was called with the matched text (or, for a bare top-level def —
# a ONE-parameter function — with the env word 0), so `m.group(1)` raised
# `AttributeError: group`. The callback form now rides the run-time pattern
# handle (`mojo_re_compile` + `mojo_re_call` -> `_re_sub`), the entry
# `pat.sub(cb, subj)` already takes.
import re

text = 'hello world foo'


def up(m):
    return m.group(1).upper()


def zero(m):
    return m.group(0) + '!'


def spanned(m):
    return str(m.start()) + '-' + str(m.end())


def main():
    print(re.sub(r'(\w+)\s+(\w+)', up, text))
    print(re.sub(r'\w+', zero, text))
    print(re.sub(r'world', spanned, text))
    print(re.sub(r'\w+', lambda m: m.group(0).upper(), text))
    pre = 'X'
    print(re.sub(r'\w+', lambda m: pre + m.group(0), text))

    def nested(m):
        return '<' + m.group(0) + '>'

    print(re.sub(r'foo', nested, text))
    print(re.sub(r'\w+(?=\s)', zero, text))
    r = re.compile(r'(\w+)')
    print(r.sub(zero, text))


main()