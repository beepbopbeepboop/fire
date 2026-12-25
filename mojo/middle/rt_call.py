"""Argument representation for calls to runtime (C) functions.

GCC does not type-check the arguments of a call in a `__GIMPLE` function and
does not convert them: an `int` variable passed to an `int64_t` parameter
arrives with garbage in its upper 32 bits, and an integer passed to a `double`
parameter arrives in the wrong register (the call-argument hole).  So the
emitter must convert, and to convert it must know two things
that no call site is trusted to state: the parameter's real C type (from the
runtime headers, `rt_sigs.RT_SIGS`) and the argument's declared C type.

This module answers "does this argument need a conversion statement?" for the
scalar representations.  It deliberately says nothing about pointers or about
int64_t-erased values: those are semantic conversions and belong to
`_emit_call`'s own ladder.
"""
from mojo.middle.rt_sigs import RT_SIGS
from mojo.middle.types import TypeLattice

# The three CLASS labels `_SCALAR_CLASS` stores. They are not C type
# spellings: `'int'` here means "the integer class", and `_Bool`, `char`,
# `int8_t`, `int64_t` and `long` all map to it. Naming them keeps a class
# comparison from reading as a type test (the stage-4 ratchet counts the
# latter, and `is_c_int` would answer for the C spelling, not the class).
_CLASS_BOOL = 'bool'
_CLASS_INT = 'int'
_CLASS_FLOAT = 'float'

# C scalar spelling -> width in bits.
_SCALAR_BITS: dict[str, int] = {
    '_Bool': 1,
    'char': 8, 'int8_t': 8, 'uint8_t': 8,
    'int16_t': 16, 'uint16_t': 16,
    'int': 32, 'int32_t': 32, 'uint32_t': 32,
    'int64_t': 64, 'uint64_t': 64, 'long': 64, 'size_t': 64,
    'float': 32, 'double': 64,
}

# C scalar spelling -> 'bool' | 'int' | 'float'.
_SCALAR_CLASS: dict[str, str] = {
    '_Bool': 'bool',
    'char': 'int', 'int8_t': 'int', 'uint8_t': 'int',
    'int16_t': 'int', 'uint16_t': 'int',
    'int': 'int', 'int32_t': 'int', 'uint32_t': 'int',
    'int64_t': 'int', 'uint64_t': 'int', 'long': 'int', 'size_t': 'int',
    'float': 'float', 'double': 'float',
}


def is_runtime_function(fname: str) -> bool:
    """Is `fname` declared by a runtime header (`rt_sigs.RT_SIGS`)?

    The question a name PREFIX cannot answer: the compiler's own modules are
    `mojo/middle/...`, so their C symbols are `mojo_middle_*`,
    `mojo_backend_gimple_*` and `mojo_tsolve_*`, and `startswith('mojo_')` took
    them for runtime helpers (which are box-aware and so were handed a
    `dict.get` None-box unconverted)."""
    return fname in RT_SIGS


def rt_param_types(fname: str) -> list[str]:
    """Parameter C types of runtime function `fname` ('...' marks a variadic
    tail); [] when `fname` is not a runtime function or takes no parameters."""
    sig = RT_SIGS.get(fname)
    if sig is None:
        return []
    out: list[str] = []
    i = 1
    while i < len(sig):
        out.append(sig[i])
        i += 1
    return out


def arg_needs_repr_cast(param: str, declared: str) -> bool:
    """Must a variable declared `declared` be converted by its own cast
    statement before it is passed to a parameter of type `param`?

    True only when both are scalars of a different class or width.  Same
    width, different signedness is the same register and the same bits, so it
    needs nothing."""
    if param == declared:
        return False
    pc = _SCALAR_CLASS.get(param)
    dc = _SCALAR_CLASS.get(declared)
    if pc is None or dc is None:
        return False
    if pc == _CLASS_BOOL:
        # Never convert TO `_Bool` by a cast: in C `(_Bool) 2` is 1, but GCC
        # reads a GIMPLE cast by the left side's type and a conversion to a
        # 1-bit type keeps the low bit, so `(_Bool) 2` would be 0.  Truthiness
        # is a comparison (`x != 0`), and that is the caller's to emit.
        return False
    if pc == _CLASS_INT and dc == _CLASS_BOOL:
        # A `_Bool` variable holds 0 or 1 in a full register, so passing it
        # to an integer parameter is already the right bits.  Left alone on
        # purpose: tests pin `mojo_repr_bool (b)` with the `_Bool` itself.
        return False
    if pc != dc:
        return True
    return _SCALAR_BITS[param] != _SCALAR_BITS[declared]


