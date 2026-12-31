#!/usr/bin/env python3
"""elaborate.py — the CAS-backed semantic driver (ELABORATION.md).

Elaboration turns parametric Mojo into concrete Mojo by resolving and running the
compile-time parts. This is the demand-driven service the codegen calls into; it
*decides* what to instantiate and *records* the result, while the engines
(`monomorphize`, `comptime`) execute and the CAS caches.

Slice 1 — generic call elaboration: `Generic[TypeArgs](args)` from an imported
generic → instantiate the template for those type args (CAS-cached), and report
the concrete symbol + object + signature so the codegen can lower the call and
record the object on the link line.
"""
import os
import textwrap
import re
import subprocess

import monomorphize as mm
from fire_compiler import (py_tokenize, Parser, parsed_source, FunctionDef, StructDef,
                          TraitDef, split_top_level_commas, VarDecl,
                          AssignStmt, IdentExpr, TupleExpr, StringLiteral,
                          BoolLiteral, IntLiteral, FloatLiteral,
                          ComptimeVarStmt, CallExpr, BinaryOp, UnaryOp,
                          SubscriptExpr,
                          align_value_error, _expr_constraint_text, MemberExpr,
                          ExprStmt, PassStmt, EllipsisLiteral, _ann_absent)
from mojo.middle import comptime as _comptime
from mojo.middle.comptime import (eval_const, eval_const_bool_state, CONST_TRUE,
                                  CONST_FALSE, conforms_to, eval_const_int)
from mojo.middle.comptime_fn import resolve_struct_aliases, resolve_fn_comptime_refs
from gimple_codegen import _mojo_type
from mojo.middle.exprtypes import _is_concrete_type_arg
from mojo.middle.types import _body_builds_struct_tuple
from mojo.middle.out_result import lower_pointer_out_results
from mojo.middle.writable_defaults import instance_default_methods


class ConformanceError(Exception):
    """A concrete type does not satisfy a generic's trait bound (slice 6).

    Raised when elaborating `f[T]`/`Struct[T]` whose type parameter carries a
    trait bound that the concrete type does not meet (it is missing a required
    method, or its signature differs). The message is the compile error a user
    sees."""


class WhereConformanceError(ConformanceError):
    """A `where` clause of a generic is provably false for the concrete type
    arguments (`where (N > 0, "N must be positive")`). A subclass of
    ConformanceError, so it is an ordinary conformance diagnostic to every
    caller, and it is the one the struct instantiation path re-raises: its
    trait-bound swallow exists for false positives of the bound check, and
    a where clause that folds to false is not one of those."""


# The generic head is `monomorphize.head_match`, which finds it with BRACKETS
# BALANCED rather than with a `[^\]]*` class -- a parameter whose type is itself
# a type application (`keys: List[T]`, `width: SIMD[dtype, width]`) puts a `]`
# inside the parameter list, and every reader below wants the whole list. This
# file used to carry its own two copies of that regex; one reader of one rule is
# the point: `head_match` counts brackets to its match, so a parameter whose
# type is a type application is one parameter and not two
# (`the variadic bracket arity and the `len(<display>)` fold (landed in e72a5f93)` §0a carries
# the before/after and `std/collections/type_dict.mojo` as the case).


#: One derived answer per distinct module source, bounded and FIFO. The answer is
#: a pure function of the text and of nothing else, which is what makes this
#: sound rather than a cache with an invalidation argument attached — the same
#: argument `formal/monomorph.py::_derived_from_source` makes for the same
#: reason. Keyed by the TEXT rather than by `id()`, because a key that is an
#: address can be handed to a different object once the first is freed
#: (`the `_walk_ast` re-scan bug (fixed; the memo and self-assign scan fixes are in the same commit).`'s hazard
#: 2), and hashing the text costs far less than the scan it stands in for.
#:
#: 8 entries, far above one elaboration's working set: the three readers below
#: ask about the SAME module within one call, and the module being re-asked
#: about is the one a re-instantiation touches. An eviction is a
#: re-derivation, never a wrong answer.
#:
#: THE ORDER IS A LIST BESIDE THE DICT rather than `next(iter(the_dict))`, which
#: is the spelling `formal/monomorph.py::_derived_from_source` uses and which
#: this file may not: `elaborate.py` is inside the self-host closure
#: (`cas.selfhost_inputs()` lists it, `formal/*` does not), and `next()` over a
#: container is one of the constructs the self-hosted codegen does not lower —
#: the same reason `_bind_comprehension_target` avoids it. `queue.pop()` in
#: `cas.py` is the shape that is proven to lower.
_BRACKET_DEPTH_CACHE = {}
_BRACKET_DEPTH_ORDER = []
_BRACKET_DEPTH_CACHE_MAX = 128


def _bracket_depth_by_line(module_src: str) -> tuple[int, ...]:
    """depths[j] = bracket nesting depth (from `([{`) in effect at the START
    of 0-indexed line `j` of `module_src.splitlines()`. Comment- and
    string-literal-aware (including triple-quoted docstrings and single
    backtick-delimited MLIR literals, e.g. `` `#interp.pointer<0> : ` `` —
    without backtick-awareness a literal `#` inside one of these is
    mistaken for a comment-start, silently swallowing the rest of the line
    including its closing bracket and permanently desyncing depth for the
    rest of the file) so a `[`/`]`/`(`/`)`/`{`/`}` inside a literal or
    comment is never mistaken for a structural bracket.

    Exists because a generic's header (`def name[T, /](args) -> Ret[...]:`)
    may itself span multiple physical lines, with a continuation line — e.g.
    the `]`/`)` that closes the parameter list — starting at column 0. A
    plain "dedent to <= base indentation ends the block" check misreads that
    continuation line as the end of the function/struct, silently truncating
    the extracted template before its real body.

    **A tuple, and memoised, and both are the same decision.** Three readers ask
    this question about the same module inside one elaboration
    (`extract_fn_source`, `extract_overloads`, `extract_struct_source`), each
    re-running the whole scan, and it was 5.4 s of tottime / 8.4 s cumulative of
    a 21.6 s instrumented `std/simd.mojo` build — 39% of what was left after
    `formal/monomorph.py`'s call-site fix, which is the measurement
    `bugs/PERF_formal_import_asks_are_products_of_the_closure.md` §4d records.

    It is a TUPLE rather than a list because the memo hands every reader the SAME
    object, and a reader that mutated it would corrupt every later one — the
    hazard the same doc's §"the memo's hazards" states for a shared list. A tuple
    removes it structurally rather than by a check that a future caller could
    forget: `_find_block_end` only READS it, so nothing has to be migrated.
    """
    cached = _BRACKET_DEPTH_CACHE.get(module_src)
    if cached is not None:
        return cached
    depth = 0
    depths = [0]
    in_str = None  # None, or '"', "'", '"""', "'''"
    i, n = 0, len(module_src)
    while i < n:
        c = module_src[i]
        if in_str:
            if in_str in ('"""', "'''"):
                if module_src.startswith(in_str, i):
                    i += 3
                    in_str = None
                    continue
            else:
                if c == '\\':
                    i += 2
                    continue
                if c == in_str:
                    in_str = None
            if c == '\n':
                # A line that starts inside a triple-quoted string is not at
                # top level whatever its indentation: count the string as one
                # more level, so no reader ends a block or finds a header there.
                depths.append(depth + (1 if in_str in ('"""', "'''") else 0))
            i += 1
            continue
        if c == '#':
            j = module_src.find('\n', i)
            i = n if j == -1 else j
            continue
        if module_src.startswith('"""', i) or module_src.startswith("'''", i):
            in_str = module_src[i:i + 3]
            i += 3
            continue
        if c in ('"', "'", '`'):
            in_str = c
            i += 1
            continue
        if c in '([{':
            depth += 1
        elif c in ')]}':
            depth = max(0, depth - 1)
        if c == '\n':
            depths.append(depth)
        i += 1
    out = tuple(depths)
    if len(_BRACKET_DEPTH_ORDER) >= _BRACKET_DEPTH_CACHE_MAX:
        _BRACKET_DEPTH_CACHE.pop(_BRACKET_DEPTH_ORDER.pop(0))
    _BRACKET_DEPTH_CACHE[module_src] = out
    _BRACKET_DEPTH_ORDER.append(module_src)
    return out


#: The `def`/`fn` header lines of the modules a definition is extracted from: a
#: function of the module text alone, keyed and bounded the way
#: `_BRACKET_DEPTH_CACHE` above is and for the reasons given there. It is asked
#: once per NAME about one unchanged module (a template per call site), and each
#: ask was a regex scan of the whole module.
_FN_HEADER_CACHE = {}
_FN_HEADER_ORDER = []


def _fn_header_lines(module_src: str) -> dict[str, list[int]]:
    """`{name: [line index, ...]}` for every line of `module_src` that opens a
    `def name(` / `fn name[`, at any indentation."""
    cached = _FN_HEADER_CACHE.get(module_src)
    if cached is not None:
        return cached
    pat = re.compile(r'^\s*(?:fn|def)\s+(\w+)\s*[\[\(]')
    out: dict[str, list[int]] = {}
    lines = module_src.splitlines(keepends=True)
    for i in range(len(lines)):
        m = pat.match(lines[i])
        if m:
            name: str = m.group(1)
            if name not in out:
                out[name] = []
            out[name].append(i)
    if len(_FN_HEADER_ORDER) >= _BRACKET_DEPTH_CACHE_MAX:
        _FN_HEADER_CACHE.pop(_FN_HEADER_ORDER.pop(0))
    _FN_HEADER_CACHE[module_src] = out
    _FN_HEADER_ORDER.append(module_src)
    return out


def _find_block_end(lines: list[str], depths: tuple[int, ...],
                    start: int, base: int) -> int:
    """First line index after `start` that both dedents to <= `base`
    indentation AND sits at bracket depth 0 — i.e. an ordinary top-level
    statement boundary, not a continuation of a still-open `([{` header."""
    for j in range(start + 1, len(lines)):
        l = lines[j]
        d = depths[j] if j < len(depths) else 0
        if l.strip() and d == 0 and (len(l) - len(l.lstrip())) <= base:
            return j
    return len(lines)


def _binds_from_args(template_src: str, arg_ctypes) -> bool:
    """True when every type parameter of the template is bound by unifying a
    parameter ANNOTATION with an argument's C type — i.e. WITHOUT leaning on
    `_fill_erased_params` or a declared default, which bind anything. That
    distinction is what tells `Scalar[dtype]` (bound by an int argument) from
    `Pointer[T, ...]` (T is erased-only, so it "binds" to whatever)."""
    params = type_param_names(template_src)
    if not params:
        return False
    fn = None
    for s in parsed_source(template_src):
        if isinstance(s, FunctionDef):
            fn = s
            break
    if fn is None:
        return False
    bound = set()
    for i, (_pname, ann) in enumerate(fn.params):
        if i >= len(arg_ctypes):
            break
        bound.update(_unify_param_ann(ann, params, arg_ctypes[i]).keys())
    return all(p in bound for p in params)


def extract_fn_sources(module_src: str, fn_name: str) -> list:
    """Every same-named `fn`/`def` block in `module_src`, in source order, by
    indentation — the candidates `extract_fn_source` selects ONE of.

    Factored out of `extract_fn_source` so a caller that must account for
    EVERY overload (not just the first by arity) enumerates them through the
    same block reader instead of a second one. A name may be declared as a
    free function and as a method, so a returned block can be indented."""
    headers: dict[str, list[int]] = _fn_header_lines(module_src)
    if fn_name not in headers:
        return []
    at: list[int] = headers[fn_name]
    lines = module_src.splitlines(keepends=True)
    depths = _bracket_depth_by_line(module_src)
    out = []
    past = 0
    for k in range(len(at)):
        i: int = at[k]
        if i < past:            # inside the block just taken
            continue
        if i < len(depths) and depths[i]:
            continue            # a `def` written in a docstring
        base = len(lines[i]) - len(lines[i].lstrip())
        end = _find_block_end(lines, depths, i, base)
        out.append(''.join(lines[i:end]))
        past = end
    return out


def extract_fn_source(module_src: str, fn_name: str, arg_count: int | None = None,
                      arg_ctypes: list | None = None):
    """Pull the source text of a single `fn fn_name[...](...): body` from a
    module, by indentation (the generic template we'll instantiate). None if
    not found.

    A generic name can have multiple same-named definitions distinguished
    only by arity (e.g. `itertools.product` has separate `[IterableTypeA,
    IterableTypeB](a, b)` / `(a, b, c)` / `(a, b, c, d)` overloads — there is
    no separate "generic overload" mechanism the way non-generic overloads
    get one via `extract_overloads`). When `arg_count` is given and more than
    one candidate matches by name, pick the one whose non-self, non-variadic
    parameter count equals it; otherwise fall back to the first match."""
    candidates = extract_fn_sources(module_src, fn_name)
    if not candidates:
        return None
    if arg_count is None or len(candidates) == 1:
        return candidates[0]
    first_arity_match = None
    for src in candidates:
        # A candidate may be a METHOD (the pattern allows leading whitespace),
        # whose text starts indented; parsing that as a module is an
        # `Unexpected INDENT` (a name defined both as a method and as a free
        # function, e.g. `is_amd_gpu` in std/sys/info.mojo). Dedent to parse;
        # the caller still gets the original text back.
        for s in Parser(py_tokenize(textwrap.dedent(src))).parse_module():
            if isinstance(s, FunctionDef) and s.name == fn_name:
                n = len([1 for pn, _ in s.params if pn != 'self' and not pn.startswith('*')])
                if n == arg_count:
                    if arg_ctypes is None:
                        return src
                    # Several generic overloads of the SAME arity differ only
                    # in their parameter types (`readfirstlane[T](value:
                    # Pointer[T, ...])` vs `readfirstlane[dtype](value:
                    # Scalar[dtype])`): the first by arity is not the one the
                    # call means. Take the first whose type parameters the
                    # call's argument types actually bind.
                    if first_arity_match is None:
                        first_arity_match = src
                    if _binds_from_args(src, arg_ctypes):
                        return src
                break
    if first_arity_match is not None:
        return first_arity_match
    return candidates[0]


def _arity_overload_clash(module_src: str, fn_name: str, tmpl: str) -> bool:
    """Whether a DIFFERENT same-named generic in the same module can mangle to
    the SAME symbol as `tmpl`'s instantiations.

    `mangle` is a function of (name, {type-param: value}) only — the VALUE
    ARITY of the call is not in the name. Two same-named overloads with the
    SAME type-parameter names and DIFFERENT value-parameter arities therefore
    produce the identical symbol for every shared type-arg set: `std/builtin/
    sort`'s `sort(span)` and `sort(span, cmp_fn)` are both `sort[T, origin,
    stable]`, so for `T=Int, origin=MutOrigin, stable=False` they are ONE
    symbol — the moment the 1-arg instance's own body call elaborated (its
    `sort[stable=False](span, _cmp_fn)` selects the 2-arg overload), the
    translation unit declared the 2-arg instance's extern beside its own
    1-arg definition and gcc failed with "too many arguments to function"
    (measured 2026-11-20 on the sort single-unit chain). When such a sibling
    exists, the caller folds `ArgC` into the type args so each arity mangles
    to its own symbol — the same fold the variadic pack case already makes,
    keyed on arity (never on the name: the plan is to disambiguate overloads
    by arity, not to special-case `sort`)."""
    try:
        candidates = extract_fn_sources(module_src, fn_name)
    except Exception:
        return False
    if len(candidates) < 2:
        return False

    def _shape(c):
        try:
            for s in Parser(py_tokenize(textwrap.dedent(c))).parse_module():
                if isinstance(s, FunctionDef) and s.name == fn_name:
                    n = len([1 for pn, _ in s.params
                             if pn != 'self' and not pn.startswith('*')])
                    return n, set(type_param_names(c))
        except Exception:
            return None
    own = _shape(tmpl)
    if own is None:
        return False
    own_arity, own_pnames = own
    for c in candidates:
        if c.strip() == tmpl.strip():
            continue
        other = _shape(c)
        if other is None:
            continue
        other_arity, other_pnames = other
        if other_arity != own_arity and other_pnames == own_pnames:
            return True
    return False


def extract_overloads(module_src: str, fn_name: str):
    """All non-generic overloads of fn_name: list of (src, [param_mojo_types],
    ret_mojo_type), one per definition, by indentation."""
    lines = module_src.splitlines(keepends=True)
    pat = re.compile(rf'^(\s*)(?:fn|def)\s+{re.escape(fn_name)}\s*\(')
    depths = _bracket_depth_by_line(module_src)
    out = []
    i = 0
    while i < len(lines):
        if pat.match(lines[i]):
            base = len(lines[i]) - len(lines[i].lstrip())
            j = _find_block_end(lines, depths, i, base)
            src = ''.join(lines[i:j])
            fn = None
            for s in Parser(py_tokenize(src)).parse_module():
                if isinstance(s, FunctionDef):
                    fn = s
                    break
            if fn is not None:
                ptypes = [t for n, t in fn.params if n != 'self']
                out.append((src, ptypes, fn.return_type))
            i = j
        else:
            i += 1
    return out


def _is_param_marker(p: str) -> bool:
    """True for a `[...]` head entry that is a POSITIONAL-ONLY / KEYWORD-ONLY
    separator rather than a parameter name.

    Both spellings occur: the legacy `/` and `*`, and Mojo's current `//` and
    `**`. The list must be matched by CHARACTER, not by equality with `'/'`,
    because the current stdlib writes `//` — and an unrecognised `//` became a
    "type parameter" named `//` that `infer_type_args` was then required to
    bind from a call's arguments. Nothing can ever bind it, so EVERY template
    written with the current marker was declined outright: 903 of the 1254
    elaborator declines measured over the stdlib sweep, which is why
    `ceildiv`/`exp`/`sqrt`/`isnan`/`black_box` and the rest of the numeric
    library reached the generated C as bare externs (see
    bugs/imported-generic-elaboration-defect).
    """
    return bool(p) and all(ch in '/*' for ch in p)


def type_param_names(template_src: str) -> list:
    """The generic's type-parameter names — for `fn` or `struct`, e.g.
    `struct Box[T, U]` -> ['T', 'U']. Skips the positional-only / keyword-only
    separators (`/`, `//`, `*`, `**`), which are not parameter names — see
    `_is_param_marker` for why the marker test is by character."""
    m = mm.head_match(template_src)
    if not m:
        return []
    # `split_top_level_commas`, not `split(',')`: the parameter list may contain
    # a bracketed type argument of its own (`keys: SIMD[Tuple[Int, Int], 4]`),
    # and a plain split cuts that parameter in half and reports a type
    # parameter named `Int]` -- one reader of the parameter list, asked once.
    return [p.strip().split(':')[0].strip()
            for p in split_top_level_commas(m.params)
            if p.strip() and not _is_param_marker(p.strip())]


def _partition_top_level_eq(param: str):
    """`(head, '=', default)` split at the first `=` OUTSIDE any bracket, or
    `(param, '', '')` when there is none. A bracket parameter's annotation can
    itself carry a keyword: `origin: Origin[mut=mut] = MutOrigin` (std's
    `Span`) splits at the `=` inside `Origin[...]` under a plain `partition`,
    and the default then reads `mut]`. Every reader of a bracket-parameter head
    splits through here so they cannot disagree about where the default starts."""
    depth = 0
    for i, ch in enumerate(param):
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        elif ch == '=' and depth == 0:
            return param[:i], '=', param[i + 1:]
    return param, '', ''


def type_param_defaults(template_src: str):
    """Map each bracket-parameter name that has a DEFAULT to that default's
    source text: `def size_of[type: AnyType, target: CompilationTarget =
    CompilationTarget.current()]()` -> {'target': 'CompilationTarget.current()'}.

    Mojo's bracket head is a Python-like parameter list, so a parameter there
    can be optional exactly as a value parameter can. That is not a rare
    flourish: `target: CompilationTarget = CompilationTarget.current()` is the
    second parameter of every target query in `std/sys/info.mojo`
    (`size_of`, `align_of`, `bit_width_of`, `simd_width_of`, `is_32bit`,
    `is_64bit`, …), and a defaulted value parameter (`copy: Bool = False`,
    `N: Int = 8192`) is the same shape. `elaborate_generic_call` used to
    require one explicit type arg per bracket parameter, so a call written
    exactly as the stdlib writes it — `size_of[UInt8]()` — was declined before
    anything was compiled, and its call site reached the generated C as a bare
    `extern int64_t size_of (...)`. See
    `bugs/imported-generic-elaboration-defect`.

    Only the text is returned; whether it is USABLE as a concrete argument is
    `_default_type_arg`'s question, and it is deliberately narrow."""
    m = mm.head_match(template_src)
    if not m:
        return {}
    out = {}
    for p in split_top_level_commas(m.params):
        p = p.strip()
        head, eq, dflt = _partition_top_level_eq(p)
        if not p or _is_param_marker(p) or not eq:
            continue
        out[head.split(':')[0].strip()] = dflt.strip()
    return out


#: Bracket-parameter annotations that name a compile-time VALUE rather than a
#: type.  The classification a bare literal bracket argument turns on: `[T]`
#: and `[T: AnyType]` are types, `[origin: Int]` and `[n: Bool]` are values.
#:
#: Deliberately an ALLOW-LIST of the scalar value types this path spells, not
#: "annotated and not `AnyType`": a trait-bounded type parameter (`[T: Movable]`,
#: `[T: Copyable]`) is annotated too, and reading one of those as a value would
#: let a bare literal bind a TYPE parameter and substitute `0` for `T` in the
#: body — the fabricated-answer outcome every refusal in this area exists to
#: prevent.  A value-typed parameter whose annotation is not in this set (an
#: `AddressSpace`, an `Origin[…]`) is left classified as a type, which refuses a
#: bare literal for it rather than guessing a substitution.
_VALUE_BRACKET_ANNOTATIONS = frozenset((
    "Int", "UInt", "Int8", "Int16", "Int32", "Int64",
    "UInt8", "UInt16", "UInt32", "UInt64",
    "Bool", "String", "StringLiteral", "IntLiteral", "FloatLiteral",
    "Float16", "Float32", "Float64",
))


def type_param_kinds(template_src: str):
    """`['type' | 'value', …]` per bracket parameter, in declaration order.

    The one question a bare literal bracket argument turns on, and the reason
    `type_param_names` (which strips the annotation and answers only names) is
    not enough for it: `Tagged[T, origin: Int]` is `['type', 'value']`, so a
    literal supplied for `origin` is a comptime VALUE argument, while
    `Pair[T]` is `['type']` and a literal supplied for `T` is a value in a
    type's position — `bugs/FORMAL_an_explicit_parameter_list_naming_a_comptime_
    value.md` is the wall this exists to tell apart.

    A parameter with NO annotation (`[T]`) is a type, and one annotated with a
    scalar value type (`origin: Int`, `n: Bool`) is a value.  See
    `_VALUE_BRACKET_ANNOTATIONS` for why the value half is an allow-list rather
    than the complement of `AnyType`.

    Same reader (`mm.head_match`, `split_top_level_commas`, `_is_param_marker`)
    as `type_param_names`/`type_param_defaults`, so the three cannot disagree
    about which entries are parameters or how many there are.
    """
    m = mm.head_match(template_src)
    if not m:
        return []
    out = []
    for p in split_top_level_commas(m.params):
        p = p.strip()
        if not p or _is_param_marker(p):
            continue
        head = _partition_top_level_eq(p)[0].strip()
        _name, sep, annot = head.partition(':')
        # The annotation's own head: `List[T]` -> `List`, `Origin[mut=x]` ->
        # `Origin`, `Movable where …` -> `Movable`.
        base = annot.strip().split('[', 1)[0].split('where', 1)[0].strip()
        out.append("value" if sep and base in _VALUE_BRACKET_ANNOTATIONS
                   else "type")
    return out


_DEFAULT_INT = re.compile(r'^-?\d+$')
_DEFAULT_TYPE_ROOT = re.compile(r'^([A-Z]\w*)\s*(?:\.|$)')
#: A LEADING-DOT enum member (`address_space: AddressSpace = .GENERIC`), the
#: spelling std's `Span` head uses. The member is capital-initial for the same
#: reason a type is: Mojo's own convention, and the one this codebase's
#: resolution already relies on. A lowercase member (`.lower`) is not provable
#: — it is as likely a method reference — so it binds nothing.
_DEFAULT_DOT_MEMBER = re.compile(r'^\.([A-Z]\w*)$')


def _default_type_arg(default: str):
    """The concrete argument to substitute for a bracket parameter the caller
    did not supply, or None when its default does not name one we can prove.

    Two shapes were provable first, and both are exact rather than inferred:

    * a literal — `copy: Bool = False`, `N: Int = 8192`, `offset: Int = 0`.
      The default IS the value; substituting it is the call the caller wrote.
    * a TYPE-named expression — `target: CompilationTarget =
      CompilationTarget.current()`. `CompilationTarget.current()` is a value
      OF that type (a singleton of it), so `CompilationTarget` is the type it
      denotes, and the stdlib's own `CompilationTarget` type name is the right
      concrete argument. The leading-uppercase requirement is the load-bearing
      part: Mojo spells types with a capital, and this codebase's whole
      type-resolution machinery already depends on that convention.

    A third shape is the ENUM-VALUE default, and it is the same leading-capital
    rule applied one level down:

    * a leading-dot enum member — `address_space: AddressSpace = .GENERIC` on
      std's `Span` head. The dot is a member access on the enum the annotation
      names, so the member's own name is what the stdlib spells when it writes
      `AddressSpace.GENERIC` explicitly (`span.mojo`'s trait bounds), and it is
      the concrete argument the instantiation carries. Only a capital-initial
      member is provable; `.lower` is as likely a method reference, so it binds
      nothing (`_DEFAULT_DOT_MEMBER`).

    Anything else binds NOTHING and the caller declines exactly as before —
    `element_type=_` (a wildcard), `origin_of()._mlir_origin` (a lowercase
    call), `words_en()` (a lowercase call). That discipline is the whole reason
    this is safe: a partially-understood default would substitute a name that
    means nothing and produce an instantiation that compiles and lies."""
    d = (default or '').strip()
    if not d:
        return None
    if _DEFAULT_INT.match(d) or d in ('True', 'False'):
        return d
    m = _DEFAULT_DOT_MEMBER.match(d)
    if m:
        return m.group(1)
    m = _DEFAULT_TYPE_ROOT.match(d)
    return m.group(1) if m else None


def _first_unbound_type_param(params, supplied, defaults):
    """The first bracket parameter `supplied` leaves unbound with no provable
    default, or None when every omitted parameter can be filled.

    One implementation, two readers: `bind_type_args` uses it to decide the
    instantiation is impossible, and `unbound_type_parameter` exposes the SAME
    answer so a call site can name the parameter in its diagnostic. Splitting
    this rule in two is how a refusal and its message drift apart."""
    for i, p in enumerate(params):
        if p.startswith('*'):
            # A variadic parameter binds whatever is left, and an EMPTY pack is
            # a valid binding (`_get_kgen_string[name]()` has no `*extra`
            # argument and means the empty pack), so it is never unbound.
            return None
        if i >= len(supplied) and _default_type_arg(defaults.get(p, '')) is None:
            return p
    return None


def unbound_type_parameter(template_src: str, type_args) -> str:
    """The first bracket parameter a call's EXPLICIT `type_args` leaves
    unbound and cannot fill from a default, or None when the bracket is
    complete enough to instantiate.

    This is `bind_type_args`'s "missing and no provable default" answer, named
    so a caller can report which parameter it is (`failed to infer parameter
    'y' of 'param_fn'`) instead of silently declining the instantiation. See
    `_first_unbound_type_param` for the shared rule."""
    params = type_param_names(template_src)
    if not params:
        return None
    supplied = list(type_args or ())
    if not any(p.startswith('*') for p in params) and len(supplied) > len(params):
        supplied = supplied[:len(params)]
    defaults = type_param_defaults(template_src) if len(supplied) < len(params) else {}
    return _first_unbound_type_param(params, supplied, defaults)


def _argument_list_text(template_src: str) -> str:
    """The text between the parentheses of the template's `def` argument list,
    skipping the bracket parameter list (which may itself nest brackets)."""
    i = template_src.find('def ')
    if i < 0:
        return ''
    j = i
    while j < len(template_src) and template_src[j] not in '[(':
        j += 1
    if j < len(template_src) and template_src[j] == '[':
        depth = 0
        while j < len(template_src):
            ch = template_src[j]
            j += 1
            if ch == '[':
                depth += 1
            elif ch == ']':
                depth -= 1
                if depth == 0:
                    break
        while j < len(template_src) and template_src[j] != '(':
            j += 1
    if j >= len(template_src) or template_src[j] != '(':
        return ''
    start, depth = j, 0
    while j < len(template_src):
        ch = template_src[j]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return template_src[start + 1:j]
        j += 1
    return template_src[start + 1:]


def unbound_param_is_inferable(template_src: str, name: str) -> bool:
    """True when the bracket parameter `name` appears in the template's ARGUMENT
    list (`def f[T](x: SIMD[T, 4])`). Such a parameter is filled from the call's
    argument types, so an explicit bracket that leaves it out is not a program
    error: the inference path binds it. A parameter with a DEFAULT expression
    (even one `type_param_defaults` cannot evaluate to a literal, such as a
    named constant) is fillable too. Only a parameter that neither an argument
    nor a default can supply (`def param_fn[x: Int, y: Int](x: Int)` leaves `y`
    nowhere to come from) is refused by the caller."""
    if name in type_param_defaults(template_src):
        return True
    name = name.lstrip('*')  # a variadic `*types` is named by its bare name in the arguments
    return re.search(r'\b%s\b' % re.escape(name),
                     _argument_list_text(template_src)) is not None


#: The origin aliases whose `mut` is fixed, and that value. `Origin[mut=mut]`
#: is the only annotation a deduced `mut` is read from in the stdlib; a
#: `MutOrigin`/`ImmOrigin` argument pins it, anything else leaves it unknown.
#: `MutAnyOrigin` is this compiler's erased-origin spelling (the in-TU
#: route's `_ERASED_ORIGIN`, and the origin every materialized
#: `_LinkedListIter` instance carries), so it pins `True` here too --
#: without it a mention spelling the erased origin deduced nothing and
#: the whole bracket declined.
_ORIGIN_ALIAS_MUT = {'MutOrigin': 'True', 'ImmOrigin': 'False',
                     'MutAnyOrigin': 'True',
                     # The remaining builtin aliases whose `mut` their
                     # declaration pins (`std/origin/__init__.mojo`,
                     # measured): the `Any`/`Unsafe`/`Untracked` pairs
                     # through `AnyOrigin[mut=...]`-family templates and
                     # `ImmStaticOrigin` through its MLIR attribute
                     # (`!lit.origin<false>`, step-22 row 40). Without a
                     # row here a bracket over one of these aliases
                     # deduced no prefix at all (`Span[StaticString,
                     # ImmStaticOrigin]` on the formal path, row 40).
                     'ImmutAnyOrigin': 'False',
                     'ImmUnsafeAnyOrigin': 'False',
                     'MutUnsafeAnyOrigin': 'True',
                     'ImmUntrackedOrigin': 'False',
                     'MutUntrackedOrigin': 'True',
                     'ImmStaticOrigin': 'False'}
