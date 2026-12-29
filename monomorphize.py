#!/usr/bin/env python3
"""Monomorphization engine — MODULE_CACHE_DESIGN.md stage 5.

A generic is not one symbol; each instantiation is. When a client uses
`Generic[ConcreteType]`, we compute a content key over (template identity,
concrete type args, comptime params), look it up in the shared CAS, and on a
miss instantiate → compile → publish. Instantiate once, ever: the next client or
build faults the instantiation in. This is the "compile cost = sum of *unique*
instantiations, not TU × instantiations" property — the thing C++ gets wrong.

The substitution here is intentionally simple (textual over a single-`fn`
template) — enough to prove the keying + cache mechanism end to end. The real
engine is AST-driven and hooks the existing whole-program analysis in
`DispatchSolver` (gimple_codegen.py); the *cache contract* it relies on is this
module's `instantiate()`.
"""
import hashlib
import json
import os
import platform
import re
import tempfile
import subprocess
import sys

import cas
import target_arch
from build_config import find_gcc, find_gxx
from gimple_codegen import GimpleGen
from fire_compiler import py_tokenize, Parser
import mojo.middle.exprtypes as _exprtypes

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, 'runtime')
_OBJ_FLAGS = ('-fgimple', '-fPIC', f'-I{RUNTIME}')
_CPP_FLAGS = ('-std=c++20', '-fPIC', f'-I{RUNTIME}')

# The head of a generic definition, up to and INCLUDING its opening bracket.
# The parameter list itself is found by COUNTING brackets (`head_match`), not by
# a `[^\]]*` character class: a parameter whose declared type is itself a type
# application — `keys: List[T]`, `width: SIMD[dtype, width]`, `*values: Trait`
# beside a `List[T]` — puts a `]` inside the parameter list, and a class that
# stops at the first `]` ends the match there. That is not a rare shape, it is
# `std/collections/type_dict.mojo` (the whole API is compile-time and every
# parameter is a value) and every numeric template the compiled path
# instantiates, and the failure it produced was an EMITTED FILE THAT DOES NOT
# PARSE: `monomorphize_source` cut the head at `m.end()` and left `]:` behind,
# so `struct Box[T, keys: List[T]]:` became
# `struct Box_1_T_3_Int_4_keys_39__x005B1_x002C_…_x005D]:` and the build died
# at `Unexpected RBRACKET(']')` on both backends. See
# `the variadic bracket arity and the `len(<display>)` fold (landed in e72a5f93)` §0a, where
# the before/after table and the stdlib file that reaches it are.
_HEAD = re.compile(r'\b(fn|def|struct)\s+(\w+)\s*\[')


class _HeadMatch:
    """The `(kind, name, params)` head of a generic definition.

    Quacks like the `re.Match` the five call sites were written against —
    `group(1)`/`group(2)`, `start()`, `end()` — so `monomorphize_source` and
    `elaborate.py`'s readers are unchanged, and `params` carries the text
    INSIDE the brackets, which is what they actually all wanted from `group(2)`.

    `end()` is one past the MATCHING `]`, which is the offset
    `monomorphize_source` cuts the source at and `_code_only` blanks out.
    """

    __slots__ = ("kind", "name", "params", "_start", "_end")

    def __init__(self, kind, name, params, start, end):
        self.kind = kind
        self.name = name
        self.params = params
        self._start = start
        self._end = end

    def group(self, n):
        return {1: self.kind, 2: self.name, 3: self.params}[n]

    def start(self):
        return self._start

    def end(self):
        return self._end

    def __repr__(self):
        return (f"<head {self.kind} {self.name}[{self.params}] "
                f"{self._start}..{self._end}>")


def head_match(src: str, kinds: str = r'(?:fn|def|struct)'):
    """The first generic definition head in `src`, brackets balanced, or None.

    **Balanced, and that is the whole point.** `fn Box[T: AnyType, keys:
    List[T]]` has a `]` at `List[T]`'s, and a pattern that stops at the first
    `]` reports the parameter list as `T: AnyType, keys: List[T` — which is
    wrong in the two ways that matter at once: `monomorphize_source` cuts the
    head there and emits a definition with a stray `]` (a file that does not
    parse), and every reader of the parameter list downstream reads a
    truncated one (`keys: List[T` with no closing bracket).

    `kinds` narrows to `(?:fn|def)` for a function template; the compiled
    path's struct-only readers pass `(?:struct)`. A regex that finds the head
    and a scan that finds its END are two steps because the end is not a
    regular-language property of the text — it is a nesting depth — and the
    scan is four lines.

    **An unbalanced head keeps the OLD answer** rather than raising: a `fn`
    whose brackets never close is malformed source, and the previous behaviour
    for it was a truncated match whose consequence was a parse error downstream.
    Inventing a refusal here would change which layer reports the malformation,
    and this function's job is to find the head, not to judge the source.
    """
    m = re.compile(r'\b(' + kinds + r')\s+(\w+)\s*\[').search(src)
    if not m:
        return None
    depth = 0
    for i in range(m.end() - 1, len(src)):
        c = src[i]
        if c == '[':
            depth += 1
        elif c == ']':
            depth -= 1
            if depth == 0:
                return _HeadMatch(m.group(1), m.group(2), src[m.end():i],
                                  m.start(), i + 1)
    close = src.find(']', m.end() - 1)
    if close < 0:                       # no `]` at all: nothing to cut to
        return _HeadMatch(m.group(1), m.group(2), src[m.end():], m.start(),
                          m.end())
    return _HeadMatch(m.group(1), m.group(2), src[m.end():close], m.start(),
                      close + 1)


_ALNUM = re.compile(r'[A-Za-z0-9]')


def safe_suffix(s: str) -> str:
    """Encode a type-arg string into a valid C identifier fragment, INJECTIVELY.

    Parametric args like `List[Int]` contain `[`/`]`/`,`/spaces, which are
    illegal in a C symbol, so every non-[A-Za-z0-9] char has to be escaped
    (review finding #4). The previous implementation mapped each of them to
    `_`, which is LOSSY and therefore not an encoding at all: `List[Int]`,
    `List_Int`, `A B`, `A.B` and `A_B` all produced the same fragment, so two
    different instantiations of one template could be given one C symbol.
    Measured over 1752 generated (name, type_args) pairs: 1512 collided.

    The escape is `_x` + 4 uppercase hex digits (or `_X` + 8, for a code point
    outside the BMP). Uppercase hex is deliberate, not cosmetic: it makes an
    escape impossible to confuse with `mojo/middle/types.py::demangle_overload`'s
    `___([0-9a-f]{6})$` overload-hash tail, which a lowercase `_x0011` could in
    principle grow into. The code is injective because `_` is itself escaped and
    never appears literally, so decoding is a unique left-to-right scan: on `_`,
    the next char says the width (`x` = 4 digits, `X` = 8) and the digits after
    it are the code point.

    `_` is escaped too, so a type argument containing one cannot manufacture a
    separator: every structural character in a mangled name is emitted by
    `_fields`, never by `safe_suffix`."""
    out = []
    for ch in s:
        if _ALNUM.match(ch):
            out.append(ch)
        else:
            c = ord(ch)
            out.append(f'_x{c:04X}' if c < 0x10000 else f'_X{c:08X}')
    return ''.join(out)


def _decode_safe_suffix(s: str) -> str:
    """Decode a safe_suffix-encoded string back to its original form."""
    out = []
    i = 0
    while i < len(s):
        if s[i] == '_' and i + 1 < len(s):
            if s[i + 1] == 'x' and i + 5 < len(s):
                # _xXXXX format (4 hex digits)
                try:
                    code = int(s[i + 2:i + 6], 16)
                    out.append(chr(code))
                    i += 6
                    continue
                except ValueError:
                    pass
            elif s[i + 1] == 'X' and i + 9 < len(s):
                # _XXXXXXXX format (8 hex digits)
                try:
                    code = int(s[i + 2:i + 10], 16)
                    out.append(chr(code))
                    i += 10
                    continue
                except ValueError:
                    pass
        out.append(s[i])
        i += 1
    return ''.join(out)


def _extract_type_args_from_mangled(mangled: str) -> dict[str, str]:
    """Extract type argument key-value pairs from a mangled struct name.
    
    Mangled format: BaseName_lenKey_key_lenVal_val_lenKey_key_lenVal_val...
    where key and val are safe_suffix-encoded strings.
    
    Returns a dict mapping decoded key -> decoded value.
    """
    # Parse from left to right after the base name.
    # The base name is everything before the first _<digits>_ pattern that starts the encoding.
    # We find the base name by scanning for the first occurrence of _<digits>_ where
    # the digits are followed by exactly that many characters then _<digits>_<digits>chars...
    
    # Simpler: split by _ and parse sequentially from the left, using length prefixes
    # to know how many parts to consume for each key/val.
    
    parts = mangled.split('_')
    type_args = {}
    
    # Find where the base name ends (first numeric part that starts a valid encoding)
    # The base name can contain _, so we need to find the first index where
    # parts[i] is all digits and the encoding structure is valid from there.
    
    # Try each possible base name end position
    for base_end in range(len(parts)):
        # Check if parts[base_end] is a valid lenKey (all digits)
        if not parts[base_end].isdigit():
            continue
        
        # Try to parse from this position
        test_args = {}
        i = base_end
        valid = True
        
        while i < len(parts):
            # Need at least 4 parts: lenKey, key..., lenVal, val...
            if i + 3 >= len(parts):
                valid = False
                break
            
            # Parse lenKey
            try:
                len_key = int(parts[i])
            except ValueError:
                valid = False
                break
            
            # Reconstruct key: consume parts until total length (with _) == len_key
            key_parts = []
            key_len = 0
            j = i + 1
            while j < len(parts) and key_len < len_key:
                key_parts.append(parts[j])
                key_len = len('_'.join(key_parts))
                j += 1
                if key_len == len_key:
                    break
            
            if key_len != len_key:
                valid = False
                break
            
            key_encoded = '_'.join(key_parts)
            key_end = j  # Index after last key part
            
            # Parse lenVal
            if key_end >= len(parts):
                valid = False
                break
            
            try:
                len_val = int(parts[key_end])
            except ValueError:
                valid = False
                break
            
            # Reconstruct val
            val_parts = []
            val_len = 0
            j = key_end + 1
            while j < len(parts) and val_len < len_val:
                val_parts.append(parts[j])
                val_len = len('_'.join(val_parts))
                j += 1
                if val_len == len_val:
                    break
            
            if val_len != len_val:
                valid = False
                break
            
            val_encoded = '_'.join(val_parts)
            val_end = j  # Index after last val part
            
            # Decode and store
            key = _decode_safe_suffix(key_encoded)
            val = _decode_safe_suffix(val_encoded)
            test_args[key] = val
            
            # Move to next pair
            i = val_end
        
        # If we successfully parsed all parts and ended exactly at the end
        if valid and i == len(parts):
            return test_args
    
    return type_args


def _fields(pairs) -> str:
    """Length-prefixed concatenation of (name, value) pairs — injective on the
    ordered sequence.

    Each component is `{len(key)}_{key}_{len(value)}_{value}`, so both the
    key/value boundary and the component/component boundary are fixed by a
    count rather than by a separator character that a value could itself
    contain. The old scheme joined the VALUES under `_` with no keys at all,
    which is what made `mangle('Box', {'T': 'A_B'})` and
    `mangle('Box', {'T': 'A', 'o': 'B'})` the same string — two different
    instantiations, one symbol. Keying on the parameter NAME as well as its
    value also separates two templates that share a base name and differ only
    in what they call their parameter (`struct Foo[T]` vs `struct Foo[U]`),
    which a value-only key cannot.

    Decodable left to right, uniquely: the maximal digit run is a count, the
    next `_` separates, and each count is followed by exactly that many
    characters."""
    out = []
    for k, v in pairs:
        ks, vs = safe_suffix(str(k)), safe_suffix(str(v))
        out.append(f'{len(ks)}_{ks}_{len(vs)}_{vs}')
    return '_'.join(out)


