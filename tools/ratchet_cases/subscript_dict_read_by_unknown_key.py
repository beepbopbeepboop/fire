def scan(calls):
    cseen: dict = {}
    for gname, pname, kind in calls:
        cslot = cseen.setdefault(gname, {})
        cslot.setdefault(pname, set()).add(kind)
    out: dict = {}

    def classify():
        for g in cseen:
            slots = cseen[g]
            res = {}
            for p in slots:
                kinds = slots[p]
                if len(kinds) == 1:
                    res[p] = list(kinds)[0]
            if res:
                out[g] = res

    classify()
    return out


def main():
    got = scan([("gen", "x", "p"), ("gen", "y", "w")])
    for g in got:
        for p in sorted(got[g]):
            print(g, p, got[g][p])


main()