def compare_widen_side(ats: str, bts: str) -> int:
    """Which operand of a comparison between two declared scalar types must be
    cast to the other's type: 1 = the left one (to `bts`), 2 = the right one (to
    `ats`), 0 = neither (same type, or either is not a scalar).

    The narrower is widened to the wider, an integer to a float, and a `_Bool`
    to an integer. Class-string logic on `str`-annotated parameters, in this
    module where the tables are plain globals: the same decision spelled in
    `emit_resolve._binop_operands` through `rt_call._SCALAR_CLASS.get(..)` and
    an untyped `TypeLattice.is_c_float(class)` answered 'neither' in the
    compiled compiler, so `abs(-3)` compared an `int` literal temp with an
    `int64_t` zero without the `(int64_t)` cast."""
    if ats == bts:
        return 0
    if ats not in _SCALAR_CLASS or bts not in _SCALAR_CLASS:
        return 0
    ac: str = _SCALAR_CLASS[ats]
    bc: str = _SCALAR_CLASS[bts]
    a_float: bool = ac == _CLASS_FLOAT
    b_float: bool = bc == _CLASS_FLOAT
    a_bool: bool = ac == _CLASS_BOOL
    b_bool: bool = bc == _CLASS_BOOL
    a_int: bool = ac == _CLASS_INT
    b_int: bool = bc == _CLASS_INT
    abits: int = _SCALAR_BITS[ats]
    bbits: int = _SCALAR_BITS[bts]
    a_up: bool = (b_float and not a_float) or (ac == bc and abits < bbits) or (a_bool and b_int)
    if a_up:
        return 1
    b_up: bool = (a_float and not b_float) or (ac == bc and bbits < abits) or (b_bool and a_int)
    if b_up:
        return 2
    return 0


def bool_into_int_needs_cast(want: str, declared: str) -> bool:
    """Is a variable declared `declared` (a `_Bool`) an operand of arithmetic
    whose result type is `want` (an integer scalar), so that it needs its own
    widening cast?  The class-string form of
    `TypeLattice.is_c_int(class(want)) and is_cpp_bool(class(declared))`, which
    answered False in the self-hosted compiler (`is_cpp_bool` reaches
    `Type.is_cpp_bool` through an untyped receiver) and dropped the
    `(int)_t` casts of `(a == b) + c`.  Membership + indexed read, not `.get`:
    a miss there is a truthy box in the compiled compiler."""
    if want not in _SCALAR_CLASS:
        return False
    if declared not in _SCALAR_CLASS:
        return False
    wc: str = _SCALAR_CLASS[want]
    dc: str = _SCALAR_CLASS[declared]
    return wc == _CLASS_INT and dc == _CLASS_BOOL


def arg_needs_word_cast(param: str, declared: str) -> bool:
    """Is this a pointer parameter handed a variable DECLARED `int64_t` (a
    pointer travelling as a word), or an `int64_t` parameter handed a declared
    pointer?  Same register, same bits; the cast only makes the statement say
    what it does, so GIR's verifier (and a reader) can see it."""
    if param == declared:
        return False
    if TypeLattice.ends_with_star(param) and TypeLattice.is_word(declared):
        return True
    if TypeLattice.is_word(param) and TypeLattice.ends_with_star(declared):
        return True
    return False


def copy_needs_cast(dst: str, src: str) -> bool:
    """Must `dst_var = src_var;` be written `dst_var = (dst) src_var;`, given
    the two variables' declared types?

    GCC's GIMPLE verifier rejects a copy between two scalars of different
    class or width ("non-trivial conversion"), and between an integer and a
    pointer.  A `_Bool` into an integer needs the cast here (unlike a call
    argument, a copy IS verified).  Nothing is ever cast to `_Bool`; see
    `arg_needs_repr_cast`.

    Same-width signedness is NOT exempt here, unlike at a call argument:
    `arg_needs_repr_cast`'s "same register, same bits" reasoning holds where
    GCC does not type-check arguments, but a copy IS a `var_decl` conversion
    and GCC rejects `int64_t_dst = uint64_t_src;` outright ("non-trivial
    conversion in 'var_decl'", measured on `LinkedList[UInt64]`'s
    `maybe_pop` return through the Optional ctor's int64_t word temp -- the
    build died at linked_list.mojo's `deinit_with` line). The explicit cast
    is bit-preserving, so every scalar-to-scalar copy between different
    declared spellings takes it."""
    if dst == src:
        return False
    if _SCALAR_CLASS.get(dst) == _CLASS_BOOL:
        return False
    if dst in _SCALAR_CLASS and src in _SCALAR_CLASS:
        return True
    if arg_needs_word_cast(dst, src):
        return True
    # Two different pointer spellings (e.g. char* -> MojoList*, or
    # MojoBoundMethod* -> void*) are incompatible in C/GIMPLE; emit an
    # explicit cast so the assignment is well-typed.
    if TypeLattice.ends_with_star(dst) and TypeLattice.ends_with_star(src):
        return True
    return False
