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
import functools
import gc
import os
import pickle
import re
import sys
import threading

import fire_compiler as F

from formal import model as M

class UncompiledUse(M.CodegenError):
    """A use of a definition this library is built without; `because` is why
    that one does not compile."""

    def __init__(self, user, name, why):
        super().__init__(M.uncompiled_use_refusal(user, name, None, why))
        self.because = why


class LeftOut(dict):
    """`{name: why}` for the definitions a library is compiled without.

    `suspects` are the sources that refused something in the last try. They are
    asked first and alone, because most of a library with 300 instantiated
    bodies refuses nothing: `SuspectsPass` when none refuses again, and the next
    try compiles everything."""

    suspects: tuple = ()


class SuspectsPass(Exception):
    pass


class Refusals(M.CodegenError):
    """Several refusals of one library: `refused` is `{name: why}`, the text is
    the first one's."""

    def __init__(self, first, refused, sources=()):
        super().__init__(str(first))
        self.refused = dict(refused)
        self.sources = tuple(sources)


def _chain(exc):
    """`exc` and what it was raised from: a refusal is re-raised as a build
    error made from its text, which drops everything but the text. A context
    with another text is an earlier, answered refusal that a retry ran under."""
    while exc is not None:
        yield exc
        inner = exc.__cause__ or exc.__context__
        exc = inner if inner is not None and str(inner) in str(exc) else None


def _attribute(exc, name):
    return next((getattr(e, name) for e in _chain(exc)
                 if getattr(e, name, None) is not None), None)


def _definitions(statements):
    """`(name it compiles to, node)` for every body, and every `comptime` value
    of a module and struct."""
    for stmts in statements.values():
        for s in stmts:
            if isinstance(s, F.FunctionDef):
                yield s.name, s
            elif isinstance(s, F.ComptimeVarStmt):
                yield s.target, s
            elif isinstance(s, F.StructDef):
                yield s.name, s
                for m in M.struct_methods(s):
                    yield M.method_function_name(s.name, m.name), m


def source_name(name: str) -> str:
    """`f` for the overload `f__ov1` (`overloads.canonicalize_library`)."""
    return re.sub(r"__ov\w+$", "", name)


def refused_definitions(exc, statements, left_out) -> dict:
    """`{name: why}` for the definitions of `statements` that `exc` is about and
    `left_out` does not have; empty when it is about none of them."""
    bodies = list(_definitions(statements))
    declared = {name for name, _node in bodies}

    def definitions(name):
        """The declared ones `name` is about: itself, or, for a function lifted
        out of a body as `outer_inner` or `inner`, each it may come from."""
        if name in declared or source_name(name) in declared:
            return [name]
        outer = max((d for d in declared if name.startswith(f"{d}_")),
                    key=len, default=None)
        if outer is not None:
            return [outer]
        return [d for d, node in bodies if isinstance(node, F.FunctionDef)
                and any(isinstance(inner, F.FunctionDef) and inner.name == name
                        for inner in M.iter_nodes(node.body))]

    refused = _attribute(exc, "refused") or refused_among(exc, definitions)
    return {d: why for name, why in refused.items() for d in definitions(name)
            if d not in left_out}


def unprovided_names(exc) -> dict:
    """`{name: why}` for the re-exported names nothing defines, if `exc` is
    about those."""
    return _attribute(exc, "unprovided") or {}


def refused_among(exc, known) -> dict:
    """`{name: why}` for the one function `exc` is about, if `known` has it.

    A refusal states the function as its first word; one that does not was
    raised while a pass was at a function (`M.each_function`)."""
    stated = re.match(r"([A-Za-z_][\w.]*): ", str(exc))
    for name in (stated and stated.group(1).replace(".", "_"),
                 _attribute(exc, "definition")):
        if name and known(name):
            return {name: _attribute(exc, "because") or str(exc)}
    return {}


