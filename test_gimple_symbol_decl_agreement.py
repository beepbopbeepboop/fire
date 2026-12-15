#!/usr/bin/env python3
"""One C symbol, ONE signature: every declaration of a function in the emitted
translation unit must carry the same return type and parameter list as its
definition, including when the declaration is emitted by an EARLIER module
section than the definition and when two overloads erase to one parameter
tuple.

Regression pin for

    conflicting types for
      'mojo_backend_gimple_emit_calls__adopt_emitted_sig_ba2192';
      have 'char *(GimpleGen *, int64_t)'
      previous declaration ... with type 'int64_t(GimpleGen *, int64_t)'

which `gcc -fgimple` reported on the compiler's own whole-closure TU
(`fire.ci`). One symbol, two returns: the declaration was typed from the
importer's text scan (whose default for an unannotated `def` is `int64_t`),
the definition from the body/annotation the defining unit actually emitted.
The symbol-keyed emitted-signature record (`GimpleGen._emitted_sym_sigs`) and
the definition-side inference stores are what make the two halves agree; this
test pins the invariant on the emitted text rather than on any one reader.

Cases:
  * NORM: the normalisation the other cases depend on, pinned directly —
    a lone `...` parameter list counts as the same shape as the empty
    one, because the preamble's builtin weak stubs emit the
    compiler-conditional `()`/`(...)` pair (`#if defined(__clang__)`
    picks one spelling per compiler, so only one ever reaches the
    compiler), while a named parameter followed by `...` stays a real
    signature that must not normalise.
  * OVERLOAD: `lib` defines `f(gen: GimpleGen, val) -> str | None` and
    `f(gen: GimpleGen, val: int) -> int`. Both erase to one parameter tuple,
    so the duplicate-suffix split makes two symbols with DIFFERENT returns; an
    importer calls through the set. Each symbol must be declared once with its
    own return (this is the shape the doc named as its proof).
  * CYCLE: two modules import each other, so the importing section is emitted
    BEFORE the defining one — the ordering the reported clash came from. One
    definer is annotated `-> str | None`, one has no annotation and a body
    that returns a string (the scan would call it `int64_t`). Each declaration
    must still match its definition.
  * STRUCTPARAM (a20n460): the cycle shape with a STRUCT-POINTER parameter
    (`fa(g: Gadget, ...)` defined in `a_mod`, called from `b_mod` which
    imports `Gadget` directly, so the importer extern rebuilds to
    `Gadget *`). The a20n446 locus-D foreign-pointer rewrite spelled that
    parameter `void *` in the importer extern — the per-file TU repair
    firing in a whole-program `do_imports` TU, where the root struct-defs
    pass typedefs `Gadget` and the definition's own spelling must stand:
    415 gcc `conflicting types` diagnostics on the self-host `fire.ci`
    (`GimpleGen *` vs `void *`), measured 2026-12-15. Sensitivity: with
    the rewrite ungated this case reports
        STRUCTPARAM: a_mod_fa_* declared with 2 shapes:
          [('int64_t', ('Gadget *', 'char *')), ('int64_t', ('void *', 'char *'))]

Run:  python3 test_gimple_symbol_decl_agreement.py

The sources are `.py` siblings because that is the cheapest whole-closure
shape this suite uses; the declaration side is the SAME `_scan_source` text
scan for `.mojo` and `.py`, so the emitted shapes are the ones the report was
about.  Sensitivity: with the prototype pass's return forced back to its
`int64_t` default (the pre-fix behaviour), this test reports, for the cycle
case exactly as in the report,
    CYCLE: a_mod_fa_9f63a2 declared with disagreeing types:
      [('char *', ('int64_t',)), ('int64_t', ('int64_t',))]
"""
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple  # noqa: E402

# `f(gen: GimpleGen, val)` / `f(gen: GimpleGen, val: int)`: one erased
# parameter tuple, two return types — the overload family the doc names.
OVERLOAD_LIB = '''\
class GimpleGen:
    def __init__(self):
        self.names = {}

def f(gen: GimpleGen, val) -> str | None:
    if val in gen.names:
        return gen.names[val]
    return None

def f(gen: GimpleGen, val: int) -> int:
    return val
'''

OVERLOAD_USE = '''\
from lib_ov import GimpleGen, f

def use(gen, val):
    r = f(gen, val)
    return r

def main():
    pass
'''

# Mutual import: `a_mod` is compiled first, so the extern `b_mod` emits for
# `a_mod.fa` lands BEFORE `a_mod`'s own prototype/definition in the TU.
CYCLE_A = '''\
import b_mod

def fa(x) -> str | None:
    if x is None:
        return None
    return "a"

def fa2(x):
    return "b"

def callb(gen, name):
    return b_mod.fb()
'''

CYCLE_B = '''\
import a_mod

def fb():
    return a_mod.fa(1)

def fb2():
    return a_mod.fa2(1)
'''

CYCLE_ROOT = '''\
import a_mod

def main():
    pass
'''

