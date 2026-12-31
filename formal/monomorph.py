#!/usr/bin/env python3
"""formal/monomorph.py — specialization discovery and instantiation for the
formal dylib path.  This is `doc/ABI.md` §Generics' "Stage 5", and it is the
whole of what that section names:

    A generic is not a single symbol; each instantiation is.  The boundary
    symbol for `Generic[Args]` is the monomorphized function, mangled as
    `Generic__method__<mangled-type-args>`, keyed in the CAS by `hash(template-id,
    concrete type args, comptime params)`.

Until now the compiled path monomorphized generics inline in its codegen and
this path did not monomorphize at all, so a module that declared only a generic
struct template (`std/collections/binary_heap.mojo`'s `BinaryHeap[T]`,
`std/stat/stat.mojo`'s seven `S_ISxxx[intable: Intable]`) had no boundary symbol
of any kind and was refused by the dylib export gate with
`formal/build.py::no_public_api_reason`'s "a parametric type has no single
boundary layout either".  That refusal is correct about the file and it is also
the second wall behind the 165-file row in
the `b8` round of `bugs/FORMAL_sweep_work_map.md` §4.1: past every codegen refusal
in `binary_heap.mojo`, the module-dylib build still failed there.

THE SHAPE OF THE ANSWER, and why it is a generated source file rather than a
new emitter path:

  * `demands(consumer, module_src)` — which instantiations of `module_src`'s own
    templates a consumer source asks for.  Demand-driven, so a module publishes
    the instantiations someone actually imports rather than a guessed universe.
  * `instantiate_all(module_src, demands)` — the CONCRETE source of each one,
    one mangled definition per instantiation, textually substituted by the one
    `monomorphize.py` already owns.
  * The caller compiles those concrete sources into the DEFINING module's own
    dylib, with that module's ABI prefix.  Everything downstream — the export
    table (`reflect.collect_exports_src`), `no_public_api_reason`'s gate, the
    method-symbol naming (`model.abi_method_symbol`), `_method_exports`, and the
    emitters — then sees ordinary concrete declarations and needs to know nothing
    about generics.  That is the point: a new emitter path would have had to
    agree with all five of those, and a generated definition cannot disagree with
    them because it goes through them.

WHAT IS REUSED, and why that is load-bearing rather than tidiness.  Per
CLAUDE.md the compiled path's monomorphizer is not to be reimplemented:

  * `reflect.export_exclusions`'s `EXCL_GENERIC` decides which declared names
    are templates.  `collect_exports_src` filters the export table through the
    SAME function, so the set this module instantiates and the set the gate
    excludes are one decision read twice, not two implementations.
  * `elaborate.extract_struct_source` / `extract_fn_source` /
    `type_param_names` pull one template's text out of a module, with the
    bracket-aware block-end rule (`_bracket_depth_by_line`) that a generic's
    multi-line header needs.
  * `monomorphize.mangle`, `safe_suffix` and `monomorphize_source` are THE
    mangling and THE instantiation.  A second mangling would be a second ABI
    spelling for one concept, and its failure mode is precisely the one
    `doc/ABI.md` §Generics exists to prevent: two instantiations, one trie
    entry, and a call that silently binds the wrong body.

All three are imported LAZILY, inside the functions that use them, and the reason
is `_export_entries`'s own note: each of them reaches `gimple_codegen`, which
drags the whole compiled backend in with it, and a formal build must not pay for
that on a path that does not need it.  On the dylib path it is already loaded
(`_export_entries` calls `import reflect` for exactly the export decision), so
this costs a dict lookup rather than a module.

WHAT IS REFUSED, and it is the safety property of the whole thing.  A type
argument must be a CONCRETE spelling — an identifier, a dotted name, or a nested
type application.  Anything computed is refused rather than mangled, because the
mangled name is the ABI: `Pair[t](0)` is not `Pair_Int` and publishing a symbol
under that name would bind every such call to whichever instantiation happened to
be built first.  A comptime specialization of a template defined in ANOTHER
module (`tile[2, 3](…)`) is likewise not a demand here — its bracket items are
values rather than types, and the local-specialization machinery
(`mojo/middle/comptime.specialization_args` on both backends) already owns the
answer for a template this unit compiles.  `bugs/FORMAL_generic_monomorph_scope.md`
records what that leaves.
"""

import functools
import hashlib
import os
import re
import copy
import textwrap

import fire_compiler as F


class MonomorphError(Exception):
    """A demand this module cannot satisfy, with the reason in one sentence."""


#: `{template: reason}` for the demands the build in flight could not satisfy —
#: one entry per template, the FIRST reason it failed with.
#:
#: A demand that fails leaves its call site carrying brackets, and the
#: bracketed-callee scan (`formal/build.py::check_module_symbols`) is what
#: refuses it. Without this table the scan can only say the generic
#: `specialization_call_refusal` — "a call arriving here asked for none" — which
#: is FALSE of a call whose bracket named a type argument perfectly well and
#: whose demand failed for a stated reason (arity, a non-concrete argument, or a
#: trait-bound violation). The scan asks this table first and uses the reason
#: when there is one, so the reader gets the diagnostic the instantiation owes
#: instead of a sentence about a missing demand.
#:
#: Module-level, like `formal/model.py::_MODULE_SYMBOLS` and for its reason: the
#: consumer (the scan) is in another module and holds no unit of its own. It is
#: cleared per UNIT (`clear_failed_demands`), because two modules compiled in
#: one process — a dylib and its dependent — must not answer for each other's
#: failed demands.
_FAILED_DEMANDS: dict = {}


def clear_failed_demands() -> None:
    """Forget the previous unit's failed demands. Called at the start of a build."""
    global _FAILED_DEMANDS
    _FAILED_DEMANDS = {}


def failed_demand_reason(template: str) -> str | None:
    """The reason `template`'s instantiation failed in this unit, or None.

    Asked by the bracketed-callee scan about the base name of a call it cannot
    bind; `None` means the failure (if any) is not one this module recorded, and
    the scan keeps its own generic refusal."""
    return _FAILED_DEMANDS.get(template)


def _record_failed_demands(failed) -> None:
    """`setdefault` each `(template, args, reason)` into `_FAILED_DEMANDS`.

    First reason wins, so the message is stable across the order the demand set
    happened to be walked in."""
    for name, _args, reason in failed or ():
        _FAILED_DEMANDS.setdefault(name, reason)


KIND_STRUCT = "struct"
KIND_FN = "def"

# ── derivations of a SOURCE, made once per distinct source ───────────────
#
# Two questions in this module are pure functions of a source TEXT and are each
# asked once per module of the consumer's import CLOSURE rather than once per
# source: `template_names` (below, via `formal/imports.py::
# module_templates_by_path`, which walks every module a module re-exports and
# asks each one which of its declared names are templates) and
# `all_instantiation_calls` (via `formal/imports.py::instantiation_demands`,
# once per imported module, for a consumer whose text is the same every time).
# Both derivations start by tokenizing and parsing the text, and both were
# paying for that once per walk rather than once per source.
#
# MEASURED, on `std/simd.mojo` (4 462 lines, 20 import statements, 84.3 s):
# `fire_compiler.py_tokenize` ran 7 335 times, 7 042 of them from
# `template_names` — one per (closure walk x module), the walk repeated once per
# imported module by `instantiation_demands` and again by
# `formal/build.py::_resolve_imports`. `cProfile` put 100.6 s of a 197.5 s
# instrumented build inside `py_tokenize_named`, i.e. 51% of the whole build, and
# `formal/model.py`'s walks — the thing the 2026-10-02 build-cost pass spent its
# budget on — came to 1.8 s of the 84 s. On `myinterpreter.py` the same shape is
# 7 re-parses of one 271 KB source, 0.68 s of a 2.7 s build.
#
# So this is not a cache of something that CHANGES: both answers are functions of
# the source text alone, and the text is the key. A build that edits a module's
# source reads a different key, which is why nothing here needs an invalidation
# argument (the same argument `formal/imports.py::module_statements` makes for its
# own content-keyed parse cache, and the one that doc's §3.1 makes about
# threading a table instead).
#
# KEYED BY A DIGEST, not by the text, and that is a memory decision rather than a
# speed one: holding the sources as keys would retain every module text of every
# build this process ever did, where `formal/imports.py::_SOURCE_TEXT` already
# holds them for the build in flight. blake2b over the source is 0.16 ms on a
# 200 KB module against the 13 ms parse it stands in for, and 16 bytes against
# 200 KB of retained key. A 128-bit digest is not a probabilistic answer to
# "which source is this" — two sources colliding on it would have to be found by
# an adversary, and the alternative that does not collide (the text itself) is
# the retention above.
#
# BOUNDED, FIFO, because this process is the sweep's: one file per build and one
# process per file today, but a bound is what keeps a long-lived one from growing
# without limit. The cap is far above one build's working set (~160 modules for
# `std/simd.mojo`'s closure), so a build never evicts what it is about to ask
# again, and an eviction is a re-derivation and never a wrong answer.
#
# KEYED BY THE QUESTION AS WELL AS THE SOURCE, which is not tidiness: the first
# version of this keyed on the digest alone, and a module that is asked BOTH
# questions about ITSELF — `template_names` and `all_instantiation_calls` share
# `module_source_text(path)` at `formal/imports.py::build_module_dylib` — then
# read one question's answer out of the other's slot. Measured as a crash on 4 of
# the 43 files of the byte-comparison spread
# (`'tuple' object has no attribute 'items'`, the cached template-name tuple read
# as a demand set), which is the whole reason the key carries `tag`.
_DERIVED: dict = {}
_DERIVED_CAP = 4096


@functools.lru_cache(maxsize=_DERIVED_CAP)
def _source_digest(src: str) -> bytes:
    """A `std.math` build asks 1.7 million questions about 1,500 sources."""
    return hashlib.blake2b(src.encode("utf-8", "surrogatepass"),
                           digest_size=16).digest()


def _derived_from_source(tag: str, src: str, compute, subkey=None):
    """`compute()` for `(tag, src, subkey)`, once per distinct triple.

    `compute` is called with no arguments and must be a function of `src` and
    `subkey` and nothing else — no module path, no parse tree, no mutable state
    of this process — because the cache is keyed on those ALONE.  Everything
    stored here is derived that way; the docstring above names the callers and
    each of their derivations is a `reflect`/`elaborate` question about source
    text.  `tag` names the QUESTION, so two questions about one source cannot
    read each other's answers, and `subkey` carries the two callers that ask a
    per-name question about a source (`template_kind` and `_template_source`,
    which `instantiate` asks in a row).
    """
    key = (tag, subkey, _source_digest(src))
    hit = _DERIVED.get(key)
    if hit is not None:
        return hit
    val = compute()
    if len(_DERIVED) >= _DERIVED_CAP:
        del _DERIVED[next(iter(_DERIVED))]      # FIFO: the oldest insertion
    _DERIVED[key] = val
    return val


# ── which declared names are templates ───────────────────────────────────


def template_names(src: str) -> list:
    """The GENERIC TEMPLATE names `src` declares, in declaration order.

    Read out of `reflect.export_exclusions`, which is the ONE place
    `doc/ABI.md`'s public-symbol rule is stated and the function
    `reflect.collect_exports_src` filters the export table through.  So the
    names this module instantiates are exactly the names the export rule
    excluded as `EXCL_GENERIC`, and a change to the rule moves both together.

    Not a second regex over the source: `_excluded_name_sets`'s own docstring
    records the one known imprecision of the rule it reads (a NESTED
    `def name[...]` puts the name in the template set), and duplicating the
    rule here would fork that imprecision into a second place to be wrong about.

    **Once per source text, not once per module of a closure.**  The question is
    a function of `src` alone, and `formal/imports.py::module_templates_by_path`
    asks it of every module in a re-export closure, once per imported module of
    the consumer — 7 042 tokenizations on `std/simd.mojo` where there are 160
    modules to ask about.  The measurement and the key are in the module-level
    note above `_DERIVED`; the answer is returned as a fresh `list` on every call
    so that a caller mutating what it got back cannot reach into the cached one.
    """
    return list(_derived_from_source("template_names", src,
                                     lambda: _template_names_of(src)))


def _private_template_defs_of(src: str) -> tuple:
    """Top-level `def name[...]` and `struct _Name[...]` templates in `src`,
    read off the AST — among them the ones the export rule files as `private`
    (which outranks `generic-template`, so `template_names` never
    returns them: measured on `std/builtin/_format_float.mojo`, only
    `FP` — `_write_float` is `private`).  One parse per source text
    through the same memo as every other derived answer."""
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — an unparsable source declares nothing
        return ()
    return tuple(sorted({st.name for st in stmts
                         if (isinstance(st, F.FunctionDef)
                             and getattr(st, "comptime_params", None))
                         or (isinstance(st, F.StructDef)
                             and st.name.startswith("_")
                             and getattr(st, "type_param_names", None))}))


def demandable_template_names(src: str) -> list:
    """`template_names(src)` plus the private templates the export rule
    excludes as `private` — the population an IMPORTER can ask for by name
    (step-22-c round 11, row 31).

    `template_names` stays the export rule's exact answer and every
    reader that asks the export question keeps asking it
    (`collect_exports_src`'s filter, the template-body drops, the
    existential-def exclusions).  But a demand is not an export: an
    importer that names `_write_float` — as `std/simd.mojo` does —
    asks for an instantiation of a declaration this source makes, and
    the demand readers keyed on `template_names` alone formed no
    demand for it at any level (measured: the concrete
    `_write_float` chain refused in the DEFINING module's build at its
    inner bare `probe_nan` call, because no `(W, dtype)` instantiation
    was ever demanded of `fmtlib` — bound, body and writer shape all
    irrelevant, the name itself invisible).  This is that union, for
    the demand readers only: `instantiation_demands`' closure walk,
    `own_demands`, the bare-inferred walk's own-template filter, the
    library-free edge rule and the dylib's own-name filters.

    A private STRUCT template is here for the same reason and one more: its
    uninstantiated body must not be compiled either.  Read as a concrete
    struct, `std.ffi`'s `_Global[StorageType, …]` was compiled with
    `Self.StorageType` naming nothing, and refused every importer of
    `std.ffi` for a body no call reaches."""
    extra = {n for n in _derived_from_source(
        "private_template_defs", src, lambda: _private_template_defs_of(src))
        if n not in set(template_names(src))}
    if not extra:
        return template_names(src)
    return sorted(set(template_names(src)) | extra)


def _template_names_of(src: str) -> tuple:
    """The body of `template_names`, computed once per source text: the export
    rule's generic names plus the variadic functions (`*args`), which are
    specialized per call-site arity.  The variadic scan parses `src`, so it
    lives INSIDE the memoized computation — outside it, every caller paid a
    whole-module parse per call (a bare-call walk asks once per call node)."""
    import reflect                                  # lazy — see the module docstring
    out = sorted(name for name, why in reflect.export_exclusions(src).items()
                 if why == reflect.EXCL_GENERIC)
    out = sorted(set(out) | {name for name, _fixed in _declaration_facts(src)[0]})
    return tuple(out)


# ── declaration facts: one parse per source, not one per ask ──────────────
#
# Three questions are answered off a source's top-level declarations, and each
# used to parse the whole source for itself — once per (closure walk x module):
#
#   * `_template_names_of` scans for variadic `def`s (`f(a, *rest)`);
#   * `formal/imports.py::instantiation_demands` scans the same declarations to
#     count a variadic function's FIXED parameters before the star, so a call's
#     extra-argument arity can be part of the demand;
#   * the same function scans the consumer and every module of the closure for
#     the STRUCT names its type-argument check compares.
#
# MEASURED on `std/python/bindings.mojo` (29 imports, a ~240-module closure):
# `cProfile` put 484 s of a 550 s build inside 7 047 `formal.build.parse_module`
# calls, 7 047 of them from `instantiation_demands` — the ask is once per
# (dep x module of that dep's closure), and the same file was parsed again for
# every dep.  The wall-clock cost was 149-248 s against 3.2 s when this walk was
# written, and it is what made the "largest swept file is classified in a
# bounded time" case go red under load (2026-11-12) — a real slowdown rather
# than contention, because the same command's CPU time was 214 s idle or not.
#
# One derivation per source text, keyed like every other `_derived_from_source`
# answer, makes it one parse per distinct source for the whole process.  It is
# the same fix, for the same reason, as the `_derived_from_source` note above:
# the answer is a function of the text alone, so nothing here needs an
# invalidation argument and a long-lived sweep cannot read a stale one.

def _declaration_facts_of(src: str) -> tuple:
    """`((variadic (name, fixed params), …), (struct name, …))` from ONE parse."""
    variadics: dict = {}
    structs: set = set()
    try:
        for st in _consumer_statements(src):
            if isinstance(st, F.StructDef):
                structs.add(st.name)
            elif isinstance(st, F.FunctionDef):
                fixed = 0
                var_name = None
                for pentry in getattr(st, "params", None) or []:
                    if not (isinstance(pentry, (list, tuple)) and pentry
                            and isinstance(pentry[0], str)):
                        continue
                    pname = pentry[0]
                    if pname.startswith("**"):
                        var_name = None
                        break
                    if pname.startswith("*"):
                        var_name = pname[1:] or pname
                        break
                    fixed += 1
                if var_name is not None:
                    variadics[st.name] = fixed
    except Exception:  # noqa: BLE001 — an unparsable source declares nothing
        return ((), ())
    return (tuple(sorted(variadics.items())), tuple(sorted(structs)))


def _declaration_facts(src: str) -> tuple:
    """`_declaration_facts_of(src)`, computed once per distinct source text."""
    return _derived_from_source("declaration_facts", src,
                                lambda: _declaration_facts_of(src))


def variadic_arities(src: str) -> dict:
    """`{name: fixed parameter count}` for every variadic `def` `src` declares.

    `def f(a: Int, *rest: Int)` is `{"f": 1}`: the number of positional
    parameters before the star, which is what turns a call with three arguments
    into the arity demand `__variadic_2_1__` (two extra beyond the one fixed).
    A `**kwargs` is not a positional variadic and is deliberately absent — the
    same rule `_template_names_of` applies when it decides which declarations
    are templates at all.
    """
    return dict(_declaration_facts(src)[0])


def declared_struct_names(src: str) -> frozenset:
    """The names of the top-level `struct` declarations `src` makes."""
    return frozenset(_declaration_facts(src)[1])


def variadic_demands(consumer_src: str, arities: dict, skip=()) -> dict:
    """`{name: [(arity spelling, …)]}` for `consumer_src`'s bare calls to
    variadic functions named in `arities`.

    The arity spelling is `__variadic_<extras>_<fixed>__`, the encoding
    `mangle`/`instantiate` read back (`formal/monomorph.py:691`), so this is the
    producer half of ONE spelling rather than a second rule.  `skip` is the
    names the caller's own unit compiles — a call to those is answered by the
    local-specialization machinery, exactly as `demands` skips `own`.

    The calls come out of `_consumer_facts`' index, so asking about the next
    module of a closure is a lookup of that module's names and not a walk of the
    consumer.  Before this helper existed each caller re-parsed the consumer per
    module of the closure and re-implemented the arity scan.
    """
    wanted = {n for n in (arities or ()) if n} - set(skip or ())
    if not wanted:
        return {}
    out: dict = {}
    for _seq, node in _consumer_facts(consumer_src).bare_calls(wanted):
        name = node.func.name
        fixed = arities[name]
        extras = len(getattr(node, "args", None) or []) - fixed
        if extras < 0:
            continue
        arity_args = (f"__variadic_{extras}_{fixed}__",)
        got = out.setdefault(name, [])
        if arity_args not in got:
            got.append(arity_args)
    return out


def joint_variadic_demands(consumer_src: str, module_src: str, templates,
                           own=()) -> dict:
    """`{name: [(bracket arg, …, arity tag), …]}` — the JOINT
    bracket×variadic demands `consumer_src` states on the variadic
    templates `module_src` declares (step-22-c round 9, row 27
    overload 3).

    A bracketed call to a variadic template (`tile3[[4, 2], 1](0, 6,
    3, 1, 9, wg=work_on)`) states TWO axes at one call site: the
    bracket arguments and the call's variadic arity.  Neither demand
    reader sees the other axis — `variadic_demands` reads only bare
    calls (`{}` here, measured), and the bracket readers carry no
    arity — so no joint demand existed at any level and the bracket
    clone published still-variadic.  This reader pairs them per call
    site: extras are what remains of the positional arguments after
    the fixed parameters and the trailing parameters not supplied by
    keyword (`extras = len(args) - fixed - (trailing - trailing_kw)`);
    a keyword naming anything but a trailing parameter states no
    joint demand here (the shape keeps today's refusal), as does a
    negative extras count.  Admission is `instantiate` itself on the
    joint tuple — the same declaration-side test `value_demands_for`
    applies to a bracket — so an all-literal bracket (no display)
    stays the local machinery's non-demand exactly as before.

    The tag states extras, fixed and trailing counts
    (`__variadic_<e>_<f>_<t>__`); `instantiate` re-checks fixed and
    trailing against the declaration it reads, and the consumer
    rewrite matches a call site's total supplied arguments against
    them.  `own` excludes the caller's own templates, as in
    `demands`.
    """
    wanted = {n for n in (templates or ()) if n} - {n for n in (own or ()) if n}
    if not wanted or not consumer_src or not module_src:
        return {}
    arities = {n: fx for n, fx in variadic_arities(module_src).items()
               if n in wanted}
    if not arities:
        return {}
    facts = _consumer_facts(consumer_src)
    defining = facts.defining_names()
    trailing_by_name: dict = {}
    seen: set = set()
    out: dict = {}
    for _seq, enclosing, in_fn, node in facts.scoped_bracketed_calls(arities):
        base = _callee_base(node)
        base = defining.get(base, base)
        # The display-scope guard (round 9, W2-d), as in the bracket
        # derive: a display element naming this scope's own template
        # parameter states no closed demand from generic source.
        bracket_args = tuple(_bracket_all_args(
            node.func, facts.scope_values(enclosing, in_fn),
            facts.display_scope(enclosing)))
        if not bracket_args:
            continue
        if base not in trailing_by_name:
            trailing_by_name[base] = variadic_trailing_params(
                module_src, base)
        trailing = trailing_by_name[base]
        kw_names = [kw[0] for kw in (getattr(node, "kwargs", None) or [])
                    if isinstance(kw, (list, tuple)) and len(kw) >= 2]
        if any(k not in trailing for k in kw_names):
            continue
        trailing_kw = sum(1 for k in kw_names if k in trailing)
        extras = len(getattr(node, "args", None) or []) \
            - arities[base] - (len(trailing) - trailing_kw)
        if extras < 0:
            continue
        tag = (f"__variadic_{extras}_{arities[base]}"
               f"_{len(trailing)}__")
        joint = bracket_args + (tag,)
        if (base, joint) in seen:
            continue
        seen.add((base, joint))
        try:
            instantiate(module_src, base, joint)
        except MonomorphError:
            continue
        got = out.setdefault(base, [])
        if joint not in got:
            got.append(joint)
    return out


def drop_plain_bracket_demands(got: dict) -> dict:
    """`got` with a plain bracket demand removed wherever a JOINT
    demand for the same name carries the same bracket prefix
    (step-22-c round 9).

    The plain bracket clone of a variadic template is still-variadic
    (`*primary`, body reading `primary[i]`) and refuses in the
    defining image for want of a home — publishing it beside the
    joint clone would refuse the build on a body no call site binds.
    The joint demand subsumes it: every call site the plain demand
    rewrote is rewritten by the joint key instead (the rewrite
    matches prefix + arity tag).  Bare tag-only demands are untouched.
    """
    for name, lst in list((got or {}).items()):
        prefixes = {tuple(a[:-1]) for a in lst
                    if len(a) >= 2
                    and _variadic_tag_parts(str(a[-1])) is not None}
        if prefixes:
            got[name] = [a for a in lst if tuple(a) not in prefixes]
    return got


def template_struct_names(src: str) -> list:
    """The names in `demandable_template_names(src)` that are STRUCT templates.

    The subset that matters to `formal/model.py::subscript_index_is_a_comptime_
    parameter_list`: a bracket on a struct template's name is an explicit
    parameter list, a bracket on a function template's name is a comptime
    specialization both backends answer locally. `template_kind` is the one
    reader of the distinction (`without_template_bodies` asks it the same way),
    and it may raise `MonomorphError` for the export rule's one known
    imprecision — a nested `def name[…]` inside a function body — so a name no
    extractor can pull out is skipped rather than propagated: this is a
    DIAGNOSIS aid, and a name that is not really a template must not turn a
    build into a crash.

    Both halves it composes are already memoized on the source text
    (`template_names` and `template_kind`), so a build asks each of them once
    however many front ends call this.
    """
    out = []
    for name in demandable_template_names(src):
        try:
            kind = template_kind(src, name)
        except MonomorphError:
            continue
        if kind == KIND_STRUCT:
            out.append(name)
    return out


def _template_call_shapes(src: str) -> tuple:
    """`(bare, bracketed)` template names in `src`, from ONE parse of it.

    `bare` is a name a `Name(...)` construction CALLS; `bracketed` is a name a
    `Name[...]` SUBSCRIPT applies to. The two decide whether an unused-parameter
    struct template may be kept (see `_layout_independent_struct`), and the
    distinction is not cosmetic: an explicitly instantiated template must still
    be DROPPED so the instantiation and the bracketed-callee refusal keep their
    meanings. Measured — keeping `struct Triple[A: AnyType, B: AnyType,
    C: AnyType]` because its parameters are unused made
    `type_argument_list_on_a_struct_this_unit_declares` refuse with a different
    sentence, because `Triple[Int, s, False]` is then a recognized struct
    instead of an unclassifiable bracket.

    The walk is over the WHOLE statement list, so a construction inside a
    function body counts, and it reads the AST rather than the text, so a
    bracket in a comment or a docstring does not. A name used BOTH ways is
    `bracketed` and is dropped: the explicit path owns it, and mixing the two is
    the inference feature the `FORMAL generic local binding has no home` bug
    records.
    """
    import fire_compiler as F                      # lazy — the AST classes
    from formal import model as M                  # lazy — cycle
    bare: set = set()
    bracketed: set = set()
    for st in _consumer_statements(src):
        for node in M.iter_nodes(st):
            if not isinstance(node, F.CallExpr):
                continue
            fn = node.func
            if isinstance(fn, F.IdentExpr):
                bare.add(fn.name)
            elif isinstance(fn, F.SubscriptExpr) \
                    and isinstance(fn.obj, F.IdentExpr):
                bracketed.add(fn.obj.name)
    return bare, bracketed


def _layout_independent_struct(src: str, name: str) -> bool:
    """Whether struct template `name`'s layout is independent of its type args.

    A generic struct whose type parameters occur NOWHERE in its body — no field
    and no method mentions them — has a layout that does not depend on the
    arguments, so its own declaration IS a valid layout and a BARE construction
    of it (`Marker(b.a)`, no bracket) is well defined. `without_template_bodies`
    drops every struct template because a body that READS a bracket parameter has
    no value behind it; this is the case that reads none.

    `struct Marker[T: AnyType]: var v: Int` is the shape: `T` is in the head and
    nowhere else. Measured on both architectures — a bare `Marker(b.a)` was
    refused (`'m.v' is a field access through 'm'`, the binding never classified
    because the template had been dropped) while the same program with
    `Marker[Int]` built and answered 7. With the template kept,
    `structs_by_name` has it and `_one_word_constructor_bindings` classifies the
    local, which is the whole of what was missing. The interpreter and the gimple
    path already answer the bare form, so this is the formal path catching up
    rather than a new construct.

    Conservative on two axes, and both are load-bearing:

      * every bracket parameter must be a TYPE parameter (`T: AnyType`). A
        COMPTIME parameter (`struct Box[T: AnyType, keys: List[T]]`) supplies a
        value the body may read, so its instantiation is not optional and the
        template must still be dropped — measured: keeping `Box` made
        `comptime_binding_with_a_literal_value_still_builds` refuse on a method
        call, because the instantiation and the template then disagree about the
        struct. A parameter with any other annotation — a comptime type, a trait
        bound — returns False and is dropped as before.
      * a type parameter that occurs in the body AT ALL — even in a position the
        layout discards, like a pointer's origin (`elaborate.erased_only_params`)
        — returns False, so only the templates whose body cannot mention a
        parameter, and therefore cannot fail on one, are kept.

    A type parameter that IS used (`struct Pair[T]: var a: T` built bare) is a
    real inference, still refused, and is the remainder the
    `FORMAL generic local binding has no home` bug records.
    """
    import re
    import elaborate
    tmpl = _template_source(src, name, KIND_STRUCT)
    if tmpl is None:
        return False
    head = elaborate.mm.head_match(tmpl)
    if not head:
        return False
    params = []
    for p in elaborate.split_top_level_commas(head.params):
        p = p.strip()
        if not p or elaborate._is_param_marker(p):
            continue
        name_part, sep, ann = p.partition(":")
        if not sep or ann.strip() != "AnyType":
            return False
        params.append(name_part.strip())
    if not params:
        return False
    code = elaborate._code_only(tmpl)
    return not any(re.search(rf"\b{re.escape(p)}\b", code) for p in params)


def _instantiation_dependent_shape(fn) -> bool:
    """True when `fn`'s own node says no single concrete body exists for it
    in an image: it declares bracket (comptime) parameters, a variadic
    runtime parameter, a `Some[…]` existential parameter, or a parameter
    whose type leaves its own parameters unbound (`val: Scalar`).

    Read off the NODE, for the population round 10's drop could not see
    (step-22-c round 11): `template_names` is the EXPORT rule's answer,
    and the export rule files a private generic (`_write_float[...]`) as
    `private` — which outranks `generic-template` — and a generic METHOD
    (`QuickBench.run[...]`) not at all.  Measured on
    `std/builtin/_format_float.mojo`, `template_names` returns only
    `FP`; on `quick_bench.mojo`, nothing.  The node's
    `comptime_params`/`params` spellings are the declaration itself, so
    they need no export rule to be read.  A witness-cloned existential
    and an instantiated generic clone carry neither spelling (their
    parameters were substituted), so clones appended to the image are
    never candidates — they are concrete roots here, as they must be.
    """
    return _parameter_template_shape(fn) or any(
        isinstance(pentry, (list, tuple)) and pentry
        and isinstance(pentry[0], str)
        and pentry[0].startswith("*") and not pentry[0].startswith("**")
        for pentry in getattr(fn, "params", None) or [])


def _without_convention(ann: str) -> str:
    """A parameter annotation with its passing convention taken off."""
    return re.sub(
        r"^(?:(?:mut|inout|owned|deinit)\s+|ref\b\s*(?:\[[^\]]*\])?\s*)",
        "", ann.strip())


def annotation_is_existential(ann) -> bool:
    """True for a `Some[Trait]` parameter annotation."""
    return isinstance(ann, str) and _without_convention(ann).startswith("Some[")


def _annotation_is_unbound(ann) -> bool:
    """True when a parameter annotation leaves a type parameter for the CALL
    to supply without the declaration naming it: an existential
    (`Some[Writer]`), or a parametric type written unbound (`Scalar`, `SIMD`,
    `SIMD[dtype, _]`, `SIMD[...]`) -- the language's own shorthand for an
    extra bracket parameter on the function.

    The bare spellings are the two parametric scalars of `std/simd.mojo`; a
    bare name of any other struct is not read as unbound, because the
    annotation alone does not say whether that struct takes parameters."""
    if not isinstance(ann, str):
        return False
    if annotation_is_existential(ann):
        return True
    ann = _without_convention(ann)
    if ann in ("Scalar", "SIMD"):
        return True
    m = re.fullmatch(r"[A-Za-z_][\w.]*\s*\[(.*)\]", ann, re.S)
    if not m:
        return False
    import elaborate                                # lazy — module docstring
    return any(part.strip() in ("_", "...")
               for part in elaborate.split_top_level_commas(m.group(1)))


def _parameter_template_shape(fn) -> bool:
    """True when `fn` is a template by its PARAMETERS: a written bracket list,
    or an annotation that implies one (`_annotation_is_unbound`).

    The library half of `_instantiation_dependent_shape`: a `*rest` function
    is instantiation-dependent too, but its original body does compile (with
    the extras empty) and is still published under its plain name, so a
    library keeps it."""
    if getattr(fn, "comptime_params", None):
        return True
    return any(isinstance(pentry, (list, tuple)) and len(pentry) > 1
               and _annotation_is_unbound(pentry[1])
               for pentry in getattr(fn, "params", None) or [])


def _is_dunder(name) -> bool:
    return (isinstance(name, str) and len(name) > 4
            and name.startswith("__") and name.endswith("__"))


def _interpolated_nodes(nodes) -> list:
    """The nodes spelled inside the `{…}` fields of the interpolated literals
    among `nodes`.  The parser keeps an f-string as one token, so a call in a
    field is no node of the tree; `lower_interpolated_literals`
    makes it one after the liveness questions here have been answered."""
    from formal import model as M                    # lazy — cycle
    out: list = []
    for node in nodes:
        if not M.is_interpolated_literal(node):
            continue
        try:
            segments = M.interpolated_literal_segments(node.value)
        except M.CodegenError:
            continue                    # refused by name where it is lowered
        for seg in segments:
            if seg[0] != "field":
                continue
            try:
                parsed = F.Parser(F.py_tokenize(seg[1] + "\n")).parse_module()
            except SyntaxError:
                continue
            inner = list(M.iter_nodes(parsed))
            out += inner + _interpolated_nodes(inner)
    return out


