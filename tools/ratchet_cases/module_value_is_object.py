# A module read as a VALUE is the module object, not the integer 0. The
# marker word was fine for member access (which resolves by NAME), but a
# module passed to a function arrived as 0: `type(v)` said `int`, `v is h`
# was true by the 0==0 accident. The value is now the registered module
# handle (`mojo_module_object`), the word `sys.modules` holds. The repr
# carries CPython's ` from '<source path>'` qualifier too: the registration
# names the module's own source file as the compile resolved it (the item-2
# remainder of the self-host gap list; pinned end-to-end by
# test_module_repr_source_path.py).
import _module_value_ratchet_helper as h


def ident(m):
    return m


def main():
    v = ident(h)
    print(v is h)
    print(str(type(v)))
    print(v is not None)
    print(ident(h) is v)
    print(repr(h))


main()