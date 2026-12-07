#!/usr/bin/env python3
"""Shadow report for the GIR type solver (S2).

Compares the solver's lowered return type with the backend's emitted
definition for every unannotated free function and method in the closure.

Usage:
    python3 tools/tsolve_report.py <root.py> <dump.ci>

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

    return funcs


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

    return results


def parse_backend_name(bname: str):
    """Parse a backend mangled name into (qualifier, func_name, hash).
    
    Backend names look like: imports_resolve_source_d719e0
    Returns (qualifier, func_name, hash) or (None, None, None) if not matching.
    """
    parts = bname.rsplit('_', 2)
    if len(parts) == 3 and len(parts[2]) == 6 and all(c in '0123456789abcdef' for c in parts[2]):
        return parts[0], parts[1], parts[2]
    return None, None, None


def match_solver_to_backend(solver_returns: dict, backend_funcs: dict) -> list:
    """Match solver results to backend emitted functions.
    
    Returns list of (solver_key, solver_ctype, backend_name, backend_ctype, status).
    status is 'match', 'mismatch', or 'unmatched'.
    """
    results = []

    # Build a mapping from (qualifier, func_name) -> backend info
    backend_by_qual = {}
    for bname, bctype in backend_funcs.items():
        qual, func_name, hash_ = parse_backend_name(bname)
        if qual is not None:
            backend_by_qual.setdefault(qual, {})[func_name] = (bname, bctype)

    matched_backend = set()

    for (path, name), solver_ctype in solver_returns.items():
        # Get the qualifier from the path - compute it the same way the backend does
        # The backend qualifier is the module name sanitized
        module_name = os.path.basename(path)[:-3]  # remove .py
        qual = module_qualifier(module_name)

        # Try to find in backend
        found = False
        if qual in backend_by_qual:
            # Try exact match on function name
            if name in backend_by_qual[qual]:
                bname, bctype = backend_by_qual[qual][name]
                status = 'match' if solver_ctype == bctype else 'mismatch'
                results.append(((path, name), solver_ctype, bname, bctype, status))
                matched_backend.add(bname)
                found = True

        if not found:
            # Also try: the backend might use a different qualifier for this module
            # (e.g., due to import aliases). Try all qualifiers that contain this function name.
            for bqual, bfuncs in backend_by_qual.items():
                if name in bfuncs:
                    bname, bctype = bfuncs[name]
                    status = 'match' if solver_ctype == bctype else 'mismatch'
                    results.append(((path, name), solver_ctype, bname, bctype, status + f" (qual={bqual})"))
                    matched_backend.add(bname)
                    found = True
                    break

        if not found:
            results.append(((path, name), solver_ctype, None, None, 'unmatched'))

    # Also report backend functions that have no solver match
    for bname, bctype in backend_funcs.items():
        if bname not in matched_backend:
            results.append((None, None, bname, bctype, 'backend_only'))

    return results


def main():
    if len(sys.argv) != 3:
        print("Usage: python3 tools/tsolve_report.py <root.py> <dump.ci>")
        sys.exit(1)

    root_path = sys.argv[1]
    ci_path = sys.argv[2]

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
    matches = match_solver_to_backend(solver_returns, backend_funcs)

    # Report
    match_count = 0
    mismatch_count = 0
    unmatched_solver = 0
    backend_only = 0

    for solver_key, solver_ctype, bname, bctype, status in matches:
        if status == 'match':
            match_count += 1
            # Optionally print matches: print(f"MATCH: {solver_key} -> {solver_ctype}")
        elif status == 'mismatch':
            mismatch_count += 1
            path, name = solver_key
            print(f"MISMATCH: {path}:{name} solver={solver_ctype} backend({bname})={bctype}")
        elif status == 'unmatched':
            unmatched_solver += 1
            path, name = solver_key
            print(f"UNMATCHED (solver only): {path}:{name} solver={solver_ctype}")
        elif status == 'backend_only':
            backend_only += 1
            print(f"UNMATCHED (backend only): {bname} backend={bctype}")

    print(f"\nSummary:")
    print(f"  MATCH:        {match_count}")
    print(f"  MISMATCH:     {mismatch_count}")
    print(f"  SOLVER ONLY:  {unmatched_solver}")
    print(f"  BACKEND ONLY: {backend_only}")
    print(f"  TOTAL SOLVER: {len(solver_returns)}")
    print(f"  TOTAL BACKEND: {len(backend_funcs)}")


if __name__ == '__main__':
    main()