#: An origin EXPRESSION in an origin-annotated slot (`origin_of(self)` in
#: `_LinkedListIter[..., origin_of(self), forward=False]`, `value.origin`
#: in `_SpanIter[T, value.origin, forward=False]`): no alias names its
#: `mut`, so deduction refused the whole bracket. This compiler erases
#: every origin to `MutAnyOrigin` (see `_ORIGIN_ALIAS_MUT` above), so such
#: an argument is normalized to that spelling with `mut` deduced `True`
#: -- the same full-prefix binding the in-TU alias route builds
#: (`elab_intu._struct_bind_args`), which is what lets the mention route
#: and the alias route name ONE instantiation. Only shapes that today
#: refuse outright are rescued; a named alias (`MutOrigin`) binds as
#: written, untouched.
_ORIGIN_EXPR_RE = re.compile(r'^(origin_of\s*\(.*\)|[A-Za-z_][\w.]*\.origin)$',
                             re.S)
_ORIGIN_MUT_ANNOT = re.compile(r'^\s*Origin\s*\[\s*mut\s*=\s*(\w+)\s*\]')


def _deduce_prefix_from_rest(template_src: str, params, supplied, k: int):
    """The full ordered args for a struct bracket that names ONLY the
    parameters after its `//` separator, or None when a deduced one cannot be
    read.

    Mojo's `//` makes the leading `k` parameters deduced: a caller writes
    `Span[Int, MutOrigin]`, never the `mut` that the origin implies. Each
    deduced parameter is bound from an explicit argument whose parameter is
    annotated `Origin[mut=<that deduced name>]`, through the origin alias's
    fixed `mut` (`_ORIGIN_ALIAS_MUT`). A deduced parameter no argument pins
    is refused, exactly as `complete_explicit_type_args` refuses it for
    functions. Explicit arguments are never overridden by a deduction, and
    the explicit list must fit the parameters after the `//`."""
    rest = params[k:]
    if len(supplied) > len(rest):
        return None
    annots = {}
    for p in split_top_level_commas(mm.head_match(template_src).params):
        p = p.strip()
        if not p or _is_param_marker(p):
            continue
        head = _partition_top_level_eq(p)[0]
        name, _colon, annot = head.partition(':')
        annots[name.strip()] = annot
    supplied = list(supplied)
    deduced = {}
    for i, arg in enumerate(supplied):
        m = _ORIGIN_MUT_ANNOT.match(annots.get(rest[i], ''))
        mut_name = m.group(1) if m else None
        if mut_name not in params[:k]:
            continue
        if arg.strip() in _ORIGIN_ALIAS_MUT:
            value = _ORIGIN_ALIAS_MUT[arg.strip()]
        elif _ORIGIN_EXPR_RE.match(arg.strip()):
            value = 'True'
            supplied[i] = 'MutAnyOrigin'
        else:
            continue
        if deduced.get(mut_name, value) != value:
            return None  # two origins that disagree about one `mut`
        deduced[mut_name] = value
    defaults = type_param_defaults(template_src)
    for p in params[:k]:
        if p not in deduced:
            # Nothing pins it: a provable default (`mut: Bool = True`) is the
            # only other source, and absent that the bracket cannot bind.
            d = _default_type_arg(defaults.get(p, ''))
            if d is None:
                return None
            deduced[p] = d
    return [deduced[p] for p in params[:k]] + list(supplied)


_BRACKETED_TYPE_RE = re.compile(r'^[A-Za-z_][\w.]*\s*\[')


def _named_bracket_bindings(template_src, params, supplied, names,
                            full_prefix: bool = False):
    """`{param: arg}` for a bracket call that supplied some arguments BY NAME
    (`unsafe_stack_allocation[4, Float32, address_space=.SHARED]()`), or None
    when the supplied names/positions cannot bind this parameter list.

    The parser keeps the names (`SubscriptExpr.kw_names`, parallel to the
    bracket elements); the callers that flatten elements to annotation text
    used to drop them, so `bind_type_args` zipped values POSITIONALLY onto
    the parameter list and `.SHARED` bound `alignment` while `address_space`
    took its `GENERIC` default — the misbinding that sent the elaborator
    down the `Scalar[dtype]` overload forever (measured 2026-12-11:
    `test/collections/compile_fail/span_address_space_copy_ops.mojo`, 129
    levels of `Scalar[Scalar[...]]`). Binding here is the ordinary rule: a
    named argument binds its parameter, a positional one the next unbound
    parameter in declaration order. A short bracket under a `//` separator
    seeds the deduced prefix exactly as `bind_type_args`'s positional path
    guesses it (`_deduce_prefix_from_rest` over the positional values), and
    falls back to taken-as-written when the deduction cannot be read."""
    bound = {}
    pos = 0
    _norm_pos = None
    k = deduced_param_count(template_src)
    if k and not full_prefix and len(supplied) < len(params):
        _pos_vals = [_a for _a, _kw in zip(supplied, names) if not _kw]
        _ded = _deduce_prefix_from_rest(template_src, params, _pos_vals, k)
        if _ded is not None:
            for _i in range(k):
                bound[params[_i]] = _ded[_i]
            pos = k
            # The deduction's normalized positional values (an origin
            # expression rewritten to `MutAnyOrigin`): bind those, not the
            # written text, so this route mangles the same instantiation
            # the positional route's deduced list names.
            _norm_pos = iter(_ded[k:])
    for _arg, _kw in zip(supplied, names):
        if _kw:
            if _kw not in params or _kw in bound:
                return None
            bound[_kw] = _arg
        else:
            while pos < len(params) and params[pos] in bound:
                pos += 1
            if pos >= len(params):
                return None
            bound[params[pos]] = next(_norm_pos) if _norm_pos is not None else _arg
            pos += 1
    return bound


def _bracket_candidate_binds(template_src, type_args, kw_names=None) -> bool:
    """Whether this candidate template can bind the supplied bracket
    arguments at all — the overload-selection test `elaborate_generic_call`
    applies when several same-named generics share a value arity.

    Two refusals, both measured shapes rather than taste: a supplied NAME
    the candidate does not declare (the binding simulation returns None),
    and a bracketed TYPE APPLICATION (`Scalar[Float32]`, `Array[Int, 4]`)
    bound to a `dtype: DType` parameter. A DType argument is spelled as a
    dtype VALUE (`Float32`, `DType.float32`, `.float32` — `_dtype_spelling_name`'s
    vocabulary, none of them bracketed); a bracketed application is a type,
    so it can only be the `type: AnyType` overload's argument. Selecting the
    DType overload for it re-elaborates `Scalar[dtype]` with
    `dtype := Scalar[dtype]` at every level until the depth guard raises
    (the `unsafe_stack_allocation` recursion above). A variadic candidate
    keeps the old answer (True when every supplied name is declared): the
    pack tail's binding is positional by construction and no measured call
    turns on discriminating it here."""
    params = type_param_names(template_src)
    if not params:
        return not type_args
    supplied = list(type_args or ())
    names = list(kw_names or ())
    names = names + [None] * (len(supplied) - len(names))
    if any(p.startswith('*') for p in params):
        for _kw in names:
            if _kw and _kw not in params:
                return False
        return True
    bound = _named_bracket_bindings(template_src, params, supplied, names)
    if bound is None:
        return False
    bounds = parse_bounds(template_src)
    for _pn, _av in bound.items():
        if bounds.get(_pn) == 'DType' and _BRACKETED_TYPE_RE.match(str(_av).strip()):
            return False
    return True


def bind_type_args(template_src: str, type_args, full_prefix: bool = False,
                   kw_names=None) -> dict:
    """{param: concrete} for a template's bracket parameters, filling any the
    caller did not supply from their DEFAULT (`type_param_defaults`). None when
    a parameter is missing and has no provable default, or when the template has
    no bracket parameters at all.

    A `//` separator (`struct Span[mut: Bool, //, T, origin: Origin[mut=mut],
    *, address_space: ...]`) makes the leading parameters DEDUCED, so a bracket
    that is shorter than the full parameter list names only the parameters after
    the `//`, and the deduced prefix is read from them (`_deduce_prefix_from_rest`).
    A full-length list is taken as written, which is what the instance's own
    mangled mentions spell. A list that already carries the prefix but omits a
    trailing default (`[True, T, origin]` of four, which the alias evaluators
    produce) is taken as written too when the deduction cannot read it: the
    deduction cannot tell the two spellings apart by length, and its own answer
    is refused when no argument pins the prefix, so the written positions stand
    exactly as they did before the deduction existed. That fallback is still
    only a guess about which spelling it got, so a caller that KNOWS its list
    is a full prefix says so with `full_prefix` instead of relying on it.

    `full_prefix` says the caller ALREADY wrote the deduced prefix: its list
    starts at the template's first parameter and only trailing defaults are
    absent. That is what the compiler's own alias expansion builds
    (`elab_intu._struct_bind_args` fills an infer-only `mut: Bool` with `True`),
    so re-deducing it reads the caller's first explicit argument as a
    post-`//` argument and shifts every position one parameter right. Measured
    on `struct S[mut: Bool, //, T, origin: Origin[mut=mut], forward: Bool =
    True]`: the prefixed list `[True, MutOrigin, MutOrigin]` re-deduced to
    `mut=True, T=True, origin=MutOrigin, forward=MutOrigin` — a silently WRONG
    instantiation, not a refusal. On `_LinkedListIter` the shifted read could
    not be read at all, and it was the take-as-written fallback above that
    saved that path (gate job linked-list-struct-element-step4c,
    `test_linked_list_struct_element_step4*`); the guess remains unsound for a
    list a caller built itself, which is why that caller says so.

    Supplied arguments are taken POSITIONALLY — the same `zip` the caller
    already used — and only the trailing ones can come from a default, because
    only a trailing parameter can be omitted without changing the meaning of the
    ones before it.

    A TRAILING variadic parameter (`*Ts` — measured 2026-10-21, part 4:
    `_ChainedIterator[*Ts: Iterator]`, the `chain`/`zip` out-parameter
    factories' wrappers) consumes EVERY remaining supplied argument as a
    list — `len(supplied) > len(params)` is the variadic case, not an
    overflow to truncate (the pre-variadic truncation would have silently
    dropped all inners but the first)."""
    params = type_param_names(template_src)
    if not params:
        return None
    supplied = list(type_args or ())
    if any(isinstance(_a, str) and not _a.strip() for _a in supplied):
        # A trailing-comma piece (`forward=False,` in a substituted
        # annotation flattened to text) is not an argument -- no parameter
        # can bind '' -- and must not shift every later binding or fail
        # concreteness upstream of this function. The parser never
        # produces one; the text-mention routes can.
        if kw_names:
            _pairs = [(a, k) for a, k in zip(
                supplied, list(kw_names) + [None] * len(supplied))
                if not (isinstance(a, str) and not a.strip())]
            supplied = [a for a, _k in _pairs]
            kw_names = [k for _a, k in _pairs]
        else:
            supplied = [_a for _a in supplied
                        if not (isinstance(_a, str) and not _a.strip())]
    if not kw_names and not any(p.startswith('*') for p in params):
        # A mention flattened to annotation TEXT (`_LinkedListIter[Int,
        # origin_of(self), forward=False]` in a return annotation, read by
        # the mention routes) carries its keyword bracket argument as the
        # VALUE `forward=False`, where the parser path hands this function
        # the split (`kw_names` parallel to the elements, stripped
        # values). Bind the flattened spelling the same way: an entry
        # whose top-level `name=` names a declared parameter is a keyword
        # argument, exactly the parser's split. Without it the value
        # bound POSITIONALLY (`origin='forward=False'`, `forward` taking
        # its default) and the instantiation was refused downstream --
        # measured on `_LinkedListIter[..., forward=False]`, whose
        # instance then never materialized. An `=` whose head names no
        # parameter (or opens a comparison) is not synthesized, so every
        # spelling that binds today binds byte-identically.
        _kw = []
        _stripped = []
        _synth = False
        for _a in supplied:
            _name, _eq, _val = (_partition_top_level_eq(_a)
                                if isinstance(_a, str) else ('', '', ''))
            _name = _name.strip()
            if _eq and _name in params and not _val.strip().startswith('='):
                _kw.append(_name)
                _stripped.append(_val.strip())
                _synth = True
            else:
                _kw.append(None)
                _stripped.append(_a)
        if _synth:
            kw_names = _kw
            supplied = _stripped
    if kw_names is not None and any(kw_names) \
            and not any(p.startswith('*') for p in params):
        # Arguments supplied BY NAME (`address_space=.SHARED`): bind by name
        # (`_named_bracket_bindings`), never by the positional zip below,
        # which would put the named value in the slot its POSITION implies
        # (`alignment`) and leave its own parameter to the default. Only
        # provable defaults (`_default_type_arg`) may fill the rest, exactly
        # as the positional path decides; an unprovable one declines.
        _names = list(kw_names) + [None] * (len(supplied) - len(kw_names))
        _bound = _named_bracket_bindings(template_src, params, supplied,
                                         _names, full_prefix)
        if _bound is None:
            return None
        _defaults = type_param_defaults(template_src)
        for _p in params:
            if _p not in _bound:
                _dv = _default_type_arg(_defaults.get(_p, ''))
                if _dv is None:
                    return None
                _bound[_p] = _dv
        return {_p: _bound[_p] for _p in params}
    if not any(p.startswith('*') for p in params):
        if len(supplied) > len(params):
            supplied = supplied[:len(params)]
    k = deduced_param_count(template_src)
    if (k and not full_prefix and len(supplied) < len(params)
            and not any(p.startswith('*') for p in params)):
        # A SHORT bracket names only the parameters after `//`, so read the
        # deduced prefix from its origin arguments. When that cannot be read,
        # take the list AS WRITTEN — the positional rule every full-length
        # caller already relies on. The two spellings are indistinguishable
        # by length alone: `_struct_bind_args` (an internal alias evaluator)
        # fills the `//` prefix itself and leaves the trailing default to the
        # loop below, so `[True, T, origin]` for a 4-parameter struct is a
        # PREFIXED list, not a short one. Re-deducing it duplicated the
        # prefix and declined the instantiation, which is what turned
        # LinkedList's `IteratorType` alias (and so every `__iter__` caller)
        # back into an `int64_t` stub. That caller now passes `full_prefix=True`
        # and never reaches this guess; the fallback below still covers every
        # other shorter-than-full list, where the deduction is the only source
        # of a prefix.
        deduced = _deduce_prefix_from_rest(template_src, params, supplied, k)
        if deduced is not None:
            supplied = deduced
    defaults = type_param_defaults(template_src) if len(supplied) < len(params) else {}
    if _first_unbound_type_param(params, supplied, defaults) is not None:
        return None
    targs = {}
    for i, p in enumerate(params):
        if p.startswith('*'):
            # Variadic: all remaining supplied args bind to this ONE
            # parameter, as a list. It must be trailing (Mojo's variadic
            # position), and it needs at least one argument (an empty
            # `chain()` has no measured lifting shape — the seed's
            # container gate already requires >= 1 argument).
            targs[p] = list(supplied[i:])
            break
        targs[p] = supplied[i] if i < len(supplied) else _default_type_arg(defaults.get(p, ''))
    return targs


# ── Trait / conformance bound-checking (slice 6) ─────────────────────────
#
# A generic's type parameter may carry a *trait bound*: `fn f[T: Stringable]`
# or `struct Box[T: Stringable]`. The bound names a trait — an abstract set of
# required method signatures. Before instantiating the generic for a concrete
# type, elaboration verifies the type *conforms* (defines every required
# method, with matching parameter/return types). A non-conforming type yields
# a `ConformanceError` rather than a broken instantiation downstream.

# A bracket parameter's bound is a TRAIT LIST (a conformance requirement,
# `T: Copyable` or `T: Movable & Deinitable`) only when every `&`-joined piece
# is a (dotted) name. Anything else — a value or function type such as
# `fn(Strat.Value) -> Dest` — is a type constraint, not a list of traits to
# prove conformance against, and the trait-bound evidence check must skip it
# rather than test membership in it.
_TRAIT_LIST_RE = re.compile(r'[\w.]+(\s*&\s*[\w.]+)*')


# `[T: Trait, U: Other, count: Int]` — capture the bound that follows each
# type-param name. A param with no `: Bound` (or a value param like `count:
# Int`, which we treat as unbounded for our purposes) maps to None.
def parse_bounds(template_src: str):
    """Map each type-parameter name to its trait bound name (or None) from a
    generic's `[...]` head: `fn f[T: Stringable]` -> {'T': 'Stringable'}."""
    m = mm.head_match(template_src)
    if not m:
        return {}
    bounds = {}
    for p in split_top_level_commas(m.params):
        p = p.strip()
        if not p or _is_param_marker(p):
            continue
        if ':' in p:
            name, bound = p.split(':', 1)
            # A parameter may be BOTH bounded and defaulted
            # (`target: CompilationTarget = CompilationTarget.current()`);
            # without this the bound read as the whole
            # 'CompilationTarget = CompilationTarget.current()' and every
            # conformance check silently degraded to "unknown trait, accept".
            bound = _partition_top_level_eq(bound)[0]
            bounds[name.strip()] = bound.strip() or None
        else:
            bounds[_partition_top_level_eq(p)[0].strip()] = None
    return bounds


def _alpha_rename_method_params(fn: FunctionDef, text):
    """Rename a method's OWN bracket parameters in `text` to `_m0`, `_m1`, ...

    A method's bracket parameters are declared locally: `fn f[T](x: T) -> T`
    and `fn f[U](x: U) -> U` declare the SAME method signature, so a trait
    requirement and the implementation that satisfies it must compare equal
    when they merely spell the parameter differently. They did not, and every
    comparison in this module is textual (`_method_sig` tuples compared with
    `==`), so `std/utils/variant.mojo`'s `_NicheStorage.as_uninit[T]` and its
    `_DefaultNicheStorage.as_uninit[U]` were reported as a signature mismatch
    ("does not implement all requirements"), failing `stdlib-syntax`.

    Only a BARE occurrence of the name is renamed: `Self.T` names the struct's
    parameter explicitly and is a different binding, so a preceding `.` is
    part of the match's left context and is left alone. The placeholder is a
    valid identifier (not a private Unicode marker) because `extract_trait`'s
    records are rendered back into source by `mojoc_conformance.trait_source`
    and re-parsed; `_m0` keeps that rendering parseable.
    """
    if not isinstance(text, str) or not text:
        return text
    names = list(getattr(fn, 'comptime_params', None) or [])
    names += list(getattr(fn, 'variadic_bracket_params', None) or [])
    for i, name in enumerate(names):
        if not isinstance(name, str) or not name:
            continue
        text = re.sub(r'(?<![\w.])%s(?!\w)' % re.escape(name), '_m%d' % i, text)
    return text


def _method_sig(fn: FunctionDef):
    """(name, [param_mojo_types excluding self], ret_mojo_type) of a method.

    Signature texts are canonicalised over the method's own bracket parameters
    (`_alpha_rename_method_params`), because conformance compares these tuples
    textually and a requirement satisfied by a differently-named parameter is
    still satisfied.
    """
    ptypes = [_alpha_rename_method_params(fn, t) for n, t in fn.params
              if n != 'self']
    return (fn.name, ptypes, _alpha_rename_method_params(fn, fn.return_type))


def _canonical_method_sig(fn: FunctionDef):
    """`_method_sig` with the method's OWN bracket parameters renamed by
    position.

    A generic method's type-parameter NAME is local to the declaration: a trait
    requirement `def as_uninit[T](...) -> MaybeUninit[T]` and an implementation
    `def as_uninit[U](...) -> MaybeUninit[U]` are the same method, but their
    signature texts differ. Renaming each declared parameter to `$t<position>`
    makes the comparison renaming-invariant while still refusing a different
    parameter in the same position (and a different generic arity). `Self.T` is
    not the method's `T` — it names a parameter of the conforming struct — so
    the substitution only matches a name not preceded by a dot or identifier
    character."""
    name, ptypes, ret = _method_sig(fn)
    params = [_as_str(p) for p in (getattr(fn, 'comptime_params', None) or [])]
    def canon(t):
        text = _ann_to_str(t)
        for i, param in enumerate(params):
            if param:
                text = re.sub(rf'(?<![\w.]){re.escape(param)}\b',
                              f'$t{i}', text)
        return text
    return (name, len(params), [canon(t) for t in ptypes], canon(ret))


def _method_implements(cand: FunctionDef, req: FunctionDef) -> bool:
    """Does method `cand` implement the trait method `req`?

    Exact textual signatures match first (the common case); otherwise the
    declaration's own bracket parameters are alpha-renamed, so a renamed
    generic parameter is not reported as a signature mismatch."""
    return (_method_sig(cand) == _method_sig(req)
            or _canonical_method_sig(cand) == _canonical_method_sig(req))


def extract_trait(module_src: str, trait_name: str):
    """The required method signatures of `trait trait_name`, as a list of
    (name, [param_types], ret_type). None if the trait is not defined here."""
    for s in parsed_source(module_src):
        if isinstance(s, TraitDef) and s.name == trait_name:
            return [_method_sig(m) for m in s.methods]
    return None


def _extract_trait_def(module_src: str, trait_name: str):
    base, _ = _split_base_type_args(trait_name)
    try:
        for s in parsed_source(module_src):
            if isinstance(s, TraitDef) and s.name == base:
                return s
    except Exception:
        return None
    return None


def _struct_effective_methods(sd, struct_map, seen=None):
    """(own methods by name, method names supplied by base structs).

    The declaration-time pre-pass runs before `_merge_struct_inheritance`, so
    `sd.methods` holds only the struct's own methods. A required method or a
    trait default may be supplied by a base struct instead; those are returned
    separately because a base's signatures may mention the base's own type
    parameters and cannot be compared textually without instantiating them, so
    the caller treats a base method by NAME as satisfied (unknown stays
    accepted)."""
    own = {}
    for m in (getattr(sd, 'methods', None) or []):
        sig = _method_sig(m)
        own.setdefault(sig[0], []).append((sig, m))
    inherited = set()
    if not struct_map:
        return own, inherited
    seen = set(seen or ())
    if id(sd) in seen:
        return own, inherited
    seen.add(id(sd))
    base_constraints = list(getattr(sd, 'base_constraints', []) or [])
    if not base_constraints:
        base_constraints = [(_as_str(b), '') for b in (getattr(sd, 'bases', []) or [])]
    for bname, _wtext in base_constraints:
        base_name, _args = _split_base_type_args(_as_str(bname))
        base = struct_map.get(base_name)
        if base is None or base is sd:
            continue
        bown, binherited = _struct_effective_methods(base, struct_map, seen)
        inherited.update(bown)
        inherited.update(binherited)
    return own, inherited


def type_methods(module_src: str, type_name: str):
    """The method signatures a concrete `struct type_name` defines, as a list
    of (name, [param_types], ret_type). None if the type is not a struct here."""
    for s in parsed_source(module_src):
        if isinstance(s, StructDef) and s.name == type_name:
            return [_method_sig(m) for m in s.methods]
    return None


def _split_base_type_args(name: str):
    """'S[A,B]' -> ('S', ['A','B']); 'S' -> ('S', [])."""
    if not isinstance(name, str):
        return str(name), []
    name = name.strip()
    if '[' not in name:
        return name, []
    base, rest = name.split('[', 1)
    if not rest.endswith(']'):
        return name, []
    inner = rest[:-1].strip()
    if not inner:
        return base, []
    # split top-level commas
    args, depth, cur = [], 0, []
    for c in inner:
        if c in '([{': depth += 1
        elif c in ')]}': depth -= 1
        if c == ',' and depth == 0:
            args.append(''.join(cur).strip()); cur = []
        else:
            cur.append(c)
    if cur:
        args.append(''.join(cur).strip())
    return base, [a for a in args if a]


def _find_struct_def(module_src: str, type_name: str):
    try:
        stmts = parsed_source(module_src)
    except Exception:
        return None, {}
    base, targs_list = _split_base_type_args(type_name)
    structs = {s.name: s for s in stmts if isinstance(s, StructDef)}
    for s in stmts:
        if isinstance(s, StructDef) and s.name == base:
            return s, {'base': base, 'targs_list': targs_list,
                       'structs': structs}
    return None, {}


def _struct_targ_bindings(module_src: str, sd: StructDef, targs_list: list):
    bindings = {}
    try:
        tmpl = extract_struct_source(module_src, sd.name) or ''
        params = type_param_names(tmpl) if tmpl else []
        for i, p in enumerate(params):
            if i < len(targs_list):
                bindings[p] = targs_list[i]
    except Exception:
        pass
    # comptime aliases / constants on the struct (e.g. `comptime x = 0`)
    try:
        aliases = getattr(sd, 'comptime_aliases', None) or {}
        for k, v in aliases.items():
            try:
                val = eval_const(v, bindings)
            except Exception:
                val = None
            if isinstance(val, (bool, int, float, str)):
                bindings[k] = val
                bindings[f'Self.{k}'] = val
        # also scan fields/body for `comptime x = ...` / `alias x = ...` parsed as AssignStmt-like in some forms
        for fld in (getattr(sd, 'fields', None) or []):
            if isinstance(fld, AssignStmt) and isinstance(getattr(fld, 'target', None), IdentExpr):
                name = fld.target.name
                try:
                    val = eval_const(fld.value, bindings)
                except Exception:
                    val = None
                if isinstance(val, (bool, int, float, str)):
                    bindings.setdefault(name, val)
                    bindings.setdefault(f'Self.{name}', val)
            if isinstance(fld, ComptimeVarStmt):
                name = getattr(fld, 'target', None)
                if isinstance(name, str):
                    try:
                        val = eval_const(getattr(fld, 'value', None), bindings)
                    except Exception:
                        val = None
                    if isinstance(val, (bool, int, float, str)):
                        bindings.setdefault(name, val)
                        bindings.setdefault(f'Self.{name}', val)
    except Exception:
        pass
    return bindings


def _substitute_constraint_text(text: str, bindings: dict) -> str:
    if not text or not bindings:
        return text or ''
    out = text
    # replace Self.X, bare params
    for k, v in bindings.items():
        out = re.sub(rf'\bSelf\.{re.escape(k)}\b', str(v), out)
        out = re.sub(rf'\b{k}\b', str(v), out)
    return out


def _constraint_implied_for_evidence(method_where: str, assumption: str, module_src: str, bindings: dict, strict: bool = False) -> bool:
    """Conservative implication: does `assumption` imply `method_where`?
    Unknown/unparseable => True (accept, do not report).

    `strict=True` (the declaration-time evidence decision, not the use-site
    conformance check) runs the atom comparison FIRST: when BOTH sides parse
    to `_constraint_atoms`, that verdict is the answer instead of falling
    through to the conservative accept, so an assumption that does not imply
    the clause is reported rather than swallowed. Either side unparseable
    keeps falling through, so unknown stays accepted."""
    mw = _substitute_constraint_text(method_where or '', bindings).strip()
    if not mw:
        return True
    asn = _substitute_constraint_text(assumption or '', bindings).strip()
    # If method clause textually contained in assumption with simple and/or forms, accept.
    try:
        # Build conforms_to predicate and bases for evaluation
        cpred = _where_conforms_to_pred(module_src, bindings)
        trait_bases, cache = _where_conformance_bases(module_src), {}
        if strict:
            # Atom-first: when BOTH sides parse as constraint atoms, the
            # implication verdict is the answer; only an unparseable side
            # keeps the conservative accept below.
            mw_atoms = _constraint_atoms(_parse_constraint_expr(mw))
            a_atoms_strict = _constraint_atoms(_parse_constraint_expr(asn)) if asn else None
            if mw_atoms is not None and a_atoms_strict is not None:
                return _atom_implies(a_atoms_strict, mw_atoms, trait_bases, cache)
        # If assumption is empty (unconditional conformance), only accept if method clause
        # is provably true with no extra conforms_to facts.
        if not asn:
            st = eval_const_bool_state(Parser(py_tokenize(mw))._parse_expr(0), _where_bindings(bindings), conforms_to_pred=cpred)
            return st == CONST_TRUE
        # Try parsing and checking implication via text-level conservative rules.
        # If assumption implies method clause syntactically/structurally, accept.
        if _constraint_implies_text(asn, mw, trait_bases, cache):
            return True
        # Also try evaluating method clause assuming conformance facts implied by assumption atoms.
        # Parse assumption as conforms_to facts and evaluate.
        # Conservative: if undecidable, accept.
        st = eval_const_bool_state(Parser(py_tokenize(mw))._parse_expr(0), _where_bindings(bindings), conforms_to_pred=cpred)
        if st == CONST_TRUE:
            return True
        # If assumption is a conforms_to(...) equal to method clause, accept.
        if mw == asn:
            return True
        # Try splitting assumption into and-atoms and see if they imply method clause
        # by evaluating with a custom predicate that returns True for atoms in assumption.
        a_atoms = set()
        try:
            aexpr = Parser(py_tokenize(asn))._parse_expr(0)
            a_atoms = set(_constraint_atoms(aexpr))
        except Exception:
            a_atoms = set()
        def _pred2(tname, trname):
            # resolve through bindings
            t = bindings.get(tname, tname)
            r = bindings.get(trname, trname)
            if cpred and cpred(t, r) is True:
                return True
            # check if conforms_to(t,r) implied by assumption atoms
            try:
                want = f"conforms_to({t}, {r})"
                # normalize simple forms
                for at in a_atoms:
                    if not isinstance(at, CallExpr):
                        continue
                    if isinstance(at.func, IdentExpr) and at.func.name == 'conforms_to' and len(at.args or []) == 2:
                        a0 = _expr_constraint_text(at.args[0])
                        a1 = _expr_constraint_text(at.args[1])
                        a0s = _substitute_constraint_text(a0, bindings)
                        a1s = _substitute_constraint_text(a1, bindings)
                        if a0s == str(t) and a1s == str(r):
                            return True
                        # ancestor implication
                        try:
                            bases = _where_conformance_bases(module_src)
                            if conforms_to(str(t), a1s, bases) is True and conforms_to(a1s, str(r), bases) is True:
                                return True
                        except Exception:
                            pass
            except Exception:
                pass
            return None
        st2 = eval_const_bool_state(Parser(py_tokenize(mw))._parse_expr(0), _where_bindings(bindings), conforms_to_pred=_pred2)
        if st2 == CONST_TRUE:
            return True
        return False if st2 == CONST_FALSE else True
    except Exception:
        # Conservative: unknown => accept
        return True