def mangle(name: str, type_args: dict) -> str:
    """Stable, INJECTIVE monomorphized symbol name.

    `mangle(box, {T: Int64})` is now `box_1_T_5_Int64`, not `box_Int64`. The
    bytes change for every existing instantiation, deliberately: the old scheme
    was not injective, so the name was not a function of the instantiation, and
    the CAS key (`cas.instantiation_key`) folds in `compiler_fingerprint()`,
    which hashes this file — every previously cached object is therefore
    unreachable rather than silently served under the new spelling. See
    `bugs/imported-generic-elaboration-defect`.

    A name with no type arguments is returned unchanged, so a template's
    zero-parameter instantiation keeps its own name (`empty` -> `empty`)."""
    if not type_args:
        return name
    return f"{name}_{_fields((k, type_args[k]) for k in sorted(type_args))}"


def mangle_signature(name: str, parts) -> str:
    """Injective symbol for an overload of `name` selected by its parameter
    types (the `elaborate.Elaborator.elaborate_overload_call` route). Same
    encoding as `mangle`, keyed by positional index, so two overloads whose
    parameter types differ only in segmentation cannot share a symbol — the
    same defect `mangle` had."""
    parts = list(parts)
    return f"{name}__{_fields(enumerate(parts))}" if parts else f"{name}__void"


def _check_no_value_shadow(src: str, type_params) -> None:
    """Raise if a type parameter is also used as a *binding name* (a `var`/`for`
    target or an assignment target). Textual substitution would then rewrite that
    value identifier to a type name — a silent miscompile (review finding #3). A
    type used as a constructor (`T()`) or in a type position is fine; only bindings
    are unsafe, and bindings shadowing a type parameter are pathological, so we
    fail loudly rather than emit wrong code."""
    for tp in type_params:
        e = re.escape(tp)
        # The `var`/`for` match must not be a MEMBER ACCESS: the function
        # type parameter's owned-parameter convention (`def(var
        # InnerIteratorType.Element) thin -> OutputType` in std/iter's
        # _MapIterator, measured 2026-10-21 (further)) spells `var
        # <Type>.Element` in an ANNOTATION — a type position, not a binding —
        # and the bare-word substitution rewrites it to `var
        # <inner>.Element`, which is exactly what the substituted annotation
        # should read. A real statement-level `var T` / `for T` is followed
        # by `=`, `in`, or end-of-line, never `.`.
        var_for_binding = re.search(rf'\b(?:var|for)\s+{e}\b(?!\s*\.)', src)
        assignment_binding = re.search(rf'(?m)^\s*{e}\s*=(?!=)', src)
        # An `identifier = ...` line inside ANY open bracket — a braced
        # constructor/call literal (`length = end - start,` in `return {...}`)
        # or a `[...]`/`(...)` argument list (std's `Span` passes
        # `address_space=Self.address_space` inside `Pointer[...]`) — is a
        # keyword-argument label, not a binding; the substitution pass skips
        # labels. Depth must count all three bracket kinds, or a label inside
        # a bracket reads as an assignment to the type parameter.
        if assignment_binding is not None:
            prefix = src[:assignment_binding.start()]
            depth = sum(prefix.count(o) - prefix.count(c)
                        for o, c in (('{', '}'), ('[', ']'), ('(', ')')))
            if depth > 0:
                assignment_binding = None
        if var_for_binding or assignment_binding:
            raise ValueError(
                f"monomorphize: type parameter {tp!r} is used as a value/binding "
                f"name; cannot textually instantiate this template")


def _shadowed_spans(src: str, tp: str) -> list:
    """[start, end) char spans of any NESTED `fn`/`def NAME[...]` inside
    `src` whose OWN bracket-parameter list re-declares `tp` as one of ITS
    parameters — e.g. test_tracing.mojo's real shape: `def test_tracing
    [level, enabled]():` containing `async def test_tracing_add_two_of_them
    [enabled: Bool](...): ...`, itself containing `async def test_tracing_add
    [enabled: Bool, lhs: Int](...): ...` — THREE independent `enabled`
    bindings, only the outermost of which `monomorphize_source`'s caller is
    actually substituting.

    Blindly whole-word-substituting `tp` (e.g. `enabled` -> `True`)
    everywhere in `src`, as `monomorphize_source` did before this method
    existed, would rewrite a NESTED function's own bracket-parameter
    DECLARATION too (`[enabled: Bool, ...]` -> `[True: Bool, ...]`) — not a
    reference, a declaration -- producing flatly invalid Mojo syntax
    (`True` is not a legal parameter name), a real, hand-verified
    corruption risk this method exists to prevent (see bugs/CODEGEN_
    comptime_bracket_parametrized_function_calls_silently_wrong.md's
    test_tracing.mojo analysis, "monomorphizer substitutes level/enabled
    textually across the WHOLE extracted block — including inside test_
    tracing_add's own nested bracket declaration").

    Every span found here must be excluded from `tp`'s OUTER substitution
    (both the declaration AND the rest of that nested function's own body,
    where `tp` refers to the nested, independently-bound parameter, not the
    outer template's) — but is still exposed to substitution for any OTHER
    type param name that ISN'T shadowed there (`monomorphize_source` calls
    this once per type param, independently)."""
    spans = []
    e = re.escape(tp)
    # `async\s+` prefix optional: `async def NAME[...]` (a nested coroutine
    # with its own bracket params — test_tracing.mojo's real shape) is just
    # as much a re-declaration as a plain `def`/`fn`.
    for m in re.finditer(rf'(?m)^([ \t]*)(?:async\s+)?(?:fn|def)\s+\w+\s*\[[^\]]*\b{e}\b[^\]]*\]', src):
        indent = len(m.group(1))
        start = m.start()
        # End of this nested function: the first later line (blank lines
        # don't count) whose own indentation is <= this nested def's own
        # indentation — i.e. a dedent back to the enclosing scope or
        # beyond. No such line means the nested function runs to EOF.
        #
        # Searches the ORIGINAL `src` from `m.end()` via `Pattern.finditer`'s
        # own `pos` argument — NOT `src[m.end():]` (a fresh, sliced string).
        # `(?m)^` matches at an actual line start (position 0, or right
        # after a real `\n`) in whatever string it's matched against; a
        # slice starting mid-line (right after the declaration's own `]`,
        # e.g. still on the same line as `(a: Int, b: Int) -> Int:`) makes
        # ITS OWN start look like a false line-start to the regex engine,
        # which matched immediately there with indent=0 -- collapsing every
        # nested function's protected span down to just its own declaration
        # line and leaving its actual BODY (where the shadowed name is also
        # used, e.g. `test_tracing_add[enabled, 1](a)` inside `test_tracing
        # _add_two_of_them`'s body) still exposed to the outer substitution.
        # A hand-verified real bug caught by directly inspecting this
        # method's own span output against test_tracing.mojo's exact shape.
        end = len(src)
        _line_start_re = re.compile(r'(?m)^([ \t]*)\S')
        for lm in _line_start_re.finditer(src, m.end()):
            if len(lm.group(1)) <= indent:
                end = lm.start()
                break
        spans.append((start, end))
    return spans


def _sub_outside_spans(pattern: str, repl: str, src: str, spans: list) -> str:
    """`re.sub(pattern, repl, src)`, except inside `spans` (each an
    [start, end) char range, e.g. from `_shadowed_spans`) which are copied
    through untouched. `spans` need not be sorted or non-overlapping on
    entry (this method sorts and merges overlaps itself) — `_shadowed_spans`
    can return overlapping ranges for deeply-nested shadowing chains."""
    if not spans:
        return re.sub(pattern, repl, src)
    merged = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    out = []
    pos = 0
    for s, e in merged:
        out.append(re.sub(pattern, repl, src[pos:s]))
        out.append(src[s:e])   # untouched: a nested, shadowed scope
        pos = e
    out.append(re.sub(pattern, repl, src[pos:]))
    return ''.join(out)


def _stmt_bracket_delta(line: str) -> int:
    """Net bracket balance of one physical line, ignoring string literals and
    `#` comments.

    `_sub_variadic`'s statement neutralizer (pass 7) needs to know where a
    multi-line statement ENDS: a `comptime assert` whose expression or
    message is parenthesized, or an `__mlir_op` call with a broken argument
    list, opens brackets on its first line and closes them on a later one —
    the cumulative balance reaches zero exactly on the statement's last
    line. Ignoring strings is load-bearing, not hygiene: an assert message
    may itself carry brackets (`"Length of Coord ("`) and a backtick MLIR-op
    name may carry a bracketed argument (`__mlir_op.`index.cmp`[pred=...]`)
    — counting those would end the statement one or two lines past its real
    end and swallow live code. Triple-quoted docstrings are treated as plain
    string runs: a neutralized statement never spans one, so an unterminated
    run just contributes no balance for the rest of the line."""
    d = 0
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c in '\'"':
            q = line[i:i + 3] if line[i:i + 3] in ('"""', "'''") else c
            i += len(q)
            while i < n:
                if len(q) == 1 and line[i] == '\\':
                    i += 2
                    continue
                if line[i:i + len(q)] == q:
                    i += len(q)
                    break
                i += 1
            continue
        if c == '`':
            i += 1
            while i < n and line[i] != '`':
                i += 1
            i += 1
            continue
        if c == '#':
            return d
        if c in '([{':
            d += 1
        elif c in ')]}':
            d -= 1
        i += 1
    return d


