import re


def split(s):
    return [p for p in s.split(',') if p]


def mentions(ann: str):
    found = []
    for m in re.finditer(r'[A-Za-z_]\w*', ann):
        rest = ann[m.end():]
        stripped = rest.lstrip()
        if not stripped.startswith('['):
            continue
        open_at = m.end() + (len(rest) - len(stripped))
        found.append((m.group(0), m.start(), open_at, len(ann) - 1))
    found.sort(key=lambda t: t[3] - t[1])
    out = []
    for base, bs, open_at, close in found:
        inner = ann[open_at + 1:close].strip()
        args = ([a.strip() for a in split(inner) if a.strip()] if inner else [])
        out.append((base, args, bs, close + 1))
    return out


def use(concrete: str):
    ms_list = mentions(concrete)
    if not ms_list:
        return concrete, None
    spans = [(s, e) for _b, _a, s, e in ms_list]
    edits = []
    for idx, (mbase, margs, ms, me) in enumerate(ms_list):
        print(idx, mbase, margs, ms, me)
        if ms > 0 and concrete[ms - 1] == '.':
            continue
        if me < len(concrete) and concrete[me] == '(':
            continue
        edits.append((ms, me, mbase))
    for ms, me, name in sorted(edits, reverse=True):
        concrete = concrete[:ms] + name + concrete[me:]
    print(spans, concrete)
    return concrete, None


def main():
    use("struct A[T]: var x: B[C[int], D] ")


main()