# Struct-pointer parameter, importer section emitted before the definer's
# (the cycle ordering above): `b_mod` imports `Gadget`/`fa` directly, so its
# extern for `a_mod.fa` rebuilds to `Gadget *` — the exact spelling locus D
# rewrote to `void *` in a `do_imports` TU before the a20n460 gate.
STRUCT_A = '''\
import b_mod

class Gadget:
    def __init__(self, x):
        self.x = x
    def get(self):
        return self.x

def fa(g: Gadget, val: str) -> int:
    return g.get() + val.__len__()

def callb(g: Gadget) -> int:
    return b_mod.fb(g)
'''

STRUCT_B = '''\
from a_mod import Gadget, fa

def fb(g: Gadget) -> int:
    return fa(g, "k")
'''

# A top-level (column 0) declaration or definition of one C function. The
# return type is everything before the symbol; group 3 is the raw parameter
# text. A definition's `{` is on the NEXT line, so end-of-line is a terminator.
_DECL = re.compile(
    r'^(?:extern\s+)?([A-Za-z_][\w\s*]*?)\b([A-Za-z_]\w*)\s*\(([^)]*)\)\s*'
    r'(?:;|\{|$)')

_NOT_FUNCTIONS = {'if', 'while', 'for', 'switch', 'return', 'sizeof', 'do'}


def _param_types(text):
    """The parameter types with declarator NAMES removed."""
    inner = text.strip()
    if inner in ('', 'void'):
        return ()
    out = []
    for part in inner.split(','):
        toks = part.split()
        # A declarator name is the last token, possibly pointer-decorated
        # (`void *obj`): the STARS belong to the type, the name does not.
        if len(toks) > 1:
            m = re.match(r'^(\*{0,2})[A-Za-z_]\w*$', toks[-1])
            if m:
                toks = toks[:-1] + ([m.group(1)] if m.group(1) else [])
        out.append(' '.join(toks))
    if out == ['...']:
        # `f()` and `f(...)` with the same return are COMPATIBLE C
        # declarations (unspecified-parameters vs variadic): gcc accepts
        # both in one TU — measured, neither the dylib rc0 build nor the
        # 415-diagnostic fire.ci failure ever named this pair, while the
        # builtin stubs emit both forms since the vararg sig rows were
        # restored (a20n446 locus J). Count them as one shape, or the
        # sweep drowns every real disagreement under 231 builtin lines.
        return ()
    return tuple(out)


def _top_level_decls(c_src):
    """{symbol: [(return ctype, parameter types), ...]} over the whole TU."""
    decls = {}
    for line in c_src.splitlines():
        # Prototypes and definitions are emitted at column 0; an indented
        # line is a statement (a call, a declaration inside a body).
        if not line or line[0].isspace():
            continue
        # `void __attribute__((constructor)) __mojo_register_x (void)`: not a
        # Mojo function prototype, and the attribute text breaks the shape.
        if '__attribute__' in line:
            continue
        m = _DECL.match(line)
        if not m:
            continue
        ret, sym, params = m.group(1).strip(), m.group(2), m.group(3)
        # `__GIMPLE` tags a DEFINITION only; it is not part of the C type.
        ret = re.sub(r'^(?:__GIMPLE|__GIMPLE_ATTRS\S*)\s+', '', ret)
        if sym in _NOT_FUNCTIONS or '=' in ret or '(' in params:
            continue
        decls.setdefault(sym, []).append((ret, _param_types(params)))
    return decls


def _compile(files, entry_rel, entry_src):
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for rel, body in files.items():
            with open(os.path.join(tmp, rel), 'w') as f:
                f.write(body)
        entry = os.path.join(tmp, entry_rel)
        with open(entry, 'w') as f:
            f.write(entry_src)
        return compile_to_gimple(entry_src, do_imports=True, filename=entry)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _suffix_symbols(decls, module_prefix):
    return sorted(s for s in decls if s.startswith(module_prefix + '_f_')
                  or s == module_prefix + '_f')