def _sub_variadic(src: str, tp: str, items: list, element_map: dict = None,
                  self_element: str = None) -> str:
    """Substitute a VARIADIC type parameter (`*Ts`, measured 2026-10-21,
    part 4: `_ChainedIterator[*Ts: Iterator]` / `_ZipIterator[origin, *Ts]`,
    the `chain`/`zip` out-parameter factories' wrappers) for a LIST of
    concrete inner types.

    The body spells the parameter WITHOUT the star (`Self.Ts`), so the
    plain `Self.<param>` / bare-word passes (keyed on `*Ts`) never touch
    it — and a bare `Ts -> a, b` rewrite would corrupt every context
    (`Self.Ts[0].Element` -> `Self.a, b[0].Element`). The measured forms
    in the two wrapper families, each handled in turn:

    1. `*Self.Ts` / `*Ts` — the variadic UNPACK inside a bracket list
       (`Tuple[*Self.Ts]`, the where-clause `conforms_to(Tuple[*Ts], ...)`)
       -> the comma-joined inners.
    2. `Self.Ts[0]` / `Ts[0]` — INDEXED access on the inners tuple
       (`comptime Element = Self.Ts[0].Element`) -> the N-th inner.
    3. the zip `Element` expression — `Tuple[*TypeList[Trait=Iterator,
       Self.Ts.values]().map[Self._mapper]()]` where `_mapper[T] = T.
       Element` — the ELEMENTS of the inners, as the unpacked list.
    4. `comptime for <i> in range(Self.<M>.__len__()):` where `<M>` is a
       comptime member `= Tuple[*Self.Ts]` (after pass 1 its RHS is the
       concrete inners) — UNROLLED: the loop variable is a compile-time
       index into a FIXED FIELD tuple (the C representation is a struct
       with one field per inner — a runtime index has no lowering), so the
       header is replaced by N copies of the body with `<i>` bound to the
       literal 0..N-1 at the body's own indentation.
    5. `Self.<M>` — the remaining comptime-MEMBER references in TYPE
       positions (`var _iterators: Self._Iterators`, `-> Self.Element`)
       -> the member's (already-substituted) RHS.
    6. `<inner>.Element` -> that inner's ELEMENT mention, from
       `element_map` (the out-res seed knows each inner's element: the
       first container's element for `Self.Element = Self.Ts[0].Element`).

    Refusal, not guessing: an unrolled comptime-for whose range argument is
    not the measured `<Self.<M>.__len__()` shape, or a `Self.<M>` reference
    to a member with no single-line `comptime <M> = <RHS>` definition, is
    raised as ValueError — the caller (`_materialize`) turns that into a
    named refusal, the standard discipline for this area."""
    bare = tp[1:]
    join = ', '.join(items)
    # 1a. the unpack as a VARIADIC PARAMETER ANNOTATION (`*args: *Self.
    # element_types`): a parameter annotation is ONE type — the parser
    # reads exactly one `_parse_type_ann()` for it — so the comma-joined
    # list is wrong there in the one way a list is never wrong inside a
    # bracket argument list (`Tuple[*Self.element_types]` DOES want every
    # inner). The join left the SECOND inner as a spurious next-parameter
    # name, and an inner with its own bracket arguments (`ComptimeInt[3]`)
    # had its `[3]` skipped as a LIFETIME bracket, dropping the list's
    # COMMA — or, for the last inner, the parameter list's RPAREN — onto
    # the parameter-NAME position: `SyntaxError: 147:71: Expected NAME or
    # KW got COMMA` for `Coord[ComptimeInt[5], Int32, ComptimeInt[3],
    # Int64]` and `147:53: ... got RPAREN` for `Coord[Int,
    # ComptimeInt[1]]` (coord.mojo:323's `def __init__(out self, var
    # *args: *Self.element_types)`, emitted line 147 — the first
    # MULTI-inner variadic PARAMETER the stdlib has: every measured
    # wrapper spelled its inners in a bracket list, where the full join
    # is the right answer, so pass 1's two regexes never saw this
    # context). The `: *` prefix is the marker: an unpack whose text
    # immediately precedes a colon-and-star is a parameter annotation,
    # and the only legal Mojo unpack in an annotation position is the
    # variadic parameter's own. The annotation's text is otherwise inert
    # for the artifact — the TU's C signature for the `*args` slot comes
    # from `_signature_ctypes`' own `startswith('*')` branch (the packing
    # sentinel / `MojoList *`), never from the annotation — so the FIRST
    # inner is the honest single-type spelling (the wrapper families'
    # element convention is `Self.Ts[0]`; a one-inner instantiation
    # already degenerates `join` to exactly this text, byte for byte).
    src = re.sub(rf':\s*\*\s*Self\.{re.escape(bare)}\b', f': {items[0]}', src)
    src = re.sub(rf':\s*\*\s*(?<![\w.])' + re.escape(bare) + r'\b',
                 f': {items[0]}', src)
    # 1. the unpack
    src = re.sub(rf'\*\s*Self\.{re.escape(bare)}\b', join, src)
    src = re.sub(rf'\*\s*(?<![\w.])' + re.escape(bare) + r'\b', join, src)

    def _idx(m):
        k = int(m.group(1))
        if k >= len(items):
            raise ValueError(
                f'variadic {tp!r}: index {k} beyond its {len(items)} bindings')
        return items[k]

    # 2. the indexed access
    src = re.sub(rf'Self\.{re.escape(bare)}\[(\d+)\]',
                 lambda m: _idx(m), src)
    src = re.sub(rf'(?<![\w.]){re.escape(bare)}\[(\d+)\]',
                 lambda m: _idx(m), src)

    # 3. the zip Element expression (the TypeList over the inners, mapped
    # through the wrapper's own `_mapper` = `.Element`): `*TypeList[...]`
    # is the UNPACK of the element list — the leading star is consumed
    # (it is the unpack, not a pointer — `*Self.Ts` in pass 1 is the same
    # idiom in the inners position)
    src = re.sub(
        r'\*?\s*TypeList\[Trait=Iterator,\s*Self\.' + re.escape(bare) +
        r'\.values\]\(\)\.map\[Self\._mapper\]\(\)',
        ', '.join(f'{it}.Element' for it in items), src)

    # 4. the comptime-for unroll (before member expansion: the range
    # argument names the member, the body references the loop variable).
    # The body is captured by INDENT SCAN, not one greedy regex: the loop
    # body may CONTAIN sibling statements of the enclosing block (zip's
    # `__next__` nests its second comptime-for inside the try/except whose
    # OUTLINE sits at the same indent as the first loop's body), and a
    # `.*\n`-per-line capture swallows those, duplicating the whole
    # except-clause into every copy.
    members = dict(re.findall(
        r'comptime (\w+) = ([^\n]+)', src))
    lines = src.splitlines(keepends=True)
    out = []
    _i = 0
    _hdr_re = re.compile(
        r'^([ \t]*)comptime for (\w+) in range\(Self\.(\w+)\.__len__\(\)\):[ \t]*$')
    while _i < len(lines):
        m = _hdr_re.match(lines[_i])
        if not m:
            out.append(lines[_i])
            _i += 1
            continue
        _ind = len(m.group(1))
        var, member = m.group(2), m.group(3)
        rhs = members.get(member)
        if rhs is None or not re.match(r'Tuple\[', rhs.strip()):
            raise ValueError(
                f'variadic {tp!r}: comptime-for over {member}.__len__() '
                'whose member is not a single-line Tuple[...] definition')
        # TOP-LEVEL element count of the unpacked member RHS (after pass 1
        # it is the comma-joined concrete inners): a naive `split(',')`
        # miscounts when an inner's own bracket arguments carry commas —
        # measured 2026-10-22, gimplerunner `zip([0, 1], [2, 3])`: the
        # borrowed inners are `_ListIter[False, Int, ImmOrigin, True]`
        # (three nested commas each), so two inners read as eight and the
        # unroll refused, while the stdlib files' 1-argument owned inners
        # (`_ListIterOwned[String]`) read correctly and the 610 sweep never
        # saw the shape.
        _inner = rhs.strip()
        if _inner.startswith('Tuple['):
            _inner = _inner[len('Tuple['):]
        _inner = _inner.strip()
        while _inner.endswith(']'):
            _inner = _inner[:-1].rstrip()
        n, _depth = (1 if _inner.strip() else 0), 0
        for _ch in _inner:
            if _ch in '[(':
                _depth += 1
            elif _ch in '])':
                _depth -= 1
            elif _ch == ',' and _depth == 0:
                n += 1
        if n != len(items):
            raise ValueError(
                f'variadic {tp!r}: {member} has {n} elements, the call '
                f'binds {len(items)}')
        # Body: the run of lines indented STRICTLY deeper than the header
        # (blank lines ride along; the run ends at the first line whose
        # indent is back at or above the header's).
        body_lines = []
        _j = _i + 1
        while _j < len(lines):
            _ln = lines[_j].rstrip('\n')
            if _ln.strip() == '':
                body_lines.append(lines[_j])
                _j += 1
                continue
            if len(_ln) - len(_ln.lstrip(' ')) <= _ind:
                break
            body_lines.append(lines[_j])
            _j += 1
        while body_lines and body_lines[-1].strip() == '':
            body_lines.pop()
        # Every copy keeps the header's indentation level: the loop BODY
        # sat one level deeper than the header, and with the header gone
        # the copies take the header's place — the body text is de-
        # indented by that one level (its first statement's indent minus
        # the header's). A `continue` left behind by the unroll has no
        # loop to continue: the measured spelling (chain `bounds()`'s
        # `if self._idx > i: continue`, the guard at the SAME indent as
        # the rest of the body) means "SKIP this copy's rest when the
        # condition holds" — so the copy becomes `if not (<cond>):` +
        # the rest of the copy indented one level UNDER the guard.
        # Anything a `continue` could mean that this shape does not
        # cover is a refusal, not a guess.
        _body = ''.join(body_lines)
        _delta = 0
        for _b0 in body_lines:
            if _b0.strip():
                _delta = len(_b0) - len(_b0.lstrip(' ')) - _ind
                break
        if _delta > 0:
            _body = '\n'.join(
                _b[_delta:] if _b.strip() else _b
                for _b in body_lines) + ('\n' if body_lines and
                                         body_lines[-1].endswith('\n') else '')
        for _k in range(n):
            _c = re.sub(rf'(?<![\w.]){re.escape(var)}\b', str(_k), _body)
            _cl = _c.splitlines(keepends=True)
            # bottom-up: an outer transform's +4 must land on top of an
            # inner one already applied (nested guards nest correctly)
            for _li in [i for i, ln in enumerate(_cl)
                        if re.match(r'^[ \t]*continue[ \t]*$', ln)][::-1]:
                _ci = len(_cl[_li]) - len(_cl[_li].lstrip(' '))
                _dj = _li - 1
                _found = None
                while _dj >= 0:
                    _dl = _cl[_dj].rstrip('\n')
                    if _dl.strip() == '':
                        _dj -= 1
                        continue
                    _di = len(_dl) - len(_dl.lstrip(' '))
                    if _di <= _ci:
                        _mm = re.match(
                            r'^[ \t]*if ([^\n:]+):[ \t]*$', _cl[_dj])
                        if _mm:
                            _found = _dj
                    break
                if _found is None:
                    raise ValueError(
                        f'variadic {tp!r}: the unrolled body carries a '
                        '`continue` whose nearest non-deeper statement '
                        'is not an `if` guard')
                _cl[_found] = re.sub(
                    r'if ([^\n:]+):$', r'if not (\1):', _cl[_found])
                del _cl[_li]
                for _j2 in range(_li, len(_cl)):
                    if _cl[_j2].strip():
                        _cl[_j2] = '    ' + _cl[_j2]
            out.append(''.join(_cl))
        _i = _j
    src = ''.join(out)

    # 5. the remaining comptime-member references in type positions.
    # GATED on the RHS being a balanced, single-line, type-like mention:
    # the zip `Element` definition spans LINES (`Tuple[\n ... \n]`), and
    # the single-line capture would splice a dangling `Tuple[` into every
    # `Self.Element` use — a broken signature, not a substitution. An
    # unbalanced RHS is left for the `self_element` override (the out-res
    # seed computes the element mention explicitly) or for the honest
    # int64_t erasure, never a corrupted signature.
    if self_element is not None:
        src = re.sub(r'\bSelf\.Element\b', self_element, src)
    for mn, rhs in members.items():
        r = rhs.strip()
        if not re.match(r'^[A-Za-z_][\w .*,\[\]()\-]*$', r) or \
                r.count('[') != r.count(']'):
            continue
        src = re.sub(rf'\bSelf\.{re.escape(mn)}\b', r, src)

    # 6. the inner -> element mentions
    if element_map:
        for it, elem in element_map.items():
            src = re.sub(rf'\b{re.escape(it)}\.Element\b', elem, src)

    # 7. the unsafe-write / mlir-op / rebind / forget splices — the zip
    # `__next__`'s measured spelling after the unroll above — to the
    # lowerable forms: a plain subscript assignment (the tuple field's
    # constant-index lowering), a `pass` where the runtime action is a
    # no-op in this C representation (a by-value word/pointer slot has
    # nothing to deinit; the in-TU protocol's documented leak class), the
    # identity for `rebind_var[T](x)`, and a comment-out for the raw-MLIR
    # op and the `std.memory` forget (no lowering, nothing to do for a
    # by-value tuple local).
    def _unwrite(m):
        # the two indices are the same loop variable (the unroll bound
        # both to the same literal); if a future spelling disagrees,
        # leave the text for the honest downstream refusal
        if m.group(1) != m.group(2):
            return m.group(0)
        return f'res[{m.group(1)}] = next(self._values[{m.group(1)}])'

    src = re.sub(
        r'Pointer\(to=res\[(\d+)\]\)\.unsafe_write\(\s*'
        r'rebind_var\[type_of\(res\[\1\]\)\]\('
        r'next\(self\._values\[(\d+)\]\)\)\s*\)',
        _unwrite, src, flags=re.S)
    src = re.sub(r'Pointer\(to=res\[\d+\]\)\.unsafe_deinit_pointee\(\)',
                 'pass', src)
    src = re.sub(r'rebind_var\[[^\]]*\]\(((?:[^()]|\([^()]*\))*)\)', r'\1',
                 src)

    # The three statement neutralizers must replace the WHOLE logical
    # statement, not its first physical line. `[^\n]*$` stops at the end of
    # the line, so a statement broken across lines (a call with a broken
    # argument list, a `comptime assert` whose expression or message is
    # parenthesized) had only its first line turned into `pass`, and its
    # continuation lines were left in place — indented deeper than the block
    # the new `pass` closes, so the emitted file died at the first of them
    # with `SyntaxError: Unexpected INDENT('')`. Measured 2026-10-26 on the
    # four variadic stdlib generics: `Coord.__eq__`'s
    # `comptime assert Self.__len__() == Coord[*other_types].__len__(), ( ... )`
    # (coord.mojo:419 → failed at emitted line 244), `_RegTuple.__init__`'s
    # `__mlir_op.`lit.ownership.mark_initialized`( ... )` (coord.mojo:1606
    # → line 25), `UnsafeUnion.__init__`'s `comptime assert Self._is_element[
    # T ]()` (unsafe_union.mojo:194 → line 111) and `Variant._check`'s
    # `comptime assert ( ... ), "Type does not exist in Variant."`
    # (variant.mojo:560 → line 136). The statement ends on the line whose
    # cumulative bracket balance (strings/comments ignored — see
    # `_stmt_bracket_delta`) returns to zero; a balance that reaches EOF
    # without closing is malformed, refused rather than half-neutralized.
    # Single-line statements keep the old byte-for-byte output (same pad,
    # same `pass`, same trailing newline).
    _stmt_res = [
        re.compile(p)
        for p in (r'^[ \t]*__mlir_op\.[^\n]*$',
                  r'^[ \t]*std\.memory\.forget_deinit\([^\n]*$',
                  r'^[ \t]*comptime assert [^\n]*$')
    ]
    lines = src.splitlines(keepends=True)
    out = []
    _i = 0
    while _i < len(lines):
        _ln = lines[_i]
        _m = None
        for _r in _stmt_res:
            _m = _r.match(_ln)
            if _m:
                break
        if _m is None:
            out.append(_ln)
            _i += 1
            continue
        _pad = _ln[:len(_ln) - len(_ln.lstrip())]
        _depth, _j = 0, _i
        while True:
            _depth += _stmt_bracket_delta(lines[_j])
            if _depth <= 0:
                break
            _j += 1
            if _j >= len(lines):
                raise ValueError(
                    f'variadic {tp!r}: the statement at line {_i + 1} opens '
                    'brackets that never close; refusing to neutralize it')
        _last = lines[_j]
        out.append(_pad + 'pass' + ('\n' if _last.endswith('\n') else ''))
        _i = _j + 1
    src = ''.join(out)
    return src


