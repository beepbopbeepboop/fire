#!/usr/bin/env python3
"""Shadow report for the GIR type solver (S2).

Compares the solver's lowered return type with the backend's emitted
definition for every unannotated free function and method in the closure.

Usage:
    python3 tools/tsolve_report.py [-v] <root.py> <dump.ci>
    python3 tools/tsolve_report.py --explain <root.py> <module.py:Name substring>

The tool:
1. Builds the solver program for the import closure of root.py (using the
   same ClosureLoader as the compiler)
2. Parses the dump.ci to extract the backend's emitted return types
3. Compares and prints agreement/disagreement rows
"""
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fire_compiler as N
import ast_rewriter
import gimple_codegen
from mojo.tsolve import solve_closure, lower
from mojo.tsolve.summarize import ModuleFile
from mojo.middle.funcs_shared import ClosureLoader, parse_module_file


class FakeGen:
    """Minimal gen for _resolve_type calls during lowering."""
    def _resolve_type(self, name: str) -> str:
        return name + ' *'


def module_qualifier(q: str) -> str:
    """The ONE module-string -> C-qualifier sanitization (from exprtypes.py)."""
    if not q:
        return q
    return q.lstrip('.').replace('.', '_').replace('-', '_')


def parse_backend_returns(ci_path: str) -> dict:
    """Parse the dump.ci to extract backend-emitted return types for all functions.
    
    Returns a dict mapping mangled function name -> return type string.
    """
    with open(ci_path) as f:
        content = f.read()

    # Pattern to match function definitions: return_type name(params) {
    # Handles: int64_t name, char * name, StructName * name, MojoList * name, etc.
    pattern = r'^(\w+(?:\s*\*)?)\s+(\w+)\s*\([^)]*\)\s*\{'
    matches = re.findall(pattern, content, re.MULTILINE)

    funcs = {}
    for ret_type, name in matches:
        funcs[name] = ret_type.strip()

    # A function the dump only DECLARES (`extern T name (...);`, the stub of a symbol defined in a
    # sibling unit) still states its emitted return type, and for a class method of another module
    # that stub is the only place this dump says anything about it. A definition wins over a stub.
    # (with or without the `extern`: the forward declarations of a unit's own imports have none.)
    proto_pat = r'^(?:extern\s+)?(\w+(?:\s*\*)?)\s+(\w+)\s*\([^)]*\)\s*;'
    for ret_type, name in re.findall(proto_pat, content, re.MULTILINE):
        if ret_type.strip() in ('return', 'typedef', 'else', 'goto', 'case'):
            continue
        funcs.setdefault(name, ret_type.strip())

    return funcs


# (path, name) -> the solver's STy kind of that row ('dyn', 'int', 'str', ...), kept apart from the ctype because
# `dyn` and a real `int` both lower to int64_t and the mismatch classes below depend on which it was.
SOLVER_KINDS: dict = {}


def build_solver_returns(root_path: str) -> dict:
    """Build the solver's return types for the import closure of root_path.
    
    Uses the same ClosureLoader as the compiler to load all imported modules.
    
    Returns a dict mapping (module_path, func_name) -> solver return type (lowered to C).
    """
    # Create a gen for the ClosureLoader (needed for module path lookup)
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = root_path
    
    # Parse the root module
    stmts = ast_rewriter.rewrite(N.Parser(N.py_tokenize(open(root_path).read())).parse_module())
    
    # Use the compiler's ClosureLoader to load the full import closure
    loader = ClosureLoader(gen)
    sol = solve_closure(os.path.abspath(root_path), stmts, loader)

    results = {}

    for key, fs in sol.prog.fns.items():
        if not fs.annotated_ret and fs.decidable:
            t = sol.prog.vars[fs.ret]
            if t.kind != 'bot' and not sol.has_bot_return(fs):
                solver_ctype = lower.ret_ctype(FakeGen(), t)
                # key is FuncKey: path + '\x1f' + name
                path, name = key.split('\x1f', 1)
                results[(path, name)] = solver_ctype
                SOLVER_KINDS[(path, name)] = t.kind

    return results


_HASH_SUFFIX = re.compile(r'^(.+)_([0-9a-f]{6})$')