def _dead_instantiation_dependent_defs(stmts: list, src: str, roots=(),
                                       library: bool = False,
                                       struct_bases: dict = None):
    """`(dead_fn_names, dead_method_keys)` — the instantiation-dependent
    originals in `stmts` that no statement left in the image binds: the
    dead originals of step-22-c round 10, generalised in round 11 to the
    populations its population reader could not see (see
    `_instantiation_dependent_shape`): private FUNCTION templates and
    generic/existential METHODS of a concrete struct.  The executable
    half of round 5 locus 3(ii)'s uninstantiated-body decision.

    `stmts` is the POST-REWRITE statement list of the image being compiled
    (the call sites a demand rewrote now name the mangled clones; the
    clones themselves were appended to the same list), so the question is
    read off what is LEFT: a definition a remaining statement still spells
    is bound by something in the image and its original stays; one nobody
    spells is compiled by no call site, and analysing its body is the
    refusal the W1 pin measured — the same-module spelling refused at
    `comptime n = len(sizes)` though its clone (the only definition any
    call reached) folded, and standalone `tile.mojo` refused at
    `'primary_tile_size_list' has no home` in a body no caller in the
    file reached.  Rows 29/31/33 are the same shape at the populations
    above: `_write_float`'s bare `isnan`, `QuickBench.run`'s bare `keep`,
    `NoneType.write_to`'s existential writer — each body refused for want
    of an instantiation no call in its own file states.

    Liveness is a reachability fixpoint over UNITS (a top-level function,
    one struct method, one module statement), not a one-pass scan: a
    template called only from another template that is itself unbound
    is dead too (the imported-callee check on the OUTER generic body was
    locus 3(ii)'s second half), so edges are collected per unit and only
    definitions reachable from a ROOT unit — a concrete (non-dependent)
    function or method, or a module-level statement — stay live.
    Spellings counted: an `IdentExpr` name (a free-function callee, a
    bracket base, a function passed as a value) and a `MemberExpr`
    member (a method call, bracketed or not).  Overloads share a name
    and share its verdict: the name is what a call site binds.

    **A DUNDER method has one spelling channel a free function does not:**
    an operator, a subscript, a `with` or a construction reaches it with no
    `MemberExpr` in the source.  So a struct's NAME spelt in a live unit —
    a constructor call (`IdentExpr`) or an annotation (`type_ann`, a
    parameter annotation) — keeps every candidate dunder of that struct
    alive.  Every other method is reachable only by its spelled name:
    neither backend performs `Writable` dispatch, so `print(obj)` never
    reaches `write_to` — it is refused by name, for a framed struct
    (`frame_receiver_escape_refusal`) and for a one-field one
    (`one_word_formatting_refusal`) alike, whether or not the body is in
    the image.

    A method also has its LIFTED spelling, `Pair_combine[6](p, 7)`: the symbol
    it compiles to, written as a free function's name.

    `library` asks the question of a module LIBRARY, where three things
    differ.  `stmts` is then every source of the compile unit.  A definition
    is a candidate by its own shape (`_parameter_template_shape`) and never
    because it shares a template's name, since a concrete overload is
    exported.  And a dunder is never a candidate, because the operator that
    reaches it may be in an importer.  `roots` are the originals an importer
    demanded (`original_demands`): function names and `"Struct.method"`;
    `struct_bases` maps an instantiated struct (`Layout_1_T_3_Int`) to the
    template those demands name.
    """
    import fire_compiler as F                        # lazy — the AST classes
    from formal import model as M                    # lazy — cycle
    roots = set(roots or ())
    bases = struct_bases or {}
    fn_cands: set = set()
    for name in (() if library else template_names(src)):
        try:
            if template_kind(src, name) == KIND_FN:
                fn_cands.add(name)
        except MonomorphError:
            continue
    meth_cands: set = set()          # (struct, method)
    structs_with_cands: set = set()
    units: list = []                 # (key | None, node); None = root unit
    for s in stmts or ():
        if isinstance(s, F.FunctionDef):
            if (_parameter_template_shape(s) if library else
                    s.name in fn_cands or _instantiation_dependent_shape(s)):
                fn_cands.add(s.name)
                units.append((("fn", s.name), s))
            else:
                units.append((None, s))
        elif isinstance(s, F.StructDef):
            for m in (getattr(s, "methods", None) or []):
                if isinstance(m, F.FunctionDef) and (
                        _library_droppable_method(m) if library
                        else _instantiation_dependent_shape(m)):
                    meth_cands.add((s.name, m.name))
                    if _is_dunder(m.name):
                        structs_with_cands.add(s.name)
                    units.append((("meth", s.name, m.name), m))
                else:
                    units.append((None, m))
        else:
            units.append((None, s))
    if not fn_cands and not meth_cands:
        return set(), set()
    meth_names = {m for _sn, m in meth_cands}

    def _struct_named(text) -> set:
        if not isinstance(text, str) or not structs_with_cands:
            return set()
        return {sn for sn in structs_with_cands
                if re.search(rf"\b{re.escape(sn)}\b", text)}

    lifted: dict = {}                # `Pair_combine` -> {("Pair", "combine")}
    for sn, mn in meth_cands:
        lifted.setdefault(f"{sn}_{mn}", set()).add((sn, mn))

    # per unit: (fn names, meth names, structs, methods by lifted name)
    hits: list = []
    for _key, node in units:
        fns: set = set()
        meths: set = set()
        structs: set = set()
        lifted_here: set = set()
        nodes = list(M.iter_nodes(node))
        for n in nodes + _interpolated_nodes(nodes):
            if isinstance(n, F.IdentExpr):
                if n.name in fn_cands:
                    fns.add(n.name)
                lifted_here |= lifted.get(n.name, frozenset())
                if n.name in structs_with_cands:
                    structs.add(n.name)
            elif isinstance(n, F.MemberExpr) \
                    and getattr(n, "member", None) in meth_names:
                meths.add(n.member)
            structs |= _struct_named(getattr(n, "type_ann", None))
        if isinstance(node, F.FunctionDef):
            for pentry in (getattr(node, "params", None) or []):
                if isinstance(pentry, (list, tuple)) and len(pentry) > 1:
                    structs |= _struct_named(pentry[1])
            ret = getattr(node, "return_type", None)
            if isinstance(ret, str):
                structs |= _struct_named(ret)
        hits.append((fns, meths, structs, lifted_here))
    live_fn: set = fn_cands & roots
    live_meth: set = {(sn, mn) for sn, mn in meth_cands
                      if f"{bases.get(sn, sn)}.{mn}" in roots}

    def _seed(unit_hits) -> bool:
        fns, meths, structs, lifted_here = unit_hits
        before = (len(live_fn), len(live_meth))
        live_fn.update(fns)
        live_meth.update(lifted_here)
        for sn, mn in meth_cands:
            if mn in meths or (sn in structs and _is_dunder(mn)):
                live_meth.add((sn, mn))
        return (len(live_fn), len(live_meth)) != before

    for (key, _node), unit_hits in zip(units, hits):
        if key is None:
            _seed(unit_hits)
    changed = True
    while changed:
        changed = False
        for (key, _node), unit_hits in zip(units, hits):
            if key is None:
                continue
            if key[0] == "fn" and key[1] in live_fn \
                    or key[0] == "meth" and (key[1], key[2]) in live_meth:
                if _seed(unit_hits):
                    changed = True
    return fn_cands - live_fn, meth_cands - live_meth


def _library_droppable_method(m) -> bool:
    """A method a library leaves out when nothing in it reaches it and no
    importer demanded it: a template by its parameters, and not a dunder."""
    return _parameter_template_shape(m) and not _is_dunder(m.name)


def _without_dead_methods(st, dead: set, shape):
    """`st` with the overloads `shape` accepts of its `dead` methods filtered
    out, as a shallow COPY when anything leaves: the node is shared with the
    memoised parse, so filtering it in place would poison every later reader
    in the process."""
    methods = getattr(st, "methods", None) or []
    kept = [m for m in methods
            if not ((st.name, getattr(m, "name", None)) in dead
                    and shape(m))]
    if len(kept) == len(methods):
        return st
    # The declaration still says the method exists, and a reader that decides
    # by that (`model.one_word_formatting_refusal`) must not take the missing
    # body for a missing declaration.
    kept_ids = {id(m) for m in kept}
    dropped = frozenset(getattr(m, "name", None) for m in methods
                        if id(m) not in kept_ids)
    st = copy.copy(st)
    st.methods = kept
    st._undemanded_methods = (
        getattr(st, "_undemanded_methods", frozenset()) | dropped)
    return st


def without_undemanded_originals(sources: dict, roots=(),
                                 struct_bases: dict = None) -> dict:
    """`{path: stmts}` for the sources of ONE library that lose a definition:
    the uninstantiated templates nothing in the library reaches.

    A function that takes `Some[Writer]` (or an unbound `Scalar`, or a written
    bracket list) is a template: `doc/ABI.md`'s generics rule gives the
    original no boundary symbol, and its body cannot be compiled without the
    type the call supplies.  Compiling it anyway refused the whole module --
    `Allocation.write_to`'s `FormatStruct(writer, …)` took every importer of
    `std.memory` down for a method none of them called.  So a library carries
    an original only when its own concrete code reaches it or an importer
    demanded it (`roots`, from `original_demands`); then the body is compiled
    and answers, or refuses, for itself."""
    import fire_compiler as F                        # lazy — the AST classes
    everything = [s for stmts in sources.values() for s in stmts]
    dead_fn, dead_meth = _dead_instantiation_dependent_defs(
        everything, "", roots=roots, library=True, struct_bases=struct_bases)
    if not dead_fn and not dead_meth:
        return {}
    out = {}
    for path, stmts in sources.items():
        kept, changed = [], False
        for s in stmts:
            if isinstance(s, F.FunctionDef) and s.name in dead_fn \
                    and _parameter_template_shape(s):
                changed = True
                continue
            if isinstance(s, F.StructDef) and dead_meth:
                was, s = s, _without_dead_methods(s, dead_meth,
                                                  _library_droppable_method)
                changed = changed or s is not was
            kept.append(s)
        if changed:
            out[path] = kept
    return out


def without_dead_templates(src: str, roots=(), bodies=()) -> str:
    """`src` without the templates its image leaves out: the text whose calls
    are the image's demands on other modules.

    `Slice.write_repr_to` calls `Named("start", self.start)`, and no library
    carries that body unless something reaches it. Its `Named[Optional[Int]]`
    was compiled all the same, and refused every importer of `Slice`.

    A library's own walk decides (`without_undemanded_originals`), asked before
    anything is instantiated; a program leaves out all that a library does. So `roots` has every name an importer asks for, and `bodies`
    is the text compiled beside `src`: a call there keeps a template too. The
    lines go blank, so the rest keeps its line numbers."""
    import fire_compiler as F                        # lazy — the AST classes
    own = _consumer_statements(src)
    stmts = own + [s for text in bodies for s in _consumer_statements(text)]
    dead_fn, dead_meth = _dead_instantiation_dependent_defs(
        stmts, "", roots=roots, library=True)
    dead = [(s, "") for s in own if isinstance(s, F.FunctionDef)
            and s.name in dead_fn and _parameter_template_shape(s)]
    dead += [(m, "pass") for s in own if isinstance(s, F.StructDef)
             for m in s.methods or ()
             if (s.name, m.name) in dead_meth and _library_droppable_method(m)]
    if not dead:
        return src
    lines = src.split("\n")
    tokens = F.py_tokenize(src)
    for fn, instead in dead:
        first, col, end = _definition_lines(tokens, fn.line, len(lines) + 1)
        lines[first - 1:end - 1] = (
            [" " * (col - 1) + instead] + [""] * (end - first - 1))
    return "\n".join(lines)


def _definition_lines(tokens: list, line: int, eof: int) -> tuple:
    """`(line, column, line after)` of the definition that starts at `line`,
    its decorators included."""
    layout = ("NEWLINE", "INDENT", "DEDENT")
    i = next(i for i, t in enumerate(tokens)
             if t.line == line and t.kind not in layout)
    col = tokens[i].col
    while tokens[i].value not in ("def", "fn"):
        i += 1
    starts_line = False
    for t in tokens[i:]:
        if t.kind in layout:
            starts_line = True
        elif t.kind == "EOF":
            break
        elif starts_line:
            if t.col <= col:
                return line, col, t.line
            starts_line = False
    return line, col, eof


def _dead_fn_template_names(stmts: list, src: str) -> set:
    """The FUNCTION-template names declared in `src` that no statement in
    `stmts` binds — round 10's dead originals, now the fn half of
    `_dead_instantiation_dependent_defs` (round 11: the same liveness
    walk, whose root/edge rules are stated there).  Kept as the name
    `without_template_bodies` and its pins already read."""
    return _dead_instantiation_dependent_defs(stmts, src)[0]


def without_template_bodies(stmts: list, src: str, keep=(),
                            drop_dead_fn_templates: bool = False) -> list:
    """`stmts` with this source's GENERIC TEMPLATE declarations removed.

    **A template's own body is not in any image, so compiling it is work with no
    consumer and a refusal waiting at the end of it.** The instantiated bodies
    are: `instantiate_all` writes each one out (`publish_source`) and both paths
    compile those instead — `formal/imports.py::_instantiated_sources` hands them
    to `compile_formal_dylib` as extra sources, and its `_own_instantiations`
    appends their statements to the executable's own. What is left over is the
    declaration itself, and that is the thing this drops.

    The measurable cost of not dropping it, and it is a REFUSAL rather than a
    wasted pass: the template body is analysed with no instantiation in scope, so
    a read of a bracket parameter has no value behind it. Measured on this tree,
    both architectures, `struct Box[T: AnyType, keys: List[T]]` with
    `def total(self) -> Int: return self.first + len(Self.keys)`:

        build: len(Self.keys) — the source does not say what this operand holds,
        and on this path the two things len() can answer are told apart by what
        the operand IS …

    — and `std/collections/type_dict.mojo`'s `comptime length = len(Self.values)`
    is the same shape and is the reason this is not a two-line curiosity.

    **The set of names comes from `template_names`, which is the EXPORT RULE's own
    answer** (`reflect.EXCL_GENERIC`), not from a second reader of the source. So
    "a template is not an API" is asked before the body is compiled rather than
    after, which is the order the export table already implied: the name was never
    going to be exported, and now its body is never going to be analysed either.

    `keep` names to leave alone, and the one caller that has one is the module
    path: a library's manifest records the instantiations it published, and that
    is computed from the source rather than from this list, so nothing here needs
    an escape hatch today. It exists so a future caller that DOES have one says
    which name rather than reaching around this function.

    A fresh list, never the caller's, for the reason `_rewritten_own_statements`
    gives about the memoised parse: these nodes are shared with every other reader
    in the process, and a template removed from one build's view of them would be
    gone from the next build's too.

    **Function templates drop only when dead, and only where the caller
    asks** (`drop_dead_fn_templates`, the executable path): the original
    of a function template this image binds locally (`widen[3]`) is the
    body the backends emit and stays; one no remaining call spells —
    rewritten to its clone, or never called — is dropped unanalysed
    (`_dead_fn_template_names`).  Struct templates above drop
    unconditionally because no backend emits a struct template's body
    under its own name; a function template has no such blanket answer.

    **Round 11 extends the dead population, same seam, same flag:** the
    liveness walk (`_dead_instantiation_dependent_defs`) also names
    private function templates the export rule files as `private`
    rather than `generic-template`, and generic/existential METHODS of
    a concrete struct — neither of which `template_names` returns.
    A dead method leaves its struct with the method filtered out (on a
    shallow COPY of the struct node: the caller's nodes are shared with
    the memoised parse, per the fresh-list rule above, so filtering in
    place like the library path's own `_drop_meth` would poison every
    later reader in the process).  Only the instantiation-dependent
    overloads are filtered: a concrete overload sharing the dead name
    stays, since the verdict is name-level but the shape is per-method.

    **A struct template whose type parameters are all PHANTOM need not be
    dropped, and an executable keeps it** — via `keep=concrete_struct_templates(
    src)`. Its body mentions none of the parameters, so dropping the `[…]` from
    the source yields a declaration that is already concrete: no bracket read
    behind any name and nothing for `instantiate` to substitute. Keeping it is
    what lets an un-bracketed construction of it (`Marker(b.a)`, the type
    argument inferred or annotated rather than spelled in the call) bind a home —
    the defect `FORMAL generic local binding has no home` records. The
    LIBRARY path deliberately does not pass it: a kept declaration becomes part
    of `_method_exports`' source set, so it would publish the template's methods
    under the template's own name, and changing a dylib's export surface is not
    a decision to make from this row.
    """
    import fire_compiler as F                        # lazy — the AST classes
    bare, bracketed = _template_call_shapes(src)
    drop = {n for n in template_struct_names(src)
            if not (n in bare and n not in bracketed
                     and _layout_independent_struct(src, n))} - set(keep or ())
    # The FUNCTION-template twin, on the executable path only
    # (`drop_dead_fn_templates`, step-22-c round 10): a function template
    # this image still binds through the local-specialization machinery
    # (`widen[3](…)`, an all-literal bracket no demand rewrote) MUST keep
    # its original — that body is the one the backends emit — while one
    # every call site was rewritten away from (its clone is in the image)
    # or none reaches is analysed to no consumer and refuses there
    # instead (`'primary' has no home` in the same-module joint shape).
    # `_dead_fn_template_names` reads the post-rewrite list, so the two
    # populations are told apart by what the calls say now, not by which
    # reader ran earlier.  The library path does not pass this: its
    # per-source statement lists are not the whole image (a dylib compiles
    # several sources, and a call in a sibling source is invisible here),
    # and its demanded originals already drop by name in
    # `build_module_dylib` (round 8's W1); an undemanded original there
    # is a later importer's question, not this source's silence.
    if drop_dead_fn_templates:
        # A struct template this very call removes is in no image, so what its
        # generic methods spell keeps nothing alive.
        _fn_dead, meth_dead = _dead_instantiation_dependent_defs(
            [s for s in stmts if not (isinstance(s, F.StructDef)
                                      and getattr(s, "name", None) in drop)],
            src)
        fn_drop = _fn_dead - set(keep or ())
    else:
        meth_dead = set()
        fn_drop = set()
    if not drop and not fn_drop and not meth_dead:
        return stmts
    out = []
    for s in stmts:
        if isinstance(s, F.StructDef) and getattr(s, "name", None) in drop:
            continue
        if isinstance(s, F.FunctionDef) \
                and getattr(s, "name", None) in fn_drop:
            continue
        if isinstance(s, F.StructDef) and meth_dead:
            s = _without_dead_methods(s, meth_dead,
                                      _instantiation_dependent_shape)
        out.append(s)
    return out


def concrete_struct_templates(src: str) -> set:
    """The STRUCT templates whose type parameters are ALL phantom.

    A phantom parameter (`elaborate.phantom_type_params`) occurs nowhere outside
    the generic head, so the declaration is what it would be for any argument:
    dropping the `[…]` yields a valid concrete `struct`, with no bracket
    parameter for the body to read and nothing for `instantiate` to substitute.
    Such a template therefore needs no instantiation at all to be compiled, and
    the names are exactly the ones a caller of `without_template_bodies` should
    pass as `keep` (the executable path does; see that function's docstring for
    why the library path does not).

    Read from the SOURCE for the same reason `template_names` is: the question
    is a property of the declaration text and the extractors
    (`_template_source`) are the one reader of it. A name `template_kind` filed
    as a struct but neither extractor can pull out is skipped rather than
    refused here: it is the nested-`def` imprecision `template_kind`'s own
    docstring names, and this function is asking whether to KEEP a declaration,
    not whether the source is well formed.

    **A name the source applies with BRACKETS is excluded**, even when phantom,
    and `_bracketed_callee_bases`'s own docstring carries the measurement: a
    bracketed application is answered by the instantiation machinery or by the
    refusal the bracket earns, and keeping the declaration as well moves the
    answer. The case this function exists for is the UN-bracketed one —
    `Marker(b.a)` — where no other mechanism names the type.
    """
    import elaborate                                # lazy — see module docstring
    structs = template_struct_names(src)
    if not structs:
        return set()                 # no bracket walk for a module with none
    bracketed = _bracketed_callee_bases(src)
    out = set()
    for name in structs:
        if name in bracketed:
            continue
        try:
            tmpl = _template_source(src, name, KIND_STRUCT)
        except MonomorphError:
            continue
        params = elaborate.type_param_names(tmpl)
        if params and len(elaborate.phantom_type_params(tmpl, params)) == len(params):
            out.add(name)
    return out


def template_kind(src: str, name: str) -> str:
    """`KIND_STRUCT` if `name` is a generic struct template in `src`, else
    `KIND_FN`; raise `MonomorphError` when `src` declares neither.

    Asked of the SOURCE rather than answered from `templates_in`'s caller
    because the two extractors are what actually find the template, and a name
    the export rule filed as a template that neither extractor can pull out is
    the nested-`def` imprecision above rather than a template — which is a fact
    the caller needs told rather than an instantiation it needs built.

    **Once per `(source, name)`, because the extractors are whole-module
    scans.**  `elaborate.extract_struct_source` and `extract_fn_source` each
    `splitlines()` the module and run `elaborate._bracket_depth_by_line` over
    it, and `instantiate` asks this question once per (template, argument-list)
    pair — 300 times on `std/simd.mojo`, over FOUR distinct `(source, name)`
    pairs, for 600 bracket-depth scans of whole modules and 8.4 s of a 21.6 s
    instrumented build.  So the answer goes through `_derived_from_source` with
    the name as its subkey, and a refusal is NOT stored: `_derived_from_source`
    only caches a value that is not None, so a name no extractor finds is
    re-derived (and re-refused) every time, which is what happened before.
    """
    return _derived_from_source("template_kind", src,
                                lambda: _kind_of(src, name), subkey=name)


def _kind_of(src: str, name: str) -> str:
    """The `KIND_*` for `name` in `src`, or raise. The body of `template_kind`.

    Split out so the memo in `template_kind` wraps ONE call and the refusal
    stays a `raise` in the ordinary place rather than a sentinel a caller has
    to know about.
    """
    import elaborate                                # lazy — see the module docstring
    if elaborate.extract_struct_source(src, name) is not None:
        return KIND_STRUCT
    if elaborate.extract_fn_source(src, name) is not None:
        return KIND_FN
    raise MonomorphError(
        f"{name!r} is excluded from the export set as a generic template but "
        f"neither a `struct {name}[…]` nor a `def {name}[…]` can be read out "
        f"of this module — the rule that filed it matches a nested "
        f"`def {name}[…]` inside a function body as readily as a top-level "
        f"template, and only a top-level one is instantiable")


_TYPE_PARAM_BOUNDS = frozenset((
    "AnyType", "Copyable", "Movable", "Stringable", "Writable", "Intable",
    "Hashable", "Comparable"))


def _fn_template_source(src: str, name: str, args=()):
    """The declaration of the function template `name`: the FIRST module-level
    definition of that name that is a template and whose bracket parameters can
    take `args` -- `pick[Int]` and `pick[7]` mean different declarations of a
    `pick[n: Int]` / `pick[T: AnyType]` pair, and the instantiation is keyed by
    the arguments already.

    `elaborate.extract_fn_source` answers with the first definition of any
    kind, which for `def f()` beside `def f[n: Int]()` is the concrete one, and
    for a name that is also a method can be the method. A call that means a
    LATER template of the same name is refused before it gets here
    (`formal/overloads.py::_Resolver._template_call`)."""
    import elaborate
    candidates = elaborate.extract_fn_sources(src, name)
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    top = [c for c in candidates if not c[:1].isspace()] or candidates
    if args:
        from formal import template_overloads as TO   # lazy — cycle
        decls = TO.declarations(src, name)
        module = _derived_from_source(
            "template_module", src, lambda: TO.Module(
                F.Parser(F.py_tokenize(src)).parse_module()))
        chosen, _rivals = TO.select(decls, [str(a) for a in args], module)
        if chosen is not None:
            return decls[chosen].text
    for text in top:
        parsed = F.Parser(F.py_tokenize(textwrap.dedent(text))).parse_module()
        if any(isinstance(s, F.FunctionDef) and s.name == name
               and _instantiation_dependent_shape(s) for s in parsed):
            return text
    return top[0]


def _template_source(src: str, name: str, kind: str, args=()) -> str:
    """`name`'s own declaration text, read out of `src`.

    The SECOND reader of the extractors `template_kind` above just used, for
    the same source and the same name, so it is memoized the same way and on
    the same key's subkey: `instantiate` asks both questions in a row and each
    ask was a pair of whole-module bracket-depth scans.  A template that is
    not in the source is not stored either — see `template_kind`'s note — so
    the refusal below still fires rather than being served from the cache.
    """
    import elaborate
    got = _derived_from_source(
        "_template_source", src,
        lambda: (elaborate.extract_struct_source(src, name)
                 if kind == KIND_STRUCT
                 else _fn_template_source(src, name, args)),
        subkey=(name, kind, args))
    if got is None:
        raise MonomorphError(f"no {kind} template {name!r} in this module")
    return got


# ── the instantiation itself ───────────────────────────────────────────


def _fold_self_params(template_src: str, params) -> str:
    """`Self.T` → `T` for each type parameter, in the template's own text.

    Inside a struct template `Self.T` and `T` name the same parameter — that is
    what `std/collections/binary_heap.mojo`'s `var _data: List[Self.T]` and
    `List[Self.T]()` mean.  The shared substitution in `monomorphize_source` is
    a whole-word `re.sub` of each parameter's spelling, and `\bT\b` matches the
    `T` in `Self.T` just as happily as the bare one, so without this fold it
    produces `List[Self.Int]` — a spelling nothing declares and nothing binds.
    Done here rather than by editing `monomorphize_source` because that
    substitution is the COMPILED path's, its callers hand it templates in which
    `Self.T` cannot appear (the gimple path never parses a struct template as a
    unit), and teaching it about `Self` would be a change to a shared engine on
    the strength of a caller that does not exist on that path.

    Takes the parameter NAMES rather than deriving them: the caller has already
    asked the template for them (to check the bracket's arity), and asking twice
    would be two reads of one declaration that could disagree.
    """
    out = template_src
    for p in params:
        out = re.sub(rf"\bSelf\s*\.\s*{re.escape(p)}\b", p, out)
    return out


def split_variadic_params(params):
    """`(fixed, variadic_or_None)` for a template's bracket-parameter names.

    **A `*name` parameter is one declaration with an ARITY, and treating it as
    one name is what made `Pair[Int, 1, 2, 3]` un-instantiable.** Mojo's bracket
    head is a parameter list (`elaborate.type_param_names`' own docstring), and
    `*values: T` declares a parameter that takes any number of arguments — so
    `std/collections/type_dict.mojo`'s own use site,
    `TypeDict[T=Int, Trait=AnyType, [1,2,3], Int, String, Float64]`, supplies
    SIX arguments against four declared names and is not malformed. Read as four
    names it was refused for arity, with a message that told the reader to take
    the arguments as named parameters — which is the program rewritten, not the
    program answered.

    Only a LAST `*name` counts, because that is where a Python-like parameter
    list puts a variadic and because a `*name` followed by more names is a
    syntax this path does not accept a bracket spelling for. `**kwargs` is
    returned with its OWN star so the caller can refuse it BY NAME rather than
    bind it: a bracket argument is a POSITIONAL spelling and a keyword
    collection is not one, so the extra-argument rule has no reading for it.
    """
    if params and params[-1].startswith("**"):
        return params[:-1], ("**", params[-1][2:])
    if params and params[-1].startswith("*"):
        return params[:-1], ("*", params[-1][1:])
    return params, None


def _bind_inner_pack(template_src: str, name: str, params, args):
    """`{param: argument}` for a head whose `*pack` is not its last parameter,
    or None when the head has no such pack.

    `f[A, *types, flag: Bool = True]`: the parameters after a `*` parameter are
    keyword-only, as they are after `*args` in a call, so the positional
    arguments past the fixed ones all belong to the pack and only a default
    can fill what follows it. The pack binds as a trailing one does
    (`_variadic_binding`). A trailing pack is `split_variadic_params`' case
    and a deduced (`//`) prefix is the completion's; neither is read here."""
    import elaborate                               # lazy — module docstring
    at = next((i for i, p in enumerate(params[:-1])
               if p.startswith("*") and not p.startswith("**")), None)
    if at is None or elaborate.deduced_param_count(template_src):
        return None
    if len(args) < at:
        return None
    bound = dict(zip(params[:at], args))
    pack = params[at][1:]
    bound[pack] = _variadic_binding(pack, args[at:])
    defaults = elaborate.type_param_defaults(template_src)
    for p in params[at + 1:]:
        value = elaborate._default_type_arg(defaults.get(p, ""))
        if value is None:
            raise MonomorphError(
                f"{name}[{', '.join(args)}] leaves `{p}` unbound: it follows "
                f"`{params[at]}`, so only a keyword or its default can bind "
                f"it, and its default (`{defaults.get(p, '')}`) is not a "
                f"compile-time value this reader can prove")
        bound[p] = value
    return bound


def _unstated_pack(template_src: str, params, args) -> str | None:
    """The `*pack` this bracket leaves to be inferred from the call's own
    arguments and that the template's code READS, or None.

    `def f[R: AnyType, *types: AnyType](*args: *types)` at `f[Int](1, "a")`:
    the omitted pack is not empty, its elements are the argument types. A body
    that never names it is the same function whatever it is, so nothing is
    lost by leaving it empty there. A body that does (`len(types)`) would be
    instantiated as a different function."""
    import elaborate                               # lazy — module docstring
    at = next((i for i, p in enumerate(params)
               if p.startswith("*") and not p.startswith("**")), None)
    if at is None or len(args) > at:
        return None
    pack = re.escape(params[at][1:])
    code = elaborate._code_only(template_src)
    rest, typed = re.subn(rf"(\*\s*\w+\s*:\s*)\*\s*{pack}\b", r"\1", code)
    if typed and re.search(rf"(?<![\w.]){pack}\b", rest):
        return params[at]
    return None


def _variadic_binding(name, args):
    """The substitution text for a `*name` parameter bound to `args`.

    A tuple display, and nothing else: the parameter's value at run time is a
    SEQUENCE of the arguments the use site supplied, and a tuple display is the
    one spelling in this tree that is a sequence of expressions with a length
    the reader can count. `()` for none — a `*values` bound to nothing is the
    empty sequence, and `len(())` is 0 rather than a subscript into a name
    nothing declared.

    **The arguments are the consumer's own spellings, already validated as type
    arguments** (`type_arg_text`, which every bracketed use site goes through
    before it becomes a demand), so this cannot splice a computed expression
    into a declaration. That is the reason it is a tuple of the same strings
    rather than a re-parse of anything.
    """
    return "(" + ", ".join(args) + (",)" if len(args) == 1 else ")")


