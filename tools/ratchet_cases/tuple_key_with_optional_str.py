"""A `str | None` local inside a tuple dict key must match the same strings: the
static kinds row called it an int, so the self-hosted compiler missed
`_generator_method_api[(struct, method)]`."""


def name_of(t: str) -> str:
    return t[:-2]


def look(d: dict, ot, method: str):
    name = name_of(ot) if isinstance(ot, str) and ot.endswith('*') else None
    if name is not None:
        print((name, method) in d, d.get((name, method)), d[(name, method)])
    print(name is None)


d = {}
d[(name_of('Foo *'), 'run')] = 'yes'
look(d, 'Foo *', 'run')
look(d, 'x', 'run')
