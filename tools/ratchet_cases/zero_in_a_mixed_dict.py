# A 0 read out of a dict of mixed values fails every `isinstance` compiled, so
# the reader needs an `== 0` arm (`emit_exprs._lie_comptime_val`).
class Gen:
    def __init__(self):
        self._comptime_vals = {}


def lie(gen, name: str):
    _ct = gen._comptime_vals.get(name)
    if isinstance(_ct, float):
        return 'float'
    if isinstance(_ct, bool):
        return 'bool'
    if isinstance(_ct, int):
        return 'int ' + str(_ct)
    if isinstance(_ct, str):
        return 'str ' + _ct
    if _ct == 0:
        return 'int 0'
    return 'none'


def main():
    g = Gen()
    g._comptime_vals['z'] = 0
    g._comptime_vals['o'] = 1
    g._comptime_vals['s'] = 'x'
    for n in ('z', 'o', 's', 'q'):
        if n in g._comptime_vals:
            print(lie(g, n))


main()
