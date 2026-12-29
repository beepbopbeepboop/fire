#!/usr/bin/env python3
"""Per-part Done-when probes of the stdlib-dylib
lazy-undefined-references bug. All parts landed 2026-12-12 and this file
passes bare; it is kept as hand-run regression pins.

Each `test_<prefix>_*` here is the Done-when test of one part of that bug.
This file is deliberately NOT a registered gate job: the probes compile
real stdlib modules and build two-module dylibs, so they belong to a
hand run, not to the green regression bucket.

Run one probe:  python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p1_reexport
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p2_imported
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p3_same_arity
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p4_target
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p5_unlowered
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p6_bracketed
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p7_struct
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p8_overload
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p9_generic
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p10_typing
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p11_colorize
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p12_sys
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p13a_lock
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p13_warnings
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p14_inherited
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p15_client
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p16_int_default
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p17_module_handle
                python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p18_builtin_exception
                 python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p19_startup_defaults
                 python3 test_stdlib_dylib_lazy_undefined_refs_probes.py p20_dyn_call
A bare run executes every open probe and is red until they all land.

p1_reexport / p2_suffix compile the real stdlib modules that carry the measured
mismatches (the same per-module `compile_module_to_c` path
`build_stdlib_dylib.py` uses) and assert on the emitted C; they depend on the
shared stdlib tree but never link against it and never run it. p3_dunder is
fully synthetic.
"""

import os
import re
import sys
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from module_loader import STDLIB_PATH, module_name_for_path
import build_stdlib_dylib as b


@lru_cache(maxsize=None)
def _compile_stdlib(rel):
    path = os.path.join(STDLIB_PATH, *rel.split('/'))
    src = open(path).read()
    return b.compile_module_to_c(src, path, module_name_for_path(path),
                                 linkable=False)


def _defs(c):
    """The C symbols that have a BODY in one module's generated C.

    A declaration ends with `;`; a definition's signature line does not. Weak
    one-line stubs (`__attribute__((weak)) int64_t name (...) { ... }`) count:
    they ARE definitions, under whatever name they spell, which is exactly what
    p5 is about.
    """
    out = set()
    for line in c.splitlines():
        s = line.strip()
        if not s or s.startswith(('#', '/*', '//')) or ' (' not in s:
            continue
        if s.endswith(';'):
            continue
        s = re.sub(r'^__attribute__\(\(.*?\)\)\s*', '', s)
        m = re.match(r'[^=]*?\b([A-Za-z_]\w*)\s*\(', s)
        if m:
            out.add(m.group(1))
    return out


def _ref_symbols(c, family):
    """Every occurrence of `family` (a regex with capturing groups intended as
    a whole-symbol pattern) in module C `c`."""
    return set(re.findall(family, c))


def _require_resolved(caller_c, caller_rel, family, definer_c, definer_rel):
    """Every symbol `caller_c` names from `family` must be defined by the
    defining unit — the dylib's contract (CLAUDE.md, `stdlib-dylib`)."""
    refs = _ref_symbols(caller_c, family)
    assert refs, ('probe is stale: %s no longer names %s'
                  % (caller_rel, family))
    defs = {s for s in _defs(definer_c) if re.fullmatch(family, s)}
    missing = sorted(refs - defs)
    assert not missing, (
        '%s references %s but %s defines only %s'
        % (caller_rel, ', '.join(sorted(refs)), definer_rel,
           ', '.join(sorted(defs)) or 'nothing'))


def _unresolved_family(definer_rel, caller_rel, family, workdir, tag):
    """`_std_` references matching `family` that a two-module dylib leaves
    undefined. Empty means the caller resolves the name — either the defining
    unit emits it or the call was inlined away. This is the authoritative
    instrument: it is the same `nm -u` vs `nm -gU` pair the bug was measured
    with, over the same per-module objects `build_stdlib_dylib.build` links."""
    from tools.stdlib_dylib_ratchet import unresolved_stdlib_refs
    mods = [os.path.join(STDLIB_PATH, *r.split('/'))
            for r in (definer_rel, caller_rel)]
    dylib = os.path.join(workdir, tag + '.dylib')
    b.build(mods, dylib, jobs=1)
    return [s for s in unresolved_stdlib_refs(dylib)
            if re.fullmatch(family, s)]




# part 1 (FIXED by `_reexported_defining_qualifier`): a free function
# re-exported through a package `__init__.mojo` is referenced by the defining
# unit's qualifier (`std_memory_memory_...`), never by the re-exporting
# package's (`std_memory___init___...`).
def test_p1_reexport_home_module_is_the_defining_module():
    c = _compile_stdlib('std/memory/maybe_uninit.mojo')
    refs = [l for l in c.splitlines() if 'unsafe_memset_zero' in l]
    assert refs, 'maybe_uninit.mojo emits no unsafe_memset_zero reference; probe is stale'
    assert 'std_memory___init___unsafe_memset_zero' not in c, (
        'caller still qualifies the reference with the re-exporting '
        'package __init__:\n' + '\n'.join(refs))
    # `<qualifier>_<bare-name>`, ONE separator: the defining file's own
    # compile emits `std_memory_memory_unsafe_memset_37bd8e` for its
    # sibling, and a double underscore appears only where the NAME itself
    # starts with one (`..._memory__memcmp_impl_...`). The part-1 doc
    # first spelled this with a second underscore; the compiler has never
    # emitted that spelling, and `nm` on a production dylib agrees
    # (`_std_memory_memory_unsafe_memset_37bd8e`, single).
    assert re.search(r'std_memory_memory_unsafe_memset_zero', c), (
        'caller does not reference the defining module '
        '(std/memory/memory.mojo):\n' + '\n'.join(refs))


# The rest of the part-1 acceptance list, measured through the real
# package-`__init__` re-export shape: one caller module per name from the
# parent doc's qualifier group. Each reference must carry the DEFINING
# module's qualifier, never the re-exporting package `__init__`'s.
_P1_REEXPORT_GROUP = (
    ('std/testing/assert_aborts.mojo', 'sleep',
     'std/time/time.mojo', 'std_time'),
    ('std/testing/prop/random.mojo', 'seed',
     'std/random/random.mojo', 'std_random'),
    # NOTE: `std/itertools/itertools.mojo`'s `forget_deinit` was here until
    # 2026-12-12. Its only call site is inside the generic `_flatten`,
    # whose body no TU instantiates in the defining module: `_ProductN`
    # `__next__` (the only `_flatten` caller) is rewritten to a direct
    # tuple flatten (`elab_intu.rewrite_product_next_templates` for the
    # template, `_rewrite_product_next_stmts` for an instantiation), so
    # the module C legitimately contains neither `_flatten` nor
    # `forget_deinit` any more. `forget_deinit`'s defining-module
    # qualifier is still pinned by p9 below (`_std_memory_memory_
    # forget_deinit_9f63a2` resolves in a two-module dylib).
    ('std/pathlib/path.mojo', 'listdir',
     'std/os/os.mojo', 'std_os'),
    ('std/os/path/path.mojo', 'getpwnam',
     'std/pwd/pwd.mojo', 'std_pwd'),
    ('std/os/path/path.mojo', 'getpwuid',
     'std/pwd/pwd.mojo', 'std_pwd'),
)


def test_p1_reexport_direct_import_and_unknown_name_unchanged():
    # A DIRECT import already names the defining module: the re-export walk
    # must leave its qualifier exactly as it was (`_home == module`).
    direct = b.compile_module_to_c(
        'from std.memory.memory import unsafe_memset_zero\n'
        '\n'
        'def f(p: Int) -> Int:\n'
        '    unsafe_memset_zero(p, 1)\n'
        '    return 0\n',
        'p1_direct_import.mojo', 'p1_direct_import', linkable=False)
    assert 'std_memory_memory_unsafe_memset_zero' in direct, (
        'a direct import lost its defining-module qualifier:\n'
        + '\n'.join(l for l in direct.splitlines()
                    if 'unsafe_memset_zero' in l))

    # A name NO reachable module defines: `_find_symbol_home_module`'s
    # honest None keeps today's behaviour — the importing module's own
    # qualifier (here it is not even mangleable) and NO invented home.
    unknown = b.compile_module_to_c(
        'from std.memory import not_a_real_symbol_zz9\n'
        '\n'
        'def f() -> Int:\n'
        '    return not_a_real_symbol_zz9()\n',
        'p1_unknown_symbol.mojo', 'p1_unknown_symbol', linkable=False)
    assert 'std_memory_memory_not_a_real_symbol_zz9' not in unknown, (
        'the re-export walk invented a defining home for a name nothing '
        'defines:\n' + '\n'.join(
            l for l in unknown.splitlines()
            if 'not_a_real_symbol_zz9' in l))


def test_p1_reexport_group_callers_name_the_defining_module():
    for caller_rel, name, definer_rel, package in _P1_REEXPORT_GROUP:
        c = _compile_stdlib(caller_rel)
        refs = [l for l in c.splitlines() if name in l]
        assert refs, '%s emits no %s reference; probe is stale' % (
            caller_rel, name)
        # The package `__init__`'s qualifier, whatever `module_name_for_path`
        # derives for it: the package path is `<package>/__init__.mojo`, so
        # its qualifier is `<package>___init__`.
        bad = package + '___init___' + name
        assert bad not in c, (
            '%s still qualifies %s with the re-exporting package: %s'
            % (caller_rel, name, bad))
        definer = module_name_for_path(
            os.path.join(STDLIB_PATH, *definer_rel.split('/')))
        good = definer + '_' + name
        assert re.search(re.escape(good), c), (
            '%s does not reference the defining module %s (%s):\n%s'
            % (caller_rel, definer_rel, good, '\n'.join(refs)))


# part 2 (fixed): the overload suffix a reference to an IMPORTED free function
# carries is the suffix of the DEFINING unit's signature. `std.collections.string.string`
# calls `parsing_floats._atof`; before the fix the call emitted
# `...__atof_55072c` (param `int64_t *`) while the defining unit emitted
# `...__atof_d719e0` (param `char *`) — an undefined reference at link time.
_ATOF_FAMILY = (
    r'(?<![A-Za-z0-9_])'
    r'std_collections_string__parsing_numbers_parsing_floats__atof_[0-9a-f]+'
)


def _atof_symbols(c):
    return [m for l in c.splitlines() if '__atof_' in l
            for m in re.findall(_ATOF_FAMILY, l)]


def test_p2_imported_suffix_matches_the_defining_unit():
    def_c = _compile_stdlib('std/collections/string/_parsing_numbers/parsing_floats.mojo')
    call_c = _compile_stdlib('std/collections/string/string.mojo')
    # The definition is the one symbol occurrence not spelled with a trailing
    # forward-declaration `;`.
    def_lines = [l for l in def_c.splitlines() if '__atof_' in l]
    def_defs = [l for l in def_lines if not l.rstrip().endswith(';')]
    def_syms = {s for l in def_defs for s in re.findall(_ATOF_FAMILY, l)}
    assert len(def_syms) == 1, (
        'parsing_floats.mojo emits an unexpected set of _atof definitions: '
        + repr(def_lines))
    call_syms = set(_atof_symbols(call_c))
    assert call_syms, (
        'string.mojo emits no _atof reference; probe is stale')
    assert call_syms == def_syms, (
        'string.mojo references %s but the defining unit emits %s'
        % (sorted(call_syms), sorted(def_syms)))


# part 3 (the bare-dunder group, landed 2026-11-14):
# a struct method dunder with two same-arity overloads is never referenced
# bare (no overload id); the call site names one concrete overload — for
# `p[0]`, the Int one.
P3_PAIR_SRC = (
    'struct Pair:\n'
    '    var a: Int\n'
    '    var b: Int\n'
    '    def __getitem__(self, i: Int) -> Int:\n'
    '        return i + 100\n'
    '    def __getitem__(self, s: String) -> Int:\n'
    '        return s.length + 100\n'
    '\n'
    'def f(p: Pair) -> Int:\n'
    '    return p[0]\n'
)


def test_p3_same_arity_dunder_names_one_overload():
    c = b.compile_module_to_c(P3_PAIR_SRC, 'p3_pair.mojo', 'p3_pair',
                              linkable=False)
    assert not re.search(r'pair_Pair___getitem__ \(', c), (
        'call site or extern still names the bare (un-suffixed) dunder:\n'
        + '\n'.join(l for l in c.splitlines() if 'getitem' in l))
    m_int = re.search(
        r'(\w*pair_Pair___getitem___[0-9a-f]+) \(Pair \* self, int64_t i\)', c)
    assert m_int is not None, (
        'no Int-overload definition of Pair.__getitem__:\n'
        + '\n'.join(l for l in c.splitlines() if 'getitem' in l))
    int_overload = m_int.group(1)
    m_call = re.search(r'= (\w*pair_Pair___getitem___[0-9a-f]+) \(', c)
    assert m_call is not None, (
        'no __getitem__ call site:\n'
        + '\n'.join(l for l in c.splitlines() if 'getitem' in l))
    assert m_call.group(1) == int_overload, (
        'p[0] dispatched to %s, but the Int overload is %s'
        % (m_call.group(1), int_overload))


# part 4 (open): a macOS compile of `std/os/path/path.mojo` references all
# three platforms' `_lstat`/`_stat` bodies. Only `std/os/_macos.mojo` is built
# on macOS (`build_stdlib_dylib._excluded_platform`), so the four linux
# references can never be defined in a macOS dylib.
def test_p4_target_conditional_bodies_are_the_host_only():
    c = _compile_stdlib('std/os/path/path.mojo')
    others = sorted(set(re.findall(
        r'std_os__(?:linux_aarch64|linux_x86)__\w+', c)))
    assert not others, (
        'a macOS compile of std/os/path/path.mojo still references another '
        "target's bodies (not built into a macOS dylib):\n  "
        + '\n  '.join(others))
    defs = _defs(_compile_stdlib('std/os/_macos.mojo'))
    for want in ('std_os__macos__lstat_d719e0', 'std_os__macos__stat_d719e0'):
        assert want in defs, (
            'the host branch is missing: std/os/_macos.mojo does not define '
            + want)


# part 5 (landed): a function whose body this compiler cannot lower used to
# be dropped with no definition, and the call site then emitted a BARE weak
# stub; every caller elsewhere uses `std_<module>_<name>`.
#
# Two root causes, both name-vs-node conflation:
#  * a module that declares a PLAIN function beside a same-named GENERIC
#    template (`std/sys/info.mojo`'s `is_apple_gpu()` /
#    `is_apple_gpu[subarch: StaticString]()`) had the plain sibling dropped
#    by both the top-level duplicate-def pass (it looked like half of an
#    overload pair) and the generic-template strip (which filtered by NAME).
#  * an unknown struct method call emitted a declaration-only extern, so the
#    caller named a symbol nothing in the program defined
#    (`std_python_python.mojo`'s `CPython.as_imm`, a `Pointer` method the
#    lowering attributed to the boxed `CPython *` receiver).
# `emit_methods._lsmc_autostub` now emits a weak `unavailable in compiled
# mode` DEFINITION at that call site, so the dylib resolves it; the
# `Pointer.as_imm` instance specifically now lowers as a pass-through
# (`_lower_pointer_method`), so no symbol is referenced at all.
def test_p5_unlowered_bodies_are_defined_under_the_caller_name():
    info = _defs(_compile_stdlib('std/sys/info.mojo'))
    want = ('std_sys_info_is_apple_gpu', 'std_sys_info_is_nvidia_gpu',
            'std_sys_info_is_amd_gpu')
    missing = [n for n in want if n not in info]
    assert not missing, (
        'std/sys/info.mojo has no definition for %s; its own calls emit a '
        'bare-name stub that no cross-module caller can resolve'
        % ', '.join(missing))

    # The synthetic shape, independent of stdlib drift: a plain def beside a
    # same-named generic template keeps a REAL definition under its qualified
    # symbol, and a call to it names that definition (not a bare stub).
    synth = ('def pick(x: Int) -> Int:\n'
             '    return x + 1\n'
             '\n'
             '\n'
             'def pick[T: Int]() -> Int:\n'
             '    return T\n'
             '\n'
             '\n'
             'def use(x: Int) -> Int:\n'
             '    return pick(x)\n')
    sc = b.compile_module_to_c(synth, 'p5_sibling.mojo', 'p5_sibling',
                               linkable=False)
    sdefs = {s for s in _defs(sc) if s.startswith('p5_sibling_pick')}
    assert sdefs, (
        'the PLAIN def beside a same-named generic template got no '
        'definition:\n' + '\n'.join(
            l for l in sc.splitlines() if 'pick' in l))
    calls = set(re.findall(r'= (p5_sibling_pick\w*) \(', sc))
    assert calls and calls <= sdefs, (
        'the call site must name the definition %s, not a bare stub; got %s'
        % (sorted(sdefs), sorted(calls) or 'none'))

    # The method case. `CPython.as_imm` does not exist in
    # std/python/_cpython.mojo (the source chain is
    # `Pointer(to=...).as_imm()`); the undefined reference lived in
    # std/python/python.mojo's own C. Two shapes now resolve it, and the
    # probe accepts either: a weak definition THERE under the same
    # `std_python__cpython_CPython_as_imm` name the call site spells
    # (`_lsmc_autostub`, below), OR no reference at all because
    # `Pointer.as_imm` lowers as the pass-through it is
    # (`emit_methods._lower_pointer_method`'s identity list — measured
    # 2026-12-12: the module C carries `as_imm: pass-through` and never
    # names the symbol). What must never return is the third shape: a
    # reference with no definition. Check the shape first, then the
    # authoritative two-module dylib (`nm -u` vs `nm -gU`) that carried
    # the unresolved symbol.
    caller = _compile_stdlib('std/python/python.mojo')
    if 'std_python__cpython_CPython_as_imm' in caller:
        assert 'std_python__cpython_CPython_as_imm' in _defs(caller), (
            'std/python/python.mojo still only REFERENCES '
            'std_python__cpython_CPython_as_imm with no body in its own C')
    else:
        assert 'as_imm: pass-through' in caller, (
            'std/python/python.mojo names no CPython_as_imm symbol and '
            'shows no Pointer.as_imm pass-through lowering; probe is stale')
    import tempfile
    with tempfile.TemporaryDirectory(prefix='p5_method_') as wd:
        still = _unresolved_family(
            'std/python/_cpython.mojo', 'std/python/python.mojo',
            r'_std_python__cpython_CPython_as_imm', wd, 'p5_method')
        assert not still, (
            'the two-module dylib still leaves %s undefined'
            % ', '.join(still))


