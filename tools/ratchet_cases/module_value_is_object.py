# A module read as a VALUE is the module object, not the integer 0. The
# marker word was fine for member access (which resolves by NAME), but a
# module passed to a function arrived as 0: `type(v)` said `int` and
# `v is h` was true by the 0==0 accident. The value is now the registered
# module handle (`mojo_module_object`), the word `sys.modules` holds.
# (The module's own repr is deliberately NOT printed: CPython's carries a
# ` from '<source path>'` qualifier the compiled runtime does not track.)
import _module_value_ratchet_helper as h


def ident(m):
    return m


def main():
    v = ident(h)
    print(v is h)
    print(str(type(v)))
    print(v is not None)
    print(ident(h) is v)


main()