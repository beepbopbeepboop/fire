#!/usr/bin/env python3
"""Static audit for constructs that make the SELF-HOSTED compiler's output
depend on heap addresses.

Every pattern here is one this project has already been bitten by. They are
all fine under CPython — which is why `python3 fire.py --dump` is
byte-reproducible while the compiled compiler was not — and all wrong once
self-hosted, because the backend erases the values involved to int64_t and
the runtime then hashes/orders/compares them as raw pointers.

Patterns, worst first:

  TUPLE-KEY     `d[(a, b)]`, `.get((a, b))`, `(a, b) in d`, `dict[tuple, ...]`
                A tuple lowers to a MojoList; the dict keys on its ADDRESS.
                Lookups miss, and can spuriously HIT on a reused address.
                Fix: a composite string key (`_sms_key`).

  TUPLE-IN      `<tuple> not in <list of tuples>` — compares handles, never
                contents, so the guard never fires.
                Fix: compare a composite string, or field-by-field.

  UNPACK        `for a, b in <container>` — boxes EVERY slot to int64_t, so
                `a == 'literal'` compares a pointer against a string.
                Fix: index the tuple and recover with _as_str/_as_int.

  GENEXPR       `any(... for ...)` / `all(... for ...)` — a bare generator
                expression's body has appended nothing on the compiled path.
                Fix: an explicit loop.

  SORT          `sorted(<a list>)` whose element type the backend may not
                know — falls to `mojo_sorted`, which orders by the raw
                int64_t payload, i.e. by ADDRESS for strings.
                Fix: sort a set (mojo_set_sorted dispatches on slot tags),
                or make the element type provably `char *`.

  SET-ITER      `for x in <a set>:` without sorted() — set iteration is now
                insertion-ordered, so this is only a warning: it is stable
                but still depends on insertion order rather than content.

  ID-KEY        `id(...)` used to build a key — an address by definition.

  ISINSTANCE-SCALAR
                `isinstance(x, str/int/float/bool)` — those are raw unboxed
                values with no runtime marker, so mojo_isinstance cannot
                answer and returns 0: the test is ALWAYS FALSE self-hosted.

  GET-NONE      `x = d.get(k)` (one argument) whose result is later tested
                `x is None` / `x is not None` / `not x` / `if x`, or
                `d.get(k) is None`. On a MISS the self-hosted binary returns
                the shared None box, a NON-ZERO word, so every such test
                reads a miss as a hit and the code goes on to use the box.
                Fix: `k in d` then `d[k]`.

  OPT-RETURN    an UNANNOTATED function with both `return None` (or a bare
                `return`) and `return <value>`. The compiled return slot is
                an untyped word, so `None` is the None box and a caller's
                `r is not None` is true for a miss. Fix: annotate the return
                (`-> Struct`, `-> tuple[str, str] | None`) so a miss is NULL.
                (The same applies to the GimpleGen wrapper method.)

Usage: tools/audit_determinism.py [files...]   (default: the compiler sources)
"""
import ast
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))

DEFAULT = (['gimple_codegen.py']
           + [os.path.join('mojo', 'middle', f)
              for f in sorted(os.listdir(os.path.join(HERE, 'mojo', 'middle')))
              if f.endswith('.py')]
           + [os.path.join('mojo', 'backend_gimple', f)
              for f in sorted(os.listdir(os.path.join(HERE, 'mojo', 'backend_gimple')))
              if f.endswith('.py')]
           + ['fire_compiler.py', 'module_loader.py', 'ast_rewriter.py',
              'imports.py', 'regex_compile.py'])

PATTERNS = [
    ('TUPLE-KEY', re.compile(r'\.(?:get|setdefault|pop)\(\(\s*[^()\[\]]+,')),
    ('TUPLE-KEY', re.compile(r'\[\(\s*[A-Za-z_][\w.]*\s*,\s*[^()\[\]]+\)\]')),
    ('TUPLE-KEY', re.compile(r':\s*dict\[\s*tuple')),
    ('TUPLE-IN',  re.compile(r'\(\s*[A-Za-z_][\w.]*\s*,[^()]*\)\s+(?:not\s+)?in\s+')),
    ('UNPACK',    re.compile(r'\bfor\s+[A-Za-z_]\w*\s*,\s*[A-Za-z_*][\w,\s*]*\s+in\s+')),
    ('GENEXPR',   re.compile(r'\b(?:any|all)\s*\(.*\bfor\b.*\bin\b')),
    ('SORT',      re.compile(r'\bsorted\s*\(')),
    ('SET-ITER',  re.compile(r'\bfor\s+\w+\s+in\s+\w*(?:_set|_names|_needed|s)\b\s*:')),
    ('ID-KEY',    re.compile(r'\bid\s*\(')),
    ('ISINSTANCE-SCALAR',
                  re.compile(r'isinstance\s*\([^,]+,\s*\(?\s*(?:str|int|float|bool)\s*[),]')),
]

