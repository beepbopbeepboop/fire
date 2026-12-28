# A nested def shadows an imported function of the same name: the binding check
# took the imported parameter list for the nested call and raised TypeError.
from _nested_shadows_import_helper import _walk as other_walk


def record(stmts, out):
    def _walk(body):
        for s in body:
            if isinstance(s, list):
                _walk(s)
            else:
                out.append(s)

    _walk(stmts)


def main():
    res = []
    record([1, [2, 3]], res)
    print(res, other_walk(1))


main()