def _is_default_trait_method(fn: FunctionDef) -> bool:
    """A trait method is a default when it has a real body.

    A body consisting only of `...`/`pass` (any number of them) is the
    abstract/required spelling; anything else implements the method."""
    body = getattr(fn, 'body', None) or []
    if not body:
        return False
    for s in body:
        if isinstance(s, PassStmt):
            continue
        if isinstance(s, ExprStmt) and isinstance(getattr(s, 'value', None),
                                                  EllipsisLiteral):
            continue
        return True
    return False


def _collect_type_apps_in_text(text: str):
    """Yield (base, args_list, full_text) for bracketed type applications in
    `text`, best-effort over a type-expression string."""
    if not text or '[' not in text:
        return
    s = str(text)
    i = 0
    while i < len(s):
        if s[i].isalpha() or s[i] == '_':
            j = i + 1
            while j < len(s) and (s[j].isalnum() or s[j] in '_.'):
                j += 1
            if j < len(s) and s[j] == '[':
                base = s[i:j]
                depth = 0
                k = j
                while k < len(s):
                    c = s[k]
                    if c == '[':
                        depth += 1
                    elif c == ']':
                        depth -= 1
                        if depth == 0:
                            inner = s[j + 1:k]
                            args = _split_top_level_type_args('[' + inner + ']')
                            if args is not None:
                                yield (base, args, s[i:k + 1])
                            # recurse into inner
                            for sub in _collect_type_apps_in_text(inner):
                                yield sub
                            i = k + 1
                            break
                    k += 1
                else:
                    i = j + 1
                    continue
                continue
        i += 1


_VALUE_PARAM_RE = re.compile(r'^\s*(def|fn)\b')


def _struct_value_param_names(sd):
    """The struct's bracket parameters whose type is a VALUE type (`def`/`fn`).

    `struct Map[Strat: Strategy, Dest: Copyable, //, mapFn: def (...)]` has one:
    `mapFn`. `Strat`/`Dest` are trait-bounded TYPE parameters, not values.
    """
    out = []
    for rec in (getattr(sd, 'bracket_param_info', None) or []):
        if not (isinstance(rec, (list, tuple)) and len(rec) >= 2):
            continue
        nm = _as_str(rec[0]).lstrip('*')
        if nm and _VALUE_PARAM_RE.match(_as_str(rec[1])):
            out.append(nm)
    return out


def _method_bracket_param_names(fn):
    """The names a method declares in its own bracket block, in order."""
    out = []
    for attr in ('comptime_params', 'variadic_bracket_params'):
        vals = getattr(fn, attr, None) or []
        for v in vals:
            if isinstance(v, (list, tuple)) and v:
                nm = _as_str(v[0])
            else:
                nm = _as_str(v)
            if nm and nm not in out:
                out.append(nm)
    return out


def _respell_app_with_struct_value_params(app_text, sd, method):
    """Re-spell `Struct[arg, ...]` using the CONFORMING STRUCT's value-parameter
    names instead of the trait method's.

    A defaulted trait method's signature is written with the METHOD's own
    bracket parameters (`def map[To: Copyable, //, mapper: def (...)] ->
    Map[mapper]`). When the inherited default is formed for a struct whose
    parameter is spelled differently (`struct Map[..., //, mapFn: def (...)]`),
    Modular reports the STRUCT's spelling: `'Map[mapFn]' does not implement all
    requirements for 'Strategy'` (it prints `structDecl.getTypeDeclSelf()`,
    `lib/MojoParser/Traits.cpp:458`, at `:542`). We printed the application text
    as written in the method, so the canonical case spelled it `Map[mapper]`.

    Only an argument that IS one of the method's own bracket parameters is
    renamed, and only to the struct's value parameter at the same position, so
    an application written with the struct's type parameters (`Map[Self]`) is
    left alone.
    """
    vnames = _struct_value_param_names(sd)
    if not vnames:
        return app_text
    m = re.match(r'^(\s*)([A-Za-z_]\w*)\s*\[(.*)\](\s*)$', app_text)
    if not m:
        return app_text
    names = _method_bracket_param_names(method)
    if not names:
        return app_text
    args = [a.strip() for a in m.group(3).split(',')]
    for i in range(len(args)):
        if i >= len(vnames):
            break
        if args[i] in names:
            args[i] = vnames[i]
    return f'{m.group(1)}{m.group(2)}[{", ".join(args)}]{m.group(4)}'


def _validate_inherited_default(method, struct_name, struct_tparams, bindings,
                                sd=None):
    """Return (ok, bad_instantiation_name_or_None).

    A default trait method inherited by the struct must be formable for it.
    If its signature applies the conforming struct with a non-full parameter
    list, the struct is non-conforming and the bad application name is the one
    the diagnostic reports."""
    # Substitute Self / Self.member / struct params into signature texts.
    subs = dict(bindings)
    subs.setdefault('Self', _as_str(struct_name))
    sname = _as_str(struct_name)
    texts = []
    try:
        texts.append(_ann_to_str(getattr(method, 'return_type', None)))
    except Exception:
        pass
    try:
        for _n, t in (getattr(method, 'params', None) or []):
            if _as_str(_n) == 'self':
                continue
            texts.append(_ann_to_str(t))
    except Exception:
        pass
    expected = len(struct_tparams)
    if expected <= 0:
        return True, None
    for text in texts:
        if not text:
            continue
        tsub = _substitute_constraint_text(text, subs)
        for base, args, full in _collect_type_apps_in_text(tsub):
            if base == sname:
                if len(args) != expected:
                    # report the application with the CONFORMING STRUCT's own
                    # value-parameter spelling, not the trait method's
                    return False, _respell_app_with_struct_value_params(
                        full, sd, method)
    return True, None


def _trait_method_requirements(trait_def, struct_name, methods_by_name,
                               struct_tparams, bindings, module_src,
                               assumption, sd=None,
                               check_override_evidence=True,
                               check_required_evidence=True):
    """Yield one failure per unmet requirement of `trait_def`.

    `methods_by_name` maps a method name to `[(signature, FunctionDef)]` for
    the conforming struct's own methods. Each failure is
    `(kind, method_name, detail)` with kind one of:

    - `'missing'`: no method of that name at all;
    - `'mismatch'`: methods of that name exist but none has the required
      signature (detail is `(param_types, return_type)`);
    - `'evidence'`: the implementation's `where` clause is not implied by the
      conformance assumption;
    - `'default'`: the inherited default cannot be formed for this struct
      (detail is the offending instantiation name, or None).

    A struct's own method of the same name always wins over a trait default.
    This is the single requirement-checking definition shared by the
    instantiation-time (`check_conformance`) and declaration-time
    (`check_conformance_declarations`) entry points.
    """
    for tm in (getattr(trait_def, 'methods', None) or []):
        tname, ptypes, ret = _method_sig(tm)
        cands = methods_by_name.get(tname) or []
        if _is_default_trait_method(tm):
            if cands:
                if check_override_evidence:
                    impl = None
                    for _csig, m in cands:
                        if _method_implements(m, tm):
                            impl = m
                            break
                    if impl is not None:
                        mw = getattr(impl, 'where_clause', None)
                        if mw is not None:
                            mw_text = _expr_constraint_text(mw) if not isinstance(mw, str) else mw
                            asn = assumption if assumption is not None else ''
                            if not _constraint_implied_for_evidence(
                                    mw_text, asn, module_src, bindings):
                                yield ('evidence', tname, None)
                                return
                continue
            # Inherited default: must be formable/substitutable for this struct.
            ok_def, bad_inst = _validate_inherited_default(
                tm, struct_name, struct_tparams, bindings, sd)
            if not ok_def:
                yield ('default', tname, bad_inst)
                return
            continue

        # Required (non-default) method.
        impl = None
        for _csig, m in cands:
            if _method_implements(m, tm):
                impl = m
                break
        if impl is None:
            if not cands:
                yield ('missing', tname, None)
            else:
                yield ('mismatch', tname, (ptypes, ret))
            continue
        if not check_required_evidence:
            continue
        mw = getattr(impl, 'where_clause', None)
        if mw is not None:
            mw_text = _expr_constraint_text(mw) if not isinstance(mw, str) else mw
            asn = assumption if assumption is not None else ''
            if not _constraint_implied_for_evidence(
                    mw_text, asn, module_src, bindings):
                yield ('evidence', tname, None)
                return


# -- Builtin iteration traits, synthesized -----------------------------------
# `Iterable` / `IterableOwned` / `Iterator` are builtin traits: a module
# that names them in a bound or a base list almost never defines them, so
# `_extract_trait_def` finds nothing and the conformance check accepted
# every binding -- including one whose conditional conformance is provably
# false (`S[NotMovable]` for `I: Iterator`, moco_4400; modular reports it
# as `'S[T]' does not implement all requirements for 'Iterable'`). For
# these three traits ONLY, the checker synthesizes the definition from the
# builtin source below and runs the ordinary method-requirement machinery
# against it, and it evaluates a struct's DECLARED conditional conformance
# to them with declared-bases semantics: `conforms_to(T, Movable)` is true
# only when the concrete type's declared bases (closed over the builtin
# hierarchy) name `Movable`. The shared comptime folder auto-derives
# `Movable`/`Copyable` for any struct in its bases map -- load-bearing for
# comptime folding elsewhere (`LinkedList[CopyCountedStruct]`, 2026-11-12)
# -- so that rule is NOT changed here; it is bypassed only inside this
# builtin-iteration synthesis, where modular's answer is the declared one.
# An undecidable condition accepts, and an unresolvable struct (not
# defined in the source at hand) keeps the historical conservative
# accept; synthesis can only turn a PROVABLY false declared condition,
# or a missing/mismatched required method on a resolvable struct, into
# the diagnostic -- never invent one for an unknown shape. Extending
# the requirement machinery to undeclared conformances was measured,
# not assumed (full battery identical, cold stdlib 610/0, 2026-12-13).
_BUILTIN_ITERATION_TRAITS = ('Iterable', 'IterableOwned', 'Iterator')

_BUILTIN_ITERATION_TRAIT_SRC = '''
trait Iterable:
    comptime IteratorType[iterable_mut: Bool, iterable_origin: Origin[mut=iterable_mut]]: Iterator
    def __iter__(ref self) -> Self.IteratorType[origin_of(self)]:
        ...

trait IterableOwned:
    comptime IteratorOwnedType: Iterator
    def __iter__(var self) -> Self.IteratorOwnedType:
        ...

trait Iterator(Deinitable, Movable):
    comptime Element: Movable
    def __next__(mut self) raises StopIteration -> Self.Element:
        ...
'''

_BUILTIN_SYNTH_TRAITS: dict = {}

# Builtin trait hierarchy edges (stdlib `std/traits`, `std/builtin/value`):
# the parent an explicitly declared trait carries with it.
_BUILTIN_TRAIT_PARENTS = {
    'Copyable': ('Movable',),
    'ImplicitlyCopyable': ('Copyable',),
    'Iterator': ('Deinitable', 'Movable'),
    'TrivialRegisterPassable': ('Deinitable', 'ImplicitlyCopyable',
                                'Movable', 'RegisterPassable'),
}


def _synthesized_builtin_trait(name: str):
    """The parsed builtin `TraitDef` for `name`, synthesized once from
    `_BUILTIN_ITERATION_TRAIT_SRC`, or None when `name` is not one."""
    if name in _BUILTIN_SYNTH_TRAITS:
        return _BUILTIN_SYNTH_TRAITS[name]
    try:
        _stmts = Parser(py_tokenize(_BUILTIN_ITERATION_TRAIT_SRC)).parse_module()
    except Exception:
        return None
    for _s in _stmts:
        if isinstance(_s, TraitDef):
            _BUILTIN_SYNTH_TRAITS[_as_str(_s.name)] = _s
    if name in _BUILTIN_SYNTH_TRAITS:
        return _BUILTIN_SYNTH_TRAITS[name]
    return None


def _declared_conforms(struct_name, trait_name, bases_map):
    """`conforms_to` under DECLARED-bases semantics: True/False when the
    declaration map decides it, None when it cannot (an unknown struct
    name -- its declarations live in a module this map never read).
    Unlike `mojo.middle.comptime.conforms_to`, no trait is auto-derived
    for a declared struct: `Movable`/`Copyable` count only when declared
    or reached through the builtin hierarchy above. Compiler-synthesized
    scalar conformances keep the folder's answer, exactly as there."""
    if not isinstance(struct_name, str) or not isinstance(trait_name, str):
        return None
    def _base_of(t):
        return t.strip().split('.')[-1].split('[', 1)[0].strip()
    _x = _base_of(struct_name)
    _y = _base_of(trait_name)
    if _y == 'AnyType':
        return True
    if _x == _y:
        return True
    if _x in (_comptime.TRIVIAL_REGISTER_PASSABLE_TYPES or ()):
        return conforms_to(_x, _y, bases_map)
    if not bases_map or _x not in bases_map:
        return None
    _seen = set()
    _queue = [_x]
    while _queue:
        _cur = _queue.pop()
        if _cur in _seen:
            continue
        _seen.add(_cur)
        for _b in (bases_map.get(_cur) or ()):
            _bn = _base_of(_b if isinstance(_b, str) else '')
            if _bn and _bn not in _seen:
                _queue.append(_bn)
        for _b in (_BUILTIN_TRAIT_PARENTS.get(_cur) or ()):
            if _b not in _seen:
                _queue.append(_b)
    return _y in _seen


def _declared_condition_verdict(module_src, cond_text, bindings):
    """True/False for a base-list condition (`conforms_to(T, Movable)`)
    under declared semantics with `bindings` substituted, None when the
    condition is not a plain conjunction of `conforms_to` terms or a term
    is undecidable. Only a provably-false verdict may fail a conformance."""
    _text = _substitute_constraint_text(cond_text or '', bindings).strip()
    if not _text:
        return True
    _bases = _where_conformance_bases(module_src)
    _verdicts = []
    for _part in _text.split(' and '):
        _m = re.fullmatch(
            r'\(?\s*conforms_to\(\s*([A-Za-z_][\w.]*)\s*,\s*([A-Za-z_][\w.]*)\s*\)\s*\)?',
            _part.strip())
        if _m is None:
            return None
        _verdicts.append(_declared_conforms(_m.group(1), _m.group(2), _bases))
    if any(_v is False for _v in _verdicts):
        return False
    if _verdicts and all(_v is True for _v in _verdicts):
        return True
    return None


def _generic_struct_spelling(sd) -> str:
    """The generic spelling of a struct definition (`S[T]`), the name form
    the existing 'default' requirement failure reports."""
    _nm = _as_str(getattr(sd, 'name', ''))
    _params = _sd_bracket_param_names(sd)
    if _params:
        return '%s[%s]' % (_nm, ', '.join(_params))
    return _nm


def _builtin_iteration_condition_failure(module_src, type_name, trait_base):
    """The failure list for a provably-false DECLARED conditional
    conformance of `type_name`'s struct to a builtin iteration trait, or
    None when no declared condition decides against it. An `Iterator`
    bound checks the struct's `Iterable` conformance first: modular's
    diagnostic for the false condition names `Iterable` (the
    `IteratorType` member's trait), and `S` declares both conditions on
    the same predicate, so the first false one in that order is the
    reported requirement."""
    _sd, _info = _find_struct_def(module_src, type_name)
    if _sd is None:
        return None
    _conds = _struct_conformance_conditions(module_src, _as_str(_sd.name))
    if not _conds:
        return None
    _bindings = _struct_targ_bindings(
        module_src, _sd, _info.get('targs_list') or [])
    _order = ['Iterable', 'Iterator'] if trait_base == 'Iterator' else [trait_base]
    for _tr in _order:
        if _tr not in _conds:
            continue
        _cond = _conds[_tr]
        if _cond is None:
            continue
        if _declared_condition_verdict(module_src, _cond, _bindings) is False:
            return ["'%s' does not implement all requirements for '%s'"
                    % (_generic_struct_spelling(_sd), _tr)]
    return None


def check_conformance(module_src: str, type_name: str, trait_name: str) -> tuple:
    """Does concrete `type_name` satisfy `trait_name`? Returns (ok, missing)."""
    trait_base, trait_args = _split_base_type_args(trait_name)
    trait_def = _extract_trait_def(module_src, trait_base)
    if trait_def is None and trait_base in _BUILTIN_ITERATION_TRAITS:
        # Builtin iteration trait this module does not define: a declared
        # conditional conformance whose condition is provably false under
        # declared semantics fails here, with modular's diagnostic;
        # otherwise the synthesized definition runs the ordinary
        # requirement machinery below -- for an UNDECLARED conformance
        # too (missing `__next__`/`__iter__` is a real failure, as
        # modular answers). Measured safe rather than assumed:
        # extending synthesis past declared conformances kept the full
        # conformance battery identical and cold compile_stdlib at
        # 610/0 (2026-12-13). Only an unresolvable struct (`sd is None`
        # below -- defined in a module this source cannot read) keeps
        # the historical conservative accept.
        _bfail = _builtin_iteration_condition_failure(
            module_src, type_name, trait_base)
        if _bfail is not None:
            return False, _bfail
        trait_def = _synthesized_builtin_trait(trait_base)
    if trait_def is None:
        return True, []
    sd, info = _find_struct_def(module_src, type_name)
    if sd is None:
        return True, []
    bindings = _struct_targ_bindings(module_src, sd, info.get('targs_list') or [])
    # bind trait type params from trait_name args if available (best-effort)
    try:
        tparams = [p[0] for p in (getattr(trait_def, 'params', None) or []) if isinstance(p, (list, tuple)) and p]
        for i, tp in enumerate(tparams):
            if i < len(trait_args):
                bindings.setdefault(tp, trait_args[i])
    except Exception:
        pass

    # find conformance assumption for trait (base or instantiated form)
    trait_bases, cache = _where_conformance_bases(module_src), {}
    assumption = None
    bc_items = list(getattr(sd, 'base_constraints', None) or [(_as_str(b), '') for b in (getattr(sd,'bases',None) or [])])
    # normalize bc names with substitutions
    def _bc_match(bname_s):
        bb, _ = _split_base_type_args(bname_s)
        if bname_s == trait_name or bb == trait_base:
            # if trait_name is parameterized, prefer exact instantiated match when present
            if trait_name == bname_s:
                return 2
            if bb == trait_base and ('[' not in trait_name or '[' in bname_s):
                return 1
        return 0
    # direct
    best = -1
    for bname, wtext in bc_items:
        bname_s = _substitute_constraint_text(_as_str(bname), bindings)
        wtext_s = _substitute_constraint_text(_as_str(wtext) if wtext is not None else '', bindings)
        sc = _bc_match(bname_s)
        if sc > best:
            best = sc
            if sc > 0:
                assumption = wtext_s
    # ancestor paths if not directly found
    if best <= 0:
        found = []
        for bname, wtext in bc_items:
            bname_s = _substitute_constraint_text(_as_str(bname), bindings)
            wtext_s = _substitute_constraint_text(_as_str(wtext) if wtext is not None else '', bindings)
            for anc, aw, path in _ancestors_with_paths(bname_s, wtext_s, trait_bases, cache):
                ab, _ = _split_base_type_args(anc)
                if anc == trait_name or ab == trait_base:
                    found.append(aw)
        if found:
            assumption = '' if any(a == '' for a in found) else found[0]
        else:
            assumption = None

    by_name, base_method_names = _struct_effective_methods(
        sd, info.get('structs') or {})
    missing = []
    s_tparams = _sd_bracket_param_names(sd)
    for kind, tname, detail in _trait_method_requirements(
            trait_def, _as_str(getattr(sd, 'name', '')), by_name, s_tparams,
            bindings, module_src, assumption, sd=sd):
        if tname in base_method_names:
            # A base struct supplies the method; its signature may mention the
            # base's own type parameters, so it cannot be compared here.
            continue
        if kind == 'default':
            if detail:
                return False, [f"'{detail}' does not implement all requirements for '{trait_base}'"]
            return False, [f"does not implement all requirements for '{trait_base}'"]
        if kind == 'evidence':
            return False, [f"does not implement all requirements for '{trait_base}'"]
        if kind == 'mismatch':
            ptypes, ret = detail
            want = f"({', '.join(ptypes)}) -> {ret}"
            missing.append(f"method '{tname}' signature mismatch (want {want})")
        else:
            missing.append(f"missing method '{tname}'")
    return (not missing), missing


def _is_float_dtype(t: str) -> bool:
    """Is the concrete type argument `t` a float dtype?

    A `dtype: DType` parameter reaches this checker as the SUBSTITUTED text, so
    every spelling of one dtype must answer the same: the scalar type
    (`Float32`), the qualified value (`DType.float32`) and the dot-relative
    value (`.float32`, which is what a DottedLiteral renders as). The dtype
    tables live in the shared comptime folder, which folds the same predicate
    for `comptime if`, so there is one definition of which names are floats.
    A spelling that is not a known dtype keeps the old conservative answer."""
    return _comptime.dtype_predicate_for_spelling(t, 'is_floating_point') is True


def _is_int_dtype(t: str) -> bool:
    return _comptime.dtype_predicate_for_spelling(t, 'is_integral') is True


def _template_where_clauses(template_src: str):
    """The parsed `where` clause expressions of a generic template (a function
    or a struct), as a list in source order, or None when the template does not
    parse. `(cond, "message")` entries are TupleExpr, as the parser leaves them."""
    try:
        stmts = parsed_source(textwrap.dedent(template_src))
    except Exception:
        return None
    for s in stmts:
        if isinstance(s, (FunctionDef, StructDef)):
            w = s.where_clause
            if w is None:
                return []
            return list(w) if isinstance(w, list) else [w]
    return None


def _header_where_texts(template_src: str):
    """The source text of each `where` clause of a template's declaration
    header, in source order.

    Read from the header itself rather than from a regex over the whole
    template: a `where` inside the base list (`struct S[T](Movable where
    False)`) is part of the base list, not a clause of the declaration, and the
    parser already leaves it out of the clauses. The header runs to the first
    colon outside brackets and string literals; a clause runs to the next
    `where` at the same depth, or to an `else "<message>"` tail."""
    src = template_src
    depth, quote, end = 0, None, len(src)
    marks = []
    i = 0
    while i < len(src):
        c = src[i]
        if quote:
            if c == '\\':
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in '"\'':
            quote = c
        elif c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
        elif c == ':' and depth == 0:
            end = i
            break
        elif (depth == 0 and src.startswith('where', i)
                and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == '_'))
                and not (src[i + 5:i + 6].isalnum() or src[i + 5:i + 6] == '_')):
            marks.append(i)
        i += 1
    texts = []
    for k, start in enumerate(marks):
        stop = marks[k + 1] if k + 1 < len(marks) else end
        clause = src[start + len('where'):stop]
        clause = re.sub(r'\s+else\s+(["\']).*$', '', clause, flags=re.S)
        texts.append(clause.strip())
    return texts


def where_violation_error(kind: str, name: str, exc: 'WhereConformanceError'):
    """The user-facing error for a generic instantiation that violates a `where`
    clause. Every instantiation entry point (an explicit `Struct[...]` in a
    body, the in-TU elaboration queue) reports through this one function, so the
    modular wording (`error: invalid <kind> of '<name>': violated constraint`)
    does not depend on which path reached the check."""
    return RuntimeError(
        f"error: invalid {kind} of '{name}': violated constraint\n"
        f"note: {type(exc).__name__}: {exc}")


# ── Declaration-time conditional conformance checks ──────────────────
#
# (synthesis checks added in part 4: copy/move constructor synthesis under
# conditional conformance. They run as a separate declaration-time pass.)

def _trait_ancestor_closure(trait_name, trait_bases, cache):
    """All ancestors of `trait_name` reachable through known trait bases."""
    if trait_name in cache:
        return cache[trait_name]
    out = set()
    stack = list(trait_bases.get(trait_name, []))
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        for nxt in (trait_bases.get(cur) or []):
            if nxt not in out:
                stack.append(nxt)
    cache[trait_name] = out
    return out


def _parse_constraint_expr(text):
    if not text:
        return None
    try:
        toks = py_tokenize(text)
        expr = Parser(toks)._parse_expr(0)
        return expr
    except Exception:
        return None


def _constraint_atoms(expr):
    """Return (kind, expr_or_parts) for implication reasoning, or None if unknown."""
    if expr is None:
        return None
    if isinstance(expr, CallExpr) and isinstance(expr.func, IdentExpr) and expr.func.name == 'conforms_to':
        if len(expr.args) == 2 and isinstance(expr.args[0], IdentExpr) and isinstance(expr.args[1], IdentExpr):
            return ('conforms', expr.args[0].name, expr.args[1].name)
        return None
    if isinstance(expr, UnaryOp) and str(expr.op) == 'not':
        inner = _constraint_atoms(expr.operand)
        if inner is None:
            return None
        return ('not', inner)
    if isinstance(expr, BinaryOp) and str(expr.op) in ('and', 'or'):
        left = _constraint_atoms(expr.left)
        right = _constraint_atoms(expr.right)
        if left is None or right is None:
            return None
        return (str(expr.op), left, right)
    if isinstance(expr, TupleExpr):
        elems = getattr(expr, 'elements', []) or []
        if len(elems) == 1:
            return _constraint_atoms(elems[0])
    if isinstance(expr, IdentExpr):
        # Treat bare name as unknown/opaque for implication purposes.
        return None
    return None


def _conforms_implies(a, b, trait_bases, cache):
    # a, b are ('conforms', T, TraitName)
    if a[1] != b[1]:
        return False
    ta, tb = a[2], b[2]
    if ta == tb:
        return True
    return tb in _trait_ancestor_closure(ta, trait_bases, cache)


def _atom_implies(a, b, trait_bases, cache):
    if a is None or b is None:
        return False
    ak, bk = a[0], b[0]
    if ak == 'and':
        # conjunction implies a conjunct if either side does
        return _atom_implies(a[1], b, trait_bases, cache) or _atom_implies(a[2], b, trait_bases, cache)
    if ak == 'or':
        # or implies b only when every disjunct does
        return _atom_implies(a[1], b, trait_bases, cache) and _atom_implies(a[2], b, trait_bases, cache)
    if bk == 'and':
        # a implies (x and y) if it implies both
        return _atom_implies(a, b[1], trait_bases, cache) and _atom_implies(a, b[2], trait_bases, cache)
    if bk == 'or':
        # a implies (x or y) if it implies either
        return _atom_implies(a, b[1], trait_bases, cache) or _atom_implies(a, b[2], trait_bases, cache)
    if ak == 'conforms' and bk == 'conforms':
        return _conforms_implies(a, b, trait_bases, cache)
    if ak == bk == 'not':
        # conservative: not X implies not Y only if Y implies X? safer to require equality of atoms
        return _atom_implies(b[1], a[1], trait_bases, cache)
    # unknown / mixed: be conservative
    return a == b


def _constraint_implies_text(derived_text, base_text, trait_bases, cache):
    if not derived_text or not base_text:
        return False
    if derived_text.strip() == base_text.strip():
        return True
    da = _constraint_atoms(_parse_constraint_expr(derived_text))
    ba = _constraint_atoms(_parse_constraint_expr(base_text))
    if da is None or ba is None:
        # anything the checker cannot parse is ACCEPTED (no diagnostic)
        return True
    return _atom_implies(da, ba, trait_bases, cache)


def _ancestors_with_paths(base_name: str, base_where: str, trait_bases: dict,
                         cache: dict, path: list = None) -> list:
    """[(ancestor, where_text, path_names)] for all reachable ancestors including
    base, preorder. An eager LIST, not a generator: this module is in the
    self-host closure, and a recursive `yield from` generator is one neither the
    stack-switch lowering nor (in the whole-program build) the C++20 path leaves
    in a linkable state (`_mojogen_elaborate__ancestors_with_paths_*` undefined at
    link)."""
    out = []
    _collect_ancestors(base_name, base_where, trait_bases,
                       [base_name] if path is None else path, out)
    return out


def _collect_ancestors(name, where_text, trait_bases, path: list, out: list) -> None:
    out.append((name, where_text, list(path)))
    for parent in (trait_bases.get(name) or []):
        # Parent traits are unconditional in this part's model.
        _collect_ancestors(parent, where_text, trait_bases, path + [parent], out)


def _as_str(x):
    return '' if x is None else str(x)


def _struct_is_conditionally_register_passable(sd):
    base_constraints = list(getattr(sd, 'base_constraints', []) or [])
    if not base_constraints:
        base_constraints = [(_as_str(b), '') for b in (getattr(sd, 'bases', []) or [])]
    for bname, wtext in base_constraints:
        if _as_str(bname) == 'RegisterPassable' and not _ann_absent(wtext):
            return True
    return False


def _base_type_name(ann):
    # `_ann_absent`, not `ann is None`: an absent annotation reaches here as
    # the word 0 on the compiled path, and must not read as a type named '0'.
    if _ann_absent(ann):
        return ''
    s = _as_str(ann).strip()
    # strip common prefixes? not needed for simple cases
    if '[' in s:
        s = s.split('[', 1)[0]
    return s.strip()


# ── Comptime member requirements (trait conformance part 5) ──────────
#
# A trait may require a `comptime` member:
#
#     trait EnumLike:
#         comptime _enum_is_exhaustive: Bool
#
# and a conforming struct supplies it as a struct-level comptime alias. This
# check runs at declaration time, beside the conditional-conformance pass,
# because only there is the trait's body visible next to every conformance;
# `check_conformance` sees one instantiation at a use site.
#
# Two conservatisms keep it from rejecting legal stdlib code:
#
#   * A missing member is NOT an error. These members are routinely
#     compiler-synthesised (`__copy_ctor_is_trivial` for `Copyable`,
#     `_enum_case_names` for `EnumLike`) and never appear in this tree's AST
#     for a struct that relies on the synthesis. Only a member the struct
#     actually declares can be judged.
#   * A value whose type the checker cannot name is accepted. `comptime
#     Element = Self.T` under `comptime Element: Movable` is the common
#     stdlib spelling and proves nothing either way here; only a known scalar
#     (or value-literal) type that is a different scalar than the required
#     one is rejected — exactly the `comptime _enum_is_exhaustive = 5` case.
#     Unknown relations stay accepted, the rule part 2's evidence check uses.