def monomorphize_source(template_src: str, type_args: dict,
                        element_map: dict = None,
                        self_element: str = None) -> tuple:
    """Specialize a single `fn` OR `struct` generic template for concrete type
    args. Returns (mangled_name, concrete_source). Textual substitution: drop the
    `[params]` block, rename the definition, and replace each type-param
    identifier with its concrete type as a whole word — except inside a
    NESTED function that re-declares (shadows) that same type-param name as
    its own independent bracket parameter (see `_shadowed_spans`).

    `Self.<param>` is substituted as a UNIT, in a pass of its own that runs
    BEFORE the bare-word one, so the `Self.` qualifier is dropped along with
    the name it qualifies. `Self.T` inside `struct Box[T]` is the enclosing
    type's own name for the parameter `T`, so for the instantiation
    `Box[int64_t]` it denotes exactly `int64_t`; the bare-word pass alone
    could only rewrite its `T` and leave the `Self.` glued to the argument,
    producing `Self.int64_t` — a member name that means nothing, which
    `_mojo_type` then silently answered as `int64_t`. That silence is what
    made the whole `next(<user-defined iterator struct>)` family a declared
    red: stdlib's `_PeekableIterator[InnerIterator]` declares
    `var _inner: Self.InnerIterator` and `std/itertools`' iterators declare
    `var _inner: Self.InnerIteratorType`, so the monomorphized struct's field
    was boxed `int64_t` instead of `<iterator> *`, the receiver of
    `next(self._inner)` / `next(it)` had no resolvable struct type, and the
    `for`-loop over the same object degraded to `mojo_unsupported_iter`
    (see the user-iterator next() bug (doc deleted in db724c4d6)).
    Substituting the qualified form first also keeps the bare pass from
    double-substituting it — by then no `Self.<param>` text survives."""

    # CONSTANT FOLDING (part 4, measured 2026-10-21): the spliced wrapper
    # bodies reference `Int.MAX` (`_ZipIterator.bounds`: `var res_lower =
    # Int.MAX` / `res_upper.or_else(Int.MAX)`; `_ChainedIterator.bounds`:
    # `Int.MAX - final_lb`). In real Mojo those are COMPILE-TIME constants;
    # this codegen's class-ref fallback instead boxes the class as a NULL
    # object and dispatches a runtime getattr on it —
    # `_mojo_dispatch_getattr(0, "MAX")` — and the runtime has no class-
    # attribute table, so it raises `AttributeError: MAX` (measured on the
    # `test_zip_bounds` ladder: `Unhandled exception: AttributeError:
    # MAX`). The spliced bodies are new code emitted only by this path, so
    # folding the measured constant to its definitional literal here
    # (`Int.MAX` is 2**63-1) keeps the fix inside the out-res subpath —
    # the emitted C of every non-spliced file is untouched (their
    # `Int.MAX` still takes the class-ref path, byte-identical to a clean
    # master). `(?<![\w.])` keeps `UInt.MAX` (should one ever appear) out
    # of scope: a bare `str.replace` would corrupt it into
    # `U9223372036854775807`.
    template_src = re.sub(
        r'(?<![\w.])Int\.MAX\b', '9223372036854775807', template_src)

    # CONSTANT FOLDING (part 6, measured 2026-10-22, family C): the spliced
    # `_Product2.bounds` (std/itertools/itertools.mojo:169 — the ONE
    # `not X[1]` in the stdlib; `_Product3`/`_Product4.bounds` delegate to
    # an inner `_Product2`) guards the upper-bound formula with
    # `if not a_bounds[1] or not initial_b_bounds[1]` — a None-ness test on
    # the `Optional[Int]` slot 1 of the `*_bounds` tuples. This backend has
    # no value-level Optional representation: slot 1 flows as a raw int64
    # word through the runtime tuple, so the guard lowers to `word == 0` and
    # misreads an exhausted iterator's Some(0) count as None (measured on
    # the `test_product_bounds` ladder: at i=1 the a-iterator is exhausted,
    # a_bounds[1] = Some(0) = word 0, the guard fires, bounds() returns
    # (lower, None), and the test's `bounds()[1].value()` reads 0 where 1 is
    # expected — the exact emitted C: `_t23 = mojo_list_get_int (a_bounds,
    # 1); _t24 = _t23 == 0LL;`).
    #
    # The guard is dead for every measured instantiation: both `*_bounds`
    # values come from `_ListIter.bounds` (the product instantiations in the
    # sweep take List/Range/CopyableOwnedIter args, all list iterators),
    # which wraps a non-negative count in slot 1 UNCONDITIONALLY (`return
    # (iter_len, {iter_len})`) — it never emits a None there, so `not
    # Some(count)` is a compile-time false. Fold the guard to `if False:`
    # (the upper formula then runs unconditionally and is value-correct:
    # slot-1 words are the counts, and `or_else(0)` under this codegen's
    # None=0 word encoding is the identity — exactly or_else(0)).
    #
    # NOT a sentinel: INT64_MIN is not expressible as a `__GIMPLE`-safe C
    # literal — `_signed_int64_c_literal`'s own INT64_MIN form
    # `(-0x7FFFFFFFFFFFFFFFLL - 1)` is a hard gimple-frontend error
    # ("expected expression before '(' token") inside `__GIMPLE` functions,
    # and `bounds()` is one (measured minlit_test.c, 2026-10-22). A non-list
    # iterator arg (e.g. `_CountIterator`, whose default bounds() could put
    # a None in slot 1) would need a true value-level Optional
    # representation — the staged next mechanism.
    template_src = template_src.replace(
        "if not a_bounds[1] or not initial_b_bounds[1]:",
        "if False:",
    )
    m = head_match(template_src)
    if not m:
        raise ValueError("monomorphize: no generic `fn`/`struct name[...]` found")
    kind, name = m.group(1), m.group(2)
    mangled = mangle(name, type_args)

    # Guard against substituting a type param that's also used as a binding name
    # (silent miscompile otherwise — review finding #3).
    _check_no_value_shadow(template_src, list(type_args.keys()))

    # Drop the [type-params] block and rename the definition (fn or struct).
    src = template_src[:m.start()] + f"{kind} {mangled}" + template_src[m.end():]
    # A type parameter that is ITSELF spelled like a receiver convention
    # (`_ListIter[mut: Bool, ...]` — `mut` is both the parameter name and the
    # receiver convention): the bare-word pass must not rewrite the `mut` of a
    # receiver marker (`def __next__(mut self)`), or the marker is destroyed
    # and the method compiles with an EXTRA parameter glued to the receiver —
    # the C signature takes 2 args where the caller's `next(<struct>)`
    # dispatch passes 1, a hard gcc "too few arguments" error. The receiver
    # position is exactly `<modifier> self` (the modifier may sit on its own
    # line, as stdlib spells it), and only that occurrence is excluded.
    # (The parameter's other mentions — its own declaration block, docstring,
    # annotation use — are still substituted; the docstring rewrite is
    # cosmetic and codegen-irrelevant.)
    # Substitute each type parameter with its concrete type (whole-word),
    # skipping any nested scope that shadows this specific name. The
    # `Self.<param>` pass runs FIRST and consumes those occurrences whole.
    # A LIST value is a VARIADIC binding (`*Ts` -> every remaining call
    # argument) and takes the dedicated pass instead: the body spells the
    # parameter without the star, so the plain passes would never reach it.
    for tp, concrete in type_args.items():
        if isinstance(concrete, (list, tuple)):
            src = _sub_variadic(src, tp, list(concrete), element_map,
                                self_element)
            continue
        spans = _shadowed_spans(src, tp)
        if tp in _RECEIVER_MODS:
            spans = spans + [
                (m.start(), m.end())
                for m in re.finditer(rf'\b{re.escape(tp)}\s+(?=\bself\b)', src)
            ]
        src = _sub_outside_spans(rf'\bSelf\.{re.escape(tp)}\b', str(concrete),
                                 src, spans)

    # Note: reflect[Type].name() inside t-strings is now handled in the codegen
    # (mojo/backend_gimple/emit_exprs.py:_lower_TstringLiteral) by folding
    # the expression at comptime when possible, or deferring to runtime otherwise.
        # `(?<!\.)`: a MEMBER NAME of a dotted access is not a reference to
        # this template's parameter. `struct BitSet[size: Int]` spells
        # `comptime if resized_from.size < Self.size:` in its cross-size
        # copy constructor (stdlib/std/collections/bitset.mojo:192/213):
        # `Self.size` is this instantiation's own size and the unit pass
        # above already consumed it, but `resized_from.size` is the SOURCE
        # instance's size — a member read whose name merely happens to be
        # spelled like the parameter. Rewriting it glued the concrete value
        # onto the dot (`resized_from.128`), and the lexer's FLOAT
        # alternative (`\.\d...`) then read `.128` as a single FLOAT token —
        # so the re-parse of the monomorphized .mojo file died on the first
        # such line with `Expected COLON got FLOAT('.128')` (measured 2026-
        # 10-26 on BitSet_4_size_3_128.mojo:86 — EVERY BitSet[N] hit it,
        # since the constructor is in every instantiation), while the
        # un-rewritten spelling parses cleanly. The lookbehind only sees a
        # dot that PRECEDES the parameter, so a dotted TYPE PREFIX
        # (`var _inner: T.Element` — the `_check_no_value_shadow` annotation
        # case, where `T` is the parameter and `.Element` follows it) is
        # still rewritten exactly as before.
        #
        # `(?![ \t]*=(?!=))`: a KEYWORD LABEL of a bracket/call argument is
        # not a reference to this template's parameter, either. The stdlib
        # SIMD struct spells its reduction entry points
        # `self.reduce[max[dtype=Self.dtype], size_out]()` (simd.mojo:3106;
        # `min[dtype=Self.dtype]` at 3146) — the `dtype` before the `=` is
        # the CALLEE's comptime-parameter name, a label, and the unit pass
        # above has just rewritten its VALUE (`Self.dtype` -> the concrete
        # arg) beside it. Rewriting the label too produced
        # `max[exp.dtype=exp.dtype]` (for the `__pow__` call site's
        # `SIMD[exp.dtype, self.length]` spelling) — and, identically,
        # `max[Float32=Float32]` for the fully concrete `SIMD[Float32, 8]`:
        # EVERY SIMD instantiation hit the same line, and the re-parse died
        # with `Expected RBRACKET got ASSIGN('=')` where the label's `=`
        # sat inside the outer `reduce[...]` argument list (measured
        # 2026-10-27 on SIMD_5_dtype_14_exp_....mojo:2662, the reduce_max
        # body: template line 3106 is generated line 3106-445+1). A label is
        # the parameter immediately followed by a single `=` (the `(?!=)`
        # tail keeps a `==` comparison — where the parameter IS a reference
        # — substitutable); `[ \t]*` rather than `\s*` so a parameter at
        # end of line whose NEXT line begins a `=` (an annotation with a
        # wrapped default) is still a reference and still rewritten.
        src = _sub_outside_spans(
            rf'(?<!\.)\b{re.escape(tp)}\b(?![ \t]*=(?!=))', str(concrete),
            src, spans)

    # Handle reflect[Self.T].name() and reflect[Self.T].base_name() inside t-strings
    # specifically for get_type_name() methods in OptionalReg and similar structs.
    # Pattern: return String(t"OptionalReg[{reflect[Self.T].name()}]")
    # After Self.T substitution with DevT: return String(t"OptionalReg[{reflect[DevT].name()}]")
    # We replace the entire t-string with a plain string: "OptionalReg[DevT]"
    # Use simple string replacement for reliability
    for tp, concrete in type_args.items():
        concrete_str = str(concrete)
        base_name = concrete_str.split('[')[0] if '[' in concrete_str else concrete_str
        
        # Only handle simple type arguments
        if (re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', concrete_str)
                and concrete_str not in {'Int', 'Float64', 'Float32', 'Bool', 'Int8', 'Int16', 'Int32', 'Int64',
                                       'UInt8', 'UInt16', 'UInt32', 'UInt64', 'NoneType', 'String', 'StaticString',
                                       'DType', 'dtype', 'CompilationTarget'}):
            # Exact t-string patterns to replace
            # Original: t"OptionalReg[{reflect[DevT].name()}]"
            # Replacement: "OptionalReg[DevT]"
            tstring_name = f't"OptionalReg[{{reflect[{concrete_str}].name()}}]"'
            replacement_name = f'"OptionalReg[{concrete_str}]"'
            src = src.replace(tstring_name, replacement_name)
            
            # Also handle base_name
            tstring_base = f't"OptionalReg[{{reflect[{concrete_str}].base_name()}}]"'
            replacement_base = f'"OptionalReg[{base_name}]"'
            src = src.replace(tstring_base, replacement_base)

    # General handler for structs with t-string get_type_name() methods
    # This replaces t-strings that can't be evaluated at C compile time
    src = _handle_tstring_get_type_name(mangled, src, type_args)
    
    # Workaround for Coord.write_repr_to method
    src = _handle_coord_write_repr_to(mangled, src)
    
    # Workaround for ComptimeInt.write_repr_to method
    src = _handle_comptime_int_write_repr_to(mangled, src)

    return mangled, src