# Lines already carrying a deliberate, reviewed fix.
EXEMPT = re.compile(r'_as_str|_as_int|_as_set|_as_list|_sms_key|_c_field_name'
                    r'|mojo_set_sorted|sorted\(set\(')


def audit(paths):
    hits = {}
    for rel in paths:
        p = os.path.join(HERE, rel)
        if not os.path.exists(p):
            continue
        for n, line in enumerate(open(p, encoding='utf8'), 1):
            s = line.split('#', 1)[0]
            if not s.strip():
                continue
            for kind, rx in PATTERNS:
                if not rx.search(s):
                    continue
                if kind in ('SORT', 'UNPACK', 'SET-ITER') and EXEMPT.search(s):
                    continue
                hits.setdefault(kind, []).append((rel, n, line.rstrip()[:130]))
    return hits


def _is_get1(n):
    """`<expr>.get(k)` with exactly one positional argument and no default."""
    return (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == 'get' and len(n.args) == 1 and not n.keywords)


def _shallow(fn):
    """Every node of `fn`'s own body, not descending into nested defs/lambdas
    (those are audited as functions in their own right)."""
    stack = list(fn.body)
    while stack:
        n = stack.pop()
        yield n
        for c in ast.iter_child_nodes(n):
            if not isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.Lambda, ast.ClassDef)):
                stack.append(c)


def _is_none_const(n):
    return isinstance(n, ast.Constant) and n.value is None


def audit_ast(paths):
    """GET-NONE and OPT-RETURN: shapes that need the statement structure."""
    hits = {}

    def add(kind, rel, lines, n):
        text = lines[n - 1].rstrip()[:130] if 0 < n <= len(lines) else ''
        hits.setdefault(kind, []).append((rel, n, text))

    for rel in paths:
        p = os.path.join(HERE, rel)
        if not os.path.exists(p):
            continue
        text = open(p, encoding='utf8').read()
        lines = text.split('\n')
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = list(_shallow(fn))
            if fn.returns is None:
                has_none = has_val = False
                for n in body:
                    if isinstance(n, ast.Return):
                        if n.value is None or _is_none_const(n.value):
                            has_none = True
                        else:
                            has_val = True
                if has_none and has_val:
                    add('OPT-RETURN', rel, lines, fn.lineno)
            gets = {}
            for n in body:
                if (isinstance(n, ast.Assign) and len(n.targets) == 1
                        and isinstance(n.targets[0], ast.Name)
                        and _is_get1(n.value)):
                    gets[n.targets[0].id] = n.lineno
            seen = set()
            for n in body:
                line = None
                if (isinstance(n, ast.Compare) and len(n.ops) == 1
                        and isinstance(n.ops[0], (ast.Is, ast.IsNot))
                        and _is_none_const(n.comparators[0])):
                    left = n.left
                    if _is_get1(left) or (isinstance(left, ast.Name) and left.id in gets):
                        line = n.lineno
                elif (isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not)
                        and isinstance(n.operand, ast.Name) and n.operand.id in gets):
                    line = n.lineno
                elif (isinstance(n, ast.If) and isinstance(n.test, ast.Name)
                        and n.test.id in gets):
                    line = n.lineno
                if line is not None and line not in seen:
                    seen.add(line)
                    add('GET-NONE', rel, lines, line)
    return hits


def main(argv):
    paths = argv or DEFAULT
    hits = audit(paths)
    for _k, _rows in audit_ast(paths).items():
        hits.setdefault(_k, []).extend(_rows)
    order = ['GET-NONE', 'OPT-RETURN', 'TUPLE-KEY', 'TUPLE-IN', 'ID-KEY',
             'GENEXPR', 'UNPACK', 'ISINSTANCE-SCALAR', 'SORT', 'SET-ITER']
    total = 0
    for kind in order:
        rows = hits.get(kind, [])
        total += len(rows)
        print(f'\n=== {kind}: {len(rows)} ===')
        for rel, n, line in rows[:40]:
            print(f'  {rel}:{n}: {line.strip()}')
        if len(rows) > 40:
            print(f'  ... and {len(rows) - 40} more')
    print(f'\nTOTAL: {total}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
