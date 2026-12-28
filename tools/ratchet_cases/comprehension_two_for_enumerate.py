# A comprehension with two `for` clauses whose first is enumerate(): the
# second clause must not be dropped (value.name on the second loop variable
# compiled to 0 and raised AttributeError).
class TypeRef:
    def __init__(self, name):
        self.name = name

class FunctionDef:
    def __init__(self, param_defaults):
        self.param_defaults = param_defaults

class Other:
    pass

def run():
    stmts = [
        Other(),
        FunctionDef({'x': TypeRef('T'), 'y': TypeRef('int')}),
        FunctionDef({'z': TypeRef('T')}),
        FunctionDef(None),
    ]
    result = [(at, name, value.name) for at, fn in enumerate(stmts)
              if isinstance(fn, FunctionDef)
              for name, value in (fn.param_defaults or {}).items()
              if isinstance(value, TypeRef) and value.name == 'T']
    print(len(result))
    for r in result:
        print(r[0], r[1], r[2])

run()