# A value-literal type and the scalar it materialises as. `IntLiteral[5]`
# reaches `_base_type_name` as `IntLiteral`, which is why the comparison is on
# the base name.
_COMPTIME_MATERIALIZED = {
    'Bool': ('Bool', 'BoolLiteral'),
    'Int': ('Int', 'IntLiteral'),
    'UInt': ('UInt', 'UIntLiteral'),
    'String': ('String', 'StringLiteral'),
    'Float64': ('Float64', 'FloatLiteral'),
}
_COMPTIME_KNOWN_SCALARS = {
    'Bool', 'BoolLiteral', 'Int', 'IntLiteral', 'UInt', 'UIntLiteral',
    'String', 'StringLiteral', 'Float64', 'FloatLiteral',
}


def _comptime_member_value_type(val):
    """The scalar type a comptime member's literal value has, or ''.

    Only a literal has a type this pass can name. An identifier, member
    access or call (`Self.T`, `Int`, `Tuple[Int, T]`, `IsTriviallyMovable[T]`)
    denotes a type or comptime value the checker cannot resolve, so it returns
    '' and the caller accepts the declaration.
    """
    if isinstance(val, BoolLiteral):
        return 'Bool'
    if isinstance(val, IntLiteral):
        return f'IntLiteral[{getattr(val, "value", 0)}]'
    if isinstance(val, StringLiteral):
        return 'StringLiteral'
    if isinstance(val, FloatLiteral):
        return 'FloatLiteral'
    return ''


def _comptime_member_effective_type(sd, name):
    """(type_str, where_str, found) for the struct comptime member `name`."""
    aliases = getattr(sd, 'comptime_aliases', None) or {}
    if name not in aliases:
        return '', '', False
    member_types = getattr(sd, 'comptime_member_types', None) or {}
    type_ann = _as_str(member_types.get(name, '')).strip()
    if type_ann:
        actual = type_ann
    else:
        actual = _comptime_member_value_type(aliases.get(name))
    wheres = getattr(sd, 'comptime_member_wheres', None) or {}
    return actual, _as_str(wheres.get(name, '')).strip(), True


def _comptime_type_conforms(actual: str, required: str) -> bool:
    """Conservative: reject only a KNOWN non-conformance.

    A known scalar actual conforms to its own (materialised) scalar and to
    `AnyType`; against a required scalar it is a different scalar, so reject.
    A required trait/user type and an opaque actual are both outside the
    model, so accept.
    """
    a = _base_type_name(actual)
    r = _base_type_name(required)
    if not a or not r:
        return True
    if a == r or r == 'AnyType':
        return True
    accepted = _COMPTIME_MATERIALIZED.get(r)
    if accepted is None:
        return True
    if a in accepted:
        return True
    if a in _COMPTIME_KNOWN_SCALARS:
        return False
    return True


def _struct_where_text(sd):
    """The struct header's `where` clauses as one `and`-joined condition."""
    w = getattr(sd, 'where_clause', None)
    if w is None:
        return ''
    parts = []
    for clause in (w if isinstance(w, list) else [w]):
        if isinstance(clause, str):
            cond = clause
        else:
            cond, _msg = _split_where_message(clause)
        try:
            text = cond if isinstance(cond, str) else _expr_constraint_text(cond)
        except Exception:
            continue
        if text.strip():
            parts.append(text.strip())
    return ' and '.join(parts)


def _constraint_expr_children(node):
    """The sub-expressions of a `where` clause node this walker descends."""
    if isinstance(node, CallExpr):
        children = [node.func] + list(node.args or [])
        for kwarg in (node.kwargs or []):
            children.append(kwarg[1])
        return children
    if isinstance(node, BinaryOp):
        return [node.left, node.right]
    if isinstance(node, UnaryOp):
        return [node.operand]
    if isinstance(node, TupleExpr):
        return list(getattr(node, 'elements', None) or [])
    if isinstance(node, SubscriptExpr):
        return [node.obj, node.index]
    if isinstance(node, MemberExpr):
        return [node.obj]
    return []


def _constraint_has_opaque_call(expr):
    """True when the clause calls something the implication rules don't model.

    `conforms_to` is the one call `_constraint_implied_for_evidence` reasons
    about. Anything else (`some_predicate(Self.n)`, `Ts.all[...]()`) is
    undecidable by design, and evaluating it yields FALSE rather than unknown,
    so the caller must not turn that into a diagnostic.
    """
    if isinstance(expr, CallExpr):
        if not (isinstance(expr.func, IdentExpr)
                and expr.func.name == 'conforms_to'):
            return True
    for child in _constraint_expr_children(expr):
        if child is not None and _constraint_has_opaque_call(child):
            return True
    return False


def _comptime_member_errors(struct_defs, trait_defs):
    """Declaration-time comptime member requirement diagnostics (part 5)."""
    trait_by_name = {}
    for td in (trait_defs or []):
        if isinstance(td, TraitDef):
            trait_by_name[_as_str(getattr(td, 'name', ''))] = td
    if not trait_by_name:
        return []
    errors = []
    for sd in (struct_defs or []):
        if not isinstance(sd, StructDef):
            continue
        sline = getattr(sd, 'line', 0) or 0
        base_constraints = list(getattr(sd, 'base_constraints', []) or [])
        if not base_constraints:
            base_constraints = [(_as_str(b), '')
                                for b in (getattr(sd, 'bases', []) or [])]
        struct_where = _struct_where_text(sd)
        for bname, wtext in base_constraints:
            bbase, _ = _split_base_type_args(_as_str(bname))
            td = trait_by_name.get(bbase)
            if td is None:
                continue
            reqs = list(getattr(td, 'comptime_members', None) or [])
            if not reqs:
                continue
            # The member's clause only has to hold under the conformance
            # constraint: a struct listing `Trait where n >= 10`, or itself
            # constrained by `n >= 10`, proves a `Self.n >= 10` member clause.
            assumption = _as_str(wtext) if wtext is not None else ''
            if struct_where:
                assumption = (f"({assumption}) and ({struct_where})"
                              if assumption else struct_where)
            for req in reqs:
                try:
                    rname, rtype, _rwhere = req
                except Exception:
                    continue
                rname = _as_str(rname)
                rtype = _as_str(rtype).strip()
                atype, awhere, found = _comptime_member_effective_type(
                    sd, rname)
                if not found:
                    # Compiler-synthesised conformance member; nothing the
                    # struct declared can be judged wrong.
                    continue
                bad = not _comptime_type_conforms(atype, rtype)
                if not bad and awhere:
                    try:
                        bindings = _struct_targ_bindings('', sd, [])
                    except Exception:
                        bindings = {}
                    # A member clause is written against `Self`, the struct
                    # header clauses against the bare parameter name.
                    for k in list(getattr(sd, 'bracket_params', []) or []):
                        bindings.setdefault(f'Self.{k}', k)
                    for k in list(getattr(sd, 'type_param_names', []) or []):
                        bindings.setdefault(f'Self.{k}', k)
                    if not _constraint_has_opaque_call(
                            _parse_constraint_expr(awhere)):
                        bad = not _constraint_implied_for_evidence(
                            awhere, assumption, '', bindings)
                if bad:
                    msg = (f"'{_as_str(sd.name)}' does not implement all "
                           f"requirements for '{bbase}'\n"
                           f"note: comptime member '{rname}' type "
                           f"'{atype or '?'}' does not conform to trait's "
                           f"required type '{rtype or '?'}'")
                    tline = getattr(td, 'line', 0) or 0
                    if tline:
                        msg += f"\nnote: trait '{bbase}' declared here"
                    errors.append((sline, msg))
                    break
    return errors



def _iter_function_defs(stmts):
    for s in (stmts or []):
        if isinstance(s, FunctionDef):
            yield s
        elif isinstance(s, StructDef):
            for m in (getattr(s, 'methods', None) or []):
                if isinstance(m, FunctionDef):
                    yield m
        elif isinstance(s, TraitDef):
            for m in (getattr(s, 'methods', None) or []):
                if isinstance(m, FunctionDef):
                    yield m


def check_conditional_rp_origin(stmts: list, struct_defs: list) -> None:
    """Reject returning ref[x] tied to a conditionally-RegisterPassable arg."""
    cond_rp = {}
    for sd in (struct_defs or []):
        if isinstance(sd, StructDef) and _struct_is_conditionally_register_passable(sd):
            cond_rp[_as_str(getattr(sd, 'name', ''))] = sd
    if not cond_rp:
        return
    for fn in _iter_function_defs(stmts):
        origin = _as_str(getattr(fn, 'return_origin', '') or '')
        if not origin:
            continue
        # find parameter named origin
        param_type = None
        is_ref_param = False
        for pname, ptype in (getattr(fn, 'params', None) or []):
            if _as_str(pname) == origin:
                param_type = ptype
                conv = (getattr(fn, 'param_convs', None) or {}).get(pname)
                # a ref argument is exempt
                if _as_str(conv) == 'ref':
                    is_ref_param = True
                break
        if is_ref_param or param_type is None:
            continue
        base = _base_type_name(param_type)
        if base in cond_rp:
            raise RuntimeError(
                f"cannot return '{origin}'s origin, because it might expand to a "
                f"RegisterPassable type")


def _sd_decl_bindings(sd):
    """The struct's comptime aliases/constants, with no instantiation args.

    The declaration-time pre-pass has no module source or type arguments, so it
    is `_struct_targ_bindings` with neither: one reader of the aliases and
    comptime fields, not a second copy that can drift from it."""
    return _struct_targ_bindings('', sd, [])


def _check_decl_trait_methods(struct_defs, trait_defs):
    trait_map = {}
    for td in (trait_defs or []):
        if isinstance(td, TraitDef):
            trait_map[_as_str(getattr(td, 'name', ''))] = td
    struct_map = {}
    for sd in (struct_defs or []):
        if isinstance(sd, StructDef):
            struct_map[_as_str(getattr(sd, 'name', ''))] = sd
    errors = []
    for sd in (struct_defs or []):
        if not isinstance(sd, StructDef):
            continue
        sline = getattr(sd, 'line', 0) or 0
        base_constraints = list(getattr(sd, 'base_constraints', []) or [])
        if not base_constraints:
            base_constraints = [(_as_str(b), '') for b in (getattr(sd, 'bases', []) or [])]
        s_tparams = _sd_bracket_param_names(sd)
        bindings = _sd_decl_bindings(sd)
        by_name, base_method_names = _struct_effective_methods(sd, struct_map)
        for bname, wtext in base_constraints:
            bname_s = _as_str(bname)
            wtext_s = _as_str(wtext) if wtext is not None else ''
            if wtext_s:
                continue
            trait_base, trait_args = _split_base_type_args(bname_s)
            td = trait_map.get(trait_base)
            if td is None:
                continue
            # bind trait type params if any
            tbindings = dict(bindings)
            tbindings.setdefault('Self', _as_str(sd.name))
            try:
                tparams = [p[0] for p in (getattr(td, 'params', None) or []) if isinstance(p, (list, tuple)) and p]
                for i, tp in enumerate(tparams):
                    if i < len(trait_args):
                        tbindings.setdefault(tp, trait_args[i])
            except Exception:
                pass
            for kind, tname, detail in _trait_method_requirements(
                    td, _as_str(sd.name), by_name, s_tparams, tbindings,
                    module_src=None, assumption='', sd=sd,
                    check_override_evidence=False,
                    check_required_evidence=False):
                if tname in base_method_names:
                    # Supplied (possibly after substitution) by a base struct.
                    continue
                if kind == 'default' and detail:
                    errors.append((sline,
                        f"'{detail}' does not implement all requirements for '{trait_base}'"))
                else:
                    errors.append((sline,
                        f"'{_as_str(sd.name)}' does not implement all requirements for '{trait_base}'"))
                break
    return errors


def check_conformance_declarations(struct_defs: list, trait_defs: list) -> None:
    """Declaration-time checks for conditional trait conformance (parts 1, 4, 6)."""
    trait_bases = {}
    for td in (trait_defs or []):
        if isinstance(td, TraitDef):
            trait_bases[_as_str(getattr(td, 'name', ''))] = list(getattr(td, 'bases', []) or [])
    cache = {}
    errors = []
    for sd in (struct_defs or []):
        if not isinstance(sd, StructDef):
            continue
        sline = getattr(sd, 'line', 0) or 0
        base_constraints = list(getattr(sd, 'base_constraints', []) or [])
        if not base_constraints:
            # fall back to unconditional bases if field missing/empty
            base_constraints = [(_as_str(b), '') for b in (getattr(sd, 'bases', []) or [])]

        bc_map = {}
        for bname, wtext in base_constraints:
            bc_map[_as_str(bname)] = _as_str(wtext) if wtext is not None else ''

        # Conditional TrivialRegisterPassable not supported
        for bname, wtext in base_constraints:
            if _as_str(bname) == 'TrivialRegisterPassable' and _as_str(wtext):
                errors.append((sline,
                    "conditional conformance to 'TrivialRegisterPassable' is not supported"))
                break

        # Collect ancestor reachability by ancestor name
        by_ancestor = {}
        for bname, wtext in base_constraints:
            bname = _as_str(bname)
            wtext = _as_str(wtext) if wtext is not None else ''
            for anc, awhere, path in _ancestors_with_paths(bname, wtext, trait_bases, cache):
                by_ancestor.setdefault(anc, []).append((awhere, path, bname))

        # Diamond: ancestor reached through different conditional paths must be explicit
        for anc, entries in by_ancestor.items():
            where_groups = {}
            for aw, path, direct in entries:
                where_groups.setdefault(aw, []).append((path, direct))
            if len(where_groups) <= 1:
                continue
            if anc in bc_map:
                continue
            errors.append((sline,
                f"ancestor trait '{anc}' is reached via multiple inheritance paths "
                f"with different constraints; it must be explicitly listed in the "
                f"conformance list with the desired constraint"))
            break

        # DerivedDoesNotImplyAncestor / UnconditionalDerivedConditionalAncestor
        for bname, wtext in base_constraints:
            bname = _as_str(bname)
            wtext = _as_str(wtext) if wtext is not None else ''
            broke = False
            for anc in _trait_ancestor_closure(bname, trait_bases, cache):
                if anc not in bc_map:
                    continue
                anc_where = bc_map[anc]
                if not wtext and anc_where:
                    errors.append((sline,
                        f"constraint for '{bname}' does not imply constraint for "
                        f"ancestor trait '{anc}'; strengthen the derived constraint "
                        f"by adding the ancestor's constraint with 'and'"))
                    broke = True
                    break
                if wtext and anc_where and not _constraint_implies_text(wtext, anc_where, trait_bases, cache):
                    errors.append((sline,
                        f"constraint for '{bname}' does not imply constraint for "
                        f"ancestor trait '{anc}'; strengthen the derived constraint "
                        f"by adding the ancestor's constraint with 'and'"))
                    broke = True
                    break
            if broke:
                break

    # Comptime member requirements (part 5)
    errors.extend(_comptime_member_errors(struct_defs, trait_defs))
    # Part 6: declaration-time method/default checks for unconditional bases.
    errors.extend(_check_decl_trait_methods(struct_defs, trait_defs))
    if errors:
        line, msg = sorted(errors, key=lambda x: x[0])[0]
        raise RuntimeError(f"error: {msg}")


# ── Candidate selection under conditional conformance (part 3) ──────────


def _candidate_where_state(where_expr, assumption_text, module_src, bindings):
    """Classify one method candidate's where clause as PROVABLE, DISPROVED, or
    UNPROVABLE under the conformance `assumption_text`.

    `where_expr` is the parsed where_clause (None for unconditional). An
    unconditional candidate is PROVABLE. A clause disproved by the assumptions
    is DISPROVED; one implied/proved by them is PROVABLE; anything this
    checker cannot decide (including conditions it does not model) is
    UNPROVABLE rather than guessed."""
    if where_expr is None:
        return 'PROVABLE'
    try:
        mw = _expr_constraint_text(where_expr) if not isinstance(where_expr, str) else where_expr
    except Exception:
        mw = ''
    mw = _substitute_constraint_text(mw or '', bindings).strip()
    if not mw:
        return 'PROVABLE'
    asn = _substitute_constraint_text(assumption_text or '', bindings).strip()

    # DISPROVED: the negation of an assumption, directly or as an `and`
    # conjunct with a disproved conjunct.
    def _is_negation_of_assumption(expr_text, a_text):
        if not expr_text or not a_text:
            return False
        et = expr_text.replace(' ', '')
        at = a_text.replace(' ', '')
        # direct negations
        if et == f'not({at})' or et == f'(not({at}))':
            return True
        if et == f'notconforms_to' + at[len('conforms_to'):] if at.startswith('conforms_to') else False:
            pass
        # parse-based: not <atom-equal-to-assumption>
        try:
            e = _parse_constraint_expr(expr_text)
            a = _parse_constraint_expr(a_text)
            if e is not None and a is not None:
                if isinstance(e, UnaryOp) and getattr(e, 'op', None) == 'not':
                    if _expr_constraint_text(e.operand).replace(' ', '') == _expr_constraint_text(a).replace(' ', ''):
                        return True
                # and with a disproved conjunct
                if isinstance(e, BinaryOp) and getattr(e, 'op', None) == 'and':
                    ltxt = _expr_constraint_text(e.left)
                    rtxt = _expr_constraint_text(e.right)
                    if _is_negation_of_assumption(ltxt, a_text) or _is_negation_of_assumption(rtxt, a_text):
                        return True
        except Exception:
            pass
        return False

    if asn and _is_negation_of_assumption(mw, asn):
        return 'DISPROVED'
    # also check against each assumption atom
    if asn:
        try:
            a_atoms = _constraint_atoms(_parse_constraint_expr(asn))
            if a_atoms is not None:
                stack = [a_atoms]
                flat = []
                while stack:
                    cur = stack.pop()
                    if cur is None:
                        continue
                    if cur[0] == 'and':
                        stack.append(cur[1]); stack.append(cur[2])
                    else:
                        flat.append(cur)
                for aa in flat:
                    # only simple conforms atoms as text assumptions matter most
                    try:
                        atxt = ''
                        # reconstruct text roughly not needed; compare parsed forms
                        e = _parse_constraint_expr(mw)
                        # direct not of this atom
                        if isinstance(e, UnaryOp) and getattr(e, 'op', None) == 'not':
                            inner = _constraint_atoms(_parse_constraint_expr(_expr_constraint_text(e.operand)))
                            if inner is not None and _atom_implies(inner, aa, _where_conformance_bases(module_src), {}) and _atom_implies(aa, inner, _where_conformance_bases(module_src), {}):
                                return 'DISPROVED'
                        if isinstance(e, BinaryOp) and getattr(e, 'op', None) == 'and':
                            for side in (e.left, e.right):
                                stxt = _expr_constraint_text(side)
                                if _is_negation_of_assumption(stxt, asn):
                                    return 'DISPROVED'
                    except Exception:
                        pass
        except Exception:
            pass

    # PROVABLE: implied by assumption via part 1/2 implication rules.
    try:
        trait_bases, cache = _where_conformance_bases(module_src), {}
        # strict-style atom implication first when possible
        mw_atoms = _constraint_atoms(_parse_constraint_expr(mw))
        a_atoms = _constraint_atoms(_parse_constraint_expr(asn)) if asn else None
        if mw_atoms is not None and a_atoms is not None:
            if _atom_implied_by_assumptions(mw_atoms, _flatten_and_assumptions(a_atoms), trait_bases, cache):
                return 'PROVABLE'
        elif mw_atoms is not None and not asn:
            # no assumptions: only provable if tautologically true (rare)
            pass
        # fall back to text/evidence implication
        if _constraint_implied_for_evidence(mw, asn, module_src, bindings, strict=False):
            # But _constraint_implied_for_evidence is conservative (unknown->True).
            # Distinguish provable from unknown by trying decidable checks.
            # If it parses and evaluates to true under assumptions, provable.
            cpred = _where_conforms_to_pred(module_src, bindings)
            try:
                st = eval_const_bool_state(Parser(py_tokenize(mw))._parse_expr(0), _where_bindings(bindings), conforms_to_pred=cpred)
                if st == CONST_TRUE:
                    return 'PROVABLE'
            except Exception:
                pass
            # atom implication path above would have caught many; check text implies
            if asn and _constraint_implies_text(asn, mw, trait_bases, cache):
                return 'PROVABLE'
            if asn and mw.replace(' ', '') == asn.replace(' ', ''):
                return 'PROVABLE'
            # If assumption implies via conforms_to atoms explicitly
            if asn and mw_atoms is not None and a_atoms is not None:
                return 'PROVABLE' if _atom_implied_by_assumptions(mw_atoms, _flatten_and_assumptions(a_atoms), trait_bases, cache) else 'UNPROVABLE'
            # no positive proof
            return 'UNPROVABLE'
        else:
            # implied-for-evidence says False in strict cases? check for provable false
            cpred = _where_conforms_to_pred(module_src, bindings)
            try:
                st = eval_const_bool_state(Parser(py_tokenize(mw))._parse_expr(0), _where_bindings(bindings), conforms_to_pred=cpred)
                if st == CONST_FALSE:
                    return 'DISPROVED'
            except Exception:
                pass
            return 'UNPROVABLE'
    except Exception:
        return 'UNPROVABLE'


def _flatten_and_assumptions(a_atoms):
    assumptions = []
    stack = [a_atoms]
    while stack:
        cur = stack.pop()
        if cur is None:
            continue
        if cur[0] == 'and':
            stack.append(cur[1]); stack.append(cur[2])
        else:
            assumptions.append(cur)
    return assumptions


def check_conditional_conformance_candidates(struct_defs: list, trait_defs: list,
                                             module_src: str = '') -> None:
    """Declaration-time candidate selection for conditional trait conformance
    (part 3)."""
    trait_by_name = {}
    for td in (trait_defs or []):
        if isinstance(td, TraitDef):
            trait_by_name[_as_str(getattr(td, 'name', ''))] = td
    if not trait_by_name:
        return

    for sd in (struct_defs or []):
        if not isinstance(sd, StructDef):
            continue
        sline = getattr(sd, 'line', 0) or 0
        bc_items = list(getattr(sd, 'base_constraints', None) or
                        [(_as_str(b), '') for b in (getattr(sd, 'bases', None) or [])])
        # bindings for struct params/self members in where texts
        try:
            bindings = _struct_targ_bindings('', sd, [])
        except Exception:
            bindings = {}
        # also bind Self.T names as bare T for generic params
        for k in list(getattr(sd, 'bracket_params', []) or []):
            bindings.setdefault(f'Self.{k}', k)
        for k in list(getattr(sd, 'type_param_names', []) or []):
            bindings.setdefault(f'Self.{k}', k)

        # index methods by (name, arity) and also collect full sigs
        methods = list(getattr(sd, 'methods', None) or [])

        for bname, wtext in bc_items:
            bbase, _ = _split_base_type_args(_as_str(bname))
            td = trait_by_name.get(bbase)
            if td is None:
                continue
            assumption_base = _as_str(wtext) if wtext is not None else ''
            # Part 3: candidate selection under conditional conformance. Only
            # apply when the conformance itself carries a where clause; part 2
            # handles unconditional conformance evidence at use sites.
            if not assumption_base.strip():
                continue
            assumption = assumption_base
            # Struct parameter bounds and struct-level where clauses constrain
            # every valid instantiation, so they count as assumptions for
            # declaration-time candidate selection.
            extra_assumptions = []
            try:
                s_w = getattr(sd, 'where_clause', None)
                if s_w is not None:
                    s_wt = _expr_constraint_text(s_w) if not isinstance(s_w, str) else s_w
                    if s_wt:
                        extra_assumptions.append(s_wt)
            except Exception:
                pass
            try:
                if module_src:
                    stmpl = extract_struct_source(module_src, _as_str(sd.name))
                    if stmpl:
                        sbounds = parse_bounds(stmpl)
                        for pn, pb in (sbounds or {}).items():
                            if pb:
                                # treat trait bounds as conforms_to facts
                                for bpart in [x.strip() for x in str(pb).replace('&', ',').split(',') if x.strip()]:
                                    if re.match(r'^[A-Za-z_]\w*(\[.*\])?$', bpart):
                                        extra_assumptions.append(f"conforms_to({pn}, {bpart})")
            except Exception:
                pass
            if extra_assumptions:
                all_assn = [assumption] if assumption else []
                all_assn.extend(extra_assumptions)
                assumption = ' and '.join(f'({a})' for a in all_assn if a)
            required = [_method_sig(m) for m in (getattr(td, 'methods', None) or [])]
            for tname, ptypes, ret in required:
                # candidates: every struct method of that name with matching arity/signature
                cands = []
                for m in methods:
                    if getattr(m, 'name', None) != tname:
                        continue
                    ms = _method_sig(m)
                    # match by signature (name, param types, ret) like part 2
                    if ms[1] != ptypes or ms[2] != ret:
                        continue
                    cands.append(m)
                if not cands:
                    # missing method handled elsewhere; no candidate selection error
                    continue
                states = []
                for m in cands:
                    st = _candidate_where_state(getattr(m, 'where_clause', None), assumption, '', bindings)
                    states.append((st, m))
                # Selection rule
                provable = [(st, m) for st, m in states if st == 'PROVABLE']
                unprovable = [(st, m) for st, m in states if st == 'UNPROVABLE']
                disproved = [(st, m) for st, m in states if st == 'DISPROVED']
                if unprovable:
                    # blocks selection even if another is provable
                    raise RuntimeError(
                        f"error: '{_as_str(sd.name)}' does not implement all requirements for '{bbase}'")
                if len(provable) > 1:
                    msg = (f"error: '{_as_str(sd.name)}' does not implement all requirements for '{bbase}'")
                    for _, m in provable:
                        mline = getattr(m, 'line', 0) or 0
                        note = f"\nnote: ambiguous use of '{tname}'"
                        if mline:
                            # keep note text exact as required; location may be appended if style allows
                            pass
                        msg += note
                    raise RuntimeError(msg)
                if len(provable) == 0:
                    msg = (f"error: '{_as_str(sd.name)}' does not implement all requirements for '{bbase}'")
                    # note lists the candidate with its clause (DisprovedWithWhereNot)
                    for _, m in states:
                        w = getattr(m, 'where_clause', None)
                        if w is not None:
                            try:
                                wtxt = _expr_constraint_text(w) if not isinstance(w, str) else w
                            except Exception:
                                wtxt = ''
                            if wtxt:
                                msg += f"\nnote: candidate: {tname} where {wtxt}"
                            else:
                                msg += f"\nnote: candidate: {tname}"
                        else:
                            msg += f"\nnote: candidate: {tname}"
                    raise RuntimeError(msg)
                # exactly one provable, all others disproved => satisfied
                continue


# ── Copy/move synthesis under conditional conformance (part 4) ──────────

def _sd_base_constraints_map(sd):
    bc = list(getattr(sd, 'base_constraints', []) or [])
    if not bc:
        bc = [(_as_str(b), '') for b in (getattr(sd, 'bases', []) or [])]
    out = {}
    for bname, wtext in bc:
        out[_as_str(bname)] = _as_str(wtext) if wtext is not None else ''
    return out


def _sd_bracket_param_names(sd):
    names = []
    # Prefer explicit type parameter name lists when present.
    for attr in ('type_param_names', 'bracket_params'):
        vals = getattr(sd, attr, None) or []
        if isinstance(vals, list):
            for v in vals:
                if isinstance(v, (tuple, list)) and v:
                    n = _as_str(v[0]).lstrip('*')
                else:
                    n = _as_str(v).lstrip('*')
                if n and n not in names:
                    names.append(n)
    for bt in (getattr(sd, 'bracket_types', []) or []):
        if isinstance(bt, (tuple, list)) and bt:
            n = _as_str(bt[0]).lstrip('*')
            if n and n not in names:
                names.append(n)
    return names


def _ann_to_str(ann):
    if ann is None:
        return ''
    if isinstance(ann, str):
        return ann.strip()
    if isinstance(ann, IdentExpr):
        return _as_str(getattr(ann, 'name', '')).strip()
    # Best-effort: some AST nodes stringify reasonably.
    return _as_str(ann).strip()


def _split_top_level_type_args(text):
    s = (text or '').strip()
    if not s.startswith('[') or not s.endswith(']'):
        return None
    inner = s[1:-1]
    parts = []
    depth = 0
    cur = []
    for ch in inner:
        if ch in '([{<':
            depth += 1
            cur.append(ch)
        elif ch in ')]}>':
            depth -= 1
            cur.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur or inner.strip() == '':
        tail = ''.join(cur).strip()
        if tail or parts:
            parts.append(tail)
    return parts


def _parse_type_app(text):
    s = _ann_to_str(text)
    if not s:
        return '', []
    i = s.find('[')
    if i < 0 or not s.endswith(']'):
        return s, []
    base = s[:i].strip()
    args = _split_top_level_type_args(s[i:])
    if args is None:
        return s, []
    return base, args


def _subst_constraint_text(text, subs):
    if not text:
        return text
    # Replace longer keys first to avoid prefix collisions.
    for k in sorted(subs.keys(), key=len, reverse=True):
        v = subs[k]
        text = re.sub(rf'\b{re.escape(k)}\b', v, text)
    return text


def _conforms_atom(tname, trait):
    return ('conforms', tname, trait)


def _is_copyable_trait(trait):
    return _as_str(trait) in ('Copyable',)


def _is_movable_trait(trait):
    return _as_str(trait) in ('Movable',)


def _atom_implied_by_assumptions(atom, assumptions, trait_bases, cache):
    """Whether `atom` is implied by `assumptions` (all assumed true)."""
    if atom is None:
        return False
    ak = atom[0]
    if ak == 'and':
        return (_atom_implied_by_assumptions(atom[1], assumptions, trait_bases, cache)
                and _atom_implied_by_assumptions(atom[2], assumptions, trait_bases, cache))
    if ak == 'or':
        # atom implied if either disjunct implied? no: (x or y) as a goal is implied
        # if x implied or y implied.
        return (_atom_implied_by_assumptions(atom[1], assumptions, trait_bases, cache)
                or _atom_implied_by_assumptions(atom[2], assumptions, trait_bases, cache))
    if ak == 'conforms':
        for a in assumptions:
            if _atom_implies(a, atom, trait_bases, cache):
                return True
        return False
    if ak == 'not':
        # implied if assumptions prove the negation: e.g. assume not X.
        for a in assumptions:
            if _atom_implies(a, atom, trait_bases, cache):
                return True
        # or if inner is disproved? conservative: only direct implication.
        return False
    return False


def _text_implied_by_text(goal_text, assume_text, trait_bases, cache):
    if not goal_text:
        return True
    # Treat empty/absent assumption as unconditional (no assumptions) only when
    # goal is also empty; otherwise cannot prove from nothing.
    g = _constraint_atoms(_parse_constraint_expr(goal_text))
    a = _constraint_atoms(_parse_constraint_expr(assume_text)) if assume_text else None
    if g is None:
        # Unknown goal: conservative accept.
        return True
    if a is None:
        if assume_text:
            # Unparseable assumption: conservative accept.
            return True
        assumptions = []
    else:
        # Flatten top-level ands into assumptions.
        assumptions = []
        stack = [a]
        while stack:
            cur = stack.pop()
            if cur is None:
                continue
            if cur[0] == 'and':
                stack.append(cur[1])
                stack.append(cur[2])
            else:
                assumptions.append(cur)
    return _atom_implied_by_assumptions(g, assumptions, trait_bases, cache)