def main():
    problems = []

    # ---- case 0: the ()/(...) compatible pair is ONE shape ----------------
    # The preamble's builtin weak stubs are emitted compiler-conditionally
    # (`#if defined(__clang__) T f(); #else T f(...); #endif` — clang
    # rejects a bare `...` declaration outright, gcc's -fgimple accepts
    # it), so only ONE spelling ever reaches the compiler and the pair is
    # not a conflicting-types defect. This file's scans read the EMITTED
    # TEXT, not the preprocessed TU, so they see both lines: without the
    # normalisation in `_param_types` every stub is "two shapes" — the
    # 231-line shape disagreement (77 of them CYCLE-tagged) that aa0015aa2
    # fixed by counting a lone `...` against the empty list. Pin the
    # normalisation directly so a regression points HERE, not under 231
    # builtin lines. A list that merely CONTAINS `...` behind a named
    # parameter is a real signature and must NOT normalise: `f()` against
    # `f(int64_t, ...)` is a genuinely incompatible pair in C.
    if (_param_types('...') != () or _param_types('') != ()
            or _param_types('void') != ()):
        problems.append('NORM: the compiler-conditional ()/(...) pair must '
                        'count as one shape, got %r / %r / %r'
                        % (_param_types('...'), _param_types(''),
                           _param_types('void')))
    if _param_types('int64_t, ...') != ('int64_t', '...'):
        problems.append('NORM: a named parameter followed by ... is a real '
                        'signature and must not normalise, got %r'
                        % (_param_types('int64_t, ...'),))

    # ---- case 1: overload set, one erased tuple, two returns -------------
    c_src = _compile({'lib_ov.py': OVERLOAD_LIB}, 'use_ov.py', OVERLOAD_USE)
    decls = _top_level_decls(c_src)
    syms = _suffix_symbols(decls, 'lib_ov')
    defs = {}
    for sym in syms:
        shapes = decls[sym]
        rets = {r for r, _p in shapes}
        if len(rets) > 1:
            problems.append('OVERLOAD: %s declared with %d return types: %s'
                            % (sym, len(rets), sorted(rets)))
        if len(shapes) < 2:
            problems.append('OVERLOAD: %s has %d declaration(s), expected a '
                            'prototype and a definition' % (sym, len(shapes)))
        defs[sym] = shapes[0][0]
    if len(defs) != 2:
        problems.append('OVERLOAD: expected the two duplicate-suffix symbols '
                        '(base and _2), got %s' % (syms,))
    else:
        got = sorted(defs.values())
        if got != ['char *', 'int64_t']:
            problems.append('OVERLOAD: the two overloads must keep their own '
                            'returns (char * / int64_t), got %s' % (got,))

    # ---- case 2: declaration emitted before its definition (cycle) -------
    c_cyc = _compile({'a_mod.py': CYCLE_A, 'b_mod.py': CYCLE_B},
                     'root.py', CYCLE_ROOT)
    decls = _top_level_decls(c_cyc)
    fa = [s for s in decls if s.startswith('a_mod_fa_')]
    fa2 = [s for s in decls if s.startswith('a_mod_fa2')]
    if not fa or not fa2:
        problems.append('CYCLE: expected a_mod_fa_*/a_mod_fa2 declarations, '
                        'got %s' % (sorted(decls),))
    for sym in fa + fa2:
        shapes = decls[sym]
        if len(set(shapes)) > 1:
            problems.append('CYCLE: %s declared with disagreeing types: %s'
                            % (sym, sorted(set(shapes))))
        if len(shapes) < 2:
            problems.append('CYCLE: %s has %d declaration(s), expected the '
                            'importer extern and the definer prototype'
                            % (sym, len(shapes)))
    # The ordering claim: the importer's extern must precede the definer's
    # own prototype, or this case would not exercise the pre-emission path.
    for sym in fa + fa2:
        own = c_cyc.find('#ifndef _MOJO_STUB_' + sym)
        if own < 0:
            continue
        if c_cyc.find(sym) > own:
            problems.append('CYCLE: %s: the first declaration is the definer '
                            'prototype, not an importer extern — the ordering '
                            'this case exists to cover did not occur' % sym)

    # ---- case 3: struct-pointer param, importer extern before definer ---
    c_struct = _compile({'a_mod.py': STRUCT_A, 'b_mod.py': STRUCT_B},
                        'root.py', CYCLE_ROOT)
    decls_struct = _top_level_decls(c_struct)
    fa_struct = [s for s in decls_struct if s.startswith('a_mod_fa_')]
    if not fa_struct:
        problems.append('STRUCTPARAM: expected an a_mod_fa_* declaration, '
                        'got %s' % (sorted(decls_struct),))
    for sym in fa_struct:
        shapes = decls_struct[sym]
        if len(set(shapes)) > 1:
            problems.append('STRUCTPARAM: %s declared with %d shapes: %s'
                            % (sym, len(set(shapes)), sorted(set(shapes))))
        if len(shapes) < 2:
            problems.append('STRUCTPARAM: %s has %d declaration(s), expected '
                            'the importer extern and the definer prototype'
                            % (sym, len(shapes)))
        for _ret, params in shapes:
            if not params or params[0] != 'Gadget *':
                problems.append('STRUCTPARAM: %s first parameter is %r, not '
                                "the definition's 'Gadget *' (the locus-D "
                                'void* rewrite in a do_imports TU)'
                                % (sym, params[:1]))

    # ---- every symbol in all TUs: no two shapes -------------------------
    for tag, src in (('OVERLOAD', c_src), ('CYCLE', c_cyc),
                     ('STRUCTPARAM', c_struct)):
        for sym, shapes in _top_level_decls(src).items():
            if len(set(shapes)) > 1:
                problems.append('%s: %s declared with %d shapes: %s'
                                % (tag, sym, len(set(shapes)),
                                   sorted(set(shapes))))

    if problems:
        for p in problems:
            print('FAIL  ' + p)
        return 1
    print('PASS  symbol_decl_agreement: every free-function symbol in the '
          'emitted TU carries one signature, including overloads with equal '
          'parameter tuples, declarations emitted before their definition, '
          'and struct-pointer parameters in a do_imports TU')
    return 0


if __name__ == '__main__':
    sys.exit(main())
