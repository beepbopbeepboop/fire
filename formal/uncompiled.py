"""The definitions a library is built without, because they do not compile here.

An imported module is compiled in full, and one body this path cannot lower used
to refuse the whole module: `std/collections/string/_unicode.mojo`'s
`_get_lowercase_mapping` stopped `std.math`, `std.random` and most of `std`,
none of which change the case of a letter. Mojo compiles what a program reaches,
so what the program is owed is a refusal where it USES such a body.

`formal/imports.py::_build_module_dylib` therefore repeats a refused compile
without the definition the refusal is about, and records `{name: why}` in the
library's manifest (`uncompiled`). Two things keep that from becoming a wrong
answer:

  * The DECLARATION stays. A struct keeps the method in its method list, so
    dispatch, inheritance and field layout read what the source says, and no
    other definition takes the name over. Only the body is not compiled.
  * Every use is refused by name, with the original reason: in the library
    itself (`refuse_uses`), which leaves the user of it out in its turn, and in
    an importer (`build._refuse_withheld_originals`). A use neither sees reaches
    the link as a symbol nothing defines, which `refuse_symbols` and the link
    audit refuse.

The file being BUILT is not a library, and every refusal in it stands.
"""

import copy
import re

import fire_compiler as F

from formal import model as M

_MARK = "_uncompiled"

class UncompiledUse(M.CodegenError):
    """A use of a definition this library is built without; `because` is why
    that one does not compile."""

    def __init__(self, user, name, why):
        super().__init__(M.uncompiled_use_refusal(user, name, None, why))
        self.because = why


def _chain(exc):
    """`exc` and what it was raised from: a refusal is re-raised as a build
    error made from its text, which drops everything but the text."""
    while exc is not None:
        yield exc
        exc = exc.__cause__ or exc.__context__


def _attribute(exc, name):
    return next((getattr(e, name) for e in _chain(exc)
                 if getattr(e, name, None) is not None), None)


def _definitions(statements):
    """`(name it compiles to, node)` for every body."""
    for stmts in statements.values():
        for s in stmts:
            if isinstance(s, F.FunctionDef):
                yield s.name, s
            elif isinstance(s, F.StructDef):
                for m in M.struct_methods(s):
                    yield M.method_function_name(s.name, m.name), m


def source_name(name: str) -> str:
    """`f` for the overload `f__ov1` (`overloads.canonicalize_library`)."""
    return re.sub(r"__ov\d+$", "", name)


def refused_definition(exc, statements, left_out):
    """`(name, why)` for the definition of `statements` that `exc` is about, or
    None when it is about none of them.

    A refusal states the function as its first word; one that does not was
    raised while a pass was at a function (`M.each_function`)."""
    stated = re.match(r"([A-Za-z_][\w.]*): ", str(exc))
    declared = {name for name, _node in _definitions(statements)}
    for name in (stated and stated.group(1).replace(".", "_"),
                 _attribute(exc, "definition")):
        if name and name not in left_out and (
                name in declared or source_name(name) in declared):
            return name, _attribute(exc, "because") or str(exc)
    return None


def mark(statements, left_out) -> None:
    """Mark the bodies `left_out` names, so that nothing compiles them."""
    for name, node in _definitions(statements):
        if name in left_out:
            setattr(node, _MARK, left_out[name])


def without(statements, left_out) -> dict:
    """`statements` without the bodies `left_out` names, copied where one goes."""
    if not left_out:
        return statements
    out = {}
    for path, stmts in statements.items():
        gone = {id(node) for name, node in _definitions({path: stmts})
                if name in left_out}
        out[path] = kept = []
        for s in stmts:
            if id(s) in gone:
                continue
            if any(id(m) in gone for m in getattr(s, "methods", None) or ()):
                s = copy.copy(s)
                s.methods = [m for m in s.methods if id(m) not in gone]
            kept.append(s)
    return out


def is_left_out(fn) -> bool:
    return getattr(fn, _MARK, None) is not None


def refuse_uses(functions, left_out) -> None:
    """Refuse a function that names a definition this library is built without.

    Asked after the method calls are lifted, so `x.m()` is `S_m(x)` here."""
    if not left_out:
        return
    for fn in functions:
        for node in M.iter_nodes(fn.body):
            if isinstance(node, F.IdentExpr) and node.name in left_out \
                    and not M.callee_is_a_bound_value(fn, node.name):
                raise UncompiledUse(fn.name, node.name, left_out[node.name])


def refuse_symbols(symbols, left_out, functions=(), imports=None) -> None:
    """Refuse an image that binds as a symbol one of those definitions (a call
    the source does not spell, such as an operator's), or a function of a module
    this one is in an import cycle with, whose name the C library may also have.

    `imports` is `{local name: (module, name there)}`."""
    bound = {str(symbol).lstrip("_") for symbol in symbols or ()}
    for name in left_out or ():
        if name.lstrip("_") in bound:
            raise UncompiledUse(None, name, left_out[name])
    back = {local: module for local, (module, name) in (imports or {}).items()
            if module in M.unbuilt_import_names()
            and name.lstrip("_") in bound}
    for fn in functions if back else ():
        for node in M.iter_nodes(fn.body):
            if isinstance(node, F.CallExpr) \
                    and isinstance(node.func, F.IdentExpr) \
                    and node.func.name in back:
                raise M.CodegenError(M.import_cycle_refusal(
                    fn.name, node.func.name, back[node.func.name]))


def forwarded(reexports, linked, cyclic) -> dict:
    """`{name: why}` for the re-exported names no library here can define: its
    own was built without the definition, or is one of `cyclic`, the modules
    that import this one in their turn and are not built yet."""
    out = {}
    for name, (module, kind, defines) in (reexports or {}).items():
        if module in cyclic and kind == "function":
            out[name] = M.import_cycle_note(module)
        for lib in linked or ():
            for left, why in (lib.get("uncompiled") or {}).items():
                if source_name(left) == defines:
                    out[name + left[len(defines):]] = why
    return out