def strip_overload_hash(bname: str) -> str:
    """The backend's symbol without its overload-id suffix (`lookup_1b532c` -> `lookup`).

    A six-hex tail on a name that has more before it is the overload id
    (`overload_suffix_for`); `reset_stats` and `Counter_inc` have none. Stripping
    never produces an empty base, so a symbol that IS six hex digits is left alone."""
    m = _HASH_SUFFIX.match(bname)
    return m.group(1) if m else bname


def module_qualifiers(path: str, root_path: str) -> list:
    """Every spelling of this module's C qualifier the backend may have used for `path`.

    The backend qualifies an imported module's functions with its dotted import
    name sanitized by `module_qualifier` (`mojo/middle/exprtypes.py` ->
    `mojo_middle_exprtypes`), and a module reached through a relative or aliased
    import may carry only a tail of that name (`middle_exprtypes`, `exprtypes`).
    All suffixes of the dotted name are candidates, longest first."""
    root_dir = os.path.dirname(os.path.abspath(root_path))
    ap = os.path.abspath(path)
    try:
        rel = os.path.relpath(ap, root_dir)
    except ValueError:
        rel = ap
    if rel.startswith('..'):
        rel = ap.lstrip(os.sep)
    parts = rel[:-3].split(os.sep) if rel.endswith('.py') else rel.split(os.sep)
    parts = [x for x in parts if x and x != '__init__']
    quals = []
    for k in range(len(parts)):
        quals.append(module_qualifier('.'.join(parts[k:])))
    return quals


_GENERATED_PREFIXES = ('root__mojo_global_get_', '__mojo_', '__mgco_', '_alloc_', '_init_', '_mojo_', 'mojo_')


def is_generated_symbol(bname: str) -> bool:
    """A backend symbol that no source function of the program owns: the module-global
    getters, the struct-repr/getattr registration stubs, coroutine bodies and trampolines,
    and allocator/runtime helpers. Counting them as "backend only" buried the real signal."""
    return bname.startswith(_GENERATED_PREFIXES)


def match_solver_to_backend(solver_returns: dict, backend_funcs: dict, root_path: str = '') -> list:
    """Match solver results to backend emitted functions.

    A solver key is (module path, name); the backend's symbol for it is `name`
    in the root module and `<qualifier>_<name>` elsewhere, each with an optional
    overload-id suffix (an overloaded or generic function has one symbol per
    overload, all sharing a base). A solver row matches the backend base it
    names; when several overloads share the base the row is a `match` if ANY of
    them agrees and a `mismatch` otherwise (reported with every overload's type).

    Returns list of (solver_key, solver_ctype, backend_name, backend_ctype, status),
    status in 'match', 'mismatch', 'unmatched', 'backend_only'."""
    results = []
    by_base: dict = {}
    for bname, bctype in backend_funcs.items():
        by_base.setdefault(strip_overload_hash(bname), []).append((bname, bctype))
        by_base.setdefault(bname, [])      # an unhashed symbol is its own base
        if (bname, bctype) not in by_base[bname]:
            by_base[bname].append((bname, bctype))
    matched_backend = set()
    root_abs = os.path.abspath(root_path) if root_path else ''

    for (path, name), solver_ctype in solver_returns.items():
        # A method's solver name is `Class.method`; its backend symbol is `Class_method`
        # (`_struct_method_csym`), qualified like a free function when the class is not the root's.
        sym = name.replace('.', '_')
        cands = []
        if (root_abs and os.path.abspath(path) == root_abs) or '.' in name:
            # a class method's symbol carries the CLASS name, not the module's (`GimpleGen__lower_x`)
            cands.append(sym)
        for q in module_qualifiers(path, root_path or path):
            cands.append(f"{q}_{sym}")
        hit = None
        for c in cands:
            if c in by_base and by_base[c]:
                hit = by_base[c]
                break
        if hit is None:
            results.append(((path, name), solver_ctype, None, None, 'unmatched'))
            continue
        for bname, _bc in hit:
            matched_backend.add(bname)
        if any(bc == solver_ctype for _bn, bc in hit):
            bn, bc = next((x for x in hit if x[1] == solver_ctype))
            results.append(((path, name), solver_ctype, bn, bc, 'match'))
        else:
            bn = ','.join(x[0] for x in hit)
            bc = ','.join(sorted(set(x[1] for x in hit)))
            results.append(((path, name), solver_ctype, bn, bc, 'mismatch'))

    # An unmatched row whose WHOLE MODULE matched nothing is a module this dump never compiled
    # (the solver follows nested and conditional imports the backend closure does not), not a
    # naming gap: say so, so the rows that remain 'unmatched' are the ones to look at.
    _mod_hits: dict = {}
    for r in results:
        if r[0] is not None and r[4] in ('match', 'mismatch'):
            _mod_hits[r[0][0]] = _mod_hits.get(r[0][0], 0) + 1
    results = [((r[0], r[1], r[2], r[3], 'not_emitted')
                if (r[4] == 'unmatched' and _mod_hits.get(r[0][0], 0) == 0) else r) for r in results]

    # Backend functions no solver row named: only those with a possible source function are
    # interesting (generated helpers, global getters and registration stubs never have one).
    for bname, bctype in backend_funcs.items():
        if bname not in matched_backend:
            results.append((None, None, bname, bctype, 'backend_only'))

    return results