# part 5, synthetic (the `_flatten` template): a `_ProductN` defined in the
# TU being compiled emits its `__next__` template in that TU, and the
# template's `rebind_var[..](_flatten(next(self._inner)))` return used to
# reach the C as a call to the bare `_flatten` weak stub (returning 0).
# `elab_intu.rewrite_product_next_templates` rewrites exactly that return
# on the AST — the same helper `_materialize` applies to an instantiation
# another TU materializes — and must not touch any other shape. This pins
# the helper directly, without compiling the itertools closure.
def test_p5_unlowered_product_template_flatten_rewrite():
    from fire_compiler import Parser, py_tokenize
    import mojo.backend_gimple.elab_intu as ei

    def body_of(src, struct_name):
        stmts = Parser(py_tokenize(src)).parse_module()
        ei.rewrite_product_next_templates(stmts)
        for s in stmts:
            if getattr(s, 'name', None) == struct_name:
                return s.methods[0].body
        raise AssertionError('no struct %s in synthetic source' % struct_name)

    tmpl = ("struct _Product3[A: Int, B: Int, C: Int]:\n"
            "    var _inner: Int\n"
            "    def __next__(mut self) raises StopIteration -> Int:\n"
            "        return rebind_var[Self.Element](_flatten(next(self._inner)))\n")
    body = body_of(tmpl, '_Product3')
    assert [type(s).__name__ for s in body] == [
        'VarDecl', 'VarDecl', 'ReturnStmt'], body
    assert '_flatten' not in repr(body), (
        'the _Product3 template still calls _flatten after the rewrite')
    _ret = body[2].value
    _slots = [(e.obj.name, e.index.value) for e in _ret.elements]
    assert _slots == [('_r', 0), ('_m', 0), ('_m', 1)], (
        'the rewrite must return head plus the tail slots: %r' % (_slots,))

    # Arity/name guard: a `_Product2` (name disagrees with its 2 type
    # params) and an unrelated struct keep their body exactly.
    other = ("struct _Product2[A: Int, B: Int]:\n"
             "    var _inner: Int\n"
             "    def __next__(mut self) raises StopIteration -> Int:\n"
             "        return rebind_var[Self.Element](_flatten(next(self._inner)))\n")
    body2 = body_of(other, '_Product2')
    assert len(body2) == 1 and '_flatten' in repr(body2), (
        'a non-3/4-arity _Product must not be rewritten: %r' % (body2,))


# part 6 (open): a BRACKETED `StringSlice[...]`/`Span[...]` parameter lowers to
# `Span *` in the defining unit, but the text-scan import signature maps every
# `Span`/`StringSlice` to `char *` (module_loader.py, `_imported_type_ctype`).
# The suffixes disagree, so the caller names a symbol nothing emits.
def test_p6_bracketed_slice_params_use_the_definers_suffix():
    span = _compile_stdlib('std/collections/string/string_span.mojo')
    unicode_ = _compile_stdlib('std/collections/string/_unicode.mojo')
    utf8 = _compile_stdlib('std/collections/string/_utf8.mojo')
    debug = _compile_stdlib('std/builtin/debug_assert.mojo')
    for name in ('is_lowercase', 'is_uppercase', 'to_lowercase',
                 'to_uppercase'):
        _require_resolved(
            span, 'std/collections/string/string_span.mojo',
            r'std_collections_string__unicode_%s_[0-9a-f]{6}\b' % name,
            unicode_, 'std/collections/string/_unicode.mojo')
    _require_resolved(
        span, 'std/collections/string/string_span.mojo',
        r'std_collections_string__utf8__count_utf8_continuation_bytes_[0-9a-f]{6}\b',
        utf8, 'std/collections/string/_utf8.mojo')
    # The amdgpu half: debug_assert calls `printf_append_string_n` only inside
    # `elif is_amd_gpu():`, a target predicate that folds to False on a host
    # build (part 4), so the macOS host emits no reference to it at all. The
    # old assertion expected a reference that the correct host lowering does
    # not produce; what must hold on the host is that no amdgpu-target symbol
    # is referenced, so a missed fold shows up here.
    assert not _ref_symbols(debug, r'std_sys__amdgpu_\w+'), (
        'debug_assert.mojo references an amdgpu-target symbol on a host build: '
        'the is_amd_gpu() branch was not folded away')


# part 7 (closed): a parameter typed with a struct private to the defining
# module is seen by the text scan as `int64_t`, while the defining unit emits
# `_RunOptions *`; the importer must hash the definer's list. `benchmark._run_impl` is the measured
# case (bencher.mojo calls it).
def test_p7_struct_param_and_return_use_the_definers_suffix():
    _require_resolved(
        _compile_stdlib('std/benchmark/bencher.mojo'),
        'std/benchmark/bencher.mojo',
        r'std_benchmark_benchmark__run_impl_[0-9a-f]{6}\b',
        _compile_stdlib('std/benchmark/benchmark.mojo'),
        'std/benchmark/benchmark.mojo')


# part 7, synthetic (seconds, not minutes): the same shape without compiling
# the benchmark closure. A struct private to the defining module is `Name *` in
# the definition, so the importer's reference must hash the same suffix. The
# importer still DECLARES the extern with the opaque `int64_t` word (it has no
# `Name` typedef, and typing the extern would make it lower `.field` on the
# result as a typed `->` against a struct it never defines).
def test_p7_synthetic_private_struct_matches_definition_suffix():
    import tempfile
    definer = ('struct _Opts[T: Int]:\n    var n: Int\n\n\n'
               'struct Report:\n    var k: Int\n\n'
               '    def __init__(out self):\n        self.k = 0\n\n\n'
               'def _impl(o: _Opts) raises -> Report:\n    return Report()\n')
    caller = ('from p7s_def import _impl, _Opts\n\n\n'
              'def pub(n: Int) raises:\n    _ = _impl(_Opts[1](n))\n')
    with tempfile.TemporaryDirectory(prefix='p7_syn_') as wd:
        out = {}
        for name, src in (('p7s_def', definer), ('p7s_use', caller)):
            path = os.path.join(wd, name + '.mojo')
            with open(path, 'w') as f:
                f.write(src)
            out[name] = b.compile_module_to_c(src, path, name, linkable=False)
    fam = r'p7s_def__impl_[0-9a-f]{6}\b'
    _require_resolved(out['p7s_use'], 'p7s_use.mojo', fam,
                      out['p7s_def'], 'p7s_def.mojo')
    use = out['p7s_use']
    m = re.search(r'extern [^;\n]*(p7s_def__impl_[0-9a-f]{6})\b[^;\n]*;', use)
    assert m, 'the importer must declare the extern'
    assert 'struct _Opts' not in m.group(0) and '_Opts *' not in m.group(0), (
        'the extern must stay opaque, not name the private struct: ' + m.group(0))
    assert not re.search(r'typedef struct _Opts _Opts;', use), (
        'a typedef of the private struct collides with a constructor stub of the same name')


# part 8 (open): two same-name free functions in one module are not registered
# as overloads of each other: neither gets a definition, and the call becomes a
# bare `(void)` weak stub named without its module qualifier or suffix.
# Measured callers: bit/mask.splat, memory._free, memory.unsafe_memset_zero,
# string/_parsing_numbers/parsing_integers.to_integer.
def test_p8_overload_same_name_free_functions_get_their_own_symbols():
    src = ('def pick(x: Int) -> Int:\n'
           '    return x + 1\n'
           '\n'
           '\n'
           'def pick(x: Bool) -> Int:\n'
           '    return 1 if x else 0\n'
           '\n'
           '\n'
           'def use(x: Int) -> Int:\n'
           '    return pick(x)\n')
    c = b.compile_module_to_c(src, 'p8_pick.mojo', 'p8_pick',
                              linkable=False)
    defs = {s for s in _defs(c) if re.fullmatch(r'p8_pick_pick_[0-9a-f]{6}\b', s)}
    assert len(defs) == 2, (
        'a module with two same-name free functions must define both '
        'overloads; got %s' % (sorted(defs) or 'no definition at all'))
    calls = set(re.findall(r'= (p8_pick_pick_[0-9a-f]{6}) \(', c))
    assert calls and calls <= defs, (
        'the call site must name one of the two definitions (%s), not the bare '
        'stub; got %s' % (sorted(defs), sorted(calls) or 'no resolved call'))
    # The real callers: each two-module dylib must leave no `_std_` reference
    # in its family undefined. A fix that inlines the call at the call site is
    # equally acceptable, and also leaves nothing undefined.
    import tempfile
    cases = (
        ('std/bit/mask.mojo', 'std/collections/string/string_span.mojo',
         r'_std_bit_mask_splat(?:_[0-9a-f]{6})?'),
        ('std/memory/memory.mojo', 'std/memory/pointer.mojo',
         r'_std_memory_memory__free(?:_[0-9a-f]{6})?'),
        ('std/memory/memory.mojo', 'std/memory/maybe_uninit.mojo',
         r'_std_memory_memory_unsafe_memset_zero(?:_[0-9a-f]{6})?'),
        ('std/collections/string/_parsing_numbers/parsing_integers.mojo',
         'std/collections/string/_parsing_numbers/parsing_floats.mojo',
         r'_std_collections_string__parsing_numbers_parsing_integers_to_integer_[0-9a-f]{6}'),
    )
    with tempfile.TemporaryDirectory(prefix='p8_overload_') as wd:
        for i, (definer, caller, family) in enumerate(cases):
            still = _unresolved_family(definer, caller, family, wd, 'p8_%d' % i)
            assert not still, (
                '%s leaves %s undefined; %s defines no symbol the caller can '
                'resolve' % (caller, ', '.join(still), definer))


# part 10 (fixed 2026-12-13; the stdlib-dylib `_typing_Literal`
# flat-namespace load abort): `typing.Literal[...]` in VALUE position (the
# PEP 695 `type BackgroundStyle = Literal["dark", "light"]` in CPython
# Lib/_colorize.py, a monolithic-dylib member since ffedede62) lowered
# the imported name as a callable value, registering `typing_Literal`
# in `_funcptr_builtins_needed`. The emitted
# `static void * _funcptr_typing_Literal = (void *)typing_Literal;` is
# a data relocation against a symbol no dylib TU defines (typing is
# not a dylib member), which aborted EVERY binary linked to the dylib
# at load (`dyld: symbol not found in flat namespace '_typing_Literal'`).
# `_lower_subscript` now answers a typing-home `Literal[...]` with the
# inert placeholder word WITHOUT lowering the object, so no extern and
# no funcptr static is emitted. Removing that abort unmasked the next
# load-time defect in the same TU: `_colorize`'s top-level
# `ANSIColors.__dict__.items()` iteration raised AttributeError inside
# the module-init constructor (no classattr reader arm answered
# "__dict__"); `_gmp_class_attr_reader_arms` now emits a per-struct
# `__dict__` arm from the class-body attribute words -- and the arms
# still could not answer, because the Mach-O aggregator runs a
# module's toplevel ctor BEFORE its register-classes /
# register-reader ctors, so the ctor body now registers both first
# (`_gmp_emit_toplevel_function`, the str-pool precedent) and
# `_class_lookup` consults readers before the missing-record bail.
# The probe
# compiles the real locus --
# host _colorize.py through the same per-module path the dylib build
# uses -- and asserts the symbol is gone while the alias global stays.
def test_p10_typing_literal_subscript_emits_no_undefined_funcptr():
    import sysconfig
    path = os.path.join(sysconfig.get_path('stdlib'), '_colorize.py')
    if not os.path.exists(path):
        return  # host Lib without _colorize: nothing to pin here
    src = open(path).read()
    assert 'Literal[' in src, 'probe is stale: host _colorize.py spells no Literal[...] subscript'
    c = b.compile_module_to_c(src, path, '_colorize', linkable=False)
    assert '__colorize_globals.BackgroundStyle' in c, (
        'the type-alias global vanished from _colorize C; probe is stale')
    assert 'typing_Literal' not in c, (
        '_colorize C still names typing_Literal (extern/funcptr data '
        'relocation against a symbol no dylib TU defines):\n'
        + '\n'.join(l for l in c.splitlines() if 'typing_Literal' in l))
    # The load-time successor defect the dyld abort was masking:
    # `_colorize`'s top level iterates `ANSIColors.__dict__.items()`,
    # which reached `mojo_class_getattr` with no reader arm matching
    # "__dict__" and raised AttributeError inside the module-init
    # constructor -- every dylib-linked binary still died at load.
    # The classattr reader now answers "__dict__" per struct from its
    # class-body attribute words (`_gmp_class_attr_reader_arms`).
    assert '!strcmp(name, "__dict__")' in c, (
        '_colorize C has no __dict__ classattr-reader arm:\n'
        + '\n'.join(l for l in c.splitlines() if '__dict__' in l)[:2000])
    assert 'mojo_dict_set_str(_cd, "RESET", _classattr_ANSIColors__RESET)' in c, (
        'the ANSIColors __dict__ arm does not carry its string class '
        'attributes as strings:\n'
        + '\n'.join(l for l in c.splitlines()
                    if 'mojo_dict_set_str(_cd, "RESET"' in l)[:2000])
    # And the registrations must RUN before the top level: the Mach-O
    # aggregator calls `<mod>_toplevel_ctor` before the
    # register-classes / register-reader constructors (measured on
    # _colorize.o), so the ctor body itself registers both first
    # (the str-pool precedent in `_gmp_emit_toplevel_function`).
    _ctor_at = c.find('__colorize_toplevel_ctor (void)')
    assert _ctor_at > 0, 'no _colorize toplevel ctor in generated C'
    _ctor_body = c[_ctor_at:_ctor_at + 600]
    assert '__mojo_register_classes__colorize ();' in _ctor_body, _ctor_body
    assert '__mojo_register_classattr_reader__colorize ();' in _ctor_body, _ctor_body
    assert (_ctor_body.index('__mojo_register_classes__colorize ();')
            < _ctor_body.index('__colorize_toplevel ();')), _ctor_body
    # The load-time successor the `__dict__` fix unmasked (a20n91):
    # `_colorize`'s top level constructs `Theme()` and then
    # `default_theme.no_colors()`, whose `ThemeSection.no_colors` reads
    # `cls.__dataclass_fields__` -- reaching `_mojo_dispatch_getattr` on
    # the class-tag word and raising `AttributeError:
    # __dataclass_fields__` inside `__colorize_toplevel` (every
    # dylib-linked binary still died at load). CPython's `@dataclass`
    # installs the field-name mapping as a class attribute; the emitter
    # now builds it per decorated struct (`_mojo_dataclass_fields_<S>`,
    # cached singleton), seeds the minted instance slot in `_init_<S>`,
    # answers erased instance reads in `_mojo_getattr_<S>`, and inlines
    # the same setters in the classattr reader for class/cls reads.
    assert '_mojo_dataclass_fields_Argparse (void)' in c, (
        '_colorize C has no __dataclass_fields__ builder for Argparse:\n'
        + '\n'.join(l for l in c.splitlines()
                     if '__dataclass_fields__' in l)[:2000])
    _b_at = c.find('_mojo_dataclass_fields_Argparse (void)')
    _b_body = c[_b_at:c.find('\n}\n', _b_at)]
    assert 'mojo_dict_set_str(_dcf, "usage", "usage")' in _b_body, _b_body[:800]
    assert 'mojo_dict_set_str(_dcf, "reset", "reset")' in _b_body, _b_body[:800]
    assert '_name_to_value' not in _b_body, (
        'the non-dataclass base field leaked into the dataclass-fields '
        'dict:\n' + _b_body[:800])
    assert ('_p->__dataclass_fields__ = (int64_t)(intptr_t)'
            '_mojo_dataclass_fields_Argparse();') in c, (
        '_init_Argparse does not seed the __dataclass_fields__ slot:\n'
        + '\n'.join(l for l in c.splitlines()
                     if '_mojo_dataclass_fields_Argparse' in l)[:2000])
    assert '!strcmp(name, "__dataclass_fields__")' in c, (
        '_colorize C has no __dataclass_fields__ classattr-reader arm\n'
        '(the cls.__dataclass_fields__ load path):\n'
        + '\n'.join(l for l in c.splitlines()
                     if '__dataclass_fields__' in l)[:2000])
    # Past the fields read, `ThemeSection.no_colors` constructs through
    # the class VALUE: `return cls(**color_state)`. The callee word is
    # the bare type tag, which `mojo_dyn_call` used to call as a function
    # pointer (signal addr == tag). Each decorated struct now registers
    # a tag builder (`_mojo_dc_construct_<S>`, defaults from `_alloc_<S>`
    # plus positional/keyword field stores) that `mojo_dyn_call`
    # consults for tag-range words before the fnptr dispatch.
    assert '_mojo_dc_construct_Argparse (MojoList *_args, MojoDict *_kw)' in c, (
        '_colorize C has no dc-construct builder for Argparse:\n'
        + '\n'.join(l for l in c.splitlines()
                     if '_dc_construct' in l)[:2000])
    assert ('mojo_register_dc_construct ((int64_t)' in c
            and '_mojo_dc_construct_Argparse' in c), (
        'the dc-construct registration for Argparse is missing:\n'
        + '\n'.join(l for l in c.splitlines()
                     if 'dc_construct' in l)[:2000])


