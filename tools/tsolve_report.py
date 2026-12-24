#!/usr/bin/env python3
"""Shadow report for the GIR type solver (S2).

Compares the solver's lowered return type with the backend's emitted
definition for every unannotated free function and method in the closure.

Usage:
    python3 tools/tsolve_report.py [-v] <root.py> <dump.ci>
    python3 tools/tsolve_report.py --corpus <dir> [-v]
    python3 tools/tsolve_report.py --explain <root.py> <module.py:Name substring>
    python3 tools/tsolve_report.py --params [-v] <root.py> <dump.ci>      (S4: parameters)
    python3 tools/tsolve_report.py --params --corpus <dir> [-v]
    python3 tools/tsolve_report.py --fields [-v] <root.py> <dump.ci>      (S5: class layouts)
    python3 tools/tsolve_report.py --fields --corpus <dir> [-v]
    python3 tools/tsolve_report.py --locals [-v] <root.py> <dump.ci>      (S6: locals)
    python3 tools/tsolve_report.py --locals --corpus <dir> [-v]

The tool:
1. Builds the solver program for the import closure of root.py (using the
   same ClosureLoader as the compiler)
2. Parses the dump.ci to extract the backend's emitted return types
3. Compares and prints agreement/disagreement rows

`--corpus` runs the same comparison over every program of a directory (the S2
gate's second corpus, `tools/pydiff_corpus`): each program's C translation unit
is generated in process (no gcc), so no dump artifact is needed.
"""
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fire_compiler as N
import ast_rewriter
import gimple_codegen
from mojo.tsolve import solve_closure
from mojo.tsolve.summarize import ModuleFile
from mojo.middle.funcs_shared import ClosureLoader, parse_module_file
from mojo.middle.types import _safe_name


class FakeGen:
    """Minimal gen for _resolve_type calls during lowering."""
    def _resolve_type(self, name: str) -> str:
        return name + ' *'


def module_qualifier(q: str) -> str:
    """The ONE module-string -> C-qualifier sanitization (from exprtypes.py)."""
    if not q:
        return q
    return q.lstrip('.').replace('.', '_').replace('-', '_')


def parse_backend_returns_text(content: str) -> dict:
    """Parse a dump's C text to extract the backend's emitted return types for all functions.

    Returns a dict mapping mangled function name -> return type string."""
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
    # A `...`-parameter declaration is a WEAK collision stub (the `#ifndef _MOJO_STUB_<name>`
    # preamble: `void swap(...);`) — the program does NOT define that name, the stub exists only
    # so a same-named symbol cannot collide. It states no source function's return type, and a
    # solver row matched against it would be a false match (the row belongs to a module this dump
    # never compiled and must stay SOLVER ONLY), so it is not recorded.
    proto_pat = r'^(?:extern\s+)?(\w+(?:\s*\*)?)\s+(\w+)\s*\(([^)]*)\)\s*;'
    for ret_type, name, params in re.findall(proto_pat, content, re.MULTILINE):
        if ret_type.strip() in ('return', 'typedef', 'else', 'goto', 'case'):
            continue
        if params.strip() == '...':
            continue
        funcs.setdefault(name, ret_type.strip())

    return funcs


def parse_backend_returns(ci_path: str) -> dict:
    with open(ci_path) as f:
        return parse_backend_returns_text(f.read())


# (path, name) -> the solver's STy kind of that row ('dyn', 'int', 'str', ...), kept apart from the ctype because
# `dyn` and a real `int` both lower to int64_t and the mismatch classes below depend on which it was.
SOLVER_KINDS: dict = {}


def build_solver_returns(root_path: str) -> dict:
    """Build the solver's return types for the import closure of root_path.
    
    Uses the same ClosureLoader as the compiler to load all imported modules.
    
    Returns a dict mapping (module_path, func_name) -> solver return type (lowered to C).

    Every answer goes through `Solution.ret_ctype`, the one place a solved type is
    lowered (and the one place a `none` answer is declined when its return sites do
    not decide between `void` and the boxed word), so this report cannot disagree
    with what the backend will be told."""
    # Create a gen for the ClosureLoader (needed for module path lookup)
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = root_path
    
    # Parse the root module
    stmts = ast_rewriter.rewrite(N.Parser(N.py_tokenize(open(root_path).read())).parse_module())
    
    # Use the compiler's ClosureLoader to load the full import closure
    loader = ClosureLoader(gen)
    sol = solve_closure(os.path.abspath(root_path), stmts, loader)

    results = {}
    fake = FakeGen()

    for key, fs in sol.prog.fns.items():
        # key is FuncKey: path + '\x1f' + name
        path, name = key.split('\x1f', 1)
        solver_ctype = sol.ret_ctype(fake, path, name)
        if solver_ctype is None:
            continue
        results[(path, name)] = solver_ctype
        SOLVER_KINDS[(path, name)] = sol.prog.vars[fs.ret].kind

    return results