def _struct_field_defs(sd):
    out = []
    for f in (getattr(sd, 'fields', None) or []):
        if not hasattr(f, 'name'):
            continue
        name = _as_str(getattr(f, 'name', ''))
        if not name or ',' in name:
            continue
        t = _ann_to_str(getattr(f, 'type_ann', None))
        if not t:
            continue
        line = getattr(f, 'line', 0) or getattr(sd, 'line', 0) or 0
        out.append((name, t, line))
    return out


def _field_copy_move_problem(enclosing, fname, ftype_text, want_trait, struct_map, trait_bases, cache):
    """Return (problem, reason_kind) or None if ok/unknown-accept.

    want_trait: 'Copyable' or 'Movable'.
    """
    # Resolve field type
    base, targs = _parse_type_app(ftype_text)
    if not base:
        return None
    enc_params = set(_sd_bracket_param_names(enclosing))
    enc_bc = _sd_base_constraints_map(enclosing)
    enc_assume = enc_bc.get(want_trait, '')
    # If enclosing doesn't declare this trait, synthesis check not applicable.
    if want_trait not in enc_bc:
        return None

    # If base is a type parameter of enclosing struct
    if base in enc_params and not targs:
        goal = f"conforms_to({base}, {want_trait})"
        if _text_implied_by_text(goal, enc_assume, trait_bases, cache):
            return None
        # Not provable: for synthesis, an unprovable requirement blocks.
        # But be careful not to invent diagnostics for genuinely unknown cases
        # outside scope. For type params, this is the OR/multi-field class.
        return ('param', goal)

    fdef = struct_map.get(base)
    if fdef is None:
        # Unknown/imported type: accept.
        return None
    f_bc = _sd_base_constraints_map(fdef)
    if want_trait not in f_bc:
        # Field type has no Copyable/Movable conformance at all: out of scope.
        return None
    f_need = f_bc.get(want_trait, '')
    if not f_need:
        # Field type's conformance is unconditional: fine.
        return None

    # Field type has conditional conformance. Determine if enclosing implies it
    # for this declared field instantiation.
    fparams = _sd_bracket_param_names(fdef)
    needed = f_need

    # Variadic pack: a single type parameter used as `P.all_conforms_to[Trait]()`
    # applies to all supplied type arguments. Expand before substitution.
    _expanded_pack = False
    if targs and fparams:
        # Try any single param name as pack if condition has all_conforms_to.
        for p in fparams:
            m = re.search(rf'\b{re.escape(p)}\.all_conforms_to\[([A-Za-z_]\w*)\]\s*\(\s*\)', f_need)
            if m and (len(fparams) == 1 or len(targs) != len(fparams)):
                tr = m.group(1)
                parts = [f"conforms_to({a.strip()}, {tr})" for a in targs if _as_str(a).strip()]
                if parts:
                    needed = ' and '.join(f'({p2})' for p2 in parts)
                    _expanded_pack = True
                break

    if not _expanded_pack:
        subs = {}
        if targs and fparams:
            for i, p in enumerate(fparams):
                if i < len(targs):
                    subs[p] = targs[i]
        needed = _subst_constraint_text(f_need, subs) if subs else f_need

    # If needed text contains unknown constructs, be conservative accept.
    if 'all_conforms_to' in needed or 'each ' in needed:
        return None

    # Determine if needed is implied by enclosing assumptions for want_trait.
    # Also treat enclosing unconditional (empty assume) as "no assumptions".
    # OR-gated enclosing constraint is not definite enough: for synthesis we need
    # the requirement provable; _text_implied_by_text treats unparseable/empty
    # appropriately, but OR in assumption means not all disjuncts hold.
    # Our _text_implied_by_text checks goal implied by assumptions (flattened ands);
    # an assumption that is itself an OR does not imply its disjuncts, which is correct.
    if _text_implied_by_text(needed, enc_assume, trait_bases, cache):
        return None

    # Not implied. But "genuinely non-copyable field type (no Copyable conformance at all)
    # is out of scope..." - we already filtered that. A conditional conformance that can't
    # be proven satisfied is a synthesis problem.
    return ('cond', needed)


def check_copy_move_synthesis(struct_defs: list, trait_defs: list) -> None:
    """Declaration-time synthesized copy/move constructor diagnostics (part 4)."""
    trait_bases = {}
    for td in (trait_defs or []):
        if isinstance(td, TraitDef):
            trait_bases[_as_str(getattr(td, 'name', ''))] = list(getattr(td, 'bases', []) or [])
    struct_map = {}
    for sd in (struct_defs or []):
        if isinstance(sd, StructDef):
            struct_map[_as_str(getattr(sd, 'name', ''))] = sd
    cache = {}
    errors = []

    for sd in (struct_defs or []):
        if not isinstance(sd, StructDef):
            continue
        bc = _sd_base_constraints_map(sd)
        for want_trait, kind, msg_tail in (
            ('Copyable', 'copy', "has non-copyable type"),
            ('Movable', 'move', "has non-movable and non-implicitly-copyable type"),
        ):
            if want_trait not in bc:
                continue
            for fname, ftype, fline in _struct_field_defs(sd):
                prob = _field_copy_move_problem(sd, fname, ftype, want_trait, struct_map, trait_bases, cache)
                if prob is None:
                    continue
                errors.append((fline or getattr(sd, 'line', 0) or 0,
                    f"cannot synthesize {kind} constructor because field '{fname}' {msg_tail}"))
                # one error per struct/trait is enough? modular shows per field; but
                # report first deterministically.
                break
            if errors:
                break
        if errors:
            break

    if errors:
        line, msg = sorted(errors, key=lambda x: x[0])[0]
        raise RuntimeError(f"error: {msg}")


def _split_where_message(expr):
    """`(cond, "message")` -> (cond, message); any other clause -> (expr, None)."""
    if (isinstance(expr, TupleExpr) and len(expr.elements) == 2
            and isinstance(expr.elements[1], StringLiteral)):
        return expr.elements[0], expr.elements[1].value
    return expr, None


def _where_bindings(targs: dict) -> dict:
    """The comptime bindings a clause folds against: a concrete integer, float,
    or Bool type argument. Any other argument is left out, so a clause over it
    is undecided rather than wrong."""
    bindings = {}
    for name, conc in targs.items():
        text = str(conc).strip()
        if re.fullmatch(r'-?\d+', text):
            bindings[name] = int(text)
        elif re.fullmatch(r'-?\d+\.\d+([eE][-+]?\d+)?', text):
            bindings[name] = float(text)
        elif text in ('True', 'False'):
            bindings[name] = (text == 'True')
    return bindings


def _module_alias_bindings(module_src: str) -> dict:
    """Fold top-level `alias NAME = <literal>` bindings from module text.

    The parser records `alias` as a no-op ExprStmt and the binding as an
    ordinary AssignStmt, so the AST cannot distinguish a module alias from a
    module-level assignment. Scan the source for `alias NAME = <literal>`
    lines instead and fold the literal with the shared constant folder. The
    last binding for a repeated name wins; anything that does not fold stays
    out so the clause remains undecided rather than wrong."""
    bindings = {}
    if not module_src:
        return bindings
    for line in module_src.splitlines():
        m = re.match(r'^alias\s+([A-Za-z_]\w*)\s*=\s*(.+)$', line)
        if not m:
            continue
        name, rhs = m.group(1), m.group(2).strip()
        try:
            node = Parser(py_tokenize(rhs))._parse_expr(0)
            val = eval_const(node, {})
        except Exception:
            val = None
        if isinstance(val, (bool, int, float, str)):
            bindings[name] = val
    return bindings


def is_downcast_witness_diagnostic(exc) -> bool:
    """True for the user diagnostic `rebind[downcast[T, Trait]](x)` raises when
    the concrete `T` has no witness table for `Trait` (emit_calls). It is a fact
    about the program, so an instantiation site re-raises it rather than
    treating the failed elaboration as a capability gap."""
    if not isinstance(exc, RuntimeError):
        return False
    msg = str(exc)
    return ('function instantiation failed' in msg
            and 'does not have witness table for trait' in msg)


def declaring_module_name(gen, module_src):
    """The module name a caller can attest to for `module_src`, for naming
    the declarations inside it in a diagnostic: the caller's own module when
    `module_src` is the caller's own source text, else None (the caller cannot
    name a template imported from elsewhere, so the diagnostic falls back to
    the instantiation's file name)."""
    if module_src is None or module_src != getattr(gen, '_source_text', None):
        return None
    name = getattr(gen, '_module_name', None) or ''
    if not name:
        fnm = getattr(gen, '_current_filename', '') or ''
        name = os.path.splitext(os.path.basename(fnm))[0] if fnm else ''
    return name or None


def _where_conformance_bases(module_src: str) -> dict:
    """Declared struct/trait bases from module_src for conforms_to folding."""
    bases = {}
    try:
        stmts = parsed_source(textwrap.dedent(module_src or ''))
    except Exception:
        stmts = []
    for s in stmts:
        if isinstance(s, (StructDef, TraitDef)):
            name = getattr(s, 'name', None)
            if isinstance(name, str):
                bases[name] = list(getattr(s, 'bases', None) or [])
    # TraitDef AST nodes do not currently carry parent traits; extract them from
    # source text so trait-to-trait conformance is visible.
    try:
        src = module_src or ''
        for m in re.finditer(r'^\s*trait\s+([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*\(([^)]*)\)\s*:', src, re.MULTILINE):
            name = m.group(1)
            bstr = m.group(3) or ''
            blist = []
            for part in bstr.split(','):
                part = part.strip()
                if not part:
                    continue
                b = part.split('[')[0].split('.')[-1].strip()
                if b and re.match(r'^[A-Za-z_]\w*$', b):
                    blist.append(b)
            if blist or name not in bases:
                bases[name] = blist
        for m in re.finditer(r'^\s*trait\s+([A-Za-z_]\w*)\b', src, re.MULTILINE):
            bases.setdefault(m.group(1), [])
    except Exception:
        pass
    return bases


def _where_conforms_to_pred(module_src: str, targs: dict):
    bases = _where_conformance_bases(module_src)
    # No early None for an empty map: `conforms_to` answers the
    # builtin-scalar questions (and `Scalar[...]`/`SIMD[...]`) from its own
    # tables before it consults the map, so a module that declares nothing
    # can still fold `conforms_to(Int, TrivialRegisterPassable)`. Every
    # other question over an empty map stays undecided (None per atom),
    # exactly as a missing predicate read.
    def _resolve_name(n):
        # Map a generic parameter name to its concrete type arg when known.
        if isinstance(n, str) and n in targs:
            c = str(targs[n]).strip()
            # Strip the bracketed argument list FIRST, then any qualifier:
            # `Scalar[DType.int8]` split on '.' first yields `int8]`, a name
            # no declaration answers for, so every conformance question
            # about a bracketed dotted type stayed undecidable.
            c = c.split('[', 1)[0]
            c = c.split('.')[-1]
            return c
        return n
    def pred(tname, trname):
        return conforms_to(_resolve_name(tname), _resolve_name(trname), bases)
    return pred


def _first_struct_def(src: str):
    """The first `StructDef` statement of `src` (dedented parse), or None
    when the text does not parse or declares no struct."""
    try:
        stmts = Parser(py_tokenize(textwrap.dedent(src or ''))).parse_module()
    except Exception:
        return None
    for s in stmts or []:
        if isinstance(s, StructDef):
            return s
    return None


def _disproved_struct_method_indexes(tmpl: str, targs: dict, module_src: str) -> list:
    """Indexes into the template struct's `methods` whose `where` clause is
    DISPROVED for `targs`, evaluated on the MONOMORPHIZED text (so `Self.T`
    and `Self.mut` read as their concrete spellings, exactly as the
    instance TU will see them) with the instance bindings: module aliases,
    the concrete Bool/int type arguments, the struct's own foldable
    `comptime` aliases, and the module's conformance predicate. A clause
    that folds FALSE for any conjunct disproves its method; a TRUE or
    UNDECIDED clause keeps it, byte for byte as before — undecided is not
    evidence, and dropping on it would silently unname live methods.
    Conservative throughout: any parse/shape surprise (a method count the
    monomorphized text does not preserve, an alias that does not fold)
    leaves that method registered."""
    sd_t = _first_struct_def(tmpl)
    if sd_t is None:
        return []
    methods_t = list(getattr(sd_t, 'methods', None) or [])
    if not any(getattr(m, 'where_clause', None) is not None for m in methods_t):
        return []
    try:
        _mangled, concrete = mm.monomorphize_source(tmpl, targs or {})
    except Exception:
        return []
    sd_c = _first_struct_def(concrete)
    if sd_c is None:
        return []
    # `Self.<alias>` reads as the bare alias in the clauses the folder
    # can resolve (a MemberExpr over `Self` folds to nothing); the
    # alias's own folded value, when it has one, is bound below.
    _aliases = getattr(sd_c, 'comptime_aliases', None) or {}
    _eval_src = concrete
    for _an in _aliases:
        if isinstance(_an, str):
            _eval_src = re.sub(rf'\bSelf\.{re.escape(_an)}\b', _an, _eval_src)
    sd_e = _first_struct_def(_eval_src)
    if sd_e is None:
        return []
    methods_e = list(getattr(sd_e, 'methods', None) or [])
    if len(methods_e) != len(methods_t):
        return []
    bindings = _module_alias_bindings(module_src)
    bindings.update(_where_bindings(targs or {}))
    for _an, _av in _aliases.items():
        if not isinstance(_an, str):
            continue
        try:
            _val = eval_const(_av, bindings)
        except Exception:
            _val = None
        if isinstance(_val, (bool, int, float, str)):
            bindings[_an] = _val
    _cpred = _where_conforms_to_pred(module_src, targs or {})
    _out = []
    for _i, _m in enumerate(methods_e):
        _w = getattr(_m, 'where_clause', None)
        if _w is None:
            continue
        _clauses = list(_w) if isinstance(_w, list) else [_w]
        for _item in _clauses:
            _cond, _msg = _split_where_message(_item)
            try:
                _st = eval_const_bool_state(_cond, bindings,
                                            conforms_to_pred=_cpred)
            except Exception:
                _st = CONST_TRUE
            if _st == CONST_FALSE:
                _out.append(_i)
                break
    return _out


def _drop_disproved_struct_methods(tmpl: str, targs: dict, module_src: str) -> str:
    """`tmpl` with every method whose `where` clause is disproved for
    `targs` removed (see `_disproved_struct_method_indexes`), or `tmpl`
    unchanged when nothing is disproved or the removal cannot be proven
    faithful. The removal matters beyond registration: the instance object
    is compiled from this template, so a disproved method merely left
    unregistered would still be DEFINED by the object and its body's
    undecided `conforms_to(...)` would still reference the undefined
    `_conforms_to` symbol at link time (`Span.fill` on a
    `Span[Scalar[DType.int8], _]` instance). Spans come from the parser's
    own line numbers (`FunctionDef.line` is the first decorator line, else
    the `def` line) to the next member at no greater indent, and the
    filtered text is re-parsed and method-counted before it is returned —
    any mismatch keeps the original template."""
    _bad = _disproved_struct_method_indexes(tmpl, targs, module_src)
    if not _bad:
        return tmpl
    sd_t = _first_struct_def(tmpl)
    if sd_t is None:
        return tmpl
    methods_t = list(getattr(sd_t, 'methods', None) or [])
    _lines = (tmpl or '').splitlines()
    _spans = []
    for _i in _bad:
        _m = methods_t[_i]
        _name = getattr(_m, 'name', None)
        _line = getattr(_m, 'line', None)
        if not isinstance(_name, str) or not isinstance(_line, int):
            return tmpl
        if _line < 1 or _line > len(_lines):
            return tmpl
        _start = _line - 1
        _first = _lines[_start]
        _indent = len(_first) - len(_first.lstrip())
        # A `def` line (not a decorator line) may still have plain
        # single-line decorators stacked above it.
        if not _first.strip().startswith('@'):
            _j = _start - 1
            while _j >= 0:
                _pl = _lines[_j]
                _pindent = len(_pl) - len(_pl.lstrip())
                if _pindent == _indent and _pl.strip().startswith('@'):
                    _start = _j
                    _j -= 1
                else:
                    break
        # The span must contain this method's own `def`.
        _found = False
        for _k in range(_start, len(_lines)):
            _lk = _lines[_k]
            if re.match(r'\s*(?:async\s+)?def\s+' + re.escape(_name) + r'\b', _lk):
                _found = True
                break
            _kindent = len(_lk) - len(_lk.lstrip())
            if _k > _start and _lk.strip() and _kindent <= _indent:
                break
        if not _found:
            return tmpl
        _end = len(_lines)
        for _k in range(_line, len(_lines)):
            _lk = _lines[_k]
            if not _lk.strip():
                continue
            if len(_lk) - len(_lk.lstrip()) <= _indent:
                _end = _k
                break
        _spans.append((_start, _end))
    _keep = []
    _drop_set = set()
    for _s, _e in _spans:
        for _k in range(_s, _e):
            _drop_set.add(_k)
    for _k, _ln in enumerate(_lines):
        if _k not in _drop_set:
            _keep.append(_ln)
    _new = '\n'.join(_keep)
    if (tmpl or '').endswith('\n'):
        _new += '\n'
    sd_new = _first_struct_def(_new)
    if sd_new is None:
        return tmpl
    if len(list(getattr(sd_new, 'methods', None) or [])) != len(methods_t) - len(_bad):
        return tmpl
    return _new


def check_where_clauses(module_src: str, template_src: str, targs: dict) -> None:
    """Enforce the template's `where` clauses for the concrete `targs`.

    Each clause is folded by the shared constant folder
    (mojo.middle.comptime.eval_const_bool_state): a provably false clause raises
    ConformanceError with its message, or its source when it has none. A true
    clause passes. An undecided clause (a name the folder cannot resolve, such
    as a comptime assert proved elsewhere in the body) is accepted as before.
    The regex checks for `T.is_floating_point()` / `is_integral()` / `T == U`
    only run for a template the parser cannot read or whose clause the folder
    could not decide, so DType predicates keep their existing result."""
    clauses = _template_where_clauses(template_src)
    undecided = clauses is None
    if clauses:
        src_texts = _header_where_texts(template_src)
        bindings = _module_alias_bindings(module_src)
        bindings.update(_where_bindings(targs))
        _cpred = _where_conforms_to_pred(module_src, targs)
        for i, item in enumerate(clauses):
            cond, msg = _split_where_message(item)
            state = eval_const_bool_state(cond, bindings, conforms_to_pred=_cpred)
            if state == CONST_FALSE:
                if msg is not None:
                    raise WhereConformanceError(msg)
                text = (src_texts[i] if len(src_texts) == len(clauses)
                        else ' and '.join(src_texts))
                raise WhereConformanceError(f"requirement '{text}' is not satisfied")
            if state != CONST_TRUE:
                undecided = True
    if undecided:
        _check_where_text_predicates(template_src, targs)


def _check_where_text_predicates(template_src: str, targs: dict):
    """The DType / type-equality where checks, by regex over the clause text."""
    for m in re.finditer(r'where\s+(.+?)(?::|\n|$)', template_src):
        clause = m.group(1).strip()
        # Check for X.is_floating_point()
        for mp in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\.is_floating_point\s*\(\s*\)', clause):
            pname = mp.group(1)
            if pname in targs:
                conc = targs[pname]
                if not _is_float_dtype(conc):
                    raise ConformanceError(
                        f"type '{conc}' does not satisfy constraint "
                        f"'{clause}' (required by parameter '{pname}')")
        # Check for X.is_integral()
        for mp in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\.is_integral\s*\(\s*\)', clause):
            pname = mp.group(1)
            if pname in targs:
                conc = targs[pname]
                if _is_float_dtype(conc):
                    raise ConformanceError(
                        f"type '{conc}' does not satisfy constraint "
                        f"'{clause}' (required by parameter '{pname}')")
        # Check for X.is_signed()/is_unsigned() etc if needed
        # Check for X == Y (type-equality constraint, e.g. `where T == Int`)
        for mp in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\s*==\s*([A-Za-z_][A-Za-z0-9_]*)', clause):
            pname, other = mp.group(1), mp.group(2)
            if pname in targs:
                conc = targs[pname].split('.')[-1].strip()
                if conc != other:
                    raise ConformanceError(
                        f"type '{targs[pname]}' does not satisfy constraint "
                        f"'{clause}' (required by parameter '{pname}')")


def check_bounds(module_src: str, template_src: str, targs: dict):
    """Verify each concrete type arg satisfies its parameter's trait bound.
    Raises ConformanceError (a clear compile error) on the first violation."""
    bounds = parse_bounds(template_src)
    for pname, conc in targs.items():
        bound = bounds.get(pname)
        if not bound:
            continue
        ok, missing = check_conformance(module_src, conc, bound)
        if not ok:
            why = '; '.join(missing)
            raise ConformanceError(
                f"type '{conc}' does not conform to trait '{bound}' "
                f"(required by parameter '{pname}'): {why}")
    # Also check where clause constraints
    try:
        check_where_clauses(module_src, template_src, targs)
    except ConformanceError:
        raise
    except Exception:
        pass


def _struct_conformance_conditions(struct_src, name):
    """{trait: condition-or-None} from a struct's `(...)` base list.

    `Copyable where conforms_to(T, Copyable), Movable` -> {'Copyable':
    'conforms_to(T, Copyable)', 'Movable': None}. This is TEXT-level on
    purpose: the parser's `StructDef.bases` is `['Copyable', 'Movable']` — it
    keeps the trait and drops the condition, and the condition is exactly what
    separates a provable bound from an unprovable one. Returns None when the
    struct cannot be read at all."""
    tmpl = extract_struct_source(struct_src, name)
    if not tmpl:
        return None
    m = mm.head_match(tmpl)
    if not m:
        return None
    i = tmpl.find('(', m.end() - 1)
    if i < 0:
        return {}
    depth = 0
    inner = ''
    for j in range(i, len(tmpl)):
        if tmpl[j] == '(':
            depth += 1
        elif tmpl[j] == ')':
            depth -= 1
            if depth == 0:
                inner = tmpl[i + 1:j]
                break
    out = {}
    for part in split_top_level_commas(inner):
        part = part.strip()
        if not part:
            continue
        if ' where ' in part:
            # NOT `trait, cond = part.split(...)`: the selfhost compiles this
            # very file with its own parser, which has no assignment
            # tuple-unpacking (it reads `trait, cond =` as a declaration head
            # and stops at the comma).
            _pair = part.split(' where ', 1)
            out[_pair[0].strip()] = _pair[1].strip()
        else:
            out[part] = None
    return out


def _bound_trait_evidence(struct_src, arg, trait, fn_bounds, seen):
    """'proven' | 'false' | 'unproven' for the requirement `arg: trait`.

    `fn_bounds` is the enclosing signature's own type-parameter bounds
    (`{U: 'Movable & Deinitable'}`). Only two shapes can be shown UNPROVEN,
    and both are ones we can name:

      * the bound argument is a bare signature type parameter that does not
        carry the trait — and the trait is one this module can decide (a
        declared trait or one in play as a base); a concrete-type bound such
        as `length: SIMDLength` is a type constraint, not a trait, and
        cannot be unproven;
      * it is a generic instantiation whose conformance to the trait is
        declared CONDITIONALLY (`Copyable where conforms_to(T, Copyable)`),
        and reducing that condition through the supplied arguments lands on a
        requirement the signature does not imply.

    Everything unreadable answers 'proven', so this cannot invent a violation
    — it can only refuse a declaration it can prove is unsupported.

    Two readings that must NOT be confused with 'unproven':

      * `AnyType` is the universal bound — every type conforms to it, so it is
        always 'proven' (`OwnedPointer[T: AnyType]` instantiated with a `T` that
        carries only `Movable` is fine).
      * a bound we could not READ is not a bound that is ABSENT.
        `_fn_type_param_bounds` reports `None` both for a parameter declared
        with no bound and for one whose annotation the reader never captured
        (a multi-line bracket head, as in
        `def create_raising_task[\\n    type: Movable, origins: OriginSet\\n]`).
        Only a bound list we actually READ and that lacks the trait is evidence
        of unprovability."""
    if not arg or arg in seen:
        return 'proven'
    if trait == 'AnyType':
        return 'proven'
    if re.fullmatch(r'[A-Za-z_]\w*', arg):
        # Only a name that IS one of the signature's type parameters can be
        # judged from `fn_bounds`; any other bare name is a concrete type
        # (`Int`, `str`) whose conformance we cannot read here, so accept.
        fb = fn_bounds or {}
        if arg not in fb:
            return 'proven'
        b = fb[arg]
        if b is None:
            return 'proven'
        # The enclosing signature's own declaration for `arg` may be a
        # non-trait TYPE: a bracket parameter is declared with a function or
        # value type (`mapFn: fn(Self.Value) -> Dest`), and that type is a
        # constraint on what may be bound to it, not a list of traits the
        # bound must conform to. There is nothing to prove conformance to, so
        # it cannot be evidence for or against this requirement — the same
        # "unreadable means unprovable, not proven-false" rule as a None.
        # (The declared DEFAULT of a bounded parameter is already stripped
        # from the map before it gets here; see
        # `check_signature_param_bound_evidence`.)
        # `comptime_param_annotations` records an annotation TOGETHER with its
        # default (`'DType = Self.dtype'`), so the trait list is what precedes
        # the first `=`; comparing the whole string made every defaulted
        # parameter read as unproven (the stdlib-syntax red at simd.mojo:2247).
        b = re.split(r'\s*=\s*', b, 1)[0]
        if not _TRAIT_LIST_RE.fullmatch(b):
            return 'proven'
        traits = [t.strip() for t in b.split('&') if t.strip()]
        if trait in traits:
            return 'proven'
        # The enclosing signature does not imply the requirement. That is
        # unprovable only when the requirement is a conformance this module
        # can decide: a trait declared here or in play as a base (the same
        # test the where-clause evidence uses). A concrete type bound
        # (`SIMDLength`, `DType`, `Int`) is a type constraint, not a trait —
        # there is no conformance to prove — and std/simd.mojo's
        # `_shuffle_variadic` returns `SIMD[Self.dtype, output_size]` with
        # `output_size: Int` against `SIMD`'s `length: SIMDLength`.
        if not _is_trait_like_bound(struct_src, trait):
            return 'proven'
        return 'unproven'
    m = re.fullmatch(r'([A-Za-z_]\w*)\s*\[(.*)\]', arg, re.S)
    if not m:
        return 'proven'
    gname = m.group(1)
    gargs = m.group(2)
    g_tmpl = extract_struct_source(struct_src, gname)
    if not g_tmpl:
        return 'proven'
    conds = _struct_conformance_conditions(struct_src, gname)
    if conds is None or trait not in conds:
        return 'proven'
    cond = conds[trait]
    if cond is None:
        return 'proven'
    gtargs = bind_type_args(g_tmpl, split_top_level_commas(gargs))
    if not gtargs:
        return 'proven'
    for cm in re.finditer(
            r'conforms_to\(\s*([A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)\s*\)', cond):
        xp = cm.group(1)
        tr2 = cm.group(2)
        sub = (gtargs.get(xp) or xp).strip()
        v = _bound_trait_evidence(struct_src, sub, tr2, fn_bounds, seen + (arg,))
        if v != 'proven':
            return v
    return 'proven'


def check_signature_param_bound_evidence(struct_src, tmpl, targs, fn_bounds):
    """Declaration-time evidence check for a signature parameter annotation.

    `check_bounds` asks `check_conformance` whether each bound argument
    conforms, and that oracle answers `(True, [])` for anything it cannot
    resolve — so a requirement that is neither provable nor provably false is
    silently accepted and the declaration compiles. This asks the sharper
    question the diagnostic names: for each bracket parameter's trait bound, is
    the bound argument PROVABLE, DISPROVABLE, or UNPROVEN? Returns a
    diagnostic string, or None to accept.

    Call this AFTER `check_where_clauses`: a provably-false requirement is the
    stronger finding and must be the one reported."""
    bounds = parse_bounds(tmpl)
    if not bounds:
        return None
    # The fn-side bounds come from the parser capture
    # (`comptime_param_annotations`), which keeps the declared DEFAULT of a
    # bounded bracket parameter inside the annotation text (`'DType = Self .
    # dtype'`). The struct-side reader (`parse_bounds`) strips it; without the
    # same strip here the bound list for such a parameter would be
    # `['DType = Self . dtype']`, a required `DType` could never be found in
    # it, and every bounded+defaulted type parameter used in a signature
    # (std/simd.mojo's `_refine`, std/ffi's `get_function`, std/compile's
    # `compile_info`) raised a false "lacking evidence".
    fn_bounds = {
        k: v.partition('=')[0].strip() if isinstance(v, str) else v
        for k, v in (fn_bounds or {}).items()
    }
    for pname, bound in bounds.items():
        if not bound or pname not in targs:
            continue
        # Only a TRAIT LIST is a conformance requirement. A bracket parameter
        # may instead be constrained by a non-trait type (a value or function
        # type, `mapFn: fn(Strat.Value) -> Dest`): that is a type constraint,
        # not a trait, and nothing can be "unproven" about it. Accepting it
        # mirrors `check_bounds`'s oracle, which answers (True, []) for
        # anything it cannot resolve as a trait.
        if not _TRAIT_LIST_RE.fullmatch(bound):
            continue
        arg = targs[pname].strip()
        for trait in [b.strip() for b in bound.split('&') if b.strip()]:
            verdict = _bound_trait_evidence(struct_src, arg, trait, fn_bounds, ())
            if verdict == 'unproven':
                return 'error: invalid bindings in signature: lacking evidence'
            if verdict == 'false':
                return 'error: invalid bindings in signature: violated constraint'
    return None


# The last module source asked about, and the struct blocks already cut out of it ('' = no such struct).
# Every function signature of a module asks for the same few structs again (`find_struct_template_source`
# per `check_fn_signature`), and each ask split the whole source and re-measured every bracket depth: ~7.7M
# permanent strings in a whole-closure compile. One slot is enough because the asks come module by module.
_ESS_SRC: list = ['']
_ESS_MEMO: dict[str, str] = {}