def _handle_tstring_get_type_name(mangled: str, src: str, type_args: dict) -> str:
    """Handle t-string get_type_name methods for known structs.
    
    For concrete instantiations, replace t-string with concrete string.
    For generic instantiations, replace with plain string concatenation.
    """
    # Extract type arguments from mangled name
    mangled_type_args = _extract_type_args_from_mangled(mangled)
    if not mangled_type_args:
        return src
    
    # Define handlers for each struct type
    struct_handlers = {
        'SIMD': {
            'prefix': 'SIMD_',
            'params': ['dtype', 'length'],
            'template': 'SIMD[{dtype}, {length}]',
            'generic_template': 'SIMD[{dtype}, {length}]',  # Same format, but values may be generic
        },
        'IndexList': {
            'prefix': 'IndexList_',
            'params': ['size', 'element_type'],
            'template': 'IndexList[{size}, {element_type}]',
            'generic_template': 'IndexList[{size}, {element_type}]',
        },
        'ComptimeConditional': {
            'prefix': '_ComptimeConditional_',
            'params': ['T', 'engaged'],
            'template': 'ComptimeConditional[{T}]',
            'generic_template': 'ComptimeConditional[{T}]',
            'source_name': 'ComptimeConditional',  # Name as it appears in source
        },
        'Optional': {
            'prefix': 'Optional_',
            'params': ['T'],
            'template': 'Optional[{T}]',
            'generic_template': 'Optional[{T}]',
        },
        'OptionalReg': {
            'prefix': 'OptionalReg_',
            'params': ['T'],
            'template': 'OptionalReg[{T}]',
            'generic_template': 'OptionalReg[{T}]',
        },
    }
    
    # Find matching struct handler
    handler = None
    for name, h in struct_handlers.items():
        if mangled.startswith(h['prefix']):
            handler = h
            break
    
    if not handler:
        return src
    
    # Build the format values from mangled type args
    format_values = {}
    is_concrete = True
    for param in handler['params']:
        val = mangled_type_args.get(param)
        if val is None:
            # Try to get from type_args dict (original type_args passed to monomorphize)
            val = str(type_args.get(param, ''))
        if val:
            format_values[param] = val
            # Check if value is generic (contains . or starts with lowercase)
            if '.' in val or (val and val[0].islower()):
                is_concrete = False
        else:
            format_values[param] = f'<{param}>'
            is_concrete = False
    
    # Generate replacement string
    if is_concrete:
        replacement_str = handler['template'].format(**format_values)
    else:
        # For generic, escape dots to avoid issues in generated code
        escaped_values = {k: v.replace('.', r'\.') for k, v in format_values.items()}
        replacement_str = handler['generic_template'].format(**escaped_values)
    
    # Replace the get_type_name method
    struct_name = handler.get('source_name', handler['prefix'].rstrip('_'))
    # Pattern captures up to the newline after docstring, NOT the indentation before return
    pattern = rf'(    @staticmethod\n    def get_type_name\(\) -> String:\n        """.*?"""\n)        return String\(t"{re.escape(struct_name)}\[[^"]*"\)'
    replacement_body = f'        return String("{replacement_str}")\n'
    src = re.sub(pattern, r'\1' + replacement_body, src, flags=re.DOTALL)
    
    return src


def _handle_coord_write_repr_to(mangled: str, src: str) -> str:
    """Workaround for Coord.write_repr_to t-string with self interpolation."""
    if mangled.startswith('Coord_'):
        # Pattern: t"Coord({self})".write_to(writer)
        # Replace with a simple String constructor
        src = re.sub(
            r't"Coord\(\{self\}\)"\.write_to\(writer\)',
            'String("Coord").write_to(writer)',
            src
        )
    return src


def _handle_comptime_int_write_repr_to(mangled: str, src: str) -> str:
    """Workaround for ComptimeInt.write_repr_to t-string with self.value() interpolation."""
    if mangled.startswith('ComptimeInt_'):
        # Pattern: t"ComptimeInt[{self.value()}]()".write_to(writer)
        # Replace with a simple String constructor
        src = re.sub(
            r't"ComptimeInt\[\{self\.value\(\)\}\]\(\)"\.write_to\(writer\)',
            'String("ComptimeInt").write_to(writer)',
            src
        )
    return src


# Receiver-convention spellings a type parameter may be named after (the
# parser's ownership vocabulary, fire_compiler's `_CONV_*` sets plus the
# transfer/move spellings). `monomorphize_source` must protect a
# `<param> self` receiver marker when the parameter is spelled like one of
# these, and `instantiate` folds that guard into the CAS key (a pre-guard
# cache entry for such a template carries the corrupted `True self` form).
_RECEIVER_MODS = frozenset(
    {'mut', 'inout', 'out', 'var', 'owned', 'read', 'ref', 'imm',
     'borrowed', 'borrow', 'delete'})


def _instance_target(arch) -> str:
    """The canonical FOREIGN arch `arch` names, or '' for the host / unset.

    Returning '' for the host is what keeps the host path byte-identical: the
    toolchain and object verification below are no-ops for it, so `compile_fn`
    and `instantiate` compute exactly the keys and run exactly the compiles they
    did before a target existed. Every artifact check compares in ONE spelling
    (`target_arch.normalize_arch`, which folds `aarch64`/`arm64` and
    `amd64`/`x86_64`)."""
    if not arch:
        return ''
    want = target_arch.normalize_arch(arch)
    return '' if want == target_arch.normalize_arch(None) else want


def _object_toolchain(gcc, arch=None) -> tuple:
    """(driver, object flags, C++ flags) for an elaborated instance built for `arch`.

    The host answer is `(gcc, _OBJ_FLAGS, _CPP_FLAGS)` — exactly what every call
    used before this existed — so host CAS keys and argv do not move. A foreign
    target goes through `build_stdlib_dylib._module_toolchain_for`, the same
    seam `build()` uses for module objects, so an instance object and the
    module objects around it are compiled by the same MEASURED driver for the
    target arch:

    * gimple path — the seam's module flags carry `-fgimple`, which is what
      makes them the gimple path's flags by definition: the answer is
      today's, this module's `_OBJ_FLAGS`/`_CPP_FLAGS` plus the target flags
      under the driver `gimple_driver_for` measured for `arch`.
    * clang fallback — no `-fgimple` in the seam's flags: on this host
      `gcc-mp-15` accepts `-arch x86_64` and emits an arm64 object while
      `/usr/bin/gcc` rejects `-fgimple`, so the seam measured Apple clang
      instead. The C side takes `build_stdlib_dylib.clang_module_flags` —
      the ONE clang flag definition — minus `-D__MOJO_STDLIB_MODE__`, the
      one flag this module's tuples have never carried (an instance unit is
      not a stdlib-mode unit; its host flags say so). The C++ side keeps
      `_CPP_FLAGS` plus the target flags: C++ never carried `-fgimple`, and
      its driver was already the measured `toolchain_for` one at the compile
      site in `instantiate`.

    Either way a wrong-arch object is never published under a foreign key:
    the seam refuses naming the target when nothing can target it,
    `_target_extra_flags` keeps its own refusal off Darwin, and
    `_verify_object_target` reads the arch back out of every object before
    publication. `build_stdlib_dylib` is imported INSIDE the function: it
    imports `gimple_codegen`, which imports this module, so a module-level
    import would be a cycle."""
    extra = _target_extra_flags(arch)
    if not extra:
        return gcc, _OBJ_FLAGS, _CPP_FLAGS
    import build_stdlib_dylib as _bsd
    driver, module_flags = _bsd._module_toolchain_for(
        _instance_target(arch), gcc)
    if '-fgimple' in module_flags:
        return driver, _OBJ_FLAGS + extra, _CPP_FLAGS + extra
    clang_flags = tuple(
        f for f in _bsd.clang_module_flags(_instance_target(arch))
        if f != '-D__MOJO_STDLIB_MODE__')
    return driver, clang_flags, _CPP_FLAGS + extra


def _verify_object_target(path: str, arch=None) -> None:
    """Refuse an instance object that came out for the wrong architecture.

    The compile says which `-arch` it was given; the artifact is what decides.
    `build_stdlib_dylib._arch_or_die` reads the arch back out of the file (the
    same check module objects get), so a driver that silently ignored the flag
    cannot put a host object on a foreign link line — and this runs inside the
    CAS `build()` closure, before the bytes are returned for publication, so the
    wrong-arch object never reaches the CAS under the foreign key. The host path
    is a no-op: the host is what the driver emits."""
    tgt = _instance_target(arch)
    if not tgt:
        return
    import build_stdlib_dylib as _bsd
    _bsd._arch_or_die(path, tgt, 'generic-instance object')


def compile_fn(fn_src: str, gcc: str = None, prelude_text: str = '',
               arch: str = None) -> tuple:
    """Compile a concrete (non-generic) single-`fn` source to a CAS-cached object,
    keyed by its content. Used for overload instances (slice 4). Returns
    (object_path, hit).

    `prelude_text` is source placed ahead of the function, the same kind of
    preamble an elaborated generic instance gets (see `instantiate`): an
    overload's body can read a module-level `comptime` constant exactly as a
    generic's can, and this unit carries it otherwise (measured: an overload
    body reading `comptime BIAS = 3` emitted `x + 0`). Folded into the key
    only when it is non-empty, so every overload whose home module supplies
    nothing keeps its exact key and cached object.

    `arch` is the target the object is FOR (None/unset = the host), exactly as
    for `instantiate`: an overload instance is a real object on the dylib's link
    line, so a foreign build must not link a host-arch one. The host path keeps
    the same driver, flags and key."""
    gcc = gcc or find_gcc()
    gcc, objflags, _cppflags = _object_toolchain(gcc, arch)
    m = re.search(r'\b(?:fn|def)\s+(\w+)', fn_src)
    name = m.group(1) if m else 'fn'
    key = cas.instantiation_key(
        fn_src, {'__fn__': name}, None, gcc, objflags,
        extra=(('comptime_v1', prelude_text) if prelude_text else None))
    unit = prelude_text + fn_src

    def build():
        # The unit exports exactly `name` (the overload's own symbol): no module
        # qualifier and no overload suffix are added on top of it.
        gen = GimpleGen(emit_entry_points=False, module_name=name, no_mangle=(name,),
                        arch=arch)
        c = gen.gen_module(Parser(py_tokenize(unit)).parse_module())
        with cas.StagingDir('mojo_ovl_') as wd:
            cf, of = os.path.join(wd, name + '.c'), os.path.join(wd, name + '.o')
            with open(cf, 'w') as f:
                f.write(c)
            subprocess.run([gcc, *objflags, '-c', '-o', of, cf], check=True)
            _verify_object_target(of, arch)
            with open(of, 'rb') as f:
                return f.read()

    return cas.get_or_build(key, '.o', build)