def refusing_sources(exc) -> tuple:
    """The library sources `exc` is about, if it was asked of each of them."""
    return _attribute(exc, "sources") or ()


#: How many processes ask the sources of a library, and how many sources it
#: takes for that to be worth the forks.
WORKERS = 4
WORTH_WORKERS = 4


def refused_of_each(ask, sources):
    """`[(source, text, {name: why})]` for the `sources` that `ask(source)`
    refuses, asked in `WORKERS` processes; None when that has to be found out
    here: too few of them, no safe `fork`, or an answer that is no refusal of a
    definition.

    Only for a compile whose result is not wanted. A generic struct makes a
    source of each instantiation, and `std/builtin/simd.mojo` has 150 of them
    whose refusals are found one pass at a time."""
    if (len(sources) < WORTH_WORKERS or not hasattr(os, "fork")
            or threading.active_count() > 1):     # a child has only this one
        return None
    sys.stdout.flush()
    sys.stderr.flush()
    children = []
    for k in range(min(WORKERS, len(sources))):
        read, write = os.pipe()
        pid = os.fork()
        if pid == 0:
            status = 1
            try:
                gc.disable()             # it lives for seconds
                os.close(read)
                quiet = os.open(os.devnull, os.O_WRONLY)
                os.dup2(quiet, 1)
                os.dup2(quiet, 2)
                answer = pickle.dumps(_refusals_of(ask, sources, k))
                with os.fdopen(write, "wb") as out:
                    out.write(answer)
                status = 0
            finally:
                os._exit(status)
        os.close(write)
        children.append((pid, read))
    found, whole = {}, True
    for pid, read in children:
        with os.fdopen(read, "rb") as answers:
            text = answers.read()
        part = pickle.loads(text) if os.waitpid(pid, 0)[1] == 0 else None
        whole = whole and part is not None
        found.update(part or {})
    return [(sources[i], *found[i]) for i in sorted(found)] if whole else None


def _refusals_of(ask, sources, k):
    """One worker's part: each `WORKERS`th source from `k`, by index."""
    from formal.build import FormalBuildError     # lazy — cycle
    found = {}
    for i in range(k, len(sources), WORKERS):
        try:
            ask(sources[i])
        except (FormalBuildError, M.CodegenError) as e:
            refused = refusals_in(e)
            if not refused:
                return None
            found[i] = str(e), dict(refused)
    return found


def refusals_in(exc) -> dict:
    """`{name: why}` for the functions `exc` names, whatever unit they are of."""
    return _attribute(exc, "refused") or refused_among(exc, bool)


class Together:
    """A pass's loop over a library's functions that goes on past one it
    refuses, and ends with one refusal for them all:

        together = Together(left_out)
        for fn in together.each(functions):
            with together:
                ...

    A pass whose work on one function does not read another's; the copy it was
    changing is thrown away. With no `left_out` the first refusal is raised."""

    def __init__(self, left_out):
        self._raise = left_out is None
        self._first = self._name = None
        self._refused: dict = {}

    def each(self, functions):
        for fn in M.each_function(functions):
            self._name = fn.name
            yield fn
        if self._first is not None:
            raise Refusals(self._first, self._refused) from self._first

    def __enter__(self):
        return self

    def __exit__(self, _type, exc, _traceback):
        if self._raise or not isinstance(exc, M.CodegenError):
            return False
        found = _attribute(exc, "refused") or {
            self._name: _attribute(exc, "because") or str(exc)}
        self._first = self._first or exc
        self._refused.update(found)
        return True


def refusing_together(check, functions):
    """`check(functions)`, repeated without each function it refuses, and then
    one refusal for all of them.

    For a pass that only reads: each repeat of a compile costs seconds, and a
    module of `std` can have a hundred functions that refuse."""
    refused, first = {}, None
    while True:
        try:
            check(functions)
            break
        except M.CodegenError as e:
            left = {fn.name for fn in functions}
            found = refused_among(e, lambda name: name in left)
            if not found and first is None:
                raise
            first = first or e
            refused.update(found)
            if not found:
                break
            functions = [fn for fn in functions if fn.name not in refused]
    if first is not None:
        raise Refusals(first, refused) from first


