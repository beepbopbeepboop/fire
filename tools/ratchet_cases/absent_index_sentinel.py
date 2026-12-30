# A slot index that may be absent is -1, not None: compiled,
# `i not in (star_i, kw_i)` over a tuple holding a None did not find the other
# member, so the self-built compiler refused every `**kwargs` callee of a
# coroutine as omitting it.
def required(names: list) -> list:
    star_i: int = -1
    kw_i: int = -1
    for i, nm in enumerate(names):
        if nm.startswith('**'):
            kw_i = i
        elif nm.startswith('*'):
            star_i = i
    out = []
    for i in range(len(names)):
        if i != star_i and i != kw_i:
            out.append(names[i])
    return out


def main():
    print(required(['source', '**given']))
    print(required(['*args']))
    print(required(['a', '*args', '**kw']))


main()
