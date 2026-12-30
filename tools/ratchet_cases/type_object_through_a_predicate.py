# A classmethod predicate that receives either a `Type` object or a spelling
# leaves its parameter unannotated: annotated `t: str`, the compiled caller
# converted the object with `str()` and the predicate compared its address,
# so the self-hosted compiler answered is_generator(Type) == False.
class Type:
    def __init__(self, name):
        self.name = name


def spelling(v) -> str:
    if isinstance(v, Type):
        return v.name
    return v


class Lattice:
    @classmethod
    def is_generator(cls, t) -> bool:
        if not t:
            return False
        return spelling(t) == 'MojoGenerator *'


def var_of(table, name):
    return table.get(name)


table = {'a': Type('MojoGenerator *'), 'b': Type('int64_t')}
for n in ['a', 'b', 'c']:
    print(n, Lattice.is_generator(var_of(table, n)))
print(Lattice.is_generator('MojoGenerator *'))