_HASH_SUFFIX = re.compile(r'^(.+)_([0-9a-f]{6})$')


def strip_overload_hash(bname: str) -> str:
    """The backend's symbol without its overload-id suffix (`lookup_1b532c` -> `lookup`).

    A six-hex tail on a name that has more before it is the overload id
    (`overload_suffix_for`); `reset_stats` and `Counter_inc` have none. Stripping
    never produces an empty base, so a symbol that IS six hex digits is left alone."""
    m = _HASH_SUFFIX.match(bname)
    return m.group(1) if m else bname


def symbol_variants(name: str) -> list:
    """The symbol shapes the backend may have given this solver name.

    The backend passes every function and method name through `_safe_name`
    (`mojo/middle/types.py` — the one `_func_csym` and `_struct_method_csym`
    call): a name that is a C keyword or a reserved C function (`double`,
    `rename`, `remove`, ...) is emitted as `mojo_<name>`, and the five whose
    `mojo_<name>` the runtime itself owns (`read`, `write`, `open`, `close`,
    `strlen`) as `mojo_fn_<name>`. A method's symbol is
    `{Class}_{safe(method)}`, a free function's `{safe(name)}`; the module
    qualifier and the overload id are layered on top by the matcher.
    The plain spelling comes first; the rename only when it differs."""
    plain = name.replace('.', '_')
    out = [plain]
    i = name.rfind('.')
    renamed = _safe_name(name) if i < 0 else name[:i] + '_' + _safe_name(name[i + 1:])
    if renamed != plain:
        out.append(renamed)
    return out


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


def _equal(a, b) -> bool:
    return a == b


