# Two `Type` objects from a table are compared by their spelling, never by
# viewing the object as a string: compiled, that compared the struct header
# bytes, so any two types were "equal" and a list mixing element types kept
# the first one (the self-hosted compiler alone).
class Type:
    def __init__(self, name):
        self.name = name


def spelling(v) -> str:
    if isinstance(v, Type):
        return v.name
    return v


def str_eq(x: str, y: str) -> bool:
    if x == y:
        return True
    return False


table = {'a': Type('char *'), 'b': Type('int64_t'), 'c': Type('char *')}
for k in ['b', 'c']:
    print(k, str_eq(spelling(table['a']), spelling(table[k])))
