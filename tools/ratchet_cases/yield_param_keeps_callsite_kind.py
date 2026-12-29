# A yielded parameter typed from its call sites keeps that kind. The compiler's
# own lookup of it reads a `str | tuple` word out of a dict, and tests the
# string form for emptiness (a bare `if v:` there was a list-length test).
def kind(env, name):
    if name in env:
        v = env[name]
        if isinstance(v, tuple):
            return v[1]
        text = str(v)
        if text:
            return text
    return None


def one(value):
    yield value


print(kind({'value': 'p'}, 'value'))
print(kind({'value': ('list', 'i')}, 'value'))
print(kind({}, 'value'))
print(list(one("a")))