def match_solver_to_backend(solver_returns: dict, backend_funcs: dict, root_path: str = '', agree=None) -> list:
    """Match solver results to backend emitted functions.

    A solver key is (module path, name); the backend's symbol for it is `name`
    in the root module and `<qualifier>_<name>` elsewhere, each with an optional
    overload-id suffix (an overloaded or generic function has one symbol per
    overload, all sharing a base). A solver row matches the backend base it
    names; when several overloads share the base the row is a `match` if ANY of
    them agrees and a `mismatch` otherwise (reported with every overload's type).

    `agree(solver_value, backend_value)` decides whether one overload agrees (default:
    equality). The parameter report (S4) passes `signature_agrees` and signature strings
    for the values; the matching itself is the same.

    Returns list of (solver_key, solver_ctype, backend_name, backend_ctype, status),
    status in 'match', 'mismatch', 'unmatched', 'backend_only'."""
    if agree is None:
        agree = _equal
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
        # A reserved name (`open`, `double`, ...) is emitted under its `_safe_name`
        # spelling (`Class_mojo_fn_open`, `mojo_double`), so every spelling is a candidate.
        cands = []
        for sym in symbol_variants(name):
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
        if any(agree(solver_ctype, bc) for _bn, bc in hit):
            bn, bc = next((x for x in hit if agree(solver_ctype, x[1])))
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
      vs a double): one of them is wrong, and these are the rows to work. This includes the solver's `void`
      against a value-returning definition: the backend never ADOPTS `void` (`_is_boxable_ctype('void')`
      is False, and `_return_disagreement('void', 'int64_t')` is `conflict`), so such a row is never a
      refinement S3 will land. A solver `none` answer whose return sites do not decide between `void` and
      the boxed word is not claimed at all, so it never reaches this function.
    """
    if solver_kind == 'dyn':
        return 'erased'
    bset = set(backend_ctype.split(','))
    if solver_ctype == 'void':
        return 'entry' if bset == {'int'} else 'conflict'
    if bset == {'int64_t'}:
        return 'refined'
    if solver_kind == 'struct' and bset == {'char *'}:
        # A class instance returned as the generic pointer `char *` (the backend has no layout it can
        # name the class by); the solver's struct is the precise answer.
        return 'refined'
    return 'conflict'


# ── S4: parameters ─────────────────────────────────────────────────────────
# A signature is written `T0;T1;...` (a ';'-joined list of C types). A solver signature has
# '' for a parameter the solver makes no claim about (annotated, `*args`, no evidence, only
# `None`); a backend signature is the emitted parameter-type list.

PARAM_KINDS: dict = {}   # (path, name) -> [STy kind per parameter]


def normalize_ctype(t: str) -> str:
    """`Queue*`, `Queue  *`, `struct Queue *` all spell `Queue *` (overload_suffix_for hashes the
    definer's spelling the same way)."""
    t = re.sub(r'\s*\*', ' *', t.strip())
    t = re.sub(r'\s+', ' ', t)
    if t.startswith('struct '):
        t = t[7:]
    return t.strip()


def split_params(text: str) -> list:
    """The C parameter-type list of a signature's text, names dropped; None when it is `...`."""
    text = text.strip()
    if text == '' or text == 'void':
        return []
    out = []
    for raw in text.split(','):
        raw = raw.strip()
        if raw == '...':
            return None
        m = re.match(r'^(.*\*)\s*(\w+)$', raw)
        if m:
            raw = m.group(1)
        else:
            m = re.match(r'^(\w+)\s+(\w+)$', raw)
            if m and m.group(1) not in ('struct', 'unsigned', 'const'):
                raw = m.group(1)
        out.append(normalize_ctype(raw))
    return out


_SIG_PAT = re.compile(r'^(?:__GIMPLE\s+)?(?:static\s+)?(?:extern\s+)?(\w+(?:\s*\*)?)\s+(\w+)\s*\(([^()]*)\)\s*(?:;|\{|$)',
                      re.MULTILINE)


def parse_backend_signatures_text(content: str) -> dict:
    """Every function the dump defines or declares at column 0 -> its parameter-type signature
    (`T0;T1;...`). A `...` stub is skipped; a definition is the same list as its prototype."""
    funcs = {}
    for ret_type, name, params in _SIG_PAT.findall(content):
        if ret_type.strip() in ('return', 'typedef', 'else', 'goto', 'case'):
            continue
        plist = split_params(params)
        if plist is None:
            continue
        funcs[name] = ';'.join(plist) if plist else '<none>'
    return funcs


def signature_agrees(solver_sig: str, backend_sig: str) -> bool:
    """One overload agrees when the arity is the same and every parameter the solver CLAIMS has the
    backend's type. An unclaimed parameter agrees with anything."""
    a = solver_sig.split(';')
    b = backend_sig.split(';') if backend_sig != '<none>' else []
    if len(a) != len(b):
        return False
    for i in range(len(a)):
        if a[i] != '' and a[i] != b[i]:
            return False
    return True


def build_solver_signatures(root_path: str) -> dict:
    """(module path, name) -> the solver's signature for every decidable function that has at
    least one parameter the solver claims. Every type goes through `Solution.param_ctype`."""
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = root_path
    with open(root_path) as f:
        stmts = ast_rewriter.rewrite(N.Parser(N.py_tokenize(f.read())).parse_module())
    sol = solve_closure(os.path.abspath(root_path), stmts, ClosureLoader(gen))
    fake = FakeGen()
    results = {}
    for key, fs in sol.prog.fns.items():
        path, name = key.split('\x1f', 1)
        cts = []
        kinds = []
        claimed = 0
        for i in range(sol.param_count(path, name)):
            c = sol.param_ctype(fake, path, name, i)
            cts.append(c)
            kinds.append(sol.prog.vars[fs.param_vars[i]].kind)
            if c != '':
                claimed += 1
        if claimed == 0:
            continue
        results[(path, name)] = ';'.join(cts)
        PARAM_KINDS[(path, name)] = kinds
    return results


def classify_param(kind: str, solver_ctype: str, backend_ctype: str) -> str:
    """Why one claimed parameter differs: the S2 rule, per parameter.

    `refined`: the backend boxed it to `int64_t` (or erased a class instance to `char *`) where the
    solver names the type. `erased`: the solver says `dyn` where the backend picked a type for it.
    `conflict`: both concrete and different. `captured`: a closure-captured scalar the backend
    keeps in a heap cell (`int64_t *` for the source `int`): the value type agrees, the slot is a
    pointer to it. A `func` is a source type the lattice cannot name a C type for (`erased`)."""
    if solver_ctype == backend_ctype:
        return 'match'
    if kind == 'dyn' or kind == 'func':
        return 'erased'
    if backend_ctype == solver_ctype + ' *' and solver_ctype in ('int64_t', 'double', '_Bool'):
        return 'captured'
    if backend_ctype == 'int64_t':
        return 'refined'
    if kind == 'struct' and backend_ctype == 'char *':
        return 'refined'
    return 'conflict'


def tally_param_matches(matches: list, verbose: bool) -> dict:
    """Count the parameter rows. A function is one row; its verdict is the worst of its claimed
    parameters (conflict > erased > refined), against the first backend overload of equal arity.
    Returns {'match', 'refined', 'erased', 'conflict', 'arity', 'not_emitted', 'unmatched'}."""
    counts = {'match': 0, 'refined': 0, 'erased': 0, 'conflict': 0, 'arity': 0,
              'not_emitted': 0, 'unmatched': 0}
    order = {'refined': 1, 'erased': 2, 'conflict': 3}
    for solver_key, solver_sig, bname, bsig, status in matches:
        if status == 'match':
            counts['match'] += 1
        elif status == 'not_emitted':
            counts['not_emitted'] += 1
        elif status == 'unmatched':
            counts['unmatched'] += 1
            if verbose:
                print(f"UNMATCHED (solver only): {solver_key[0]}:{solver_key[1]} params={solver_sig}")
        elif status == 'mismatch':
            sa = solver_sig.split(';')
            worst = ''
            detail = []
            for cand in bsig.split(','):
                ba = cand.split(';') if cand != '<none>' else []
                if len(ba) != len(sa):
                    continue
                kinds = PARAM_KINDS.get(solver_key, [])
                w = ''
                det = []
                for i in range(len(sa)):
                    if sa[i] == '' or sa[i] == ba[i]:
                        continue
                    v = classify_param(kinds[i] if i < len(kinds) else '', sa[i], ba[i])
                    det.append(f"#{i} {sa[i]} vs {ba[i]} ({v})")
                    if order.get(v, 0) > order.get(w, 0):
                        w = v
                worst, detail = w, det
                break
            if worst == '':
                counts['arity'] += 1
                if verbose:
                    print(f"ARITY: {solver_key[0]}:{solver_key[1]} solver={solver_sig} backend({bname})={bsig}")
                continue
            counts[worst] = counts.get(worst, 0) + 1
            if worst == 'conflict' or verbose:
                print(f"{worst.upper()}: {solver_key[0]}:{solver_key[1]} {'; '.join(detail)}")
    return counts


def print_param_summary(counts: dict, total_solver: int) -> None:
    print("\nParameter summary (functions with at least one claimed parameter):")
    print(f"  MATCH:       {counts['match']}")
    print(f"  CONFLICT:    {counts['conflict']}   (both concrete and different: the rows to work)")
    print(f"  REFINED:     {counts['refined']}   (solver names the type, backend boxed it: S4 adopts the solver's)")
    print(f"  ERASED:      {counts['erased']}   (solver says dyn, backend picked a type: S4 types the parameter as the boxed word)")
    print(f"  ARITY:       {counts['arity']}   (no emitted overload has the solver's parameter count: lifted/variadic, not compared)")
    print(f"  SOLVER ONLY: {counts['unmatched']}")
    print(f"  NOT EMITTED: {counts['not_emitted']}")
    print(f"  TOTAL SOLVER: {total_solver}")


def params_report(root_path: str, ci_path: str, verbose: bool) -> int:
    print(f"Building solver for {root_path}...")
    solver = build_solver_signatures(root_path)
    with open(ci_path) as f:
        backend = parse_backend_signatures_text(f.read())
    matches = match_solver_to_backend(solver, backend, root_path, agree=signature_agrees)
    counts = tally_param_matches(matches, verbose)
    print_param_summary(counts, len(solver))
    if counts['conflict']:
        print(f"FAIL  tsolve-params: {counts['conflict']} conflicting parameter type(s)")
        return 1
    return 0


def params_corpus_report(corpus_dir: str, verbose: bool) -> int:
    """The same comparison over every program of a directory, C generated in process."""
    paths = []
    for root, _dirs, names in os.walk(corpus_dir):
        for n in sorted(names):
            if n.endswith('.py'):
                paths.append(os.path.join(root, n))
    paths.sort()
    total = {'match': 0, 'refined': 0, 'erased': 0, 'conflict': 0, 'arity': 0,
             'not_emitted': 0, 'unmatched': 0}
    solver_total = 0
    errors = 0
    for path in paths:
        src = open(path).read()
        try:
            if gimple_codegen.module_may_have_supported_generator(src, filename=path):
                c_code, _cpp = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=True, filename=path, link_objects_out=[])
            else:
                c_code = gimple_codegen.compile_to_gimple_cached(src, do_imports=True, filename=path)
            solver = build_solver_signatures(path)
            backend = parse_backend_signatures_text(c_code)
            matches = match_solver_to_backend(solver, backend, path, agree=signature_agrees)
        except Exception as e:
            errors += 1
            print(f"ERROR {os.path.relpath(path, corpus_dir)}: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
            continue
        counts = tally_param_matches(matches, verbose)
        solver_total += len(solver)
        for k in total:
            total[k] += counts[k]
    print(f"\nCorpus: {len(paths)} programs, {errors} compile/solve errors")
    print_param_summary(total, solver_total)
    if total['conflict']:
        print(f"FAIL  tsolve-params-corpus: {total['conflict']} conflicting parameter type(s)")
        return 1
    return 0


# ── S5: class layouts ──────────────────────────────────────────────────────

_STRUCT_PAT = re.compile(r'^typedef struct (\w+) \{\n(.*?)^\} (\w+);', re.MULTILINE | re.DOTALL)
_FIELD_PAT = re.compile(r'^\s*((?:struct\s+)?\w+(?:\s*\*)?)\s+(\w+)\s*;\s*$')


def parse_backend_layouts_text(content: str) -> dict:
    """`typedef struct N {...} N;` -> {N: {field: ctype}}. Only plain `type name;` members are
    read (a bitfield, array or function-pointer member is not a source field)."""
    out = {}
    for name, body, tail in _STRUCT_PAT.findall(content):
        fields = {}
        for line in body.split('\n'):
            m = _FIELD_PAT.match(line)
            if m:
                fields[m.group(2)] = normalize_ctype(m.group(1))
        out[name] = fields
    return out


def build_solver_layouts(root_path: str) -> dict:
    """(class name) -> {field: (ctype, kind)} for every UNIQUE closure class, claimed fields only.
    Every type goes through `Solution.field_ctype`."""
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = root_path
    with open(root_path) as f:
        stmts = ast_rewriter.rewrite(N.Parser(N.py_tokenize(f.read())).parse_module())
    sol = solve_closure(os.path.abspath(root_path), stmts, ClosureLoader(gen))
    fake = FakeGen()
    out = {}
    for cname in sorted(sol.prog.classes):
        rows = {}
        for f in sol.field_names(cname):
            c = sol.field_ctype(fake, cname, f)
            if c != '':
                rows[f] = (c, sol.field_sty(cname, f).kind)
        if rows:
            out[cname] = rows
    return out


def compare_layouts(solver: dict, backend: dict, verbose: bool) -> dict:
    """Per claimed field: match / refined / erased / conflict / missing (the backend has no such
    member: a class it renamed, or a field it never declared)."""
    counts = {'match': 0, 'refined': 0, 'erased': 0, 'conflict': 0, 'missing': 0}
    for cname in sorted(solver):
        for f in sorted(solver[cname]):
            c, kind = solver[cname][f]
            if cname not in backend or f not in backend[cname]:
                counts['missing'] += 1
                if verbose:
                    print(f"MISSING: {cname}.{f} solver={c}")
                continue
            v = classify_param(kind, c, backend[cname][f])
            counts[v] = counts.get(v, 0) + 1
            if v == 'conflict' or (verbose and v != 'match'):
                print(f"{v.upper()}: {cname}.{f} solver={c} backend={backend[cname][f]}")
    return counts


def print_layout_summary(counts: dict, programs: int, errors: int) -> None:
    print(f"\nLayout summary ({programs} program(s), {errors} error(s)), per claimed field:")
    print(f"  MATCH:    {counts['match']}")
    print(f"  CONFLICT: {counts['conflict']}   (both concrete and different: the rows to work)")
    print(f"  REFINED:  {counts['refined']}   (solver names the type, backend boxed it: S5 adopts the solver's)")
    print(f"  ERASED:   {counts['erased']}   (solver says dyn, backend picked a type: S5 types the field as the boxed word)")
    print(f"  MISSING:  {counts['missing']}   (the backend declares no such member)")


def layouts_report(root_path: str, ci_path: str, verbose: bool) -> int:
    with open(ci_path) as f:
        backend = parse_backend_layouts_text(f.read())
    counts = compare_layouts(build_solver_layouts(root_path), backend, verbose)
    print_layout_summary(counts, 1, 0)
    return 1 if counts['conflict'] else 0


def layouts_corpus_report(corpus_dir: str, verbose: bool) -> int:
    paths = []
    for root, _dirs, names in os.walk(corpus_dir):
        for n in sorted(names):
            if n.endswith('.py'):
                paths.append(os.path.join(root, n))
    paths.sort()
    total = {'match': 0, 'refined': 0, 'erased': 0, 'conflict': 0, 'missing': 0}
    errors = 0
    for path in paths:
        src = open(path).read()
        try:
            if gimple_codegen.module_may_have_supported_generator(src, filename=path):
                c_code, _cpp = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=True, filename=path, link_objects_out=[])
            else:
                c_code = gimple_codegen.compile_to_gimple_cached(src, do_imports=True, filename=path)
            counts = compare_layouts(build_solver_layouts(path), parse_backend_layouts_text(c_code), verbose)
        except Exception as e:
            errors += 1
            print(f"ERROR {os.path.relpath(path, corpus_dir)}: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
            continue
        for k in total:
            total[k] += counts[k]
    print_layout_summary(total, len(paths), errors)
    if total['conflict']:
        print(f"FAIL  tsolve-layouts-corpus: {total['conflict']} conflicting field type(s)")
        return 1
    return 0


# ── S6: locals ─────────────────────────────────────────────────────────────
# A local signature is `name=T;name=T;...` over the locals the solver claims; the backend's is the
# declaration block at the top of the emitted definition (`  int64_t a;`).

_DEF_HEAD_PAT = re.compile(r'^(?:__GIMPLE\s+)?(?:static\s+)?(\w+(?:\s*\*)?)\s+(\w+)\s*\([^()]*\)\s*\n\{\n', re.MULTILINE)
_DECL_PAT = re.compile(r'^  (?:const\s+)?(\w+(?:\s*\*)?)\s+(\w+)\s*;$')


def parse_backend_locals_text(content: str) -> dict:
    """Every definition `T name (...)\\n{` -> its leading declaration block as `n=T;n=T`. The block ends at
    the first line that is not a plain `  T name;` declaration (the first `#line` or statement)."""
    out = {}
    for m in _DEF_HEAD_PAT.finditer(content):
        decls = []
        for line in content[m.end():].split('\n'):
            d = _DECL_PAT.match(line)
            if not d:
                break
            decls.append(d.group(2) + '=' + normalize_ctype(d.group(1)))
        out[m.group(2)] = ';'.join(decls)
    return out


def local_signature(sig: str) -> dict:
    out = {}
    if sig:
        for part in sig.split(';'):
            i = part.find('=')
            out[part[:i]] = part[i + 1:]
    return out


def locals_agree(solver_sig: str, backend_sig: str) -> bool:
    """One overload agrees when every claimed local is declared with the solver's type."""
    want = local_signature(solver_sig)
    have = local_signature(backend_sig)
    for n in want:
        if n not in have or have[n] != want[n]:
            return False
    return True


LOCAL_KINDS: dict = {}   # (path, name) -> {local: STy kind}


def build_solver_locals(root_path: str) -> dict:
    """(module path, function name) -> `local=T;...` over every claimed local of every decidable
    function. Every type goes through `Solution.local_ctype`."""
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = root_path
    with open(root_path) as f:
        stmts = ast_rewriter.rewrite(N.Parser(N.py_tokenize(f.read())).parse_module())
    sol = solve_closure(os.path.abspath(root_path), stmts, ClosureLoader(gen))
    fake = FakeGen()
    results = {}
    for key in sol.prog.fns:
        path, name = key.split('\x1f', 1)
        parts = []
        kinds = {}
        for n in sol.local_names(path, name):
            c = sol.local_ctype(fake, path, name, n)
            if c != '':
                parts.append(n + '=' + c)
                kinds[n] = sol.local_sty(path, name, n).kind
        if parts:
            results[(path, name)] = ';'.join(parts)
            LOCAL_KINDS[(path, name)] = kinds
    return results


def tally_local_matches(matches: list, verbose: bool) -> dict:
    """Per claimed local: match / refined / erased / conflict / missing (the backend declares no
    such local: it was folded away, renamed or hoisted). Functions are matched as for parameters."""
    counts = {'match': 0, 'refined': 0, 'erased': 0, 'conflict': 0, 'missing': 0,
              'captured': 0, 'not_emitted': 0, 'unmatched': 0}
    for solver_key, solver_sig, bname, bsig, status in matches:
        want = local_signature(solver_sig) if solver_sig else {}
        if status == 'not_emitted':
            counts['not_emitted'] += 1
            continue
        if status == 'unmatched':
            counts['unmatched'] += 1
            continue
        if status not in ('match', 'mismatch'):
            continue
        have = local_signature(bsig.split(',')[0]) if bsig else {}
        kinds = LOCAL_KINDS.get(solver_key, {})
        for n in want:
            if n not in have:
                counts['missing'] += 1
                if verbose:
                    print(f"MISSING: {solver_key[0]}:{solver_key[1]} {n} solver={want[n]}")
                continue
            v = classify_param(kinds.get(n, ''), want[n], have[n])
            counts[v] += 1
            if v == 'conflict' or (verbose and v != 'match'):
                print(f"{v.upper()}: {solver_key[0]}:{solver_key[1]} {n} solver={want[n]} backend={have[n]}")
    return counts


def print_local_summary(counts: dict, programs: int, errors: int) -> None:
    print(f"\nLocals summary ({programs} program(s), {errors} error(s)), per claimed local:")
    print(f"  MATCH:       {counts['match']}")
    print(f"  CONFLICT:    {counts['conflict']}   (both concrete and different: the rows to work)")
    print(f"  REFINED:     {counts['refined']}   (solver names the type, backend boxed it: S6 declares the local unboxed)")
    print(f"  ERASED:      {counts['erased']}   (solver says dyn, backend picked a type: the local stays the boxed word)")
    print(f"  CAPTURED:    {counts['captured']}   (closure-captured scalar the backend keeps in a heap cell: the value type agrees)")
    print(f"  MISSING:     {counts['missing']}   (the backend declares no such local)")
    print(f"  SOLVER ONLY: {counts['unmatched']}   NOT EMITTED: {counts['not_emitted']}")


def locals_report(root_path: str, ci_path: str, verbose: bool) -> int:
    with open(ci_path) as f:
        backend = parse_backend_locals_text(f.read())
    matches = match_solver_to_backend(build_solver_locals(root_path), backend, root_path, agree=locals_agree)
    counts = tally_local_matches(matches, verbose)
    print_local_summary(counts, 1, 0)
    return 1 if counts['conflict'] else 0


def locals_corpus_report(corpus_dir: str, verbose: bool) -> int:
    paths = []
    for root, _dirs, names in os.walk(corpus_dir):
        for n in sorted(names):
            if n.endswith('.py'):
                paths.append(os.path.join(root, n))
    paths.sort()
    total = {'match': 0, 'refined': 0, 'erased': 0, 'conflict': 0, 'missing': 0,
             'captured': 0, 'not_emitted': 0, 'unmatched': 0}
    errors = 0
    for path in paths:
        with open(path) as f:
            src = f.read()
        try:
            if gimple_codegen.module_may_have_supported_generator(src, filename=path):
                c_code, _cpp = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=True, filename=path, link_objects_out=[])
            else:
                c_code = gimple_codegen.compile_to_gimple_cached(src, do_imports=True, filename=path)
            matches = match_solver_to_backend(build_solver_locals(path), parse_backend_locals_text(c_code),
                                              path, agree=locals_agree)
        except Exception as e:
            errors += 1
            print(f"ERROR {os.path.relpath(path, corpus_dir)}: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
            continue
        counts = tally_local_matches(matches, verbose)
        for k in total:
            total[k] += counts[k]
    print_local_summary(total, len(paths), errors)
    if total['conflict']:
        print(f"FAIL  tsolve-locals-corpus: {total['conflict']} conflicting local type(s)")
        return 1
    return 0


def tally_matches(matches: list, verbose: bool) -> dict:
    """Count one mode's match rows, printing the rows to work (conflicts, solver-only rows).

    The single-dump mode and the corpus mode both call this, so a row is counted the
    same way in both. Returns {'match', 'conflict', 'not_emitted', 'unmatched',
    'backend_only', 'generated', 'mismatch_classes': {verdict: count}}."""
    counts = {'match': 0, 'conflict': 0, 'not_emitted': 0, 'unmatched': 0,
              'backend_only': 0, 'generated': 0}
    classes: dict = {}
    for solver_key, solver_ctype, bname, bctype, status in matches:
        if status == 'match':
            counts['match'] += 1
        elif status == 'mismatch':
            path, name = solver_key
            cls = classify_mismatch(SOLVER_KINDS.get(solver_key, ''), solver_ctype, bctype)
            classes[cls] = classes.get(cls, 0) + 1
            if cls == 'conflict' or verbose:
                counts['conflict'] += cls == 'conflict'
                print(f"{cls.upper()}: {path}:{name} solver={solver_ctype} backend({bname})={bctype}")
        elif status == 'not_emitted':
            counts['not_emitted'] += 1
        elif status == 'unmatched':
            counts['unmatched'] += 1
            path, name = solver_key
            print(f"UNMATCHED (solver only): {path}:{name} solver={solver_ctype}")
        elif status == 'backend_only':
            if is_generated_symbol(bname):
                counts['generated'] += 1
                continue
            counts['backend_only'] += 1
            if verbose:
                print(f"UNMATCHED (backend only): {bname} backend={bctype}")
    counts['mismatch_classes'] = classes
    return counts


def print_summary(counts: dict, total_solver: int, total_backend: int) -> None:
    classes = counts['mismatch_classes']
    print(f"\nSummary:")
    print(f"  MATCH:        {counts['match']}")
    print(f"  CONFLICT:     {counts['conflict']}   (both sides concrete and different: the rows to work)")
    print(f"  REFINED:      {classes.get('refined', 0)}   (solver names the type, backend boxed it to int64_t: S3 adopts the solver's)")
    print(f"  ENTRY:        {classes.get('entry', 0)}   (`main`: C requires `int`)")
    print(f"  ERASED:       {classes.get('erased', 0)}   (solver says dyn, backend picked a pointer type: S3 returns the boxed word)")
    print(f"  SOLVER ONLY:  {counts['unmatched']}   (module compiled, function not found: the rows to look at)")
    print(f"  NOT EMITTED:  {counts['not_emitted']}   (every row of the module is unmatched: this dump did not compile it)")
    print(f"  BACKEND ONLY: {counts['backend_only']}   (annotated, synthesized or from a module the solver was not asked about;"
          f" -v lists them)")
    print(f"  GENERATED:    {counts['generated']}   (global getters, registration stubs, coroutine bodies: never a source function)")
    print(f"  TOTAL SOLVER: {total_solver}")
    print(f"  TOTAL BACKEND: {total_backend}")


def corpus_report(corpus_dir: str, verbose: bool) -> int:
    """The S2 gate's second corpus: the same comparison over every program of a directory
    (`tools/pydiff_corpus`). Each program's C translation unit is generated in process (no
    gcc, no link), its import closure is solved, and the rows are matched and classified
    exactly as the single-dump mode does — one tally, one verdict. A program the compiler
    refuses or crashes on is printed as an error and does not stop the run (its verdict is
    pydiff-ratchet's subject, not this report's); the gate is the same: CONFLICT = 0."""
    paths = []
    for root, _dirs, names in os.walk(corpus_dir):
        for n in sorted(names):
            if n.endswith('.py'):
                paths.append(os.path.join(root, n))
    paths.sort()
    if not paths:
        print(f"No .py programs under {corpus_dir}")
        return 1
    total = {'match': 0, 'conflict': 0, 'not_emitted': 0, 'unmatched': 0,
             'backend_only': 0, 'generated': 0}
    classes: dict = {}
    solver_total = 0
    backend_total = 0
    errors = 0
    for path in paths:
        rel = os.path.relpath(path, corpus_dir)
        src = open(path).read()
        try:
            # The same routing `tools/selfhost_ci.py` uses: the CAS-cached compile unless the
            # module may carry a generator the C++20 path lowers (then the uncached one).
            if gimple_codegen.module_may_have_supported_generator(src, filename=path):
                c_code, _cpp = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=True, filename=path, link_objects_out=[])
            else:
                c_code = gimple_codegen.compile_to_gimple_cached(
                    src, do_imports=True, filename=path)
        except Exception as e:
            errors += 1
            print(f"CODEGEN ERROR {rel}: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
            continue
        try:
            solver_returns = build_solver_returns(path)
            backend_funcs = parse_backend_returns_text(c_code)
            matches = match_solver_to_backend(solver_returns, backend_funcs, path)
        except Exception as e:
            errors += 1
            print(f"SOLVER ERROR {rel}: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
            continue
        counts = tally_matches(matches, verbose)
        solver_total += len(solver_returns)
        backend_total += len(backend_funcs)
        for k in total:
            total[k] += counts[k]
        for k, v in counts['mismatch_classes'].items():
            classes[k] = classes.get(k, 0) + v
        if verbose:
            print(f"  {rel}: match={counts['match']} conflict={counts['conflict']} "
                  f"unmatched={counts['unmatched']}")
    total['mismatch_classes'] = classes
    print(f"\nCorpus: {len(paths)} programs, {errors} compile/solve errors")
    print_summary(total, solver_total, backend_total)
    if total['conflict']:
        print(f"FAIL  tsolve-corpus: {total['conflict']} conflicting return type(s) (both sides concrete, different)")
        return 1
    return 0


def main():
    if '--locals' in sys.argv:
        rest = [a for a in sys.argv[1:] if a not in ('--locals', '-v')]
        if len(rest) == 2 and rest[0] == '--corpus':
            return locals_corpus_report(rest[1], '-v' in sys.argv)
        if len(rest) == 2 and os.path.exists(rest[1]):
            return locals_report(rest[0], rest[1], '-v' in sys.argv)
        if len(rest) == 2:
            print(f"SKIP  tsolve-locals: no self-host dump at {rest[1]}")
            return 0
        print("Usage: python3 tools/tsolve_report.py --locals [-v] <root.py> <dump.ci>")
        print("       python3 tools/tsolve_report.py --locals --corpus <dir> [-v]")
        return 1
    if '--fields' in sys.argv:
        rest = [a for a in sys.argv[1:] if a not in ('--fields', '-v')]
        if len(rest) == 2 and rest[0] == '--corpus':
            return layouts_corpus_report(rest[1], '-v' in sys.argv)
        if len(rest) == 2 and os.path.exists(rest[1]):
            return layouts_report(rest[0], rest[1], '-v' in sys.argv)
        if len(rest) == 2:
            print(f"SKIP  tsolve-fields: no self-host dump at {rest[1]}")
            return 0
        print("Usage: python3 tools/tsolve_report.py --fields [-v] <root.py> <dump.ci>")
        print("       python3 tools/tsolve_report.py --fields --corpus <dir> [-v]")
        return 1
    if '--params' in sys.argv:
        rest = [a for a in sys.argv[1:] if a not in ('--params', '-v')]
        if len(rest) == 2 and rest[0] == '--corpus':
            return params_corpus_report(rest[1], '-v' in sys.argv)
        if len(rest) == 2 and os.path.exists(rest[1]):
            return params_report(rest[0], rest[1], '-v' in sys.argv)
        if len(rest) == 2:
            print(f"SKIP  tsolve-params: no self-host dump at {rest[1]}")
            return 0
        print("Usage: python3 tools/tsolve_report.py --params [-v] <root.py> <dump.ci>")
        print("       python3 tools/tsolve_report.py --params --corpus <dir> [-v]")
        return 1
    if len(sys.argv) == 4 and sys.argv[1] == '--explain':
        sys.exit(explain(sys.argv[2], sys.argv[3]))
    if '--corpus' in sys.argv:
        i = sys.argv.index('--corpus')
        if i + 1 >= len(sys.argv):
            print("Usage: python3 tools/tsolve_report.py --corpus <dir> [-v]")
            return 1
        return corpus_report(sys.argv[i + 1], '-v' in sys.argv)
    args = [a for a in sys.argv[1:] if a != '-v']
    verbose = '-v' in sys.argv[1:]
    if len(args) != 2:
        print("Usage: python3 tools/tsolve_report.py [-v] <root.py> <dump.ci>")
        print("       python3 tools/tsolve_report.py --corpus <dir> [-v]")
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

    counts = tally_matches(matches, verbose)
    print_summary(counts, len(solver_returns), len(backend_funcs))
    if counts['conflict']:
        print(f"FAIL  tsolve-report: {counts['conflict']} conflicting return type(s) (both sides concrete, different)")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())