# part 11 (the stdlib-dylib `_typing_Literal` bug's remainder, adapted to
# master's mechanism): removing the dyld abort exposed `_colorize`'s
# dataclasses: `@dataclass` sets `__dataclass_fields__` (a dict of the
# class's fields) on the class, but the compiled path never synthesized
# it, so `Theme.no_colors()` -> `Argparse.no_colors()` reading
# `cls.__dataclass_fields__` raised `AttributeError:
# __dataclass_fields__` inside `_colorize`'s top level -- every
# dylib-linked binary still died at load, one defect deeper. All three
# read paths must now answer a dict of the DATACLASS fields (CPython
# membership: declared by the dataclass or a dataclass base, init=False
# included; a plain base's annotated slots such as ThemeSection's
# `_name_to_value` are NOT dataclass fields):
#   * class reads (`Argparse.__dataclass_fields__` and an untyped
#     `cls` word) through the classattr reader arm;
#   * instance reads through an untyped word through
#     `_mojo_getattr_<S>`;
#   * typed instance reads (`self.__dataclass_fields__` in
#     ThemeSection.__post_init__), which lower to the struct slot
#     `_colorize` inherits from the plain base, through `_init_<S>`
#     seeding that slot with the shared dict.
# Clearing the AttributeError unmasked the very next step in the same
# `no_colors` bodies: `return cls(**color_state)`, a call on the bare
# class tag word, which the fnptr/dyn call helpers jumped to as if it
# were a function pointer (PC = Argparse's tag).
#
# Adaptation (a20n376, against the landed branch pin): master's
# mechanism supersedes the branch's spellings, so this pin asserts
# master's shapes instead of `_construct_<S>` /
# `mojo_register_struct_construct` /
# `__mojo_register_struct_constructs__<mod>` and the absence of the
# instance slot arm. On master each decorated struct registers
# `_mojo_dc_construct_<S>` (which calls `_alloc_<S>` -> `_init_<S>`, so
# the inherited slot is seeded and its presence bit set) through a
# per-struct `__attribute__((constructor))` registration function
# (`mojo_register_dc_construct`), and `_mojo_getattr_<S>` keeps a
# presence-guarded slot arm FIRST, then the unconditional builder arm
# answering reads on instances that never went through `_init`. The
# p10 pin above already covers the builder dict, the `_init` seeding
# and the loose registration; this pin adds the instance-dispatch
# builder arm, the dc-construct body's fieldwise stores and its
# exclusion of the plain-base slot, the load-time constructor
# registration, and a plain dataclass with no inherited slot.
# Values are the field-name strings -- the same representation
# `dataclasses.fields()` answers in this backend (see emit_methods).
def test_p11_colorize_dataclass_fields_answer_on_all_read_paths():
    import sysconfig
    path = os.path.join(sysconfig.get_path('stdlib'), '_colorize.py')
    if not os.path.exists(path):
        return  # host Lib without _colorize: nothing to pin here
    src = open(path).read()
    c = b.compile_module_to_c(src, path, '_colorize', linkable=False)
    # The classattr reader arm (named-class and class-word reads).
    assert '!strcmp(name, "__dataclass_fields__")' in c, (
        '_colorize C has no __dataclass_fields__ classattr-reader arm')
    assert 'mojo_dict_set_str(_cd, "usage", "usage")' in c, (
        'the __dataclass_fields__ dict does not carry Argparse.usage')
    assert 'mojo_dict_set_str(_cd, "_name_to_value"' not in c, (
        '__dataclass_fields__ wrongly includes _name_to_value, a plain '
        '(non-dataclass) base slot CPython does not count as a field')
    # The instance dispatch answer. LiveProfiler stands in for Argparse
    # here: in a per-module compile the reflection helpers are
    # needed-only, and LiveProfiler (built at top level as
    # `LiveProfilerLight`) is the section that gets one -- Argparse
    # instances are built only through Theme's default_factory, so this
    # TU emits no `_mojo_getattr_Argparse` at all (pre-existing gating).
    # Master's arm order: the presence-guarded slot arm (seeded by
    # `_init_<S>`) answers first; the unconditional builder arm answers
    # an instance that never went through `_init`, so neither arm alone
    # is sufficient -- pin both spellings.
    _get_at = c.find('static int64_t _mojo_getattr_LiveProfiler (')
    assert _get_at > 0, 'no _mojo_getattr_LiveProfiler in generated C'
    _get_body = c[_get_at:c.find('\nstatic void _mojo_setattr_LiveProfiler', _get_at)]
    assert ('if (strcmp(attr, "__dataclass_fields__") == 0) '
            'return (int64_t)(intptr_t)_mojo_dataclass_fields_LiveProfiler();'
            in _get_body), (
        '_mojo_getattr_LiveProfiler has no unconditional '
        '__dataclass_fields__ builder arm for an instance not built '
        'via _init/_alloc:\n' + _get_body[:2000])
    _slot_lines = [l for l in _get_body.splitlines()
                   if 'return (int64_t)obj->__dataclass_fields__;' in l]
    assert _slot_lines and '__mojo_present' in _slot_lines[0], (
        '_mojo_getattr_LiveProfiler lost its presence-guarded slot arm '
        '(the typed/_init-seeded read path):\n' + _get_body[:2000])
    # The typed instance answer: _init_<S> seeds the inherited slot.
    # (Also pinned by p10; restated as this part's third read path.)
    _init_at = c.find('static void _init_Argparse (')
    assert _init_at > 0, 'no _init_Argparse in generated C'
    _init_body = c[_init_at:c.find('\n}\n', _init_at)]
    assert '_p->__dataclass_fields__ = ' in _init_body, _init_body[:2000]
    # The dynamic-construction answer: `_mojo_dc_construct_<S>`
    # allocates through `_alloc_<S>` (hence `_init_<S>`, which seeds
    # the slot above) and fieldwise-assigns from the keyword dict /
    # positional list. It is registered by tag from a per-struct
    # load-time constructor (`_mojo_reg_dc_construct_<S>`), which runs
    # before main regardless of toplevel-ctor order -- master's
    # replacement for the branch's explicit toplevel registration.
    _con_at = c.find('_mojo_dc_construct_Argparse (MojoList *_args, MojoDict *_kw)')
    assert _con_at > 0, 'no _mojo_dc_construct_Argparse in generated C'
    _con_body = c[_con_at:c.find('\n}\n', _con_at)]
    assert '_alloc_Argparse ()' in _con_body, (
        '_mojo_dc_construct_Argparse does not allocate via '
        '_alloc_Argparse (the _init-seeded path):\n' + _con_body[:2000])
    assert 'mojo_dict_contains(_kw, "usage")' in _con_body, _con_body[:2000]
    assert '_p->usage = (char *)(intptr_t)mojo_dict_get_int(_kw, "usage")' in _con_body, (
        _con_body[:2000])
    assert '_p->_name_to_value' not in _con_body, (
        '_mojo_dc_construct_Argparse assigns the plain-base slot '
        'CPython\'s dataclass __init__ never takes:\n' + _con_body[:2000])
    assert re.search(
        r'_mojo_reg_dc_construct_Argparse \(void\) \{ '
        r'mojo_register_dc_construct \(\(int64_t\)\d+, '
        r'\(void \*\)_mojo_dc_construct_Argparse\); \}', c), (
        'no load-time dc-construct registration for Argparse:\n'
        + '\n'.join(l for l in c.splitlines()
                    if 'dc_construct_Argparse' in l)[:2000])
    # A plain dataclass (no inherited slot at all) answers through the
    # same synthesized arms.
    import tempfile
    _src = ('from dataclasses import dataclass\n'
            '\n'
            '@dataclass(frozen=True)\n'
            'class P11:\n'
            '    x: int = 1\n'
            '    y: str = "a"\n'
            '\n'
            'def probe11() -> int:\n'
            '    return len(P11.__dataclass_fields__)\n')
    with tempfile.TemporaryDirectory(prefix='p11_dcfields_') as wd:
        _path = os.path.join(wd, 'probe11.py')
        open(_path, 'w').write(_src)
        _c2 = b.compile_module_to_c(_src, _path, 'probe11', linkable=False)
    assert '!strcmp(name, "__dataclass_fields__")' in _c2, (
        'plain-dataclass C has no __dataclass_fields__ reader arm')
    assert 'mojo_dict_set_str(_cd, "x", "x")' in _c2, (
        'plain-dataclass __dataclass_fields__ lacks field x:\n'
        + '\n'.join(l for l in _c2.splitlines()
                    if '__dataclass_fields__' in l)[:2000])
    assert 'mojo_dict_set_str(_dcf, "x", "x")' in _c2, (
        'plain-dataclass fields builder lacks field x:\n'
        + '\n'.join(l for l in _c2.splitlines()
                    if '_mojo_dataclass_fields_P11' in l)[:2000])
    assert '_mojo_dataclass_fields_P11' in _c2, (
        'plain-dataclass C has no fields builder for P11')
    assert '_mojo_dc_construct_P11' in _c2, (
        'plain-dataclass C has no dc-construct builder for P11')


# part 12 (the stdlib-dylib `_typing_Literal` bug's next masked defect,
# adapted to master's mechanism): the stdlib `warnings` TU does
# `_processoptions(sys.warnoptions)` at top level. `sys.warnoptions`
# had no lowering arm, so the read fell to the generic dispatch on the
# bare `sys` module marker and aborted at load with `AttributeError:
# warnoptions`. A compiled binary consumes no `-W` flags, so the value
# is the empty list (the `sys.path` stub's precedent).
#
# Adaptation (a20n376, against the landed branch pin): the branch
# asserted the caller lowers to `mojo_list_new` directly. Master
# instead lowers the arm to the runtime entry point
# `mojo_sys_warnoptions()` (a cached empty list in fire_runtime.c, the
# `mojo_sys_modules()` precedent), so the caller C names that symbol
# and never emits the `"warnoptions"` dispatch string. (The branch's
# `mojo_list_new` assertion also passes on master incidentally -- the
# string appears in an unrelated dispatch stub -- which is exactly why
# this pin names the real lowering instead.)
def test_p12_sys_warnoptions_lowers_to_empty_list_not_dispatch():
    src = ('import sys\n'
           '\n'
           'def probe12() -> Int:\n'
           '    return len(sys.warnoptions)\n')
    import tempfile
    with tempfile.TemporaryDirectory(prefix='p12_warnopt_') as wd:
        path = os.path.join(wd, 'probe12.py')
        open(path, 'w').write(src)
        c = b.compile_module_to_c(src, path, 'probe12', linkable=False)
    assert '"warnoptions"' not in c, (
        'sys.warnoptions still reads through the dynamic getattr dispatch '
        '(the "warnoptions" name string is emitted):\n'
        + '\n'.join(l for l in c.splitlines() if 'warnoptions' in l)[:2000])
    assert 'mojo_sys_warnoptions ()' in c, (
        'sys.warnoptions did not lower to the mojo_sys_warnoptions() '
        'runtime arm:\n'
        + '\n'.join(l for l in c.splitlines() if 'warnoptions' in l)[:2000])


# part 9 (fixed by build_stdlib_dylib._generic_instance_requests): a generic
# free function instantiated only by a DIFFERENT module was never emitted by its
# defining module (a module is compiled alone, so nothing there asks for the
# concrete instance). Measured: memory.forget_deinit and memory.unsafe_destroy_n
# (array.mojo), memory.alloc.dealloc (list.mojo), time.time_function
# (benchmark.mojo).
def test_p9_generic_cross_module_instantiations_are_emitted():
    import tempfile
    from tools.stdlib_dylib_ratchet import unresolved_stdlib_refs

    cases = [
        ('std/memory/memory.mojo', 'std/collections/array.mojo',
         ('_std_memory_memory_forget_deinit_9f63a2',
          '_std_memory_memory_unsafe_destroy_n_2dbb98')),
        ('std/memory/alloc.mojo', 'std/collections/list.mojo',
         ('_std_memory_alloc_dealloc_9f63a2',)),
        ('std/time/time.mojo', 'std/benchmark/benchmark.mojo',
         ('_std_time_time_time_function',)),
    ]
    with tempfile.TemporaryDirectory(prefix='p9_generic_') as wd:
        for i, (definer, caller, want) in enumerate(cases):
            mods = [os.path.join(STDLIB_PATH, *r.split('/'))
                    for r in (definer, caller)]
            dylib = os.path.join(wd, 'p9_%d.dylib' % i)
            b.build(mods, dylib, jobs=1)
            unresolved = set(unresolved_stdlib_refs(dylib))
            still = [s for s in want if s in unresolved]
            assert not still, (
                '%s instantiates %s but %s emits no such definition; the '
                'two-module dylib leaves them undefined'
                % (caller, ', '.join(want), definer))


# part 13a (the stdlib-dylib `_typing_Literal` bug's p13 programme, first
# slice: module objects): `warnings`'s top level does
# `_set_module(sys.modules[__name__])` and Lib/_py_warnings.py then reads
# and WRITES module attributes through that handle (`_wm.filters`,
# `_wm.showwarning = ...`), deliberately dynamic so a user's reassignment
# of `warnings.filters` is seen by the warning machinery. The compile-side
# pin is that each named module emits per-name get/set accessors over its
# OWN live globals and registers them; the run-side pin drives the runtime
# registry directly (register -> `sys.modules` handle -> getattr/setattr
# reach the live cell in both directions). The rest of p13 (locks,
# contextvars, `sys.flags`, `_py_warnings` dylib membership) is NOT
# asserted here.
def test_p13a_module_object_accessors_emitted_for_warnings():
    warnings_path = b._cpython_lib_module_path('warnings')
    if not warnings_path:
        return  # a host Lib without the warnings family: nothing to pin here
    wsrc = open(warnings_path).read()
    wc = b.compile_module_to_c(wsrc, warnings_path, 'warnings', linkable=False)
    # `sys.modules` is the process module registry, not a dispatch on the
    # bare `sys` marker (which raised `AttributeError: modules` at load).
    assert 'mojo_sys_modules ()' in wc, (
        'warnings C does not lower sys.modules to the module registry:\n'
        + '\n'.join(l for l in wc.splitlines() if 'modules' in l)[:2000])
    assert '"modules"' not in wc, (
        'sys.modules still reads through the dynamic getattr dispatch '
        '(the "modules" name string is emitted)')
    # The module object answers its OWN live globals (the `_wm.filters`
    # contract): the per-module accessors and their registration are emitted.
    assert 'static int _mojo_moduleattr_get_warnings (' in wc, (
        'no per-module attribute accessors for the warnings module object')
    assert 'static int _mojo_moduleattr_set_warnings (' in wc, (
        'no per-module attribute setter for the warnings module object')
    assert 'mojo_register_module_object("warnings"' in wc, (
        'the warnings module object is never registered, so '
        'sys.modules["warnings"] cannot answer it')
    assert '_mojo_moduleattr_register_warnings ();' in wc, (
        'neither the load-time constructor nor the toplevel ctor registers '
        'the warnings module object')


