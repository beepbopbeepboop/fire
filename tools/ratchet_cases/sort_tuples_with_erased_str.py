TABLE = {"zed": ("", "int"), "alpha": ("mod", "str"), "mid": ("", "char")}


def rows():
    out = []
    for name in TABLE:
        kind, ret = TABLE[name]
        sym = f"{kind}_{name}" if kind else name
        out.append((sym, ret))
    out.sort()
    return out


for row in rows():
    print(row[0], row[1])
