# A name unpacked from a sorted list of match tuples is an unproven word. A
# tuple built from it must keep the string's kind, or a dict keyed by such a
# tuple never matches (the self-built compiler left `_inner` as int64_t).
import re


def split_commas(s):
    return s.split(',')


def mentions(ann: str):
    found = []
    for m in re.finditer(r'[A-Za-z_]\w*', ann):
        rest = ann[m.end():]
        stripped = rest.lstrip()
        if not stripped.startswith('['):
            continue
        open_at = m.end() + (len(rest) - len(stripped))
        close = len(ann) - 1
        found.append((m.group(0), m.start(), open_at, close))
    found.sort(key=lambda t: t[3] - t[1])
    out = []
    for base, bs, open_at, close in found:
        inner = ann[open_at + 1:close].strip()
        args = ([a.strip() for a in split_commas(inner) if a.strip()]
                if inner else [])
        out.append((base, args, bs, close + 1))
    return out


def main():
    alias = {}
    alias[('struct', 'Iter', ('False', 'String'))] = 'Iter_2'
    for base, args, start, end in mentions('Iter[False,String]'):
        print(repr(base), args, start, end)
        print(alias.get(('struct', base, tuple(args))))


main()