def test_p13a_module_object_registry_answers_live_cells():
    import subprocess
    import tempfile
    rt = os.path.join(HERE, 'runtime')
    harness = r'''
#include "fire_runtime.h"
#include <stdio.h>
#include <string.h>
static int64_t cell = 7;
static int get_answer(char *name, int64_t *out) {
    if (name && out && strcmp(name, "answer") == 0) { *out = cell; return 1; }
    return 0;
}
static int set_answer(char *name, int64_t v) {
    if (name && strcmp(name, "answer") == 0) { cell = v; return 1; }
    return 0;
}
int main(void) {
    MojoDict *d = mojo_sys_modules();
    /* The pre-registry stub's seed keys stay present (an unregistered
     * companion's entry reads as the null word, as before). */
    if (!mojo_dict_contains(d, "warnings")) return 2;
    if (mojo_dict_get_int(d, "warnings") != 0) return 3;
    mojo_register_module_object("fake_mod", 0, get_answer, set_answer);
    /* Idempotent: the toplevel ctor and the load-time ctor both call it. */
    mojo_register_module_object("fake_mod", 0, get_answer, set_answer);
    int64_t h = mojo_dict_get_int(d, "fake_mod");
    if (!h) return 4;
    if (!mojo_is_module_object(h)) return 5;
    if (mojo_is_module_object(0) || mojo_is_module_object(12345)) return 6;
    if (mojo_boxed_is_str(h)) return 7;
    if (mojo_obj_getattr((void *)(intptr_t)h, "answer") != 7) return 8;
    mojo_setattr((void *)(intptr_t)h, "answer", 42);
    if (cell != 42) return 9;
    if (mojo_obj_getattr((void *)(intptr_t)h, "answer") != 42) return 10;
    int64_t out = -1;
    if (_mojo_moduleobj_getattr((void *)(intptr_t)h, "nope", &out)) return 11;
    if (_mojo_moduleobj_setattr((void *)(intptr_t)h, "nope", 1)) return 12;
    /* A registration with no source file keeps the unqualified repr shape
     * (str() == repr() for a module handle, as in CPython). */
    { char *r = mojo_cstr_or_int_str(h);
      if (!r || strcmp(r, "<module 'fake_mod'>") != 0) return 13; }
    /* A registration that names a source file spells CPython's
     * ` from '<source path>'` qualifier from it -- the compiled runtime's
     * answer to the module-repr remainder of the self-host gap list. */
    mojo_register_module_object("fake_mod2", "/src/fake_mod2.py", get_answer, set_answer);
    int64_t h2 = mojo_dict_get_int(d, "fake_mod2");
    if (!h2) return 14;
    { char *r = mojo_cstr_or_int_str(h2);
      if (!r || strcmp(r, "<module 'fake_mod2' from '/src/fake_mod2.py'>") != 0) return 15; }
    printf("module-object registry ok\n");
    return 0;
}
'''
    with tempfile.TemporaryDirectory(prefix='p13a_modobj_') as wd:
        src = os.path.join(wd, 'modobj_harness.c')
        out = os.path.join(wd, 'run')
        with open(src, 'w') as f:
            f.write(harness)
        cmd = ['cc', '-O0', '-w', '-I', rt, '-std=gnu23', '-o', out,
               src, os.path.join(rt, 'fire_runtime.c')]
        cp = subprocess.run(cmd, capture_output=True, text=True)
        assert cp.returncode == 0, 'harness compile failed:\n' + cp.stderr
        cp = subprocess.run([out], capture_output=True, text=True)
        assert cp.returncode == 0, (
            'module-object registry harness exited %d:\n%s%s'
            % (cp.returncode, cp.stdout, cp.stderr))


def test_p13a_module_object_handle_shares_live_cells_in_mojo():
    # Run-side, through Mojo code itself: a handle read from
    # `sys.modules['modprobe']` reads the module's live global, a write
    # through the handle is the value the module's own name then reads
    # (the `_wm.filters` contract, in miniature).
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix='p13a_mojo_') as wd:
        with open(os.path.join(wd, 'modprobe.mojo'), 'w') as f:
            f.write('x = 41\n')
        src = os.path.join(wd, 'main.mojo')
        exe = os.path.join(wd, 'a.out')
        with open(src, 'w') as f:
            f.write('import sys\n'
                    'import modprobe\n'
                    '\n'
                    'def main():\n'
                    '    m = sys.modules["modprobe"]\n'
                    '    print(m.x)\n'
                    '    m.x = 99\n'
                    '    print(m.x)\n'
                    '    print(modprobe.x)\n')
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=600)
        assert p.returncode == 0, 'modprobe build failed:\n' + p.stdout
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=600)
        assert r.returncode == 0, 'modprobe run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == ['41', '99', '99'], r.stdout


# part 13a (first slice of the `_typing_Literal` undefined-funcptr load
# abort's p13 load chain, closed by a20n458): the
# `_py_warnings` module-scope needs that do not depend on the module-object
# registry -- `_thread.RLock()`/`Lock()` (and `threading.Lock()`) lower to
# `mojo_lock_new`, `_contextvars.ContextVar(name)` to `mojo_contextvar_new`,
# and `sys.flags.<flag>` to the constant 0. Measured on master before this
# slice: the first two fell to `mojo_module_not_compiled` raises and the
# third to a bare-marker `AttributeError: flags` dispatch, all at load.
# The method calls are pinned too (the dyn-word split's handle arm): a
# lock/contextvar word is a plain int64 whose first word is a magic, so
# `lock.locked()`/`cv.get()` took the container arm's scalar echo and
# answered the receiver/0 while `with lock:` (dispatch lowering) worked.
# Still open for p13: the module-object registry (`sys.modules[name]`
# handles) and `_py_warnings`'s dylib membership + Lib-relaxed rule.
def test_p13a_lock_contextvar_sysflags_lowering():
    src = (
        "import _contextvars\n"
        "import _thread\n"
        "import sys\n"
        "import threading\n"
        "\n"
        "_lock = _thread.RLock()\n"
        "_tlock = threading.Lock()\n"
        "_use_context = sys.flags.context_aware_warnings\n"
        "_warnings_context = _contextvars.ContextVar('warnings_context')\n"
        "\n"
        "def main():\n"
        "    print(_use_context)\n"
        "    print(_lock.locked())\n"
        "    _lock.acquire()\n"
        "    _lock.release()\n"
        "    with _lock:\n"
        "        print(41 + 1)\n"
        "    _tok = _warnings_context.set(7)\n"
        "    print(_warnings_context.get())\n"
        "    _warnings_context.reset(_tok)\n"
        "    print(_warnings_context.get())\n"
    )
    path = os.path.join(HERE, '_p13a_probe.py')
    c = b.compile_module_to_c(src, path, '_p13a_probe', linkable=False)
    assert 'mojo_lock_new ()' in c, (
        '_thread.RLock()/threading.Lock() did not lower to mojo_lock_new:\n'
        + '\n'.join(l for l in c.splitlines() if 'lock' in l.lower())[:2000])
    assert 'mojo_contextvar_new' in c, (
        '_contextvars.ContextVar() did not lower to mojo_contextvar_new')
    assert 'sys.flags.context_aware_warnings' in c, (
        'sys.flags.context_aware_warnings did not lower to its constant:\n'
        + '\n'.join(l for l in c.splitlines() if 'flags' in l)[:2000])
    assert 'mojo_module_not_compiled' not in c, (
        'a lock/contextvar construction still raises module-not-compiled:\n'
        + '\n'.join(l for l in c.splitlines()
                    if 'not_compiled' in l)[:2000])
    # The direct method calls decide the receiver kind at run time (the
    # dyn-word split's handle arm), not the scalar echo: the handle
    # registries are consulted and the call goes through the dispatch
    # bound-method path (`"locked"` is the getattr name string).
    assert 'mojo_is_lock' in c, (
        'no mojo_is_lock handle test for lock method calls:\n'
        + '\n'.join(l for l in c.splitlines() if 'is_lock' in l)[:2000])
    assert 'mojo_is_contextvar' in c, (
        'no mojo_is_contextvar handle test for ContextVar method calls')
    assert '"locked"' in c and '_mojo_dispatch_getattr' in c, (
        'lock.locked() does not dispatch through _mojo_dispatch_getattr')


# part 13 (the stdlib-dylib `_typing_Literal` bug's p13 load chain, final
# compile-side slice): `warnings` calls `_py_warnings`'s entry points at top
# level, so `_py_warnings` must be a real dylib member compiled under the
# path-anchored Lib-relaxed rule -- its one nested generator refused the
# whole module before, leaving those entry points undefined flat-namespace
# references. Together with the p13a slices above (module-object registry,
# lock/contextvar handles, `sys.flags`) this is the full p13 compile-side
# pin; the run-side proof inside the monolithic dylib remains gated by the
# pre-existing `argparse` TU skip and is not asserted here.
def test_p13_warnings_load_chain_has_no_bare_marker_dispatch():
    warnings_path = b._cpython_lib_module_path('warnings')
    pywarnings_path = b._cpython_lib_module_path('_py_warnings')
    if not warnings_path or not pywarnings_path:
        return  # a host Lib without the warnings family: nothing to pin here
    # Membership + the path-anchored rule: the real Lib file is a member and
    # relaxes; a same-named synthetic probe outside the Lib roots does not
    # (that refusal is also pinned by test_dylib_generated_cpp_refusal.py).
    assert '_py_warnings' in b.CPYTHON_DYLIB_MODULES, (
        '_py_warnings is not a CPYTHON_DYLIB_MODULES member')
    assert b._is_cpython_lib_file(pywarnings_path), (
        'the real Lib _py_warnings.py is not recognised as a Lib file')
    assert not b._is_cpython_lib_file(os.path.join(HERE, '_py_warnings.py')), (
        'a synthetic _py_warnings.py outside the Lib roots must not relax')
    wsrc = open(warnings_path).read()
    wc = b.compile_module_to_c(wsrc, warnings_path, 'warnings', linkable=False)
    # `sys.modules` is the process module registry, not a dispatch on the
    # bare `sys` marker (which raised `AttributeError: modules` at load).
    assert 'mojo_sys_modules ()' in wc, (
        'warnings C does not lower sys.modules to the module registry:\n'
        + '\n'.join(l for l in wc.splitlines() if 'modules' in l)[:2000])
    assert '"modules"' not in wc, (
        'sys.modules still reads through the dynamic getattr dispatch '
        '(the "modules" name string is emitted)')
    # The module object answers its OWN live globals (the `_wm.filters`
    # contract): the per-module accessors and their registration are emitted.
    assert 'static int _mojo_moduleattr_get_warnings (' in wc, (
        'no per-module attribute accessors for the warnings module object')
    assert 'mojo_register_module_object("warnings"' in wc, (
        'the warnings module object is never registered, so '
        'sys.modules["warnings"] cannot answer it')
    # `_py_warnings` itself now compiles (relaxed for its nested generator)
    # and defines the three entry points `warnings` calls at top level.
    psrc = open(pywarnings_path).read()
    pc = b.compile_module_to_c(psrc, pywarnings_path, '_py_warnings',
                                linkable=False)
    _defs_pc = _defs(pc)
    for _want in ('_py_warnings__set_module_9f63a2',
                  '_py_warnings__processoptions_9f63a2',
                  '_py_warnings__setup_defaults'):
        assert _want in _defs_pc, (
            '_py_warnings does not define %s:\n%s'
            % (_want, '\n'.join(l for l in pc.splitlines()
                                 if _want in l)[:2000]))
    # `_py_warnings`'s own module scope, which the load chain runs through
    # `warnings`'s dependency-init prelude.
    _marker = 'void __py_warnings_toplevel (void)'
    assert _marker in pc, '_py_warnings C has no toplevel body; probe is stale'
    _top = pc.split(_marker)[1].split('\nvoid ')[0]
    assert 'mojo_lock_new ()' in _top, (
        '_thread.RLock() did not lower to the lock handle at module scope:\n'
        + '\n'.join(l for l in _top.splitlines() if 'RLock' in l)[:2000])
    assert 'sys.flags.context_aware_warnings' in _top, (
        'sys.flags.context_aware_warnings did not lower to its constant:\n'
        + '\n'.join(l for l in _top.splitlines() if 'flags' in l)[:2000])
    assert 'mojo_contextvar_new' in _top, (
        '_contextvars.ContextVar() did not lower to the context-var handle')
    assert 'mojo_module_not_compiled' not in _top, (
        '_py_warnings module scope still raises module-not-compiled:\n'
        + '\n'.join(l for l in _top.splitlines()
                    if 'not_compiled' in l)[:2000])


# part 13b (p13 programme, second slice: locks + contextvars): the rest of
# Lib/_py_warnings.py's module scope after `sys.modules` -- `_lock =
# _thread.RLock()` and `_warnings_context = _contextvars.ContextVar(...)`,
# plus the `with _wm._lock:` / `_warnings_context.get()` uses of those
# handles later in the file. Before this slice every one of those
# module-marker calls emitted a `mojo_module_not_compiled` raise, so the
# module (and every dylib-linked binary loading it) aborted at load. The
# pins are the compile shape (synthetic + the real Lib file), a C harness
# driving the runtime handles through the same bound-method dispatch
# `mojo_obj_getattr` answers, and a Mojo build+run exercising `with`,
# `acquire`/`release`/`locked` and `ContextVar.get/set/reset`. The
# `sys.flags` arm and `_py_warnings`' dylib membership are NOT asserted
# here (later slices); the real-file compile below sets the relaxed env
# explicitly until the Lib-relaxed rule lands.
def test_p13b_lock_and_contextvar_lowering_emits_runtime_handles():
    src = (
        'import _thread\n'
        'import threading\n'
        'import _contextvars\n'
        '_a = _thread.RLock()\n'
        '_b = _thread.Lock()\n'
        '_c = _thread.allocate_lock()\n'
        '_d = threading.RLock()\n'
        '_e = threading.Lock()\n'
        "_f = _contextvars.ContextVar('warnings_context')\n")
    c = b.compile_module_to_c(
        src, os.path.join(HERE, 'p13b_lockctx.py'), 'p13b_lockctx',
        linkable=False)
    assert c.count('mojo_lock_new ()') == 5, (
        '_thread/threading lock constructors did not all lower to '
        'mojo_lock_new:\n'
        + '\n'.join(l for l in c.splitlines() if 'lock' in l)[:2000])
    assert c.count('mojo_contextvar_new (') == 1, (
        '_contextvars.ContextVar() did not lower to mojo_contextvar_new:\n'
        + '\n'.join(l for l in c.splitlines() if 'ontext' in l)[:2000])
    assert 'mojo_module_not_compiled' not in c, (
        'a lock/contextvar constructor still raises module-not-compiled:\n'
        + '\n'.join(l for l in c.splitlines()
                    if 'not_compiled' in l)[:2000])
    # The real file this slice exists for.
    pyw_path = b._cpython_lib_module_path('_py_warnings')
    if not pyw_path:
        return  # a host Lib without the warnings family: nothing more here
    _old = os.environ.get('MOJO_DYLIB_RELAXED')
    os.environ['MOJO_DYLIB_RELAXED'] = '1'
    try:
        pc = b.compile_module_to_c(open(pyw_path).read(), pyw_path,
                                   '_py_warnings', linkable=False)
    finally:
        if _old is None:
            del os.environ['MOJO_DYLIB_RELAXED']
        else:
            os.environ['MOJO_DYLIB_RELAXED'] = _old
    _top = pc.split('void __py_warnings_toplevel (void)')[1].split('\nvoid ')[0]
    assert 'mojo_lock_new ()' in _top, (
        '_thread.RLock() did not lower at _py_warnings module scope:\n'
        + '\n'.join(l for l in _top.splitlines() if 'RLock' in l)[:2000])
    assert 'mojo_contextvar_new' in _top, (
        '_contextvars.ContextVar() did not lower at _py_warnings scope')
    assert 'mojo_module_not_compiled' not in _top, (
        '_py_warnings module scope still raises module-not-compiled:\n'
        + '\n'.join(l for l in _top.splitlines()
                    if 'not_compiled' in l)[:2000])