_IN_PROGRESS: set = set()
# Current nesting depth of instantiation builds (for the optional MOJO_ELAB_LOG
# diagnostic). Deep-but-finite concrete cascades are fine; the thing that must
# never happen is instantiating with non-concrete (symbolic) type args, which is
# guarded at the call site (GimpleGen._elaborate_generic_call / _is_concrete_type_arg).
ELAB_DEPTH: list = [0]


#: `module name -> CAS object path` for the modules an ISOLATED instance unit
#: imports (or '' when the module could not be built). Keyed by
#: `cas.instantiation_key`, so a compiler change or a module change busts it.
_INSTANCE_MODULE_OBJECTS: dict = {}


def _instance_import_modules(import_text: str) -> list:
    """The modules an instance unit's import text names, in order, deduped."""
    out = []
    for _m in re.finditer(r'(?m)^from\s+([\w.]+)\s+import\b', import_text or ''):
        _mod = _m.group(1)
        if _mod not in out:
            out.append(_mod)
    return out


def _target_extra_flags(arch) -> tuple:
    """The flags that move an object compile to `arch`, beyond the host's.

    `()` for `arch=None` and for the host's own arch, so every key and argv
    that has no foreign target is exactly the one it was before the target
    existed. A foreign arch on Darwin adds `-arch <arch>` (the same rule
    `build_stdlib_dylib` uses for the dylib). A foreign arch OFF Darwin is
    refused: `arch_flags` is empty there, and an empty tuple would build the
    HOST's object under a key that claims the foreign target.
    """
    if arch is None:
        return ()
    want = target_arch.normalize_arch(arch)
    if want == target_arch.normalize_arch(None):
        return ()
    if platform.system() != 'Darwin':
        raise ValueError(
            f"monomorphize: cannot build generic instances for {want!r} on "
            f"{platform.system()}: only the host architecture is supported "
            f"off Darwin")
    return target_arch.arch_flags(arch)


def _instance_module_object(gen, module: str, gcc: str, flags: tuple,
                            arch=None):
    """The CAS object for `module` compiled STANDALONE, or None.

    An isolated instantiation unit carries only its home module's import LINES,
    so a plain call to an imported function binds to that module's own symbol —
    and nothing in the program defines it, because the only importer is a module
    whose code exists nowhere but inside this instance unit (measured: the
    `Sort` chain's Span instance calls `std_bit_mask_splat_5a67e9` /
    `debug_assert` / `unsafe_memcpy`, none of which any translation unit
    defined). Compiling the module on its own and linking that object is the
    same answer the root's own inline import gives, one level down.

    Deliberately narrow: only the modules the unit's (already narrowed) import
    text names, one object each, memoised in `_INSTANCE_MODULE_OBJECTS` and in
    the CAS by module path + compiler fingerprint. A module that does not
    compile yields None and the caller keeps today's behaviour (a dangling
    extern) rather than failing the instantiation.

    `build_stdlib_dylib` is imported INSIDE the builder: it imports
    `gimple_codegen`, which imports this module, so a module-level import would
    be a cycle.

    `arch` is the target this object is FOR, exactly as for the instance object
    that links it: the caller passes the same measured driver and flags, and
    the object is read back the same way, so a host-arch module object cannot
    reach a foreign link line either."""
    src_path = ''
    src_text = ''
    try:
        src_path, src_text, _mn = gen._parsed_import(module)
    except Exception:
        return None
    if not src_path or not src_text:
        return None
    try:
        key = cas.instantiation_key(
            'instance-module-object\x1f' + module + '\x1f' + str(src_path),
            {}, None, gcc, flags)
    except Exception:
        return None
    if key in _INSTANCE_MODULE_OBJECTS:
        _memo = _INSTANCE_MODULE_OBJECTS[key]
        if not _memo:
            return None
        # The memoised module object's OWN dependencies ride along on
        # every call: a different unit gen may link this object next, and
        # its `_link_objects` is where the caller records link needs.
        for _d in _memo[1]:
            if _d and _d != _memo[0] and _d not in gen._link_objects:
                gen._link_objects.append(_d)
        return _memo[0]

    _deps_box: dict = {}

    def build():
        import build_stdlib_dylib as _bsd
        _c = _bsd.compile_module_to_c(src_text, src_path,
                                      module.replace('.', '_'),
                                      arch=getattr(gen, '_target_arch', None))
        # The objects THIS module's elaborated generic calls produced
        # (`compile_module_to_c` records its gen's `_link_objects` in
        # `_LAST_INSTANCE_OBJECTS`): the module object only DECLARES those
        # callees (`std.sys._build`'s `is_defined["DEBUG"]()` instance and
        # kin), so without recording them here the object links against
        # symbols nothing on the caller's link line defines — measured:
        # `_is_defined_4_name_17__...DEBUG...` undefined from
        # `_std_sys__build_is_debug_build` in the prelude-`sort` program,
        # one level below the instance whose TU recorded the module
        # object. Recorded as a `.links` sidecar under the same key,
        # exactly as `instantiate` records a unit's own dependencies, so
        # a cache hit can hand them back without recompiling.
        _deps_box['links'] = json.dumps(
            list(_bsd._LAST_INSTANCE_OBJECTS or [])).encode()
        with cas.StagingDir('mojo_modobj_') as _wd:
            _cf = os.path.join(_wd, 'm.c')
            _of = os.path.join(_wd, 'm.o')
            with open(_cf, 'w') as _f:
                _f.write(_c)
            subprocess.run([gcc, *flags, '-c', '-o', _of, _cf], check=True)
            _verify_object_target(_of, arch)
            with open(_of, 'rb') as _f:
                return _f.read()

    try:
        _path, _hit = cas.get_or_build(key, '.o', build)
    except Exception:
        _INSTANCE_MODULE_OBJECTS[key] = ''
        return None
    if _hit and cas.lookup(key, '.links') is None:
        # Built before the sidecar existed (or a crash between the two
        # publishes): rebuild once to learn the dependency list, leaving
        # the object itself published by the same build.
        _path = cas.publish(key, '.o', build())
    if 'links' in _deps_box:
        cas.publish(key, '.links', _deps_box['links'])
    _deps: tuple = ()
    _lpath = cas.lookup(key, '.links')
    if _lpath is not None:
        try:
            with open(_lpath, 'rb') as _f:
                _deps = tuple(str(x) for x in json.loads(_f.read().decode()))
        except Exception:
            _deps = ()
    for _d in _deps:
        if _d and _d != _path and _d not in gen._link_objects:
            gen._link_objects.append(_d)
    _INSTANCE_MODULE_OBJECTS[key] = (_path, _deps)
    return _path


def _sibling_fingerprints(template_src: str, generic_paths) -> list:
    """(name, source digest) for each generic FUNCTION in `generic_paths` that
    `template_src` calls — bracketed (`ident[7](x)`) or bare (`ident(x)`) —
    sorted by name.

    Such a call compiles to an extern call to that callee's own instantiation,
    so the template's object depends on the callee's source. Both spellings
    count, because both are resolved from `generic_paths` (see
    emit_resolve._elaborate_generic_call): a bare `ident(x)` may name a
    non-generic overload, in which case the digest folded here buys nothing
    but a rebuild — key hygiene, not a behaviour change. A name that is merely
    mentioned (an attribute `obj.ident(`, a string) is not a call; the
    template's OWN definition (`def ident[...]`) is not either, which the
    `(?<!def )` lookbehind excludes — without it every template would depend
    on itself."""
    if not generic_paths:
        return []
    out = []
    for name in sorted(generic_paths):
        pat = (r'(?<![\w.])(?<!def )(?<!fn )' + re.escape(name)
               + r'(?=\[|\s*\()')
        if re.search(pat, template_src):
            out.append((name, cas.file_digest(generic_paths[name])))
    return out


