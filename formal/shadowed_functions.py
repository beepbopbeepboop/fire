"""A variable of a function that has the name of a function of the module.

    def go(step):           # a file that also has `def step(): ...`
        return step()

calls what it was given. A call is lowered from the spelling of the name, which
is the module's function, so the variable gets a spelling of its own before
anything asks. A parameter keeps its name, by which it may be passed."""

import fire_compiler as F

from formal import model as M

_CALLABLE = (F.FunctionDef, F.StructDef)


def _module_names(stmts) -> set:
    names = {s.name for s in stmts if isinstance(s, _CALLABLE)}
    for s in stmts:
        if isinstance(s, F.FromImportStmt):
            names.update(b[0] for b in M.import_bindings(s))
    return names


def _rename(nodes, old, new, locals_of) -> None:
    """In place. A function in there with an `old` of its own keeps it."""
    todo = list(nodes)
    while todo:
        n = todo.pop()
        if isinstance(n, dict):
            todo.extend(n.values())
        elif isinstance(n, (list, tuple)):
            todo.extend(n)
        elif isinstance(n, F.IdentExpr):
            if n.name == old:
                n.name = new
        elif M._node_field_names(n):
            if isinstance(n, F.FunctionDef) and old in locals_of(n) \
                    or isinstance(n, F.LambdaExpr) \
                    and old in {p[0] for p in n.params or ()}:
                continue
            todo.extend(getattr(n, f) for f in M._node_field_names(n))


def lower(stmts, locals_of) -> None:
    """Give each such variable that is called its own name. In place."""
    module = _module_names(stmts)
    for fn in [f for s in stmts for f in (
            M.struct_methods(s) if isinstance(s, F.StructDef) else [s])
            if isinstance(f, F.FunctionDef)]:
        inside = list(M.iter_nodes(fn.body))
        called = {n.func.name for n in inside if isinstance(n, F.CallExpr)
                  and isinstance(n.func, F.IdentExpr)} & module
        if not called:
            continue
        called &= locals_of(fn)
        for n in inside:                # not by an assignment of its own
            if isinstance(n, _CALLABLE):
                called.discard(n.name)
            elif isinstance(n, F.GlobalStmt):
                called.difference_update(n.names)
        for name in sorted(called):
            new = f"{name}_here"
            while new in module or any(
                    getattr(n, "name", None) == new for n in inside):
                new += "_"
            _rename(fn.body, name, new, locals_of)
            if name in {p[0] for p in fn.params}:
                at = fn.body[0]
                fn.body.insert(0, F.AssignStmt(
                    target=F.IdentExpr(name=new, line=at.line, col=at.col),
                    value=F.IdentExpr(name=name, line=at.line, col=at.col),
                    line=at.line, col=at.col))