def test_p13b_lock_and_contextvar_handles_dispatch():
    import subprocess
    import tempfile
    rt = os.path.join(HERE, 'runtime')
    harness = r'''
#include "fire_runtime.h"
#include <stdio.h>
static int64_t _call0(void *obj, char *attr) {
    int64_t m = mojo_obj_getattr(obj, attr);
    if (!m) return -999;
    return mojo_fnptr_call_0((void *)(intptr_t)m);
}
static int64_t _call1(void *obj, char *attr, int64_t a) {
    int64_t m = mojo_obj_getattr(obj, attr);
    if (!m) return -999;
    return mojo_fnptr_call_1((void *)(intptr_t)m, a);
}
int main(void) {
    int64_t lk = mojo_lock_new();
    if (!lk) return 2;
    if (!mojo_is_lock(lk)) return 3;
    if (mojo_is_lock(0) || mojo_is_lock(12345)) return 4;
    if (mojo_boxed_is_str(lk)) return 5;
    if (_call0((void *)(intptr_t)lk, "acquire") != 1) return 6;
    if (_call0((void *)(intptr_t)lk, "locked") != 0) return 7;
    if (_call0((void *)(intptr_t)lk, "release") != 0) return 8;
    if (_call0((void *)(intptr_t)lk, "__enter__") != lk) return 9;
    if (_call0((void *)(intptr_t)lk, "__exit__") != 0) return 10;
    int64_t cv = mojo_contextvar_new("probe_ctx");
    if (!cv) return 12;
    if (!mojo_is_contextvar(cv)) return 13;
    if (mojo_is_contextvar(0) || mojo_is_contextvar(12345)) return 14;
    if (mojo_boxed_is_str(cv)) return 15;
    if (mojo_is_lock(cv) || mojo_is_contextvar(lk)) return 16;
    if (_call0((void *)(intptr_t)cv, "get") != 0) return 17;
    if (_call1((void *)(intptr_t)cv, "set", 42) != 0) return 18;
    if (_call0((void *)(intptr_t)cv, "get") != 42) return 19;
    if (_call1((void *)(intptr_t)cv, "set", 7) != 42) return 20;
    if (_call1((void *)(intptr_t)cv, "reset", 42) != 0) return 21;
    if (_call0((void *)(intptr_t)cv, "get") != 42) return 22;
    printf("lock/contextvar handles ok\n");
    return 0;
}
'''
    with tempfile.TemporaryDirectory(prefix='p13b_lockctx_') as wd:
        src = os.path.join(wd, 'lockctx_harness.c')
        out = os.path.join(wd, 'run')
        with open(src, 'w') as f:
            f.write(harness)
        cmd = ['cc', '-O0', '-w', '-I', rt, '-std=gnu23', '-o', out,
               src, os.path.join(rt, 'fire_runtime.c')]
        cp = subprocess.run(cmd, capture_output=True, text=True)
        assert cp.returncode == 0, 'harness compile failed:\n' + cp.stderr
        cp = subprocess.run([out], capture_output=True, text=True)
        assert cp.returncode == 0, (
            'lock/contextvar harness exited %d:\n%s%s'
            % (cp.returncode, cp.stdout, cp.stderr))


def test_p13b_lock_and_contextvar_in_mojo_build_and_run():
    # Run-side, through Mojo code itself: `_thread.RLock()` /
    # `threading.Lock()` handles support the `with` statement and the
    # `acquire`/`locked`/`release` calls, and a `_contextvars.ContextVar`
    # answers `get`/`set` (previous value as the token) /`reset`.
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix='p13b_mojo_') as wd:
        src = os.path.join(wd, 'main.mojo')
        exe = os.path.join(wd, 'a.out')
        with open(src, 'w') as f:
            f.write('import _thread\n'
                    'import _contextvars\n'
                    'import threading\n'
                    '\n'
                    'var _lock = _thread.RLock()\n'
                    'var _lock2 = threading.Lock()\n'
                    "var _cv = _contextvars.ContextVar('probe_ctx')\n"
                    '\n'
                    'def main():\n'
                    '    print(_lock.acquire())\n'
                    '    print(_lock.locked())\n'
                    '    _lock.release()\n'
                    '    with _lock:\n'
                    '        print(41)\n'
                    '    with _lock2:\n'
                    '        print(42)\n'
                    '    print(_cv.get())\n'
                    '    var tok = _cv.set(99)\n'
                    '    print(_cv.get())\n'
                    '    print(tok)\n'
                    '    _cv.reset(7)\n'
                    '    print(_cv.get())\n')
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=600)
        assert p.returncode == 0, 'lockctx build failed:\n' + p.stdout
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=600)
        assert r.returncode == 0, 'lockctx run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            '1', '0', '41', '42', '0', '99', '0', '7'], r.stdout


# part 14 (step 7's gate: the `argparse`/`_colorize` TU gcc skips): a typed
# call to a method INHERITED from a base the subclass's inheritance merge
# could not graft (the merge aborted incomplete: `_ActionsContainer(object)`
# poisons `ArgumentParser(_AttributeHolder, _ActionsContainer)`;
# `ThemeSection(Mapping[str, str])` poisons `_colorize`'s sections) used to
# compose the callee symbol from the RECEIVER's struct name --
# `argparse_ArgumentParser_add_argument`, `_colorize_Argparse_no_colors` --
# a symbol no TU defines or declares. gcc refused both whole TUs
# ("implicit declaration", 7 sites in argparse + 14 in _colorize measured
# 2026-12-14), the dylib driver skipped them, and the companions
# (`warnings`/`_py_warnings`, whose TUs need them in the same link) were
# left out -- the gate that kept p13's run-side proof inside the
# monolithic dylib impossible. `_lower_struct_method_call` and
# `_lmc_unbound_class_receiver` now resolve the DEFINING struct through
# the MRO (`_lmc_defining_struct`) before composing the symbol, exactly
# as their own comments always claimed the keys were the defining
# class's. Measured with the fix: both TUs gcc rc 0, driver skip set
# empty. A subclass that overrides the method or was grafted by the
# merge keeps its own binding (the walk stops at the receiver).
def test_p14_inherited_method_calls_bind_to_defining_struct():
    import sysconfig
    _libc = sysconfig.get_path('stdlib')
    # argparse: `self.<method>` inside ArgumentParser methods, where the
    # method is _ActionsContainer's. The phantom is the call shape
    # `argparse_ArgumentParser_<m> (` (note the space-paren: it keeps
    # `add_argument` distinct from `add_argument_group`).
    _apath = os.path.join(_libc, 'argparse.py')
    if os.path.exists(_apath):
        _asrc = open(_apath).read()
        if 'class ArgumentParser' in _asrc and 'class _ActionsContainer' in _asrc:
            _ac = b.compile_module_to_c(_asrc, _apath, 'argparse',
                                         linkable=False)
            for _m in ('mojo_register', 'add_argument',
                       '_add_container_actions', 'add_argument_group',
                       '_pop_action_class', '_check_help', '_registry_get'):
                _phantom = 'argparse_ArgumentParser_%s (' % _m
                assert _phantom not in _ac, (
                    'argparse C still calls the phantom %s (binds to the '
                    'receiver struct, defined nowhere):\n' % _phantom
                    + '\n'.join(l for l in _ac.splitlines()
                                if _phantom in l)[:2000])
            for _m in ('mojo_register', 'add_argument',
                       '_add_container_actions', 'add_argument_group',
                       '_pop_action_class', '_check_help', '_registry_get'):
                _defining = 'argparse__ActionsContainer_%s (' % _m
                assert _defining in _ac, (
                    'argparse C has no call to the defining %s:\n' % _defining
                    + '\n'.join(l for l in _ac.splitlines()
                                if '_ActionsContainer_' in l)[:2000])
    # _colorize: `Section.no_colors()` class-ref calls inside
    # `Theme.no_colors`, where `no_colors` is ThemeSection's classmethod.
    _cpath = os.path.join(_libc, '_colorize.py')
    if os.path.exists(_cpath):
        _csrc = open(_cpath).read()
        _sections = re.findall(r'class (\w+)\(ThemeSection\)', _csrc)
        if _sections:
            _cc = b.compile_module_to_c(_csrc, _cpath, '_colorize',
                                         linkable=False)
            assert '_colorize_ThemeSection_no_colors (' in _cc, (
                '_colorize C has no call to the defining '
                '_colorize_ThemeSection_no_colors:\n'
                + '\n'.join(l for l in _cc.splitlines()
                            if 'no_colors' in l)[:2000])
            for _s in _sections:
                _phantom = '_colorize_%s_no_colors' % _s
                assert _phantom not in _cc, (
                    '_colorize C still names the phantom %s (binds to '
                    'the subclass, defined nowhere):\n' % _phantom
                    + '\n'.join(l for l in _cc.splitlines()
                                if _phantom in l)[:2000])