def describe_term(prog, t, depth: int = 0) -> str:
    """One term, spelled for a human: `op name -> solved type` with its arguments nested (to depth 3)."""
    from mojo.tsolve import solve as _solve
    ty = _solve.eval_term(prog, t)
    head = f"{t.op}{(' ' + t.name) if t.name else ''}"
    if t.var >= 0:
        head += f" [{prog.var_names[t.var]}]"
    out = f"{head} -> {ty.key}"
    if depth < 3 and t.args and ty.kind in ('dyn', 'bot'):
        inner = '; '.join(describe_term(prog, a, depth + 1) for a in t.args)
        out += f"  ( {inner} )"
    return out


def explain(root_path: str, wanted: str) -> int:
    """`--explain <substring>`: for every solver function whose `path:name` contains the substring, print
    the solved return type and, per return site, the term and what it evaluated to, so a `dyn` can be traced
    to the sub-term that made it."""
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = root_path
    stmts = ast_rewriter.rewrite(N.Parser(N.py_tokenize(open(root_path).read())).parse_module())
    sol = solve_closure(os.path.abspath(root_path), stmts, ClosureLoader(gen))
    shown = 0
    for key, fs in sol.prog.fns.items():
        path, name = key.split('\x1f', 1)
        if wanted not in f"{os.path.basename(path)}:{name}":
            continue
        shown += 1
        t = sol.prog.vars[fs.ret]
        print(f"{os.path.basename(path)}:{name}  ret={t.key}  annotated={fs.annotated_ret} decidable={fs.decidable}")
        for rt in fs.ret_terms:
            print("    " + describe_term(sol.prog, rt))
    if not shown:
        print(f"no solver function matches {wanted!r}")
    return 0


