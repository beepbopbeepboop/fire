# A `(name, annotation)` tuple rebuilt by a structural AST copy does not
# answer `annotation is None` compiled, so the self-built compiler left an
# inherited method's copy of a nested generator with untyped parameters and
# compiled what CPython-hosted refuses (test_set.py). Test truthiness.
def deep_copy(node):
    if isinstance(node, tuple):
        items: list = []
        for item in node:
            items.append(deep_copy(item))
        return tuple(items)
    if isinstance(node, list):
        out: list = []
        for item in node:
            out.append(deep_copy(item))
        return out
    return node


def dynamic(params: list) -> list:
    out = []
    for pn, pa in params:
        if not pa and not pn.startswith('*'):
            out.append((pn, 'object'))
        else:
            out.append((pn, pa))
    return out


def main():
    params = [('s', None), ('t', 'int')]
    for pn, pa in dynamic(deep_copy(params)):
        print(pn, pa)


main()
