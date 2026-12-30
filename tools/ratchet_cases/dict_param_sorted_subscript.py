# Unannotated, a parameter used only as `sorted(t)` and `t[k]` is typed a list
# compiled (and the dict it hands to a function value a plain word), so the
# annotations are load-bearing: cpp_core's `_tag_dispatch` lacked them and the
# self-built compiler raised KeyError on contextlib.py.
def run(table):
    mgr = 'x'

    def arm(one: dict, ind):
        return [ind + one['base'] + mgr]

    def dispatch(t: dict, fn, ind):
        out = []
        for _owner in sorted(t):
            out.extend(fn(t[_owner], ind + ' '))
        return out

    print(dispatch(table, arm, '>'))


def main():
    t: dict = {}
    t['A'] = {'base': 'a'}
    run(t)


main()
