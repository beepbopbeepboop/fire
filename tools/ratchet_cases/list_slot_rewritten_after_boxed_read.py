def _as_str(x) -> str:
    return x


def show(xs: list):
    out = []
    for x in xs:
        t = _as_str(x)
        out.append(t)
    print(','.join(out))


def replace(pts, i, v):
    pts[i] = v[0]
    return pts


row = list(['int64_t', 'int64_t'])
show(row)
show(replace(row, 0, ['struct Reg *', 7]))
row.reverse()
show(row)
row.sort()
show(row)
