# A list global used as an identity marker: read through a module alias, from a
# dict slot, and compared with `is` (the compiler's runtime-kinded row).
import _global_row_module as m


class Gen:
    def __init__(self):
        self.rows: dict[str, list] = {}


def main():
    g = Gen()
    k = g.rows.get('a')
    print(k is m.ROW, k is None)
    m.put(g.rows, 'a')
    g.rows['b'] = m.ROW
    g.rows['c'] = ['int', 'str']
    for name in ['a', 'b', 'c', 'd']:
        row = g.rows.get(name)
        print(name, row is m.ROW, g.rows.get(name) is m.ROW)
        if row is m.ROW:
            print(len(set(row)), row[0], row[1])


main()
