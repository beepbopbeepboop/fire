# A string literal stored by a class attribute initialiser is still a string
# after it travels as a word.
class Gen:
    PRE = {'alloc': 'std.memory.unsafe_pointer', 'sort': 'std.builtin.sort'}
    NAMES = ['first_name', 'second_name']
    SIGS = {'open': ('int64_t', ['char *'])}

def show(module: str) -> str:
    return module.upper()

def run(gen):
    for name, module in gen.PRE.items():
        print(name, show(module))

    for n in gen.NAMES:
        print(show(n))
    for key, sig in gen.SIGS.items():
        print(key, show(sig[0]), show(sig[1][0]))

run(Gen())