# part 15 (a20n382, the run-side loci round 5 sequenced): a CLIENT TU's
# `warnings.simplefilter(...)` used to take the module-not-compiled marker
# stub -- the re-exported `_py_warnings` free-function home was not
# resolved for Lib-member module calls in link mode, because a client
# outside a CPython checkout resolves no source for `warnings` at all
# (`_module_candidate_paths` now appends the host Lib roots for dylib-
# member names only). And the `sys.modules["warnings"]` handle missed
# every from-imported name: the per-module accessor carried only
# warnings' own globals, while `_py_warnings`' machinery reads back
# through that handle (`_wm.filters`, `_wm._add_filter(...)`,
# `_wm._filters_version += 1`). The accessor now delegates: functions by
# symbol address, classes by tag, variables through the cross-unit
# module-global registry (live cell, width-aware). Measured run-side
# limit this pin records honestly: the filters list reads empty because
# `_py_warnings`' internal `_wm.*` calls are compile-time scalar stubs
# (the module-handle typing locus, sequenced in the bug docs). The
# definer's `isinstance(lineno, int)` locus landed in the next slice
# (a20n386): `lineno=0` kind-tested by `isinstance` is now a tagged-word
# parameter (`param_default_int_tested_names`), the client pads the
# omitted default as a kind-'v' box (`mojo_box_int_value`), and the
# direct call PASSES the definer's validation (`no-raise` below) while
# an explicit wrong-kind argument still raises its TypeError. What this
# pin proves is resolution + delegation + that validation: the call
# REACHES the definer and its own checks decide, the handle answers the
# re-exported names, and a write through the handle lands in the
# definer's cell.
#
# a20n392 (module-handle slice): the internal `_wm.*` KEYWORD calls now
# bind to `_py_warnings`' own definers at compile time under a run-time
# `mojo_is_module_object` guard (`_lmc_module_handle_call` in
# emit_methods.py), so the client's `simplefilter` calls populate the
# filters list through `_wm._add_filter` — `len(w.filters)` reads 6
# below (the five startup defaults installed at load -- p19's locus:
# the absent `_warnings` accelerator import now raises
# ModuleNotFoundError in the relaxed Lib compile, so warnings.py's
# own `except ImportError` fallback runs `_setup_defaults` -- plus
# the one deduplicated client `ignore` entry), where it read 0 while
# the calls stubbed and 1 while the defaults were skipped at load.
def test_p15_client_warnings_calls_resolve_and_handle_delegates():
    warnings_path = b._cpython_lib_module_path('warnings')
    if not warnings_path:
        return  # a host Lib without the warnings family: nothing to pin here
    # Compile shape, client side: no marker stub, a real extern to the
    # defining module's symbol.
    src = (
        "import warnings\n"
        "\n"
        "def main():\n"
        "    warnings.simplefilter('ignore')\n"
    )
    c = b.compile_module_to_c(src, os.path.join(HERE, '_p15_probe.py'),
                              '_p15_probe', linkable=False)
    assert 'mojo_module_not_compiled' not in c, (
        'client warnings.simplefilter still takes the module-not-compiled '
        'marker stub:\n'
        + '\n'.join(l for l in c.splitlines() if 'not_compiled' in l)[:2000])
    assert '_py_warnings_simplefilter' in c and 'extern' in c, (
        'client C has no extern for the re-exported simplefilter:\n'
        + '\n'.join(l for l in c.splitlines() if 'simplefilter' in l)[:2000])
    assert 'mojo_box_int_value' in c, (
        'client C pads the omitted lineno=0 default as the bare word, '
        'which the definer\'s isinstance(lineno, int) reads as None:\n'
        + '\n'.join(l for l in c.splitlines()
                    if 'simplefilter' in l or 'box_int' in l)[:2000])
    # The bare from-import spelling registers its rows early (link imports)
    # and the recording pass's reset wipes them; the re-apply sweep in
    # `_gmh_record_param_box_names` restores box/kind/defaults rows and the
    # `_func_param_names` slot alignment. Measured before the sweep: the
    # bare call padded the bare 0 and died in the definer like the
    # module-qualified one used to.
    bare_src = (
        "from warnings import simplefilter\n"
        "\n"
        "def main():\n"
        "    simplefilter('ignore')\n"
    )
    bare_c = b.compile_module_to_c(bare_src, os.path.join(HERE, '_p15_probe.py'),
                                   '_p15_probe', linkable=False)
    assert 'mojo_box_int_value' in bare_c, (
        'bare from-import client C does not kind-box the lineno pad:\n'
        + '\n'.join(l for l in bare_c.splitlines()
                    if 'simplefilter' in l or 'box_int' in l)[:2000])
    # Compile shape, definer side: the warnings handle delegates its
    # from-imported names (function address / cell registry), beside its
    # own four globals.
    wc = b.compile_module_to_c(open(warnings_path).read(), warnings_path,
                               'warnings', linkable=False)
    for _want in ('"filters"', '"simplefilter"', '"_filters_version"',
                  '"_add_filter"', '"defaultaction"', '"catch_warnings"',
                  '"WarningMessage"'):
        assert _want in wc, (
            'warnings accessor has no arm for the re-exported %s:\n' % _want
            + '\n'.join(l for l in wc.splitlines()
                        if 'moduleattr_get_warnings' in l)[:2000])
    assert 'mojo_module_global_try_get("_py_warnings", "filters")' in wc, (
        'warnings accessor does not delegate filters to the _py_warnings '
        'cell:\n' + '\n'.join(l for l in wc.splitlines()
                               if 'try_get' in l)[:2000])
    assert 'mojo_module_global_try_set("_py_warnings", "_filters_version", v)' in wc, (
        'warnings accessor has no cell setter for _filters_version:\n'
        + '\n'.join(l for l in wc.splitlines() if 'try_set' in l)[:2000])
    # Run side, linked against the monolithic dylib (the driver builds it
    # on demand, as in test_p13a_module_object_handle_shares_live_cells_in_mojo).
    import subprocess
    import tempfile
    client = (
        "import sys\n"
        "import warnings\n"
        "\n"
        "\n"
        "def main():\n"
        "    try:\n"
        "        warnings.simplefilter('ignore')\n"
        "        print('no-raise')\n"
        "    except TypeError:\n"
        "        print('caught-typeerror')\n"
        "    try:\n"
        "        warnings.simplefilter('ignore', lineno=0)\n"
        "        print('explicit-zero-no-raise')\n"
        "    except TypeError:\n"
        "        print('explicit-zero-caught-typeerror')\n"
        "    try:\n"
        "        warnings.simplefilter('ignore', lineno='x')\n"
        "        print('str-no-raise')\n"
        "    except TypeError:\n"
        "        print('str-caught-typeerror')\n"
        "    try:\n"
        "        warnings.simplefilter('ignore', lineno=-3)\n"
        "        print('neg-no-raise')\n"
        "    except ValueError:\n"
        "        print('neg-caught-valueerror')\n"
        "    w = sys.modules['warnings']\n"
        "    print(w.defaultaction)\n"
        "    print(len(w.filters))\n"
        "    print(w._filters_version)\n"
        "    w._filters_version = 41\n"
        "    print(w._filters_version)\n"
        "    print(sys.modules['_py_warnings']._filters_version)\n"
        "    try:\n"
        "        w.resetwarnings()\n"
        "        print('handle-reset-ok')\n"
        "    except TypeError:\n"
        "        print('handle-caught-typeerror')\n"
        "    print(len(w.filters))\n"
        "    print('done')\n"
    )
    with tempfile.TemporaryDirectory(prefix='p15_client_') as wd:
        src_path = os.path.join(wd, 'client.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(client)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=1200)
        assert p.returncode == 0, 'p15 client build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p15 client run failed:\n' + r.stdout
        # len(w.filters) == 6: the five startup defaults `_setup_defaults`
        # installs at load (p19) plus the one deduplicated client
        # `ignore` entry (both successful `simplefilter` calls insert
        # the same item). _filters_version == 8: its initial 1 plus
        # five load-time increments plus one per successful client
        # `_add_filter` (both calls), where the stubbed calls left it
        # at 1 and the skipped-defaults load left it at 3. The handle
        # write then lands in the definer's cell.
        # The handle call is the zero-parameter `resetwarnings`, kept from
        # before p20: a dynamic call through the handle used to answer a
        # bare fnptr with no signature to pad omitted defaults from
        # (`w.simplefilter('ignore')` read garbage lineno/append slots
        # and raised the definer's TypeError, measured a20n392; the
        # round-7 `handle-no-raise` pin passed only on register luck).
        # p20 pins the padded through-handle `simplefilter` shape itself;
        # `resetwarnings` still proves the filters it cleared really were
        # the populated list (len reads 0 after).
        assert r.stdout.strip().splitlines() == [
            'no-raise', 'explicit-zero-no-raise', 'str-caught-typeerror',
            'neg-caught-valueerror', 'default', '6', '8', '41', '41',
            'handle-reset-ok', '0', 'done'], r.stdout


# part 16 (a20n386, the general shape under p15's warnings locus): an
# UNANNOTATED parameter with an integer-literal default that its body
# validates with `isinstance(p, int)` and otherwise reads as a VALUE
# (`p < 0`, `p + 1` -- so it is not a kind-only parameter and none of the
# kind-only machinery tagged it). Measured before the fix: `chk()` died
# in its own validation -- the omitted pad and an explicit `chk(0)` are
# the bare word 0, which `mojo_isinstance_p` answers as None (the bare 0
# of an absent optional). The parameter is now a tagged-word parameter:
# integer arguments and the omitted pad arrive as kind-'v' boxes, value
# reads unbox, and a wrong-kind argument still arrives boxed by its own
# kind so the validation still raises, as CPython does. Expected output
# is CPython's, verified against the interpreter on the same source.
def test_p16_int_default_isinstance_param_is_kind_boxed():
    import subprocess
    import tempfile
    src = (
        "def chk(x=0):\n"
        "    if not isinstance(x, int):\n"
        "        raise TypeError('must be int')\n"
        "    if x < 0:\n"
        "        raise ValueError('neg')\n"
        "    return x + 1\n"
        "\n"
        "\n"
        "def main():\n"
        "    print(chk())\n"
        "    print(chk(0))\n"
        "    print(chk(5))\n"
        "    try:\n"
        "        print(chk('s'))\n"
        "    except TypeError:\n"
        "        print('str-typeerror')\n"
        "    try:\n"
        "        print(chk(None))\n"
        "    except TypeError:\n"
        "        print('none-typeerror')\n"
        "    try:\n"
        "        print(chk(-3))\n"
        "    except ValueError:\n"
        "        print('neg-valueerror')\n"
    )
    with tempfile.TemporaryDirectory(prefix='p16_') as wd:
        src_path = os.path.join(wd, 'main.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(src)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=600)
        assert p.returncode == 0, 'p16 build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p16 run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            '1', '1', '6', 'str-typeerror', 'none-typeerror',
            'neg-valueerror'], r.stdout


# part 17 (a20n392, the module-handle typing locus under p15/p16): the
# `_py_warnings` internal `_wm.<name>(..., kw=...)` calls used to stub on
# the scalar receiver (`int64_t._add_filter() stubbed`), so no filter was
# ever inserted through `simplefilter`/`filterwarnings`/`_setup_defaults`
# in a compiled binary. `_wm` is a module-handle SLOT (None-initialised
# global installed by a parameter-storing setter, `_set_module`);
# `_lmc_module_handle_call` in emit_methods.py now binds such keyword
# calls to this TU's own definer at compile time (kwargs, `*args`
# packing and defaults bound by the definer's signature — the bare-name
# lowering), guarded at run time by `mojo_is_module_object` on the
# receiver word, with the previous lowering as the else arm. Calls
# WITHOUT keywords keep their dynamic dispatch through the handle
# (round-6 delegation). This pin covers all three surfaces:
#   * compile shape on the real _py_warnings TU (guard + direct definer
#     calls at the nine formerly-stubbed sites);
#   * the general synthetic shape, built+run linked (a slot module whose
#     `simplefilter`/`populate` reach `_add_filter` only through `_wm`);
#   * a negative control (a None-initialised global installed with a
#     constant, not a parameter, is NOT a slot: no guard, stub kept);
#   * run-side on the monolithic dylib: `_setup_defaults()` through the
#     warnings handle now COMPLETES (its first body call is
#     `_wm.filterwarnings("default", category=DeprecationWarning, ...)`):
#     builtin exception classes carry their `_struct_type_id` tag and the
#     runtime class table answers the definer's validation (p18's locus;
#     before it this call raised the definer's own TypeError because
#     every category word was the placeholder 0). At load the five
#     defaults are already installed (p19: the absent `_warnings`
#     accelerator import raises, so warnings.py's fallback runs
#     `_setup_defaults` itself, _filters_version 1 -> 6); the explicit
#     call here still completes (the compiled handle keeps the
#     delegation arm CPython's `del` removes) and a client
#     `simplefilter` then adds its entry. The zero-arg delegation arms
#     this exercises — `_get_filters`, `_filters_mutated_lock_held`,
#     `_setup_defaults` itself — were dropped by the round-6 extras'
#     `bool(_pts)` check and are pinned present here too.)
def test_p17_module_handle_kwargs_calls_bind_to_definers():
    import subprocess
    import tempfile
    # Compile shape, real TU.
    pyw_path = b._cpython_lib_module_path('_py_warnings')
    if pyw_path:
        pc = b.compile_module_to_c(open(pyw_path).read(), pyw_path,
                                   '_py_warnings', linkable=False)
        assert 'mojo_is_module_object' in pc, (
            '_py_warnings C has no module-object guard; the _wm calls '
            'still take the scalar stub path:\n'
            + '\n'.join(l for l in pc.splitlines()
                        if 'stubbed' in l)[:2000])
        for _sym in (r'_py_warnings__add_filter \(_t',
                     r'_py_warnings_simplefilter_\w+ \(_t',
                     r'_py_warnings_filterwarnings_\w+ \(_t',
                     r'_py_warnings_warn_explicit_\w+ \(',
                     r'_alloc_WarningMessage \('):
            assert re.search(_sym, pc), (
                '_py_warnings C has no direct definer call for %s:\n%s'
                % (_sym, '\n'.join(l for l in pc.splitlines()
                                   if '_wm' in l)[:2000]))
    # Negative control: a setter that stores a constant is not a slot.
    _ctrl = (
        "_wm = None\n"
        "\n"
        "def _install():\n"
        "    global _wm\n"
        "    _wm = 41\n"
        "\n"
        "def target(a=0):\n"
        "    return a + 1\n"
        "\n"
        "def caller():\n"
        "    return _wm.target(1, a=2)\n"
    )
    with tempfile.TemporaryDirectory(prefix='p17_ctrl_') as wd:
        _cpath = os.path.join(wd, 'ctrl17.py')
        open(_cpath, 'w').write(_ctrl)
        _cc = b.compile_module_to_c(_ctrl, _cpath, 'ctrl17', linkable=False)
    assert 'mojo_is_module_object' not in _cc, (
        'a constant-storing setter was classified as a module-handle '
        'slot; the direct bind must stay narrow:\n'
        + '\n'.join(l for l in _cc.splitlines()
                    if 'target' in l)[:2000])
    # Synthetic general shape, linked build+run.
    wmprobe = (
        "import sys\n"
        "\n"
        "_wm = None\n"
        "filters = []\n"
        "\n"
        "\n"
        "def _set_module(m):\n"
        "    global _wm\n"
        "    _wm = m\n"
        "\n"
        "\n"
        "def _add_filter(*item, append):\n"
        "    filters.append(item)\n"
        "\n"
        "\n"
        "def simplefilter(action, category=None, lineno=0, append=False):\n"
        "    _wm._add_filter(action, None, category, lineno, append=append)\n"
        "\n"
        "\n"
        "def populate():\n"
        "    _wm.simplefilter('always', append=1)\n"
        "    _wm.simplefilter('ignore', append=1)\n"
        "\n"
        "\n"
        "_set_module(sys.modules[__name__])\n"
    )
    client = (
        "import wmprobe\n"
        "\n"
        "\n"
        "def main():\n"
        "    wmprobe.simplefilter('ignore')\n"
        "    print(len(wmprobe.filters))\n"
        "    wmprobe.populate()\n"
        "    print(len(wmprobe.filters))\n"
    )
    with tempfile.TemporaryDirectory(prefix='p17_syn_') as wd:
        with open(os.path.join(wd, 'wmprobe.py'), 'w') as f:
            f.write(wmprobe)
        src_path = os.path.join(wd, 'main.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(client)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=600)
        assert p.returncode == 0, 'p17 synthetic build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p17 synthetic run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == ['1', '3'], r.stdout
    # Run side on the monolithic dylib: _setup_defaults end to end.
    warnings_path = b._cpython_lib_module_path('warnings')
    if not warnings_path:
        return
    wc = b.compile_module_to_c(open(warnings_path).read(), warnings_path,
                               'warnings', linkable=False)
    for _want in ('"_get_filters"', '"_get_context"',
                  '"_filters_mutated_lock_held"', '"_setup_defaults"'):
        assert _want in wc, (
            'warnings accessor has no delegation arm for the zero-arg '
            '%s (round-6 extras bool(_pts) drop):\n' % _want
            + '\n'.join(l for l in wc.splitlines()
                        if 'moduleattr_get_warnings' in l)[:2000])
    client2 = (
        "import sys\n"
        "import warnings\n"
        "\n"
        "\n"
        "def main():\n"
        "    w = sys.modules['warnings']\n"
        "    print(len(w.filters))\n"
        "    print(w._filters_version)\n"
        "    try:\n"
        "        w._setup_defaults()\n"
        "        print('setup-no-raise')\n"
        "    except TypeError:\n"
        "        print('setup-reached-filterwarnings-typeerror')\n"
        "    print(len(w.filters))\n"
        "    warnings.simplefilter('ignore')\n"
        "    print(len(w.filters))\n"
    )
    # The TypeError arm is the pre-p18 locus (builtin exception tags);
    # kept as the failure spelling so a regression names itself.
    with tempfile.TemporaryDirectory(prefix='p17_dylib_') as wd:
        src_path = os.path.join(wd, 'client.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(client2)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=1200)
        assert p.returncode == 0, 'p17 dylib client build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p17 dylib client run failed:\n' + r.stdout
        # At load `_setup_defaults` has already installed its five
        # defaults (filters 5, _filters_version 6 -- CPython's
        # pure-fallback values, p19). The explicit call completes:
        # its four simplefilter appends dedup against the loaded
        # entries, its filterwarnings append lands (the compiled
        # `__main__` module pattern is a fresh object, so tuple
        # equality misses it -- a pre-existing re-pattern nuance, not
        # this locus), len 6. The client simplefilter then inserts
        # its entry at the front, len 7.
        assert r.stdout.strip().splitlines() == [
            '5', '6', 'setup-no-raise', '6', '7'], r.stdout


# part 18 (a20n395, locus (2b) under p15/p17): builtin exception classes
# read as VALUES carry their real `_struct_type_id` tag word (emit_exprs'
# `builtin exception class ... as value` arm), and the runtime files the
# whole CPython builtin hierarchy in its class table under those tags
# (`_builtin_exc_rows` in fire_runtime.c, mirroring `_BUILTIN_EXC_PARENT`
# in mojo/middle/types.py), which is what `mojo_isinstance_type` /
# `mojo_issubclass_rtclass` / `mojo_is_classword` answer from. Measured
# before: every word was the placeholder 0 — `isinstance(c, type)` and
# `issubclass(c, Warning)` answered False/False compiled (True/True in
# CPython), and `_py_warnings.filterwarnings`' category validation raised
# TypeError for every compiled call, so `_setup_defaults` could not
# complete (p17's dylib pin caught that reachability). Also pinned:
# `isinstance(x, type)` is no longer constant-folded to 0 in modules that
# made no run-time class — the runtime answers it (False for instances
# and plain integers, True for builtin type handles and class tags).
# Expected synthetic output is CPython's, verified against the
# interpreter on the same source.
def test_p18_builtin_exception_class_tags():
    import subprocess
    import tempfile
    from mojo.middle.exprtypes import _struct_type_id
    src = (
        "def chk(c):\n"
        "    print(isinstance(c, type))\n"
        "    print(issubclass(c, Warning))\n"
        "    print(issubclass(DeprecationWarning, Warning))\n"
        "    print(issubclass(Warning, DeprecationWarning))\n"
        "\n"
        "\n"
        "def validate(category):\n"
        "    if not isinstance(category, type) or not issubclass(category, Warning):\n"
        "        raise TypeError('category must be a Warning subclass')\n"
        "    return 'ok'\n"
        "\n"
        "\n"
        "def shadow_local():\n"
        "    Warning = 41\n"
        "    return Warning\n"
        "\n"
        "\n"
        "def takes_param(Warning):\n"
        "    return Warning\n"
        "\n"
        "\n"
        "def main():\n"
        "    chk(DeprecationWarning)\n"
        "    chk(Warning)\n"
        "    print(validate(Warning))\n"
        "    print(validate(DeprecationWarning))\n"
        "    try:\n"
        "        print(validate(ValueError))\n"
        "    except TypeError:\n"
        "        print('valueerror-typeerror')\n"
        "    try:\n"
        "        print(validate(42))\n"
        "    except TypeError:\n"
        "        print('int-typeerror')\n"
        "    print(shadow_local())\n"
        "    print(takes_param(9))\n"
        "    print(issubclass(ValueError, Exception))\n"
        "    print(issubclass(Warning, ValueError))\n"
        "    print(isinstance(Warning, type))\n"
        "    print(isinstance(5, type))\n"
        "    try:\n"
        "        raise ValueError('boom')\n"
        "    except ValueError:\n"
        "        print('raised-ok')\n"
        "    try:\n"
        "        raise DeprecationWarning\n"
        "    except DeprecationWarning:\n"
        "        print('bare-ok')\n"
    )
    # Compile shape: real tag words, no placeholder, runtime type query.
    c = b.compile_module_to_c(src, os.path.join(HERE, '_p18_probe.py'),
                              '_p18_probe', linkable=False)
    for _nm in ('DeprecationWarning', 'Warning', 'ValueError'):
        assert 'ct param or undeclared: %s' % _nm not in c, (
            '%s as a value still takes the placeholder word 0:\n%s'
            % (_nm, '\n'.join(l for l in c.splitlines()
                               if _nm in l)[:2000]))
    for _nm in ('DeprecationWarning', 'Warning'):
        assert '(int64_t)%dLL' % _struct_type_id(_nm) in c, (
            'no _struct_type_id tag word for %s in the emitted C:\n%s'
            % (_nm, '\n'.join(l for l in c.splitlines()
                               if 'exception class' in l)[:2000]))
    assert 'mojo_isinstance_type' in c, (
        'isinstance(x, type) is not lowered to the runtime query:\n'
        + '\n'.join(l for l in c.splitlines()
                    if 'isinstance' in l)[:2000])
    # Synthetic shape, linked build+run (CPython-verified output).
    with tempfile.TemporaryDirectory(prefix='p18_syn_') as wd:
        src_path = os.path.join(wd, 'main.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(src)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=600)
        assert p.returncode == 0, 'p18 synthetic build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p18 synthetic run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            'True', 'True', 'True', 'False',
            'True', 'True', 'True', 'False',
            'ok', 'ok', 'valueerror-typeerror', 'int-typeerror',
            '41', '9', 'True', 'False', 'True', 'False',
            'raised-ok', 'bare-ok'], r.stdout
    # Run side on the monolithic dylib: the definer's own category
    # validation accepts warning categories and rejects ValueError.
    warnings_path = b._cpython_lib_module_path('warnings')
    if not warnings_path:
        return
    client = (
        "import warnings\n"
        "\n"
        "\n"
        "def main():\n"
        "    warnings.filterwarnings('ignore', category=DeprecationWarning)\n"
        "    print('dw-ok')\n"
        "    try:\n"
        "        warnings.filterwarnings('ignore', category=ValueError)\n"
        "        print('ve-no-raise')\n"
        "    except TypeError:\n"
        "        print('ve-typeerror')\n"
        "    warnings.simplefilter('ignore', category=UserWarning)\n"
        "    print('uw-ok')\n"
    )
    with tempfile.TemporaryDirectory(prefix='p18_dylib_') as wd:
        src_path = os.path.join(wd, 'client.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(client)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=1200)
        assert p.returncode == 0, 'p18 dylib client build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p18 dylib client run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            'dw-ok', 've-typeerror', 'uw-ok'], r.stdout


# part 19 (a20n396, locus (2c) under p15/p17): startup defaults at
# load. Lib/warnings.py wraps its C-accelerator import in
# `try: from _warnings import ...; _warnings_defaults = True; ...
# except ImportError: _warnings_defaults = False`, and calls
# `_setup_defaults()` when the flag is false. The compiled world has
# no `_warnings` module, but the relaxed Lib compile emitted NO C for
# the from-import at all -- the try body fake-succeeded, the flag
# read True, and `_setup_defaults` never ran at load (`len(filters)`
# 0 where CPython -- and CPython with `_warnings` blocked, the pure
# fallback this compiled TU is -- reads 5, `_filters_version` 6).
# `_gen_stmt_TryStmt` now lowers a direct try-body from-import of a
# module with no resolvable home (relaxed compiles only;
# `_absent_from_import_module` in emit_stmts.py) to a
# ModuleNotFoundError raise when a handler catches ImportError, so
# the source's own fallback runs. Its companion: `warnings._lock` is
# rebound only inside that try (`_lock = _Lock()`), so with the try
# failing the own field stays zero and the handle must answer the
# first from-import's binding (`_py_warnings._lock`, the RLock) --
# the module-object accessor's own-arm zero-field fallback to the
# home cell (`_gmp_from_import_accessor_extras` fallbacks), without
# which `_setup_defaults` died in `mojo_dyn_cm_enter` on the NULL
# lock at load (measured). Expected load values are CPython's with
# `_warnings` blocked (5 / 6 / 'default'), verified on the host
# interpreter.
def test_p19_startup_defaults_installed_at_load():
    import subprocess
    import tempfile
    warnings_path = b._cpython_lib_module_path('warnings')
    if not warnings_path:
        return  # a host Lib without the warnings family: nothing to pin here
    wc = b.compile_module_to_c(open(warnings_path).read(), warnings_path,
                               'warnings', linkable=False)
    assert "No module named '_warnings'" in wc, (
        'warnings TU has no absent-accelerator raise in its try body; '
        'the _warnings import still fake-succeeds:\n'
        + '\n'.join(l for l in wc.splitlines()
                    if '_warnings_defaults' in l)[:2000])
    assert 'if (!strcmp(name, "_lock")) { *out = (_warnings_globals._lock ?' in wc, (
        'warnings accessor has no zero-field fallback for _lock to the '
        '_py_warnings cell:\n'
        + '\n'.join(l for l in wc.splitlines()
                    if '"_lock"' in l)[:2000])
    assert 'mojo_module_global_try_get("_py_warnings", "_lock")' in wc, (
        'warnings _lock fallback does not delegate to the _py_warnings '
        'cell:\n' + '\n'.join(l for l in wc.splitlines()
                               if '"_lock"' in l)[:2000])
    # The raise's gates, compile shape only: relaxed-only, an
    # ImportError-catching handler, and no resolvable home.
    _src_try = (
        "try:\n"
        "    from _warnings import warn as _w_warn\n"
        "    _accel = 1\n"
        "except ImportError:\n"
        "    _accel = 0\n"
    )
    _old_relaxed = os.environ.get('MOJO_DYLIB_RELAXED')
    try:
        with tempfile.TemporaryDirectory(prefix='p19_gates_') as wd:
            _p = os.path.join(wd, 'accelmain.py')
            with open(_p, 'w') as f:
                f.write(_src_try)
            os.environ.pop('MOJO_DYLIB_RELAXED', None)
            _c_plain = b.compile_module_to_c(_src_try, _p, 'accelmain',
                                             linkable=False)
            assert "No module named '_warnings'" not in _c_plain, (
                'a non-relaxed compile raised for the absent accelerator; '
                'the fake success outside relaxed Lib compiles is the '
                'established behaviour this slice must not change')
            os.environ['MOJO_DYLIB_RELAXED'] = '1'
            _c_rel = b.compile_module_to_c(_src_try, _p, 'accelmain',
                                           linkable=False)
            assert "No module named '_warnings'" in _c_rel, (
                'a relaxed compile still fake-succeeds the absent '
                'accelerator import under an ImportError handler')
            _src_ve = _src_try.replace('ImportError', 'ValueError')
            _c_ve = b.compile_module_to_c(_src_ve, _p, 'accelmain',
                                          linkable=False)
            assert "No module named '_warnings'" not in _c_ve, (
                'a relaxed compile raised for the absent accelerator '
                'under a handler that cannot catch ImportError')
            with open(os.path.join(wd, 'accelprobe.py'), 'w') as f:
                f.write("x = 41\n")
            _src_sib = (
                "try:\n"
                "    from accelprobe import x as _accel_x\n"
                "except ImportError:\n"
                "    _accel_x = 0\n"
            )
            _c_sib = b.compile_module_to_c(_src_sib, _p, 'accelmain',
                                           linkable=False)
            assert "No module named 'accelprobe'" not in _c_sib, (
                'a relaxed compile raised for a RESOLVABLE sibling '
                'import in a try body')
    finally:
        if _old_relaxed is None:
            os.environ.pop('MOJO_DYLIB_RELAXED', None)
        else:
            os.environ['MOJO_DYLIB_RELAXED'] = _old_relaxed
    # Run side, linked against the monolithic dylib: the defaults are
    # installed at LOAD (no explicit `_setup_defaults` call), and the
    # `_lock` the fallback machinery takes answers the real RLock
    # (`_filters_mutated` acquires it through `_wm._lock`).
    client = (
        "import sys\n"
        "import warnings\n"
        "\n"
        "\n"
        "def main():\n"
        "    w = sys.modules['warnings']\n"
        "    print(len(w.filters))\n"
        "    print(w._filters_version)\n"
        "    print(w.defaultaction)\n"
        "    w._filters_mutated()\n"
        "    print('mutated-ok')\n"
        "    warnings.simplefilter('ignore')\n"
        "    print(len(w.filters))\n"
        "    print('done')\n"
    )
    with tempfile.TemporaryDirectory(prefix='p19_client_') as wd:
        src_path = os.path.join(wd, 'client.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(client)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=1200)
        assert p.returncode == 0, 'p19 client build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p19 client run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            '5', '6', 'default', 'mutated-ok', '6', 'done'], r.stdout


# part 20 (a20n397, locus (2d) under p15/p17): a DYNAMIC call -- through a
# module handle, a module-handle slot global, or a stored function value --
# that omits trailing parameters the definer defaults must pad those
# defaults instead of passing exactly the written arity to a bare fnptr
# (the omitted slots read ABI garbage: measured on the base,
# `_wm.simplefilter('ignore')` / `w.simplefilter('ignore')` raised the
# definer's own TypeError on a garbage `lineno`, and a synthetic
# through-handle `helper(1)` answered AttributeError because the module
# accessor answered only globals-struct fields, never the module's own
# functions). Three mechanisms, one per surface:
#   * the runtime defaults registry (`mojo_fnptr_defaults_register` /
#     `mojo_fnptr_call_padded` in fire_runtime.{c,h}): the defining module
#     registers each plain function's trailing-literal defaults at load
#     (`_gmp_emit_fnptr_defaults_registration` in module_gen, spelled as a
#     direct call pads -- kind-boxed int, None box, bool box, builtin
#     exception tag), and the plain-fnptr arm of every `mojo_fnptr_call_N`
#     / `_kw_N` helper extends a short call from its callee's row;
#   * the slot bind extended to no-keyword calls that omit trailing
#     defaults (`_mh_no_kw_omits_defaults` in emit_methods): the bare-name
#     call under the module-object guard, as p17's keyword arm;
#   * own-function accessor arms (`_gmp_own_function_accessor_arms`):
#     the module-object getter answers the module's own top-level
#     functions through their `_funcptr_` globals, so a handle read
#     reaches a definer at all (tentative decl + the builtins pass's
#     initialized definition; a raw extern decl was measured to conflict
#     with the prototyped definition under the build's C standard).
# Declined registrations keep today's behaviour: a non-literal default
# (`dynv` below), a variadic definer, a float-typed defaulted parameter.
# Expected run output is CPython's on the same source (verified).
def test_p20_dyn_call_pads_definer_defaults_through_handle():
    import subprocess
    import tempfile
    dynprobe = (
        "import sys\n"
        "\n"
        "BASE = 5\n"
        "\n"
        "\n"
        "def helper(a, b=41, c=100):\n"
        "    return a + b + c\n"
        "\n"
        "\n"
        "def chk(x=0):\n"
        "    if not isinstance(x, int):\n"
        "        raise TypeError('must be int')\n"
        "    return x + 1\n"
        "\n"
        "\n"
        "def dynv(x=BASE):\n"
        "    return x\n"
        "\n"
        "\n"
        "_wm = None\n"
        "\n"
        "\n"
        "def _set_module(m):\n"
        "    global _wm\n"
        "    _wm = m\n"
        "\n"
        "\n"
        "def via_slot(n):\n"
        "    return _wm.helper(n)\n"
        "\n"
        "\n"
        "def via_slot_chk():\n"
        "    return _wm.chk()\n"
        "\n"
        "\n"
        "_set_module(sys.modules[__name__])\n"
    )
    # Compile shape, definer side: load-time registration rows with the
    # direct-call pad spellings, the slot guard + direct definer call in
    # `via_slot`, and the own-function accessor arm.
    with tempfile.TemporaryDirectory(prefix='p20_shape_') as wd:
        _p = os.path.join(wd, 'dynprobe.py')
        open(_p, 'w').write(dynprobe)
        _c = b.compile_module_to_c(dynprobe, _p, 'dynprobe', linkable=False)
    assert re.search(r'mojo_fnptr_defaults_register \(\(void \*\)dynprobe_helper_\w+, 3, '
                     r'_dflt, 2\)', _c), (
        'dynprobe C has no defaults registration for helper (total 3):\n'
        + '\n'.join(l for l in _c.splitlines() if 'defaults_register' in l)[:2000])
    assert '(int64_t)41' in _c and '(int64_t)100' in _c, (
        'helper registration does not spell its 41/100 literal defaults:\n'
        + '\n'.join(l for l in _c.splitlines() if 'defaults_register' in l)[:2000])
    assert re.search(r'mojo_box_int_value \(\(int64_t\)0\)', _c), (
        'chk registration does not kind-box its x=0 default (the bare 0 is '
        'the None word its isinstance reads):\n'
        + '\n'.join(l for l in _c.splitlines() if 'defaults_register' in l)[:2000])
    assert not re.search(r'defaults_register \(\(void \*\)dynprobe_dynv_\w+', _c), (
        'dynv (non-literal BASE default) was registered; the decline must '
        'stay narrow and honest:\n'
        + '\n'.join(l for l in _c.splitlines() if 'dynv' in l)[:2000])
    assert 'mojo_is_module_object' in _c, (
        'via_slot carries no module-object guard; the no-kw omitting call '
        'still takes the dynamic dispatch:\n'
        + '\n'.join(l for l in _c.splitlines() if 'via_slot' in l)[:2000])
    assert re.search(r'static void \* _funcptr_dynprobe_helper_\w+;', _c), (
        'dynprobe accessor has no own-function arm for helper:\n'
        + '\n'.join(l for l in _c.splitlines()
                    if 'moduleattr_get_dynprobe' in l)[:2000])
    # Run side, linked: every dynamic surface pads to the definer's
    # defaults; a full-arity handle call is unchanged; the real warnings
    # handle reaches simplefilter's definer with lineno/append defaults.
    client = (
        "import sys\n"
        "import dynprobe\n"
        "\n"
        "\n"
        "def main():\n"
        "    print('direct', dynprobe.helper(1))\n"
        "    print('slot', dynprobe.via_slot(1))\n"
        "    print('slot-chk', dynprobe.via_slot_chk())\n"
        "    g = dynprobe.helper\n"
        "    print('fnval-direct', g(1))\n"
        "    w = sys.modules['dynprobe']\n"
        "    print('handle', w.helper(1))\n"
        "    print('handle-chk', w.chk())\n"
        "    print('handle-full', w.helper(1, 2, 3))\n"
        "    f = w.helper\n"
        "    print('fnval', f(1))\n"
        "    import warnings\n"
        "    ww = sys.modules['warnings']\n"
        "    ww.simplefilter('ignore')\n"
        "    print('warnings-ok')\n"
        "    print('warnings-filters', len(ww.filters))\n"
        "    print('done')\n"
    )
    with tempfile.TemporaryDirectory(prefix='p20_run_') as wd:
        with open(os.path.join(wd, 'dynprobe.py'), 'w') as f:
            f.write(dynprobe)
        src_path = os.path.join(wd, 'main.py')
        exe = os.path.join(wd, 'a.out')
        with open(src_path, 'w') as f:
            f.write(client)
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path,
             '-o', exe],
            cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=1200)
        assert p.returncode == 0, 'p20 build failed:\n' + p.stdout[-3000:]
        r = subprocess.run([exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p20 run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            'direct 142', 'slot 142', 'slot-chk 1', 'fnval-direct 142',
            'handle 142', 'handle-chk 1', 'handle-full 6', 'fnval 142',
            'warnings-ok', 'warnings-filters 6', 'done'], r.stdout


# part 21 (a20n399, locus 3 hops A+B): a KEYWORD call through a bound-method
# VALUE binds by name through the definer's registered signature instead of
# dropping the packed dict. Two hops measured on the base (the client's
# `argparse.ArgumentParser(description="x")` died with the definer's
# `ValueError: invalid conflict_resolution value: ''`):
#   * cross-unit: the marker-module construction arm emits
#     `mojo_maybe_bound_call_kw_0(bound, kw)`; its bound arm called
#     `fn(self)` only, so all 15 ArgumentParser parameters read register
#     garbage;
#   * same-TU: `superinit = super(Sub, self).__init__; superinit(...)`
#     lowered only `node.args` in `_lower_bound_method_call_value`, so the
#     four keyword values were never even evaluated.
# The fix is a runtime signature registry (`mojo_method_sig_register` /
# `mojo_bound_method_call_kw` in fire_runtime.{c,h}: positional, then
# kw-by-name, then the registered default; an unregistered callee keeps the
# positional-only call), definer registration emission beside the fnptr
# defaults constructor (`_gmp_emit_method_sig_registration` in module_gen:
# names in C-slot order excl. the receiver and a bare `*`; declines named
# `*args`/`**kwargs`, generator/async definers, >24 params, float-typed
# defaulted params, non-literal defaults; plus the `formatter_class=
# HelpFormatter` tag and empty `parents=[]` spellings), and a kwargs arm in
# `_lower_bound_method_call_value` (`emit_methods`: pack + `..._kw_N`; the
# double-returning and no-kwargs paths are unchanged). Expected run output
# is CPython's on the same source (verified).
def test_p21_bound_method_kwargs_bind_by_name_through_registry():
    import subprocess
    import tempfile
    synth = (
        "class Base:\n"
        "    def __init__(self, a, b, c=\"defc\", n=7):\n"
        "        self.a = a\n"
        "        self.b = b\n"
        "        self.c = c\n"
        "        self.n = n\n"
        "\n"
        "class Sub(Base):\n"
        "    def __init__(self, a, b, c=\"defc\", n=7):\n"
        "        superinit = super(Sub, self).__init__\n"
        "        superinit(a=a, b=b, c=c, n=n)\n"
        "\n"
        "class K:\n"
        "    def m(self, x, y=\"Y\"):\n"
        "        print(x)\n"
        "        print(y)\n"
        "\n"
        "def main():\n"
        "    s = Sub(a=\"A\", b=\"B\")\n"
        "    print(s.a)\n"
        "    print(s.b)\n"
        "    print(s.c)\n"
        "    print(s.n)\n"
        "    s2 = Sub(a=\"A2\", b=\"B2\", c=\"C2\", n=9)\n"
        "    print(s2.c)\n"
        "    print(s2.n)\n"
        "    k = K()\n"
        "    f = k.m\n"
        "    f(x=\"X\")\n"
        "    f(\"P\", y=\"Q\")\n"
        "\n"
        "main()\n"
    )
    # Compile shape, definer side: registration rows carry every parameter
    # name (required ones too) with their literal defaults; the superinit
    # and stored-bound call sites emit the kw helpers.
    with tempfile.TemporaryDirectory(prefix='p21_shape_') as wd:
        _p = os.path.join(wd, 'p21synth.py')
        open(_p, 'w').write(synth)
        _c = b.compile_module_to_c(synth, _p, 'p21synth', linkable=False)
    _rows = [l for l in _c.splitlines() if 'mojo_method_sig_register' in l]
    _base = [l for l in _rows if 'Base___init__' in l]
    assert _base and '"a", "b", "c", "n"' in _base[0] \
        and '"defc"' in _base[0] and '(int64_t)7' in _base[0] \
        and '_has[] = { 0, 0, 1, 1 }' in _base[0], (
        'Base.__init__ registration row missing/wrong:\n'
        + '\n'.join(_rows)[:2000])
    _km = [l for l in _rows if 'K_m' in l]
    assert _km and '"x", "y"' in _km[0] and '_has[] = { 0, 1 }' in _km[0], (
        'K.m registration row missing/wrong:\n' + '\n'.join(_rows)[:2000])
    assert 'mojo_bound_method_call_kw_0 (superinit,' in _c, (
        'superinit kwargs call still drops node.kwargs:\n'
        + '\n'.join(l for l in _c.splitlines() if 'superinit' in l)[:2000])
    assert 'mojo_bound_method_call_kw_0 (f,' in _c, (
        'stored-bound kwargs call does not emit the kw helper:\n'
        + '\n'.join(l for l in _c.splitlines() if 'bound_method_call' in l)[:2000])
    assert 'mojo_bound_method_call_kw_1 (f,' in _c, (
        'mixed positional+kwargs stored-bound call does not emit kw_1:\n'
        + '\n'.join(l for l in _c.splitlines() if 'bound_method_call' in l)[:2000])
    # Real argparse rows (p14's compile shape): _ActionsContainer's four
    # required names, ArgumentParser's 15 names with the error/- defaults,
    # the HelpFormatter tag, the bool boxes and the `parents=[]` list.
    import sysconfig
    _libc = sysconfig.get_path('stdlib')
    _apath = os.path.join(_libc, 'argparse.py')
    if os.path.exists(_apath):
        _asrc = open(_apath).read()
        if 'class ArgumentParser' in _asrc and 'class _ActionsContainer' in _asrc:
            _ac = b.compile_module_to_c(_asrc, _apath, 'argparse',
                                         linkable=False)
            _arows = [l for l in _ac.splitlines()
                      if 'mojo_method_sig_register' in l]
            _ac_row = [l for l in _arows
                       if 'argparse__ActionsContainer___init__' in l]
            assert _ac_row and '"description", "prefix_chars", ' \
                '"argument_default", "conflict_handler"' in _ac_row[0] \
                and '_has[] = { 0, 0, 0, 0 }' in _ac_row[0], (
                '_ActionsContainer.__init__ registration row missing/wrong:\n'
                + '\n'.join(_arows)[:3000])
            _ap_row = [l for l in _arows
                       if 'argparse_ArgumentParser___init__' in l]
            assert _ap_row and '"prog", "usage", "description", "epilog", ' \
                '"parents", "formatter_class", "prefix_chars", ' \
                '"fromfile_prefix_chars", "argument_default", ' \
                '"conflict_handler", "add_help", "allow_abbrev", ' \
                '"exit_on_error", "suggest_on_error", "color"' in _ap_row[0], (
                'ArgumentParser.__init__ registration row missing/wrong:\n'
                + '\n'.join(_arows)[:3000])
            _line = _ap_row[0]
            assert 'mojo_list_new ()' in _line and '"error"' in _line \
                and '"-"' in _line \
                and 'mojo_box_from_bool ((int64_t)1)' in _line \
                and re.search(r'\(int64_t\)\d+LL', _line) \
                and '_has[] = { 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1 }' in _line, (
                'ArgumentParser defaults mis-spelled (parents list, error/- '
                'strings, bool boxes, HelpFormatter tag):\n' + _line[:3000])
    # Run side, linked single-TU (the factory `_run_program` shape): both
    # hops bind by name and pad the definer defaults. Single-TU rather than
    # `fire.py build` so this pin does not depend on the monolithic dylib,
    # whose warnings TU currently reference-mismatches its definer on a
    # pre-existing codegen-determinism locus (recorded in the bug doc; the
    # cross-unit argparse run that needs the dylib is the factory pin's).
    import gimple_codegen
    from build_config import find_gcc
    _ci, _cpp = gimple_codegen.compile_to_gimple_with_cpp(synth,
                                                          do_imports=False)
    assert not _cpp.strip(), 'p21 synth unexpectedly grew a C++ companion'
    with tempfile.TemporaryDirectory(prefix='p21_run_') as wd:
        _ci_path = os.path.join(wd, 'ci.c')
        _rt_obj = os.path.join(wd, 'fire_runtime.o')
        _exe = os.path.join(wd, 'a.out')
        with open(_ci_path, 'w') as f:
            f.write(_ci)
        for _cmd in ([find_gcc(), '-fgimple', '-fPIC', '-Iruntime', '-O0',
                      '-w', '-c', _ci_path, '-o', os.path.join(wd, 'ci.o')],
                     [find_gcc(), '-O0', '-w', '-Iruntime', '-c',
                      os.path.join(HERE, 'runtime', 'fire_runtime.c'),
                      '-o', _rt_obj]):
            _br = subprocess.run(_cmd, cwd=HERE, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 timeout=600)
            assert _br.returncode == 0, 'p21 build failed:\n' + _br.stdout[-3000:]
        _lr = subprocess.run([find_gcc(), '-O0', '-w', '-o', _exe,
                              os.path.join(wd, 'ci.o'), _rt_obj, '-lm'],
                             cwd=HERE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, timeout=300)
        assert _lr.returncode == 0, 'p21 link failed:\n' + _lr.stdout[-3000:]
        r = subprocess.run([_exe], cwd=HERE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=300)
        assert r.returncode == 0, 'p21 run failed:\n' + r.stdout
        assert r.stdout.strip().splitlines() == [
            'A', 'B', 'defc', '7', 'C2', '9', 'X', 'Y', 'P', 'Q'], r.stdout


# part 22 (the dylib-client/definer symbol divergence — a link-mode client
# hashing a different overload suffix than the definer's exported symbol):
# the DYLIB-CLIENT half of p2's contract, in the client's OWN compile shape.
# p2/p6/p7 compare the definer's compile against a caller compiled the same
# way; this bug's caller is a link-mode client (`fire.py build`'s
# `compile_linked`), whose gen carries the whole-closure type solver that
# the definer's `compile_module_to_c` module compile never has (only
# `_run_pipeline` builds one). The solver's S4 adoption typed
# `Lib/_py_warnings.py`'s unannotated `filterwarnings` parameters from the
# CLIENT's own call-site evidence (`'ignore'` -> `char * action`), so the
# client named `_py_warnings_filterwarnings_32e796` against the dylib's
# `..._37cfd8` (`int64_t action`) — `Undefined symbols` at link for every
# link-mode client calling `warnings.filterwarnings`. The importer-side
# signature snapshot (`_home_signature_ctypes`) now gates that adoption off
# for a definer this TU does not inline-compile: the compile that emitted
# the symbol had no solver to adopt with, so the snapshot must mirror it.
#
# The two compiles run in SEPARATE processes because the real dylib build
# is one: the definer's compile publishes its committed signature to the
# process-wide `_PUBLISHED_DEF_PTS` registry, and a same-process client
# would answer from that tier (`_definer_committed_pts`) instead of the
# gated snapshot path under test — measured to re-converge the two sides
# even with the gate off, which would make this probe pass for the wrong
# reason.
_P22_FAMILY = r'_py_warnings_filterwarnings_\w+'

_P22_DEFINER = (
    "import re, sys\n"
    "sys.path.insert(0, %r)\n"
    "import build_stdlib_dylib as b\n"
    "p = b._cpython_lib_module_path('_py_warnings')\n"
    "c = b.compile_module_to_c(open(p).read(), p, '_py_warnings', linkable=False)\n"
    "print('\\n'.join(sorted(set(re.findall(r'%s', c)))))\n" % (HERE, _P22_FAMILY)
)

_P22_CLIENT_SRC = ("import warnings\n"
                   "\n"
                   "\n"
                   "def main():\n"
                   "    warnings.filterwarnings('ignore', category=DeprecationWarning)\n"
                   "    print('dw-ok')\n")

_P22_CLIENT = (
    "import os, re, sys, tempfile\n"
    "sys.path.insert(0, %r)\n"
    "import gimple_codegen\n"
    "src = %r\n"
    "with tempfile.TemporaryDirectory(prefix='p22_') as wd:\n"
    "    p = os.path.join(wd, 'client.py')\n"
    "    with open(p, 'w') as f:\n"
    "        f.write(src)\n"
    "    code, _d, _o, _c, _x = gimple_codegen.compile_linked(src, filename=p)\n"
    "print('\\n'.join(sorted(set(re.findall(r'%s', code)))))\n"
    % (HERE, _P22_CLIENT_SRC, _P22_FAMILY)
)


def test_p22_dylib_client_names_the_definers_symbol():
    import subprocess
    if not b._cpython_lib_module_path('_py_warnings'):
        return  # a host Lib without the warnings family: nothing to pin here
    d = subprocess.run([sys.executable, '-c', _P22_DEFINER], cwd=HERE,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=900)
    assert d.returncode == 0, 'p22 definer compile failed:\n' + d.stdout[-3000:]
    def_syms = {l.strip() for l in d.stdout.splitlines() if l.strip()}
    assert len(def_syms) == 1, (
        'the definer module compile emits an unexpected filterwarnings '
        'symbol set: ' + repr(sorted(def_syms)))
    c = subprocess.run([sys.executable, '-c', _P22_CLIENT], cwd=HERE,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=900)
    assert c.returncode == 0, 'p22 client compile failed:\n' + c.stdout[-3000:]
    ref_syms = {l.strip() for l in c.stdout.splitlines() if l.strip()}
    assert ref_syms, (
        'probe is stale: the link-mode client no longer names filterwarnings:\n'
        + c.stdout[-2000:])
    missing = sorted(ref_syms - def_syms)
    assert not missing, (
        'the link-mode client references %s but the definer module compile '
        'emits only %s — the dylib would not resolve the client (undefined '
        'symbol at link)' % (', '.join(sorted(ref_syms)),
                             ', '.join(sorted(def_syms))))


def test_p22_inference_seed_iterated_params_agree():
    """The client-side _infer_param_types seed must reproduce the definer's
    import-off (separate-compile) answer for iteration-only params. Before the
    fix the client seed ran under the link-mode gen's link_imports=True and
    guessed MojoList * while the definer (compile_module_to_c, imports off)
    kept the kind-neutral int64_t word, so the two sides hashed different
    suffixes for the same symbol (CODEGEN_dylib_client_inference_seed_divergence)."""
    import subprocess
    if not b._cpython_lib_module_path('_py_warnings'):
        return
    families = {
        '_processoptions': r'_py_warnings__processoptions_\w+',
        '_is_filename_to_skip': r'_py_warnings__is_filename_to_skip_\w+',
    }
    definer_script = (
        "import re, sys\n"
        "sys.path.insert(0, %r)\n"
        "import build_stdlib_dylib as b\n"
        "p = b._cpython_lib_module_path('_py_warnings')\n"
        "c = b.compile_module_to_c(open(p).read(), p, '_py_warnings', linkable=False)\n"
        "for name, fam in %r.items():\n"
        "    for s in sorted(set(re.findall(fam, c))):\n"
        "        print(name + '\\t' + s)\n" % (HERE, families)
    )
    client_src = (
        "import warnings\n\n\n"
        "def main():\n"
        "    warnings._processoptions(['-Wignore'])\n"
        "    warnings._is_filename_to_skip('foo.py', ['bar'])\n")
    client_script = (
        "import os, re, sys, tempfile\n"
        "sys.path.insert(0, %r)\n"
        "import gimple_codegen\n"
        "src = %r\n"
        "with tempfile.TemporaryDirectory(prefix='p22seed_') as wd:\n"
        "    p = os.path.join(wd, 'client.py')\n"
        "    with open(p, 'w') as f:\n"
        "        f.write(src)\n"
        "    code, _d, _o, _c, _x = gimple_codegen.compile_linked(src, filename=p)\n"
        "for name, fam in %r.items():\n"
        "    for s in sorted(set(re.findall(fam, code))):\n"
        "        print(name + '\\t' + s)\n"
        % (HERE, client_src, families)
    )
    d = subprocess.run([sys.executable, '-c', definer_script], cwd=HERE,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=900)
    assert d.returncode == 0, 'p22seed definer compile failed:\n' + d.stdout[-3000:]
    c = subprocess.run([sys.executable, '-c', client_script], cwd=HERE,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=900)
    assert c.returncode == 0, 'p22seed client compile failed:\n' + c.stdout[-3000:]
    def parse(out):
        m = {}
        for line in out.splitlines():
            if '\t' in line:
                name, sym = line.split('\t', 1)
                m.setdefault(name.strip(), set()).add(sym.strip())
        return m
    def_syms = parse(d.stdout)
    ref_syms = parse(c.stdout)
    for name in families:
        defs = def_syms.get(name, set())
        refs = ref_syms.get(name, set())
        assert refs, ('probe is stale: link-mode client no longer names %s:\n%s'
                      % (name, c.stdout[-2000:]))
        assert defs, ('probe is stale: definer no longer emits %s:\n%s'
                      % (name, d.stdout[-2000:]))
        missing = sorted(refs - defs)
        assert not missing, (
            'the link-mode client references %s but the definer module compile '
            'emits only %s — the dylib would not resolve the client (undefined '
            'symbol at link)' % (', '.join(sorted(refs)),
                                 ', '.join(sorted(defs))))


# part 22b (the guard half of the same fix): the S4 snapshot gate must stay
# OPEN for a definer this TU inline-compiles — a link-mode `_link_inline_
# modules` sibling (no dylib behind it), whose definition is emitted in THIS
# translation unit on THIS gen's solver, so the client reference and the
# definition adopt the same answer and must name one symbol. If the gate
# ever narrowed to `do_imports` alone, these three shapes would diverge
# (the reference would hash the un-adopted list against an adopted
# definition) — this pins that they do not. All three compile in-process:
# the definition and the reference are both in the one emitted C.
_P22B_MOD = 'def g(x):\n    return x\n'

_P22B_SHAPES = (
    ('bare', 'import m22\n'
             '\n'
             '\n'
             'def main():\n'
             "    print(m22.g('hello'))\n"),
    ('from', 'from m22 import g\n'
             '\n'
             '\n'
             'def main():\n'
             "    print(g('hello'))\n"),
    ('from_alias', 'from m22 import g as gg\n'
                   '\n'
                   '\n'
                   'def main():\n'
                   "    print(gg('hello'))\n"),
)


def test_p22_link_inline_definer_suffix_agrees():
    import tempfile
    import gimple_codegen
    family = r'\bm22_g_\w+'
    for tag, client in _P22B_SHAPES:
        with tempfile.TemporaryDirectory(prefix='p22b_') as td:
            with open(os.path.join(td, 'm22.py'), 'w') as f:
                f.write(_P22B_MOD)
            hpath = os.path.join(td, 'h22.py')
            with open(hpath, 'w') as f:
                f.write(client)
            code, _d, _o, _c, _x = gimple_codegen.compile_linked(
                open(hpath).read(), filename=hpath)
        def_syms = {s for s in _defs(code) if re.fullmatch(family, s)}
        ref_syms = set(re.findall(family, code))
        assert def_syms, ('p22b %s: the inline sibling emitted no m22.g '
                          'definition — the probe shape is stale' % tag)
        assert ref_syms, ('p22b %s: the client references no m22.g symbol' % tag)
        missing = sorted(ref_syms - def_syms)
        assert not missing, (
            'p22b %s: the link-mode client references %s but the inline '
            'definition is %s — the S4 snapshot gate closed for an '
            'inline-compiled definer' % (tag, ', '.join(sorted(ref_syms)),
                                         ', '.join(sorted(def_syms))))


if __name__ == '__main__':
    part = sys.argv[1] if len(sys.argv) > 1 else ''
    prefix = 'test_%s_' % part if part else 'test_'
    names = sorted(n for n, f in list(globals().items())
                   if n.startswith(prefix) and callable(f))
    if not names:
        sys.exit('no test named with prefix %r' % prefix)
    for name in names:
        globals()[name]()
        print('ok', name)
    print('all tests passed')
