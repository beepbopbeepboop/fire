# A class declared in a function captures several of its locals.
def index(rows, file, names, total, zeta, alpha):
    class Calls:
        def visit(self):
            rows.append((file, names, total, zeta, alpha))
    Calls().visit()
    return rows


print(index([], "f", ["n"], 3, 4, 5))
