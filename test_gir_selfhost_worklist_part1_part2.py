"""GIR self-host worklist part 1 part 2: no set-bound name reaches `sorted()` in the typed-except lowering.

The self-hosted compiler lowers an empty `set()` local to a NULL pointer, so `sorted(<set>)`
of that local segfaults in `mojo_set_sorted(NULL)` for every typed `except` handler. The
reference compiler lowers the same source correctly, so only the self-hosted build shows it.
The source shape that makes it possible is a `sorted(<Name>)` call in a function of the
emitter that touches the typed-except lowering (`TryStmt` / `_exc_*`) where `<Name>` is bound to
`set(...)`, a set literal, or a set comprehension in that same function.

This test walks the AST of every `mojo/backend_gimple/emit_*.py` file and fails on any such
call. It also compiles `tools/pydiff_corpus/containers/34_list_copy_independent.py` and asserts
the emitted C contains no `mojo_set_sorted(`.

Run under tools/memcap.py --limit-gb 8.
"""
import ast
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EMIT_GLOB = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_*.py')
CONTAINER_PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'containers',
                                 '34_list_copy_independent.py')


def _is_set_value(node: ast.AST) -> bool:
    """True when an expression builds a set: `set(...)`, `{a, b}` or a set comprehension."""
    if isinstance(node, (ast.Set, ast.SetComp)):
        return True
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'set')


def _touches_typed_except(fn: ast.AST) -> bool:
    """A function is in the typed-except lowering when its name or body names `TryStmt`
    or an `_exc_` helper/attribute."""
    if 'TryStmt' in getattr(fn, 'name', '') or '_exc_' in getattr(fn, 'name', ''):
        return True
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and ('TryStmt' in n.id or n.id.startswith('_exc_')):
            return True
        if isinstance(n, ast.Attribute) and ('TryStmt' in n.attr or n.attr.startswith('_exc_')):
            return True
    return False


def _set_bound_names(fn: ast.AST) -> set:
    """Names assigned a set value anywhere in `fn` (its own body, not nested defs)."""
    names = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign) and _is_set_value(n.value):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(n, ast.AnnAssign) and n.value is not None and _is_set_value(n.value):
            if isinstance(n.target, ast.Name):
                names.add(n.target.id)
    return names


def _sorted_of_set_names(fn: ast.AST):
    """Yield (lineno, name) for every `sorted(<Name>)` in `fn` whose Name is set-bound there."""
    bound = _set_bound_names(fn)
    if not bound:
        return
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == 'sorted' and n.args
                and isinstance(n.args[0], ast.Name) and n.args[0].id in bound):
            yield n.lineno, n.args[0].id


def find_violations():
    violations = []
    for path in sorted(glob.glob(EMIT_GLOB)):
        with open(path, encoding='utf8') as f:
            tree = ast.parse(f.read(), filename=path)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _touches_typed_except(fn):
                continue
            for lineno, name in _sorted_of_set_names(fn):
                rel = os.path.relpath(path, HERE)
                violations.append('%s:%d: sorted(%s) in %s() where %s is set-bound'
                                  % (rel, lineno, name, fn.name, name))
    return violations


def check_containers_34() -> tuple:
    """Compile the container program. Returns (C text length, `mojo_set_sorted(` lines in it)."""
    sys.path.insert(0, HERE)
    import gimple_codegen
    with open(CONTAINER_PROGRAM, encoding='utf8') as f:
        src = f.read()
    c_text = gimple_codegen.compile_to_gimple(src, do_imports=False,
                                              filename=CONTAINER_PROGRAM)
    return len(c_text), [ln for ln in c_text.splitlines() if 'mojo_set_sorted(' in ln]


def main() -> int:
    failed = False

    violations = find_violations()
    if violations:
        failed = True
        print('FAIL: %d set-bound sorted() call(s) reachable from the typed-except lowering:'
              % len(violations))
        for v in violations:
            print('  ' + v)
    else:
        print('PASS: no set-bound sorted() call in any emit_*.py typed-except function')

    c_len, hits = check_containers_34()
    if c_len == 0:
        failed = True
        print('FAIL: compiling containers/34 produced no C output')
    elif hits:
        failed = True
        print('FAIL: compiled containers/34 still emits mojo_set_sorted(:')
        for h in hits[:10]:
            print('  ' + h.strip())
    else:
        print('PASS: compiled containers/34 contains no mojo_set_sorted(')

    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