def extract_struct_source(module_src: str, name: str):
    """Pull the source text of a `struct name[...]: ...` block, by indentation."""
    if _as_str(_ESS_SRC[0]) != module_src:
        _ESS_MEMO.clear()
        _ESS_SRC[0] = module_src
    if name in _ESS_MEMO:
        _hit: str = _as_str(_ESS_MEMO[name])
        if _hit == '':
            return None
        return _hit
    _cut = _extract_struct_source_uncached(module_src, name)
    if _cut is None:
        _ESS_MEMO[name] = ''
        return None
    _ESS_MEMO[name] = _as_str(_cut)
    return _cut


def _extract_struct_source_uncached(module_src: str, name: str):
    lines = module_src.splitlines(keepends=True)
    pat = re.compile(rf'^(\s*)struct\s+{re.escape(name)}\s*[\[\(:]')
    start = None
    for i, l in enumerate(lines):
        if pat.match(l):
            start = i
            break
    if start is None:
        return None
    base = len(lines[start]) - len(lines[start].lstrip())
    depths = _bracket_depth_by_line(module_src)
    end = _find_block_end(lines, depths, start, base)
    return ''.join(lines[start:end])


# Reverse of the ABI type map, for inferring a generic's type args from the C
# types of its call arguments (slice 2). We substitute the Mojo name into the
# template source, so we need the Mojo spelling, not the C type.
_C_TO_MOJO = {
    'int64_t': 'Int64', 'int32_t': 'Int32', 'int16_t': 'Int16', 'int8_t': 'Int8',
    'int': 'Int', 'uint64_t': 'UInt64', 'uint32_t': 'UInt32', 'uint16_t': 'UInt16',
    'uint8_t': 'UInt8', 'unsigned int': 'UInt', '_Bool': 'Bool',
    'double': 'Float64', 'float': 'Float32', '__fp16': 'Float16', 'char *': 'String',
}


def c_to_mojo(ctype: str):
    """The Mojo spelling of a C argument type, or None when the C type does not
    name one. There is deliberately NO default: a struct, a pointer or an erased
    SIMD value has a C type this table does not list, and answering `Int` for it
    bound a type parameter to a type the argument is not. That binding then
    reached `check_bounds`, which rejected it (`dtype := Int64` for an erased
    `SIMD[.float32, 2]`), so a guess was reported as a user error."""
    return _C_TO_MOJO.get(ctype)


def inferred_ctype_is_specific(ctype) -> bool:
    """True when `ctype` NAMES the argument's Mojo type, rather than being a
    placeholder this codegen substituted for a type it did not compute.

    Deliberately not every key of `_C_TO_MOJO`: `int64_t` and `int` are this
    codegen's UNIVERSAL scalar fallbacks — every SIMD value, every `Array`/
    `Span` element whose element type was not tracked, every opaque
    construction and every unknown subscript lowers to `int64_t` — so the C
    spelling cannot tell a genuine Int argument from an erased one. Any C
    type absent from `_C_TO_MOJO` (`char`, a bare `Foo *`) reaches
    `c_to_mojo`, which now answers None for it (no `Int` default), for the same reason."""
    return ctype in _C_TO_MOJO and ctype not in ('int64_t', 'int')

_SCALAR_ANN_RE = re.compile(r'^Scalar\[\s*([^,\[\]]+)\s*\]$')
_SIMD_ANN_RE = re.compile(r'^SIMD\[\s*([^,\[\]]+)\s*(?:,\s*([^,\[\]]+)\s*)?\]$')
_LIST_MOJO_RE = re.compile(r'List\[(.+)\]')


def _span_ann_parts(text):
    """`(element, origin)` of a `Span[X, o]` spelling, split at TOP-LEVEL
    commas, else None. The regex this replaced excluded brackets from both
    groups, so a proven argument whose ELEMENT is itself bracketed
    (`Span[Scalar[DType.int8], MutOrigin]` — the prelude `sort[stable=...]`
    call inside the 1-arg `sort` instance) never matched and the inferred
    elaboration declined, leaving the call a silent indirect-call-0 while
    the plain-`Int` spelling inferred fine. Exactly two parts are accepted,
    as the regex required."""
    if not isinstance(text, str):
        return None
    _t = text.strip()
    if not (_t.startswith('Span[') and _t.endswith(']')):
        return None
    _parts = split_top_level_commas(_t[len('Span['):-1])
    if len(_parts) != 2:
        return None
    _a, _b = _parts[0].strip(), _parts[1].strip()
    return (_a, _b) if _a and _b else None


#: The dtype a literal of a proven Mojo scalar type binds. `Int` is the 64-bit
#: integer, so `Int64`; a literal's Mojo type comes from its syntax alone.
_LITERAL_DTYPE = {'Int': 'Int64', 'UInt': 'UInt64', 'Float64': 'Float64'}


def _unify_param_ann(ann, pnames: list, arg_ctype, arg_mojo=None) -> dict:
    """{type-param: concrete value} from unifying ONE parameter's declared type
    annotation against ONE argument's actual C type, or `{}` when the shape is
    not one we can prove.

    Two shapes, both provable rather than guessed:

    * the annotation IS the type parameter (`x: T`) — what this function always
      did, kept verbatim;
    * the annotation wraps it: `x: SIMD[dtype, width]`. The numeric library is
      written entirely this way (`def copysign[dtype, width](magnitude:
      SIMD[dtype,width], sign: SIMD[dtype,width]) -> SIMD[dtype,width]`), and
      the equality test this replaces could never bind `dtype` or `width`, so
      every such template was declined and its call sites reached the generated
      C as bare externs.

    The `SIMD[...]` and `Scalar[...]` shapes bind only from a scalar C type.
    This codegen erases SIMD outright (`_mojo_type('SIMD[Float64, 4]')` is
    `int64_t`, and `Scalar[DType.int32]` is `int64_t` too), so an `int64_t`
    argument is ambiguous: `erf(SIMD[.float32, 2](2))` and `erf(Int64(2))` have
    the same C type, and binding `dtype := Int64` from it was a guess that the
    constraint check now rejects. That case binds nothing and the template is
    declined as unbound. Any other scalar C type (`double`, `float`, `int32_t`)
    cannot be an erased SIMD, so the argument is that scalar, `SIMD[dtype, 1]`,
    and `dtype` and `width` bind from it. Recovering the dtype of a wider SIMD
    needs the argument's declared type, not its C type.

    Anything else — a nested `Pointer[T]`, `Some[T]`, a param used only as a
    comptime argument, an annotation that is not a string — returns `{}`, so
    `infer_type_args` keeps declining it exactly as before. The all-params-bound
    requirement below is what makes that safe: a partially-understood shape
    binds nothing.

    (`Pointer[T]` is genuinely out of reach here and deliberately so: the
    argument's C type for a pointer is `Foo *`, and which `Foo` it points at is
    what we would be inferring, not what the annotation tells us. Guessing from
    the pointee spelling would be a guess.)"""
    if not isinstance(ann, str):
        return {}
    ann = ann.strip()
    # Inside a struct (or one of its methods), `Self.T` IS the enclosing
    # type's own name for the bracket parameter `T` — which is exactly how
    # `monomorphize_source` substitutes it, `\bSelf\.<param>\b` in a pass of
    # its own. Reading it as anything else here made every template whose
    # parameter annotation is written `Self.T` unbindable while its
    # SUBSTITUTED form was perfectly fine, i.e. the inference and the
    # substitution disagreed about the same text. The stdlib writes it that way
    # throughout (`FormatStruct[T, o]`'s `__init__(out self, ref[Self.o]
    # writer: Self.T, ...)`, `Pointer[Self.T, Self.o]`).
    if ann.startswith('Self.'):
        ann = ann[5:]
    if ann in pnames:
        # `arg_mojo` is the argument's Mojo type when the CALLER can prove it
        # from the call's own syntax (`Foo()` is a `Foo`), which its C type
        # `Foo *` cannot say: a `Foo *` is equally a `Pointer[Foo]`.
        bound = arg_mojo if arg_mojo else c_to_mojo(arg_ctype)
        return {} if bound is None else {ann: bound}
    # `Span[T, o]` <- a List. A `List[X]` is a `MojoList *` at runtime and its
    # C type erases the element type `X`, so the element binds `T` ONLY from a
    # Mojo type the caller proves (`arg_mojo == 'List[Int8]'`). Without that
    # proof the parameter is declined, exactly as every other unprovable shape
    # is. The origin binds to the erased origin (`ERASED_TYPE_ARG`), which is
    # what the call's Span argument is. The stdlib's `sort[T, origin]`
    # (`std/builtin/sort.mojo`) is the first template written this way.
    # `Span[T, o]` <- a Span. A nested chain of Span-taking generics passes
    # the SAME proven Span down the chain (`sort` calls `_sort` calls
    # `_insertion_sort`, each with `span: Span[T, origin]`): the argument's
    # C type is still the erased `Span *`, so the element/origin bind ONLY
    # from a Mojo type the caller proves (`arg_mojo == 'Span[Int,
    # MutOrigin]'` — read from the caller's own monomorphized parameter
    # annotation). Both slots of the proven argument must be CONCRETE type
    # arguments: a still-generic `Span[T, origin]` passing into another
    # `Span[T, o]` is symbol-for-symbol and never converges, so it binds
    # nothing, exactly as every other unprovable shape does. If the
    # annotation's own origin slot is concrete, the proven argument must
    # agree with it — a `Span[Int, MutOrigin]` is not a `Span[Int,
    # ImmOrigin]`.
    _sp_parts = _span_ann_parts(ann)
    if _sp_parts is not None and _sp_parts[0] in pnames:
        _m_elem, _m_origin = _sp_parts
        # A Span the caller carries in a BOXED slot (`List[Span[X, o]].pop()`
        # lowers to an `int64_t` word) is still a Span: the proof is the
        # caller's Mojo type, and the call site casts the word back to
        # `Span *` (`emit_resolve._coerce_span_args`). Accepting only the
        # `Span *` C type here declined exactly std.builtin.sort's
        # `_quicksort`, whose `interval` is popped from a
        # `List[Span[T, origin]]`.
        if arg_ctype in ('Span *', 'int64_t'):
            _sp = _span_ann_parts(arg_mojo or '')
            if _sp is None:
                return {}
            _x, _y = _sp
            if not (_is_concrete_type_arg(_x) and _is_concrete_type_arg(_y)):
                return {}
            _ao = _m_origin
            if _ao not in pnames and _ao != _y:
                return {}
            out = {_m_elem: _x}
            if _ao in pnames:
                out[_ao] = _y
            return out
        lst = _LIST_MOJO_RE.fullmatch((arg_mojo or '').strip())
        if lst is None or arg_ctype != 'MojoList *':
            return {}
        out = {_m_elem: lst.group(1).strip()}
        if _m_origin in pnames:
            out[_m_origin] = ERASED_TYPE_ARG
        return out
    # `Scalar[dtype]` and `SIMD[dtype, width]`. SIMD is erased to `int64_t`, so
    # an `int64_t` argument may be ANY SIMD value or a plain Int64: it binds
    # nothing. Any other scalar C type (`double`, `float`, `int32_t`) cannot be
    # an erased SIMD, so the argument IS that scalar, which is `SIMD[dtype, 1]`.
    # A literal the CALLER proves (`104` is an `Int`, `2.0` a `Float64`) names
    # its dtype from its own syntax, so the erasure ambiguity does not arise:
    # `arg_mojo` carries that type, and it binds `dtype` exactly as a scalar C
    # type does, with width 1.
    lit = _LITERAL_DTYPE.get(arg_mojo) if arg_mojo else None
    # A parameter the enclosing function declares as `SIMD[D, N]` (after
    # monomorphization) proves both the dtype and the width.
    _sm = re.fullmatch(r'\s*SIMD\[\s*([\w.]+)\s*,\s*(\d+)\s*\]\s*', arg_mojo or '')
    if _sm:
        m = _SIMD_ANN_RE.match(ann)
        if m and m.group(1) in pnames:
            out = {m.group(1): _sm.group(1)}
            if m.group(2) is not None:
                if m.group(2) not in pnames:
                    return {}
                out[m.group(2)] = _sm.group(2)
            return out
        return {}
    if lit is None and arg_ctype == 'int64_t':
        return {}
    dtype = lit if lit is not None else c_to_mojo(arg_ctype)
    if dtype is None:
        return {}
    m = _SCALAR_ANN_RE.match(ann)
    if m and m.group(1) in pnames:
        return {m.group(1): dtype}
    m = _SIMD_ANN_RE.match(ann)
    if m and m.group(1) in pnames:
        out = {m.group(1): dtype}
        if m.group(2) is not None:
            if m.group(2) not in pnames:
                return {}
            out[m.group(2)] = '1'
        return out
    return {}


def _align_int_binding_value(conc):
    text = str(conc).strip()
    if re.fullmatch(r'-?\d+', text):
        try:
            return int(text)
        except Exception:
            return None
    return None


def _align_eval_call_hook(module_src, name, argvals):
    """Best-effort comptime call hook for @align evaluation.

    Returns an int result or None when the call cannot be resolved/evaluated
    as a pure scalar comptime call. Failures must not produce a false
    diagnostic or crash.
    """
    try:
        if not isinstance(name, str) or not all(isinstance(v, int) for v in argvals):
            return None
        import comptime
        fn_src = extract_fn_source(module_src, name, arg_count=len(argvals))
        if fn_src is None:
            return None
        # evaluate may raise for unsupported shapes; treat as unevaluable.
        res = comptime.evaluate(fn_src, name, list(argvals))
        if isinstance(res, bool):
            return int(res)
        if isinstance(res, int):
            return res
    except Exception:
        return None
    return None


def _validate_align_decorators_for_struct(module_src, template_src, struct_name, targs):
    """Validate parametric @align(...) decorators at struct instantiation.

    Evaluates constant/comptime-foldable expressions using bound bracket args.
    On provably invalid alignment, raises RuntimeError with the diagnostic text
    required by DIAGNOSTICS_align_decorator. Unknown/unevaluable expressions are
    accepted (no false diagnostic).
    """
    from fire_compiler import CallExpr, IdentExpr
    sd = None
    # Prefer the struct definition from the full module source so we see
    # decorators that precede the extracted template block (extract_struct_source
    # returns the `struct ...` block only, without leading decorators).
    for _src in (module_src, template_src):
        try:
            stmts = Parser(py_tokenize(textwrap.dedent(_src))).parse_module()
        except Exception:
            continue
        for s in stmts:
            if isinstance(s, StructDef) and s.name == struct_name:
                sd = s
                break
        if sd is not None and getattr(sd, 'decorators', None):
            break
        # keep a found struct even without decorators as fallback candidate
    if sd is None:
        return

    bindings = {}
    for k, v in (targs or {}).items():
        iv = _align_int_binding_value(v)
        if iv is not None:
            bindings[k] = iv

    # Include relevant module-level comptime/alias int bindings from the
    # template's module when they evaluate to constants (best effort).
    try:
        mod_stmts = Parser(py_tokenize(module_src)).parse_module()
        for ms in mod_stmts:
            # fire_compiler represents module aliases as ComptimeVarStmt/Assign-like
            # nodes in some forms; try common shapes conservatively.
            target = None
            value = None
            if isinstance(ms, AssignStmt):
                targets = getattr(ms, 'targets', None)
                if targets and len(targets) == 1:
                    t = targets[0]
                else:
                    t = getattr(ms, 'target', None)
                if isinstance(t, IdentExpr):
                    target = t.name
                elif isinstance(t, str):
                    target = t
                value = getattr(ms, 'value', None)
            elif hasattr(ms, 'target') and hasattr(ms, 'value'):
                t = getattr(ms, 'target', None)
                if isinstance(t, IdentExpr):
                    target = t.name
                elif isinstance(t, str):
                    target = t
                value = getattr(ms, 'value', None)
            if not isinstance(target, str) or target in bindings or value is None:
                continue
            try:
                iv = eval_const_int(value, {}, call_hook=None)
            except Exception:
                iv = None
            if isinstance(iv, int):
                bindings[target] = iv
    except Exception:
        pass

    call_hook = lambda name, argvals: _align_eval_call_hook(module_src, name, argvals)

    for dec in (getattr(sd, 'decorators', None) or []):
        if not isinstance(dec, CallExpr):
            continue
        func = dec.func
        if not (isinstance(func, IdentExpr) and func.name == 'align'):
            continue
        args = dec.args or []
        kwargs = dec.kwargs or []
        if len(args) != 1 or kwargs:
            continue
        arg = args[0]
        try:
            val = eval_const_int(arg, bindings, call_hook=call_hook)
        except Exception:
            # Evaluation failed in an unexpected way; do not crash or emit a
            # false diagnostic for this instantiation.
            val = None
        if val is None:
            # An unknown bare name used as `@align(...)` in this instantiation
            # context. The `@align:` tag is part of the contract: the callers
            # that decide whether an instantiation failure is a real user
            # diagnostic rather than an elaboration-capability failure
            # (`emit_resolve._ensure_generic_struct`/`_elaborate_generic_struct_call`
            # and `elab_intu._materialize`) re-raise this class only when the
            # message carries it. Without the tag the diagnostic was swallowed
            # and a struct with `@align(missing)` compiled silently.
            if isinstance(arg, IdentExpr) and arg.name not in bindings:
                raise RuntimeError(
                    "function instantiation failed\n"
                    f"@align: use of unknown declaration '{arg.name}'\n{arg.name}")
            continue
        if val <= 0 or (val & (val - 1)) != 0 or val > (1 << 29):
            raise RuntimeError(
                "function instantiation failed\n"
                f"struct alignment must be a positive power of 2, got {val}")



# ── Parameters this codegen erases ──────────────────────────────────────
#
# A bracket parameter that occurs ONLY in positions `_mojo_type` discards can be
# given any concrete name without changing a byte of the artifact, so binding it
# is provably output-equivalent rather than a guess — and leaving it unbound
# refuses templates whose own annotations determine everything the artifact
# actually depends on (`FormatStruct[T, o]`, the stdlib's struct-formatting
# helper, is 15 of the 108 real undefined-call sites on its own).
#
# Measured (`gimple_codegen._mojo_type`, the single resolver both
# `_struct_layout_anns` and the codegen's own annotations go through):
#
#     Pointer[Formatter, MutOrigin] -> 'int64_t *'   Ref[Formatter, MutOrigin] -> 'int64_t'
#     Pointer[Formatter, Int64]     -> 'int64_t *'   Ref[Formatter, Int64]     -> 'int64_t'
#     Pointer[Formatter, __junk__]  -> 'int64_t *'   MutOrigin                  -> 'int64_t'
#
# A pointer/reference's SECOND argument is discarded outright, and a bare origin
# type reduces like any other unknown type. The two spellings that reach those
# positions are the `ref[...]`/`mut[...]`/`inout[...]`/`owned[...]`/
# `borrowed[...]` qualifier on a parameter, and any argument of `Pointer[`/
# `Ref[`/`UnsafePointer[` after the first.
ERASED_TYPE_ARG = 'MutOrigin'
_ERASED_QUALIFIER_RE = re.compile(
    r'\b(?:ref|mut|inout|owned|borrowed)\s*\[\s*(?:Self\s*\.\s*)?(\w+)')
# The COMMA inside the bracket is load-bearing: without it this would match the
# FIRST argument too, and the pointee is exactly the argument that decides
# whether the field is `int64_t *` or `int64_t`.
_ERASED_PTR_TAIL_RE = re.compile(
    r'\b(?:Pointer|Ref|UnsafePointer)\s*\[[^][]*,[^][]*?\b(?:Self\s*\.\s*)?(\w+)')


def _code_only(template_src: str) -> str:
    """`template_src` with the generic's own `[...]` head, every docstring and
    every `#` comment removed — so `erased_only_params` counts only the places
    the name appears in CODE.

    Without this the head declaration itself disqualifies every parameter
    (`struct FormatStruct[T: Writer, o: MutOrigin]` mentions `o`), and so does
    the stdlib's own docstring for it (`o: The mutable origin of the writer.`)
    — prose about the parameter is not a use of it, and counting prose would
    make the erased-only proof unreachable for exactly the templates it is
    meant to cover. Character-level rather than line-based so a `#` inside a
    string cannot truncate the rest of the file, the same hazard
    `_bracket_depth_by_line` documents."""
    s = re.sub(r'"""[\s\S]*?"""', ' ', template_src)
    s = re.sub(r"'''[\s\S]*?'''", ' ', s)
    s = re.sub(r'(?m)#.*$', ' ', s)
    m = mm.head_match(s)
    if m:
        s = s[:m.start()] + ' ' * (m.end() - m.start()) + s[m.end():]
    return s


def erased_only_params(template_src: str, params) -> set:
    """The subset of `params` that occurs ONLY in positions `_mojo_type`
    discards — see `ERASED_TYPE_ARG`. Empty if there are none.

    COUNTED over CODE only (`_code_only`), not pattern-matched-and-assumed: a
    parameter qualifies only when EVERY occurrence of its name falls inside an
    erased span. `FormatStruct[T, o]`'s `o` qualifies — its two code
    occurrences are the `Pointer[Self.T, Self.o]` field and the `ref[Self.o]
    writer` qualifier — while its `T` does not, being the pointee."""
    src = _code_only(template_src)
    spans = [m.span(1) for r in (_ERASED_QUALIFIER_RE, _ERASED_PTR_TAIL_RE)
             for m in r.finditer(src)]
    if not spans:
        return set()
    out = set()
    for p in params:
        # Match the BARE name, not `Self.<name>`: the erased spans are the
        # captured parameter itself, so `Self.o`'s occurrence has to be the `o`
        # inside it for the containment test below to mean anything.
        occ = [m.span() for m in re.finditer(rf'\b{re.escape(p)}\b', src)]
        if occ and all(any(a <= s and e <= b for a, b in spans) for s, e in occ):
            out.add(p)
    return out


def phantom_type_params(template_src: str, params) -> set:
    """The subset of `params` that occurs NOWHERE outside the generic head.

    A phantom parameter is a type parameter the declaration names but never
    mentions again — not in a field's type, not in a method's signature, not in
    a method body, not in a `comptime` alias.  It is a strictly stronger
    condition than `erased_only_params`' "only in positions `_mojo_type`
    discards": a phantom parameter has no occurrence to discard, and
    `erased_only_params` deliberately requires `occ` to be non-empty, so it
    returns the EMPTY set for one.  That gap is why this is a second predicate
    rather than a reuse: `struct Marker[T: AnyType]: var v: Int` is exactly the
    shape `erased_only_params` declines and `formal/monomorph.py`'s
    `without_template_bodies` needs the answer for (it decides whether such a
    template's declaration is already a concrete one and must not be dropped).

    COUNTED over `_code_only`, which removes the head's own `[...]`, every
    docstring and every comment — so the declared name in the head and prose
    about the parameter are not uses of it, exactly as for
    `erased_only_params`."""
    src = _code_only(template_src)
    out = set()
    for p in params:
        if not re.search(rf'\b{re.escape(p)}\b', src):
            out.add(p)
    return out


def _fill_erased_params(template_src, params, binding) -> dict:
    """`binding` plus `ERASED_TYPE_ARG` for every still-unbound parameter that
    `erased_only_params` proves is discarded. An unbound parameter that is NOT
    erased-only is left unbound, so the caller's all-params-bound requirement
    still declines it exactly as before."""
    missing = [p for p in params if p not in binding]
    if not missing:
        return binding
    erased = erased_only_params(template_src, params)
    for p in missing:
        if p in erased:
            binding[p] = ERASED_TYPE_ARG
    return binding


def deduced_param_count(template_src: str) -> int:
    """How many bracket parameters come BEFORE a `//` separator. Those are
    DEDUCED: the call's argument types bind them, and an explicit bracket on
    the call fills only the parameters after the `//`. `bitcast[dtype, width]`
    is `def bitcast[src_dtype, src_width, //, dtype, width](val: SIMD[src_dtype,
    src_width])`: the explicit `[dtype, width]` names the destination, and the
    source is deduced from `val`. Zero when the head has no `//`."""
    m = mm.head_match(template_src)
    if not m:
        return 0
    count = 0
    for p in split_top_level_commas(m.params):
        p = p.strip()
        if not p:
            continue
        if p == '//':
            return count
        if _is_param_marker(p):
            continue
        count += 1
    return 0


def _infer_binding(template_src: str, arg_ctypes, arg_mojo_types=None) -> dict:
    """{param: Mojo type} for every bracket parameter an argument binds, or a
    template default fills. Parameters nothing binds are absent."""
    params = type_param_names(template_src)
    fn = None
    for s in parsed_source(template_src):
        if isinstance(s, FunctionDef):
            fn = s
            break
    if fn is None:
        return None
    binding = {}
    for i, (_pname, ann) in enumerate(fn.params):
        if i >= len(arg_ctypes):
            break
        _am = arg_mojo_types[i] if arg_mojo_types and i < len(arg_mojo_types) else None
        for k, v in _unify_param_ann(ann, params, arg_ctypes[i], _am).items():
            binding.setdefault(k, v)
    binding = _fill_erased_params(template_src, params, binding)
    # A parameter no argument binds but the template DEFAULTS
    # (`def pick[result_type: AnyType = NoneType](x: Int)`, called as
    # `pick(10)`) takes its default, exactly as Mojo does when the caller
    # omits it. Left unbound, `pick(10)` declined here, its call site fell
    # through to a bare `pick` with no definition anywhere, and the program
    # printed the weak "unavailable in compiled mode" stub. This is the
    # same provable-default rule `infer_struct_type_args(fill_defaults=True)`
    # applies to constructors, and `elab_intu`'s in-TU seed reaches this
    # function too, so the definition and the call site agree on one
    # instantiation.
    _defaults = type_param_defaults(template_src)
    for p in params:
        if p not in binding:
            _d = _default_type_arg(_defaults.get(p, ''))
            if _d is not None:
                binding[p] = _d
    return binding


def infer_type_args(template_src: str, arg_ctypes, arg_mojo_types=None) -> list:
    """Infer a generic's type args from the C types of its call arguments. For
    each type parameter that appears in a parameter's type ANNOTATION, bind it
    to the Mojo type of the matching argument (`_unify_param_ann` says which
    annotation shapes that covers). Returns the ordered list of Mojo type
    names, or None if any parameter is unbound."""
    params = type_param_names(template_src)
    if not params:
        return None
    binding = _infer_binding(template_src, arg_ctypes, arg_mojo_types)
    if any(p not in binding for p in params):
        return None
    return [binding[p] for p in params]


def complete_explicit_type_args(template_src: str, explicit_args, arg_ctypes,
                                arg_mojo_types=None) -> list:
    """The full ordered type args for a call that writes an EXPLICIT bracket.

    Without a `//` separator the explicit list is the whole list, and it is
    returned unchanged. With one, the explicit list fills the parameters after
    the `//` (left to right, a default covering any the caller omitted), and
    the parameters before it are deduced from the argument types exactly as
    `infer_type_args` does. Explicit arguments are never overridden by a
    deduction. None when a deduced parameter cannot be bound, or when the
    explicit list does not fit the parameters after the `//`."""
    k = deduced_param_count(template_src)
    if k == 0:
        return list(explicit_args)
    params = type_param_names(template_src)
    deduced, rest = params[:k], params[k:]
    if len(explicit_args) > len(rest):
        return None
    binding = _infer_binding(template_src, arg_ctypes, arg_mojo_types)
    if any(p not in binding for p in deduced):
        return None
    defaults = type_param_defaults(template_src)
    out = [binding[p] for p in deduced]
    for i, p in enumerate(rest):
        if i < len(explicit_args):
            out.append(explicit_args[i])
            continue
        d = _default_type_arg(defaults.get(p, ''))
        if d is None:
            return None
        out.append(d)
    return out


# Single-slot memo for one module's constructor parameter annotations, the
# same shape as `extract_struct_source`'s `_ESS_MEMO`: constructor
# inference asks for the same struct's `__init__` annotations repeatedly
# (once per construction shape in a compile), and re-parsing the whole
# module per ask measured as the stdlib-syntax memory/time regression of
# the proven-local inference that feeds this function (2026-12-12). One
# slot retains one module's annotations, never a growing corpus.
_CTOR_ANN_SRC: list = ['']
_CTOR_ANN_CACHE: dict = {}


def _struct_ctor_anns(module_src: str, struct_name: str) -> list:
    """`[[ann, ...], ...]` -- the parameter annotation list of each
    `__init__` of `struct_name` in `module_src` (self and variadic
    parameters excluded, as the inference has always read them)."""
    if _as_str(_CTOR_ANN_SRC[0]) != module_src:
        _CTOR_ANN_CACHE.clear()
        _CTOR_ANN_SRC[0] = module_src
    if struct_name in _CTOR_ANN_CACHE:
        return _CTOR_ANN_CACHE[struct_name]
    _out = []
    for s in parsed_source(module_src):
        if not (isinstance(s, StructDef) and s.name == struct_name):
            continue
        for m in (getattr(s, 'methods', []) or []):
            if m.name == '__init__' or m.name.startswith('__init__'):
                _out.append([ann for pn, ann in m.params
                             if pn != 'self' and not pn.startswith('*')])
        break
    _CTOR_ANN_CACHE[struct_name] = _out
    return _out


def _is_c_shape_type_spelling(text: str) -> bool:
    """True when an `arg_ctypes` string is a codegen C shape spelling
    (`'NotMovable *'`, `'MojoList *'`, `'int64_t'`, `'double'`) rather than a
    Mojo type name (`'Int'`, `'Writer'`, `'List[Int]'`).

    `infer_struct_type_args` accepts Mojo annotation strings from the formal
    bare-call reader and C shape strings from the codegen constructor
    inference. Only the former may be bound directly as a type argument; a C
    pointer spelling bound as a Mojo type (`S[NotMovable *]`) names nothing,
    so every conformance check against it silently accepted."""
    _t = text.strip()
    if '*' in _t:
        return True
    return bool(re.fullmatch(
        r'(?:(?:unsigned|signed)\s+)?(?:void|char|short|int|long|float|'
        r'double|_Bool|size_t|ssize_t|[ui](?:nt)?(?:8|16|32|64)_t)',
        _t))


