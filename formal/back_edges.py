"""The back edge of an import cycle, bound at load time.

A library links the ones built before it, so a module that imports one further
up the build (`std.sys` and `std.memory` import each other) has no library to
link for that edge. What that module WILL export is read from its source
instead, and the calls are left undefined in the image until both are loaded
(`doc/ABI.md`, "Import cycles").

Only a function whose whole boundary is words the source states is bound this
way (`_is_word_function`): everything else in a manifest row is a fact about a
compilation that has not happened yet. Such a function may still not compile,
and then the library promised a symbol its module does not have. The outermost
build sees that once everything is built, denies the symbol and starts again
(`missing`), so the call is refused by name in the function that makes it.
"""

import functools
import os

from formal import model as M

_BUILDING = [0]
#: `(source path, symbol)` this build may no longer bind: the module at that
#: path turned out not to publish it.
_DENIED: set = set()
#: `(arch, source path, symbol)` some library of this build left to load time.
_NEEDS: set = set()
#: `source path -> export prefix` of the modules being built.
_PREFIXES: dict = {}


def note_prefix(path: str, prefix: str) -> None:
    _PREFIXES[path] = prefix


def _is_word_type(ann) -> bool:
    return isinstance(ann, str) and (
        ann in M.SCALAR_TYPE_WIDTHS or ann in ("Int", "UInt", "Bool", "String"))


def _is_word_function(fn) -> bool:
    """Whether `fn`'s declaration states all a caller in another image needs."""
    if fn.comptime_params or fn.is_async or fn.is_generator:
        return False
    result = getattr(fn, "return_type", None)
    if result not in (None, "None") and not _is_word_type(result):
        return False
    return all(_is_word_type(p[1]) and not p[0].startswith("*")
               for p in fn.params)


def manifest(path: str) -> dict:
    """The manifest the library of the module at `path` is going to have, as
    far as its source says (`build.load_dylib_manifests`' shape); None when it
    offers nothing to bind this way."""
    import fire_compiler as F

    from formal.build import _export_entries          # lazy — cycle
    from formal.overloads import canonical_statements

    prefix = _PREFIXES.get(path)
    if not prefix:
        return None
    functions = {s.name: s for s in canonical_statements(path)
                 if isinstance(s, F.FunctionDef)}
    exports = []
    for name, (module, entry, symbol) in _export_entries(
            [path], {path: prefix}).items():
        fn = functions.get(name)
        if fn is None or (path, symbol) in _DENIED or not _is_word_function(fn):
            continue
        exports.append({"name": name, "symbol": symbol, "module": module,
                        "signature": entry.get("signature") or ""})
    if not exports:
        return None
    amap = {e["name"]: e["symbol"] for e in exports}
    return {"forward": True, "install_name": None, "path": None,
            "source": path, "instantiation_sources": [], "map": amap,
            "exports": exports, "module": prefix, "reexports": {},
            "constants": {}, "variables": [], "containers": [],
            "symbols": set(amap.values()), "traits": [], "withheld": {},
            "uncompiled": {}, "uncompiled_instances": []}


def note_bound(arch: str, forward: list, external_syms) -> list:
    """Record which of `forward`'s symbols an image of `arch` binds; returns
    the sources whose libraries it therefore needs loaded beside it."""
    bound = {str(s).lstrip("_") for s in external_syms or ()}
    sources = []
    for lib in forward:
        used = [s for s in lib["symbols"] if s.lstrip("_") in bound]
        for symbol in used:
            _NEEDS.add((arch, lib["source"], symbol))
        if used:
            sources.append(lib["source"])
    return sorted(sources)


def _deny_missing() -> bool:
    """Deny the promised symbols the built libraries do not export; False when
    every back edge is bound."""
    from formal import imports                        # lazy — cycle
    from formal.build import load_dylib_manifests
    have: dict = {}
    for arch, path, _symbol in _NEEDS:
        if (arch, path) not in have:
            libs = {v for (a, p, _k), v in imports._BUILT.items()
                    if a == arch and p == path}
            have[(arch, path)] = {
                s for lib in load_dylib_manifests(sorted(libs))
                for s in lib["symbols"]}
    lost = {(path, symbol) for arch, path, symbol in _NEEDS
            if symbol not in have[(arch, path)]} - _DENIED
    _DENIED.update(lost)
    _NEEDS.clear()
    return bool(lost)


def retrying(build):
    """`build`, repeated while a library left to load time a symbol that the
    module it names turned out not to publish. Only the outermost build asks:
    the ones on the way belong to its closure."""
    @functools.wraps(build)
    def run(*args, **kwargs):
        if _BUILDING[0]:
            return build(*args, **kwargs)
        from formal import imports                    # lazy — cycle
        _DENIED.clear()
        _NEEDS.clear()
        _BUILDING[0] += 1
        try:
            while True:
                # A build that fails is not asked again: denying a symbol only
                # takes definitions away, so it cannot make one succeed.
                result = build(*args, **kwargs)
                if not _deny_missing():
                    return result
                # It would not load; the next try may refuse to build.
                if result.get("path") and os.path.exists(result["path"]):
                    os.unlink(result["path"])
                imports._BUILT.clear()
                imports._REFUSED.clear()
        finally:
            _BUILDING[0] -= 1
    return run