#: A bracket-argument spelling that is a bare compile-time VALUE literal rather
#: than a type: an integer/float/string/bool/None literal, optionally signed.
#: Matches what `_display_element_text` produces for a literal, and NOTHING a
#: type spelling (`Int`, `simd.float32`, `List_Int`) or a display (`[1, 2, 3]`,
#: `(4, 5)`) produces — so a display keeps the type-argument reading it has
#: always had and only a BARE literal turns on `type_param_kinds`.
_BARE_VALUE_RE = re.compile(
    r"""(?:[+-]?(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|inf|nan)
        |True|False|None
        |'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", re.VERBOSE)


def _arg_is_bare_value(text: str) -> bool:
    """True when `text` is a bare compile-time value literal, not a type."""
    return bool(text) and _BARE_VALUE_RE.fullmatch(text) is not None


#: Bracket annotations that name a compile-time VALUE on THIS (formal)
#: path, beyond `elaborate._VALUE_BRACKET_ANNOTATIONS`' scalar allow-list.
#: `SIMDLength` (`std/builtin/simd_length.mojo`, measured): a wrapper
#: around the MLIR index type with an implicit `IntLiteral` initializer,
#: used only as a length annotation (`SIMD[dtype, length: SIMDLength]`,
#: `isnan[dtype: DType, width: SIMDLength, //]`) -- a bare literal width
#: (`1`) is a value in a value position there, but elaborate's list
#: deliberately leaves non-scalar annotations classified `type` for its
#: compiled-path consumers, whose instance reader turns `value` into a
#: refusal to guess an instance. The formal admission asks the narrower
#: question (may this bare literal bind here), so the supplement lives
#: here, next to the one check that asks it; if elaborate's list ever
#: admits the name, its `value` answer already short-circuits this one.
_FORMAL_VALUE_BRACKET_ANNOTATIONS = frozenset(("SIMDLength",))


def _bracket_annotation_bases(template_src: str) -> list:
    """The annotation base spelling per bracket parameter of
    `template_src`, `''` for an unannotated one -- the same head read
    `elaborate.type_param_kinds` makes (`List[T]` -> `List`), kept beside
    it so the formal supplement above cannot drift from the names/count
    the kinds list aligns with."""
    import elaborate
    m = elaborate.mm.head_match(template_src)
    if not m:
        return []
    out = []
    for p in elaborate.split_top_level_commas(m.params):
        p = p.strip()
        if not p or elaborate._is_param_marker(p):
            continue
        head = elaborate._partition_top_level_eq(p)[0].strip()
        _name, sep, annot = head.partition(':')
        out.append(annot.strip().split('[', 1)[0].split('where', 1)[0].strip()
                   if sep else "")
    return out



def _arg_is_list_display(text: str) -> bool:
    """True when `text` is a list DISPLAY spelling (`[4, 2]`), as
    `_display_text` produces for a `ListExpr` bracket argument.

    A display is never a type spelling and never a bare literal, and a
    display-only bracket (`tile[[3, 1]](…)`, overload 1) has always been
    admitted as a boundary demand — the local specialization machinery
    answers a bracket it can bind in place, and a display argument is
    the shape it does not answer across a module boundary. A MIXED
    bracket (`tile3[[4, 2], 1](…)`, overload 3) is that same shape with
    one more element: the bare literal beside the display binds a value
    parameter or refuses in the declaration-kind check below, exactly
    as it does under bare-inferred provenance."""
    t = str(text).strip()
    return len(t) >= 2 and t.startswith("[") and t.endswith("]")


def _variadic_tag_parts(text):
    """`(extras, fixed, trailing)` for a `__variadic_…__` arity spelling,
    or None when `text` is not one.

    The spellings in the tree: `__variadic_<extras>__` (the oldest bare
    form), `__variadic_<extras>_<fixed>__` (`variadic_demands`'s), and —
    step-22-c round 9, locus W2 — `__variadic_<extras>_<fixed>_<trailing>__`
    for a JOINT bracket×variadic demand, where the trailing count is what
    lets the consumer rewrite pick the one clone a call's total supplied
    arguments name.  `fixed`/`trailing` are None for the shorter spellings;
    a non-numeric spelling is not a tag at all.
    """
    t = str(text).strip()
    if not (t.startswith("__variadic_") and t.endswith("__")):
        return None
    inner = t[len("__variadic_"):-len("__")]
    try:
        nums = [int(p) for p in inner.split("_")]
    except ValueError:
        return None
    if len(nums) == 1:
        return (nums[0], None, None)
    if len(nums) == 2:
        return (nums[0], nums[1], None)
    if len(nums) == 3:
        return (nums[0], nums[1], nums[2])
    return None


def _expand_variadic_fn(source_text: str, fn_name: str, extras: int,
                        out_name: str, expect_fixed=None,
                        expect_trailing=None) -> str:
    """The variadic clone of `fn_name` in `source_text`, rendered under
    `out_name` with `extras` variadic parameters spelled out.

    The one expansion both variadic shapes share (step-22-c round 9,
    locus W2-b): the bare variadic specialization below, and the JOINT
    bracket×variadic form, which expands the BRACKET clone (already
    substituted, still variadic) under the joint mangled name.  Fixed
    and trailing counts, when the demand's tag states them, are checked
    against the declaration this expansion actually read — a tag that
    disagrees is a demand formed against a different declaration, and
    publishing its clone would bind a body under the wrong arity.
    """
    try:
        from formal.build import parse_module
        import fire_compiler as F
        stmts = parse_module(source_text)
        fn = None
        for st in stmts:
            if isinstance(st, F.FunctionDef) and st.name == fn_name:
                fn = st
                break
        if fn is None:
            raise MonomorphError(f"could not find function {fn_name}")
        var_name = None
        var_ann = None
        fixed_params = []
        trailing_params = []
        for pentry in getattr(fn, 'params', []) or []:
            if isinstance(pentry, (list, tuple)) and pentry:
                pname = pentry[0]
                if isinstance(pname, str):
                    if pname.startswith('**'):
                        break
                    elif pname.startswith('*') and not pname.startswith('**'):
                        var_name = pname[1:] if len(pname) > 1 else pname
                        var_ann = pentry[1] if len(pentry) > 1 else None
                    elif var_name is not None:
                        # A parameter AFTER the star (`tile2(…, *sizes,
                        # wg)` — tile overload 2): it follows the extras
                        # in the clone, bound by name at the rewritten
                        # call.  Dropping it (the old `break`) published
                        # a clone whose body named a parameter its
                        # signature never declared.
                        trailing_params.append(pentry)
                    else:
                        fixed_params.append(pentry)
        if var_name is None:
            raise MonomorphError(f"{fn_name} is not variadic")
        if expect_fixed is not None and len(fixed_params) != expect_fixed:
            raise MonomorphError(
                f"{fn_name}: the variadic demand's tag states "
                f"{expect_fixed} fixed parameter(s) but the declaration "
                f"read here has {len(fixed_params)} before the star — the "
                f"demand was formed against a different declaration")
        if expect_trailing is not None \
                and len(trailing_params) != expect_trailing:
            raise MonomorphError(
                f"{fn_name}: the variadic demand's tag states "
                f"{expect_trailing} trailing parameter(s) after the star "
                f"but the declaration read here has "
                f"{len(trailing_params)} — the demand was formed against "
                f"a different declaration")
        new_params = list(fixed_params)
        for i in range(extras):
            new_params.append((f'{var_name}_{i}', var_ann))
        new_params.extend(trailing_params)
        new_fn = F.FunctionDef(
            name=out_name,
            params=new_params,
            body=list(fn.body or []),
            return_type=getattr(fn, 'return_type', None),
            kwonly=getattr(fn, 'kwonly', None),
            param_has_default=getattr(fn, 'param_has_default', None),
            param_defaults=getattr(fn, 'param_defaults', None),
            decorators=getattr(fn, 'decorators', None),
            # Conversions (`mut`/`ref` prefixes) are the parameter's
            # meaning, not decoration: the clone drops none of them
            # (step-22-c round 7 — the renderer keys on this table).
            param_convs=getattr(fn, 'param_convs', None),
            line=getattr(fn, 'line', 0),
            col=getattr(fn, 'col', 0),
        )
        new_fn.body = [_rewrite_variadic_node(node, var_name, extras)
                       for node in new_fn.body]
        return _render_function(new_fn)
    except MonomorphError:
        raise
    except Exception as e:
        raise MonomorphError(str(e))


def instantiate(src: str, name: str, args, bare_inferred: bool = False,
                variadic_extras: int | None = None) -> tuple:
    """`_instantiate(…)` of the same arguments, once per question.

    An instantiation is a function of the declaring module's TEXT, the name, the
    argument spellings, the provenance and the call's variadic arity (all of
    them in the key: `variadic_extras` decides a refusal), and it is the
    ADMISSION TEST every demand reader asks — so one (consumer, module) pair asks it once per route
    the module is reached by, and each ask re-parsed the module's traits for the
    conformance check.  A refusal is an answer too, and the commoner one here,
    so it is stored as its sentence and raised afresh each time (a stored
    exception would accumulate the traceback of every caller that met it).
    """
    args = tuple(str(a) for a in args)

    def compute():
        try:
            return True, _instantiate(src, name, args, bare_inferred,
                                      variadic_extras)
        except MonomorphError as e:
            return False, str(e)

    ok, answer = _derived_from_source(
        "instantiate", src, compute,
        subkey=(name, args, bool(bare_inferred), variadic_extras))
    if not ok:
        raise MonomorphError(answer)
    return answer


def _instantiate(src: str, name: str, args, bare_inferred: bool,
                 variadic_extras: int | None) -> tuple:
    """`(mangled_name, concrete_source)` for `name[args]` inside `src`.

    `args` is the consumer's own spelling of the type arguments, in bracket
    order, and it is checked against the template's DECLARED parameter count
    before anything is substituted: a bracket with the wrong arity is not an
    instantiation of this template, and mangling it anyway would publish a
    symbol whose body was built from a parameter the source never bound.

    `bare_inferred` is the PROVENANCE of the arguments (step-22-c round 5,
    locus 1): True only when `args` were inferred from a BARE call's declared
    argument types (`_bare_call_demand`), never for a bracket the consumer
    wrote. It lifts exactly one refusal — a bare literal bound to a FUNCTION
    template's VALUE parameter — and only after the declaration-kind check
    below has confirmed every bare literal sits in a value parameter's
    position. The default (bracketed provenance) keeps that refusal, which is
    what keeps `widen[3]`/`tile[2, 3]` non-demands in `value_demands_for`:
    the local comptime-specialization machinery owns the bracketed call, and
    a bare call has no bracket for it to read, so the bare-inferred spelling
    is the one that needs a boundary symbol. Admission turns on provenance
    alone, uniformly for every name (round 4's decision: no
    `sqrt`/`count_leading_zeros` list).

    One bracketed shape is admitted under the default provenance too
    (step-22-c round 8, tile overload 3): a bracket carrying a LIST
    DISPLAY element (`tile3[[4, 2], 1](…)`). A display-only bracket is
    already a boundary demand today (overload 1), so the mixed bracket
    is the same shape; the bare literal beside the display still binds
    only a value parameter, by the same declaration-kind check. An
    all-literal bracket (`widen[3]`) carries no display and keeps the
    refusal.

    **A VARIADIC parameter is exempt from the exact count, and only it.**
    `split_variadic_params` is the one reader of the distinction; this function
    asks it and then checks what it left. The refusal that survives is the one
    that is still true: too FEW arguments is a bracket that cannot bind the
    declaration, whatever the declaration says.

    **A JOINT bracket×variadic demand** (step-22-c round 9, row 27
    overload 3) appends the variadic arity tag AFTER the bracket
    arguments (`args == (bracket…, "__variadic_<e>_<f>_<t>__")`): the
    bracket clone is composed first, then its variadic parameter is
    spelled out under the joint mangled name.  A trailing element that
    merely looks like a tag on a NON-variadic template refuses in the
    expansion (`is not variadic`), never publishing a clone.
    """
    import elaborate, monomorphize                 # lazy — module docstring
    args_list = [str(a) for a in args]
    # JOINT bracket×variadic demand (step-22-c round 9, locus W2-b):
    # the bracket arguments followed by ONE variadic arity tag
    # (`tile3[[4, 2], 1, __variadic_2_2_2__](…)` in demand spelling,
    # never in source).  Neither axis alone publishes a compilable
    # clone — the bracket clone keeps `*primary` and its body reads
    # `primary[i]` with no home in any image, the variadic clone alone
    # leaves the bracket parameters free — so the composition expands
    # the BRACKET clone: bracket-substitute first (the existing
    # admission, display rule and declaration-kind check included),
    # then spell the variadic extras out under a joint mangled name
    # (the bracket mangling plus the arity field, injective in both
    # axes).  The tag's fixed/trailing counts were read off the
    # declaration when the demand was formed and are re-checked
    # against the clone read here.
    if len(args_list) >= 2:
        _joint = _variadic_tag_parts(args_list[-1])
    else:
        _joint = None
    if _joint is not None:
        _extras, _fixed_tag, _trailing_tag = _joint
        _b_mangled, _b_concrete = instantiate(
            src, name, tuple(args_list[:-1]), bare_inferred=bare_inferred,
            variadic_extras=_extras)
        _mangled = monomorphize.mangle(
            _b_mangled, {"__variadic_arity": str(_extras)})
        _concrete = _expand_variadic_fn(
            _b_concrete, _b_mangled, _extras, _mangled,
            expect_fixed=_fixed_tag, expect_trailing=_trailing_tag)
        return _mangled, _concrete
    # Check if this is a variadic function specialization request
    if args_list and len(args_list) == 1 and _variadic_tag_parts(args_list[0]) is not None:
        extras, _fixed_tag, _trailing_tag = _variadic_tag_parts(args_list[0])
        try:
            kind = template_kind(src, name)
        except Exception:
            kind = KIND_FN
        try:
            template_src = _template_source(src, name, KIND_FN)
        except Exception:
            raise MonomorphError(f"no fn template {name!r} for variadic specialization")
        mangled = monomorphize.mangle(name, {"__variadic_arity": str(extras)})
        concrete = _expand_variadic_fn(template_src, name, extras, mangled,
                                       expect_fixed=_fixed_tag,
                                       expect_trailing=_trailing_tag)
        return mangled, concrete
    kind = template_kind(src, name)
    template_src = _template_source(src, name, kind, args)
    params = elaborate.type_param_names(template_src)
    if not params:
        raise MonomorphError(
            f"{name!r} is excluded from the export set as a generic template "
            f"but its declaration has no type parameter, so there is nothing to "
            f"substitute and no instantiation is a different function")
    args = args_list
    fixed, variadic = split_variadic_params(params)
    if variadic is not None and variadic[0] == "**":
        raise MonomorphError(
            f"{name}[{', '.join(args)}] supplies {len(args)} type "
            f"argument{'s' if len(args) != 1 else ''} but `{name}` declares "
            f"{len(params)} ({', '.join(params)}), and `**{variadic[1]}` is a "
            f"keyword collection: a bracket argument is a POSITIONAL spelling "
            f"and there is no positional spelling for one of these. Name the "
            f"arguments the declaration takes and pass the collection as a "
            f"value, which is the same program with a representation")
    # COMPLETION for a deduced (`//`) prefix and trailing defaults
    # (step-22 row 40): a source bracket names only the parameters after
    # `//` (`Span[StaticString, ImmStaticOrigin]` for
    # `Span[mut, //, T, origin, *, address_space=...]`), and trailing
    # parameters with defaults may be omitted -- measured: EVERY
    # `Span[...]` construction demand failed instantiate's exact-arity
    # check below, `MutOrigin` included, so no Span instantiation was
    # ever published and every construction site took the multi-index
    # refusal. The completion is elaborate's own reader
    # (`_deduce_prefix_from_rest` for the prefix -- origin aliases pin
    # `mut` through `_ORIGIN_ALIAS_MUT` -- then `bind_type_args` for
    # provable trailing defaults, asked with `full_prefix` because the
    # deduced list IS a full prefix). Only a completed binding is
    # accepted: a short bracket whose prefix cannot be read (and has
    # no default) keeps today's arity refusal below, never the
    # as-written positional guess `bind_type_args` falls back to for
    # its internal callers -- a source bracket's short spelling means
    # post-`//` parameters, and guessing otherwise binds the wrong
    # instantiation under the caller's name.
    # `variadic_extras` is how many arguments the call passes to the value
    # variadic, when the demand states it. Zero means a pack left to be
    # inferred really is empty.
    unstated = (None if variadic_extras == 0
                else _unstated_pack(template_src, params, args))
    if unstated is not None:
        raise MonomorphError(
            f"{name}[{', '.join(args)}] leaves `{unstated}` to be inferred "
            f"from the call's arguments and `{name}` reads it, but the demand "
            f"does not state the argument types; an empty pack would be a "
            f"different function")
    supplied_offset = 0
    completed_targs = _bind_inner_pack(template_src, name, params, args)
    if completed_targs is None and variadic is None \
            and len(args) < len(params):
        _k = elaborate.deduced_param_count(template_src)
        _ded = (elaborate._deduce_prefix_from_rest(
            template_src, params, list(args), _k) if _k else None)
        if _ded is not None:
            completed_targs = elaborate.bind_type_args(
                template_src, list(_ded), full_prefix=True)
            if completed_targs is not None:
                supplied_offset = _k
        elif not _k:
            completed_targs = elaborate.bind_type_args(
                template_src, list(args), full_prefix=True)
    too_few = len(args) < len(fixed)
    too_many = variadic is None and len(args) > len(fixed)
    if completed_targs is None and (too_few or too_many):
        raise MonomorphError(
            f"{name}[{', '.join(args)}] supplies {len(args)} type "
            f"argument{'s' if len(args) != 1 else ''} but `{name}` declares "
            f"{len(params)} ({', '.join(params)}); an instantiation is one "
            f"template specialized for exactly the arguments it declares"
            + ("" if too_few else
               f" — a `*` parameter would take the extra one"
               f"{'s' if len(args) - len(fixed) != 1 else ''} and this "
               f"declaration has none"))
    # A BARE LITERAL is a compile-time VALUE, and only a VALUE parameter can
    # take one.  This is the check that lets the demand walk carry a literal
    # without turning `Pair[2]` (a value in a TYPE's position) or `tile[2, 3]`
    # (a FUNCTION's value specialization, which the local machinery already
    # answers) into a boundary symbol — see `value_demands_for` below, which
    # offers exactly this instantiation as the admission test.
    #
    # Only the FIXED parameters are asked: a `*values: T` declaration collects
    # any number of arguments and `_variadic_binding` already binds them as a
    # tuple display, so a literal in the variadic TAIL is the existing
    # behaviour (`Pair[T: AnyType, *values: T]` at `Pair[Int, 1, 2, 3]`) and
    # not this check's business.
    if completed_targs is not None:
        # Caller-supplied positions sit after the deduced prefix (the
        # deduced values themselves are alias-derived, not caller
        # literals, and are not this check's business).
        bare = [(supplied_offset + j, a) for j, a in enumerate(args)
                if _arg_is_bare_value(a)]
    else:
        bare = [(i, a) for i, a in enumerate(args) if i < len(fixed)
                and _arg_is_bare_value(a)]
    if bare:
        if (kind == KIND_FN and not bare_inferred
                and not any(_arg_is_list_display(a) for a in args)):
            # NO per-name exception here -- decided 2026-12-14 (step-22
            # verdicts-c round 4).  A `sqrt`/`count_leading_zeros` special
            # case stood here (commit efe3d942d): it raised byte-identical
            # text to the generic raise below, and its `SIMD_` guard matched
            # only a mangled bracket spelling, never the bare-inferred tuple
            # (`DType.float32`, `1`) this admission test is also asked with.
            # Measured: `sqrt`, `count_leading_zeros`, `isnan` and a renamed
            # `probe_nan` of the same `[dtype: DType, width: …, //]` SIMD
            # template shape all refuse identically, and no caller separates
            # them (`_bare_call_demand` and `value_demands_for` both treat any
            # `MonomorphError` here as "not a demand").  Those names are
            # ordinary templates with bodies, not intrinsically handled
            # spellings.  So when provenance threading admits bare-INFERRED
            # value-function instantiations (this doc's remaining step 1),
            # admission must turn on provenance alone, uniformly for every
            # name; a name list here would silently exempt `sqrt`/
            # `count_leading_zeros` while admitting the identical `probe_nan`
            # shape.  A body-specific gap in one of them (e.g. an intrinsic
            # its body uses) must be refused by name of that construct, not
            # by the function's.  Pinned by
            # `test_no_sqrt_or_count_leading_zeros_name_exception`.
            #
            # Round 5 (a20n465) threaded that provenance: this raise now
            # fires only for the BRACKETED provenance (`bare_inferred` False,
            # the default every bracket reader still asks with).  A
            # bare-INFERRED tuple falls through to the declaration-kind
            # check below, which admits it only when every bare literal
            # binds a VALUE parameter — so a bare-inferred `1` for a type
            # parameter still refuses, with that check's sentence.
            raise MonomorphError(
                f"{name}[{', '.join(args)}] is a comptime specialization of a "
                f"FUNCTION template, and a value specialization of a function "
                f"is a call site binding, not a boundary symbol: both backends "
                f"already lower it through "
                f"`mojo/middle/comptime.specialization_args`, so demanding an "
                f"instantiation here would publish a second copy of a body the "
                f"build already emits under its own name.  This is not a "
                f"refusal of the program — the call keeps its brackets and the "
                f"local machinery answers them")
        kinds = elaborate.type_param_kinds(template_src)
        ann_bases = _bracket_annotation_bases(template_src)
        for i, _bare_text in bare:
            if (i < len(kinds) and kinds[i] != "value"
                    and not (i < len(ann_bases)
                             and ann_bases[i]
                             in _FORMAL_VALUE_BRACKET_ANNOTATIONS)):
                raise MonomorphError(
                    f"{name}[{', '.join(args)}] binds the literal `{_bare_text}` "
                    f"to `{params[i] if i < len(params) else '?'}`, which its "
                    f"declaration annotates as a TYPE parameter.  A value in a "
                    f"type's position is not an instantiation of this template: "
                    f"substituting `{_bare_text}` for a type would produce a "
                    f"definition built from an argument the source cannot mean, "
                    f"and a boundary symbol for it would let a later call bind "
                    f"that body.  Use a type here, or declare the parameter "
                    f"with a value type (`{_bare_text}`'s own kind) if a comptime "
                    f"value is what it names")
    if completed_targs is not None:
        targs = dict(completed_targs)
    else:
        targs = dict(zip(fixed, args[:len(fixed)]))
    if variadic is not None:
        targs[variadic[1]] = _variadic_binding(variadic[1],
                                              args[len(fixed):])
    try:
        import elaborate
        elaborate.check_bounds(src, template_src, targs)
    except elaborate.ConformanceError as e:
        raise MonomorphError(str(e)) from None
    try:
        mangled, concrete = monomorphize.monomorphize_source(
            _fold_self_params(template_src, params), targs)
    except ValueError as e:
        # `monomorphize_source` raises `ValueError` for a type parameter that is
        # ALSO a binding name in the body (`var T = …`, `for T in …`,
        # `T = …`): a whole-word textual substitution would rewrite the value
        # identifier to a type name, and it refuses rather than miscompile.  The
        # refusal is right and it is not this module's error to raise — a
        # template like that has a legal spelling nobody on this path
        # instantiates yet, so the demand is dropped and the call site keeps its
        # brackets and is refused by the bracketed scan, which is the sentence
        # that is true of it.  Leaving it to propagate is what a measurement
        # caught: `std/python/bindings.mojo` (the largest file in the sweep,
        # and the one `test_formal_imports.py`'s bounded-build case exists for)
        # died with this `ValueError` out of `monomorphize_source` instead of
        # being CLASSIFIED, so the sweep recorded a backend crash rather than a
        # construct refusal.
        raise MonomorphError(str(e)) from None
    return mangled, concrete


# ── which instantiations a consumer asks for ───────────────────────────


def type_arg_text(expr, values=(), display_scope=()) -> str:
    """The ABI spelling of a bracket ARGUMENT, or "" when there is not one.

    "" is the answer for everything that is not a spelling, and it is a refusal
    rather than a fallback: a computed argument has no single name, and
    inventing one is how a call binds another instantiation's body (the reason
    `no_public_api_reason` refuses to export a template under its base name).
    The accepted shapes are the three a TYPE argument is written in:

        `Int`            an identifier
        `simd.float32`   a dotted name
        `List[Int]`      a type application, spelled `List_Int` so the mangled
                         name is a legal symbol fragment through the ONE
                         mangler (`monomorphize.safe_suffix`) rather than a
                         second copy of that rule here

    **and ONE value shape, a LITERAL DISPLAY** — `[1, 2, 3]`, `(Int, String)`,
    nested to any depth, with every element itself one of the three above or a
    literal (`_display_element_text` is the one reader).  That is
    `std/collections/type_dict.mojo`'s own use site
    (`TypeDict[T=Int, Trait=AnyType, [1,2,3], Int, String, Float64]`), where
    every parameter is a VALUE, and it was refused by the multi-index rule in
    `formal/model.py` long before the monomorphizer could be asked — so the
    bracket was never a demand and the call was never rewritten.

    **A literal is accepted only INSIDE a display, and the asymmetry is the
    point rather than an accident.**  `tile[2, 3](…)` is a comptime
    specialization of a value parameter, and both backends already answer it
    through `mojo/middle/comptime.specialization_args`; demanding `tile_2_3`
    for it as well would publish a boundary symbol for a specialization the
    build already emitted under its own name.  `Pair[2]` therefore stays a
    non-demand (pinned by `test_formal_monomorph.py`), and what a DISPLAY buys
    is the case where the value is a SEQUENCE, which a specialization bracket
    never is and a boundary symbol has to be able to tell apart.

    **The display's spelling is also its mangling, and it has to be all three
    of stable, legal as a symbol fragment and DISTINCT** — two instantiations
    differing only in a value argument must be two symbols or the second
    overwrites the first.  All three come from the spelling being a FUNCTION of
    the value: `safe_suffix` is injective on the text it is given, so the only
    question left is whether two different displays can render the same text.
    They cannot, because the rendering keeps each element's own brackets and
    each separator, `repr` for a string, and the parenthesised comma for a
    one-element tuple (`(1,)`), so `[1]` and `(1,)` and `1` are three texts and
    therefore three symbols.  The rendering is ALSO the text substituted into
    the body (`monomorphize_source` substitutes it whole-word), which is why an
    element has to be a literal or a type spelling rather than an expression:
    the substituted text has to be the same program.

    **A BARE IDENTIFIER must not be a name the reading scope BINDS AS A VALUE,
    and this is the sharp edge of the whole module, so it is worth being exact
    about what goes wrong without it.**  `Pair2[t]()` with `var t = Float64`
    reads as `Pair2[t]` — an identifier, a spelling, a demand — and the
    instantiation substituted `T` → `t`, so the library compiled
    `struct Pair2_t: var first: t` with `t` undeclared in the module that owns
    the file.  Nothing in that build objects: a field's declared type is not
    read by `struct_is_framed` (which counts fields, not types), so `Pair2_t`
    framed as two words and `first + second` compiled as the integer addition
    the machine can do.  Measured, and it is the exact failure
    `no_public_api_reason`'s docstring says must not happen — "a build-error
    traded for a run-time wrong answer":

        var t = Float64 ; a = Pair2[t]() ; a.first = 1.5 ; a.second = 2.5
        print(a.scaled())      # CPython 4.0, this path 3

    So `values` is the reading scope's own bindings —
    `formal/build.py::_names_bound_in` for a function (parameters, assignments,
    loop targets; the same union the register allocator is checked against) and
    `formal/model.py::collect_module_symbols` for the module level — and a bare
    identifier in that set is a VALUE, not a type.

    **The check is deliberately the NEGATION and not a list of type names.**
    `formal/model.py::is_type_name` is the existing "spells a TYPE on this
    path" predicate and it is the wrong one to ask: its own docstring says it
    must never be used to answer "can this name be read", and it is INCOMPLETE
    for this purpose by construction — `Float32` is in none of its four tables,
    so asking it would refuse `Pair2[Float32]()`, which is correct Mojo.  A name that nothing
    binds is a type; a name something binds is a value unless a type is
    declared with that spelling, and the second half of that sentence is the
    documented limit (`bugs/FORMAL_generic_monomorph_scope.md`): a type
    declared in the CONSUMER's own file is refused rather than instantiated.

    `F.IntLiteral` and every expression form are refused at the TOP LEVEL, which
    is also what keeps `tile[2, 3](…)` — a comptime specialization whose bracket
    items are VALUES — from being read as a demand for `tile_2_3`; inside a
    display a literal is a value the argument NAMES, which is the whole
    difference between the two.

    **A bare literal is nevertheless read as a VALUE argument when the same
    bracket also names a TYPE, and `_bracket_type_args` is where that rule
    lives.** `Tagged[Int, 0]()` on `struct Tagged[T, origin: Int]` is
    `FORMAL_an_explicit_parameter_list_naming_a_comptime_value` (literal
    comptime-value argument on a mixed bracket, fixed 2026-10-08) §2 row 4:
    the second element is a comptime VALUE and every other element is a type, so
    the bracket is a cross-module instantiation rather than the all-values
    comptime specialization `tile[2, 3]` is. The substitution itself already
    works (`monomorphize_source` is a whole-word textual substitution and does
    not read a parameter's kind); what was missing was this reader keeping the
    literal, and the asymmetry is deliberate: a bracket that is ENTIRELY values
    stays the local machinery's, and only a mixed one becomes a demand.
    """
    if isinstance(expr, F.IdentExpr):
        # `Self` is whatever struct the reader stands in, so `f[Self.Ts[i]]()`
        # names no type another library could instantiate `f` at.
        return "" if expr.name in (values or ()) or expr.name == "Self" \
            else (expr.name or "")
    if isinstance(expr, F.MemberExpr):
        obj = type_arg_text(expr.obj, values, display_scope)
        return f"{obj}.{expr.member}" if obj and expr.member else ""
    if isinstance(expr, F.SubscriptExpr):
        if isinstance(expr.obj, (F.ListExpr, F.TupleExpr)):
            # An index into a display, which is what `Ts[0]` becomes once a
            # pack is bound: it names that ELEMENT, not a type application.
            # Mangled as one, `(Int,)[i]` read `(Int,)_i`, which was
            # substituted into a body and did not parse. An index that is not
            # a literal in range names no element.
            index = expr.index
            elements = expr.obj.elements or ()
            if isinstance(index, F.IntLiteral) \
                    and 0 <= index.value < len(elements):
                return type_arg_text(elements[index.value], values,
                                     display_scope)
            return ""
        obj = type_arg_text(expr.obj, values, display_scope)
        inner = type_arg_text(expr.index, values, display_scope)
        if not obj or not inner:
            return ""
        import monomorphize                         # lazy — module docstring
        return f"{obj}_{monomorphize.safe_suffix(inner)}"
    if isinstance(expr, (F.ListExpr, F.TupleExpr)):
        return _display_text(expr, values, display_scope)
    return ""


def _display_element_text(expr, values, display_scope=()) -> str:
    """One ELEMENT of a literal display: a literal, or a type spelling.

    Deliberately not `type_arg_text`, which refuses a bare literal because a
    bare literal at the TOP level of a bracket is the `tile[2, 3]` case. Inside a
    display the same node is a value the argument names rather than a
    specialization to be answered by the local machinery, and refusing it would
    refuse `type_dict.mojo`'s own use site.

    The set is closed on purpose — literals, and the three type spellings by
    delegating to `type_arg_text` — because this text is SUBSTITUTED into the
    instantiated body. `f(1)`, `a + b` and `x.y()` have no closed form here and
    would be a second question (what is the value of this expression) asked by
    a function whose whole job is to name one.

    **Scope guard (step-22-c round 9, locus W2-d):** an element naming
    one of the READING scope's own compile-time names (`display_scope`,
    a `_DisplayScope`) is spelled by that name's VALUE, and one of its
    template parameters (type or value) spells NOTHING here.  Such a
    name is not a closed
    spelling: `tile3[[w, 2], 1]` inside `wrap[w: Int]` admitted `w` as
    if it were a type name nothing binds, published a clone with free
    `w` in the defining library, and refused there (`'w' has no
    home`) — measured.  The guard is DISPLAY-only on purpose: a bare
    bracket argument naming an enclosing type parameter
    (`Pair[T]()`) keeps today's reading, whose concrete demand
    arrives from the instantiated body.  For a display element the
    same arrival works: the concrete `wrap[9]` body's `[[9, 2], 1]`
    is read by the instantiated-body walks with no enclosing scope,
    and demands the closed display there.
    """
    if isinstance(expr, F.IdentExpr) \
            and expr.name in display_scope:
        return display_scope[expr.name]
    if isinstance(expr, (F.ListExpr, F.TupleExpr)):
        return _display_text(expr, values, display_scope)
    spelled = type_arg_text(expr, values, display_scope)
    if spelled:
        return spelled
    if isinstance(expr, F.IntLiteral):
        return str(expr.value)
    if isinstance(expr, F.FloatLiteral):
        return repr(expr.value)
    if isinstance(expr, F.StringLiteral):
        return repr(expr.value)
    if isinstance(expr, F.BoolLiteral):
        return "True" if expr.value else "False"
    if isinstance(expr, F.NoneLiteral):
        return "None"
    if isinstance(expr, F.UnaryOp) and expr.op in ("-", "+"):
        inner = _display_element_text(expr.operand, values, display_scope)
        return f"{expr.op}{inner}" if inner else ""
    return ""


def _display_text(expr, values, display_scope=()) -> str:
    """A list or tuple display as one bracket-argument spelling, or "".

    `""` when ANY element has no spelling, and all-or-nothing on purpose: a
    partial display would substitute a body built from half the values the
    source wrote, which is the fabricated-answer outcome this module refuses
    everywhere else.

    The one-element tuple keeps its comma. `(1)` in the substituted body is the
    integer `1`, so a one-element tuple has to render as `(1,)` to stay the
    tuple the source wrote — and the same character is what keeps it a
    different symbol from the list `[1]` and from the bare `1`.
    """
    items = [_display_element_text(e, values, display_scope)
             for e in (expr.elements or ())]
    if not items or not all(items):
        return ""
    body = ", ".join(items)
    if isinstance(expr, F.ListExpr):
        return f"[{body}]"
    return f"({body}{',' if len(items) == 1 else ''})"


def _scoped_node_walks(stmts):
    """`(enclosing, nodes, in_function_scope)` per CALLABLE SCOPE in
    `stmts`: a top-level function, each struct METHOD, and everything
    else at module scope.

    The one scope walk behind the bare-call demand readers
    (`_bracketed_calls_pair`'s derive, `inferred_demands_for`).
    `_existential_units` below already walked methods this way; the
    bare walks read a method body at MODULE scope only
    (`enclosing=None` for every non-`FunctionDef` statement), so a
    method's own parameters were invisible to `_declared_types_in_scope`
    and a bare call over them inferred nothing -- measured on
    `_rng.mojo`'s `_RandomState.random_float64` (step-22 row 39):
    `var range = max - min` over two `Float64` METHOD parameters, bare
    `isnan(range)`, refused at the export gate although the reader
    (row 39 locus 1) and the admission (step-22-c locus 1) both land
    for the same shape in a free function. A method is its own scope
    here exactly as `_existential_units` states.

    A struct's NON-method nodes (field defaults, comptime aliases)
    keep the module-scope walk, with the method bodies' nodes excluded
    by identity so no call is read in two scopes -- the scope a call
    is read in decides both its value bindings and its declared
    types, and two answers for one call site is a demand nobody
    stated.
    """
    from formal import model as M                  # lazy — cycle
    for st in stmts or []:
        if isinstance(st, F.FunctionDef):
            yield st, list(M.iter_nodes(st)), True
        elif isinstance(st, F.StructDef):
            skip_ids = set()
            for m in (getattr(st, "methods", None) or []):
                if not isinstance(m, F.FunctionDef):
                    continue
                mnodes = list(M.iter_nodes(m))
                skip_ids.update(id(n) for n in mnodes)
                yield m, mnodes, True
            rest = [n for n in M.iter_nodes(st) if id(n) not in skip_ids]
            yield None, rest, False
        else:
            yield None, list(M.iter_nodes(st)), False


def _open_parameter_names(fn) -> tuple:
    """`(all, values)`: the bracket parameters of the function `fn` — what a
    bracket inside it spells with one of them is bound only when `fn` is
    instantiated — and those of them that stand for a number or a flag."""
    if not isinstance(fn, F.FunctionDef):
        return set(), set()
    from formal import template_overloads as TO   # lazy — cycle
    annotations = getattr(fn, "comptime_param_annotations", None) or {}
    kinds = {str(n).lstrip("*"): TO._VALUE_BOUNDS.get(str(annotations.get(n, "")))
             for n in getattr(fn, "comptime_params", None) or ()}
    # Not a string parameter: a callee over one is compiled with the string it
    # was instantiated with, and left uninstantiated compares a word.
    return ({n for n, k in kinds.items() if k != "str"},
            {n for n, k in kinds.items() if k not in (None, "str")})


def _names_one_of(func, names) -> bool:
    """Whether a bracket argument of the callee `func` is one of `names`."""
    return any(isinstance(e, F.IdentExpr) and e.name in names
               for e in bracket_items(func))


def _bracketed_calls_pair(consumer_src: str) -> tuple:
    """`(type-arg map, permissive map, bare-inferred map)` for
    `consumer_src`, derived once.  The third map is the bare-INFERRED subset
    of the first (step-22-c round 5): the provenance `instantiate` asks for
    before it admits a bare literal for a function template.

    The ONE walk behind `all_instantiation_calls` and `all_bracketed_calls`:
    they read the SAME top-level statements with the SAME scope bindings and
    differ only in whether a bare literal is a spelling, so computing them
    separately would parse the consumer twice for one demand set.  `derive`
    therefore fills both maps in one pass, and the two public readers take a
    fresh copy of their half (`_derived_from_source` hands back one cached
    object, and `all_instantiation_calls` has always promised fresh lists).

    The walk is per top-level statement rather than one flat walk, because
    "is this identifier a value binding" is a question about the SCOPE the call
    is written in and `iter_nodes` has no parent: `Pair[t]()` is a demand when
    `t` is a type and not one when `t` is the local `var t = Float64` two lines
    above it, and nothing below the callee can tell those apart. So each
    function is walked with its own bindings
    (`formal/build.py::_names_bound_in`) and each module-level statement with
    the module's own table (`formal/model.py::collect_module_symbols`).

    **Once per source text, not once per imported module.**  The parse is still
    made once per call, and the call is still made once per imported module
    (`formal/imports.py::instantiation_demands`) over one unchanged consumer —
    7 extra full parses of a 271 KB `myinterpreter.py` and 22 each of
    `std/simd.mojo`, measured.  The answer is a function of the text alone, so
    it is derived once per distinct text (`_derived_from_source`, whose key and
    bound are documented above `_DERIVED`).
    """
    def derive():
        facts = _consumer_facts(consumer_src)
        stmts = facts.stmts
        # The call site spells the name AS BOUND in this unit (`P` for
        # `from pairlib import Pair as P`), and the demand has to name the
        # template the DEFINING module gave it — see `local_defining_names`.
        defining = facts.defining_names()
        module_level = facts.module_level()
        typed: dict = {}
        permissive: dict = {}
        bare_inferred: dict = {}
        tnames = set(demandable_template_names(consumer_src))    # once, not per call node
        declared = [st.name for st in stmts
                    if isinstance(st, (F.FunctionDef, F.StructDef))]
        sole = {n for n in declared if declared.count(n) == 1}
        for enclosing, scope_nodes, in_fn in _scoped_node_walks(stmts):
            values = facts.scope_values(enclosing, in_fn)
            # The display-scope guard (round 9, W2-d): a display element
            # naming this scope's own template parameter is not a
            # closed spelling — see `_display_element_text`.
            display_scope = facts.display_scope(enclosing)
            open_names, open_values = _open_parameter_names(enclosing)
            for node in scope_nodes:
                if not isinstance(node, F.CallExpr):
                    continue
                base = _callee_base(node)
                if base is not None:
                    base = defining.get(base, base)
                    if _names_one_of(node.func, open_values) or (
                            base not in sole
                            and _names_one_of(node.func, open_names)):
                        # `g[n]()` inside `f[n: Int]` states no
                        # instantiation: a number is not yet there. Nor does
                        # `g[T]()` with `g` imported or overloaded, where `T`
                        # names no type to choose a template by; a `g` this
                        # module declares once needs no choice.
                        continue
                    loose = _bracket_all_args(node.func, values,
                                              display_scope)
                    if loose:
                        permissive.setdefault(base, set()).add(tuple(loose))
                    args = _bracket_type_args(node.func, values,
                                              display_scope)
                    if args:
                        typed.setdefault(base, set()).add(tuple(args))
                elif isinstance(node.func, F.IdentExpr):
                    # A bare call to a template this module declares: the type
                    # arguments are inferred from the argument annotations.
                    bname = node.func.name
                    if bname in tnames:
                        inferred = _bare_call_demand(
                            consumer_src, bname, stmts,
                            enclosing,
                            node, module_level, tolerate_unreadable=False,
                            consumer_src=consumer_src, facts=facts)
                        if inferred:
                            typed.setdefault(bname, set()).add(inferred)
                            # The bare-INFERRED subset of `typed`, kept apart
                            # because it is the ONLY provenance `instantiate`
                            # admits a bare literal for a FUNCTION template
                            # under (step-22-c round 5): a bracketed call that
                            # produced the same tuple is the local
                            # specialization machinery's, and merging the two
                            # here would admit `widen[3]` by the back door.
                            bare_inferred.setdefault(bname, set()).add(inferred)
        return ({k: tuple(sorted(v)) for k, v in typed.items()},
                {k: tuple(sorted(v)) for k, v in permissive.items()},
                {k: tuple(sorted(v)) for k, v in bare_inferred.items()})
    return _derived_from_source("all_instantiation_calls", consumer_src, derive)


def all_instantiation_calls(consumer_src: str) -> dict:
    """`{base name: sorted([(type arg, …), …])}` — every bracketed callee in
    `consumer_src` whose bracket spells concrete TYPE arguments.

    Unfiltered: it does not know which module declares what, because that is a
    question about the import closure and this is a question about ONE source.
    A program importing `std.collections` reaches thirty modules through its
    package's re-exports (`formal/imports.py::instantiation_demands`), so
    filtering per module by re-parsing the consumer made the cost of a demand
    set a product where it only needed to be a sum.

    A bare literal is deliberately NOT here — that is
    `all_bracketed_calls`'s half — and the asymmetry is the documented one: a
    value at the top level of a bracket is `tile[2, 3]`'s shape, a comptime
    specialization the local machinery answers, and it becomes a boundary
    symbol only when a declaration has a position of a value KIND for it
    (`value_demands_for`).
    """
    return {k: list(v) for k, v in _bracketed_calls_pair(consumer_src)[0].items()}


def all_bracketed_calls(consumer_src: str) -> dict:
    """Like `all_instantiation_calls` but a bare literal IS a spelling.

    A SUPERSET: every entry `all_instantiation_calls` returns is here, plus the
    brackets whose items all have some spelling once a bare literal counts.
    This is the candidate set for a comptime-VALUE argument, and it is not a
    demand set by itself — `Pair[2]` (a value in a TYPE parameter's position)
    and `tile[2, 3]` (a function's value specialization) are both here, and
    `value_demands_for` is what refuses them, by asking `instantiate` whether
    the declaration a module OWNS admits the arguments (`instantiate`'s bare-
    value kind check is the admission test).  Splitting the literal out of the
    strict reader is what keeps the two pinned non-demands above non-demands
    without giving up the `Tagged[Int, 0]` case.
    """
    return {k: list(v) for k, v in _bracketed_calls_pair(consumer_src)[1].items()}


def bare_inferred_calls(consumer_src: str) -> dict:
    """`{base name: sorted([(arg, …), …])}` — the BARE calls in
    `consumer_src` to templates `consumer_src` itself declares whose type
    arguments were inferred from declared argument types (`_bare_call_demand`).

    The provenance half of `all_instantiation_calls`: every entry here is also
    there, but the converse is false — a bracketed `Pair[Int]()` is in the
    first map and not here.  `instantiate_all` asks this map (for an imported
    template, `inferred_demands_for`'s result, which is the same reader over
    another module's templates) which demands it may admit a bare literal for
    under a FUNCTION template; everything else keeps the bracketed refusal.
    """
    return {k: list(v) for k, v in _bracketed_calls_pair(consumer_src)[2].items()}


#: A type-argument spelling an ANNOTATION reader will carry into a demand: a
#: bare or dotted identifier, or an integer literal (a comptime-VALUE type
#: argument, as in `Random[10]`), and nothing else.  An annotation is a STRING
#: by the time this module sees it (`VarDecl.type_ann`), so the
#: nested-application spelling `List[Int]` — which `type_arg_text` mangles to
#: `List_Int` for a CALL bracket — cannot be converted here without a second
#: copy of that mangling.  The conservative direction is to leave it OUT: no
#: demand is invented for a spelling this reader cannot name exactly, and the
#: construction keeps the refusal it has today rather than binding a body
#: under a name nobody computed.  An integer literal needs no mangling rule of
#: its own — its text IS its spelling, exactly as `_value_literal_arg_text`
#: spells a bracket item — and `instantiate` remains the admission test that
#: says whether the declaration takes a value argument there at all.
_ANNOTATION_TYPE_ARG_RE = re.compile(r"^-?\d+$|^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")


def _return_type_key(callee_name: str) -> str:
    """Key under which a function's declared `->` annotation lives in the scope
    table.  `name()` is not an identifier, so it can never collide with a
    parameter or `var` of the same name (16d)."""
    return callee_name + "()"


def _function_type_return(ann) -> str:
    """The return type of a FUNCTION-TYPE annotation, or "" when `ann` is not
    one (step-22-c locus 2, row 29).

    A parameter declared `func: def() thin -> T_out` reaches this reader with
    the parser's normalized spelling `def ... -> T_out` (the argument list
    collapses to `...`), so the return is read off the LAST `->`.  A
    conversion prefix on the return (`ref[origin] T`, `owned T`) is stripped:
    the declared-type table carries TYPES, and a call result's type is `T`
    whatever storage the return convention wraps it in.
    """
    if not isinstance(ann, str):
        return ""
    m = re.match(r"^\s*def\b.*->\s*(.+?)\s*$", ann, re.S)
    if not m:
        return ""
    ret = re.sub(r"^(?:ref|owned|inout|mut)\s*(?:\[[^\]]*\]\s*)?", "",
                 m.group(1).strip())
    return ret.strip()


def _owning_struct(stmts, method):
    """The top-level struct of `stmts` that declares this method node."""
    for st in stmts or ():
        if isinstance(st, F.StructDef) \
                and any(m is method for m in (st.methods or ())):
            return st
    return None


def _constructible_structs(stmts) -> set:
    """Every struct name declared anywhere in `stmts`, nested ones included."""
    from formal import model as M                  # lazy — cycle
    return {getattr(n, "name", None) for n in M.iter_nodes(stmts or ())
            if isinstance(n, F.StructDef)} - {None}


def _declared_types_in_scope(stmts, enclosing_stmt=None,
                             ctor_structs=None) -> dict:
    """`{name: annotation string}` for the names a bare call's arguments can be
    read against: the enclosing function's parameters and `VarDecl`
    annotations, or — at module level — every annotated `VarDecl` in `stmts`.

    The one scope table behind `infer_bare_call`.  A parameter with no
    annotation maps to `None`, and an earlier entry wins over a later
    `VarDecl` of the same name (`setdefault`), exactly as the two copies of
    this table that `derive` and `inferred_demands_for` used to build did.

    Also includes function declarations' return types (16d), so a bare call to
    a function with a declared `->` annotation resolves to that annotation.
    And a `var a = <call>` with no explicit annotation resolves through the
    callee's declared return type.

    A FUNCTION-TYPED parameter or `var` (`func: def() thin -> T_out`, row 29)
    contributes the same `name()` key from its ANNOTATION: the parameter is
    not a `FunctionDef` node for Pass 1 to find, so without this read
    `var x = func()` resolved to no type at all and every bare call consuming
    `x` inferred nothing — measured on `quick_bench.mojo`'s `keep(x)`.
    callee's declared return type. And a `var a = <operator expr>` with no
    explicit annotation resolves through the operator-result rule in
    `_declared_type_of_expr` (step-22 row 39: `var range = max - min` over
    two `Float64` parameters is itself read as `Float64`).

    `ctor_structs` is `_constructible_structs(stmts)` for a caller that asks
    about many scopes of one module and has it already; it is a walk of the
    WHOLE module, so re-deriving it per scope is quadratic in the module.
    """
    from formal import model as M
    declared: dict = {}
    owner = None
    if isinstance(enclosing_stmt, F.FunctionDef):
        owner = _owning_struct(stmts, enclosing_stmt)
        own_name = owner.name if owner is not None \
            and not getattr(owner, "type_param_names", None) else None
        for entry in (getattr(enclosing_stmt, "params", None) or []):
            if isinstance(entry, (list, tuple)) and entry:
                declared[entry[0]] = entry[1] if len(entry) > 1 else None
                if own_name and declared[entry[0]] == "Self":
                    declared[entry[0]] = own_name
                ret = _function_type_return(
                    entry[1] if len(entry) > 1 else None)
                if ret:
                    declared.setdefault(_return_type_key(entry[0]), ret)
        scope = getattr(enclosing_stmt, "body", None) or []
    elif stmts is None:
        return declared
    else:
        scope = stmts

    if owner is not None:
        for fld in (getattr(owner, "fields", None) or []):
            ann = getattr(fld, "type_ann", None)
            if isinstance(ann, str) and ann.strip():
                declared["self." + fld.name] = ann.strip()
        if own_name:
            declared[_return_type_key("Self")] = own_name

    # Pass 1: collect function declarations' return types (16d).
    for n in M.iter_nodes(scope):
        if isinstance(n, F.FunctionDef) and getattr(n, "return_type", None):
            declared.setdefault(_return_type_key(n.name), n.return_type)

    # Pass 2: collect VarDecl annotations; a call-initialised local with no
    # explicit annotation resolves through the callee's declared return type.
    # A constructor-initialised local (`var w = W(…))` resolves to the
    # STRUCT it constructs when no declared return answers (round 11,
    # row 31: the concrete `_write_float(w, v)` call inferred nothing for
    # its writer from an unannotated `var w = W(10)` — the existential
    # reader's ctor-var rule (`_existential_ctor_vars`), now the shared
    # table's.  Bare constructor names only: a bracketed `Pair[Int]()`
    # spells its type arguments and goes through the call rules).
    if ctor_structs is None:
        ctor_structs = _constructible_structs(stmts)
    for n in M.iter_nodes(scope):
        if not isinstance(n, F.VarDecl) or not getattr(n, "name", None):
            continue
        ann = n.type_ann
        if not isinstance(ann, str) or not ann.strip():
            value = getattr(n, "value", None)
            if isinstance(value, F.CallExpr):
                callee = getattr(value, "func", None)
                callee_name = (
                    getattr(callee, "name", None) if isinstance(callee, F.IdentExpr) else None
                )
                if callee_name:
                    ann = declared.get(_return_type_key(callee_name))
                    if ann is None and callee_name in ctor_structs:
                        ann = callee_name
            elif isinstance(value, (F.BinaryOp, F.UnaryOp)):
                ann = _declared_type_of_expr(value, declared)
        if isinstance(ann, str) and ann.strip():
            declared.setdefault(n.name, ann)
            ret = _function_type_return(ann)
            if ret:
                declared.setdefault(_return_type_key(n.name), ret)
    return declared



def _bare_call_arg_annotations(call, declared, scope) -> tuple:
    """([annotation or None per argument], has_literal) for a bare call (16c).
    Keyword arg values that are literals also block inference."""
    ctypes = []
    has_literal = False
    for arg in (getattr(call, "args", None) or []):
        # First, try the direct declaration lookup for simple identifiers
        ann = declared.get(arg.name) if isinstance(arg, F.IdentExpr) else None
        if isinstance(ann, str) and ann.strip():
            ctypes.append(ann)
            continue
            
        # For non-identifier arguments, use _declared_type_of_expr to read from scope
        if isinstance(arg, F.IdentExpr):
            # This is a simple identifier, should have been caught above
            ctypes.append(None)
        else:
            # For transfers (x^), member access (self.f), calls, etc.
            ann = _declared_type_of_expr(arg, scope)
            if isinstance(ann, str) and ann.strip():
                ctypes.append(ann)
            else:
                ctypes.append(None)
        if not isinstance(arg, F.IdentExpr) and type(arg).__name__.endswith('Literal'):
            has_literal = True
    for kw in (getattr(call, "kwargs", None) or []):
        try:
            karg = kw[1]
        except Exception:
            continue
        if not isinstance(karg, F.IdentExpr) and type(karg).__name__.endswith('Literal'):
            has_literal = True
    return ctypes, has_literal


# ── declared-type reading (step 16d: R1) ─────────────────────────────────

def _declared_type_of_expr(expr, scope) -> str | None:
    """The DECLARED type of an expression, read from declarations only — never
    from a body (R1). Returns None when no declaration names it.

    Order (from Q1's chosen reading):
      1. identifier → its declared annotation (parameter, VarDecl, or module-level symbol)
      2. `x^` transfer / `UnaryOp` wrapping an identifier → the identifier's declared type
      3. `self.f` field read → declared field annotation of the enclosing struct
      4. call to a function/ctor with a declared return annotation → that annotation
         (with the callee's own template parameters substituted if the call itself
         was inferred)
      5. a local `var a = <call>` → the call's declared return type (same rule as 4)
      6. an operator expression whose OPERAND types are themselves read by
         rules 1-5 (step-22 row 39) → the operator-result type, under the
         narrow rules below. This adds no body reading: the operands' types
         come from declarations, and the result rule is a typing rule applied
         to those declared types, exactly as rule 4 applies a declared `->`
         to a call. Rules: `+ - * & | ^` over two operands of the SAME
         declared type keep that type (Scalar arithmetic is same-typed);
         `<<`/`>>` keep the LEFT operand's type (the shift count's type does
         not enter the result); comparisons over two same-typed operands are
         `Bool`; `and`/`or` over two `Bool` operands are `Bool`; unary `-`/`+`
         keep the operand type; `not` over a typed operand is `Bool`. Mixed
         operand types (different widths, a literal beside a typed operand)
         refuse -- no promotion is guessed. `/`, `//`, `%` and `**` are
         excluded rather than guessed at: their result type is not a
         same-type preservation in general, so they read as undeclared here.

    Anything else → None.
    """
    if isinstance(expr, F.IdentExpr):
        return scope.get(expr.name)
    if isinstance(expr, F.UnaryOp):
        op = getattr(expr, "op", None)
        operand = getattr(expr, "operand", None)
        if op == '^':
            if isinstance(operand, F.IdentExpr):
                return scope.get(operand.name)
            return None
        if op in ('-', '+'):
            return _declared_type_of_expr(operand, scope) \
                if operand is not None else None
        if op == 'not':
            return "Bool" if operand is not None \
                and _declared_type_of_expr(operand, scope) else None
        return None
    if isinstance(expr, F.BinaryOp):
        op = getattr(expr, "op", None)
        lt = _declared_type_of_expr(getattr(expr, "left", None), scope)
        if op in ('<<', '>>'):
            return lt.strip() if isinstance(lt, str) and lt.strip() else None
        rt = _declared_type_of_expr(getattr(expr, "right", None), scope)
        if not (isinstance(lt, str) and lt.strip()
                and isinstance(rt, str) and rt.strip()):
            return None
        lt, rt = lt.strip(), rt.strip()
        if lt != rt:
            return None
        if op in ('==', '!=', '<', '<=', '>', '>='):
            return "Bool"
        if op in ('and', 'or'):
            return "Bool" if lt in ("Bool", "bool") else None
        if op in ('+', '-', '*', '&', '|', '^'):
            return lt
        return None
    if isinstance(expr, F.MemberExpr) \
            and isinstance(getattr(expr, "obj", None), F.IdentExpr) \
            and getattr(expr.obj, "name", None) == "self":
        return scope.get("self." + expr.member)
    if isinstance(expr, F.CallExpr):
        fn = getattr(expr, "func", None)
        callee_name = getattr(fn, "name", None) if isinstance(fn, F.IdentExpr) else None
        if callee_name is None:
            return None
        ret = scope.get(_return_type_key(callee_name))
        if isinstance(ret, str) and ret.strip():
            return ret.strip()
        # `Int(x)` constructs an `Int`: a builtin scalar's name is its type.
        if ret is None and callee_name in _BUILTIN_SCALAR_CTORS \
                and callee_name not in scope:
            return callee_name
    return None


_BUILTIN_SCALAR_CTORS = frozenset(("Int", "Float64", "Bool", "String"))


def _literal_argument_fits(arg, ann: str) -> bool:
    """Whether a literal argument is a value of the declared type `ann` as this
    path passes it: one word, read by the callee with no conversion.

    `pick(c, 0, x)` binds `T` from `x` alone, and the `0` then has to be one:
    it is an `Int`, and it is not a `Float64` or a struct with an implicit
    `__init__`, where Mojo converts and this path would hand over the 0."""
    from formal import model as M                  # lazy — cycle
    if isinstance(arg, F.BoolLiteral):
        return ann == "Bool"
    if isinstance(arg, F.IntLiteral):
        return ann != "Bool" and M.word_annotation_is_int(ann)
    if isinstance(arg, F.FloatLiteral):
        return M.word_annotation_is_float(ann)
    if isinstance(arg, F.StringLiteral):
        return ann in M.STRING_TYPE_NAMES
    return False


def _is_literal(arg) -> bool:
    return isinstance(arg, (F.BoolLiteral, F.IntLiteral, F.FloatLiteral,
                            F.StringLiteral))


#: `SIMD[T]` / `SIMD[T, w]` as a parameter annotation: the element type binds
#: to the element argument of the argument's own SIMD/Scalar application and
#: the width to its width (`1` for a scalar) -- step-22 row 31.
_SIMD_PARAM_RE = re.compile(r'^SIMD\[\s*([^,\[\]]+)\s*(?:,\s*([^,\[\]]+)\s*)?\]$')

#: `Scalar[T]` as either side of the same binding (step-22 row 31): a scalar
#: IS `SIMD[T, 1]`, so it decomposes exactly like the SIMD spelling with the
#: width settled to `1`.
_SCALAR_PARAM_RE = re.compile(r'^Scalar\[\s*([^\[\],]+)\s*\]$')

#: The closed scalar-alias table of `std/simd.mojo` (lines 120-240):
#: `comptime Float64 = Scalar[DType.float64]` and its siblings. A declared
#: argument annotation spelled with one of these names IS a `Scalar[...]`
#: application of width 1, so the SIMD binder below decomposes it exactly as
#: it decomposes the bracketed spelling (step-22 row 39: `range: Float64`,
#: read off `max - min` by the operator-result rule, must bind isnan's
#: `dtype` to `DType.float64`, not to the whole alias name). `Byte` is the
#: chain `Byte = UInt8 = Scalar[DType.uint8]`. Names the stdlib does not bind
#: this way are absent on purpose: the table is measured, not derived by
#: mangling the alias spelling into a dtype name.
_SCALAR_ALIAS_DTYPES = {
    "Int": "DType.int",
    "Int8": "DType.int8",
    "UInt8": "DType.uint8",
    "Byte": "DType.uint8",
    "Int16": "DType.int16",
    "UInt16": "DType.uint16",
    "Int32": "DType.int32",
    "UInt32": "DType.uint32",
    "Int64": "DType.int64",
    "UInt64": "DType.uint64",
    "Int128": "DType.int128",
    "UInt128": "DType.uint128",
    "Int256": "DType.int256",
    "UInt256": "DType.uint256",
    "Float4_e2m1fn": "DType.float4_e2m1fn",
    "Float8_e5m2": "DType.float8_e5m2",
    "Float8_e5m2fnuz": "DType.float8_e5m2fnuz",
    "Float8_e4m3fn": "DType.float8_e4m3fn",
    "Float8_e4m3fnuz": "DType.float8_e4m3fnuz",
    "Float8_e8m0fnu": "DType.float8_e8m0fnu",
    "BFloat16": "DType.bfloat16",
    "Float16": "DType.float16",
    "Float32": "DType.float32",
    "Float64": "DType.float64",
    "UInt": "DType.uint",
}


def _default_text_is_type_spelling(default: str) -> bool:
    """True when a template-parameter default's text is a type spelling accepted
    by `type_arg_text` (16c).  `Int` / `NoneType` are; `False`, `0` and
    `CompilationTarget.current()` are not."""
    d = (default or "").strip()
    if not d:
        return False
    try:
        from fire_compiler import py_tokenize, Parser
        st = Parser(py_tokenize("x = " + d + "\n")).parse_module()
        if not st:
            return False
        expr = getattr(st[0], "value", None)
        if expr is None:
            return False
        return bool(type_arg_text(expr, set()))
    except Exception:
        return False


def _enclosing_template_params(consumer_stmts, enclosing_stmt, consumer_src) -> set:
    """Type-parameter names of the enclosing template (defect #3).

    Read off the declaration itself: a lookup by name answers for the first
    OVERLOAD, and std's second `tile_middle_unswitch_boundaries` declares
    `tile_size` where its first does not."""
    if not isinstance(enclosing_stmt, F.FunctionDef):
        return set()
    import elaborate
    out: set = set(getattr(enclosing_stmt, "comptime_params", None) or ())
    if isinstance(consumer_src, str) and consumer_src:
        # A METHOD's enclosing template is also its STRUCT: a method of
        # `struct Box[T]` binding `T` for a bare call claims a concrete
        # spelling for the struct's own parameter, which the method's
        # own (parameterless) source never names -- the guard above
        # reads only the method. The struct that declares this exact
        # method node contributes its parameters (step-22 row 39,
        # locus (i-b): method scopes entered the bare walks here).
        for st in consumer_stmts or []:
            if not isinstance(st, F.StructDef):
                continue
            if not any(m is enclosing_stmt
                       for m in (getattr(st, "methods", None) or [])):
                continue
            try:
                ssrc = elaborate.extract_struct_source(
                    consumer_src, st.name)
                if ssrc:
                    out.update(elaborate.type_param_names(ssrc))
            except Exception:
                pass
    return out


class _DisplayScope:
    """`{name: closed spelling or ""}` for the names a literal display inside
    `enclosing_stmt` (None at module level) cannot spell as themselves.

    The display's text is substituted into ANOTHER module's template, where
    nothing of this scope exists. A template parameter has no closed spelling
    until its template is instantiated, so it maps to "". A `comptime` name
    does have one when its value folds or is itself a spelling: `comptime r =
    7 % 4` makes `tile[[4, r]]` the instantiation `tile[[4, 3]]`.

    Built on the first lookup: every callable scope of a module is walked for
    demands and almost none of them writes a display."""

    def __init__(self, consumer_stmts, enclosing_stmt, consumer_src):
        self._of = (consumer_stmts, enclosing_stmt, consumer_src)
        self._names = None

    def __contains__(self, name):
        return name in self._table()

    def __getitem__(self, name):
        return self._table()[name]

    def _table(self):
        if self._names is None:
            self._names = self._build(*self._of)
        return self._names

    @staticmethod
    def _build(consumer_stmts, enclosing_stmt, consumer_src) -> dict:
        from formal.build import _names_bound_in    # lazy — cycle
        out: dict = {}
        known: dict = {}
        _bind_comptime_spellings(
            [st for st in consumer_stmts or []
             if isinstance(st, F.ComptimeVarStmt)], out, known)
        # A module-level alias that is not a value keeps its own name, which a
        # demand on this module's own templates can read.
        out = {name: text for name, text in out.items() if name in known}
        if not isinstance(enclosing_stmt, F.FunctionDef):
            return out
        params = _enclosing_template_params(
            consumer_stmts, enclosing_stmt, consumer_src)
        for name in params | _names_bound_in(enclosing_stmt):
            out.pop(name, None)
            known.pop(name, None)
        out.update((name, "") for name in params)
        from formal import model as M               # lazy — cycle
        _bind_comptime_spellings(
            M.iter_nodes(enclosing_stmt.body or []), out, known)
        return out


def _bind_comptime_spellings(nodes, out: dict, known: dict) -> None:
    """Add one scope's `comptime` names to `_DisplayScope`'s table, in source
    order; `known` carries the folded values later ones may read."""
    import mojo.middle.comptime as comptime_eval    # lazy — module docstring
    from formal import model as M                   # lazy — cycle
    seen: set = set()
    for node in nodes:
        if isinstance(node, F.ComptimeForStmt):
            names = [node.target] if isinstance(node.target, str) else [
                n.name for n in M.iter_nodes(node.target)
                if isinstance(n, F.IdentExpr)]
        elif isinstance(node, F.ComptimeVarStmt) \
                and isinstance(node.target, str):
            names = [node.target]
        else:
            continue
        if isinstance(node, F.ComptimeForStmt) or names[0] in seen \
                or node.value is None:
            # A loop's name has one value per iteration, and a name bound
            # twice (the arms of a `comptime if`) has one per arm.
            for name in names:
                out[name] = ""
                known.pop(name, None)
            seen.update(names)
            continue
        name = names[0]
        seen.add(name)
        known.pop(name, None)
        got = comptime_eval.resolve_var(node, known)
        value = got[1] if got and got[0] == "value" else None
        if isinstance(value, (bool, int, float, str)):
            known[name] = value
            out[name] = repr(value)
        else:
            out[name] = _display_element_text(node.value, (), out)


def _inferred_binding_ok(binding, enclosing_tparams) -> bool:
    """Reject a result that is the caller's own parameter or `Self.T` (16c)."""
    for v in (binding or {}).values():
        if not isinstance(v, str):
            continue
        vs = v.strip()
        if vs in enclosing_tparams:
            return False
        # A binding that merely CONTAINS the enclosing parameter
        # (`Scalar[dtype]` bound for `dtype`, step-22 row 31) is the same
        # non-answer with brackets around it, and rejecting only the exact
        # spelling let it through to `instantiate`, which refused it for
        # the wrong reason. Word-boundary matching keeps `DType.float32`
        # and `Tuple[Int]` unaffected by a parameter spelled `dtype`/`T`.
        if any(re.search(r'\b' + re.escape(tp) + r'\b', vs)
               for tp in enclosing_tparams):
            return False
        if re.search(r"\bSelf\b", vs):
            return False
        # An existential (`Some[Writer]`) is not a concrete type: binding the
        # template's parameter to it would invent an instantiation (16e, Q2 B1).
        if re.match(r"^Some\b", vs):
            return False
    return True


def _call_has_unknown_keyword(call, tmpl, kind) -> bool:
    """Unknown keyword -> not inferable (16c)."""
    kws = getattr(call, "kwargs", None) or []
    if not kws:
        return False
    if kind != KIND_FN or not tmpl:
        return True
    try:
        fn = next((s for s in F.parsed_source(tmpl)
                   if isinstance(s, F.FunctionDef)), None)
        if fn is None:
            return True
        names = set()
        for p in (getattr(fn, "params", None) or []):
            if isinstance(p, (list, tuple)) and p:
                n = p[0]
                if isinstance(n, str):
                    names.add(n.lstrip('*'))
        for kw in kws:
            kname = kw[0] if isinstance(kw, (list, tuple)) else kw
            if kname not in names:
                return True
        return False
    except Exception:
        return True


def _effective_fn_args(call, fparams):
    """Positional args by position, keyword args by parameter name (16c)."""
    def _pname(p):
        return p[0] if isinstance(p, (list, tuple)) and p else p
    name_to_idx = {}
    for i, p in enumerate(fparams):
        pn = _pname(p)
        if isinstance(pn, str):
            name_to_idx[pn.lstrip('*')] = i
    eff = [None] * len(fparams)
    for i, arg in enumerate(getattr(call, "args", None) or []):
        if i < len(eff):
            eff[i] = arg
    for kw in (getattr(call, "kwargs", None) or []):
        try:
            kname, karg = (kw[0], kw[1]) if isinstance(kw, (list, tuple)) else (None, None)
        except Exception:
            continue
        if kname in name_to_idx:
            idx = name_to_idx[kname]
            if idx < len(eff):
                eff[idx] = karg
    return eff


def _origin_params_by_fn_param(fn, tmpl, params) -> dict:
    """`{fn parameter name: origin template parameter}` for a FUNCTION
    template (step-22-c locus 2, row 29's `keep`).

    An origin parameter (`origin: Origin` in the template's comptime
    annotations) appears in NO parameter annotation — it sits in the
    `ref[origin]` conversion, which the parser records (prefix form only)
    as `param_convs[name] == 'ref'` while dropping the bracket's name — so
    the annotation walk in `_bind_from_annotations` can never bind it and
    every `keep(x)`-shaped call inferred nothing.  The mapping is read
    from the argument-list TEXT: a `ref[...]`/`mut[...]`/`inout[...]`
    bracket in conversion position (before the parameter name or before
    its annotation — the suffix form's `param_convs` is empty, measured)
    naming THIS origin parameter.  A `Self.o` bracket (a struct method's
    origin, not a function template parameter) names no entry of `params`
    and maps nothing.
    """
    annots = getattr(fn, "comptime_param_annotations", {}) or {}
    origin_params = {p for p in params
                     if re.match(r"^\s*Origin\b", str(annots.get(p, "")))}
    if not origin_params:
        return {}
    import elaborate
    from fire_compiler import split_top_level_commas
    out: dict = {}
    for seg in split_top_level_commas(elaborate._argument_list_text(tmpl)):
        m = re.match(r"(?:(?:ref|mut|inout|owned|out)\s*"
                     r"(?:\[[^\]]*\]\s*)?)?(\*?\*?[A-Za-z_]\w*)",
                     seg.strip())
        if not m:
            continue
        pname = m.group(1).lstrip('*')
        # The `ref[...]` bracket in CONVERSION position — before the name
        # (`ref[origin] value: T`) or before its annotation (`value:
        # ref[origin] T`).  Text, not `param_convs`: the parser records the
        # conversion only for the prefix form (measured: the suffix form's
        # `param_convs` is `{}`), and both spellings name the same origin.
        b = re.search(r"(?:^\s*|:\s*)(?:ref|mut|inout)\s*"
                      r"\[\s*([A-Za-z_][\w.]*)\s*\]", seg)
        if not b:
            continue
        oname = b.group(1)
        if oname.startswith("Self."):
            oname = oname[5:]
        if oname in origin_params:
            out[pname] = oname
    return out


def _bind_from_annotations(call, declared, tmpl, params,
                           enclosing_ref_params=()) -> dict:
    """Keyword-aware binding of template params from argument annotations and
    type-spelled defaults (16c).  Comptime-value defaults do NOT settle a param.

    `enclosing_ref_params` names the enclosing function's parameters passed
    by `ref` (step-22-c locus 2): an origin bound from such an argument
    would be the ENCLOSING template's origin wearing a concrete spelling,
    so origin binding below declines those arguments and the call keeps
    refusing — the generic forwarder `wrap[origin](ref[origin] v): keep(v)`
    is not a concrete instantiation.
    """
    import elaborate
    binding: dict = {}
    fn = next((s for s in F.parsed_source(tmpl)
               if isinstance(s, F.FunctionDef)), None)
    if fn is not None:
        fparams = getattr(fn, "params", None) or []
        eff = _effective_fn_args(call, fparams)
        shared: dict = {}                # param -> [(argument, declared type)]
        for i, arg in enumerate(eff):
            if arg is None or i >= len(fparams):
                continue
            pentry = fparams[i]
            pann = pentry[1] if isinstance(pentry, (list, tuple)) and len(pentry) > 1 else None
            if not isinstance(pann, str):
                continue
            # An inline argument (`isnan(max - min)`) reads exactly as the same
            # expression bound to a local does (row 39): its type comes from
            # declarations, never from a literal.
            arg_ann = _declared_type_of_expr(arg, declared)
            bare = pann.strip().removeprefix("Self.")
            if bare in params:
                shared.setdefault(bare, []).append((arg, arg_ann))
            if not isinstance(arg_ann, str) or not arg_ann.strip():
                continue
            arg_ann = arg_ann.strip()
            pann_s = pann.strip()
            if pann_s.startswith('Self.'):
                pann_s = pann_s[5:]
            if pann_s in params:
                binding[pann_s] = arg_ann
                continue
            m = _SIMD_PARAM_RE.match(pann_s)
            if m:
                tp = m.group(1).strip()
                if tp in params:
                    # Bind the ELEMENT parameter to the element argument of
                    # the argument's own SIMD/Scalar application, and the
                    # width parameter to its width (`1` for a Scalar) --
                    # step-22 row 31 (`isnan(value)`, `value: Scalar[dtype]`).
                    # Binding the whole annotation (`Scalar[DType.float32]`)
                    # as the dtype produced a tuple `instantiate` could only
                    # refuse, so a CONCRETE declared argument inferred
                    # nothing. An annotation that is not a SIMD/Scalar
                    # application names no element dtype this way and binds
                    # nothing here. An element/width that is the ENCLOSING
                    # template's own parameter is rejected downstream by
                    # `_inferred_binding_ok`, now including the bracketed
                    # spelling this decomposition used to produce.
                    am = _SIMD_PARAM_RE.match(arg_ann)
                    if am:
                        binding[tp] = am.group(1).strip()
                        if m.group(2) and m.group(2).strip() in params:
                            w = am.group(2).strip() if am.group(2) else '1'
                            binding[m.group(2).strip()] = w
                    else:
                        am = _SCALAR_PARAM_RE.match(arg_ann)
                        if am:
                            binding[tp] = am.group(1).strip()
                            if m.group(2) and m.group(2).strip() in params:
                                binding[m.group(2).strip()] = '1'
                        elif arg_ann in _SCALAR_ALIAS_DTYPES:
                            # `x: Float64` IS `Scalar[DType.float64]`, width 1
                            # (the closed table above; row 39's `range`).
                            binding[tp] = _SCALAR_ALIAS_DTYPES[arg_ann]
                            if m.group(2) and m.group(2).strip() in params:
                                binding[m.group(2).strip()] = '1'
                    continue
            sm = _SCALAR_PARAM_RE.match(pann_s)
            if sm and sm.group(1).strip() in params:
                am = _SCALAR_PARAM_RE.match(arg_ann)
                if am:
                    binding[sm.group(1).strip()] = am.group(1).strip()
                    continue
                if arg_ann in _SCALAR_ALIAS_DTYPES:
                    binding[sm.group(1).strip()] = _SCALAR_ALIAS_DTYPES[arg_ann]
                    continue
            for tp in params:
                if re.search(r'\b' + re.escape(tp) + r'\b', pann_s):
                    binding[tp] = arg_ann
                    break
        # `def pick[T](c: Bool, a: T, b: T)`: every argument declared `T` has
        # to be one.  Binding `T` from whichever was readable passed the others
        # as they were, and `pick(c, n, x)` with an `Int` and a `Float64`
        # returned the integer's word as a double.
        for tp, uses in shared.items():
            if tp not in binding or len(uses) < 2:
                continue
            want = binding[tp]
            if not all(_literal_argument_fits(arg, want) if _is_literal(arg)
                       else isinstance(ann, str) and ann.strip() == want
                       for arg, ann in uses):
                return {}
        # Origin parameters (step-22-c locus 2): bound from the argument's
        # STORAGE, not its type — an owned local or owned parameter passed
        # by name is mutable storage in this frame, and `MutOrigin`
        # (`Origin[mut=True]`, `formal/model/layout.py`'s alias table) is
        # its spelling.  Every fn parameter sharing the origin must
        # qualify: one literal or call-result argument among them leaves
        # the origin unbound (its anonymous origin is not this frame's
        # storage to name), and an argument that is itself the enclosing
        # function's `ref` parameter forwards an enclosing origin, which
        # no concrete spelling may claim (`enclosing_ref_params`).
        origin_for = _origin_params_by_fn_param(fn, tmpl, params)
        if origin_for:
            eref = set(enclosing_ref_params or ())
            by_origin: dict = {}
            for i, arg in enumerate(eff):
                if arg is None or i >= len(fparams):
                    continue
                pentry = fparams[i]
                pname = (pentry[0] if isinstance(pentry, (list, tuple))
                         and pentry else pentry)
                if not isinstance(pname, str):
                    continue
                op = origin_for.get(pname.lstrip('*'))
                if op:
                    by_origin.setdefault(op, []).append(arg)
            for op, oargs in by_origin.items():
                if op in binding or not oargs:
                    continue
                def _owned_local(a):
                    return (isinstance(a, F.IdentExpr)
                            and a.name not in eref
                            and isinstance(declared.get(a.name), str)
                            and bool(declared.get(a.name).strip()))
                if all(_owned_local(a) for a in oargs):
                    binding[op] = "MutOrigin"
    defaults = elaborate.type_param_defaults(tmpl)
    for p in params:
        if p not in binding:
            dtext = defaults.get(p, '')
            if not dtext or not str(dtext).strip():
                continue
            dtext_s = str(dtext).strip()
            if _default_text_is_type_spelling(dtext_s):
                d = elaborate._default_type_arg(dtext_s)
                if d is not None:
                    binding[p] = d
            # else comptime-value default: leave unset (16c)
    return binding

def infer_bare_call(consumer_stmts, enclosing_stmt, call, template_src, kind, module_level_values=None, consumer_src=None, facts=None):
    """Concrete type-argument tuple for a BARE call, or None (16b/16c).
    16c: kwargs matched by name (unknown -> None), type-spelled defaults may
    settle uninferred params, comptime-value defaults refuse, result that is
    the enclosing template's own parameter or Self.T -> None.

    `facts` is `consumer_src`'s `_ConsumerFacts` when `consumer_stmts` IS its
    cached parse; a caller holding another tree leaves it out and the scope is
    read from the tree it passed.
    """
    import elaborate
    func = getattr(call, "func", None)
    if not isinstance(func, F.IdentExpr):
        return None
    if _call_has_unknown_keyword(call, template_src, kind):
        return None
    declared = facts.declared_types(enclosing_stmt) if facts is not None \
        else _declared_types_in_scope(consumer_stmts, enclosing_stmt)
    arg_ctypes, has_literal = _bare_call_arg_annotations(call, declared, declared)
    enclosing_tparams = facts.template_params(enclosing_stmt) \
        if facts is not None else _enclosing_template_params(
            consumer_stmts, enclosing_stmt, consumer_src)

    if kind == KIND_FN:
        if not template_src:
            return None
        params = elaborate.type_param_names(template_src)
        if not params:
            return None
        has_kwargs = bool(getattr(call, "kwargs", None) or [])
        defaults = elaborate.type_param_defaults(template_src)
        has_comptime_default = any(
            d and str(d).strip() and not _default_text_is_type_spelling(str(d))
            for d in defaults.values())
        # There is deliberately NO call to `elaborate.infer_type_args` here (16e
        # review): it unifies against C TYPES, and `c_to_mojo` maps every spelling
        # it does not know (`Float64`, `Bool`, a struct name) to `Int`, so feeding
        # it the argument's declared annotation bound `T := Int` for anything but
        # `Int` -- `ident(x)` with `x: Float64` printed the bit pattern.  The
        # annotation reader below binds the annotation itself.
        # The enclosing function's own `ref` parameters (step-22-c locus 2):
        # an origin bound from one of those would claim a concrete spelling
        # for the enclosing template's origin.
        enclosing_ref_params = {
            n for n, c in ((getattr(enclosing_stmt, "param_convs", None)
                            or {}).items())
            if c == "ref"} if isinstance(enclosing_stmt, F.FunctionDef) else set()
        if isinstance(enclosing_stmt, F.FunctionDef) \
                and isinstance(consumer_src, str) and consumer_src:
            # The suffix form (`value: ref[origin] T`) records no conv, so
            # the AST table above misses it; the enclosing source's own
            # origin mapping (_origin_params_by_fn_param's text read) names
            # those parameters by the same rule the callee side uses.
            try:
                esrc = elaborate.extract_fn_source(
                    consumer_src, enclosing_stmt.name)
                if esrc:
                    enclosing_ref_params |= set(
                        _origin_params_by_fn_param(
                            enclosing_stmt, esrc,
                            elaborate.type_param_names(esrc)))
            except Exception:
                pass
        binding = _bind_from_annotations(
            call, declared, template_src, params,
            enclosing_ref_params=enclosing_ref_params)
        if all(p in binding for p in params):
            if not _inferred_binding_ok(binding, enclosing_tparams):
                return None
            return tuple(binding[p] for p in params)
        return None
    if kind == KIND_STRUCT:
        if getattr(call, "kwargs", None):
            return None
        module_src = getattr(call, '_module_src', None)
        if module_src is None:
            module_src = template_src if isinstance(template_src, str) else ''
        name = local_defining_names(consumer_stmts).get(func.name, func.name) \
            if facts is None else facts.defining_names().get(func.name, func.name)
        inferred = elaborate.infer_struct_type_args(module_src, name, arg_ctypes)
        if inferred and _inferred_binding_ok({str(i): v for i, v in enumerate(inferred)}, enclosing_tparams):
            return tuple(inferred)
        return None
    return None


def _bare_call_demand(module_src, base, stmts, enclosing_stmt, call, module_level,
                      *, tolerate_unreadable, consumer_src=None, facts=None):
    """The validated type-argument tuple for the bare call `call` to `base`, a
    template of `module_src`, or `None`.

    Shared tail of the two entries to `infer_bare_call`.  `instantiate` is asked
    whether the inferred arguments are admitted (its result is discarded; its
    `MonomorphError` is the point).  `tolerate_unreadable` is the imported-module
    entry's policy: a name whose template neither extractor can read is skipped,
    where the consumer-module entry lets the refusal stand (`template_kind`) or
    infers against no template text (`_template_source`).
    """
    try:
        kind = template_kind(module_src, base)
    except MonomorphError:
        if tolerate_unreadable:
            return None
        raise
    try:
        tmpl = _template_source(module_src, base, kind)
    except MonomorphError:
        if tolerate_unreadable:
            return None
        tmpl = None
    call._module_src = module_src
    inferred = infer_bare_call(stmts, enclosing_stmt, call, tmpl, kind, module_level, consumer_src,
                               facts=facts)
    if not inferred:
        return None
    # The admission test can raise MonomorphError for a comptime specialization
    # of a function template (any name -- there is no `sqrt`/
    # `count_leading_zeros` exception; see the decision at the bare-value
    # refusal in `instantiate`).  The local machinery owns the BRACKETED call,
    # not this bare one, so treat any such refusal as "not a demand" here.
    # The test is asked with THIS call's provenance (`bare_inferred=True`,
    # step-22-c round 5): a bare call has no bracket for the specialization
    # machinery to read, so a bare literal inferred for a function template's
    # VALUE parameter — the `isnan` shape (`DType.float32`, `1`) — is admitted
    # here and published as a boundary symbol by `instantiate_all`, which is
    # handed the same provenance.  Every other refusal (a literal in a TYPE
    # parameter's position, arity, bounds) still reads as not-a-demand.
    try:
        instantiate(module_src, base, tuple(inferred), bare_inferred=True)
    except MonomorphError:
        return None
    return tuple(inferred)


def annotated_construction_demands(stmts, templates=None, skip=()) -> list:
    """`[(base, (type arg, …), call), …]` for `x: Base[…] = Base(…)` and for
    `self.f = Base(…)` under a field declared `f: Base[…]`.

    A type argument WRITTEN IN A NON-CALL POSITION is not a demand to
    `all_instantiation_calls`, which walks CALL sites: `VarDecl.type_ann` is a
    STRING by the time an AST carries it (`x: Base[Int]`), not a subscript node,
    so the bracket in it is invisible to every reader built on the parsed tree.
    The construction on the right is a bare `Base(...)`, and because the
    template's own body was dropped by `without_template_bodies` it names no
    struct and no function — the binding loses its home and the field read is
    refused, or the image carries a call nothing provides.  This is the reader
    that turns the ANNOTATION into a demand, so the machinery that already
    handles an explicit-bracket call (`instantiate_all` +
    `rewrite_instantiation_calls`) handles this spelling too.

    The field half is the same fact in the other non-call position a Mojo
    struct writes it: `var _rng: PhiloxRandom[10]` (step-22 row 39) with
    `self._rng = PhiloxRandom(seed=seed)` in `__init__`.  The bracket lives in
    the FIELD's annotation, the construction is bare — and keyworded, which
    the argument-inference reader refuses outright (`infer_bare_call`'s
    struct arm returns None for a call with kwargs) — so neither existing
    reader sees the instantiation the field states.  The declared field type
    is the argument-inference source here, read from the declaration only,
    exactly as a `VarDecl` annotation is.

    `templates`, when given, is the set of names this is allowed to speak for
    (a module's own STRUCT templates); `None` asks about every annotation and
    lets the caller's `demap` decide, which is what the rewrite pass wants.

    `skip` is the module's own GENERIC TEMPLATE names, and it is load-bearing
    rather than tidy: a demand reader runs before `without_template_bodies`
    drops the template declarations, and an annotated construction inside one
    (`struct Outer[T]: … var x: Inner[T] = Inner()`) would otherwise demand
    `Inner` at the outer template's PARAMETER, publishing `Inner_T` with `T`
    undeclared.  A template's own body is in no image, so it states no demand.
    The same rule skips a field assignment inside a skipped struct: its field
    annotation may name the skipped template's own parameter.

    The argument spellings are checked twice and both are the safe direction:
    each must be a bare or dotted identifier or an integer literal (a nested
    application is left out rather than mangled by a second rule — see
    `_ANNOTATION_TYPE_ARG_RE`), and it must not be a name the reading SCOPE
    binds as a value — the same "a name nothing binds is a type" rule
    `type_arg_text` states, because an annotation that names a local is not a
    type no matter where the parser put it.
    """
    from formal import model as M                  # lazy — cycle
    from formal.build import _names_bound_in       # lazy — cycle

    def demand_for(ann, value, values):
        """`(base, (type arg, …), call)` for the declared type `ann` applied
        to the bare construction `value`, or None when the annotation does
        not name this construction's instantiation.  The one validation both
        arms below share, so a `VarDecl` annotation and a field annotation
        cannot drift into two spellings of the same demand."""
        if not isinstance(ann, str) or not isinstance(value, F.CallExpr):
            return None
        if not isinstance(value.func, F.IdentExpr):
            return None
        base = M.annotation_base_name(ann)
        if base is None or value.func.name != base:
            return None
        if templates is not None and base not in templates:
            return None
        texts = M._split_type_args(ann)
        if not texts:
            return None
        if any(t in values or not _ANNOTATION_TYPE_ARG_RE.match(t)
               for t in texts):
            return None
        return (base, tuple(texts), value)

    skip = set(skip or ())
    out = []
    module_values = set(M.collect_module_symbols(stmts) or {})
    for st in stmts:
        if getattr(st, "name", None) in skip:
            continue
        values = _names_bound_in(st) if isinstance(st, F.FunctionDef) \
            else module_values
        for node in M.iter_nodes(st):
            if not isinstance(node, F.VarDecl):
                continue
            got = demand_for(node.type_ann, node.value, values)
            if got is not None:
                out.append(got)
        # The field half: `self.f = Base(…)` under `var f: Base[…]` declared
        # on THIS struct.  Only `self` assignments count — the field whose
        # declared type is read is the enclosing struct's own, and an
        # assignment through any other receiver names a type this reader
        # cannot see declared here.
        if not isinstance(st, F.StructDef):
            continue
        field_anns = {}
        for fld in (getattr(st, "fields", None) or []):
            fname = getattr(fld, "name", None)
            fann = getattr(fld, "type_ann", None)
            if fname and isinstance(fann, str) and fann.strip():
                field_anns.setdefault(fname, fann)
        if not field_anns:
            continue
        for method in (getattr(st, "methods", None) or []):
            try:
                mvalues = _names_bound_in(method)
            except Exception:
                mvalues = module_values
            for node in M.iter_nodes(method):
                if not isinstance(node, F.AssignStmt):
                    continue
                target = getattr(node, "target", None)
                if not isinstance(target, F.MemberExpr) \
                        or not isinstance(getattr(target, "obj", None),
                                          F.IdentExpr) \
                        or getattr(target.obj, "name", None) != "self":
                    continue
                ann = field_anns.get(getattr(target, "member", None))
                if ann is None:
                    continue
                got = demand_for(ann, getattr(node, "value", None), mvalues)
                if got is not None:
                    out.append(got)
    return out


def own_annotation_demands(src: str, stmts) -> dict:
    """`{template: [(type arg, …), …]}` — the annotated constructions of `src`'s
    OWN struct templates.

    The own-template half of `annotated_construction_demands`, and a function
    rather than a clause in each of its two callers because both the executable
    path (`formal/imports.py::_own_instantiations`) and the library path
    (`build_module_dylib`, whose own demand set feeds BOTH the artifact's
    identity and the call-site rewrite) need the same table from the same rule.
    A name the export rule filed as a template that neither extractor can pull
    out is skipped rather than fatal — `template_names`' own documented
    imprecision — because this is a demand and not the place to report it.
    """
    structs = set(template_struct_names(src))
    out: dict = {}
    for base, args, _call in annotated_construction_demands(
            stmts, structs, skip=demandable_template_names(src)):
        entries = out.setdefault(base, [])
        if args not in entries:
            entries.append(args)
    return out


def demands_from_calls(found: dict, templates, own=()) -> dict:
    """`found` restricted to `templates`, minus the consumer's own `own`.

    `found` comes from `all_instantiation_calls` over the same source, so the two
    halves of one consumer cannot disagree about what it wrote.
    """
    from formal import simd_vectors as SV         # lazy — cycle
    wanted = {n for n in (templates or ()) if n} - {n for n in (own or ()) if n}
    # An integer `SIMD[DType.x, n]` is a vector VALUE this path lowers to its
    # lanes, not an instantiation of std's `struct SIMD`.
    out = {n: [a for a in found.get(n, ())
               if not (n == "SIMD" and SV.is_vector_arguments(a))]
           for n in sorted(wanted) if found.get(n)}
    return {n: a for n, a in out.items() if a}


def demands(consumer_src: str, templates, own=()) -> dict:
    """`{template: [(type arg, …), …]}` — the instantiations `consumer_src`
    asks for of the named `templates`.

    Read off the CALL SITES, because that is the only place the arguments are
    written.  `demands` walks `consumer_src`'s own statements for a call whose
    callee is a subscript on a bare name (`Pair[Int]()`, `f[Int](x)`) and keeps
    the ones whose base is a declared template.  The shape is recognised by
    `comptime.specialization_name`, which is what
    `formal/model.py::subscript_callee_names` and both backends'
    `_specialization_of` already ask, so there is one recogniser and not three.

    `own` is the consumer's OWN templates and they are skipped.  A call to a
    generic this unit compiles is answered by the local-specialization machinery
    both backends already have (`_specialization_of` →
    `comptime.specialization_name`), so demanding an instantiation of it here
    would publish a second copy of a body the build already emits, under a name
    no importer asked for.

    An argument that is not a concrete type spelling is DROPPED, not refused,
    and the distinction is worth stating: the consumer is not wrong, this module
    simply does not cover that construct (`bugs/FORMAL_generic_monomorph_scope.md`
    names what it is), and a build that refused here would refuse correct Mojo.
    The gap is reported by the export gate or by the bracketed-callee check, both
    of which ask a better question than this one.
    """
    return demands_from_calls(all_instantiation_calls(consumer_src),
                              templates, own)


def value_demands_for(consumer_src: str, module_src: str, templates,
                      own=()) -> dict:
    """`{template: [(arg, …), …]}` — the brackets `demands` DROPPED that a
    declaration in `module_src` admits as a comptime-VALUE instantiation.

    `all_bracketed_calls`'s permissive set minus what `demands` already found,
    filtered by asking the declaration itself: `instantiate(module_src, name,
    args)` is called and a `MonomorphError` means the arguments are not an
    instantiation of the template `module_src` declares, so nothing is added.
    That admission test is where the two pinned non-demands stay non-demands:

      * `Pair[2]` — `Pair[T]`'s `T` is a TYPE parameter, and a bare value in a
        type's position is refused by `instantiate`'s kind check;
      * `tile[2, 3]` — `tile` is a FUNCTION template, whose value specialization
        the local machinery already answers, so `instantiate` refuses to
        publish a second boundary symbol for it.

    and where `Tagged[Int, 0]` (a STRUCT with `origin: Int`) is admitted.
    A MIXED bracket on a function template (`tile3[[4, 2], 1]`, round 8)
    is admitted beside it: it carries a list display, the shape a
    display-only bracket already publishes for (tile overload 1), and
    its bare literal still binds only a value parameter, by the same
    declaration-kind check inside `instantiate`.  The
    check lives here rather than in the walk because only the DECLARATION knows
    a parameter's kind, and this function is the one place a consumer's
    permissive set meets the module that owns the template.

    `module_src` is the DECLARING module's source, so a caller that already has
    it (the own-template path) passes it and one that does not reads it once
    (`formal/imports.py::instantiation_demands`, only when a candidate exists).
    """
    wanted = {n for n in (templates or ()) if n} - {n for n in (own or ()) if n}
    if not wanted:
        return {}
    strict = all_instantiation_calls(consumer_src)
    loose = all_bracketed_calls(consumer_src)
    out: dict = {}
    for name in sorted(wanted):
        already = set(strict.get(name, ()))
        for args in loose.get(name, ()):
            if args in already:
                continue
            try:
                instantiate(module_src, name, args)
            except MonomorphError:
                continue
            out.setdefault(name, []).append(args)
    return out


def own_demands(module_src: str) -> dict:
    """`{template: [(type arg, …), …]}` — what `module_src` asks of the
    templates `module_src` ITSELF declares.

    `own=()` is the whole of it, and it is `demands`' own parameter rather than
    a separate rule: `demands` skips the consumer's own templates because a
    call to a generic this unit compiles is answered by the local-specialisation
    machinery (`_specialization_of` → `comptime.specialization_name`), and that
    is true of a FUNCTION template (`def twice[T]` beside `twice[Int](n)`) and
    FALSE of a STRUCT template, whose instantiation is emitted under a mangled
    name nothing had emitted. So the own set is empty for the caller that wants
    it skipped and this function for the two that want it asked
    (`formal/imports.py::_own_instantiations` for an executable,
    `build_module_dylib` for a library), and there is one definition of the set
    rather than a rule in each.

    The COMPTIME-VALUE half is `value_demands_for`'s, and it is merged here
    rather than left to the caller because this is the module's OWN source: the
    declaration `Tagged[T, origin: Int]` and the call `Tagged[Int, 0]()` are in
    one text, so the admission test needs no source read and no attribution.

    Measured, one file, both architectures, a struct template applied beside its
    own declaration:

        struct Pair[T]:
            var first: T
        def make() -> Int:
            var a = Pair[Int]()
            a.first = 7
            return a.first
        #   executable: builds and answers 7
        #   LIBRARY:   refused — "`Pair` calls a name this unit does not
        #              compile … so a call arriving here asked for none"

    The library half is `build_module_dylib`'s, and it needs this set in two
    places — the artifact's identity (`demands_key`, so two libraries for the
    same source and different own instantiations cannot share a path) and the
    rewrite of this module's own call sites — which is why it is a function and
    not a line in one of them.
    """
    names = demandable_template_names(module_src)
    want = demands(module_src, names, own=())
    for name, args in value_demands_for(module_src, module_src, names).items():
        want.setdefault(name, [])
        for a in args:
            if a not in want[name]:
                want[name].append(a)
    # The variadic calls this module makes to ITS OWN variadic functions.  The
    # arities and the consumer walk are `_declaration_facts` and
    # `_consumer_statements`, so the parse this used to do per call is now the
    # same one every other reader of this source shares.
    variadics = {name: fixed for name, fixed in variadic_arities(module_src).items()
                 if name in names}
    for name, args in variadic_demands(module_src, variadics).items():
        want.setdefault(name, [])
        for a in args:
            if a not in want[name]:
                want[name].append(a)
    # The JOINT bracket×variadic calls to its own variadic templates
    # (step-22-c round 9): a bracketed call states both axes, and the
    # plain bracket demand it also produced is subsumed by the joint
    # one — the plain clone is still-variadic and uncompilable.
    for name, args in joint_variadic_demands(
            module_src, module_src, names).items():
        want.setdefault(name, [])
        for a in args:
            if a not in want[name]:
                want[name].append(a)
    # The dynamic-display slice (step-22-c round 10, locus W2-d's build
    # half): an all-literal bracket on a function template whose BODY
    # brackets a call with a display element naming the template's own
    # comptime parameter (`wrap[w]` calling ``tile3[[w, 2], 1]``).  The
    # local machinery answers `wrap[9]` by emitting the generic body
    # with `w` in a register, where the display element is a runtime
    # word and no closed `[9, 2]` spelling exists — measured: the
    # consumer refused at the explicit-parameter list.  Admitted under
    # bare-inferred provenance the same call publishes the closed
    # clone (`tile3[[9, 2], 1]`), whose inner demand the
    # instantiated-body walks already read.  Templates without that
    # body shape (`widen[x]`) keep the plain rule: no demand, the
    # local machinery's body is the compiled form.
    for name, args in _dynamic_display_own_demands(module_src).items():
        want.setdefault(name, [])
        for a in args:
            if a not in want[name]:
                want[name].append(a)
    drop_plain_bracket_demands(want)
    return want


def _dynamic_display_fn_templates(module_src: str) -> set:
    """The FUNCTION-template names in `module_src` whose body brackets a
    call with a list-display element naming one of the template's own
    comptime parameters — the shape the local-specialization machinery
    cannot answer closed (step-22-c round 10).

    Read off the AST of each template definition: a `CallExpr` whose
    callee is a subscript whose index subtree holds a `ListExpr` with
    an `IdentExpr` element (at any depth inside that display) naming
    one of the enclosing template's `type_param_names`.  A bare
    bracket argument naming a parameter (`wg[sec]`, `Pair[T]()`)
    carries no display and does not trigger — its concrete demand
    arrives from the instantiated body by the walks that already
    exist.  Overloads are judged per definition and unioned by name,
    which is the granularity every demand table here uses.
    """
    import elaborate                                # lazy — module docstring
    from formal import model as M                   # lazy — cycle
    names = set()
    for name in demandable_template_names(module_src):
        try:
            if template_kind(module_src, name) == KIND_FN:
                names.add(name)
        except MonomorphError:
            continue
    if not names:
        return set()
    out: set = set()
    for st in _consumer_statements(module_src):
        if not isinstance(st, F.FunctionDef) or st.name not in names:
            continue
        try:
            params = set(elaborate.type_param_names(
                _template_source(module_src, st.name, KIND_FN)))
        except Exception:
            continue
        if not params:
            continue
        for node in M.iter_nodes(st):
            if not isinstance(node, F.CallExpr):
                continue
            fn = node.func
            if not isinstance(fn, F.SubscriptExpr):
                continue
            for sub in M.iter_nodes(fn.index):
                if isinstance(sub, F.ListExpr) and any(
                        isinstance(e, F.IdentExpr) and e.name in params
                        for e in M.iter_nodes(sub)):
                    out.add(st.name)
                    break
    return out


def _dynamic_display_own_demands(module_src: str) -> dict:
    """`{template: [(arg, …), …]}` — the all-literal bracket calls to
    `_dynamic_display_fn_templates(module_src)` that `instantiate`
    admits under bare-inferred provenance.

    The admission test is `instantiate` itself, called with the
    provenance flag: a literal in a TYPE parameter's position still
    refuses there and states no demand, exactly as under the bare
    reader, so a call the local machinery would have answered badly
    is not traded for a clone the declaration rejects.  Bracketed
    provenance is untouched — `value_demands_for` still asks with the
    default and all-literal function brackets stay non-demands across
    a module boundary (`widen[3]`, `tile[2, 3]` pins hold).
    """
    names = _dynamic_display_fn_templates(module_src)
    if not names:
        return {}
    loose = all_bracketed_calls(module_src)
    out: dict = {}
    for name in sorted(names):
        for args in loose.get(name, ()):
            try:
                instantiate(module_src, name, tuple(args),
                            bare_inferred=True)
            except MonomorphError:
                continue
            entries = out.setdefault(name, [])
            if tuple(args) not in entries:
                entries.append(tuple(args))
    return out


def own_bare_inferred_demands(module_src: str) -> dict:
    """`{template: [(arg, …), …]}` — the bare-INFERRED subset of
    `own_demands(module_src)`: what this module asks of its OWN templates by
    a bare call whose arguments were inferred from declared types.

    Handed to `instantiate_all` beside `own_demands` (step-22-c round 5) as
    the provenance under which a bare literal for a function template's
    value parameter is admitted.  A subset by construction —
    `bare_inferred_calls` is read off the same walk `demands` merges into
    `own_demands`, and only ever names this module's own templates.

    The dynamic-display bracket demands (round 10) ride the same subset:
    they are in `own_demands` and are admitted by `instantiate` ONLY
    under this provenance, so a caller handing the subset to
    `instantiate_all` must carry them or the demand it publishes from
    would be refused as a bracketed value specialization.
    """
    out = {n: [tuple(a) for a in aa]
           for n, aa in bare_inferred_calls(module_src).items()}
    for n, aa in _dynamic_display_own_demands(module_src).items():
        entries = out.setdefault(n, [])
        for a in aa:
            if tuple(a) not in entries:
                entries.append(tuple(a))
    return out


def demap_from(made) -> dict:
    """`{(base, (type arg, …)): mangled}` from `instantiate_all`'s FIRST list.

    The one reader of that tuple shape into a rewrite table, because the shape
    carries `base` and `args` — the spelling the CALL SITE used — and recovering
    either from the mangled name would be a second mangling rule to keep in step
    with `monomorphize.mangle`.  Both callers need the same table and both get
    it from the `made` they already have, so neither re-derives a name.
    """
    return {(base, tuple(args)): mangled for base, mangled, args, _p in made}


def demands_key(wanted: dict) -> str:
    """A short, stable digest of a demand set — part of an artifact's identity.

    A module dylib built for `Pair[Int]` is not the same artifact as one built
    for `Pair[String]`: different boundary symbols, different code.  The build's
    output name is content-addressed on the module's own source digest
    (`formal/imports.py::build_module_dylib`), so without this in the name too,
    two programs demanding different instantiations would write over each
    other's library and a program could be linked against a dylib that does not
    export what it binds.  Same reasoning as the source digest that is already
    there, applied to the other half of what makes the artifact what it is.
    """
    import cas                                     # lazy — module docstring
    canon = ";".join(f"{name}[{','.join(args)}]"
                     for name in sorted(wanted or {})
                     for args in sorted(wanted[name]))
    # The EMPTY set digests to the empty string, and that is deliberate rather
    # than a special case: the digest is part of a dylib's output NAME, so a
    # real hash there would rename every module dylib in the tree — moving every
    # cached library, invalidating every CAS entry that recorded one, and
    # changing the path a dependency's load command names for a build that
    # asked for no instantiations at all.  "" is the right answer for the empty
    # demand set: the two libraries would be identical, so they should share a
    # name.
    return cas.hash_parts(canon.encode())[:12] if canon else ""


# ── generated sources ───────────────────────────────────────────────────


def publish_source(mangled: str, concrete: str) -> str:
    """Write one instantiated definition into the CAS; return its path.

    Content-addressed and atomic (`cas.publish`'s own contract: a private temp
    file then `os.replace`), so a concurrent build of the same instantiation is
    harmless and a reader never sees a half-written file.  The path has to be a
    real file on disk because the dylib build is path-driven end to end — it
    reads the source, derives the module prefix from the path, and reports
    diagnostics by line number — and a generated definition that went through a
    different channel would have to re-implement all three.
    """
    import cas                                     # lazy — module docstring
    return cas.publish("formal-mono/" + cas.hash_parts(concrete.encode()),
                       ".mojo", concrete.encode())


def is_published_instantiation(path: str) -> bool:
    """Whether `path` is a file `publish_source` wrote: one instantiation, in a
    library because a demand named it.  Its name is then a boundary symbol even
    when the template's is private -- `std.builtin.range` calls
    `std.utils._select`'s `_select_register_value`, and the underscore is a
    convention about who should write that call, not a rule that nobody can."""
    import cas                                     # lazy — module docstring
    return os.path.dirname(os.path.abspath(path)) == os.path.dirname(
        os.path.abspath(cas.path_for("formal-mono/" + "0" * 40, ".mojo")))


#: `{mangled name: (module source, template name)}` for every instantiation
#: this process made, so a call-site rewrite can read the declaration behind
#: the names it chooses between.
_INSTANTIATED_FROM: dict = {}

#: `{mangled name: how many lines its text has}`, for `template_line`.
_INSTANTIATED_LINES: dict = {}


def template_line(name: str, line: int, module_src: str):
    """`(template, line)`: where `module_src` writes `line` of the function
    `name`, which was instantiated from it; None for any other function.

    An instantiation is a text of its own, and its lines are no lines of a file
    the reader has. The bracket goes from the header and the body stays, so the
    two texts agree from the end."""
    import elaborate                                # lazy — see module docstring
    made_from, template = _INSTANTIATED_FROM.get(name) or (None, None)
    if made_from != module_src or not line:
        return None
    headers = elaborate._fn_header_lines(module_src).get(template) or ()
    if len(headers) != 1:
        return None
    text = elaborate.extract_fn_source(module_src, template)
    dropped = len(text.splitlines()) - _INSTANTIATED_LINES[name]
    return template, headers[0] + dropped + line


def instantiate_all(module_src: str, wanted: dict,
                    record: bool = False, bare_inferred=()) -> tuple:
    """`([(template, mangled, args, path), …], [(name, args, reason), …])`.

    The whole of what both callers need, in one place, because the two halves of
    this file are not independent: the importing side has to produce the SAME
    instantiated declarations the exporting side compiles, or the call binds a
    symbol the library never emitted.  Sharing the loop that produces them is
    what makes that structural rather than a convention.

    The TEMPLATE NAME is in the tuple as well as the mangled one because the
    importing side's rewrite key is `(base, args)` — the spelling the source
    used — and recovering the base from the mangled name would be a second
    mangling rule to keep in step with the first.

    A demand that cannot be satisfied comes back in the SECOND list, with its
    reason, rather than raising.  Both callers have a better question to ask
    about it than this module does — `no_public_api_reason` names the shape of
    the module that asked for it, and the bracketed-callee check names the call —
    and a build that raised here would report a demand's failure in place of
    either of those, which is the "message that is false about the file" defect
    `FORMAL_known_limits.md` exists to prevent.

    `record` publishes the failures in `_FAILED_DEMANDS`, and only the UNIT's own
    half passes it (`formal/imports.py::_own_instantiations`).

    `bare_inferred` is the subset of `wanted` demanded by a BARE call —
    `{template: [(arg, …), …]}` (an iterable of `(template, args)` pairs is
    also accepted) — and a demand in it is handed to `instantiate` with
    bare-inferred provenance, the only provenance under which a bare literal
    for a FUNCTION template's value parameter is admitted (step-22-c round
    5).  `wanted`'s own shape is unchanged, so `demands_key`, the library-free
    edge rule and every merge over it read the same table they always did;
    provenance travels beside it because the artifact a bare-inferred and a
    bracketed demand publish for the same `(name, args)` is the same body
    under the same mangled name, while ADMITTING it is not.
    """
    if isinstance(bare_inferred, dict):
        bare_pairs = {(n, tuple(a)) for n, aa in bare_inferred.items()
                      for a in aa}
    else:
        bare_pairs = {(n, tuple(a)) for n, a in (bare_inferred or ())}
    made, failed = [], []
    for name in sorted(wanted or {}):
        for args in sorted(wanted[name]):
            try:
                mangled, concrete = instantiate(
                    module_src, name, args,
                    bare_inferred=((name, tuple(args)) in bare_pairs))
            except MonomorphError as e:
                failed.append((name, tuple(args), str(e)))
                continue
            _INSTANTIATED_FROM[mangled] = (module_src, name)
            _INSTANTIATED_LINES[mangled] = len(concrete.splitlines())
            made.append((name, mangled, tuple(args),
                         publish_source(mangled, concrete)))
    if record:
        _record_failed_demands(failed)
    return made, failed


def instantiations_by_base(demap: dict) -> dict:
    """`{base name: {mangled name, …}}` — the instantiations `demap` holds for
    each template, which is what "how many instantiations does this unit apply
    of THAT template" is.

    One reader for both arms of the class-attribute rule
    (`rewrite_instantiation_uses`): a read named `Template.<attr>` carries no
    bracket and so names no instantiation of its own, which makes the COUNT the
    whole of the answer — one instantiation and the read has exactly one
    instantiation it could mean, two or more and it names none of them in
    particular. Keyed by the demap rather than recomputed from the source,
    because the demap is the table the declarations came out of and a count taken
    anywhere else is a second answer to "what was instantiated" that can disagree
    with the ones on the link line."""
    out: dict = {}
    for (base, _args), mangled in demap.items():
        out.setdefault(base, set()).add(mangled)
    return out


def _joint_dematch(demap: dict, base: str, bracket_args, node):
    """The mangled name of the JOINT demand at one bracketed call site,
    or None (step-22-c round 9, locus W2-c).

    A joint demap key is `(base, bracket_args + (arity tag,))`; the
    call site spells only the bracket, so the tag is recovered from
    the call itself: total supplied arguments (positional + keyword)
    must equal fixed + extras + trailing from the tag — exact for the
    three-count tag, so two arities of one bracket in one program
    each bind their own clone.  A two-count tag (no trailing stated)
    matches on positional count alone.  Zero or several matches bind
    nothing: the call keeps its brackets and the bracketed scan
    refuses it with the sentence true of it.
    """
    total = len(getattr(node, "args", None) or []) + sum(
        1 for kw in (getattr(node, "kwargs", None) or [])
        if isinstance(kw, (list, tuple)) and len(kw) >= 2)
    hits = []
    for (b, a), mangled in (demap or {}).items():
        if b != base or len(a) != len(bracket_args) + 1 \
                or tuple(a[:-1]) != tuple(bracket_args):
            continue
        parts = _variadic_tag_parts(str(a[-1]))
        if parts is None:
            continue
        extras, fixed, trailing = parts
        if fixed is None:
            continue
        if trailing is not None:
            if total == fixed + extras + trailing:
                hits.append(mangled)
        elif len(getattr(node, "args", None) or []) >= fixed + extras:
            hits.append(mangled)
    return hits[0] if len(hits) == 1 else None


def _bare_call_choice(stmts, enclosing, call, candidates):
    """The mangled name of the FUNCTION instantiation the bare `call` means, or
    None when it means none of `candidates` (`[(args, mangled), …]`).

    The call's own arguments decide, by the inference that made the demand.
    Where they say nothing readable, one instantiation is still the answer
    unless an argument contradicts it; two are not, and the call is left to be
    refused.  Taking the first of several handed `pick(c, x, y)` over two
    `Int`s to the `Float64` body."""
    import elaborate
    module_src, name = _INSTANTIATED_FROM[candidates[0][1]]
    tmpl = _template_source(module_src, name, KIND_FN)
    inferred = infer_bare_call(stmts, enclosing, call, tmpl, KIND_FN)
    if inferred:
        return dict(candidates).get(tuple(inferred))
    if len(candidates) != 1:
        return None
    args, mangled = candidates[0]
    params = elaborate.type_param_names(tmpl)
    if len(params) != len(args):
        return mangled
    want = dict(zip(params, args))
    declared = _declared_types_in_scope(stmts, enclosing)
    fn = next((s for s in _consumer_statements(textwrap.dedent(tmpl))
               if isinstance(s, F.FunctionDef)), None)
    fparams = getattr(fn, "params", None) or []
    for arg, entry in zip(_effective_fn_args(call, fparams), fparams):
        ann = entry[1] if isinstance(entry, (list, tuple)) \
            and len(entry) > 1 else None
        if arg is None or ann not in want:
            continue
        if _is_literal(arg):
            if not _literal_argument_fits(arg, want[ann]):
                return None
            continue
        got = _declared_type_of_expr(arg, declared)
        if isinstance(got, str) and got.strip() \
                and got.strip() != want[ann]:
            return None
    return mangled


def rewrite_instantiation_uses(stmts, demap: dict) -> int:
    """Rewrite every USE of a generic template to the mangled instantiation, in
    place: `Base[Args](…)` and `Base.<attr>` alike."""
    from formal import model as M                  # lazy — cycle
    from formal import simd_vectors as SV          # lazy — cycle
    from formal.build import _names_bound_in       # lazy — cycle
    uniq = _unique_instantiation(demap)
    by_base = instantiations_by_base(demap)
    # The demand was recorded under the DEFINING name (see
    # `local_defining_names`), so a call site's own spelling has to be mapped
    # through the same table before it can name that demand's table entry.
    defining = local_defining_names(stmts)
    n = 0
    # The ANNOTATION half.  The demand table is keyed by the DEFINING name
    # (see `local_defining_names` above), while an annotation may spell the
    # template through this file's own import alias (`var _rng:
    # PhiloxRandom[10]`, step-22 row 39, where `PhiloxRandom` is this file's
    # alias for the defining module's `Random`) — so the lookup goes through
    # the same table the bracketed-callee arm below uses, or an aliased
    # annotated construction is never rewritten and keeps its refusal.
    for base, args, call in annotated_construction_demands(stmts):
        mangled = demap.get((defining.get(base, base), args))
        if mangled is None:
            continue
        call.func = F.IdentExpr(name=mangled,
                                line=getattr(call.func, "line", 0),
                                col=getattr(call.func, "col", 0))
        n += 1
    # The module's own names, collected at the first statement that needs them
    # and not once per statement: the rewrites below replace a callee and a
    # member's receiver, and neither one binds or unbinds a module-level name,
    # which is all that is read here (which names, and which are imports).
    module_values = None
    module_shadowed: set = set()
    for st in stmts:
        if isinstance(st, F.FunctionDef):
            values = _names_bound_in(st)
            shadowed = values
        else:
            if module_values is None:
                syms = M.collect_module_symbols(stmts) or {}
                module_values = set(syms)
                module_shadowed = _shadowed_here(syms)
            values = module_values
            shadowed = module_shadowed
        # Displays are read in the scope the demand reader read them in, or
        # the key computed here is not the one the demand was filed under.
        scope_of, enclosing_of = {}, {}
        for enclosing, nodes, _fn in _scoped_node_walks([st]):
            scope = _DisplayScope(stmts, enclosing, "")
            for n_ in nodes:
                if isinstance(n_, F.CallExpr):
                    scope_of[id(n_)] = scope
                    enclosing_of[id(n_)] = enclosing
        for node in M.iter_nodes(st):
            if isinstance(node, F.MemberExpr) \
                    and isinstance(node.obj, F.IdentExpr):
                if node.obj.name in shadowed:
                    continue
                base_name = defining.get(node.obj.name, node.obj.name)
                mangled = uniq.get(base_name)
                if mangled is None:
                    # TWO OR MORE instantiations: the read names none of them in
                    # particular, and both ways of proceeding are wrong (the
                    # template's own unsubstituted alias is a number no
                    # instantiation stands behind; the first one built is an
                    # order the source does not state) — so refuse, by name.
                    # ZERO instantiations is left alone: the class-attribute
                    # refusal already in `formal/build.py` is true of it.
                    made = by_base.get(base_name) or ()
                    if len(made) > 1 and node.member:
                        raise M.CodegenError(M.template_attribute_read_ambiguous(
                            base_name, node.member, sorted(made)))
                    continue
                node.obj = F.IdentExpr(name=mangled, line=node.obj.line,
                                       col=node.obj.col)
                n += 1
                continue
            if not isinstance(node, F.CallExpr):
                continue
            if SV.is_vector_ctor(node):
                continue
            base = _callee_base(node)
            if base is not None:
                base = defining.get(base, base)
                args = tuple(_bracket_all_args(
                    node.func, values, scope_of.get(id(node), ())))
                mangled = demap.get((base, args))
                if mangled is None:
                    # The JOINT form (step-22-c round 9): the demap key
                    # carries the arity tag the bracket does not spell;
                    # recover it from this call's supplied arguments.
                    mangled = _joint_dematch(demap, base, args, node)
                if mangled is None:
                    continue
                node.func = F.IdentExpr(name=mangled,
                                        line=getattr(node.func.obj, "line", 0),
                                        col=getattr(node.func.obj, "col", 0))
                n += 1
                continue
            # Try bare call
            func = getattr(node, "func", None)
            if isinstance(func, F.IdentExpr):
                if func.name in shadowed:
                    continue
                bname = defining.get(func.name, func.name)
                candidates = [(k[1], v) for k, v in demap.items() if k[0] == bname]
                if candidates and all(
                        v in _INSTANTIATED_FROM
                        and _variadic_tag_parts(str(a[0]) if a else "") is None
                        and template_kind(*_INSTANTIATED_FROM[v]) == KIND_FN
                        for a, v in candidates):
                    mangled = _bare_call_choice(
                        stmts, enclosing_of.get(id(node)), node, candidates)
                    if mangled is not None:
                        node.func = F.IdentExpr(name=mangled,
                                                line=getattr(func, "line", 0),
                                                col=getattr(func, "col", 0))
                        n += 1
                    continue
                # If there's exactly one instantiation for this base in demap, use it
                if len(candidates) == 1:
                    _args_cand, mangled = candidates[0]
                    node.func = F.IdentExpr(name=mangled,
                                            line=getattr(func, "line", 0),
                                            col=getattr(func, "col", 0))
                    n += 1
                    continue
                # Or if there's any entry, try to match
                if candidates:
                    nargs = len(getattr(node, "args", None) or [])
                    # Try to find variadic match
                    for _args_cand, mangled in candidates:
                        try:
                            if _args_cand and len(_args_cand) == 1:
                                _parts = _variadic_tag_parts(
                                    str(_args_cand[0]))
                                if _parts is not None:
                                    extras_c, fixed_c, trailing_c = _parts
                                    if fixed_c is None:
                                        _match = True
                                    elif trailing_c is not None:
                                        _total = nargs + sum(
                                            1 for kw in (getattr(
                                                node, "kwargs", None) or [])
                                                if isinstance(kw, (list, tuple))
                                                and len(kw) >= 2)
                                        _match = (
                                            _total
                                            == fixed_c + extras_c + trailing_c)
                                    else:
                                        _match = fixed_c + extras_c == nargs
                                    if _match:
                                        node.func = F.IdentExpr(name=mangled,
                                                                line=getattr(func, "line", 0),
                                                                col=getattr(func, "col", 0))
                                        n += 1
                                        break
                        except Exception:
                            continue
                    else:
                        # Try to pick the first one if unambiguous
                        _args_cand, mangled = candidates[0]
                        node.func = F.IdentExpr(name=mangled,
                                                line=getattr(func, "line", 0),
                                                col=getattr(func, "col", 0))
                        n += 1
                        continue
                    continue
    return n


def _unique_instantiation(demap: dict) -> dict:
    """`{base: mangled}` for the bases `demap` holds EXACTLY ONE
    instantiation of — the bases a bare `Base.<member>` read can be answered
    from.

    The filter is the whole of the rule and it is a filter rather than a choice:
    `demap` is keyed `(base, args)` and holds every argument spelling the
    consumer wrote, so a base with two entries is a question with two answers and
    a base with none is a question this build never instantiated.  Both are left
    out, and the read that needed them keeps the refusal it has today.
    """
    counts: dict = {}
    for base, _args in demap:
        counts[base] = counts.get(base, 0) + 1
    return {base: mangled for (base, _args), mangled in demap.items()
            if counts.get(base) == 1}


def _shadowed_here(syms: dict) -> set:
    """The module-level names bound to a VALUE here, `imported` ones excluded.

    `collect_module_symbols` is about what a module PROVIDES, and one of its
    four sites is an import — `from sizelib import TypeDict` reports `TypeDict`.
    A local-shadow check has to see through that, because `TypeDict.length` read
    straight after that import is the spelling the rewrite exists for, and using
    the whole set would leave it unrewritten at module level while rewriting it
    inside a function: one construct with two answers depending on where it is
    written.  The three remaining sites (`assigned`, `rebound`, `declared`) are
    all bindings, which is what a shadow is.
    """
    return {n for n, sym in (syms or {}).items()
            if getattr(sym, "site", None) != "imported"}
def _consumer_statements(consumer_src: str) -> list:
    """`consumer_src`'s top-level statements, from ONE parse.

    The parse goes through `formal.build.parse_module`, the same front end both
    dylib and executable builds use, so the nodes here are the ones the rest of
    the pipeline sees — including the `with_filename` that puts line numbers on
    them.  A file this cannot parse raises out of the caller, which is right: a
    consumer whose own parse failed has a more fundamental problem than a demand
    for an instantiation, and swallowing that here would turn a parse error into
    an empty demand set and then into "that module exports nothing".

    **Once per source text**, because there are now two readers of it —
    `all_instantiation_calls` and `_bracketed_callee_bases` — and both are
    questions about the same bytes.  Each answers a different question about the
    SAME walk, and re-parsing a whole file for the second one is exactly the
    cost this module's docstring measures (`py_tokenize_named` was 51 % of a
    stdlib build before its parses were deduplicated).  The stored value is the
    parsed list, which callers only read; the top-level `list()` copy below
    keeps a caller from mutating the shared list's own structure, and the nodes
    are shared exactly as `without_template_bodies`'s docstring says they are.
    """
    from formal.build import parse_module          # lazy — cycle
    return list(_derived_from_source(
        "_consumer_statements", consumer_src,
        lambda: parse_module(consumer_src)))


class _ConsumerFacts:
    """What every demand reader asks about ONE consumer text, derived once.

    The demand readers are asked once per (consumer x module of a dependency's
    re-export closure), and what they read about the CONSUMER does not depend on
    the module: its call sites, the scope each is written in, the types that
    scope declares.  Each reader used to re-walk the whole consumer tree for
    itself on every ask, so one consumer over a 170-module closure reached
    through sixteen imports paid thousands of whole-tree walks to find the
    handful of calls that name a template of the module in hand
    (`std/math/math.mojo`, 2026-12-21: 71M `iter_nodes` resumptions in the
    first minute, none of them finding a new fact).

    So the call sites are INDEXED BY CALLEE NAME here, and a reader looks up the
    names its module declares.  Every entry carries its position in the walk the
    reader used to make, and `_in_walk_order` merges several names' entries by
    it, so demands are discovered in exactly the order the walk found them.

    Sound for `_consumer_statements`' reason: a function of the text alone, over
    a parse that callers only read.  Every table is built on first use, so an
    exception a derivation raises surfaces where the walk raised it and nothing
    is stored for it.  Nothing handed out may be mutated.
    """

    def __init__(self, src: str):
        self.src = src
        self.stmts = _consumer_statements(src)
        self._module_level = None
        self._module_symbols = None
        self._defining = None
        self._struct_names = None
        self._ctor_structs = None
        self._annotated = None
        self._scoped_bare = None
        self._scoped_bracketed = None
        self._flat_bare = None
        self._flat_bracketed = None
        self._unit_bare = None
        self._unit_member = None
        self._ctor_inits: dict = {}
        self._declared: dict = {}
        self._template_params: dict = {}
        self._display_scopes: dict = {}
        self._values: dict = {}

    def module_symbols(self) -> dict:
        """`collect_module_symbols` of the consumer."""
        if self._module_symbols is None:
            from formal import model as M              # lazy — cycle
            self._module_symbols = M.collect_module_symbols(self.stmts) or {}
        return self._module_symbols

    def module_level(self) -> set:
        """The module-level names bound to a VALUE.

        A module-level comptime alias with no literal (`ImmStaticOrigin`) is
        left out: it must remain passable as a value argument when the
        declaration expects a value parameter."""
        if self._module_level is None:
            self._module_level = {
                name for name, sym in self.module_symbols().items()
                if not (getattr(sym, "site", None) == "comptime"
                        and getattr(sym, "literal", None) is None)}
        return self._module_level

    def defining_names(self) -> dict:
        if self._defining is None:
            self._defining = local_defining_names(self.stmts)
        return self._defining

    def imported_bare_names(self, relative_to=None, project_root=None):
        """The DEFINING names this file imports, which are the only imported
        templates a bare call here can mean.

        A bare `print(x)` is a use of `std.io`'s `print` only if this file
        imports `print` (explicitly, or under an alias that `defining_names`
        resolves). A module reached through a dependency's re-export closure
        declares templates the file never imported, and naming one of them by
        a bare call made a builtin call demand an instantiation nothing
        provides (the build refused `print_2_Ts_24__x0028UInt64_x002C_x0029`;
        `test_formal_imports.py`'s bare-builtin-print test pins the fix).

        `from m import *` binds the names `m`'s re-export closure declares, so
        a star import contributes those names rather than dropping the
        restriction (returning `None` would leave every bare-call reader
        unrestricted, which is the bug this replaces).
        """
        names = set(self.defining_names().values())
        for st in self.stmts:
            if (not isinstance(st, F.FromImportStmt)
                    or not getattr(st, "wildcard", False)):
                continue
            visible = _star_visible_names(
                getattr(st, "module", "") or "", relative_to, project_root)
            if visible is None:
                # Unresolvable star import: keep the old unrestricted
                # behaviour rather than dropping real demands.
                return None
            names.update(visible)
        return frozenset(names)

    def struct_names(self) -> set:
        """The names of the consumer's TOP-LEVEL structs."""
        if self._struct_names is None:
            self._struct_names = {
                getattr(st, "name", None) for st in self.stmts
                if isinstance(st, F.StructDef)} - {None}
        return self._struct_names

    def annotated_constructions(self) -> list:
        """`annotated_construction_demands` of the consumer, unfiltered."""
        if self._annotated is None:
            self._annotated = annotated_construction_demands(self.stmts)
        return self._annotated

    def scope_values(self, enclosing, in_fn: bool) -> set:
        """The names the scope a call is written in binds as values."""
        if not in_fn:
            return self.module_level()
        got = self._values.get(id(enclosing))
        if got is None:
            from formal.build import _names_bound_in   # lazy — cycle
            got = self._values[id(enclosing)] = _names_bound_in(enclosing)
        return got

    def declared_types(self, enclosing) -> dict:
        got = self._declared.get(id(enclosing))
        if got is None:
            if self._ctor_structs is None:
                self._ctor_structs = _constructible_structs(self.stmts)
            got = self._declared[id(enclosing)] = _declared_types_in_scope(
                self.stmts, enclosing, ctor_structs=self._ctor_structs)
        return got

    def template_params(self, enclosing) -> set:
        got = self._template_params.get(id(enclosing))
        if got is None:
            got = self._template_params[id(enclosing)] = \
                _enclosing_template_params(self.stmts, enclosing, self.src)
        return got

    def display_scope(self, enclosing) -> "_DisplayScope":
        """What a literal display in this scope spells its names as."""
        got = self._display_scopes.get(id(enclosing))
        if got is None:
            got = self._display_scopes[id(enclosing)] = _DisplayScope(
                self.stmts, enclosing, self.src)
        return got

    def ctor_vars(self, unit, known_structs) -> dict:
        got = self._ctor_inits.get(id(unit))
        if got is None:
            got = self._ctor_inits[id(unit)] = _constructor_inits(unit)
        return _ctor_vars_of(got, known_structs)

    def _index_scopes(self) -> None:
        bare: dict = {}
        bracketed: dict = {}
        defining = self.defining_names()
        seq = 0
        for enclosing, nodes, in_fn in _scoped_node_walks(self.stmts):
            for node in nodes:
                if not isinstance(node, F.CallExpr):
                    continue
                seq += 1
                base = _callee_base(node)
                if base is not None:
                    bracketed.setdefault(defining.get(base, base), []).append(
                        (seq, enclosing, in_fn, node))
                elif isinstance(node.func, F.IdentExpr):
                    bare.setdefault(
                        defining.get(node.func.name, node.func.name),
                        []).append((seq, enclosing, in_fn, node))
        self._scoped_bare = bare
        self._scoped_bracketed = bracketed

    def scoped_bare_calls(self, names) -> list:
        """`[(seq, enclosing, in_fn, call)]` of the bare calls to `names`, each
        the DEFINING module's name for what the call spells."""
        if self._scoped_bare is None:
            self._index_scopes()
        return _in_walk_order(self._scoped_bare, names)

    def scoped_bracketed_calls(self, names) -> list:
        """The same for `f[…](…)`, named by the DEFINING module's name."""
        if self._scoped_bracketed is None:
            self._index_scopes()
        return _in_walk_order(self._scoped_bracketed, names)

    def _index_flat(self) -> None:
        from formal import model as M                  # lazy — cycle
        bare: dict = {}
        bracketed: dict = {}
        seq = 0
        for node in M.iter_nodes(self.stmts):
            if not isinstance(node, F.CallExpr):
                continue
            seq += 1
            func = getattr(node, "func", None)
            if isinstance(func, F.IdentExpr):
                bare.setdefault(func.name, []).append((seq, node))
            elif isinstance(func, F.SubscriptExpr) \
                    and isinstance(func.obj, F.IdentExpr):
                bracketed.setdefault(func.obj.name, []).append((seq, node))
        self._flat_bare = bare
        self._flat_bracketed = bracketed

    def bare_calls(self, names) -> list:
        """`[(seq, call)]` of every `name(…)`, whatever scope it is in."""
        if self._flat_bare is None:
            self._index_flat()
        return _in_walk_order(self._flat_bare, names)

    def subscript_calls(self, names) -> list:
        """`[(seq, call)]` of every `name[…](…)`, by the name AS WRITTEN."""
        if self._flat_bracketed is None:
            self._index_flat()
        return _in_walk_order(self._flat_bracketed, names)

    def _index_units(self) -> None:
        from formal import model as M                  # lazy — cycle
        bare: dict = {}
        member: dict = {}
        seq = 0
        for unit, enclosing in _existential_units(self.stmts):
            for node in M.iter_nodes(unit):
                if not isinstance(node, F.CallExpr):
                    continue
                seq += 1
                func = getattr(node, "func", None)
                if isinstance(func, F.IdentExpr):
                    bare.setdefault(func.name, []).append(
                        (seq, unit, enclosing, node))
                elif isinstance(func, F.MemberExpr) and func.member:
                    member.setdefault(func.member, []).append(
                        (seq, unit, enclosing, node))
        self._unit_bare = bare
        self._unit_member = member

    def unit_bare_calls(self, names) -> list:
        """`[(seq, unit, enclosing, call)]` over `_existential_units`."""
        if self._unit_bare is None:
            self._index_units()
        return _in_walk_order(self._unit_bare, names)

    def unit_member_calls(self, names) -> list:
        """The same for `recv.name(…)`, by the member name."""
        if self._unit_member is None:
            self._index_units()
        return _in_walk_order(self._unit_member, names)


def _in_walk_order(index: dict, names) -> list:
    """The entries of `index` under any of `names`, in walk order.

    An entry's first element is its position in the walk and is unique, so the
    sort never compares anything after it."""
    hits = [index[n] for n in set(names) if n in index]
    if not hits:
        return []
    if len(hits) == 1:
        return hits[0]
    out: list = []
    for h in hits:
        out.extend(h)
    out.sort(key=_walk_position)
    return out


def _walk_position(entry) -> int:
    return entry[0]


def _consumer_facts(consumer_src: str) -> _ConsumerFacts:
    """The one `_ConsumerFacts` for this text."""
    return _derived_from_source("_consumer_facts", consumer_src,
                                lambda: _ConsumerFacts(consumer_src))


def _star_visible_names(module_name: str, relative_to, project_root, _seen=None):
    """Names a `from module import *` makes visible.

    The visible set is the names declared or re-exported by the module's own
    scope: top-level definitions plus names it imports. A star import inside
    that module is resolved recursively. Returns `None` when the module cannot
    be resolved, so the caller can keep the old unrestricted behaviour rather
    than dropping real demands.
    """
    try:
        from formal.imports import (
            _from_import_bindings, module_statements, resolve_module_path,
            star_imported_modules)
    except Exception:
        return None
    path = resolve_module_path(module_name, relative_to=relative_to,
                               project_root=project_root)
    if not path:
        return None
    if _seen is None:
        _seen = set()
    ap = os.path.abspath(path)
    if ap in _seen:
        return set()
    _seen.add(ap)
    try:
        stmts = module_statements(path) or ()
    except Exception:
        return None
    out = {
        st.name for st in stmts
        if isinstance(st, (F.FunctionDef, F.StructDef, F.TraitDef))
        and getattr(st, "name", None)
    }
    out.update(bound for bound, _original, _module
               in _from_import_bindings(stmts) if bound)
    for st in stmts:
        if isinstance(st, F.ImportStmt):
            # `import m` / `import m as a` binds a local name.
            alias = getattr(st, "alias", None)
            if alias:
                out.add(alias)
            else:
                mod = getattr(st, "module", "") or ""
                if mod:
                    out.add(mod.split(".")[0])
    for inner_module in star_imported_modules(stmts):
        inner = _star_visible_names(inner_module, path, project_root, _seen)
        if inner is None:
            return None
        out.update(inner)
    return out


def imported_bare_names(consumer_src: str, relative_to=None, project_root=None):
    """`_ConsumerFacts.imported_bare_names` for this text, or `None` for a
    file with a star import that cannot be resolved (no restriction)."""
    return _consumer_facts(consumer_src).imported_bare_names(
        relative_to=relative_to, project_root=project_root)


def _callee_base(call):
    """The bare name a call's SUBSCRIPT callee applies to, or None.

    Delegates to `mojo.middle.comptime.specialization_name`, which is the one
    recogniser of `f[a, b](…)` → `f` that both backends already ask
    (`formal/arm64_codegen._specialization_of` forwards to it).  Asking it here
    rather than re-testing `isinstance(func.obj, F.IdentExpr)` is what keeps a
    dotted specialization `mod.f[T](…)` out of this module's demand set: it
    answers None for that shape by design, and a demand this module then tried
    to satisfy would be attributed to the wrong module.
    """
    import mojo.middle.comptime as comptime_eval    # lazy — module docstring
    return comptime_eval.specialization_name(getattr(call, "func", None))


def local_defining_names(stmts) -> dict:
    """`{local spelling: the DEFINING name}` for this unit's imports.

    `from pairlib import Pair as P` binds `P`, and both the DEMAND this unit
    produces for `P[Int]()` and the REWRITE of that call site have to name the
    template by the name its module gave it (`Pair`), because that is the
    export-table key and the key `instantiate_all` looks the declaration up
    under.  Read off the same table the emitters resolve a call site through —
    `formal/imports.py::imported_bindings`, which `formal/build.py`'s
    `_import_aliases` hands to both backends — so the spelling at the call
    site, the demand it produces and the symbol it binds are ONE decision read
    three times rather than three spellings that agree until they do not.

    A local definition wins over an import of the same name
    (`imported_bindings`' own rule), which is the precedence
    `imported_struct_defs` states for the declarations too.  A name with no
    alias is present as itself (`from m import f` reports `f`), so mapping
    through this table is a no-op for every non-aliased spelling, which is
    every case that already lowers.

    A MODULE import is left out, and the filter is the dot rather than a kind
    test: `imported_bindings` reports `import a.b` as `a` bound to the module
    spelling `a.b`, which is a module and not a name anything declares — a
    defining name is always one identifier, so a value with a dot in it is the
    only shape this table must not carry.
    """
    from formal.imports import imported_bindings     # lazy — cycle
    return {local: defining
            for local, (_module, defining)
            in imported_bindings(stmts or ()).items()
            if isinstance(defining, str) and "." not in defining}


def _bracket_type_args(sub, values=(), display_scope=()) -> list:
    """The bracket's items as concrete type-argument spellings, or [].

    A COMMA LIST is several arguments and not one: `Pair[Int, Bool]` is `Pair`
    declared with two parameters, and joining the items into `Int_Bool` would
    hand the arity check in `instantiate` a single argument against a two-
    parameter declaration and then report the arity as the problem when the
    source got it exactly right.  So a `TupleExpr`/`ListExpr` index is expanded
    here, where the bracket's meaning is known, and `type_arg_text` has no tuple
    arm at all — a type argument is one item and the only way to write several is
    the bracket.

    A KEYWORD bracket (`f[T = Int](…)`) carries its items in `attrs` and not in
    `index` (the parser's own split, `mojo/middle/comptime.keyword_bracket_args`
    documents it), and a keyword bracket is not read here: binding it positionally
    against a declaration that is a lossy record is what that function's own
    docstring warns against, and an unrecognised item here would be mangled into
    a name no importer computed.  `bracket_items` is that decision, in one place
    both readers of this bracket now share.

    **A bare literal is dropped entirely here.**  Literal admission goes through
    the permissive reader (`_bracket_all_args`) plus declaration-aware
    `value_demands_for`/`instantiate` — the strict reader must not see bare
    literals at all.
    """
    items = bracket_items(sub)
    spelled = [_scoped_arg_text(i, values, display_scope) for i in items]
    if not spelled or any(s == "" for s in spelled):
        return []
    return spelled


def _value_literal_arg_text(expr) -> str:
    """The spelling of a bracket item that is a bare VALUE LITERAL, or "".

    One reader for the mixed-bracket rule `_bracket_type_args` applies, and it
    renders a literal the same way `_display_element_text` does — `repr` for a
    string, the signed text for a `UnaryOp` — because the rendering is both the
    mangled symbol fragment and the text substituted into the body, and the two
    must be the same value the source wrote.  A name, a call, an arithmetic
    expression and a display are all `""` here: a name is already read by
    `type_arg_text`, a display has its own reader, and the rest have no closed
    form to substitute.
    """
    if isinstance(expr, F.IntLiteral):
        return str(expr.value)
    if isinstance(expr, F.FloatLiteral):
        return repr(expr.value)
    if isinstance(expr, F.StringLiteral):
        return repr(expr.value)
    if isinstance(expr, F.BoolLiteral):
        return "True" if expr.value else "False"
    if isinstance(expr, F.NoneLiteral):
        return "None"
    if isinstance(expr, F.UnaryOp) and expr.op in ("-", "+"):
        inner = _value_literal_arg_text(expr.operand)
        return f"{expr.op}{inner}" if inner else ""
    return ""


def _scoped_arg_text(item, values, display_scope) -> str:
    """`type_arg_text`, with a name the reading scope gives a closed spelling
    (`comptime k = 3`) spelled by it: the instantiation is compiled where
    `k` does not exist."""
    # A template parameter has no spelling here ("") and keeps its own name.
    if isinstance(item, F.IdentExpr) and item.name in display_scope \
            and display_scope[item.name]:
        return display_scope[item.name]
    return type_arg_text(item, values, display_scope)


def _bracket_all_args(sub, values=(), display_scope=()) -> list:
    """Like `_bracket_type_args`, but a bare literal is a spelling too.

    The permissive twin `all_bracketed_calls`'s walk reads.  Each item is a
    type spelling when `type_arg_text` gives one (`Int`, `simd.float32`,
    `List_Int`, and a display — whose own text IS its spelling) and otherwise a
    literal via `_display_element_text` (`0`, `-3`, `True`, `"x"`).  A
    computed argument, and a bare identifier the reading scope binds as a
    value, still spell nothing and make the whole bracket a non-candidate —
    that is the property `type_arg_text`'s docstring is built around, and it
    is kept here so the permissive reader differs from the strict one in
    exactly one way.

    It returns the SPELLINGS only, not which of them are values: the value/type
    distinction is a question about the DECLARATION
    (`elaborate.type_param_kinds`), asked by `instantiate`, so the walk that
    cannot see a declaration does not pretend to answer it.
    """
    out = []
    for item in bracket_items(sub):
        text = _scoped_arg_text(item, values, display_scope) \
            or _display_element_text(item, values, display_scope)
        if not text:
            return []
        out.append(text)
    return out


def bracket_items(sub) -> list:
    """The bracket's ITEMS, a comma list expanded, or [] when there is none.

    The ONE reader of a specialization's bracket, and both of its consumers are
    here rather than beside the emitter that needs them: `demands` below, which
    asks whether the items spell concrete TYPE arguments, and
    `supplied_bracket_args`, which asks what a call site SUPPLIED for a callee
    with no declaration to bind them against.  Two readings of one bracket is
    how the two answers come to disagree about `f[a, b](x)` — and the second
    one is the arm whose disagreement is a wrong value rather than a missing
    demand, because it becomes leading ARGUMENTS.

    `[]` for a callee that is not a subscript at all (`f(x)`), and for a
    KEYWORD bracket (`f[a = 1](x)`), which the parser keeps in `attrs` and not
    in `index`.  The keyword half is not answered here for the reason
    `_bracket_type_args` gives: binding it needs the callee's declared
    comptime-parameter names, and a value callee has no declaration — so
    `model.value_call_keyword_refusal` is what a keyword bracket on one of
    those is, rather than a positional guess here.

    **A `ListExpr` index is ONE item, not several** (step-22-c round 6,
    locus 4).  A comma list is a `TupleExpr` (`f[a, b]`); a `ListExpr` index
    can only be the bracket holding a single list DISPLAY
    (`f[[1, 2, 3]]` declaring `sizes: List[Int]`), because the brackets of
    the specialization are the subscript's own and the display's are the
    item's.  Expanding it handed the demand readers three arguments
    (`'1', '2', '3'`) for a one-parameter declaration — no instantiation
    matched, so `f[[1, 2, 3]]` arrived with no demand at all — and handed
    `supplied_bracket_args` three leading arguments for a callee expecting
    one list.  `type_arg_text` already reads the display whole
    (`_display_text`), which is the spelling `instantiate` substitutes.
    """
    if sub is None or getattr(sub, "attrs", None):
        return []
    if not isinstance(sub, F.SubscriptExpr):
        return []
    index = sub.index
    return list(index.elements) if isinstance(
        index, F.TupleExpr) else [index]


def _bracketed_callee_bases(consumer_src: str) -> set:
    """Every bare name used as a BRACKETED callee in `consumer_src`.

    `f[a, b](…)` for ANY bracket items — a type list, a value list, a mixed one
    — and dotted bases excluded, because `_callee_base` is the one recogniser
    and it answers None for those.  `all_instantiation_calls` is this same walk
    with the concrete-TYPE-argument filter on top; this is the unfiltered
    question, and `concrete_struct_templates` asks it because a template a call
    site applies with BRACKETS is already answered by the instantiation
    machinery (type items) or by the refusal those brackets earn (value items),
    so keeping the declaration as well would move which code path answers that
    call — measured: `Triple[Int, s, False](5)` on a phantom-parameter template
    stopped producing "a S receiver is stored in a container" and produced the
    tuple-index refusal instead.

    **Read from the SOURCE, not from a build's statement list.** By the time
    `without_template_bodies` runs, `_imported_structs` has already REWRITTEN
    this file's own bracketed instantiation calls to their mangled names, so a
    statement-list walk no longer sees the bracket that earned each demand —
    measured: `Box[Int, [1, 2, 3]]()` was rewritten, its phantom template was
    then kept, and the build refused. The parse is `_consumer_statements`, which
    is memoised and already made for `all_instantiation_calls`.
    """
    from formal import model as M                  # lazy — cycle
    found = set()
    for st in _consumer_statements(consumer_src):
        for node in M.iter_nodes(st):
            if isinstance(node, F.CallExpr):
                base = _callee_base(node)
                if base:
                    found.add(base)
    return found


def supplied_bracket_args(call) -> list:
    """`f[a, b](x)` → `[a, b]`; `f(x)` → `[]`.  What the brackets SUPPLIED.

    The bracket-to-arguments half of a specialization, for the callee whose
    declaration this build does not have: a call through a FUNCTION VALUE, where
    the word being called is the only callee there is and nothing declares its
    comptime parameters.  On both architectures a comptime parameter is an
    ordinary LEADING argument (`comptime.param_names` says so), so the items
    the source wrote in brackets are the arguments it expects first, in bracket
    order, evaluated in the CALLER's scope — which is what makes
    `workgroup_function[tile_size](offset)` and `workgroup_function(tile_size,
    offset)` one lowering rather than two.

    **Why it is not `comptime.specialization_args`, which is the reader for
    every other specialization on this path.**  That one binds the items to a
    DECLARED list: it pads a short bracket with 0 and truncates a long one to
    the declaration's length, because a named generic's parameter list is a
    fact both ends hold.  Here there is no list, so there is nothing to pad
    against and nothing may be truncated — the source wrote some arguments, and
    they are passed, because the alternative is inventing an arity for a
    function this build cannot read.  `f[3](x)` therefore reaches the callee as
    `f(3, x)` and `f(x)` as `f(x)`; a callee that wanted a comptime parameter
    the bracket did not supply is a program whose two ends disagree, and it
    reads whatever the register held, exactly as a direct call to a generic
    with too few arguments does.

    Also why it is not the parser's own `index`: a comma list is several
    arguments, and this is the place the bracket's meaning is known, so the
    expansion happens here (`bracket_items`) rather than in each reader.
    """
    return bracket_items(getattr(call, "func", None))


def inferred_demands_for(consumer_src: str, module_src: str, templates,
                         own=()) -> dict:
    """`{template: [(type arg, …), …]}` — bare calls to templates whose type
    arguments can be inferred from argument types. This is the imported-module
    entry to `infer_bare_call`."""
    wanted = {n for n in (templates or ()) if n} - {n for n in (own or ()) if n}
    if not wanted:
        return {}
    out: dict = {}
    facts = _consumer_facts(consumer_src)
    module_level = facts.module_level()
    for _seq, enclosing, _in_fn, node in facts.scoped_bare_calls(wanted):
        name = facts.defining_names().get(node.func.name, node.func.name)
        inferred = _bare_call_demand(module_src, name, facts.stmts, enclosing,
                                     node, module_level, tolerate_unreadable=True,
                                     consumer_src=consumer_src, facts=facts)
        if inferred:
            out.setdefault(name, []).append(inferred)
    # The annotation half: a bare construction whose type argument is written
    # in a NON-CALL position — `x: Base[…] = Base(…)` or `self.f = Base(…)`
    # under `var f: Base[…]` — which the argument walk above cannot see (the
    # call's own arguments need not mention the template's parameters at
    # all; step-22 row 39's `PhiloxRandom(seed=seed)` is keyworded and its
    # `rounds` is settled by the field type alone).  `annotated_construction_
    # demands` is the one reader of those positions, for the own templates
    # and for the rewrite; this imported entry asks it the same question,
    # translated through `local_defining_names` because the annotation may
    # spell the template by this file's own import alias while `wanted` —
    # and `instantiate` — speak the defining module's name.  Admission is
    # `instantiate` itself, under this entry's tolerate-unreadable policy:
    # a spelling the declaration does not admit is no demand, exactly as a
    # bracketed call the declaration refuses is dropped by `demands`.
    try:
        defining_names = facts.defining_names()
    except Exception:
        defining_names = {}
    for base, args, _call in facts.annotated_constructions():
        defining = defining_names.get(base, base)
        if defining not in wanted:
            continue
        try:
            instantiate(module_src, defining, tuple(args))
        except Exception:
            continue
        out.setdefault(defining, []).append(tuple(args))
    # Deduplicate
    result = {}
    for k, v in out.items():
        seen = set()
        res = []
        for a in v:
            if a not in seen:
                res.append(a)
                seen.add(a)
        result[k] = res
    return result


# ── existential-witness demands (step-22-c round 7, locus 5) ─────────────
#
# A plain (non-template) function taking a `Some[Trait]` parameter cannot
# dispatch a trait method inside the DEFINING module's library: the concrete
# type behind the existential is known only at a call site, in the CALLER's
# image.  Measured (round 6, locus 5): the same-module spelling builds
# (the concrete writer is in the image being compiled) and the cross-module
# spelling refuses at the defining dylib build, at the writer-method table.
# The witness demand is the existential analogue of a bare-inferred template
# demand (locus 1): the caller's declared argument type is the witness, the
# definition is instantiated per witness with `Some[Trait]` replaced by that
# type in the signature, the instantiated body is published in the CALLER's
# image (the only image that can see the witness type — the consumer-struct
# filter in `formal/imports.py` exists because a defining library cannot),
# and the call is rewritten to the mangled name.  The defining library drops
# the original declaration under the same demand (the template rule: an
# instantiation's body replaces the declaration wherever a witness demands
# one), driven from `formal/imports.py`/`formal/build.py`, which thread the
# demand table beside the template demands.
#
# Bounded first slice, stated plainly: top-level FUNCTION definitions only
# (a struct METHOD taking `Some[Trait]` — row 33's `NoneType.write_to` — is
# the recorded next shape, not this slice); witness spellings are bare or
# dotted identifiers (a bracketed witness type is not yet a demand); the
# argument must be a name whose DECLARED type (or constructor-initialised
# local) names the witness.  An existential-typed, generic-parameter, or
# literal argument states no demand and keeps today's refusal — the
# generic forwarder must never take a concrete spelling (the locus-2 rule).

_EXISTENTIAL_BUILTIN_WITNESSES = frozenset(_SCALAR_ALIAS_DTYPES) | {
    "Bool", "String"}


def _existential_defs_of(src: str) -> tuple:
    """`((name, (param name, …), ((param index, `Some[…]` annotation), …)), …)`
    for the top-level functions `src` declares with an existential parameter.

    Template names are excluded: a generic template is instantiated through
    the bracket/bare-inferred machinery, and an existential spelling on one
    of its parameters is that machinery's business, not a second publisher
    for the same body.  A `*`/`**` parameter names no positional witness."""
    templates = set(template_names(src))
    out = []
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — an unparsable source declares nothing
        return ()
    for st in stmts:
        if not isinstance(st, F.FunctionDef) or st.name in templates:
            continue
        params = getattr(st, "params", None) or []
        names, some = [], []
        for i, pentry in enumerate(params):
            if not (isinstance(pentry, (list, tuple)) and pentry
                    and isinstance(pentry[0], str)):
                names.append(None)
                continue
            pname = pentry[0]
            names.append(pname)
            ann = pentry[1] if len(pentry) > 1 else None
            if pname.startswith("*") or not isinstance(ann, str):
                continue
            ann = ann.strip()
            if ann.startswith("Some[") and ann.endswith("]"):
                some.append((i, ann))
        if some:
            out.append((st.name, tuple(names), tuple(some)))
    return tuple(out)


def existential_definitions(src: str) -> dict:
    """`{name: [(param index, `Some[…]` annotation), …]}` for `src`'s
    existential-taking top-level functions — the public projection of
    `_existential_defs_of`, memoised on the source text like every other
    derived answer in this module."""
    return {name: list(some)
            for name, _names, some in _derived_from_source(
                "existential_defs", src, lambda: _existential_defs_of(src))}


def _existential_units(stmts):
    """`(unit stmt, enclosing FunctionDef or None)` per callable scope in
    `stmts`: top-level functions, struct methods, and everything else at
    module level — the scopes a witness can be read in.  A method is its
    own scope (its parameters declare the witness at a `Some[…]`-forwarding
    call site, locus 3(iii)'s shape). The bare-inferred walks read
    method scopes the same way since step-22 row 39 locus (i-b)
    (`_scoped_node_walks`); their difference is node coverage, not
    scope: this reader yields no struct-level remainder walk."""
    for st in stmts or []:
        if isinstance(st, F.FunctionDef):
            yield st, st
        elif isinstance(st, F.StructDef):
            for m in (getattr(st, "methods", None) or []):
                if isinstance(m, F.FunctionDef):
                    yield m, m
        else:
            yield st, None


def _constructor_inits(unit) -> list:
    """`[(local, callee), …]` for every `var w = Name(…)` in `unit` that has no
    written annotation (the annotation reader has the ones that do)."""
    from formal import model as M
    out: list = []
    for node in M.iter_nodes(unit):
        if not isinstance(node, F.VarDecl) or not getattr(node, "name", None):
            continue
        ann = getattr(node, "type_ann", None)
        if isinstance(ann, str) and ann.strip():
            continue
        value = getattr(node, "value", None)
        if isinstance(value, F.CallExpr):
            func = getattr(value, "func", None)
            if isinstance(func, F.IdentExpr):
                out.append((node.name, func.name))
    return out


def _ctor_vars_of(inits: list, known_structs) -> dict:
    """The first constructor of a KNOWN struct each local is initialised by."""
    out: dict = {}
    for local, callee in inits:
        if callee in known_structs:
            out.setdefault(local, callee)
    return out


def _existential_ctor_vars(unit, known_structs) -> dict:
    """`{local: struct name}` for `var w = W(…)` locals in `unit` — a
    constructor-initialised local with no written annotation names its
    witness by the constructor it calls, exactly as `_declared_types_in_scope`
    reads a call-initialised local through a declared `->`."""
    return _ctor_vars_of(_constructor_inits(unit), known_structs)


def _existential_witness_for_call(call, param_names, some, declared,
                                  ctor_vars, enclosing_tparams,
                                  known_structs):
    """The witness tuple for `call` under one existential definition, or
    `None` when any `Some[…]` parameter's argument names no concrete type
    this reader can publish: an existential argument, a literal, an
    enclosing template's own parameter, or a spelling no visible struct
    declaration backs.  Shared by the demand reader and the rewrite, so the
    two cannot disagree about which tuple a call site made."""
    eff = _effective_fn_args(call, list(param_names))
    witnesses = []
    for idx, _annot in some:
        if idx >= len(eff):
            return None
        arg = eff[idx]
        ann = None
        if isinstance(arg, F.IdentExpr):
            ann = declared.get(arg.name) or ctor_vars.get(arg.name)
        elif isinstance(arg, F.UnaryOp) and isinstance(
                getattr(arg, "operand", None), F.IdentExpr):
            ann = declared.get(arg.operand.name) \
                or ctor_vars.get(arg.operand.name)
        if not isinstance(ann, str) or not ann.strip():
            return None
        wit = ann.strip()
        # A conversion prefix on the annotation (`ref[origin] T` spellings
        # the parser leaves in the annotation text) names no witness.
        wit = re.sub(r"^(?:ref|mut|inout|owned)\s*(?:\[[^\]]*\]\s*)?", "", wit)
        if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", wit):
            return None
        if wit.startswith("Some") and (len(wit) == 4 or wit[4] == "["):
            return None
        if not _inferred_binding_ok({str(idx): wit}, enclosing_tparams):
            return None
        if (known_structs and wit not in known_structs
                and wit not in _EXISTENTIAL_BUILTIN_WITNESSES
                and "." not in wit):
            return None
        witnesses.append(wit)
    return tuple(witnesses)


def existential_witness_demands(consumer_src: str, module_src: str) -> dict:
    """`{name: [(witness, …), …]}` — what `consumer_src` asks of
    `module_src`'s existential-taking functions, per concrete witness.

    Admission is `instantiate_existential` itself, exactly as
    `_bare_call_demand` asks `instantiate` with bare-inferred provenance:
    a witness tuple the instantiator refuses is no demand, so the defining
    library keeps (and the call binds or refuses against) the original
    declaration rather than a demand with no body behind it."""
    import elaborate
    defs = {name: (names, some)
            for name, names, some in _derived_from_source(
                "existential_defs", module_src,
                lambda: _existential_defs_of(module_src))}
    if not defs:
        return {}
    facts = _consumer_facts(consumer_src)
    known = facts.struct_names() | declared_struct_names(module_src)
    out: dict = {}
    for _seq, unit, enclosing, node in facts.unit_bare_calls(defs):
        name = node.func.name
        names, some = defs[name]
        wit = _existential_witness_for_call(
            node, names, some, facts.declared_types(enclosing),
            facts.ctor_vars(unit, known), facts.template_params(enclosing),
            known)
        if wit is None:
            continue
        try:
            instantiate_existential(module_src, name, wit)
        except MonomorphError:
            continue
        got = out.setdefault(name, [])
        if wit not in got:
            got.append(wit)
    return out


def instantiate_existential(src: str, name: str, witnesses) -> tuple:
    """`(mangled_name, concrete_source)` for `name` at concrete witnesses.

    The signature is the only text substituted: each `Some[…]` annotation
    is replaced by its witness, occurrence by occurrence in parameter
    order (two parameters sharing one annotation take their witnesses in
    order, never both the first), and the definition is renamed.  The body
    is carried verbatim from `elaborate.extract_fn_source` — `_render_function`
    is NOT used: measured, it drops the `mut` conversion and a body
    statement, and a clone rebuilt from it would be a different function."""
    witnesses = tuple(str(w) for w in witnesses or ())
    defs = {n: (names, some) for n, names, some in _derived_from_source(
                "existential_defs", src, lambda: _existential_defs_of(src))}
    if name not in defs:
        raise MonomorphError(
            f"{name!r} declares no `Some[…]` parameter to instantiate per "
            f"witness")
    _names, some = defs[name]
    if len(witnesses) != len(some):
        raise MonomorphError(
            f"{name}[{', '.join(witnesses)}] supplies {len(witnesses)} "
            f"witnesses but `{name}` declares {len(some)} `Some[…]` "
            f"parameter{'s' if len(some) != 1 else ''}")
    for wit in witnesses:
        if wit.startswith("Some[") or not re.fullmatch(
                r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", wit):
            raise MonomorphError(
                f"{name}: witness `{wit}` is not a concrete type spelling")
    import elaborate
    import monomorphize
    fn_src = _fn_template_source(src, name) or ""
    if not fn_src.strip():
        raise MonomorphError(f"no readable definition of `{name}` to clone")
    header_end = fn_src.find(":\n")
    if header_end < 0:
        raise MonomorphError(
            f"`{name}`'s definition has no readable signature line to "
            f"substitute its witnesses into")
    header, rest = fn_src[:header_end], fn_src[header_end:]
    # Occurrence-wise substitution per annotation spelling.
    by_annot: dict = {}
    for (_idx, annot), wit in zip(some, witnesses):
        by_annot.setdefault(annot, []).append(wit)
    for annot, wits in by_annot.items():
        it = iter(wits)
        def _sub(_m, _annot=annot, _it=it):
            try:
                return next(_it)
            except StopIteration:
                return _m.group(0)
        header = re.sub(re.escape(annot), _sub, header)
    mangled = (f"{name}__existential_"
               f"{monomorphize.safe_suffix(','.join(witnesses))}")
    header2, nsub = re.subn(r"^(\s*def\s+)" + re.escape(name) + r"\s*\(",
                            r"\g<1>" + mangled + "(", header, count=1,
                            flags=re.M)
    if not nsub:
        raise MonomorphError(
            f"`{name}`'s definition does not spell `def {name}(` at the "
            f"line the witness substitution read")
    return mangled, header2 + rest


def instantiate_existential_all(module_src: str, wanted: dict) -> tuple:
    """`([(name, mangled, witnesses, path), …], [(name, witnesses, reason), …])`
    — `instantiate_all`'s twin for existential-witness demands, same
    drop-with-reason contract: a demand that cannot be satisfied comes back
    in the second list and publishes nothing, so no call can bind a body
    that was never emitted."""
    made, failed = [], []
    for name in sorted(wanted or {}):
        for wit in sorted({tuple(w) for w in wanted[name]}):
            try:
                mangled, concrete = instantiate_existential(
                    module_src, name, wit)
            except MonomorphError as e:
                failed.append((name, tuple(wit), str(e)))
                continue
            made.append((name, mangled, tuple(wit),
                         publish_source(mangled, concrete)))
    return made, failed


# ── trait-bound dispatch demands (step-22-d locus iii-2) ─────────────────
#
# A FUNCTION template whose body dispatches a method on a receiver typed
# by its own trait-bound type parameter (`repr[T: Writable]`,
# `value.write_repr_to(...)`, step-22 row 35) cannot be instantiated in
# the DEFINING library either: the clone's body calls the concrete
# receiver type's method (`W_bump_repr`), and that type exists only in
# the consumer's image.  Measured (a20n496 round 12, both spellings):
# the defining library refuses at the generic body naming the
# trait-bound parameter.  The remedy is the existential rule one level
# up: the instantiation is published in the CALLER's image (the only
# image that can see the concrete type), the call rewritten to the
# mangled name `instantiate_all` already produces, and the defining
# library builds WITHOUT that instantiation (its mine-filter below --
# a template needs no drop entry, its uninstantiated body is never
# compiled; a demanded instantiation is the only thing that would have
# put the clone there).
#
# Bounded slice, stated plainly: top-level FUNCTION templates only (a
# struct template's bound-receiver methods are the recorded next shape),
# dispatch on a DIRECT parameter receiver (`receiver_trait_bound`'s
# question, round 8), and demands read by the two readers that already
# exist -- bare-inferred (`inferred_demands_for`) and bracketed
# (`demands`) -- filtered to those templates and admitted by
# `instantiate` itself.  A demand whose concrete arg is declared in the
# defining module is NOT routed here (that clone compiles where it is
# asked for today, and a same-module consumer keeps it); the filter in
# `formal/imports.py::build_module_dylib` reads the same definitions.


def _trait_bound_defs_of(src: str) -> tuple:
    """`((name, bound_param_index, bound_text), …)` for the top-level
    function templates of `src` whose body dispatches a method call on a
    direct parameter typed by a trait-bound type parameter.

    The dispatch test is `formal.model.receiver_trait_bound` -- round
    8's reader of exactly this shape -- asked of every method-call
    receiver in the body, so "dispatches on the bound receiver" has one
    definition in the tree.  `AnyType`-only bounds dispatch nothing
    (every type is one), so they name no consumer publication."""
    from formal import model as M
    out = []
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — an unparsable source declares nothing
        return ()
    for st in stmts or []:
        if not isinstance(st, F.FunctionDef):
            continue
        cps = list(getattr(st, "comptime_params", None) or ())
        if not cps:
            continue
        bounds = getattr(st, "comptime_param_annotations", None) or {}
        hit = None
        for node in M.iter_nodes(getattr(st, "body", None) or []):
            if not isinstance(node, F.CallExpr):
                continue
            func = getattr(node, "func", None)
            if not isinstance(func, F.MemberExpr):
                continue
            got = M.receiver_trait_bound(st, func.obj)
            if got is None:
                continue
            tparam, bound = got
            if not bound or bound.strip() == "AnyType":
                continue
            hit = (cps.index(tparam), bound.strip())
            break
        if hit is not None:
            # The runtime parameter annotated with the bound type
            # parameter (the dispatch receiver's own position) and the
            # full comptime-param count: the bare-demand reader below
            # states a tuple only for a single-type-parameter template,
            # where the witness IS the whole tuple.
            tparam = cps[hit[0]]
            runtime_idx = None
            param_names = []
            for i, pentry in enumerate(
                    getattr(st, "params", None) or []):
                if isinstance(pentry, (list, tuple)) and pentry:
                    param_names.append(pentry[0])
                    if len(pentry) > 1 and isinstance(pentry[1], str) \
                            and pentry[1].strip() == tparam:
                        runtime_idx = i
                else:
                    param_names.append(None)
            out.append((st.name, hit[0], hit[1], len(cps), tparam,
                        tuple(param_names), runtime_idx))
    return tuple(out)


def trait_bound_definitions(src: str) -> dict:
    """`{name: (bound_param_index, bound_text, comptime_count,
    type_param, param_names, bound_runtime_index)}` — the public
    projection of `_trait_bound_defs_of`, memoised on the source text."""
    return {name: (idx, bound, ncps, tparam, pnames, ridx)
            for name, idx, bound, ncps, tparam, pnames, ridx
            in _derived_from_source(
                "trait_bound_defs", src, lambda: _trait_bound_defs_of(src))}


def trait_bound_demands(consumer_src: str, module_src: str) -> tuple:
    """`({name: [(arg, …)]}, {name: [(arg, …)]})` — the (all, bare-inferred)
    trait-bound instantiations `consumer_src` asks of `module_src`.

    Both existing readers are asked and filtered to the trait-bound
    definitions -- bare-inferred (`inferred_demands_for`, the provenance
    half) and bracketed (`demands`) -- and admission is `instantiate`
    itself under its own provenance for each: a tuple the instantiator
    refuses (arity, trait conformance) is no demand, so the defining
    library keeps today's refusal for it rather than a consumer clone
    with no body behind it."""
    defs = trait_bound_definitions(module_src)
    if not defs:
        return {}, {}
    wanted_names = list(defs)
    try:
        bare = inferred_demands_for(consumer_src, module_src, wanted_names)
    except Exception:  # noqa: BLE001 — an unreadable bare inference states none
        bare = {}
    try:
        bracketed = demands(consumer_src, wanted_names)
    except Exception:  # noqa: BLE001 — an unreadable bracket states none
        bracketed = {}
    bare = {n: [tuple(a) for a in aa] for n, aa in (bare or {}).items()
            if n in defs}
    # The ctor-var bare arm: `var w = W()` states no declared type a
    # `_declared_types_in_scope` read can see through a construction
    # call, so `inferred_demands_for` states nothing for the pin shape
    # (`show(w, c)` over `var w = W()`) -- measured this round.  The
    # existential reader already answers exactly this (declared type or
    # constructor-initialised local, enclosing-template guard, known-
    # struct backing); asked here for the bound receiver's runtime
    # position, for single-type-parameter templates only, where the
    # witness is the whole bracket tuple.
    single = {n: d for n, d in defs.items() if d[2] == 1 and d[5] is not None}
    if single:
        facts = _consumer_facts(consumer_src)
        known = facts.struct_names() | declared_struct_names(module_src)
        for _seq, unit, enclosing, node in facts.unit_bare_calls(single):
            declared = facts.declared_types(enclosing)
            ctor_vars = facts.ctor_vars(unit, known)
            enclosing_tparams = facts.template_params(enclosing)
            _idx, _bound, _ncps, _tp, pnames, ridx = single[node.func.name]
            eff = _effective_fn_args(node, list(pnames))
            if ridx >= len(eff):
                continue
            arg = eff[ridx]
            ann = None
            if isinstance(arg, F.IdentExpr):
                ann = declared.get(arg.name) or ctor_vars.get(arg.name)
            elif isinstance(arg, F.UnaryOp) and isinstance(
                    getattr(arg, "operand", None), F.IdentExpr):
                ann = declared.get(arg.operand.name) \
                    or ctor_vars.get(arg.operand.name)
            if not isinstance(ann, str) or not ann.strip():
                continue
            wit = re.sub(r"^(?:ref|mut|inout|owned)\s*(?:\[[^\]]*\]\s*)?",
                         "", ann.strip())
            if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", wit):
                continue
            if not _inferred_binding_ok({str(ridx): wit},
                                        enclosing_tparams):
                continue
            if (known and wit not in known
                    and wit not in _EXISTENTIAL_BUILTIN_WITNESSES
                    and "." not in wit):
                continue
            got = bare.setdefault(node.func.name, [])
            if (wit,) not in got:
                got.append((wit,))
    out: dict = {}
    for src_table in (bracketed or {}, bare):
        for n, aa in src_table.items():
            if n not in defs:
                continue
            got = out.setdefault(n, [])
            for a in aa:
                if tuple(a) not in got:
                    got.append(tuple(a))
    admitted: dict = {}
    bare_admitted: dict = {}
    for n, aa in out.items():
        bare_set = {tuple(a) for a in bare.get(n, ())}
        for a in aa:
            try:
                instantiate(module_src, n, a,
                            bare_inferred=(a in bare_set))
            except Exception:  # noqa: BLE001 — admission refusing is no demand
                continue
            admitted.setdefault(n, []).append(a)
            if a in bare_set:
                bare_admitted.setdefault(n, []).append(a)
    return admitted, bare_admitted


def trait_bound_instantiate_all(module_src: str, wanted: dict,
                                bare_inferred=()) -> tuple:
    """`instantiate_all` under the trait-bound demands' provenance --
    the clone is the template instantiator's own body (signature and
    body substituted alike), published by `publish_source` exactly as a
    defining-library instantiation is; only its IMAGE differs, which is
    the caller's choice of where the clone path is compiled."""
    return instantiate_all(module_src, wanted, bare_inferred=bare_inferred)


# ── function-valued bracket demands (step-22-d locus iii-3) ──────────────
#
# A bracketed call whose element for a FUNCTION-valued comptime
# parameter names a declared concrete function (`outer[cb=sink](v)`,
# row 41's `_serialize_elements[serialize_fn=…]` shape in `tensor.mojo`)
# states a boundary demand like any other: `instantiate` substitutes
# the callable's spelling through the clone (`cb(v)` -> `sink(v)`), and
# the clone publishes in the CONSUMER's image (the callable lives
# there -- `sink` is the consumer's own generic, and a clone compiled
# in the defining library would call a name it does not declare).
# Admission is provenance by DECLARATION, never by name list: the
# element is an identifier a function DECLARED in the consumer (or
# imported into it) bears, read off the consumer's own declarations --
# a value-parameter placeholder (`cb` forwarded inside a forwarder)
# states no demand, exactly as the existential reader refuses a
# generic-parameter witness.
#
# Bounded slice: top-level FUNCTION templates; bracket elements read
# POSITIONALLY (the parser presents `cb=sink` as its element node, the
# keyword name already dropped -- the same presentation the backends'
# specialization reader aligns by); the function-valued element is a
# bare identifier; other elements are type spellings or literals for
# value parameters, read by `type_arg_text`/literal spelling.  A
# same-module forwarder's forwarded bracket (`inner[cb=cb, …]` inside
# `outer[cb]`) states no demand (its element is the enclosing
# template's own parameter, not a declared function): the demand it
# needs is stated by the CONCRETE outer clone's body once published,
# which the fixpoint walks with the original consumer in scope.


def _declared_function_names(src: str) -> frozenset:
    """`_declared_function_names_of(src)`, computed once per source text."""
    return _derived_from_source("declared_function_names", src,
                                lambda: _declared_function_names_of(src))


def _declared_function_names_of(src: str) -> frozenset:
    """Every function name `src` itself declares or imports a name for --
    the carrier set a function-valued bracket element may name."""
    out = set()
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — unparsable declares nothing
        return frozenset()
    for st in stmts or []:
        if isinstance(st, F.FunctionDef):
            out.add(st.name)
        elif type(st).__name__ == "FromImportStmt":
            # Entries are `(orig, alias_or_None)`; the name the consumer
            # text can write is the alias when one is spelled.
            for _orig, _alias in (getattr(st, "names", None) or ()):
                local = _alias if isinstance(_alias, str) and _alias \
                    else _orig
                if isinstance(local, str) and local:
                    out.add(local)
    return frozenset(out)


def _function_valued_defs_of(src: str) -> tuple:
    """`((name, comptime_param_names, fnval_indices), …)` for the
    top-level function templates of `src` declaring a FUNCTION-valued
    comptime parameter (annotation spelling `def[…]`)."""
    out = []
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — unparsable declares nothing
        return ()
    for st in stmts or []:
        if not isinstance(st, F.FunctionDef):
            continue
        cps = list(getattr(st, "comptime_params", None) or ())
        if not cps:
            continue
        anns = getattr(st, "comptime_param_annotations", None) or {}
        fnval = tuple(i for i, p in enumerate(cps)
                      if isinstance(anns.get(p), str)
                      and anns[p].strip().startswith("def"))
        if fnval:
            out.append((st.name, tuple(cps), fnval))
    return tuple(out)


def function_valued_definitions(src: str) -> dict:
    """`{name: (comptime_params, fnval_indices)}` — the public
    projection of `_function_valued_defs_of`."""
    return {name: (cps, fnval)
            for name, cps, fnval in _derived_from_source(
                "function_valued_defs", src,
                lambda: _function_valued_defs_of(src))}


def _fnval_element_text(expr, is_fnval: bool, fnames):
    """One bracket element's demand spelling, or None when it states no
    demand: a function-valued position takes only a bare identifier
    naming a consumer-declared function; a value position takes a
    literal spelling; a type position takes `type_arg_text` with the
    declared functions as its bound-value set (a function name in a
    type position is a value, not a type -- `type_arg_text`'s rule)."""
    if is_fnval:
        if isinstance(expr, F.IdentExpr) and expr.name in fnames:
            return expr.name
        return None
    if isinstance(expr, F.BoolLiteral):
        return "True" if expr.value else "False"
    if isinstance(expr, F.IntLiteral):
        return str(expr.value)
    if isinstance(expr, F.FloatLiteral):
        return repr(expr.value)
    if isinstance(expr, F.StringLiteral):
        return repr(expr.value)
    return type_arg_text(expr, values=set(fnames)) or None


def _fnval_call_args(node, defn, fnames):
    """The full bracket-args tuple for one bracketed `node` under a
    function-valued definition, or None: elements align positionally
    with the template's comptime parameters (the parser's presentation),
    every element reads, and at least one FUNCTION-VALUED position is
    supplied by a declared concrete function."""
    _cps, fnval = defn
    func = getattr(node, "func", None)
    if not isinstance(func, F.SubscriptExpr):
        return None
    index = func.index
    elements = (list(getattr(index, "elements", None) or [])
                if isinstance(index, F.TupleExpr) else [index])
    if not elements or len(elements) > len(_cps):
        return None
    args = []
    supplied_fnval = False
    for i, el in enumerate(elements):
        text = _fnval_element_text(el, i in fnval, fnames)
        if text is None:
            return None
        if i in fnval:
            supplied_fnval = True
        args.append(text)
    return tuple(args) if supplied_fnval else None


def function_valued_demands(consumer_src: str, module_src: str) -> dict:
    """`{name: [(arg, …)]}` — the function-valued bracket demands
    `consumer_src` states on `module_src`'s templates.

    Admission is `instantiate` itself under declared-function
    provenance (`bare_inferred=True` -- the only provenance under which
    a FUNCTION template's value literal publishes; the reader states a
    demand only when a function-valued element names a declared
    concrete function, so the provenance is earned by that declaration,
    never by the template's name)."""
    defs = function_valued_definitions(module_src)
    if not defs:
        return {}
    fnames = _declared_function_names(consumer_src)
    out: dict = {}
    for _seq, node in _consumer_facts(consumer_src).subscript_calls(defs):
        base = node.func.obj.name
        args = _fnval_call_args(node, defs[base], fnames)
        if args is None:
            continue
        try:
            instantiate(module_src, base, args, bare_inferred=True)
        except Exception:  # noqa: BLE001 — admission refusing is no demand
            continue
        got = out.setdefault(base, [])
        if args not in got:
            got.append(args)
    return out


def rewrite_function_valued_uses(stmts, defs: dict, demap: dict,
                                 fnames) -> int:
    """Rewrite bracketed function-valued calls to their mangled clones,
    in place; returns the rewrite count.  The demap key is recomputed
    at each call site by the same `_fnval_call_args` the demand reader
    used, so a rewritten call names exactly the clone the demand
    published, and a forwarded placeholder element (no declared
    function) is left exactly as it was."""
    from formal import model as M
    count = 0
    for node in M.iter_nodes(stmts):
        if not isinstance(node, F.CallExpr):
            continue
        func = getattr(node, "func", None)
        if not isinstance(func, F.SubscriptExpr) \
                or not isinstance(func.obj, F.IdentExpr):
            continue
        base = func.obj.name
        if base not in defs:
            continue
        args = _fnval_call_args(node, defs[base], fnames)
        if args is None:
            continue
        mangled = (demap or {}).get((base, args))
        if mangled is None:
            continue
        node.func = F.IdentExpr(name=mangled)
        count += 1
    return count


def rewrite_existential_uses(stmts, consumer_src: str, defs: dict,
                             demap: dict, known_structs=()) -> int:
    """Rewrite bare calls to existential definitions to their per-witness
    mangled names, in place; returns the rewrite count.

    `defs` is `{name: (param names, [(index, annotation), …])}` and `demap`
    is `{(name, witnesses): mangled}` — the same two tables
    `existential_witness_demands` and `instantiate_existential_all` produce
    and consume, so a rewritten call names exactly the clone the demand
    published.  The witness is recomputed at each call site from THAT
    site's declared types (never "the sole candidate", the bare-template
    rewrite's rule): two witnesses for one name rewrite to two clones, and
    a site whose argument names no witness is left alone to refuse against
    the original declaration, which the defining library kept for it."""
    from formal import model as M
    if not defs or not demap:
        return 0
    known = {getattr(st, "name", None) for st in (stmts or [])
             if isinstance(st, F.StructDef)} - {None}
    known |= set(known_structs or ())
    n = 0
    for unit, enclosing in _existential_units(stmts):
        declared = _declared_types_in_scope(stmts, enclosing)
        ctor_vars = _existential_ctor_vars(unit, known)
        enclosing_tparams = _enclosing_template_params(
            stmts, enclosing, consumer_src)
        for node in M.iter_nodes(unit):
            if not isinstance(node, F.CallExpr):
                continue
            func = getattr(node, "func", None)
            if not isinstance(func, F.IdentExpr) or func.name not in defs:
                continue
            names, some = defs[func.name]
            wit = _existential_witness_for_call(
                node, names, some, declared, ctor_vars,
                enclosing_tparams, known)
            if wit is None:
                continue
            mangled = demap.get((func.name, wit))
            if mangled is None:
                continue
            node.func = F.IdentExpr(name=mangled,
                                    line=getattr(func, "line", 0),
                                    col=getattr(func, "col", 0))
            n += 1
    return n


# ── existential-witness demands: struct METHOD form (round 7, locus 5) ───
#
# Row 33's own shape is a method (`NoneType.write_to(self, mut writer:
# Some[Writer])` in `none.mojo`), not a free function.  The method slice
# mirrors the free-function slice with one structural difference: the clone
# is a FREE function in the consumer's image —
# `NT_write_to__existential_W(self: NT, mut writer: W)` — and the call
# `nt.write_to(w)` rewrites to `NT_write_to__existential_W(nt, w)`.  A
# mangled METHOD on a cloned struct would need a second struct declaration
# and a dispatch the consumer has no receiver spelling for; a free function
# needs neither, and `self` keeps its name so field reads in the body mean
# the same thing.  Demand keys are compound (`"NT.write_to"`) so the tables
# in `formal/imports.py` carry both forms under one merge rule.


def _existential_method_defs_of(src: str) -> tuple:
    """`((struct, method, (param name, …), ((index, annot), …)), …)` for
    struct methods `src` declares with an existential parameter, indices in
    the FULL parameter list (`self` at 0).  A method whose name is a
    template name is excluded for the free-function reason."""
    templates = set(template_names(src))
    out = []
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — an unparsable source declares nothing
        return ()
    for st in stmts:
        if not isinstance(st, F.StructDef):
            continue
        for m in (getattr(st, "methods", None) or []):
            if not isinstance(m, F.FunctionDef) or m.name in templates:
                continue
            params = getattr(m, "params", None) or []
            names, some = [], []
            for i, pentry in enumerate(params):
                if not (isinstance(pentry, (list, tuple)) and pentry
                        and isinstance(pentry[0], str)):
                    names.append(None)
                    continue
                pname = pentry[0]
                names.append(pname)
                ann = pentry[1] if len(pentry) > 1 else None
                if pname.startswith("*") or not isinstance(ann, str):
                    continue
                ann = ann.strip()
                if ann.startswith("Some[") and ann.endswith("]"):
                    some.append((i, ann))
            if some:
                out.append((st.name, m.name, tuple(names), tuple(some)))
    return tuple(out)


def existential_method_definitions(src: str) -> dict:
    """`{(struct, method): [(param index, `Some[…]` annotation), …]}` — the
    public projection of `_existential_method_defs_of`."""
    return {(s, m): list(some)
            for s, m, _names, some in _derived_from_source(
                "existential_method_defs", src,
                lambda: _existential_method_defs_of(src))}


def _existential_method_witness(call, param_names, some, declared,
                                ctor_vars, enclosing_tparams, known_structs,
                                struct_name):
    """The witness tuple for a METHOD call, or `None` — `_existential_
    witness_for_call` over the non-self parameters, gated on the receiver's
    declared base type being `struct_name` (two structs may declare one
    method name; the demand belongs to the receiver's own)."""
    func = getattr(call, "func", None)
    obj = getattr(func, "obj", None)
    if not isinstance(obj, F.IdentExpr):
        return None
    recv_ann = declared.get(obj.name) or ctor_vars.get(obj.name)
    if not isinstance(recv_ann, str):
        return None
    m = re.match(r"\s*([A-Za-z_]\w*)", recv_ann)
    if not m or m.group(1) != struct_name:
        return None
    shifted = [(i - 1, a) for i, a in some]
    return _existential_witness_for_call(
        call, list(param_names[1:]), shifted, declared, ctor_vars,
        enclosing_tparams, known_structs)


def existential_method_witness_demands(consumer_src: str,
                                       module_src: str) -> dict:
    """`{"Struct.method": [(witness, …), …]}` — what `consumer_src` asks of
    `module_src`'s existential-taking methods.  Admission is
    `instantiate_existential_method`, as on the free-function side."""
    defs = {(s, m): (names, some)
            for s, m, names, some in _derived_from_source(
                "existential_method_defs", module_src,
                lambda: _existential_method_defs_of(module_src))}
    if not defs:
        return {}
    facts = _consumer_facts(consumer_src)
    known = facts.struct_names() | declared_struct_names(module_src)
    out: dict = {}
    for _seq, unit, enclosing, node in facts.unit_member_calls(
            {m for _s, m in defs}):
        for (sname, mname), (names, some) in defs.items():
            if node.func.member != mname:
                continue
            wit = _existential_method_witness(
                node, names, some, facts.declared_types(enclosing),
                facts.ctor_vars(unit, known),
                facts.template_params(enclosing), known, sname)
            if wit is None:
                continue
            try:
                instantiate_existential_method(module_src, sname, mname, wit)
            except MonomorphError:
                continue
            got = out.setdefault(f"{sname}.{mname}", [])
            if wit not in got:
                got.append(wit)
    return out


def instantiate_existential_method(src: str, struct_name: str, method: str,
                                   witnesses) -> tuple:
    """`(mangled_name, concrete_source)` — the free-function clone of
    `struct_name.method` at `witnesses`: dedented method text, `self`
    annotated with the struct when it carries none, each `Some[…]` replaced
    occurrence-wise by its witness, renamed `Struct_method__existential_…`."""
    witnesses = tuple(str(w) for w in witnesses or ())
    defs = {(s, m): (names, some) for s, m, names, some
            in _derived_from_source(
                "existential_method_defs", src,
                lambda: _existential_method_defs_of(src))}
    if (struct_name, method) not in defs:
        raise MonomorphError(
            f"{struct_name}.{method} declares no `Some[…]` parameter to "
            f"instantiate per witness")
    names, some = defs[(struct_name, method)]
    if len(witnesses) != len(some):
        raise MonomorphError(
            f"{struct_name}.{method} supplies {len(witnesses)} witnesses "
            f"but declares {len(some)} `Some[…]` parameters")
    for wit in witnesses:
        if wit.startswith("Some[") or not re.fullmatch(
                r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", wit):
            raise MonomorphError(
                f"{struct_name}.{method}: witness `{wit}` is not a concrete "
                f"type spelling")
    import elaborate
    import monomorphize
    import textwrap
    fn_src = elaborate.extract_fn_source(src, method) or ""
    if not fn_src.strip():
        raise MonomorphError(
            f"no readable definition of `{struct_name}.{method}` to clone")
    fn_src = textwrap.dedent(fn_src)
    header_end = fn_src.find(":\n")
    if header_end < 0:
        raise MonomorphError(
            f"`{struct_name}.{method}`'s definition has no readable "
            f"signature line to substitute its witnesses into")
    header, rest = fn_src[:header_end], fn_src[header_end:]
    by_annot: dict = {}
    for (_idx, annot), wit in zip(some, witnesses):
        by_annot.setdefault(annot, []).append(wit)
    for annot, wits in by_annot.items():
        it = iter(wits)
        def _sub(_m, _it=it):
            try:
                return next(_it)
            except StopIteration:
                return _m.group(0)
        header = re.sub(re.escape(annot), _sub, header)
    # Annotate a bare `self` with the struct: as a free function the clone's
    # first parameter must name the receiver type for field reads to mean
    # anything.  An already-annotated `self` keeps its annotation.
    _stmts = None
    try:
        _stmts = _consumer_statements(src)
    except Exception:                                    # noqa: BLE001
        _stmts = None
    self_ann = None
    for st in _stmts or []:
        if isinstance(st, F.StructDef) and st.name == struct_name:
            for m in (getattr(st, "methods", None) or []):
                if getattr(m, "name", None) == method:
                    p0 = (getattr(m, "params", None) or [None])[0]
                    if isinstance(p0, (list, tuple)) and len(p0) > 1:
                        self_ann = p0[1]
    if not (isinstance(self_ann, str) and self_ann.strip()):
        header = re.sub(r"(\(\s*(?:mut\s+|ref\s+|inout\s+)?self\b)",
                        r"\g<1>: " + struct_name, header, count=1)
    mangled = (f"{struct_name}_{method}__existential_"
               f"{monomorphize.safe_suffix(','.join(witnesses))}")
    header2, nsub = re.subn(r"^(\s*def\s+)" + re.escape(method) + r"\s*\(",
                            r"\g<1>" + mangled + "(", header, count=1,
                            flags=re.M)
    if not nsub:
        raise MonomorphError(
            f"`{struct_name}.{method}`'s definition does not spell "
            f"`def {method}(` at the line the witness substitution read")
    return mangled, header2 + rest


def instantiate_existential_method_all(module_src: str, wanted: dict) -> tuple:
    """`([("Struct.method", mangled, witnesses, path), …], failed)` —
    `instantiate_existential_all`'s twin for compound method keys."""
    made, failed = [], []
    for compound in sorted(wanted or {}):
        if "." not in compound:
            continue
        sname, mname = compound.split(".", 1)
        for wit in sorted({tuple(w) for w in wanted[compound]}):
            try:
                mangled, concrete = instantiate_existential_method(
                    module_src, sname, mname, wit)
            except MonomorphError as e:
                failed.append((compound, tuple(wit), str(e)))
                continue
            made.append((compound, mangled, tuple(wit),
                         publish_source(mangled, concrete)))
    return made, failed


def rewrite_existential_method_uses(stmts, consumer_src: str, defs: dict,
                                    demap: dict, known_structs=()) -> int:
    """Rewrite `recv.method(args)` existential calls to the free-function
    clone call `Struct_method__existential_…(recv, args)`, in place.

    `defs` is `{"Struct.method": (param names, [(index, annot), …])}` and
    `demap` is `{("Struct.method", witnesses): mangled}` — the method twin
    of `rewrite_existential_uses`, sharing its per-site witness rule."""
    from formal import model as M
    if not defs or not demap:
        return 0
    known = {getattr(st, "name", None) for st in (stmts or [])
             if isinstance(st, F.StructDef)} - {None}
    known |= set(known_structs or ())
    n = 0
    for unit, enclosing in _existential_units(stmts):
        declared = _declared_types_in_scope(stmts, enclosing)
        ctor_vars = _existential_ctor_vars(unit, known)
        enclosing_tparams = _enclosing_template_params(
            stmts, enclosing, consumer_src)
        for node in M.iter_nodes(unit):
            if not isinstance(node, F.CallExpr):
                continue
            func = getattr(node, "func", None)
            if not isinstance(func, F.MemberExpr) or not func.member:
                continue
            for compound in defs:
                if compound.rsplit(".", 1)[-1] != func.member:
                    continue
                sname = compound.rsplit(".", 1)[0]
                names, some = defs[compound]
                wit = _existential_method_witness(
                    node, names, some, declared, ctor_vars,
                    enclosing_tparams, known, sname)
                if wit is None:
                    continue
                mangled = demap.get((compound, wit))
                if mangled is None:
                    continue
                node.func = F.IdentExpr(name=mangled,
                                        line=getattr(func, "line", 0),
                                        col=getattr(func, "col", 0))
                node.args = [func.obj] + list(
                    getattr(node, "args", None) or [])
                n += 1
                break
    return n


# ── demands for an ORIGINAL (2026-12-21) ─────────────────────────────────
#
# A library leaves out the uninstantiated templates nothing in it reaches
# (`without_undemanded_originals`).  A bracket template has no plain symbol,
# so no importer can miss it; but a definition that is a template only by an
# UNBOUND annotation (`x: Some[Intable]`, `val: Scalar`) or a generic METHOD
# does have one, and an importer's call that names no witness binds it
# (`g(3)`, `x.m(y)`).  That call is a demand for the original itself, and it
# is stated like every other demand: read off the importer's live code, handed
# down in the existential table under `ORIGINAL_DEMAND`, and part of the
# library's identity.  The library then compiles the original, which either
# works as it always did or refuses naming the construct in it.

#: The demand tuple that asks for a definition's own body rather than for an
#: instantiation.  Not an identifier, so no witness spells it.
ORIGINAL_DEMAND = ("<original>",)


def demanded_originals(wanted: dict) -> set:
    """The names in one module's demand table that ask for the original."""
    return {n for n, ws in (wanted or {}).items()
            if ORIGINAL_DEMAND in {tuple(w) for w in ws}}


def _plain_symbol_templates_of(src: str) -> tuple:
    """`({function name}, {(struct, method)})` — `src`'s droppable templates
    that do have a plain boundary symbol an importer could bind."""
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — an unparsable source declares nothing
        return frozenset(), frozenset()
    fns, meths = set(), set()
    for st in stmts:
        if isinstance(st, F.FunctionDef):
            if _parameter_template_shape(st) \
                    and not getattr(st, "comptime_params", None):
                fns.add(st.name)
        elif isinstance(st, F.StructDef):
            meths |= {(st.name, m.name)
                      for m in (getattr(st, "methods", None) or [])
                      if isinstance(m, F.FunctionDef)
                      and _library_droppable_method(m)}
    return frozenset(fns), frozenset(meths)


def _import_alias_map(src: str) -> dict:
    """`{local name: defining name}` for `src`'s renaming from-imports."""
    out = {}
    for st in _consumer_statements(src):
        if isinstance(st, F.FromImportStmt):
            for pair in (getattr(st, "names", None) or []):
                if isinstance(pair, (tuple, list)) and len(pair) > 1 \
                        and pair[1] and pair[1] != pair[0]:
                    out[pair[1]] = pair[0]
    return out


def live_spellings(texts, roots=(), library: bool = False) -> tuple:
    """`({name: [site, …]}, {member: [site, …]}, {})` — what the LIVE units of
    one image's source `texts` spell, as `original_demands` reads it; the last
    is that reader's per-unit scope table, shared by every module it asks.

    `texts` is `[(source text, the module whose imports it was written
    under), …]`: the consumer's own source first, then the concrete bodies
    compiled into its image.  A unit is live by the walk the image's own drop
    uses, so a call in a body that is not compiled demands nothing.  An own
    template whose calls are rewritten to its instantiations is skipped too:
    those bodies are among `texts`.

    A site is `(call or None, unit, enclosing function, owning struct, text)`;
    the call is None for a name used other than as a callee."""
    from formal import model as M
    parsed = []
    for text, home in texts:
        structs = set(template_struct_names(text)) \
            - concrete_struct_templates(text)
        parsed.append((text, home,
                       [s for s in _consumer_statements(text)
                        if not (isinstance(s, F.StructDef)
                                and s.name in structs)]))
    if not parsed:
        return {}, {}, {}
    own = parsed[0][0]
    rewritten = set(own_demands(own)) & set(demandable_template_names(own))
    everything = [s for _t, _h, stmts in parsed for s in stmts
                  if not (isinstance(s, F.FunctionDef)
                          and s.name in rewritten)]
    dead_fn, dead_meth = _dead_instantiation_dependent_defs(
        everything, own, roots=roots, library=library)

    def _fn_shape(fn):
        return (_parameter_template_shape(fn) if library
                else fn.name in dead_fn)

    def _meth_shape(m):
        return (_library_droppable_method(m) if library
                else _instantiation_dependent_shape(m))

    names: dict = {}
    members: dict = {}
    for text, home, stmts in parsed:
        aliases = {**_import_alias_map(home), **_import_alias_map(text)}
        units = []
        for st in stmts:
            if isinstance(st, F.StructDef):
                units += [(m, m, st.name)
                          for m in (getattr(st, "methods", None) or [])
                          if not (isinstance(m, F.FunctionDef)
                                  and (st.name, m.name) in dead_meth
                                  and _meth_shape(m))]
            elif isinstance(st, F.FunctionDef):
                if st.name not in rewritten and not (
                        st.name in dead_fn and _fn_shape(st)):
                    units.append((st, st, None))
            else:
                units.append((st, None, None))
        for unit, enclosing, owner in units:
            callees = {}
            nodes = list(M.iter_nodes(unit))
            for node in nodes:
                if isinstance(node, F.CallExpr):
                    callees[id(getattr(node, "func", None))] = node
            # A call in an f-string field is rewritten to no clone, so it is a
            # site with no call: it needs the original.
            for node in nodes + _interpolated_nodes(nodes):
                site = (callees.get(id(node)), unit, enclosing, owner, text)
                if isinstance(node, F.IdentExpr):
                    names.setdefault(aliases.get(node.name, node.name),
                                     []).append(site)
                elif isinstance(node, F.MemberExpr) and node.member:
                    members.setdefault(node.member, []).append(site + (node,))
    return names, members, {}


def original_demands(spelled: tuple, module_src: str) -> set:
    """`{"fn", "Struct.method", …}` — the templates of `module_src` whose
    ORIGINAL the live code in `spelled` (`live_spellings`) needs: every
    spelling of one that is not a call its witness clone answers.

    A method is asked for by member name, so a receiver whose type this
    reader cannot name asks every struct that declares the method, and a
    receiver declared as another struct asks nothing.  Asking for too much
    costs the refusal the original always gave; asking for too little would
    leave the call with no definition."""
    names, members, scopes = spelled
    fns, meths = _derived_from_source(
        "plain_symbol_templates", module_src,
        lambda: _plain_symbol_templates_of(module_src))
    out: set = set()
    fn_defs = {n: (ps, some) for n, ps, some in _derived_from_source(
        "existential_defs", module_src,
        lambda: _existential_defs_of(module_src))} if fns else {}
    meth_defs = {(s, m): (ps, some) for s, m, ps, some in _derived_from_source(
        "existential_method_defs", module_src,
        lambda: _existential_method_defs_of(module_src))} if meths else {}
    module_structs = declared_struct_names(module_src)

    def _context(site):
        _call, unit, enclosing, _owner, text = site[:5]
        scope = scopes.get(id(unit))
        if scope is None:
            stmts = _consumer_statements(text)
            scope = scopes[id(unit)] = (
                _declared_types_in_scope(stmts, enclosing),
                _enclosing_template_params(stmts, enclosing, text),
                {st.name for st in stmts if isinstance(st, F.StructDef)})
        known = scope[2] | module_structs
        return (scope[0], _existential_ctor_vars(unit, known), scope[1],
                known)

    def _instantiates(make, *key) -> bool:
        try:
            make(module_src, *key)
        except MonomorphError:
            return False
        return True

    for name in fns & set(names):
        for site in names[name]:
            if site[0] is not None and name in fn_defs:
                wit = _existential_witness_for_call(
                    site[0], *fn_defs[name], *_context(site))
                if wit is not None and _instantiates(
                        instantiate_existential, name, wit):
                    continue
            out.add(name)
            break
    # `module.fn(…)` spells the function as a member.
    out |= fns & set(members)
    for sname, mname in meths:
        if f"{sname}_{mname}" in names:         # its lifted spelling
            out.add(f"{sname}.{mname}")
            continue
        for site in members.get(mname, ()):
            call, _unit, _enclosing, owner, _text, node = site
            declared, ctor_vars, tparams, known = _context(site)
            obj = getattr(node, "obj", None)
            if isinstance(obj, F.IdentExpr):
                if obj.name == "self" and owner and owner != sname:
                    continue
                recv = declared.get(obj.name) or ctor_vars.get(obj.name)
                m = re.match(r"\s*([A-Za-z_]\w*)", recv or "")
                if m and m.group(1) != sname and (
                        m.group(1) in known
                        or m.group(1) in _EXISTENTIAL_BUILTIN_WITNESSES):
                    continue
            if call is not None and (sname, mname) in meth_defs:
                wit = _existential_method_witness(
                    call, *meth_defs[(sname, mname)], declared, ctor_vars,
                    tparams, known, sname)
                if wit is not None and _instantiates(
                        instantiate_existential_method, sname, mname, wit):
                    continue
            out.add(f"{sname}.{mname}")
            break
    return out


def variadic_trailing_params(src: str, name: str) -> list:
    """`[param, …]` declared AFTER the `*variadic` parameter of `name` in
    `src` — the parameters a variadic clone carries past its extras
    (`tile2`'s `wg`).  Named by keyword at call sites, and bound by name
    there; the clone's signature is positional, so the rewrite that binds
    the mangled name also positionalizes them (below)."""
    try:
        stmts = _consumer_statements(src)
    except Exception:  # noqa: BLE001 — an unparsable source declares none
        return []
    for st in stmts:
        if isinstance(st, F.FunctionDef) and st.name == name:
            out, seen_star = [], False
            for pentry in (getattr(st, "params", None) or []):
                if not (isinstance(pentry, (list, tuple)) and pentry
                        and isinstance(pentry[0], str)):
                    continue
                pname = pentry[0]
                if pname.startswith("**"):
                    break
                if pname.startswith("*"):
                    seen_star = True
                    continue
                if seen_star:
                    out.append(pname)
            return out
    return []


def positionalize_variadic_kwargs(stmts, trailing_by_mangled: dict) -> int:
    """Move kwargs naming a variadic clone's TRAILING parameters into
    positional position, in trailing-declaration order; returns the count
    of calls rewritten.

    Why: the rewritten call binds a mangled callee whose declaration this
    image reads from the defining library's manifest, and the extern path
    for a callee with no readable declaration drops kwargs by design (they
    are "almost always literals") — measured: `tile2(0, 6, 3, 1, wg=work_on)`
    rewritten to its arity clone refused with "missing required argument
    'wg' — a call with 4 argument(s) for 5 parameter(s)" against the
    manifest contract, because the kwargs were dropped before the count
    was checked.  The trailing parameters are exactly the clone's last
    parameters, so positionalizing them is the same call with the spelling
    the extern path can bind.  Kwargs naming any other parameter keep the
    existing extern behaviour (recorded limit, unchanged)."""
    if not trailing_by_mangled:
        return 0
    from formal import model as M
    n = 0
    for st in stmts or []:
        for node in M.iter_nodes(st):
            if not isinstance(node, F.CallExpr):
                continue
            func = getattr(node, "func", None)
            if not isinstance(func, F.IdentExpr):
                continue
            trailing = trailing_by_mangled.get(func.name)
            if not trailing:
                continue
            kwargs = list(getattr(node, "kwargs", None) or [])
            movable = []
            keep = []
            for kw in kwargs:
                if isinstance(kw, (list, tuple)) and len(kw) >= 2 \
                        and kw[0] in trailing:
                    movable.append((trailing.index(kw[0]), kw[1]))
                else:
                    keep.append(kw)
            if not movable:
                continue
            movable.sort(key=lambda kv: kv[0])
            node.args = list(getattr(node, "args", None) or []) \
                + [v for _i, v in movable]
            node.kwargs = keep
            n += 1
    return n


def _rewrite_variadic_node(node, var_name, arity):
    """Rewrite a node in a variadic function body for specialization."""
    try:
        import fire_compiler as F_mod
        F = F_mod
        # Check for len(var_name)
        if isinstance(node, F.CallExpr):
            func = getattr(node, 'func', None)
            if isinstance(func, F.IdentExpr) and func.name == 'len':
                args = getattr(node, 'args', None) or []
                if len(args) == 1 and isinstance(args[0], F.IdentExpr) and args[0].name == var_name:
                    return F.IntLiteral(value=arity, line=getattr(node, 'line', 0), col=getattr(node, 'col', 0))
            # Rewrite inside
            new_node = copy.copy(node)
            new_args = []
            for a in getattr(node, 'args', None) or []:
                new_args.append(_rewrite_variadic_node(a, var_name, arity))
            new_node.args = new_args
            if hasattr(new_node, 'func'):
                new_node.func = _rewrite_variadic_node(new_node.func, var_name, arity)
            return new_node
        if isinstance(node, F.SubscriptExpr):
            obj = getattr(node, 'obj', None)
            if isinstance(obj, F.IdentExpr) and obj.name == var_name:
                idx = getattr(node, 'index', None)
                if isinstance(idx, F.IntLiteral):
                    i = idx.value
                    if 0 <= i < arity:
                        return F.IdentExpr(name=f'{var_name}_{i}', line=getattr(node, 'line', 0), col=getattr(node, 'col', 0))
                    elif arity == 0:  # original function stub case
                        return F.IntLiteral(value=0, line=getattr(node, 'line', 0), col=getattr(node, 'col', 0))
                elif arity > 0 and idx is not None:
                    # A NON-literal index (`primary[i]` under a `comptime
                    # for i`, tile overload 3's shape — step-22-c round 9,
                    # locus W2-a): the bare name has no home in the clone
                    # (its parameters are `primary_0 … primary_{n-1}`), so
                    # the subscript becomes a tuple subscript over the
                    # extras.  A comptime-folded index then folds through
                    # the tuple (measured both architectures, round 9
                    # census probe: `(p0, p1)[i]` sums 26).  Arity 0 keeps
                    # today's reading (no extras to subscript).
                    return F.SubscriptExpr(
                        obj=F.TupleExpr(
                            elements=[F.IdentExpr(
                                name=f'{var_name}_{j}',
                                line=getattr(node, 'line', 0),
                                col=getattr(node, 'col', 0))
                                for j in range(arity)],
                            line=getattr(node, 'line', 0),
                            col=getattr(node, 'col', 0)),
                        index=_rewrite_variadic_node(idx, var_name, arity),
                        line=getattr(node, 'line', 0),
                        col=getattr(node, 'col', 0))
            new_node = copy.copy(node)
            if getattr(node, 'obj') is not None:
                new_node.obj = _rewrite_variadic_node(node.obj, var_name, arity)
            if getattr(node, 'index') is not None:
                new_node.index = _rewrite_variadic_node(node.index, var_name, arity)
            return new_node
        if isinstance(node, F.IdentExpr):
            return node
        if isinstance(node, F.ReturnStmt):
            new_node = copy.copy(node)
            if getattr(node, 'value') is not None:
                new_node.value = _rewrite_variadic_node(node.value, var_name, arity)
            return new_node
        if isinstance(node, F.AssignStmt):
            new_node = copy.copy(node)
            if getattr(node, 'value') is not None:
                new_node.value = _rewrite_variadic_node(node.value, var_name, arity)
            if getattr(node, 'target') is not None:
                new_node.target = _rewrite_variadic_node(node.target, var_name, arity)
            return new_node
        if isinstance(node, F.ExprStmt):
            new_node = copy.copy(node)
            if getattr(node, 'expr') is not None:
                new_node.expr = _rewrite_variadic_node(node.expr, var_name, arity)
            return new_node
        if isinstance(node, F.IfStmt):
            try:
                new_node = copy.copy(node)
                if getattr(node, 'condition') is not None:
                    try:
                        new_node.condition = _rewrite_variadic_node(node.condition, var_name, arity)
                    except Exception:
                        pass
                elif getattr(node, 'test') is not None:
                    try:
                        new_node.test = _rewrite_variadic_node(node.test, var_name, arity)
                    except Exception:
                        pass
                try:
                    if hasattr(new_node, 'then_body'):
                        new_node.then_body = [_rewrite_variadic_node(n, var_name, arity) for n in (getattr(new_node, 'then_body') or [])]
                    elif hasattr(new_node, 'body'):
                        new_node.body = [_rewrite_variadic_node(n, var_name, arity) for n in (getattr(new_node, 'body') or [])]
                except Exception:
                    pass
                try:
                    if getattr(node, 'else_body') not in (None, []):
                        else_b = getattr(node, 'else_body')
                        if isinstance(else_b, list):
                            new_node.else_body = [_rewrite_variadic_node(n, var_name, arity) for n in else_b]
                        else:
                            new_node.else_body = else_b
                    elif getattr(new_node, 'orelse') not in (None, []):
                        orelse = getattr(new_node, 'orelse')
                        if isinstance(orelse, list):
                            new_node.orelse = [_rewrite_variadic_node(n, var_name, arity) for n in orelse]
                except Exception:
                    pass
                # elifs
                try:
                    elifs = getattr(new_node, 'elifs', None)
                    if elifs:
                        new_elifs = []
                        for e in elifs:
                            if isinstance(e, tuple) and len(e) >= 2:
                                try:
                                    cond_e = _rewrite_variadic_node(e[0], var_name, arity) if hasattr(e[0], '__class__') and not isinstance(e[0], (str,)) else e[0]
                                except Exception:
                                    cond_e = e[0]
                                try:
                                    body_e = [_rewrite_variadic_node(x, var_name, arity) if hasattr(x, '__class__') and not isinstance(x, (str,)) else x for x in e[1]]
                                except Exception:
                                    body_e = e[1]
                                new_elifs.append((cond_e, body_e, *e[2:]))
                            else:
                                new_elifs.append(e)
                        new_node.elifs = new_elifs
                except Exception:
                    pass
                return new_node
            except Exception:
                return node
        # A loop over the variadic name itself (`for x in rest:` — tile
        # overload 2's shape, step-22-c round 7): the specialized body's
        # parameters are `rest_0 … rest_{n-1}`, so the bare name has no home
        # and the register walk refuses it.  Rewrite the iterable to the
        # tuple of the extras — a tuple of parameters iterates on this path
        # (measured) — and recurse into both bodies.  Any OTHER use of the
        # bare name keeps today's refusal, by name, downstream.
        if isinstance(node, (F.ForStmt, F.ComptimeForStmt)):
            try:
                new_node = copy.copy(node)
                _iter = getattr(node, 'iterable', None)
                if isinstance(_iter, F.IdentExpr) and _iter.name == var_name:
                    new_node.iterable = F.TupleExpr(
                        elements=[F.IdentExpr(
                            name=f'{var_name}_{i}',
                            line=getattr(node, 'line', 0),
                            col=getattr(node, 'col', 0))
                            for i in range(arity)],
                        line=getattr(node, 'line', 0),
                        col=getattr(node, 'col', 0))
                else:
                    new_node.iterable = _rewrite_variadic_node(
                        _iter, var_name, arity)
                new_node.body = [_rewrite_variadic_node(
                    n, var_name, arity) for n in (getattr(node, 'body', None) or [])]
                _else = getattr(node, 'else_body', None)
                if isinstance(_else, list):
                    new_node.else_body = [_rewrite_variadic_node(
                        n, var_name, arity) for n in _else]
                return new_node
            except Exception:
                return node
        try:
            new_node = copy.copy(node)
            for attr in ['value', 'test', 'cond', 'expr', 'operand', 'left', 'right', 'iterable', 'target', 'iter']:
                if hasattr(new_node, attr):
                    val = getattr(new_node, attr)
                    if val is not None and hasattr(val, '__class__') and not isinstance(val, (str, int, float, bool)):
                        try:
                            setattr(new_node, attr, _rewrite_variadic_node(val, var_name, arity))
                        except Exception:
                            pass
            for attr in ['body', 'orelse', 'stmts', 'finally_body']:
                if hasattr(new_node, attr):
                    val = getattr(new_node, attr)
                    if isinstance(val, list):
                        try:
                            setattr(new_node, attr, [_rewrite_variadic_node(v, var_name, arity) if hasattr(v, '__class__') and not isinstance(v, (str,)) else v for v in val])
                        except Exception:
                            pass
            # Also handle elifs etc if they exist
            if hasattr(new_node, 'elifs') and new_node.elifs:
                try:
                    new_elifs = []
                    for e in new_node.elifs:
                        if isinstance(e, tuple) and len(e) >= 2:
                            new_elifs.append((e[0], [_rewrite_variadic_node(x, var_name, arity) if hasattr(x, '__class__') and not isinstance(x, (str,)) else x for x in e[1]], *e[2:]))
                        else:
                            new_elifs.append(e)
                    new_node.elifs = new_elifs
                except Exception:
                    pass
            return new_node
        except Exception:
            return node
    except Exception:
        return node


def _render_function(fn):
    """The source text of `fn`, or `MonomorphError` when it cannot be written.

    The clone is published as SOURCE, so a construct written wrongly is a
    program that builds and answers something else: `(a + b) * 2` written
    without its parentheses, or a `with` written as `pass`. The text is
    therefore read back and compared with `fn`'s own body, and what the renderer
    has no spelling for is refused by name."""
    convs = getattr(fn, "param_convs", None) or {}
    params = []
    for entry in fn.params or []:
        name, ann = (tuple(entry) + (None,))[:2] \
            if isinstance(entry, (list, tuple)) else (entry, None)
        text = f"{convs[name]} {name}" if convs.get(name) else str(name)
        params.append(text if ann is None else f"{text}: {ann}")
    ret = f" -> {fn.return_type}" if fn.return_type is not None else ""
    text = "\n".join([f"def {fn.name}({', '.join(params)}){ret}:"]
                     + (_render_block(fn.body, 1) or ["    pass"])) + "\n"
    again = next((s for s in _consumer_statements(text)
                  if isinstance(s, F.FunctionDef)), None)
    if again is None or _tree_shape(again.body) != _tree_shape(
            fn.body or [F.PassStmt()]):
        raise MonomorphError(
            f"{fn.name}: the specialized body does not read back as the "
            f"statements it was written from, so publishing it would compile a "
            f"different program")
    return text


#: Where a node came from, not what it says.
_POSITION_FIELDS = frozenset(("line", "col", "raw", "is_raw"))


def _tree_shape(node):
    """`node` without its source positions, for comparing two trees."""
    if isinstance(node, (list, tuple)):
        return [_tree_shape(n) for n in node]
    names = getattr(node, "__dataclass_fields__", None)
    if names is None:
        return node
    return (type(node).__name__,
            [(n, _tree_shape(getattr(node, n)) or None) for n in names
             if n not in _POSITION_FIELDS])


def _render_block(stmts, indent: int) -> list:
    return [line for s in stmts or [] for line in _render_stmt(s, indent)]


def _render_suite(head: str, stmts, indent: int) -> list:
    pad = "    " * indent
    return [f"{pad}{head}:"] + (_render_block(stmts, indent + 1)
                                or [pad + "    pass"])


def _render_stmt(stmt, indent: int) -> list:
    """The source lines of one statement."""
    pad = "    " * indent
    ex = _render_expr

    def typed(name):
        ann = getattr(stmt, "type_ann", None)
        return f"{name}: {ann}" if ann else name

    if isinstance(stmt, (F.PassStmt, F.BreakStmt, F.ContinueStmt)):
        return [pad + type(stmt).__name__[:-len("Stmt")].lower()]
    if isinstance(stmt, (F.ReturnStmt, F.RaiseStmt)):
        word = "return" if isinstance(stmt, F.ReturnStmt) else "raise"
        return [pad + (word if stmt.value is None
                       else f"{word} {ex(stmt.value)}")]
    if isinstance(stmt, F.ExprStmt):
        return [pad + ex(stmt.value)]
    if isinstance(stmt, F.AssignStmt) and not stmt.is_alias \
            and not stmt.is_type_stmt:
        return [f"{pad}{typed(ex(stmt.target))} = {ex(stmt.value)}"]
    if isinstance(stmt, F.MultiAssignStmt):
        return [pad + " = ".join([ex(t) for t in stmt.targets]
                                 + [ex(stmt.value)])]
    if isinstance(stmt, F.AugAssignStmt):
        return [f"{pad}{ex(stmt.target)} {stmt.op} {ex(stmt.value)}"]
    if isinstance(stmt, (F.VarDecl, F.ComptimeVarStmt)):
        if isinstance(stmt, F.VarDecl):
            head = f"var {typed(stmt.name)}"
        else:
            head = "comptime " + typed(
                stmt.target if isinstance(stmt.target, str)
                else ex(stmt.target))
        return [pad + head + ("" if stmt.value is None
                              else f" = {ex(stmt.value)}")]
    if isinstance(stmt, F.AssertStmt):
        head = "comptime assert" if stmt.is_comptime else "assert"
        message = "" if stmt.msg is None else f", {ex(stmt.msg)}"
        return [f"{pad}{head} {ex(stmt.value)}{message}"]
    if isinstance(stmt, (F.IfStmt, F.ComptimeIfStmt)):
        head = "comptime if" if isinstance(stmt, F.ComptimeIfStmt) else "if"
        lines = _render_suite(f"{head} {ex(stmt.condition)}", stmt.then_body,
                              indent)
        for condition, body, *_rest in stmt.elifs or []:
            lines += _render_suite(f"elif {ex(condition)}", body, indent)
    elif isinstance(stmt, (F.ForStmt, F.ComptimeForStmt)) \
            and not getattr(stmt, "is_async", False):
        head = ("comptime for" if isinstance(stmt, F.ComptimeForStmt)
                else "for")
        target = stmt.target if isinstance(stmt.target, str) \
            else ex(stmt.target)
        lines = _render_suite(f"{head} {target} in {ex(stmt.iterable)}",
                              stmt.body, indent)
    elif isinstance(stmt, F.WhileStmt):
        lines = _render_suite(f"while {ex(stmt.condition)}", stmt.body, indent)
    else:
        raise MonomorphError(
            f"a specialized variadic body holds a {type(stmt).__name__}, which "
            f"this path cannot write back as source")
    if getattr(stmt, "else_body", None):
        lines += _render_suite("else", stmt.else_body, indent)
    return lines


def _render_expr(expr) -> str:
    """The source of one expression. An operand that is itself an operation is
    parenthesized always: the tree has settled the grouping already."""
    ex = _render_expr

    def operand(node):
        text = ex(node)
        return f"({text})" if isinstance(node, (
            F.BinaryOp, F.UnaryOp, F.TernaryExpr, F.CompareChain)) else text

    if isinstance(expr, F.IdentExpr):
        return expr.name
    if isinstance(expr, F.NoneLiteral):
        return "None"
    if isinstance(expr, F.IntLiteral):
        return str(expr.value)
    if isinstance(expr, F.FloatLiteral):
        return repr(expr.value)
    if isinstance(expr, F.BoolLiteral):
        return "True" if expr.value else "False"
    if isinstance(expr, F.StringLiteral) and not expr.is_interpolated \
            and not expr.is_tstring:
        # The value keeps the source's own escapes, so it goes back as written.
        quote = next((q for q in ('"', "'") if q not in expr.value), '"""')
        if "\n" in expr.value:
            quote = '"""'
        return ("b" if expr.is_bytes else "") + quote + expr.value + quote
    if isinstance(expr, F.DottedLiteral):
        return f".{expr.path}"
    if isinstance(expr, F.MemberExpr):
        return f"{operand(expr.obj)}.{expr.member}"
    if isinstance(expr, F.TupleExpr):
        elems = [ex(e) for e in expr.elements or []]
        return f"({elems[0]},)" if len(elems) == 1 else f"({', '.join(elems)})"
    if isinstance(expr, F.ListExpr):
        return f"[{', '.join(ex(e) for e in expr.elements or [])}]"
    if isinstance(expr, F.CallExpr):
        parts = [f"{a.op}{operand(a.operand)}"
                 if isinstance(a, F.UnaryOp) and a.op in ("*", "**") else ex(a)
                 for a in expr.args or []]
        parts += [f"{kw[0]}={ex(kw[1])}" for kw in expr.kwargs or []]
        return f"{operand(expr.func)}({', '.join(parts)})"
    if isinstance(expr, F.SubscriptExpr) and not expr.attrs:
        names = expr.kw_names or []
        if names:
            elems = expr.index.elements \
                if isinstance(expr.index, F.TupleExpr) else [expr.index]
            index = ", ".join(f"{n}={ex(e)}" if n else ex(e)
                              for n, e in zip(names, elems))
        elif isinstance(expr.index, F.TupleExpr) \
                and len(expr.index.elements or []) > 1:
            index = ", ".join(ex(e) for e in expr.index.elements)
        else:
            index = ex(expr.index)
        return f"{operand(expr.obj)}[{index}]"
    if isinstance(expr, F.SliceExpr):
        bounds = [("" if b is None else ex(b))
                  for b in (expr.start, expr.stop, expr.step)]
        if expr.step is None:
            bounds.pop()
        span = ":".join(bounds)
        return span if expr.obj is None else f"{operand(expr.obj)}[{span}]"
    if isinstance(expr, F.BinaryOp):
        return f"{operand(expr.left)} {expr.op} {operand(expr.right)}"
    if isinstance(expr, F.CompareChain):
        text = operand(expr.operands[0])
        for op, right in zip(expr.ops, expr.operands[1:]):
            text += f" {op} {operand(right)}"
        return text
    if isinstance(expr, F.UnaryOp):
        if expr.op == "^":                      # the transfer `x^`
            return f"{operand(expr.operand)}^"
        gap = " " if expr.op.isalpha() else ""
        return f"{expr.op}{gap}{operand(expr.operand)}"
    if isinstance(expr, F.TernaryExpr):
        return (f"{operand(expr.then_val)} if {operand(expr.condition)} "
                f"else {operand(expr.else_val)}")
    raise MonomorphError(
        f"a specialized variadic body holds a {type(expr).__name__}, which "
        f"this path cannot write back as source")