def infer_struct_type_args(module_src: str, struct_name: str, arg_ctypes,
                           fill_defaults: bool = False, arg_mojo_types=None):
    """Type args for a `Struct(...)` CONSTRUCTOR call from that call's argument
    C types, or None if they cannot all be bound.

    Mojo spells `FormatStruct(writer, "Slice")` with NO bracket arguments far
    more often than `FormatStruct[Writer, origin](...)`, and the constructor is
    where the types are actually written:

        struct FormatStruct[T: Writer, o: MutOrigin](Movable):
            def __init__(out self, ref[Self.o] writer: Self.T, name: StaticString)

    `_elaborate_generic_struct_call` only ever fired on a `SubscriptExpr`
    callee, so every bare `Struct(...)` construction of an imported generic
    struct fell through to the ordinary call path and emitted a bare
    `FormatStruct (writer, _t2);` — a call to a symbol nothing defines. That
    single shape was 56 of the 108 real undefined-call sites measured over the
    stdlib sweep (see
    `bugs/imported-generic-elaboration-defect`).

    Every candidate `__init__` whose arity matches is tried, and the type args
    must agree across all of them that bind: a struct with two constructors
    that infer DIFFERENT `T`s from the same call is ambiguous, and ambiguity is
    refused rather than resolved by preferring the first — the same rule
    `myinterpreter.MojoOverloadSet` states for parameter types it cannot use."""
    # The TEMPLATE for the `[...]` head, the MODULE for the struct's methods.
    # `type_param_names` and `erased_only_params` both read the head, and
    # `head_match` finds the FIRST generic in the text it is given — which for
    # a module like `std/format/_utils.mojo` is some other struct entirely.
    # `erased_only_params` additionally needs the whole struct body, which is
    # exactly the template.
    tmpl = extract_struct_source(module_src, struct_name)
    params = type_param_names(tmpl) if tmpl else []
    if not params:
        return None
    resolved = []
    # PART 6 (2026-10-23, family D piece 2): `fill_defaults` fills the
    # still-unbound bracket parameters from their OWN provable defaults
    # (`_default_type_arg` — a literal or a leading-uppercase type name),
    # not only the erased-only ones `_fill_erased_params` covers. Measured
    # on test_utils' `CopyCounter(1)`: its `trivial_copy: Bool = False`
    # VALUE parameter occurs in a comptime field (not an erased span), so
    # the erased-only fill leaves it unbound and EVERY overload that binds
    # `T` from the argument is refused — the call reaches the generated C
    # as a declared-never-defined mangled factory (the zero-stub hazard
    # class). The elab_intu seed passes True; the `.o` route's caller keeps
    # the default False (its strict refusal is what elab_intu's in-TU
    # materialization exists to take over, and widening it here would
    # double-define what the seed already owns).
    _d2_defaults = (type_param_defaults(tmpl) if fill_defaults else {})
    for anns in _struct_ctor_anns(module_src, struct_name):
        if len(anns) != len(arg_ctypes):
            continue
        binding = {}
        for _ai in range(len(anns)):
            ann = anns[_ai]
            ct = arg_ctypes[_ai]
            # A bare literal's C type is often not on this path (`None`): the
            # constructor argument is a value, not a type parameter, so it must
            # not block binding the type parameters from the OTHER arguments.
            # Without this, `Box(w, "hello")` never inferred T because the
            # literal's None ct poisoned the whole binding (FormatStruct). A
            # None ct on a TYPE parameter position still leaves it unbound and
            # the caller refuses, so no wrong type is inferred.
            if ct is None:
                continue
            # A caller-proven Mojo type for this argument (`_unify_param_ann`'s
            # `arg_mojo`): a constructor argument that is itself a struct
            # construction (`S(NotMovable(1))`) has C type `NotMovable *`,
            # which `c_to_mojo` cannot name, so without the proof the
            # parameter annotation `Self.T` binds nothing and the whole
            # inference declines -- the local's `S[NotMovable]` type is then
            # unprovable downstream (DIAGNOSTICS_missing_validation_modular,
            # moco_4400). None entries keep the C-type-only reading.
            _amojo = None
            if arg_mojo_types and _ai < len(arg_mojo_types):
                _amojo = arg_mojo_types[_ai]
            # The argument-annotation path hands back a Mojo TYPE NAME as a
            # string (`'Int'`, `'Writer'`), not a ctype object. Bind the type
            # parameter to that spelling directly, stripping `Self.`/`ref[..]`
            # prefixes to the parameter they name. This is what lets a bare
            # generic construction infer its type argument from a plain
            # argument instead of refusing (the 56 undefined-call sites).
            #
            # Only when no proven Mojo type exists AND the string actually
            # names a Mojo type: the codegen callers also put C shape
            # spellings in `arg_ctypes` (`'NotMovable *'`, `'int64_t'`), and
            # binding a type parameter to one of those produced `S[NotMovable
            # *]` -- an unresolvable type, so the conformance check accepted
            # it and the diagnostic was lost (moco_4400 red at a681403982).
            _base = ann
            for _pref in ('const ref[', 'ref[', 'Self.'):
                if _base.startswith(_pref):
                    _base = _base[len(_pref):]
                    break
            if _base.endswith(']'):
                _base = _base[:_base.rfind(']')]
            if (isinstance(ct, str) and _amojo is None
                    and _base in params and not _base.startswith('Self.')
                    and not _is_c_shape_type_spelling(ct)):
                binding.setdefault(_base, ct)
                continue
            for k, v in _unify_param_ann(ann, params, ct, _amojo).items():
                binding.setdefault(k, v)
        # A fill_defaults-mode constructor earns a VOTE only when it bound at
        # least one parameter FROM THE CALL itself. CopyCounter's copy ctor
        # (`copy: Self`) unifies nothing; default-fill would bind T to its
        # `= NoneType` default and trivial_copy to `False`, voting
        # ['NoneType', 'False'] against the value ctor's argument-derived
        # ['Int', 'False'] — the agreement rule then refuses the whole call
        # as ambiguous, even though no ambiguity exists: a constructor that
        # inferred nothing from the argument is not an inference. Strict
        # mode (fill_defaults off) never reaches the fill loop, so its votes
        # are unchanged.
        _unify_bound = len(binding)
        if _d2_defaults and _unify_bound == 0:
            continue
        binding = _fill_erased_params(tmpl, params, binding)
        if _d2_defaults:
            for _p in params:
                if _p not in binding:
                    _d = _default_type_arg(_d2_defaults.get(_p, ''))
                    if _d is not None:
                        binding[_p] = _d
        if any(p not in binding for p in params):
            continue
        resolved.append([binding[p] for p in params])
    if not resolved or any(r != resolved[0] for r in resolved[1:]):
        return None
    return resolved[0]


def _struct_layout(concrete_src: str, name: str):
    """(fields, methods) of the monomorphized struct: fields as (name, c_type),
    methods as (name, ret_ctype, [param_ctypes excluding self])."""
    fields, methods, _anns = _struct_layout_anns(concrete_src, name)
    return fields, methods


def _struct_layout_anns(concrete_src: str, name: str):
    """(fields, methods, annotations) of the monomorphized struct.

    `annotations` is `[(field_name, raw_mojo_annotation), (method_name,
    'ret'|'param', index, raw_annotation)]` — the UNRESOLVED Mojo text of
    every field and method type, which `fields`/`methods` then reduce to a
    ctype through the stateless `_mojo_type`.

    It is published because those two reductions are the wrong place to
    finish the job and the caller is the only place that can: a field
    annotated with a GENERIC STRUCT's own instantiation (`Wrapper[
    Inner[int64_t]]._inner: Inner[int64_t]`) means "a pointer to the
    concrete `Inner_int64_t`", which needs (a) that instantiation
    materialized so its name and layout exist at all, and (b) the CALLER's
    `struct_field_types` registry to resolve the name against — neither of
    which a module-level `_mojo_type` can see, so it answers `int64_t` and
    the field is silently boxed. See
    `mojo/backend_gimple/emit_resolve.py::_ensure_generic_struct`, the one
    caller that publishes this."""
    fields = []
    methods = []
    anns = []
    for s in Parser(py_tokenize(concrete_src)).parse_module():
        if not (isinstance(s, StructDef) and s.name == name):
            continue
        for f in getattr(s, 'fields', []):
            # `fields` is VarDecl + AssignStmt (fire_compiler._parse_struct's
            # own contract), and ONLY VarDecl has a `.name`:
            #
            # * a dataclass field with a default, `name: Type = default`
            #   spelled WITHOUT `var`, is an AssignStmt CARRYING the
            #   annotation — a real field, its name on `.target`;
            # * a struct-level assignment the parser could not place any
            #   better is an AssignStmt whose target is not a name (no
            #   annotation, no provable layout) — not a field at all.
            #
            # Reading `.name`/`.type_ann` off both, as before, died with
            # AttributeError on the second kind — the measured instance is
            # the stdlib containers' `comptime IteratorOwnedType: Iterator
            # where conforms_to(...) = ...` aliases, whose `where`-clause
            # continuation the parser used to drop and re-parse as an
            # ordinary assignment (now a ComptimeVarStmt — see
            # fire_compiler._parse_comptime's own where-skip), so the junk
            # no longer reaches here; the narrowing is what keeps this
            # reader honest for either spelling.
            if isinstance(f, VarDecl):
                fields.append((f.name, _mojo_type(f.type_ann)))
                anns.append((f.name, 'field', 0, f.type_ann))
            elif (isinstance(f, AssignStmt) and isinstance(f.target, IdentExpr)
                    and f.type_ann is not None):
                fields.append((f.target.value, _mojo_type(f.type_ann)))
                anns.append((f.target.value, 'field', 0, f.type_ann))
        for m in getattr(s, 'methods', []):
            # `-> Self.Element` (the iterator protocol's element alias):
            # elaboration substitutes type PARAMETERS in annotations but not
            # comptime MEMBER aliases, so the return annotation reaches here
            # literally as 'Self.Element' and `_mojo_type` -- which is
            # stateless and has no struct context -- erases it to int64_t.
            # Measured on `_LinkedListIter[Float64].__next__`: registered
            # int64_t, body cast `double -> int64_t`, iterating a Float64
            # list printed 1/2 for 1.5/2.5 (Int/String elements masked it --
            # word-preserving casts). The materialized structdef DOES carry
            # the substituted alias (`comptime_aliases={'Element': Float64}`),
            # so resolve `Self.<alias>` (or `<own name>.<alias>`) through it
            # first; anything else keeps the `_mojo_type` answer unchanged.
            _ret_ann = m.return_type
            if isinstance(_ret_ann, str):
                _ret_trim = _ret_ann.strip()
                _self_attr = ''
                if _ret_trim.startswith('Self.'):
                    _self_attr = _ret_trim[5:]
                elif _ret_trim.startswith(f"{s.name}."):
                    _self_attr = _ret_trim[len(s.name) + 1:]
                if _self_attr.isidentifier():
                    _aliases = getattr(s, 'comptime_aliases', None) or {}
                    _seen_alias = set()
                    _resolved_ann = None
                    while _self_attr in _aliases and _self_attr not in _seen_alias:
                        _seen_alias.add(_self_attr)
                        _anode = _aliases[_self_attr]
                        _atxt = _anode.name if isinstance(_anode, IdentExpr) else ''
                        if _atxt.startswith('Self.'):
                            _self_attr = _atxt[5:]
                            continue
                        if _atxt:
                            _resolved_ann = _atxt
                        break
                    if _resolved_ann:
                        _ret_ann = _resolved_ann
            ret = _mojo_type(_ret_ann) if _ret_ann else 'void'
            ps = [_mojo_type(t) for n, t in m.params if n != 'self']
            methods.append((m.name, ret, ps))
            anns.append((m.name, 'ret', 0, m.return_type))
            _pi = 0
            for _pn, _pt in m.params:
                if _pn == 'self':
                    continue
                anns.append((m.name, 'param', _pi, _pt))
                _pi += 1
        break
    return fields, methods, anns


def _elab_signature(concrete_src: str, name: str):
    """(ret_ctype, [param_ctypes]) of the monomorphized function, via the ABI map.

    `ret_ctype` is None when the function has no return annotation: its return
    type is then the body's inferred type, which only the defining unit knows
    (see monomorphize.defined_return_ctype), not this source's signature."""
    stmts = Parser(py_tokenize(concrete_src)).parse_module()
    # The same `out`-result shapes the defining unit lowers to returns.
    lower_pointer_out_results(stmts)
    for s in stmts:
        if isinstance(s, FunctionDef) and s.name == name:
            # `-> type_of(x)` names a PARAMETER, not a type (std.math's
            # `exp`/`expm1`/`floor` family): `_mojo_type` reads it as an
            # unknown type name and answers int64_t, so every elaborated
            # call site declared the instance `extern int64_t ...` and
            # read its `double` result from the wrong register (measured:
            # `tanh`'s `var e = expm1(...)` int64_t, `tanh(1.0)` -> ~1.0).
            # The concrete source already has the bracket arguments
            # substituted into the parameter annotations, so resolve the
            # name against THIS signature's own parameters.
            _ret_ann = s.return_type
            if isinstance(_ret_ann, str):
                _tm = re.match(r'\s*type_of\(\s*([A-Za-z_]\w*)\s*\)\s*$', _ret_ann)
                if _tm:
                    for _pn, _pa in s.params or []:
                        if _pn == _tm.group(1) and isinstance(_pa, str) and _pa:
                            _ret_ann = _pa
                            break
            ret = _mojo_type(_ret_ann) if _ret_ann else None
            if (isinstance(ret, str) and ret.startswith('MojoTuple_')
                    and not _body_builds_struct_tuple(
                            getattr(s, 'body', None))):
                # The SAME body-sensitive decision the defining unit's own
                # resolution makes (module_gen's all-functions loop and
                # emit_funcs' free-function path): a `-> Tuple[...]` return
                # whose body builds the tuple as a RUNTIME (list-backed)
                # tuple literal returns `MojoList *`, not the synthesized
                # by-value struct — without this the CALLER's extern and
                # call-site temps disagree with the instance TU's own
                # `MojoList *` prototype (measured 2026-10-21 part 4
                # integration on `split`'s `-> Tuple[String, String]`).
                ret = 'MojoList *'
            return ret, [_mojo_type(t) for _, t in s.params]
    return 'int64_t', []


def _defined_symbols(obj: str) -> set:
    """External symbols DEFINED (not undefined) by an object file, via `nm`.

    This is how the elaborator learns what the instantiation TU actually NAMED
    its methods, instead of re-deriving the names — which is impossible, and
    was measured impossible (see the `FormatStruct` section of
    bugs/imported-generic-elaboration-defect:
    the erasure that makes two `fields` overloads look identical is the same
    erasure that destroys the function `overload_suffix_for` is computed from).

    Cached by object path: the CAS objects are content-addressed and immutable,
    so a path names exactly one symbol set forever. `nm` is the same tool
    `build_stdlib_dylib._defined_symbols` already depends on for the same job.

    An empty set means "could not read them" as well as "defines nothing"; both
    make the caller fall back to what it did before, which is why the caller
    must treat it as advisory rather than as proof."""
    if obj in _SYMBOLS_CACHE:
        return _SYMBOLS_CACHE[obj]
    syms: set = set()
    try:
        out = subprocess.run(['nm', '-g', obj], capture_output=True,
                             text=True).stdout
        for line in out.splitlines():
            parts = line.split()
            # Defined external: "<addr> <TYPE> <name>"; undefined: "<TYPE=U>
            # <name>". Uppercase type letter = external AND defined.
            if len(parts) >= 3 and parts[1] in ('T', 'D', 'S', 'B', 'C', 'I', 'R'):
                syms.add(parts[2])
    except Exception:
        syms = set()
    _SYMBOLS_CACHE[obj] = syms
    return syms


_SYMBOLS_CACHE: dict = {}




class Elaborator:
    """Demand-driven, CAS-backed elaboration service."""

    def __init__(self, gcc=None, arch: str = None):
        # `arch` is the TARGET architecture of the compilation this elaborator
        # serves (None means the host). It reaches every `mm.instantiate` call
        # below, which builds the instance's objects for that target and keys
        # them by it. The default keeps every existing constructor call — the
        # tests, and any caller that only knows a host compile — exactly as it
        # was.
        self.gcc = gcc
        self.arch = arch

    def elaborate_generic_call(self, module_src: str, fn_name: str, type_args, arg_count: int | None = None,
                               arg_ctypes=None, origin_module: str | None = None,
                               generic_paths: dict | None = None,
                               generic_struct_paths: dict | None = None,
                               kw_names=None) -> dict:
        """Instantiate `fn_name` for `type_args` (a list of concrete type strings)
        via the CAS. Returns a dict {symbol, object, ret, params, nested_objects}
        or None.

        `arg_count` (the call's actual argument count, when known) disambiguates
        same-named generic overloads distinguished only by arity (e.g.
        itertools.product's 2/3/4-iterable versions) — see extract_fn_source.

        `generic_struct_paths` ({base: source path}) are the GENERIC STRUCTS
        this template's own PARAMETER annotations mention, resolved by the
        CALLER from the callee module's imports (it has the generator that
        resolves module names, and this method does not). They are registered
        on the isolated unit's generator so a `Span[Int, MutOrigin]` parameter
        can be materialized there instead of erased to the builtin `Span *`
        (the prelude-`sort` instance-chain work), and are folded into
        the unit's CAS key with their source digests.

        `generic_paths` ({name: source path}) are the generic functions the
        caller can see. A body that calls one of them is elaborated too, and the
        objects that call needs are returned in `nested_objects`, which the
        caller must link in beside `object` (see monomorphize.instantiate).

        Elaborate-once-ever: the instantiation is content-addressed, so a repeat
        (here or in another program) is a cache hit."""
        tmpl = extract_fn_source(module_src, fn_name, arg_count=arg_count if arg_count is not None else len(type_args),
                                 arg_ctypes=arg_ctypes)
        if tmpl is None:
            return None
        # Same-value-arity overloads are told apart by their BRACKET
        # arguments, never by `extract_fn_source`'s fall-back-to-first:
        # `unsafe_stack_allocation`'s `dtype: DType` overload tail-calls the
        # `type: AnyType` one with `Scalar[dtype]`, and re-selecting the
        # DType overload for that bracketed type argument recurses one
        # `Scalar[...]` wrap per level until the depth guard raises
        # (measured 2026-12-11). When the chosen candidate cannot bind the
        # supplied bracket arguments (`_bracket_candidate_binds`: an
        # undeclared supplied name, or a bracketed type application bound
        # to a DType parameter) and a same-arity sibling can, the sibling
        # is the call's meaning. No sibling binds -> the chosen candidate
        # stands and `bind_type_args` declines exactly as before.
        if type_args and not _bracket_candidate_binds(tmpl, type_args, kw_names):
            _eff_argc = arg_count if arg_count is not None else len(type_args)
            for _cand in extract_fn_sources(module_src, fn_name):
                _cand_arity = None
                try:
                    for _s in Parser(py_tokenize(textwrap.dedent(_cand))).parse_module():
                        if isinstance(_s, FunctionDef) and _s.name == fn_name:
                            _cand_arity = len([1 for _pn, _pt in _s.params
                                               if _pn != 'self'
                                               and not _pn.startswith('*')])
                        break
                except Exception:
                    _cand_arity = None
                if _cand_arity is not None and _cand_arity != _eff_argc:
                    continue
                if _bracket_candidate_binds(_cand, type_args, kw_names):
                    tmpl = _cand
                    break
        params = type_param_names(tmpl)
        targs = bind_type_args(tmpl, type_args, kw_names=kw_names)
        if targs is None:
            return None
        # A variadic type-pack param (`*Ts`) collapses to a single bound type
        # (the first arg's) regardless of how many variadic value-args were
        # actually passed (infer_type_args/zip only ever see one slot for it).
        # Two calls with the same element type but different arities (e.g.
        # `chain(a, b)` vs `chain(a, b, c)`) would otherwise mangle/cache to
        # the identical symbol built for whichever arity compiled first,
        # producing a real argument-count mismatch at the other call site.
        # Fold the call arity into the instantiation identity so each arity
        # gets its own mangled symbol/cache entry.
        #
        # Same fold for arity OVERLOADS that share a name and the same
        # type-parameter names (`_arity_overload_clash`): without it the two
        # `sort` overloads above collide on one symbol for the same type
        # args, and the caller's own translation unit fails to compile the
        # moment the sibling call elaborates.
        if arg_count is not None and (
                any(p.startswith('*') for p in params)
                or _arity_overload_clash(module_src, fn_name, tmpl)):
            targs['ArgC'] = arg_count
        # Slice 6: a bounded type parameter must conform before we instantiate.
        check_bounds(module_src, tmpl, targs)

        # A comptime reference to ANOTHER struct's members in the body
        # (`FPUtils[dtype].integral_type`, `FPUtils[dtype].exponent_bias()` in
        # the stdlib's _ldexp_impl) is folded to its concrete value HERE, the
        # way the struct path folds the struct's own aliases
        # (resolve_struct_aliases in elaborate_generic_struct): the
        # monomorphized instance is its own translation unit with no definition
        # of a struct the home module merely imports, so the reference left in
        # the source reads as a zero word and the type derived from it erases
        # to the wrong dtype — the `float << float` that stopped the
        # _ldexp_impl family (bugs/CODEGEN_stdlib_syntax_six_files_red_
        # after_2026_11_20_merges). Done on the template, before
        # monomorphize_source, so the instantiation's own key and signature see
        # the same text. A reference that cannot be decided stays as written.
        tmpl = resolve_fn_comptime_refs(tmpl, targs, module_src)

        nested_objects: list = []
        _, concrete = mm.monomorphize_source(tmpl, targs)
        # The instance is its own compilation unit (see elaborate_generic_struct): it
        # sees the names its home module imports, or a plain call to one of them
        # (`rand(p)` from std.random in a generic's body) would bind to the C
        # library's `rand` or to a weak stub.
        _imports = (_instance_import_text(module_src, concrete)
                    + _instance_comptime_text(module_src, concrete))
        mangled, obj, _hit, cpp_obj = mm.instantiate(tmpl, targs, gcc=self.gcc,
                                                     arch=self.arch,
                                                     conformance_bases=_where_conformance_bases(module_src),
                                                     origin_module=origin_module,
                                                     generic_paths=generic_paths,
                                                     links_out=nested_objects,
                                                     import_text=_imports,
                                                     generic_struct_paths=generic_struct_paths)
        ret, ptypes = _elab_signature(concrete, mangled)
        if ret is None:
            ret = mm.defined_return_ctype(mangled) or 'void'
        return {'symbol': mangled, 'object': obj, 'cpp_object': cpp_obj,
                'nested_objects': nested_objects, 'ret': ret, 'params': ptypes}

    def elaborate_generic_struct(self, module_src: str, struct_name: str,
                                 type_args, nested=None) -> dict:
        """Instantiate a generic struct `Struct[TypeArgs]` (slice 5): monomorphize
        the struct + its methods for the type args (CAS-cached), and report the
        concrete name, field layout, method signatures, and object so the codegen
        can materialize the type, construct it, and call its methods.

        `nested` handles a type argument that is itself a generic-struct mention
        (e.g. `_PeekableIterator[_ListIter[True, Int, ImmOrigin, True]]`): a list
        of `(mention, module_src, struct_name, type_args)`, where `mention` is
        the exact string the caller passed as that nested argument in
        `type_args` and the other three locate the struct's definition. Each
        nested struct is bound-checked and monomorphized here, and its definition
        is spliced into the wrapper's translation unit, so a by-value nested
        field keeps its real layout — the isolated TU resolves the mangled name
        against the definition in the same TU instead of erasing the mention to
        int64_t (see monomorphize.instantiate's splice note for the failure this
        fixes: the wrapper's own `next(self._inner)` refusal)."""
        tmpl = extract_struct_source(module_src, struct_name)
        if tmpl is None:
            return None
        targs = bind_type_args(tmpl, type_args)
        if targs is None:
            return None
        # A struct's `comptime` alias that a stdlib function computes (`comptime uint_type =
        # _uint_type_of_width[bit_width_of[Self.dtype]()]()`) takes its value here, so the fields
        # typed with it name the concrete dtype rather than staying erased. Done once on the
        # template so the instance object, its signature and its cache key all see the same text.
        tmpl = resolve_struct_aliases(tmpl, targs, module_src)
        # The same folding for references in the struct's METHOD bodies
        # (`FPUtils[Self.dtype].mantissa_width()`): the instance unit has no
        # definition of the referenced struct either, so the reference is
        # folded before monomorphization, where the home module's import map
        # still locates it. resolve_struct_aliases covers only the struct's
        # OWN `Self.<alias>` members; this covers every other struct mention.
        tmpl = resolve_fn_comptime_refs(tmpl, targs, module_src)
        # A struct METHOD whose `where` clause is disproved for these
        # arguments (`where conforms_to(T, Writable)` at a non-Writable T)
        # is not part of this instance: dropping it from the template
        # keeps the instance object from defining it (and from referencing
        # its undecided `conforms_to(...)` body at link time), and keeps it
        # out of the registered method table the caller builds from the
        # monomorphized text. Undecided clauses stay, as before.
        tmpl = _drop_disproved_struct_methods(tmpl, targs, module_src)
        # Slice 6: a bounded type parameter must conform before we instantiate.
        check_bounds(module_src, tmpl, targs)
        _validate_align_decorators_for_struct(module_src, tmpl, struct_name, targs)

        nested_defs, renames = [], []
        for mention, n_src, n_name, n_args in (nested or []):
            if mention not in type_args:
                return None
            n_tmpl = extract_struct_source(n_src, n_name)
            if n_tmpl is None:
                return None
            n_targs = bind_type_args(n_tmpl, n_args)
            if n_targs is None:
                return None
            check_bounds(n_src, n_tmpl, n_targs)
            n_mangled, n_concrete = mm.monomorphize_source(n_tmpl, n_targs)
            nested_defs.append(n_concrete)
            renames.append((mention, n_mangled))

        _, concrete = mm.monomorphize_source(tmpl, targs)
        # The `Writable` defaults are written for the instance's field types.
        _defaults = instance_default_methods(concrete, struct_name, type_args)
        if _defaults:
            tmpl = tmpl.rstrip() + '\n' + _defaults
            _, concrete = mm.monomorphize_source(tmpl, targs)
        # The instance is its own compilation unit: it sees the names its home module
        # imports, or a call to one of them (`mulhi` from std.gpu.intrinsics in a
        # method body) would bind to a weak stub that fails at run time.
        _imports = (_instance_import_text(module_src, concrete)
                    + _instance_comptime_text(module_src, concrete))
        # The objects THIS instance's own methods call (a struct method whose
        # parameter/annotation materialized another generic struct): the `.o`
        # only declares them, so the caller must link them too.
        _deps: list = []
        mangled, obj, _hit, cpp_obj = mm.instantiate(tmpl, targs, gcc=self.gcc,
                                                     arch=self.arch,
                                                     nested_defs=nested_defs,
                                                     renames=renames,
                                                     conformance_bases=_where_conformance_bases(module_src),
                                                     import_text=_imports,
                                                     links_out=_deps)
        fields, methods, anns = _struct_layout_anns(_imports + concrete, mangled)
        # `symbols`: what the TU ACTUALLY defined (`nm`). The caller registers
        # its externs and its `func_return_types` keys from this rather than
        # from a re-derived name, so a declaration and its definition cannot
        # disagree — which is not a hypothetical: an overloaded method is
        # suffixed by a hash of its real C parameter types, and those are not
        # recoverable from the erased view this module has. Empty set on a
        # re-entrant (cycle) instantiation, where no object was built; the
        # caller then falls back to the names it composes itself.
        symbols = sorted(_defined_symbols(obj)) if obj else []
        return {'name': mangled, 'fields': fields, 'methods': methods,
                'anns': anns, 'object': obj, 'cpp_object': cpp_obj,
                'symbols': symbols, 'nested_objects': _deps,
                'deferred_asserts': mm.deferred_asserts(mangled)}

    def elaborate_generic_struct_inferred(self, module_src: str, struct_name: str,
                                          arg_ctypes) -> dict:
        """`Struct(...)` with no bracket arguments: infer the type args from the
        constructor's own parameter annotations (`infer_struct_type_args`), then
        elaborate exactly as the explicit form does."""
        type_args = infer_struct_type_args(module_src, struct_name, arg_ctypes)
        if type_args is None:
            return None
        return self.elaborate_generic_struct(module_src, struct_name, type_args)

    def elaborate_overload_call(self, module_src: str, fn_name: str, arg_ctypes,
                                qualifier: str = '') -> dict:
        """Resolve an overloaded call (slice 4): pick the `fn_name` overload whose
        parameter types match the argument C types, mangle it by signature, and
        compile that one concrete function (CAS-cached). Returns
        {symbol, object, ret, params} or None."""
        overloads = extract_overloads(module_src, fn_name)
        if not overloads:
            return None
        # An argument whose C type has no Mojo spelling (`None`) equals no
        # overload's parameter type, so it matches nothing and declines here.
        arg_mojo = [c_to_mojo(ct) for ct in arg_ctypes]
        chosen = None
        for src, ptypes, ret in overloads:
            # A candidate with bracket parameters is a GENERIC template: a plain
            # call cannot select it (it needs `name[...]()`), so it never matches
            # here. Matching it on an empty parameter list named `is_amd_gpu()`
            # after the generic overload `is_amd_gpu[subarch]()` (both have no
            # value parameters), and its instance was emitted under a symbol
            # nothing defines.
            if type_param_names(src):
                continue
            if ptypes == arg_mojo:
                chosen = (src, ptypes, ret)
                break
        if chosen is None:
            # No overload matches the argument types — do NOT silently pick the
            # first (review finding #4); let the caller fall through / error.
            return None
        src, ptypes, ret = chosen
        # Sanitize the signature suffix to a valid C identifier (parametric param
        # types like List[Int] contain []/, which are illegal in a C symbol) —
        # INJECTIVELY, via the same length-prefixed encoding `mangle` uses. The
        # previous `safe_suffix('_'.join(ptypes))` was ambiguous segmentation
        # with a lossy escape, so `['A_B']` and `['A', 'B']` named one symbol.
        # An overload with NO parameters is named as the definer names it: an
        # overloaded free function's definition takes the bare name when its
        # parameter list is empty (codegen's overload suffix of [] is ''), so the
        # call names the bare symbol too. `mangle_signature`'s `__void` names
        # nothing.
        mangled = mm.mangle_signature(fn_name, ptypes) if ptypes else fn_name
        # The defining module's qualifier is part of the symbol the object EXPORTS, so
        # the call site and the object name the same function (the call site used to
        # prefix the qualifier after the object was built under the bare name).
        if qualifier:
            mangled = qualifier + '_' + mangled
        renamed = re.sub(rf'\b(fn|def)\s+{re.escape(fn_name)}\b', rf'\1 {mangled}', src, count=1)
        try:
            # An overload instance is an isolated unit too, so a module-level
            # `comptime` constant its body reads must be carried in. Only that
            # half of the preamble a generic instance gets
            # (`_instance_import_text` + `_instance_comptime_text`): this path
            # has never added the home module's imports to its unit, and this
            # does not change its import resolution.
            obj, _hit = mm.compile_fn(
                renamed, gcc=self.gcc, arch=self.arch,
                prelude_text=_instance_comptime_text(module_src, renamed))
        except Exception:
            # The extracted single-function source can contain a bracketed call
            # to a SIBLING overload of the same name -- `std/bit/mask.mojo`'s
            # plain `splat` body is `Int(splat[.int](Scalar[.bool](value)))`,
            # and the standalone snippet cannot define that sibling, so
            # emit_calls' ownership-scoped refusal raises ("a bracketed call
            # splat[...]() needs link-mode specialisation"). The SYMBOL and the
            # SIGNATURE come from the mangling above, not from this object, and
            # `_emit_generic_instantiation` already tolerates object=None (a
            # recursive-cycle instantiation returns it). Declining here instead
            # threw away the correctly-mangled symbol and left every importer
            # call site on the unsuffixed name the definer never emits.
            from mojo.middle import types as _mtypes
            _mtypes._debug_note('overload object compile failed')
            obj = None
        return {'symbol': mangled, 'object': obj,
                'ret': _mojo_type(ret) if ret else 'void',
                'params': [_mojo_type(p) for p in ptypes]}

    def elaborate_generic_call_inferred(self, module_src: str, fn_name: str, arg_ctypes,
                                        origin_module: str | None = None,
                                        arg_mojo_types=None,
                                        generic_paths: dict | None = None,
                                        generic_struct_paths: dict | None = None) -> dict:
        """Like elaborate_generic_call but infers the type args from the call
        argument C types (slice 2): `box(42)` with no explicit `[Int64]`.

        `generic_struct_paths` is threaded through unchanged. It was DROPPED here
        at first, which is why every INFERRED generic instance got none while a
        bracketed one got them — measured: `_insertion_sort` (a bare sibling
        call inside the sort instance's TU) instantiated with `gsp=None` while
        `sort`/`_quicksort` got `{'Span': 'span.mojo'}`. Without it that unit
        never registers `Span`, so `span.as_ref()` composes the builtin
        `Span_as_ref` and the sort silently does nothing."""
        tmpl = extract_fn_source(module_src, fn_name, arg_count=len(arg_ctypes),
                                 arg_ctypes=arg_ctypes)
        if tmpl is None:
            return None
        type_args = infer_type_args(tmpl, arg_ctypes, arg_mojo_types)
        if type_args is None:
            return None
        try:
            return self.elaborate_generic_call(module_src, fn_name, type_args,
                                               arg_count=len(arg_ctypes),
                                               arg_ctypes=arg_ctypes,
                                               origin_module=origin_module,
                                               generic_paths=generic_paths,
                                               generic_struct_paths=generic_struct_paths)
        except ConformanceError:
            # A conformance failure inferred from an ERASED argument type is
            # a fact about this codegen's C representation, not about the
            # Mojo source: `tanh(x[i])` on a `Span[Float32]` lowers its
            # argument to `char` (untracked byte element) or `int64_t` (SIMD
            # erasure), `c_to_mojo` reads either as `Int`, and enforcing the
            # `where dtype.is_floating_point()` clause then rejects a valid
            # float call. Six real stdlib files hit exactly that
            # (`std/random/philox.mojo:300`, `test/math/test_{erf,exp,ldexp,
            # math,tanh}.mojo`).
            #
            # A caller that supplies the type args EXPLICITLY (`f[T](...)`)
            # states them, so the diagnostic there is provable and
            # `elaborate_generic_call` still raises it. Here, when ANY
            # argument's C type is a placeholder, decline: the caller falls
            # through to its nominal stub exactly as when no instantiation
            # could be inferred.
            #
            # The exception to that decline is an argument whose MOJO type
            # the caller proved from syntax (`arg_mojo_types`): the binding
            # then came from a proof, not from an erased C spelling, so a
            # violation is a fact about the source. `S *` is not specific
            # (a bare struct pointer names no Mojo type to `c_to_mojo`), but
            # a local proven `S[NotMovable]` binds `I` exactly, and declining
            # here accepted `needs_iterator(s)` silently (moco_4400). An
            # argument with neither proof still declines, as above.
            _unproven = False
            for _ci in range(len(arg_ctypes)):
                if inferred_ctype_is_specific(arg_ctypes[_ci]):
                    continue
                _camo = None
                if arg_mojo_types and _ci < len(arg_mojo_types):
                    _camo = arg_mojo_types[_ci]
                if not _camo:
                    _unproven = True
                    break
            if _unproven:
                return None
            raise