def mark(statements, left_out) -> None:
    """Mark the bodies `left_out` names, so that nothing compiles them."""
    for name, node in _definitions(statements):
        if name in left_out:
            M.leave_out(node, left_out[name])


def marked(statements) -> dict:
    """`{name: why}` for the bodies marked in `statements` already."""
    return {name: node._uncompiled for name, node in _definitions(statements)
            if M.is_left_out(node)}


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


@functools.lru_cache(maxsize=None)
def _words(text: str) -> frozenset:
    return frozenset(re.findall(r"[A-Za-z_]\w*", text))


def _type_words(annotation) -> frozenset:
    if annotation is None or isinstance(annotation, str):
        return _words(annotation or "")
    return frozenset(n.name for n in M.iter_nodes([annotation])
                     if isinstance(n, F.IdentExpr))


def names_used(fn) -> set:
    """The names `fn` reads, and those its annotations are written with."""
    names = set(_type_words(fn.return_type))
    for _name, annotation in fn.params or ():
        names |= _type_words(annotation)
    for node in M.iter_nodes(fn.body):
        if isinstance(node, F.IdentExpr):
            names.add(node.name)
        elif isinstance(node, F.VarDecl):
            names |= _type_words(node.type_ann)
    return names


def field_type_names(struct) -> set:
    """The names the types of its fields are written with."""
    return set().union(*(_type_words(getattr(f, "type_ann", None))
                         for f in M.struct_fields(struct)))


def refuse_uses(functions, left_out, structs_by_name=None) -> None:
    """Refuse a function that names a definition this library is built without.

    A struct with a field of a type left out has no layout here, so it is left
    out as well, with its methods.

    Asked after the method calls are lifted, so `x.m()` is `S_m(x)` here. The
    callers of a function refused here are refused with it."""
    if not left_out:
        return
    # `external_call["puts", Int](…)` is lowered by the backend, so a library
    # that left out `std.ffi`'s declaration of the name still compiles a call.
    used = [(fn, names_used(fn) - M.EXTERNAL_CALL_NAMES) for fn in functions]
    layouts = [(st, field_type_names(st))
               for st in (structs_by_name or {}).values()]
    compiled = {fn.name for fn in functions}
    gone, refused, first = dict(left_out), {}, None
    grew = True
    while grew:
        grew = False
        for st, names in layouts:
            name = next(iter(sorted(names & gone.keys())), None)
            if name is not None and st.name not in gone:
                things = (st.name, *(M.method_function_name(st.name, m.name)
                                     for m in M.struct_methods(st)))
                gone.update(dict.fromkeys(things, gone[name]))
                # A struct with no body here (a template, an import) has
                # nothing to leave out, only users.
                if compiled.intersection(things):
                    first = first or UncompiledUse(st.name, name, gone[name])
                    refused.update(dict.fromkeys(things, gone[name]))
                grew = True
        for fn, names in used:
            name = next((n for n in sorted(names & gone.keys())
                         if not M.callee_is_a_bound_value(fn, n)), None)
            if name is not None and fn.name not in gone:
                first = first or UncompiledUse(fn.name, name, gone[name])
                gone[fn.name] = refused[fn.name] = gone[name]
                grew = True
    if first is not None:
        raise Refusals(first, refused)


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
            and name not in M.bound_later_names()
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
        if module in cyclic and kind not in ("type", "template", "comptime"):
            out[name] = M.import_cycle_note(module)
        for lib in linked or ():
            for left, why in (lib.get("uncompiled") or {}).items():
                if defines in (left, source_name(left)):
                    out[name + left[len(defines):]] = why
    return out
