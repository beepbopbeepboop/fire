"""Pin: every global name the compiler's own sources read is BOUND somewhere.

The whole-closure `--dump-full` of `fire.py` is the reference build, and it is
the only run that exercises some of the compiler's own branches: the frozen
`GimpleGen` signature table is installed only for a self-host root compile, so
`emit_funcs._gen_struct_method`'s frozen-row read executes in `--dump-full
fire.py` and nowhere else. That read named `_as_list` — which `emit_funcs.py`
never imported — so the module compile of `gimple_codegen` raised
`NameError: name '_as_list' is not defined`, was rolled back, and `fire.ci` was
produced through the inline source-inclusion fallback instead. The visible
symptom was one line ("# ERROR: compiling imported module 'gimple_codegen'")
buried in a 12-minute build, and 649 tests were structurally blind to it
because a `NameError` inside an unreached branch is not a compile error.

A name that nothing binds cannot come from anywhere. This test reads every
compiler source with `symtable`, so it sees exactly Python's own answer for
"is this a global reference?", and reports each one no module-level binding
provides. `from x import *` is resolved to the exact exported set (its own
module-level bindings, or its literal `__all__`), not waved through: that is
what let `emit_calls._lnc_pad_args`'s `kwarg_exprs` hide behind `emit_calls.py`'s
star imports, and the underscore names star imports never bind are the reason
`_as_list` itself was invisible for the whole 12 minutes.

The four instances this file was written with, all found by exactly this scan:
`emit_funcs._gen_struct_method`'s `_as_list`, `emit_calls._lnc_pad_args`'s
`kwarg_exprs`, `driver._compile_optional_unit`'s `optional_unit_cc` /
`optional_unit_cc_flags`, and `myinterpreter`'s `execute_MatchStmt` (`value`)
and `Variant.__repr__` (`args`).

Deliberately NOT reported, and why:
  * a star import whose source cannot be resolved (a stdlib module, a package
    `__init__`, a dynamic `__all__`) — then any non-underscore name may be
    bound, so none is reported (conservative); underscore names still are,
    since no star import binds those;
  * dunders (`__file__`, `__conditional_annotations__`) — supplied by the
    interpreter, not by the source;
  * annotation scopes (PEP 649/749) — a compiler source may annotate with a
    Mojo-only type name that is never evaluated at run time.
"""
import ast
import builtins
import os
import symtable
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The compiler's own sources: the `--dump-full` closure's roots and every
# module under `mojo/`. Test files are not compiled by the compiler, and
# `tools/` is deliberately out.
SKIP_DIRS = {'__pycache__', 'build', 'stage1', 'stage2', 'stage3', '.git',
             '.mojo', 'Lib', 'test', 'tests', 'benchmarks', 'tools'}
BUILTINS = set(dir(builtins))


def _sources():
    out = []
    for name in sorted(os.listdir(HERE)):
        if name.startswith('test_') or name.startswith('zz_'):
            continue
        if name.endswith('.py') and os.path.isfile(os.path.join(HERE, name)):
            out.append(name)
    for dp, dn, fn in os.walk(os.path.join(HERE, 'mojo')):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        for name in sorted(fn):
            if name.endswith('.py'):
                out.append(os.path.relpath(os.path.join(dp, name), HERE))
    return out


def _module_path(modname):
    """The source file for a dotted module name, or None if this tree has none."""
    base = os.path.join(HERE, *modname.split('.'))
    for cand in (base + '.py', os.path.join(base, '__init__.py')):
        if os.path.isfile(cand):
            return cand
    return None


def _module_bindings(st) -> set:
    bound = set()
    for sym in st.get_symbols():
        if (sym.is_assigned() or sym.is_imported() or sym.is_namespace()
                or sym.is_parameter()):
            bound.add(sym.get_name())
    return bound


def _literal_all(src):
    """`__all__`'s string elements when it is a literal list/tuple/set, else None."""
    for node in ast.parse(src).body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == '__all__' for t in node.targets):
            continue
        if not isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
            return None
        out = set()
        for elt in node.value.elts:
            if not (isinstance(elt, ast.Constant) and isinstance(elt.value, str)):
                return None
            out.add(elt.value)
        return out
    return None


def _module_exports(modname, _active=()):
    """The names `from modname import *` binds, or None when unknowable.

    `_active` breaks import cycles: a module reached while it is already being
    resolved cannot be answered without a fixed point, so it is reported as
    unknowable (the caller then stays conservative)."""
    if modname.startswith('.'):
        return None
    path = _module_path(modname)
    if path is None or modname in _active:
        return None
    src = open(path, encoding='utf-8', errors='replace').read()
    all_names = _literal_all(src)
    if all_names is not None:
        return all_names
    try:
        st = symtable.symtable(src, path, 'exec')
    except SyntaxError:                       # pragma: no cover - defensive
        return None
    names = {n for n in _module_bindings(st) if not n.startswith('_')}
    # A star-imported module re-exports ITS star imports' names too.
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.ImportFrom) and node.module
                and any(a.name == '*' for a in node.names)):
            sub = _module_exports(node.module, _active + (modname,))
            if sub is None:
                return None
            names |= sub
    return names


def _star_bound(src):
    """`(names a star import is KNOWN to bind, whether any star is unknowable)`."""
    known, unknown = set(), False
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.ImportFrom):
            continue
        if not any(a.name == '*' for a in node.names):
            continue
        exports = _module_exports(node.module) if node.module else None
        if exports is None:
            unknown = True
        else:
            known |= exports
    return known, unknown


def _is_annotation(t) -> bool:
    t = getattr(t, 'name', t)
    return str(t).lower() == 'annotation'


def undefined_names(path: str) -> list:
    """`[(scope, line, name)]` for `path`'s unbound global references."""
    src = open(path, encoding='utf-8', errors='replace').read()
    st = symtable.symtable(src, path, 'exec')
    bound = _module_bindings(st)
    known, star_unknown = _star_bound(src)
    bound |= known
    bad = []

    def walk(table):
        if _is_annotation(table.get_type()):
            return
        for name in table.get_identifiers():
            if name.startswith('__') and name.endswith('__'):
                continue
            if star_unknown and not name.startswith('_'):
                continue
            try:
                sym = table.lookup(name)
            except KeyError:
                continue
            if sym.is_global() and name not in bound and name not in BUILTINS:
                bad.append((table.get_name(), table.get_lineno(), name))
        for child in table.get_children():
            walk(child)

    walk(st)
    return sorted(set(bad))


def main() -> int:
    failures = []
    files = _sources()
    for rel in files:
        try:
            bad = undefined_names(os.path.join(HERE, rel))
        except SyntaxError as e:              # pragma: no cover - defensive
            failures.append(f'{rel}: cannot parse: {e}')
            continue
        for scope, line, name in bad:
            where = rel if scope == 'top' else f'{rel}:{scope}'
            failures.append(f'{where} (line {line}): name {name!r} is never bound')
    if failures:
        print('FAIL: compiler sources read names nothing binds:')
        for f in failures:
            print('  ' + f)
        return 1
    print(f'PASS ({len(files)} compiler sources, every global name bound)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