def _collect_comptime_aliases(sd):
    aliases = {}
    try:
        for k, v in (getattr(sd, 'comptime_aliases', None) or {}).items():
            aliases[k] = v
        for fld in (getattr(sd, 'fields', None) or []):
            if isinstance(fld, AssignStmt) and isinstance(getattr(fld, 'target', None), IdentExpr):
                aliases.setdefault(fld.target.name, fld.value)
            if isinstance(fld, ComptimeVarStmt):
                name = getattr(fld, 'target', None)
                if isinstance(name, str):
                    aliases.setdefault(name, getattr(fld, 'value', None))
    except Exception:
        pass
    return aliases


def _fn_type_param_bounds(fn):
    bounds = {}
    # comptime_params may be strings or richer; try to parse annotations
    for p in (getattr(fn, 'comptime_params', None) or []):
        if isinstance(p, str):
            bounds[p] = None
        elif isinstance(p, (list, tuple)) and p:
            bounds[p[0]] = p[1] if len(p) > 1 else None
    anns = getattr(fn, 'comptime_param_annotations', None) or {}
    for k, v in anns.items():
        if v:
            bounds[k] = v
    # parse from params-like bracket info not directly stored except comptime_params names
    # also try parsing fn text? not available. Use comptime_param_annotations if present.
    return bounds


def _is_member_type_ref(type_ann):
    # "Box[T].R" or "pkg.Box[T].R" - simple detection
    if not isinstance(type_ann, str):
        return None
    s = type_ann.strip()
    if '.' not in s or '[' not in s:
        return None
    # split last .member
    base_part, _, member = s.rpartition('.')
    if not member or '[' not in base_part:
        return None
    bname, bargs = _split_base_type_args(base_part)
    return (bname, bargs, member, base_part)


def check_signature_binding_evidence(module_src, fn, module_stmts=None):
    """Detect unprovable constrained comptime member uses in signature types."""
    if module_stmts is None:
        try:
            module_stmts = Parser(py_tokenize(module_src)).parse_module()
        except Exception:
            return
    struct_map = {}
    for st in module_stmts:
        if isinstance(st, StructDef):
            struct_map[st.name] = st
    fn_bounds = _fn_type_param_bounds(fn)
    # collect known conforms_to facts from fn bounds: e.g. T: CopyableT
    known = {}
    for p, b in fn_bounds.items():
        if isinstance(b, str) and b:
            known[p] = [x.strip() for x in b.replace('&',',').split(',') if x.strip()]
    # also parse comptime params from function signature text if possible? not needed
    annotations = []
    rt = getattr(fn, 'return_type', None)
    if isinstance(rt, str):
        annotations.append(rt)
    for n, t in (getattr(fn, 'params', None) or []):
        if isinstance(t, str):
            annotations.append(t)
    for ann in annotations:
        ref = _is_member_type_ref(ann)
        if not ref:
            continue
        bname, bargs, member, base_part = ref
        sd = struct_map.get(bname)
        if sd is None:
            continue
        aliases = _collect_comptime_aliases(sd)
        if member not in aliases:
            continue
        val = aliases[member]
        # If alias value is a generic type application like NeedsCopy[T], check its bounds
        try:
            val_text = _expr_constraint_text(val) if not isinstance(val, str) else val
        except Exception:
            val_text = ''
        # parse val_text as Type[Args]
        vb, vargs = _split_base_type_args(val_text)
        if not vargs:
            continue
        target_sd = struct_map.get(vb)
        target_src = extract_struct_source(module_src, vb)
        if target_sd is None or target_src is None:
            continue
        # bind target params to vargs, substituting function's type params
        try:
            tparams = type_param_names(target_src) or []
        except Exception:
            tparams = []
        # Build bindings mapping target params to concrete or fn params
        t_bind = {}
        for i, tp in enumerate(tparams):
            if i < len(vargs):
                t_bind[tp] = vargs[i]
        # Also map struct's own params in bargs context
        sparams = []
        try:
            stmpl = extract_struct_source(module_src, bname)
            sparams = type_param_names(stmpl) if stmpl else []
        except Exception:
            sparams = []
        s_bind = {}
        for i, sp in enumerate(sparams):
            if i < len(bargs):
                s_bind[sp] = bargs[i]
        # resolve vargs through s_bind
        resolved_targs = []
        unproven = False
        for i, tp in enumerate(tparams):
            if i >= len(vargs):
                break
            arg = vargs[i]
            arg_resolved = s_bind.get(arg, arg)
            # check target bound for tp
            try:
                bounds = parse_bounds(target_src)
            except Exception:
                bounds = {}
            bound = bounds.get(tp)
            if not bound:
                resolved_targs.append(arg_resolved)
                continue
            # if arg_resolved is a function type param, see if fn proves it satisfies bound
            if arg_resolved in known:
                k = set(known.get(arg_resolved) or [])
                # simple check: bound name present
                if bound in k:
                    resolved_targs.append(arg_resolved)
                    continue
                # try conforms_to via known bases? limited
            elif arg_resolved not in fn_bounds:
                # concrete type: check conformance directly
                ok, _ = check_conformance(module_src, arg_resolved, bound)
                if ok:
                    resolved_targs.append(arg_resolved)
                    continue
            # unproven
            unproven = True
            break
        if unproven:
            raise RuntimeError(
                "error: invalid bindings in signature: lacking evidence to prove correctness\n"
                "note: add a trailing 'where' clause to the function declaration"
            )



def _fn_known_bounds(fn, module_src, module_stmts):
    known = {}
    # from comptime_param_annotations
    for k, v in (getattr(fn, 'comptime_param_annotations', None) or {}).items():
        if isinstance(v, str) and v:
            known.setdefault(k, set()).update(x.strip() for x in v.replace('&',',').split(',') if x.strip())
    # try to parse comptime params text from source? not easy. also check comptime_params elements
    for p in (getattr(fn, 'comptime_params', None) or []):
        if isinstance(p, (list, tuple)) and len(p) >= 2 and isinstance(p[1], str):
            known.setdefault(p[0], set()).update(x.strip() for x in p[1].replace('&',',').split(',') if x.strip())
    # fallback: parse from function signature line in module_src
    try:
        # find "def fnname[" in module_src
        name = getattr(fn, 'name', '')
        if name:
            # simple regex
            m = re.search(rf'\bdef\s+{re.escape(name)}\s*\[([^\]]*)\]', module_src)
            if m:
                inner = m.group(1)
                # split params
                for part in gimple_exprtypes_split_commas(inner):
                    part = part.strip()
                    if ':' in part:
                        pn, pb = part.split(':', 1)
                        pn = pn.strip().lstrip('*')
                        pb = pb.strip()
                        if pn and pb:
                            known.setdefault(pn, set()).update(x.strip() for x in pb.replace('&',',').split(',') if x.strip())
    except Exception:
        pass
    return known


def gimple_exprtypes_split_commas(s):
    # local fallback
    out, depth, cur = [], 0, []
    for c in s:
        if c in '([{': depth += 1
        elif c in ')]}': depth -= 1
        if c == ',' and depth == 0:
            out.append(''.join(cur)); cur=[]
        else:
            cur.append(c)
    if cur: out.append(''.join(cur))
    return out


def _walk_nodes(node) -> list:
    """Every node under `node` (lists and dicts descended, the node itself
    included), preorder. An eager LIST for the reason `_ancestors_with_paths`
    gives (a recursive generator is not linkable in the self-host build)."""
    out = []
    _walk_nodes_into(node, out)
    return out


def _walk_nodes_into(node, out: list) -> None:
    if node is None:
        return
    if isinstance(node, list):
        for x in node:
            _walk_nodes_into(x, out)
        return
    out.append(node)
    if isinstance(node, dict):
        for v in node.values():
            _walk_nodes_into(v, out)
        return
    try:
        fields = getattr(node, '__dataclass_fields__', None)
        if fields:
            for f in fields:
                _walk_nodes_into(getattr(node, f), out)
            return
    except Exception:
        pass
    # fallback common attrs
    for attr in ('body','then_body','else_body','elifs','value','args','kwargs','func','obj','target','iterable','condition','left','right','operand','elements'):
        if hasattr(node, attr):
            try:
                _walk_nodes_into(getattr(node, attr), out)
            except Exception:
                pass


def check_method_call_evidence(module_src, fn, module_stmts=None):
    if module_stmts is None:
        try:
            module_stmts = Parser(py_tokenize(module_src)).parse_module()
        except Exception:
            return
    struct_map = {}
    for st in module_stmts:
        if isinstance(st, StructDef):
            struct_map[st.name] = st
    # param name -> type annotation string
    param_types = {}
    for n, t in (getattr(fn, 'params', None) or []):
        if isinstance(n, str) and isinstance(t, str):
            param_types[n] = t
    known_bounds = _fn_known_bounds(fn, module_src, module_stmts)
    # build a conforms_to predicate based on known bounds (conservative)
    bases = _where_conformance_bases(module_src)
    def _known_conforms(t, tr):
        # t may be a fn type param name
        if t in known_bounds:
            ks = known_bounds[t]
            if tr in ks:
                return True
            # ancestor check via bases: if t known to conform to X and X conforms to tr
            for k in list(ks):
                try:
                    if conforms_to(k, tr, bases) is True:
                        return True
                except Exception:
                    pass
        # concrete type
        try:
            if conforms_to(t, tr, bases) is True:
                return True
        except Exception:
            pass
        return None

    for node in _walk_nodes(getattr(fn, 'body', None)):
        if not isinstance(node, CallExpr):
            continue
        func = getattr(node, 'func', None)
        if not isinstance(func, MemberExpr):
            continue
        obj = getattr(func, 'obj', None)
        if not isinstance(obj, IdentExpr):
            continue
        recv_type = param_types.get(obj.name)
        if not recv_type:
            continue
        rb, rargs = _split_base_type_args(recv_type)
        sd = struct_map.get(rb)
        if sd is None:
            continue
        method_name = func.member
        # find method in struct
        mdef = None
        for m in (getattr(sd, 'methods', None) or []):
            if getattr(m, 'name', None) == method_name:
                mdef = m
                break
        if mdef is None:
            continue
        mw = getattr(mdef, 'where_clause', None)
        if mw is None:
            continue
        mw_text = _expr_constraint_text(mw) if not isinstance(mw, str) else mw
        # substitute struct type params with rargs
        bindings = {}
        try:
            stmpl = extract_struct_source(module_src, rb)
            sparams = type_param_names(stmpl) if stmpl else []
            for i, sp in enumerate(sparams):
                if i < len(rargs):
                    bindings[sp] = rargs[i]
                    bindings[f'Self.{sp}'] = rargs[i]
        except Exception:
            pass
        mw_text = _substitute_constraint_text(mw_text, bindings)
        try:
            st = eval_const_bool_state(Parser(py_tokenize(mw_text))._parse_expr(0), {}, conforms_to_pred=_known_conforms)
        except Exception:
            st = None
        if st == CONST_FALSE or st is None or st == -1:
            # If provably false or undecidable given known bounds in generic context -> lacking evidence
            # "do not report on unknown evidence" in general, but for this specific call in generic
            # context with insufficient bounds we must report lacking evidence per case 4/5.
            if st == CONST_TRUE:
                continue
            raise RuntimeError("lacking evidence to prove correctness")



#: Subject type names the evidence checker cannot inspect: concrete builtin
#: scalars and runtime types the module does not declare. A substituted
#: where-clause subject naming one of these is a concrete type, so absence of
#: evidence cannot be decided — the caller must keep the conservative accept.
_INSPECTION_UNKNOWN_SUBJECTS = frozenset({
    'Bool', 'Int', 'UInt', 'String',
    'Float16', 'Float32', 'Float64', 'Float128', 'BFloat16',
    'Int8', 'Int16', 'Int32', 'Int64', 'Int128',
    'UInt8', 'UInt16', 'UInt32', 'UInt64', 'UInt128',
    'IntLiteral', 'FloatLiteral', 'StringLiteral', 'BoolLiteral',
    'SIMD', 'Scalar', 'NoneType', 'Object',
})


def _constraint_subject_is_inspectable(module_src: str, subject: str, fn_bounds: dict) -> bool:
    """Is a where-clause subject decidable? A generic parameter name carried in
    `fn_bounds`, a declared struct, or a bare identifier the checker can name is
    inspectable; a builtin scalar the module does not declare is not."""
    s = (subject or '').strip()
    if not s:
        return False
    if s in fn_bounds:
        return True
    sd, _info = _find_struct_def(module_src, s)
    if sd is not None:
        return True
    if s in _INSPECTION_UNKNOWN_SUBJECTS:
        return False
    # A qualified/parameterised spelling names a type the checker cannot look
    # up here; a plain identifier is a type variable with no stated bounds.
    return bool(re.match(r'^[A-Za-z_]\w*$', s))


def _where_subjects_inspectable(where_text: str, module_src: str, fn_bounds: dict) -> bool:
    """Can every `conforms_to` subject in `where_text` be inspected? An
    unparseable clause answers True: the implication check below then takes its
    own conservative accept."""
    try:
        atoms = _constraint_atoms(_parse_constraint_expr(where_text))
    except Exception:
        return True
    if atoms is None:
        return True
    subjects = set()

    def _collect(a):
        if a is None:
            return
        k = a[0]
        if k == 'conforms':
            subjects.add(a[1])
        elif k in ('and', 'or'):
            _collect(a[1])
            _collect(a[2])
        elif k == 'not':
            _collect(a[1])

    _collect(atoms)
    return all(_constraint_subject_is_inspectable(module_src, s, fn_bounds)
               for s in subjects)


def _is_trait_like_bound(module_src, name):
    """Is `name` a trait-like bound (declared trait or used as a base) rather
    than a value-parameter bound such as `Int` or the catch-all `AnyType`?"""
    tb = _where_conformance_bases(module_src)
    if name in tb:
        return True
    return any(name in v for v in tb.values())


def _trait_bound_evidence(module_src, arg, trait, fn_bounds):
    """'proven' | 'unproven' | 'unknown' for a single conjunct `trait`."""
    trait = (trait or '').strip()
    if not trait:
        return 'proven'
    if not _is_trait_like_bound(module_src, trait):
        # A value parameter bound (`n: Int`) or a catch-all (`AnyType`) is not
        # a conformance the checker can decide; accept it.
        return 'unknown'
    if arg in fn_bounds:
        # The supplied type argument is itself a function type parameter: the
        # bound is proven when the enclosing function carries it.
        return 'proven' if trait in (fn_bounds.get(arg) or ()) else 'unproven'
    base, aargs = _split_base_type_args(arg)
    sd, _info = _find_struct_def(module_src, base)
    if sd is None:
        # builtin / imported / precompiled struct, or a plain identifier: the
        # checker cannot inspect the base list and must keep accepting.
        return 'unknown'
    # The struct's own bracket parameters, substituted from `arg`'s arguments
    # before asking whether the enclosing function's bounds imply a where text.
    tmpl_src = extract_struct_source(module_src, sd.name) or ''
    sparams = type_param_names(tmpl_src) or []
    bindings = {}
    for i, sp in enumerate(sparams):
        if i < len(aargs):
            bindings[sp] = aargs[i]
            bindings[f'Self.{sp}'] = aargs[i]
    assumption = ' and '.join(
        f'conforms_to({p}, {t})'
        for p in sorted(fn_bounds) for t in sorted(fn_bounds.get(p) or ()))

    def _conditional(wtext):
        sub_where = _substitute_constraint_text(wtext.strip(), bindings).strip()
        # A subject the checker cannot inspect (e.g. CondCopyable[Int] ->
        # conforms_to(Int, Copyable)) must not be reported.
        if not _where_subjects_inspectable(sub_where, module_src, fn_bounds):
            return 'unknown'
        implied = _constraint_implied_for_evidence(
            sub_where, assumption, module_src, bindings, strict=True)
        return 'proven' if implied else 'unproven'

    bc_items = list(getattr(sd, 'base_constraints', None) or [])
    if not bc_items:
        bc_items = [(_as_str(b), '') for b in (getattr(sd, 'bases', None) or [])]
    # Direct bases first.
    for bname, wtext in bc_items:
        bb, _btargs = _split_base_type_args(_as_str(bname))
        if bb != trait:
            continue
        wt = _as_str(wtext).strip()
        # Unconditional direct base: trivially satisfied.
        return 'proven' if not wt else _conditional(wt)
    # Not a direct base: resolve it through the ancestor graph.
    trait_bases = _where_conformance_bases(module_src)
    for bname, wtext in bc_items:
        for anc, aw, _path in _ancestors_with_paths(
                _as_str(bname), wtext or '', trait_bases, {}):
            if anc == trait:
                wt = (aw or '').strip()
                # Unconditional in the current model.
                return 'proven' if not wt else _conditional(wt)
    # No path exists (Copyable/Movable are derived from fields), so absence of
    # evidence is not evidence of non-conformance.
    return 'unknown'


def type_arg_bound_evidence(module_src, template_src, param, arg, fn_bounds):
    """'proven' | 'unproven' | 'unknown' for ARG satisfying PARAM's bound.

    `fn_bounds` is the enclosing function's type-parameter facts,
    `{param_name: {trait, ...}}` (the shape `_fn_known_bounds` returns).
    Conservative by construction: only a requirement the checker can DECIDE is
    reported ('unproven'); anything it cannot inspect answers 'unknown' and the
    caller accepts it, so imported/builtin/stdlib types are never rejected on
    the absence of evidence.
    """
    bounds = parse_bounds(template_src or '')
    bound = bounds.get(param)
    if not bound:
        # No bound for the parameter: nothing to satisfy.
        return 'proven'
    conjuncts = [c.strip() for c in str(bound).replace('&', ',').split(',') if c.strip()]
    if not conjuncts:
        return 'unknown'
    verdicts = [_trait_bound_evidence(module_src, (arg or '').strip(), c, fn_bounds)
                for c in conjuncts]
    if any(v == 'unproven' for v in verdicts):
        return 'unproven'
    if all(v == 'proven' for v in verdicts):
        return 'proven'
    return 'unknown'


def _instance_import_text(module_src: str, body_src: str) -> str:
    """The home module's absolute imports, narrowed to the names the instance body
    CALLS PLAIN (`name(...)`): a non-generic function the body needs, which would
    otherwise bind to a weak stub. A generic call is written with brackets
    (`bitcast[...]`), and that call already resolves through the path it always
    took; importing its generic definition changes that resolution, so it is left
    out.

    A PascalCase name the body reads as a MEMBER BASE (`CurrentPlugin.exp_fn`,
    `CurrentPlugin.tanh_fn[dtype, width].value()`) is kept for the same reason:
    in an ordinary module that import is what registers the name as an imported
    symbol, and the member read then lowers through the imported-class-attr
    path. Dropping it made the isolated unit resolve the name as a bare module
    marker instead, so the read fell to a runtime dispatch getattr that aborts
    with `AttributeError: exp_fn` (CODEGEN_plugin_hook_comptime_if_not_folded)
    where the same body in a normal module reads the unresolved-import stub.
    Lowercase member bases are instance variables (`buffer.flush()`), not
    imported types, so they stay out, as do bracketed generic callees above."""
    out = ['from %s import %s' % (mod, ', '.join(parts))
           for mod, parts in _instance_import_pairs(module_src, body_src)]
    return ('\n'.join(out) + '\n\n') if out else ''


def _member_base_names(body_src: str) -> set:
    """The PascalCase names `body_src` reads as a member base (`Name.member`):
    imported types and comptime type aliases (`CurrentPlugin.exp_fn`), as
    opposed to lowercase instance variables (`buffer.flush()`), whose members
    are instance state, not imports."""
    return {n for n in re.findall(r'(?<![.\w])([A-Za-z_]\w*)\s*\.', body_src)
            if n[:1].isupper()}


def _instance_import_pairs(module_src: str, body_src: str) -> list:
    """The home module's absolute imports an instance unit carries, as
    `(module, [kept import parts])` in source order — the pairs
    `_instance_import_text` renders, and the pairs `elab_intu` registers on
    the caller generator when it materializes an instantiation in-TU (that
    TU defines the instantiation, so it must resolve the home module's
    member-base imports the same way the isolated unit does; both routes
    consuming one narrowing keeps them from drifting apart)."""
    plain = set(re.findall(r'(?<![.\w])([A-Za-z_]\w*)\s*\(', body_src))
    plain |= _member_base_names(body_src)
    out = []
    for stmt in _module_import_lines(module_src):
        m = re.match(r'^from\s+([\w.]+)\s+import\s+\(?([^)]*)\)?\s*$', stmt.replace('\n', ' '))
        if not m:
            continue
        keep = []
        for part in m.group(2).split(','):
            part = part.strip()
            if not part:
                continue
            name = part.split(' as ')[0].strip()
            _alias = part.rsplit(' as ', 1)[-1].strip() if ' as ' in part else name
            if name in plain or _alias in plain:
                keep.append(part)
        if keep:
            out.append((m.group(1), keep))
    return out


def _module_import_lines(module_src: str) -> list:
    """The module's top-level import statements (see `_toplevel_statements`)."""
    out = []
    for text in _toplevel_statements(module_src):
        if not re.match(r'^(from|import)\s', text):
            continue
        if not re.match(r'^from\s+\.', text):
            out.append(text)
    return out


def _toplevel_statements(module_src: str) -> list:
    """Every top-level STATEMENT of `module_src`, as source text — one entry per
    statement, starting at column 0, with a statement whose brackets stay open
    kept whole.

    One reader for the two textual scans an isolated instance's source text is
    built from (the module's imports, and its foldable module `comptime`
    constants): both must ignore lines inside a triple-quoted string, and both
    must see only statements that START at column 0 — an indented line belongs
    to a body, and a body's imports/comptime declarations are not the module's.
    A trailing `\\` continuation is not handled; no stdlib module uses one for
    a statement this file reads."""
    out = []
    lines = module_src.splitlines()
    in_doc = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.count('"""') % 2 == 1:
            in_doc = not in_doc
            i += 1
            continue
        if in_doc:
            i += 1
            continue
        if not line or line[:1].isspace():
            i += 1
            continue
        stmt = [line]
        while _open_bracket_depth('\n'.join(stmt)) > 0 and i + 1 < len(lines):
            i += 1
            stmt.append(lines[i])
        out.append('\n'.join(stmt))
        i += 1
    return out


def _open_bracket_depth(text: str) -> int:
    """How many `(`, `[` or `{` `text` leaves unclosed. Brackets inside a
    comment or a string are counted as brackets: the only readers are textual
    statement scans over module-level source, where an unbalanced bracket
    inside a string is not a shape any stdlib module has, and under-counting
    would silently split a statement in half."""
    depth = 0
    for ch in text:
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
    return depth


#: A top-level `comptime NAME [: Type] = <value>` declaration. The `(?!=)`
#: tail keeps `==` out; the name is read for the mention test.
_TOPLEVEL_COMPTIME_RE = re.compile(
    r'^comptime\s+([A-Za-z_]\w*)\s*(?::[^=]*)?=(?!=)\s*(.*)$')


def _toplevel_comptime_decls(module_src: str) -> list:
    """`(name, source text)` of every top-level `comptime` declaration.

    A function rather than an export of the pattern: the self-built compiler
    reads another module's compiled-regex global as 0."""
    decls = []
    for text in _toplevel_statements(module_src):
        m = _TOPLEVEL_COMPTIME_RE.match(text)
        if m:
            decls.append((m.group(1), text))
    return decls


def _module_comptime_lines(module_src: str, body_src: str) -> list:
    """The home module's top-level FOLDABLE `comptime NAME = <value>`
    declarations that `body_src` mentions, as source text.

    An isolated instance is its own translation unit: it holds the template's
    own body and the module's imports, and nothing else. So a module-level
    `comptime` constant the body reads (`std/builtin/sort.mojo`'s
    `insertion_sort_threshold`) reached codegen as an UNDECLARED name and every
    read of it emitted `(int64_t)0  /* ct param or undeclared */` — the
    `len < 32` small-sort branch of `_quicksort` was dead. Splicing the
    declaration into the unit makes it take the SAME route a module constant
    takes in an ordinary module: module_gen's top-level `ComptimeVarStmt` scan
    folds it into `gen._comptime_vals` and the IdentExpr read answers its
    value.

    Only declarations whose value FOLDS are spliced (`eval_const` over the
    parsed node, under the values folded so far), so the unit never gains a
    name whose value this file cannot state, and a generic comptime alias
    (one with bracket parameters) is left out — it is a template, not a
    value.

    A declaration defined from another (`comptime LIMIT2 = LIMIT + 1`) folds
    only under the earlier declaration's value, and the unit's own pre-fold
    has the same need, so the dependency is spliced with it: the needed set
    is the names `body_src` reads plus, transitively, the module comptime
    names those declarations' texts read, emitted in source order. The
    closure is computed textually first, so only declarations in it are
    parsed — the cost stays proportional to what the body uses.
    """
    decls = _toplevel_comptime_decls(module_src)
    if not decls:
        return []
    needed = set()
    for name, _text in decls:
        if re.search(r'(?<![\w.])%s(?!\w)' % re.escape(name), body_src):
            needed.add(name)
    if not needed:
        return []
    deps_of = {name: set(re.findall(r'(?<![\w.])([A-Za-z_]\w*)', text))
               for name, text in decls}
    changed = True
    while changed:
        changed = False
        for name in list(needed):
            for dep in deps_of.get(name, ()):
                if dep in deps_of and dep not in needed:
                    needed.add(dep)
                    changed = True
    out = []
    values = {}
    for name, text in decls:
        if name not in needed:
            continue
        try:
            stmts = Parser(py_tokenize(text + '\n')).parse_module()
        except Exception:
            continue
        if len(stmts) != 1 or not isinstance(stmts[0], ComptimeVarStmt):
            continue
        if getattr(stmts[0], 'comptime_params', None):
            continue
        value = eval_const(stmts[0].value, dict(values))
        if value is None:
            continue
        values[name] = value
        out.append(text)
    return out


def _instance_comptime_text(module_src: str, body_src: str) -> str:
    """`_module_comptime_lines` as the source-text PRELUDE an instance's unit
    takes, or ''. Empty when the body reads no foldable module constant, which
    is every instance whose key and text must stay exactly as they were."""
    lines = _module_comptime_lines(module_src, body_src)
    return ('\n'.join(lines) + '\n\n') if lines else ''


def _module_import_text(module_src: str) -> str:
    """The module's top-level ABSOLUTE import statements, as source text (a
    parenthesised import spanning lines is kept whole). Relative imports are left
    out: an instance is compiled without a file path, so they cannot resolve.
    Lines inside a triple-quoted string (a docstring) are not statements."""
    out = [t for t in _module_import_lines(module_src)
           if not re.match(r'^from\s+\.', t)]
    return ('\n'.join(out) + '\n\n') if out else ''