def classify_mismatch(solver_kind: str, solver_ctype: str, backend_ctype: str) -> str:
    """Why a solver/backend pair differs, and whether it needs work.

    - `refined`: the backend emitted the plain word `int64_t` (it boxes: a `str`, a list, a bool or `void`
      returned through the universal word) where the solver names the real type. The solver is the more
      precise side; S3 lands this by the backend adopting the solver's type.
    - `erased`: the solver says `dyn` (the honest join of unlike kinds, or an unanimity failure) where the
      backend picked one concrete type for an erased pointer. The solver is not wrong; S3 lands this by the
      function returning the boxed word.
    - `entry`: the C `main`, which must return `int` whatever the source function returns.
    - `conflict`: both sides committed to a concrete type and they differ (`char *` vs `MojoList *`, an int
      vs a double): one of them is wrong, and these are the rows to work."""
    if solver_kind == 'dyn':
        return 'erased'
    bset = set(backend_ctype.split(','))
    if bset == {'int64_t'}:
        return 'refined'
    if solver_kind == 'struct' and bset == {'char *'}:
        # A class instance returned as the generic pointer `char *` (the backend has no layout it can
        # name the class by); the solver's struct is the precise answer.
        return 'refined'
    if solver_ctype == 'void' and bset == {'int'}:
        # the C entry point: `int main(void)` is what the platform requires of a function returning nothing.
        return 'entry'
    return 'conflict'


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--explain':
        sys.exit(explain(sys.argv[2], sys.argv[3]))
    args = [a for a in sys.argv[1:] if a != '-v']
    verbose = '-v' in sys.argv[1:]
    if len(args) != 2:
        print("Usage: python3 tools/tsolve_report.py [-v] <root.py> <dump.ci>")
        sys.exit(1)

    root_path = args[0]
    ci_path = args[1]

    if not os.path.exists(root_path):
        print(f"Root file not found: {root_path}")
        sys.exit(1)
    if not os.path.exists(ci_path):
        # This is a SHADOW report: it compares the solver against a real
        # self-host dump. The dump is a bootstrap artifact (a 40 MB
        # whole-closure compile, ~7 minutes and 8+ GB), produced by
        # `make bootstrap`'s stage1 step, so `make check` — which does not run
        # bootstrap — has no dump to read. Failing here made the everyday loop
        # red for an artifact the loop deliberately never builds; skipping is
        # the honest answer, and it is loud: the bootstrap bucket prints the
        # report whenever the artifact exists.
        print(f"SKIP  tsolve-report: no self-host dump at {ci_path} "
              f"(produce one with `make bootstrap`; it writes stage1/fire.ci)")
        return 0

    print(f"Building solver for {root_path}...")
    solver_returns = build_solver_returns(root_path)
    print(f"Solver found {len(solver_returns)} unannotated decidable functions with returns")

    print(f"Parsing backend CI dump {ci_path}...")
    backend_funcs = parse_backend_returns(ci_path)
    print(f"Backend has {len(backend_funcs)} function definitions")

    print("Matching...")
    matches = match_solver_to_backend(solver_returns, backend_funcs, root_path)

    # Report
    match_count = 0
    mismatch_count = 0
    unmatched_solver = 0
    backend_only = 0
    generated = 0
    not_emitted = 0
    mismatch_classes = {}

    for solver_key, solver_ctype, bname, bctype, status in matches:
        if status == 'match':
            match_count += 1
            # Optionally print matches: print(f"MATCH: {solver_key} -> {solver_ctype}")
        elif status == 'mismatch':
            path, name = solver_key
            cls = classify_mismatch(SOLVER_KINDS.get(solver_key, ''), solver_ctype, bctype)
            mismatch_classes[cls] = mismatch_classes.get(cls, 0) + 1
            if cls == 'conflict' or verbose:
                mismatch_count += cls == 'conflict'
                print(f"{cls.upper()}: {path}:{name} solver={solver_ctype} backend({bname})={bctype}")
        elif status == 'not_emitted':
            not_emitted += 1
        elif status == 'unmatched':
            unmatched_solver += 1
            path, name = solver_key
            print(f"UNMATCHED (solver only): {path}:{name} solver={solver_ctype}")
        elif status == 'backend_only':
            if is_generated_symbol(bname):
                generated += 1
                continue
            backend_only += 1
            if verbose:
                print(f"UNMATCHED (backend only): {bname} backend={bctype}")

    print(f"\nSummary:")
    print(f"  MATCH:        {match_count}")
    print(f"  CONFLICT:     {mismatch_count}   (both sides concrete and different: the rows to work)")
    print(f"  REFINED:      {mismatch_classes.get('refined', 0)}   (solver names the type, backend boxed it to int64_t: S3 adopts the solver's)")
    print(f"  ENTRY:        {mismatch_classes.get('entry', 0)}   (`main`: C requires `int`)")
    print(f"  ERASED:       {mismatch_classes.get('erased', 0)}   (solver says dyn, backend picked a pointer type: S3 returns the boxed word)")
    print(f"  SOLVER ONLY:  {unmatched_solver}   (module compiled, function not found: the rows to look at)")
    print(f"  NOT EMITTED:  {not_emitted}   (every row of the module is unmatched: this dump did not compile it)")
    print(f"  BACKEND ONLY: {backend_only}   (annotated, synthesized or from a module the solver was not asked about;"
          f" -v lists them)")
    print(f"  GENERATED:    {generated}   (global getters, registration stubs, coroutine bodies: never a source function)")
    print(f"  TOTAL SOLVER: {len(solver_returns)}")
    print(f"  TOTAL BACKEND: {len(backend_funcs)}")
    if mismatch_count:
        print(f"FAIL  tsolve-report: {mismatch_count} conflicting return type(s) (both sides concrete, different)")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())