def instantiate(template_src: str, type_args: dict, comptime_args: dict = None,
                gcc: str = None, nested_defs: list = None,
                renames: list = None, conformance_bases: dict = None,
                origin_module: str = None, generic_paths: dict = None,
                links_out: list = None, import_text: str = '',
                generic_struct_paths: dict = None,
                arch: str = None) -> tuple:
    """Instantiate template_src for type_args, via the shared CAS.
    Returns (mangled_name, object_path_or_None, hit, cpp_object_path_or_None)
    — both object results are PATHS into the CAS (cas.get_or_build's own
    return convention: an artifact path, not its bytes), matching the
    existing `object_path_or_None` contract exactly.

    `nested_defs` / `renames` splice nested-struct definitions into the
    translation unit (see the note at the splice site below): each entry of
    `nested_defs` is a monomorphized, mangled-named struct definition to
    place AHEAD of the template, and each `(raw, mangled)` pair of `renames`
    is rewritten throughout the template (and the nested defs) so a by-value
    nested field resolves to the real layout. Both fold into the CAS key, so
    a nested instantiation never collides with the plain one of the same
    (template, type_args).

    `conformance_bases` is an optional {name: [base names/exprs]} map of
    struct/trait declarations visible to the instantiation, used to fold
    `conforms_to(...)` in comptime conditions inside the instantiated body.

    `origin_module` (optional) is the name of the module that declares the
    template's structs; it names them in diagnostics only and is not part of
    the CAS key, since a diagnostic never produces an artifact.

    `generic_paths` is the {name: source path} map of the generic functions
    visible to the CALLER. A template that calls one of them cannot be built
    without it: the isolated translation unit has no definition of the callee,
    so the nested call would stub to 0. With it, that call is elaborated in the
    isolated unit, and the callee's own object (which it links against) is
    reported through `links_out`, which the caller must link in. Each such
    callee's source digest is folded into the key (`_sibling_fingerprints`);
    a template with no such call keeps its exact key and builds exactly as
    before, with nothing reported.

    `generic_struct_paths` ({base name: source path}) are the GENERIC STRUCTS
    the template's own PARAMETER annotations mention, so the isolated unit can
    materialize them instead of erasing each mention to its builtin C type (an
    erased `Span[Int, MutOrigin]` parameter kept the unqualified
    `Span_unsafe_ptr` call and nothing defined it; part 5 of
    the prelude-`sort` instance-chain work). Registered on the unit's generator
    before it compiles, and folded into the CAS key with their source digests —
    the same reasoning as `_sibling_fingerprints`, because a changed struct
    source changes the unit's meaning without changing its text.

    `arch` is the TARGET architecture the instance's objects are built for
    (`target_arch.normalize_arch` spelling; None means the host). The host arch
    and None produce exactly the flags and key they always did. A foreign arch
    selects the driver `build_stdlib_dylib._module_toolchain_for` MEASURED
    for that arch (`_object_toolchain`: the gimple driver where one can
    target it, else the measured clang fallback with its flag set), adds the
    target flags to every object compile this call makes (the unit's object,
    its `.cpp.o`, and each sibling-module object it links), reads each emitted
    object's arch back (`_verify_object_target`) before it can be published,
    and is folded into the CAS key, so a foreign object never shares an entry
    with the host's and a host object can never be served for a foreign
    target.

    `cpp_object_path` is non-None exactly when the instantiated template
    contains a nested `async def`/generator this codegen compiles to a real
    C++20 coroutine translation unit (GimpleGen.generated_cpp, populated by
    the SAME gen_module() call that produces the ordinary GIMPLE `.c` side —
    see gen_module's own preamble-assembly step) — test_locks.mojo's/test_
    tracing.mojo's own shape (`test_tracing[level, enabled]()` containing
    `async def test_tracing_add[...](...): ...`). Compiled with g++ (C++20)
    into its own object, CAS-cached under the SAME instantiation key as the
    `.c` side but a distinct `.cpp.o` extension (cas.get_or_build's `(key,
    ext)` pair already supports this — no new storage layer needed, just a
    second extension under the identical key). The caller must link this
    object in (in addition to the `.o`) via a C++-aware link driver
    (g++, or gcc + `-lstdc++`) — see gimple_codegen.py's `_link_needs_cxx`
    and driver.py's own handling of it.

    Before this, `build()` only ever asked for `gen`'s ordinary `.c` output
    — `gen.generated_cpp` was silently discarded entirely, so ANY generic
    whose body needed a coroutine translation unit either corrupted (via
    monomorphize_source's blind textual substitution touching a nested,
    shadowed bracket-parameter declaration — see monomorphize_source's own
    `_shadowed_spans` handling) or produced a `.c` that referenced an
    async-unit symbol nothing ever defined (an undefined-symbol link
    failure, or — before gimple_codegen.py's own upfront nested-async
    detection was added — a much worse SILENT placeholder-`0` miscompile;
    see bugs/CODEGEN_comptime_bracket_parametrized_function_calls_
    silently_wrong.md's test_tracing.mojo analysis)."""
    gcc = gcc or find_gcc()
    # The target: `_object_toolchain` returns exactly `(gcc, _OBJ_FLAGS,
    # _CPP_FLAGS)` for the host/None (so the key and argv are unchanged), and
    # for a foreign arch the driver `_module_toolchain_for` measured (gimple
    # where one targets it, else the clang fallback) plus the matching flag
    # set. `_instance_target`/`_verify_object_target` read the target back
    # out of the object before it can be published under the foreign key.
    gcc, _obj_flags, _cpp_flags = _object_toolchain(gcc, arch)
    # Check where clause constraints before instantiation
    try:
        import elaborate as _elab
        _elab.check_where_clauses('', template_src, type_args or {})
    except Exception as e:
        if 'ConformanceError' in str(type(e)) or getattr(e, '__class__', None) and 'Conformance' in e.__class__.__name__:
            raise
    mangled, concrete = monomorphize_source(template_src, type_args)
    # A nested generic-struct TYPE ARGUMENT (a mention like `_ListIter[True,
    # Int, ...]` substituted for the template's parameter) does not resolve in
    # the isolated translation unit: a fresh GimpleGen has no registration for
    # it, so a BY-VALUE field `var _inner: _ListIter[...]` erases to int64_t —
    # one word where the layout is three — and every method the wrapper calls
    # on it (`next(self._inner)`) falls into the `next`-on-unresolvable-
    # receiver refusal. `nested_defs` splices the nested struct's own
    # monomorphized DEFINITION (fields + methods, already renamed to its
    # mangled name by monomorphize_source) ahead of the template, and
    # `renames` rewrites each nested mention in the template body to that
    # mangled name, so the by-value field gets the real layout and the method
    # calls resolve against the definition in the same TU. (The
    # explicit-bracket path's established behaviour — the mangled nested name
    # erases to int64_t/pointer inside the isolated body — stands for
    # pointer-only uses, which are ABI-harmless; this splice is what a by-
    # value use needs. See Elaborator.elaborate_generic_struct's `nested`.)
    # CAS-key guard for the receiver-marker fix in monomorphize_source: a
    # template whose parameter list is named after a receiver convention
    # (`_ListIter[mut: Bool, ...]`) monomorphizes to DIFFERENT text than it
    # did before that fix (the `<param> self` marker is preserved instead of
    # rewritten to the concrete value) — but the pre-fix output is keyed on
    # the SAME (template, type_args) content. Any such entry cached before
    # the fix (a `True self`-corrupted `__next__` with an extra parameter)
    # would be served to this build and link as the wrong signature. The
    # guard is a deterministic function of (template, type_args), so folding
    # it into the key material reroutes ONLY the affected instantiations to a
    # fresh entry; every other plain instantiation keeps its exact v1 key and
    # its cached object.
    _recv_guard = any(_tp in _RECEIVER_MODS for _tp in (type_args or {}))
    _nested_extra = None
    if nested_defs or renames or _recv_guard:
        # Longest mention first: a nested mention CONTAINS its deeper
        # mentions verbatim, so replacing the inner one first would break the
        # outer match (`A[B[C]]` — rename `B[C]` first and `A[B[C]]` no
        # longer matches as a whole).
        for _raw, _repl in sorted(renames or [], key=lambda r: -len(r[0])):
            concrete = concrete.replace(_raw, _repl)
        _defs = []
        for _d in (nested_defs or []):
            for _raw, _repl in sorted(renames or [], key=lambda r: -len(r[0])):
                _d = _d.replace(_raw, _repl)
            _defs.append(_d)
        concrete = '\n'.join(_defs) + '\n' + concrete
        _nested_extra = (tuple(renames or []), tuple(_defs), _recv_guard)
    # A `conforms_to` condition in an instantiation's comptime checks is
    # decided from declared bases that live outside the instantiated fragment;
    # the bases must therefore be part of the content key so a fix that makes
    # a previously-undecidable condition decidable cannot be served a stale
    # cached artifact.
    _conf_extra = None
    if conformance_bases and 'conforms_to' in template_src:
        try:
            _conf_items = tuple(sorted(
                (k, tuple(v) if isinstance(v, list) else v)
                for k, v in conformance_bases.items()))
            _conf_extra = ('conforms_to_v1', _conf_items)
        except Exception:
            _conf_extra = ('conforms_to_v1',)
    if _conf_extra is not None:
        _nested_extra = (_nested_extra, _conf_extra) if _nested_extra is not None else _conf_extra
    # The sibling generics this template calls (see `_sibling_fingerprints`).
    # Folded only when there ARE such calls, so every other instantiation keeps
    # its exact key and its cached object.
    _sib = _sibling_fingerprints(template_src, generic_paths)
    if _sib:
        _sib_extra = ('siblings_v1', tuple(_sib))
        _nested_extra = ((_nested_extra, _sib_extra) if _nested_extra is not None
                         else _sib_extra)
    # The generic STRUCTS this template's parameter annotations mention: their
    # NAMES are registered on the unit's generator (the unit's text does not
    # change — the annotation text is already in it), so the key must cover them
    # and their sources or a changed struct source would replay a stale object.
    _gs_paths = dict(generic_struct_paths or {})
    if _gs_paths:
        _gs_items = tuple(sorted(
            (str(_k), cas.file_digest(_v)) for _k, _v in _gs_paths.items()))
        _gs_extra = ('generic_structs_v1', _gs_items)
        _nested_extra = ((_nested_extra, _gs_extra) if _nested_extra is not None
                         else _gs_extra)
    if import_text:
        # The unit's imports are part of its text, so they are part of its key, and
        # they lead the unit: a call to an imported name binds to the real import.
        _nested_extra = (_nested_extra, ('imports', import_text))
        concrete = import_text + concrete
    key = cas.instantiation_key(template_src, type_args, comptime_args, gcc,
                                _obj_flags, extra=_nested_extra)

    _log = os.environ.get('MOJO_ELAB_LOG')
    if _log:
        with open(_log, 'a') as _f:
            _re_entrant = ' RE-ENTRANT' if key in _IN_PROGRESS else ''
            _f.write(f"{ELAB_DEPTH[0]:3d} instantiate {mangled}  targs={type_args}{_re_entrant}\n")

    # Recursive generic (e.g. a self-referential instantiation, or a mutual cycle
    # A→B→A): the symbol is already being built by an outer frame. Return it without
    # rebuilding to break the cycle — the outer frame contributes the .o; this
    # reference just needs the (already-known) mangled symbol. Its signature is
    # recovered from the concrete source by the caller, not from the object.
    if key in _IN_PROGRESS:
        return mangled, None, True, None

    # Smuggled out of build() (cas.get_or_build's contract is a single
    # bytes-returning build_fn keyed by one (key, ext) pair — the cpp side,
    # when present, is published separately below via a second, explicit
    # cas.publish/lookup pair under the SAME key but a different ext,
    # rather than teaching cas.get_or_build a multi-artifact return shape
    # for this one caller).
    _cpp_bytes: dict = {}
    _ret_bytes: dict = {}
    _links_data: dict = {}
    _asserts_bytes: dict = {}

    def build():
        # The instantiated function is already uniquely named (mangled); don't
        # overload-suffix it, or the caller's reference (info['symbol'] = mangled)
        # won't match the definition.
        with cas.StagingDir('mojo_inst_') as wd:
            # Several of gen_module's own passes (notably the "Async closures/
            # functions NESTED INSIDE A TOP-LEVEL FUNCTION" pass — a nested
            # `async def` with its OWN comptime bracket params, test_tracing.
            # mojo's real `test_tracing_add[enabled, lhs](...)`/`test_tracing_
            # add_two_of_them[enabled](...)` shape) are gated on `self.
            # _current_filename` being a REAL, readable path (`if _gsrc:` after
            # `open(self._current_filename).read()`) — they re-read the source
            # textually (for a bracket-parameter type-annotation scan
            # `monomorphize_source` doesn't preserve in the AST). Previously
            # never set here at all, so EVERY such pass silently no-opped for
            # an elaborated fragment specifically (never for an ordinary
            # top-level module compile, which always sets this) — a nested
            # async-with-comptime-params inside a generic fell all the way
            # through to gen_module's own final "still unsupported" whole-
            # module refusal, honest but wrong (the mechanism to actually
            # compile it already existed, it just never saw this source at
            # all). Write the CONCRETE (already-monomorphized) source to a
            # real file and point `_current_filename` at it — the exact same
            # convention module_may_have_supported_generator/build_executable
            # use for the top-level module's own file.
            # The mangled SYMBOL is the function's C name and may be arbitrarily
            # long — a comptime LIST argument mangles by value, e.g.
            # `polynomial_evaluate[...459 chars of coefficients...]` from
            # `std.math._exp_taylor`. The scratch FILES here are not the symbol:
            # cap their names (a >255-byte component is ENAMETOOLONG, which the
            # caller's broad elaboration decline swallowed into a silent stub —
            # measured on `exp(1.0)` -> 1.0). The hash keeps distinct long names
            # on distinct files; the symbol itself is untouched.
            _fname = mangled if len(mangled) <= 200 else (
                'inst_' + hashlib.sha256(mangled.encode()).hexdigest()[:32])
            mfile = os.path.join(wd, _fname + '.mojo')
            with open(mfile, 'w') as f:
                f.write(concrete)
            # `module_name=''`, NOT `module_name=mangled`. This is load-bearing and
            # was a real defect (measured 2026-10-02): a struct method's C symbol
            # is composed as `{home-module}_{Struct}_{method}{overload_suffix}`
            # (`mojo/middle/funcs_shared.py::_struct_method_qualifier`), and
            # passing `mangled` as the module name made the instantiation TU emit
            #
            #     MoveOnly_Int64_MoveOnly_Int64___init__      <- what the TU defined
            #
            # while the CALLER — `_register_generic_struct`, which declares
            # `extern void MoveOnly_Int___init__ (MoveOnly_Int *, int64_t);` and
            # keys `func_return_types` on the same bare name, because a
            # materialized generic struct has no entry in `_imported_struct_home`
            # and therefore no qualifier — declared
            #
            #     MoveOnly_Int___init__                        <- what the caller wants
            #
            # Two names, one link. Verified by linking `test/collections/
            # test_array.mojo`'s generated C against its own CAS instantiation
            # object: `ld: undefined _MoveOnly_Int___init__`. So every generic
            # struct this elaborator had ever materialized produced an artifact
            # that could not link, and `compile_stdlib.py` (`gcc -fsyntax-only`)
            # cannot see it. The top-level function needs no qualifier either and
            # is protected by `no_mangle` below, so `''` changes nothing about it
            # (`empty_Int` measures identical before and after).
            gen = GimpleGen(emit_entry_points=False, module_name='', no_mangle={mangled},
                            arch=arch)
            gen._current_filename = mfile
            # Compiling a monomorphized instantiation elaborates every method body
            # in the concrete struct, including `@__allow_legacy_custom_self_type`
            # overloads whose `self` type specializes on a different instantiation
            # than this one. Those overloads often carry `comptime assert(False)`
            # / `constrained[False]` poison-pill guards that are correct when the
            # overload is selected but false-positive hard errors when compiled
            # out of context here (diagnostics missing-validation work).
            # Mark the gen so the backend can suppress such inapplicable-overload
            # diagnostics without hiding real diagnostics in normal compilation.
            gen._is_elaborated_instantiation = True
            if conformance_bases:
                gen._conformance_bases_extra = dict(conformance_bases)
            # Diagnostics only (never the artifact or its CAS key): the module that
            # declares the template's structs, so a diagnostic names `mod::Struct`
            # rather than the instantiation's own mangled file name.
            gen._diag_module_name = origin_module
            if _sib:
                # The caller's generic templates, so a bracketed call to one of them
                # inside this body is elaborated here rather than stubbed to 0.
                gen._sibling_generic_paths = dict(generic_paths)
            if _gs_paths:
                # The generic STRUCTS the template's own PARAMETER annotations name,
                # so this unit can materialize a mention instead of erasing it to the
                # builtin C type. Registered on the unit's generator, not spliced
                # into its text: the annotation is already written in the text, and
                # what was missing was the SOURCE that makes `Span[...]` an
                # elaborable struct here (an erased `Span` parameter left the
                # unqualified `Span_unsafe_ptr` call with nothing defining it).
                gen._imported_generic_structs.update(_gs_paths)
            _outer_targs = list(_exprtypes._SUBSTITUTED_TYPE_ARGS)
            _exprtypes._SUBSTITUTED_TYPE_ARGS.extend(
                str(v) for v in (type_args or {}).values())
            try:
                c = gen.gen_module(Parser(py_tokenize(concrete)).with_filename(mfile).parse_module())
            finally:
                _exprtypes._SUBSTITUTED_TYPE_ARGS[:] = _outer_targs
            # The defining unit's OWN return decision for the instantiated
            # function (an annotation, or the body's inferred type when the
            # template has none). Recorded so the caller declares the call site
            # with the same type the definition has — see `defined_return_ctype`.
            _ret_bytes['data'] = (gen.func_return_types.get(mangled) or '').encode()
            # A method whose `comptime assert` is false for THIS instance was built as a trap
            # instead of failing the instance (see emit_stmts._comptime_assert_fail); the
            # diagnostics travel with the object so a caller that calls the method can raise.
            _asserts_bytes['data'] = json.dumps(
                dict(getattr(gen, '_deferred_method_asserts', None) or {}), sort_keys=True).encode()
            # Every object this body's nested instantiations produced: the caller
            # links them, because this `.o` only declares the callees. Recorded for
            # EVERY unit, EMPTY list included, so a missing `.links` sidecar means
            # "never recorded" rather than "no dependencies" — the hit path below
            # rebuilds such an entry once, which is what keeps a unit that
            # materialized a generic STRUCT (a `Span[X, o]` parameter annotation,
            # part 5's step 4) from silently losing its dependency object (measured:
            # 0 Span symbols defined, three undefined).
            # The imported MODULES this unit calls into (see
            # `_instance_module_object`): their own objects define the externs the
            # unit declares. Appended here, before the `.links` sidecar is written,
            # so the caller links them transitively like any other dependency.
            for _imod in _instance_import_modules(import_text):
                _iobj = _instance_module_object(gen, _imod, gcc, _obj_flags, arch)
                if _iobj and _iobj not in gen._link_objects:
                    gen._link_objects.append(_iobj)
            _links_data['links'] = json.dumps(list(gen._link_objects)).encode()
            # `MOJO_LINKS_DEBUG=1` traces what each unit says it must link: the
            # identity of the generator that produced the list and its contents, so
            # a dependency that never reaches a caller can be followed from the unit
            # that was supposed to record it (part 5 of
            # the prelude-`sort` link chain). Inert without the variable.
            if os.environ.get('MOJO_LINKS_DEBUG'):
                sys.stderr.write('BUILD %s gen=%s nobj=%d links=%r\n' % (
                    mangled[:36], hex(id(gen)), len(gen._link_objects),
                    [str(x).split('/')[-1][:10] for x in gen._link_objects]))
            cfile, ofile = os.path.join(wd, _fname + '.c'), os.path.join(wd, _fname + '.o')
            with open(cfile, 'w') as f:
                f.write(c)
            # The gcc stderr travels in the exception. `check=True` raises
            # CalledProcessError, which carries no output, so a build that failed
            # here reported only "Command ... returned non-zero exit status 1" —
            # and the caller that most needs it (`_ensure_generic_struct`, which
            # elaborates a struct into a constructor call) turned it into a
            # silently different program. See that function's own comment.
            #
            # ...and a gcc killed by a signal is RETRIED, because this one step is
            # the only impure thing in `elaborate_generic_struct` and it is impure
            # in a way that has produced a one-off: on an 18-worker sweep every
            # worker spawns gcc for every instantiation it needs, and a `gcc -c`
            # killed by the OS is not the same failure as a `gcc -c` that rejected
            # the source. The build is CONTENT-KEYED and DETERMINISTIC
            # (`cas.instantiation_key` covers the template source, the type args,
            # the gcc and the flags), so a rejection repeats exactly and a retry
            # cannot turn a red into a green; it can only catch a transient. The
            # loop below therefore stops at once on a positive exit.
            #
            # Only a transient is retried: a child killed by a signal (negative
            # returncode on POSIX). A positive exit is gcc REJECTING the source,
            # which is deterministic — the retry reproduces the same stderr, so
            # it only tripled the diagnostics ("attempt 2 of 3 ... error: ...")
            # without catching anything (three `error:` lines on stderr for one
            # defect, each followed by a build that still exited 0). Such a
            # rejection is raised on the first attempt.
            # Every failed attempt's stderr is kept and printed with the final
            # exception, so a retried transient is still visible.
            _OBJ_ATTEMPTS = 3
            _cc = None
            _seen_err: list = []
            for _attempt in range(_OBJ_ATTEMPTS):
                _cc = subprocess.run([gcc, *_obj_flags, '-c', '-o', ofile, cfile],
                                     capture_output=True, text=True)
                if _cc.returncode == 0:
                    break
                _seen_err.append(f"attempt {_attempt + 1}: "
                                 + (_cc.stderr or _cc.stdout or '<no output>')[-1200:])
                if _cc.returncode > 0:
                    break
            if _cc.returncode != 0:
                _tries = len(_seen_err)
                raise RuntimeError(
                    f"gcc -c failed for the monomorphized {mangled} "
                    f"(exit {_cc.returncode}, {_tries} attempt"
                    f"{'s' if _tries != 1 else ''}); generated C "
                    f"is at {cfile}\n" + '\n---\n'.join(_seen_err))
            # Inside the build closure: a wrong-arch object must never be returned
            # for publication under the foreign key.
            _verify_object_target(ofile, arch)
            if gen.generated_cpp:
                # The C++20 companion is a real link input too, so it follows the
                # same target as the `.c` side: a foreign build needs a C++ driver
                # that targets it, or the dylib carries a host-arch companion.
                gxx = find_gxx()
                _tgt = _instance_target(arch)
                if _tgt:
                    import build_stdlib_dylib as _bsd
                    gxx = _bsd.toolchain_for(_tgt)[1]
                cppfile = os.path.join(wd, _fname + '_async.cpp')
                cppofile = os.path.join(wd, _fname + '_async.o')
                with open(cppfile, 'w') as f:
                    f.write(gen.generated_cpp)
                subprocess.run([gxx, *_cpp_flags, '-c', '-o', cppofile, cppfile], check=True)
                _verify_object_target(cppofile, arch)
                with open(cppofile, 'rb') as f:
                    _cpp_bytes['data'] = f.read()
            with open(ofile, 'rb') as f:
                return f.read()

    _IN_PROGRESS.add(key)
    ELAB_DEPTH[0] += 1
    try:
        # A hard guard on nested elaboration depth. Deep-but-finite concrete
        # cascades are fine; an uninstantiable recursive generic must fail in
        # bounded work rather than loop. Mirrors modular's
        # --elaboration-max-depth (default 128).
        _ELAB_MAX_DEPTH = 128
        if ELAB_DEPTH[0] > _ELAB_MAX_DEPTH:
            raise RuntimeError(
                f'elaborator expansion is {ELAB_DEPTH[0]} levels deep - '
                f'infinite recursion?')
        obj, hit = cas.get_or_build(key, '.o', build)
        if hit and cas.lookup(key, '.links') is None:
            # A `.o` with no link record (a crash between the two publishes, or an
            # entry from before the record existed): the object alone cannot say
            # what it must link against, so build it again. Every entry built from
            # now on carries the sidecar, empty included, so this costs one
            # rebuild per object once.
            obj = cas.publish(key, '.o', build())
        if 'links' in _links_data:
            cas.publish(key, '.links', _links_data['links'])
        if links_out is not None:
            _links_path = cas.lookup(key, '.links')
            if _links_path is not None:
                # The TRANSITIVE closure, not just this unit's own list: a
                # dependency's own `.links` names what IT needs, and nothing
                # else flattens that (the caller adds one level). Without the
                # closure a materialized struct's object stayed one hop away
                # from the root's link line — measured: the Span instance object
                # was reachable only through `sort`'s dependency list, so the
                # program defined 0 Span symbols and left three undefined.
                with open(_links_path, 'rb') as f:
                    _roots = json.loads(f.read().decode())
                _seen_links = set()
                _queue = [str(x) for x in _roots]
                while _queue:
                    _lo = _queue.pop(0)
                    _lkey = os.path.splitext(os.path.basename(_lo))[0]
                    if _lkey in _seen_links:
                        continue
                    _seen_links.add(_lkey)
                    if _lo not in links_out:
                        links_out.append(_lo)
                    _ldep = cas.lookup(_lkey, '.links')
                    if _ldep is None:
                        continue
                    try:
                        with open(_ldep, 'rb') as f:
                            _queue.extend(str(x) for x in json.loads(f.read().decode()))
                    except Exception:
                        continue
        if not hit:
            # First build of this instantiation, and it genuinely needed a
            # coroutine unit: publish it now (build() already ran above).
            if 'data' in _cpp_bytes:
                cas.publish(key, '.cpp.o', _cpp_bytes['data'])
            cas.publish(key, '.ret', _ret_bytes['data'])
            cas.publish(key, '.asserts', _asserts_bytes['data'])
        elif cas.lookup(key, '.ret') is None:
            # An entry built before the `.ret` sidecar existed: its object is
            # still the right one, but nothing records the return type. Build
            # once more to learn it, and publish only the missing artifacts,
            # leaving the existing `.o` untouched.
            build()
            if 'data' in _cpp_bytes and cas.lookup(key, '.cpp.o') is None:
                cas.publish(key, '.cpp.o', _cpp_bytes['data'])
            cas.publish(key, '.ret', _ret_bytes['data'])
            cas.publish(key, '.asserts', _asserts_bytes['data'])
        # A PATH (cas.lookup's own return convention), not bytes — matches
        # `obj` above exactly, so callers can treat both uniformly (e.g.
        # gimple_codegen.py's `_link_objects`, ultimately passed straight
        # to a linker command line / cas.file_digest(path), never read as
        # in-memory bytes anywhere on that path).
        cpp_obj = cas.lookup(key, '.cpp.o')
        with open(cas.lookup(key, '.ret')) as _f:
            _DEFINED_RET[mangled] = _f.read() or None
        _ap = cas.lookup(key, '.asserts')
        if _ap is not None:
            with open(_ap) as _f:
                _DEFERRED_ASSERTS[mangled] = json.loads(_f.read() or '{}')
        else:
            _DEFERRED_ASSERTS[mangled] = {}
    finally:
        ELAB_DEPTH[0] -= 1
        _IN_PROGRESS.discard(key)
    return mangled, obj, hit, cpp_obj


# mangled name -> the C return type its defining unit gave it, recorded by
# `instantiate` in this process (the CAS keeps it as the `.ret` sidecar).
_DEFINED_RET: dict = {}

# mangled instantiation name -> {method C symbol: diagnostic} for each method whose
# `comptime assert` is false for that instance and was built as a trap, recorded by
# `instantiate` (the CAS keeps it as the `.asserts` sidecar).
_DEFERRED_ASSERTS: dict = {}


def deferred_asserts(mangled: str) -> dict:
    """{method C symbol: diagnostic} of the instance `mangled`'s methods that were
    built as traps because their `comptime assert` is false for it (see
    `_DEFERRED_ASSERTS`); empty when there are none."""
    return dict(_DEFERRED_ASSERTS.get(mangled) or {})


def defined_return_ctype(mangled: str):
    """The C return type the defining unit gave the instantiation `mangled`
    (`'int64_t'`, `'void'`, ...), as recorded by the most recent `instantiate`
    of that name in this process; None if there is none (a re-entrant cycle).

    The defining unit is the authority. A template with no return annotation
    gets its return type from its body (gen_func's inference), so reading the
    annotation alone declared the call site `void` and dropped the value."""
    return _DEFINED_RET.get(mangled)
