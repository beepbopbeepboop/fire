class Def:
    def __init__(self):
        self.name = 'd'


class Owner:
    def __init__(self):
        self.imported = {'a': Def()}
        self.owned = {}


def lookup(gen, name: str):
    if name in gen.imported:
        return gen.imported[name]
    sd = (gen.owned or {}).get(name)
    if sd is not None and sd.name == 'd':
        return sd
    return None
