import os


def keep(paths) -> list:
    out = []
    for cand in paths or []:
        if cand.endswith('.x'):
            out.append(cand)
    return out


def names(d: dict) -> list:
    return keep(d.get('p'))


here = os.path.abspath(__file__)
print(names({'p': ['a.x', 'b.y']}))
