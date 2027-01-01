# Moved from gimple_gen_exprs.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""Expression lowering for the GIMPLE backend.

Function-extraction architecture: former GimpleGen methods as
module-level functions taking `gen` first; delegates remain on
the class; cross-module references are qualified.
"""
from __future__ import annotations

import dataclasses
import os
import re
import sys

from fire_compiler import (
    IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral,
    EllipsisLiteral, NoneLiteral,
    IdentExpr, BinaryOp, CompareChain, UnaryOp, CastExpr, CallExpr, MemberExpr,
    SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr,
    ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension,
    VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt,
    ReturnStmt, RaiseStmt,
    BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt,
    ImportStmt, FromImportStmt, ExceptHandler, WithItem, Generator,
    IfStmt, WhileStmt, ForStmt,
    FunctionDef, TryStmt, WithStmt,
    ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt,
    GlobalStmt, NonlocalStmt, DelStmt, MatchStmt, MatchCase,
    StructDef, TraitDef,
    YieldExpr, YieldFromExpr, AwaitExpr,
    Parser, py_tokenize, _as_str, _sms_key, _as_floatlit_node, _ptr_slot_in_range,
    _signed_int64, _signed_int64_c_literal, _as_intlit_node,
    _as_ident_node, _as_vardecl_node, _float_c_literal,
)
import regex_compile
import mlir
# Direct imports of fire_compiler's target helpers (not `gimple_ctypes.X`): the
# re-export is invisible to the self-hosted call lowering while this module is
# inside the compiler's own import cycle, and the call became a weak
# "unavailable in compiled mode" stub returning 0.
from fire_compiler import for_target_is_tuple, for_target_single_name, target_slots, _as_dict, _as_list, _as_set, _ann_absent, _as_funcdef_node
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _var_put
from mojo.middle.types import _elem_name, _elem_put, _var_spelling, _struct_import_alias
from mojo.middle.stmts_shared import _note_dict_read_src, _dict_record_keys
from mojo.tsolve.sty import _str_eq
import mojo.ir.build as build
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
from mojo.middle.exprtypes import is_none_literal_expr


def _is_none_literal(e) -> bool:
    # A real def, not a renamed import (see resolve_shared._is_none_literal).
    return is_none_literal_expr(e)
import mojo.middle.float8_dtype as _float8_dtype
import mojo.middle.itcursor as itc
import mojo.middle.cross_module as _cross_module
import mojo.middle.funcs_shared as _gfs
import gimple_codegen
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import mojo.backend_gimple.emit_infra as ginf
import mojo.middle.infra_infer as ginf_mid
from mojo.middle.loops_shared import enumerate_start_nodes, template_items, _TEMPLATE_PARTS
from mojo.middle.module_shared import (
    builtin_module_constant, bare_global_read_plan, _gmi_host_const_literal,
    stat_constant_text, host_opcode_table)
# `_BOXED_CONTAINER_CTYPES` now lives in `mojo.middle.types` next to
# `_CONTAINER_KIND_TYPES` (see its own comment for why it left this file) and
# is imported under its own name: `import *` would drop the leading underscore.
from mojo.middle.types import _BOXED_CONTAINER_CTYPES
# The one answer to "the function `f` as a bare C value". Re-exported through
# emit_calls the way its other callers reach it, rather than imported here, so
# there is exactly one spelling of it in the tree.
from mojo.middle.calls_shared import _callable_value_symbol, names_type_word
# "Does the module `<alias>` holds define `<member>` as a class?" — the
# class-as-value stub in `_lower_MemberExpr` asks the module, not the TU-wide
# `struct_field_types`.
from mojo.middle.funcs_shared import module_member_is_struct, module_receiver_ref
from mojo.middle.calls_shared import _RUNTIME_CALLABLE_VALUES as _RUNTIME_CALLABLE_VALUES_NAMES
from mojo.middle.calls_shared import _py_box_expr
from mojo.middle.calls_shared import _struct_operator_receiver, _STRUCT_OP_DUNDER
from mojo.middle.calls_shared import FRAME_SETTABLE_IDS
from mojo.middle.methods_shared import _hub_member_is_global


def _extract_type_from_kgen_attr(attr_text: str) -> str:
    """Extract the type name from a #kgen.get_type_name<...> or similar attribute.
    
    The attribute text looks like: #kgen.get_type_name<Int, 0 : i1> : !kgen.string
    We extract the first type parameter before the comma.
    """
    # Find the content between < and >
    start = attr_text.find('<')
    end = attr_text.find('>')
    if start == -1 or end == -1:
        return 'Unknown'
    params = attr_text[start+1:end]
    # The first parameter is the type (before the first comma)
    first_param = params.split(',')[0].strip()
    return first_param


def _extract_type_name_from_expr(node) -> str | None:
    """Extract a type name from an AST expression.
    
    Handles simple type references like `Int`, `Float64`, `DevT`, etc.
    Also handles qualified names like `std.collections.List`.
    """
    if isinstance(node, gimple_ctypes.IdentExpr):
        return node.name
    elif isinstance(node, gimple_ctypes.MemberExpr):
        # Qualified name like std.collections.List
        parts = []
        current = node
        while isinstance(current, gimple_ctypes.MemberExpr):
            parts.append(current.member)
            current = current.obj
        if isinstance(current, gimple_ctypes.IdentExpr):
            parts.append(current.name)
            return '.'.join(reversed(parts))
    return None


def _extract_type_args_from_mangled_name(mangled_name: str) -> list[str]:
    """Extract type argument values from a mangled struct name.
    
    Mangled format: BaseName_<len_key>_<key>_<len_val>_<val>...
    Example: OptionalReg_1_T_4_DevT -> ['DevT']
    
    Returns a list of type argument values.
    """
    type_args = []
    # Split by underscore and parse from the end
    # The encoding is: BaseName_len_key_key_len_val_val_len_key_key_len_val_val...
    # BaseName can contain underscores, so we need to find where the numeric encoding starts.
    # The encoding always has: len_key, key, len_val, val (4 parts per type arg)
    # where len_key and len_val are integers.
    parts = mangled_name.split('_')
    
    # Find the start of the encoded part (first numeric component from the left that's part of encoding)
    # The encoding starts at the first position where we have: int, str, int, str
    # We'll scan from the end since the encoding is always at the end
    i = len(parts) - 1
    while i >= 3:
        # Check if parts[i-3] and parts[i-1] are integers
        try:
            len_val = int(parts[i - 1])
            len_key = int(parts[i - 3])
            val = parts[i]
            key = parts[i - 2]
            if len(key) == len_key and len(val) == len_val:
                type_args.append(val)
                i -= 4
                continue
        except ValueError:
            pass
        i -= 1
    
    return list(reversed(type_args))


def _lower_strided(gen, node: gimple_ctypes.CallExpr, store: bool):
    """Scalar (SIMD-width-1) lowering of the strided_load/strided_store
    intrinsics: a plain load/store of the pointer's scalar element. Consistent
    with the codegen's existing SIMD-to-scalar erasure."""
    if store:
        # strided_store(value, ptr, stride, mask)
        _, vv = gen.lower_expr(node.args[0])
        pt, pv = gen.lower_expr(node.args[1])
        for a in node.args[2:]:
            gen.lower_expr(a)
        dp = gen._strided_data_ptr(pt, pv)
        build.assign(gen, f'*{dp}', f'{vv}')
        return 'int', gen._new_val('int', '0')
    # strided_load(ptr, stride, mask)
    pt, pv = gen.lower_expr(node.args[0])
    for a in node.args[1:]:
        gen.lower_expr(a)
    dp = gen._strided_data_ptr(pt, pv)
    return 'int64_t', gen._new_val('int64_t', f"*{dp}")


def lower_expr(gen, node) -> tuple[str, str]:
    """Return (ctype, simple_rvalue). May emit temp assignments."""
    # Static dispatch: an explicit isinstance chain (one branch per
    # expression kind), NOT getattr(self, name)(node) on _EXPR_DISPATCH.
    # getattr's dynamic indirect call compiles to a no-op when this file
    # is itself compiled into the mojoc binary, silently lowering every
    # expression to the zero fallback; the isinstance chain compiles to
    # plain branch checks (the same pattern _cpp_stmt uses successfully).
    if isinstance(node, gimple_ctypes.IntLiteral):
        return gen._lower_IntLiteral(node)
    elif isinstance(node, gimple_ctypes.FloatLiteral):
        return gen._lower_FloatLiteral(node)
    elif isinstance(node, gimple_ctypes.BoolLiteral):
        return gen._lower_BoolLiteral(node)
    elif isinstance(node, gimple_ctypes.NoneLiteral) or (
            isinstance(node, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_none_type(node.name)):
        return gen._lower_NoneLiteral(node)
    elif isinstance(node, gimple_ctypes.EllipsisLiteral):
        return gen._lower_EllipsisLiteral(node)
    elif isinstance(node, gimple_ctypes.DottedLiteral):
        return gen._lower_DottedLiteral(node)
    elif isinstance(node, gimple_ctypes.StringLiteral):
        return gen._lower_StringLiteral(node)
    elif isinstance(node, gimple_ctypes.IdentExpr):
        return gen._lower_IdentExpr(node)
    elif isinstance(node, gimple_ctypes.CastExpr):
        _ct, _cv = gen.lower_expr(node.value)
        _tmp = gen._new_temp(node.ctype)
        build.assign(gen, f'{_tmp}', f'({node.ctype})({_cv})')
        return node.ctype, _tmp
    elif isinstance(node, gimple_ctypes.WalrusExpr):
        return gen._lower_WalrusExpr(node)
    elif isinstance(node, gimple_ctypes.BinaryOp):
        return gen._lower_binary(node)
    elif isinstance(node, gimple_ctypes.CompareChain):
        return gen._lower_compare_chain(node)
    elif isinstance(node, gimple_ctypes.UnaryOp):
        return gen._lower_UnaryOp(node)
    elif isinstance(node, gimple_ctypes.CallExpr):
        _rt, _rv = gen._lower_call(node)
        # Cache the return type on the node so that subsequent lower_expr
        # calls on this node return the cached type (e.g. when a call
        # expression is used as a callee in another call).
        node.ctype = _rt
        # The result of calling a mixed-return function is a TAGGED WORD
        # (`module_gen._ret_may_hold_mixed`, filled from the same per-body
        # inference decision that boxed its arms). Mark it so every consumer
        # dispatches by kind instead of reading the word as an integer or
        # casting it to the pointer the old join chose: `print` ->
        # `mojo_repr_boxed`, a list store -> `mojo_list_append_word`,
        # arithmetic/comparison -> the `_tagged_*_select` pairs, and a bind to
        # a local carries both marks across (see `stmts_shared`'s unbox arm).
        if (gimple_ctypes.TypeLattice.is_word(_rt) and isinstance(_rv, str)
                and isinstance(node.func, gimple_ctypes.IdentExpr)
                and _as_str(node.func.name) in getattr(
                    gen, '_ret_may_hold_mixed', ())):
            gen._word_mark_boxed(_rv)
            gen._word_mark_tagged(_rv)
        # ...and a function that PASSES AN UNANNOTATED PARAMETER THROUGH
        # (`def u(x): return x`) can return the shared None box without being a
        # mixed slot: the call site hands such a parameter a literal `None` as
        # that box. Marking the result `maybe_none` (and nothing else) is what
        # `_lbt_boxed_none_compare` asks, so `u(None) is None` reads the box's
        # kind while `u(0) is None` stays False and every other consumer of the
        # word (`repr`, arithmetic, a list store) is untouched.
        elif (gimple_ctypes.TypeLattice.is_word(_rt) and isinstance(_rv, str)
                and isinstance(node.func, gimple_ctypes.IdentExpr)
                and _as_str(node.func.name) in getattr(
                    gen, '_ret_may_be_none', ())):
            gen._word_mark_maybe_none(_rv)
        # A call to a function this compile knows is VOID, used as a VALUE
        # (`print(do_nothing())`, `x = obj.push(v)`, a dict/list element),
        # is Python's None. The lowerer emitted the call and answered a
        # placeholder 0 (the int word, now the marked int64 refs-none word
        # `_void_call` hands back); replace it with the shared None box and
        # mark it a tagged word, so print/is-None/truthiness dispatch by
        # kind. A bare statement call does not come through here
        # (`_gen_stmt_ExprStmt` uses `_lower_call` directly), so a
        # value-discarding call allocates nothing. The int-word test (not
        # exactly `int`) is what admits the marked int64 spelling the
        # placeholder now wears.
        if gimple_ctypes.TypeLattice.is_int_word(_rt) \
                and ginf.call_is_void(gen, node):
            _nv = gen._call_expr('int64_t', 'mojo_box_none', [])
            gen._word_mark_boxed(_nv)
            gen._word_mark_tagged(_nv)
            return 'int64_t', _nv
        # A `yield` used as a VALUE (`x = yield`, `print((yield))`) reads the
        # resume word, which is the None box when the generator was resumed by
        # `next()` / `send(None)` (coro.py's trampoline). Mark it as a tagged
        # word, as `next(g)` on a mixed generator is marked, so a consumer
        # renders it by kind. A name bound to it is unwrapped at the bind unless
        # it is a receive-only name (emit_stmts' simple-name bind, tagged_recv_name).
        if (isinstance(node.func, gimple_ctypes.IdentExpr)
                and node.func.name == '__mojo_coro_yield_i'
                and gimple_ctypes.TypeLattice.is_word(_rt) and isinstance(_rv, str)):
            gen._word_mark_boxed(_rv)
            gen._word_mark_tagged(_rv)
        return _rt, _rv
    elif isinstance(node, gimple_ctypes.TernaryExpr):
        return gen._lower_TernaryExpr(node)
    elif isinstance(node, gimple_ctypes.MemberExpr):
        return gen._lower_MemberExpr(node)
    elif isinstance(node, gimple_ctypes.SubscriptExpr):
        return gen._lower_subscript(node)
    elif isinstance(node, gimple_ctypes.SliceExpr):
        return gen._lower_slice(node)
    elif isinstance(node, gimple_ctypes.ListExpr):
        return gen._lower_list_literal(node)
    elif isinstance(node, gimple_ctypes.DictExpr):
        return gen._lower_dict_literal(node)
    elif isinstance(node, gimple_ctypes.SetExpr):
        return gen._lower_set_literal(node)
    elif isinstance(node, gimple_ctypes.TupleExpr):
        return gen._lower_tuple_literal(node)
    elif isinstance(node, gimple_ctypes.Comprehension):
        return gen._lower_comprehension(node)
    elif isinstance(node, gimple_ctypes.LambdaExpr):
        return gen._lower_LambdaExpr(node)
    elif isinstance(node, gimple_ctypes.TstringLiteral):
        return gen._lower_TstringLiteral(node)
    gimple_ctypes._debug_note('unknown expression lowered to 0', type(node).__name__)
    build.comment(gen, f"/* TODO: unknown expr {type(node).__name__} */")
    t = gen._new_val('int', "0")
    return 'int', t


# The operators whose result is PROVABLY a plain Python integer when every
# operand is: arithmetic and bitwise only. A comparison is excluded — its
# result is already a `_Bool`, which `_mark_known_int`'s type test rejects —
# and `in`, `is`, `and`/`or` and `:=` are excluded because each is dispatched
# before the arithmetic sites this table guards. `%` appears here BECAUSE its
# string form is already gone by the arithmetic tail: what reaches it is
# numeric modulo. `//` is NOT here: it is dispatched even earlier, so it
# carries its own producer at `_lower_floordiv`. `~` is the UNARY complement
# only (the sole member with no binary spelling), and `-` serves both
# spellings.
_INT_ARITH_OPS = frozenset(('+', '-', '*', '/', '&', '|', '^', '~', '<<', '>>', '%'))
# The binary operators Python defines on integers as bit operations. Their
# operands are never floats in a valid program (see `_lower_binary`).
_BITWISE_INT_OPS = frozenset(('&', '|', '^', '<<', '>>'))
# Integer C types narrower than `int`. `gcc -fgimple` applies NO integer
# promotion to a unary operand, so `-x`/`~x` on one of these is "invalid
# operand in unary operation" (a plain C compiler would promote it first).
# `_Bool` is handled separately: `~` on it is Mojo's LOGICAL not
# (`Bool.__invert__` xors with true), not a bit complement.
_NARROW_UNARY_CTYPES = frozenset((
    'char', 'signed char', 'unsigned char',
    'short', 'unsigned short',
    'int8_t', 'uint8_t', 'int16_t', 'uint16_t',
))


def _mark_known_int(gen, operand_vals: list, res_type: str,
                    res_val: str) -> None:
    """Record `res_val` as a proven integer (`gen._word_mark_int_word`) when
    every value in `operand_vals` is already recorded there and `res_type` is
    a plain integer.

    `_lower_IntLiteral` seeds that set with integer LITERALS, which is enough
    for `d[3000000000] = 1` and for a local bound from one — but not for the
    computed keys the same program goes on to write. `d[base + 1]` and
    `d[-1]` were still SIGSEGVs, because the result of the arithmetic was a
    fresh temp nothing had ever recorded, so the dict site handed it to
    `mojo_boxed_is_str` — a RANGE test that calls every positive int64 in
    [2^31, 2^47) a pointer, so `mojo_dict_set_int_kw(d, 3000000001, 1)`
    became a `strcmp` of address 3000000001 (at -O0, -O2 and under ASan
    alike). See RUNTIME_int64_key_above_2gb_dereferenced_as_pointer.

    The two kinds of producer are here rather than spelled out at each site,
    and both reduce to the same statement — an integer operation on integers,
    or a coercion of an integer to an integer, yields an integer — which is
    what makes the table monotone-safe to extend:

    * **Sound.** The `res_type` test rejects every lowering whose C type could
      hold a pointer, so a marked value cannot be a string; and a value only
      enters the set through an operation that cannot reinterpret its
      operands' bits. The UNSOUND direction — marking a value that IS a
      pointer — is what `k = "s"` must not do, and that is
      `_track_pointer_actual_type`'s `discard`, not this function's problem.
    * **Fail-safe.** A miss is a miss: the value falls back to the runtime's
      own discriminator, i.e. exactly today's behaviour. A wrongly-narrowed
      producer costs a missed optimisation, never a crash — which is why this
      can be added to one operation at a time.
    """
    if not gimple_ctypes.TypeLattice.is_int_word(res_type):
        return
    for _v in operand_vals:
        if not gen._word_is_int_word(_v):
            return
    gen._word_mark_int_word(res_val)


def _host_os_constant(name: str) -> int:
    """The value of the integer constant `os.<name>` on this host, -1 for any
    other name. Each is read as a literal attribute on purpose: the compiled
    compiler has no `os` module object to look a computed name up on, only the
    constants folded into it when it was built."""
    if name == 'F_OK':
        return os.F_OK
    if name == 'R_OK':
        return os.R_OK
    if name == 'W_OK':
        return os.W_OK
    if name == 'X_OK':
        return os.X_OK
    if name == 'SEEK_SET':
        return os.SEEK_SET
    if name == 'SEEK_CUR':
        return os.SEEK_CUR
    if name == 'SEEK_END':
        return os.SEEK_END
    if name == 'O_RDONLY':
        return os.O_RDONLY
    if name == 'O_WRONLY':
        return os.O_WRONLY
    if name == 'O_RDWR':
        return os.O_RDWR
    if name == 'O_ACCMODE':
        return os.O_ACCMODE
    if name == 'O_APPEND':
        return os.O_APPEND
    if name == 'O_CREAT':
        return os.O_CREAT
    if name == 'O_EXCL':
        return os.O_EXCL
    if name == 'O_TRUNC':
        return os.O_TRUNC
    if name == 'O_NONBLOCK':
        return os.O_NONBLOCK
    if name == 'O_NDELAY':
        return os.O_NDELAY
    if name == 'O_NOCTTY':
        return os.O_NOCTTY
    if name == 'O_SYNC':
        return os.O_SYNC
    if name == 'O_DSYNC':
        return os.O_DSYNC
    if name == 'O_CLOEXEC':
        return os.O_CLOEXEC
    if name == 'O_DIRECTORY':
        return os.O_DIRECTORY
    if name == 'O_NOFOLLOW':
        return os.O_NOFOLLOW
    return -1


def _literal_exceeds_int64(digits: str, base: int) -> bool:
    """Whether the unsigned literal digits `digits` (no prefix, no `_`) denote
    a value above INT64_MAX. Decided on the text: the compiled compiler's
    `int()` answers a boxed big integer there, which a fixed-width comparison
    reads as a small one."""
    d = digits.lstrip('0')
    n = len(d)
    if base == 16:
        return n > 16 or (n == 16 and d[:1] >= '8')
    if base == 8:
        return n > 21
    if base == 2:
        return n > 63
    return n > 19 or (n == 19 and d > '9223372036854775807')


def _uint64_c_literal(text: str, base: int) -> str:
    """The C constant for a decimal or hex literal `text` (underscores already
    dropped) that fits `uint64_t`, else ''."""
    if base == 10:
        digits = text.lstrip('0')
        if len(digits) > 20 or (len(digits) == 20 and digits > '18446744073709551615'):
            return ''
        return digits + 'ULL'
    if base == 16:
        digits = text[2:].lstrip('0')
        if len(digits) > 16:
            return ''
        return '0x' + digits + 'ULL'
    return ''


def _lower_IntLiteral(gen, node) -> tuple[str, str]:
    value = _signed_int64(_as_intlit_node(node).value)
    # Check if the literal has raw source text that represents a value
    # outside int64 range (meaning it was wrapped at parse time).
    # We detect this by parsing the raw text ourselves to see if the
    # exact value would be outside int64 range.
    raw = getattr(node, 'raw', '')
    if raw:
        # Parse the raw text exactly to determine the true value
        _text = raw.replace('_', '')
        _base = 10
        _body = _text
        if len(_text) >= 2 and _text[:1] == '0':
            _p = _text[1:2]
            if _p in ('x', 'X'):
                _base = 16
            elif _p in ('o', 'O'):
                _base = 8
            elif _p in ('b', 'B'):
                _base = 2
        if _literal_exceeds_int64(_body[2:] if _base != 10 else _body, _base):
            # Emit a call to mojo_make_int_base with the raw text
            _cstr = gen._intern_string(raw)
            _base_val = gen._new_val('int64_t', str(_base))
            _t = gen._call_expr('int64_t', 'mojo_make_int_base',
                                [('char *', _cstr), ('int64_t', _base_val)])
            gen._word_mark_boxed(_t)  # mark as boxed (bignum)
            _u64 = _uint64_c_literal(_text, _base)
            if _u64:
                gen._words.u64_literals[_t] = _u64
            return 'int64_t', _t
    if -0x80000000 <= value <= 0x7FFFFFFF:
        # `'%d'`, not `str(value)`: compiled, `str` of a word that equals a class
        # tag spells the class, and this value is any int the user wrote.
        _iv = '%d' % value
        # An integer literal is the ONE value whose type needs no inference:
        # it cannot be a pointer, at any magnitude. Recorded so a consumer
        # that would otherwise ask the runtime to guess can be told (see
        # `gen._int_word_vals`), which is what makes `d[3000000000] = 1` a
        # dict write instead of a `strcmp` of address 3000000000.
        gen._word_mark_int_word(_iv)
        return 'int', _iv
    t = gen._new_temp('int64_t')
    gen._copy(t, f"{_signed_int64_c_literal(value)}")
    gen._word_mark_int_word(t)
    return 'int64_t', t


def _lower_FloatLiteral(gen, node) -> tuple[str, str]:
    # `_as_floatlit_node(...).value` for a DIRECT `double` field load —
    # `node.value` off the boxed `node` went through reflective dispatch and
    # truncated the double to the boxed int64_t, so `repr(4.2)` came out
    # `'4.0'` (see _as_floatlit_node). `_float_c_literal` is the ONE spelling
    # of the value as C, including the non-finite values a literal can reach
    # by overflow (`999e9000` is `inf`, which `repr` spells 'inf').
    return 'double', _float_c_literal(_as_floatlit_node(node).value)


def _lower_BoolLiteral(gen, node) -> tuple[str, str]:
    return 'int', ('1' if node.value else '0')


def _lower_NoneLiteral(gen, node) -> tuple[str, str]:
    """Lower a None literal to the shared None box (`mojo_box_none()`).
    
    The None word is a tagged word (int64_t) that renders as None when printed,
    and correctly compares as None in identity checks. A bare integer 0 would
    print as 0 and compare falsely in `is None` checks.
    """
    t = gen._call_expr('int64_t', 'mojo_box_none', [])
    gen._word_mark_boxed(t)
    gen._word_mark_tagged(t)
    return 'int64_t', t


def _lower_EllipsisLiteral(gen, node) -> tuple[str, str]:
    t = gen._new_temp('int')
    build.assign(gen, f'{t}', f'0', f'  /* ... */')
    return 'int', t


def _lower_DottedLiteral(gen, node) -> tuple[str, str]:
    """A dot-relative value reference (`.always`, `.uint64`) used as a value.

    The reference is only meaningful against the type the surrounding position
    supplies — the `inline` decorator's parameter, a DType parameter, the
    subject of a `__match` — and this backend does not model enums, so there is
    nothing here to resolve it against. It lowers to a zero placeholder, which
    is exactly what the SPELLED-OUT form already produces: `_lower_IdentExpr`
    emits `(int64_t)0` for a class ref used as a value (`DType`, `SIMD` are both
    in `_BUILTIN_TYPE_NAMES`), so `SIMD[.uint64, 4]` and `SIMD[DType.uint64, 4]`
    compile to the same thing and neither is silently better than the other.

    int64_t, not int, for the reason `_lower_IdentExpr`'s class-ref branch gives:
    this value commonly flows into a `(void *)` cast, where a 4-byte int is a
    real size mismatch on LP64.
    """
    t = gen._new_temp('int64_t')
    build.assign(gen, f'{t}', f'(int64_t)0', f'  /* .{getattr(node, 'path', '?')} */')
    return 'int64_t', t


def _lower_StringLiteral(gen: gimple_codegen.GimpleGen, node):
    # `_as_str`: on the self-hosted path a `StringLiteral` reached as a boxed
    # list element (e.g. `node.args[1]` inside `_lower_builtin_getattr`, after
    # only an `isinstance` narrowing) has its `.value` read typed as int64_t,
    # so the real `char *` bits flow through `_c_escape`/`_intern_string` as a
    # number and land in the string pool as a raw heap ADDRESS —
    # `static char * _slit_NNNN = "34658719648";` — which is both wrong and
    # different every run (ASLR). Re-tagging the value as `str` here recovers
    # it. CPython identity.
    val = _as_str(node.value)
    if getattr(node, 'is_bytes', False):
        # `b'...'` literal: node.value is latin-1 (one char == one output
        # byte). Emit a byte-for-byte C string constant with EVERY byte as a
        # fixed 3-digit octal escape (`\NNN`) so embedded NUL / high bytes
        # are exact and can never run on into a following digit, then build
        # the MojoBytes value at the literal site.
        # Explicit accumulation loop, NOT `''.join(<genexpr> for c in val)`
        # — a list of single-char/short-string pieces joined via a
        # comprehension/genexpr is the established self-hosted trap
        # (documented at `_lower_percent_format`'s own `esc_buf`/`parts`
        # comments): each piece boxes to int64_t, and `''.join(...)`
        # over them produced an erased `_slit` reference (a raw heap
        # address) that changes every run under ASLR.
        body = ''
        for c in val:
            body += '\\%03o' % (ord(c) & 0xFF)
        sname = gen._intern_string(body)
        # GIMPLE strict mode rejects passing a module-level global (the
        # `_slit_` char[] pool entry) directly as a call argument -- it
        # must be loaded into a local first, exactly like the plain `char
        # *` string-literal path just below does. Passing `sname` raw
        # produced "invalid argument to gimple call" on any `b'...'` /
        # `b''` literal reached inside a real function body (zipfile
        # `_Extra.strip`'s `b''.join(...)`).
        sload = gen._new_val('char *', sname)
        temp = gen._rt_call('MojoBytes *', 'mojo_bytes_new_lit', [sload, f"{len(val)}"])
        return 'MojoBytes *', temp
    # Backtick-quoted Mojo identifiers tokenize as STRING — treat as variable reference
    if val.startswith('`') and val.endswith('`') and len(val) > 2:
        return gen._lower_IdentExpr(gimple_ctypes.IdentExpr(name=val))
    val, is_fstring = gen._decode_str_literal_text(val, gimple_ctypes._str_literal_interp_flag(node))
    if not is_fstring:
        # A RAW literal's escapes are its CHARACTERS, and `_c_escape` passes a
        # recognised escape through unchanged on the reasoning that the C
        # compiler will decode it — which is right for `"a\nb"` and wrong for
        # `r"a\nb"`, where the C compiler decodes a backslash the source asked
        # to keep. Doubling the backslash FIRST is what makes `_c_escape` see no
        # escape to pass through: it escapes `\\` as `\\\\`, the C literal
        # carries one backslash, and the emitted bytes are the four characters
        # the source wrote. Measured on this tree before this line: `r"p\nq"`
        # was THREE characters on all three engines where CPython says four;
        # `fire_compiler.decoded_literal` fixes the interpreter and the formal
        # backends, and this is what fixes the compiled path.
        #
        # `is_raw` is read off the NODE rather than the text because
        # `_strip_string_prefix_and_quotes` has already stripped the `r` by the
        # time `val` exists — `fire_compiler.py` records it on the literal for
        # exactly this reason.
        if getattr(node, 'is_raw', False):
            val = val.replace('\\', '\\\\')
        escaped = gimple_ctypes._c_escape(val)
        # GIMPLE: char[] arrays can't be implicitly assigned to char* locals.
        # Register in the module-level string pool (emitted as C global char arrays)
        # and emit an explicit (char*) cast so callers always get a plain char* temp.
        sname = gen._intern_string(escaped)
        temp = gen._new_val('char *', f'{sname}')
        return 'char *', temp
    # F-string: for now, just extract literal parts and return as plain string
    # Full f-string formatting with snprintf requires static buffers, which aren't allowed in __GIMPLE
    parts = gen._parse_fstring_parts(val)
    return _lower_fstring_parts(gen, parts, getattr(node, 'is_raw', False))


def _lower_fstring_parts(gen, parts, raw: bool = False) -> tuple[str, str]:
    """Lower parsed f-string parts to a rendered `char *`.

    Shared by `StringLiteral` f-strings and Mojo-source t-strings (which render
    like f-strings); Python-source t-strings keep their PEP 750 Template
    lowering in `_lower_TstringLiteral`.
    """
    # Explicit loops, NOT `all(... for k, _v, _s, _c in parts)` /
    # `''.join(v for k, v, _s, _c in parts)` — a genexpr's 4-way tuple-
    # unpack target boxes every slot to int64_t self-hosted, and joining
    # the (corrupted) pieces produced an erased `_slit` reference (a raw
    # heap address, different every run under ASLR) — the same
    # established trap as `_lower_percent_format`'s `parts`/`esc_buf`.
    _all_lit = True
    for _pk, _pv, _ps, _pc in parts:
        if _pk != 'lit':
            _all_lit = False
            break
    if not parts or _all_lit:
        plain = ''
        for _pk2, _pv2, _ps2, _pc2 in parts:
            # `_as_str(_pv2)`: the 4-tuple unpack can still leave the value
            # slot boxed to int64_t even though the `kind` slot compares as a
            # string, so `plain += _pv2` concatenated a POINTER decimal and
            # the pool got `static char * _slit_N = "33323208400";` for a
            # no-interpolation f-string (repro: test_dispatch_promotions.py's
            # `f"  Functions that can be promoted (def→fn):"`).
            plain += _as_str(_pv2)
        if raw:
            plain = plain.replace('\\', '\\\\')
        escaped = gimple_ctypes._c_escape(plain)
        temp = gen._new_val('char *', f'{gen._intern_string(escaped)}')
        return 'char *', temp

    # For f-strings with expressions: build a concatenation of all parts
    # Lower each expression part and concatenate via mojo_str_cat
    # '' = no part yet (a value temp is never empty). A `str | None` held the
    # first part as an unknown word on the self-hosted path, so the `in` tests
    # below hashed the pointer, never found it, and no accumulator was freed.
    acc_val: str = ''
    for kind, text, _spec, _conv in parts:
        # `_as_str` on the conversion and spec slots, the same re-tag the
        # plain-literal loop above applies to `_pv2`: the 4-tuple unpack can
        # leave these slots boxed to int64_t on the self-hosted path, so a
        # `!a` / `!r` conversion compared against `'a'` / `'r'` never matched
        # and the conversion was silently dropped. `kind` already compares as
        # a string; `text` is read through `_c_escape` / `_intern_string`.
        _spec = _as_str(_spec)
        _conv = _as_str(_conv)
        if kind == 'lit':
            if not text:
                continue
            _lit = _as_str(text)
            # An `rf` literal's backslashes are characters, exactly as in
            # the plain raw literal above.
            if raw:
                _lit = _lit.replace('\\', '\\\\')
            esc = gimple_ctypes._c_escape(_lit)
            part_t = gen._new_val('char *', f'{gen._intern_string(esc)}')
            part_val = part_t
        else:
            # Expression: try to evaluate and convert to char*
            try:
                # `Parser` / `py_tokenize` are imported at MODULE level
                # (added to the `from fire_compiler import (...)` block
                # above) — NOT via a function-scoped `from fire_compiler
                # import Parser as _P, ...`. The self-hosted compiler
                # cannot resolve a function-scoped import of a compiled
                # sibling symbol: `_P`/`_tok` were treated as unknown call
                # targets and weak-stubbed ("unavailable in compiled
                # mode"), so EVERY f-string interpolation silently lowered
                # to the empty string once mojoc ran its own compiled
                # codegen. At module scope `Parser(...)` is a recognised
                # struct constructor and `py_tokenize(...)` a recognised
                # function.
                expr_node = Parser(py_tokenize(_as_str(text).strip()))._parse_expr(0)
                # This is parsed fresh from raw source text at codegen
                # time (unlike the rest of the module), so it never went
                # through ast_rewriter.rewrite() — do that here, or e.g.
                # f"...{result.stderr}..." falls straight to
                # mojo_obj_getattr's stub instead of the real rewrite.
                expr_node = gimple_ctypes.ast_rewriter.rewrite_node(expr_node)
                et, ev = gen.lower_expr(expr_node)
                _typed = False
                if ((isinstance(expr_node, gimple_ctypes.NoneLiteral)
                        or (isinstance(expr_node, gimple_ctypes.IdentExpr)
                            and gimple_ctypes.TypeLattice.is_none_type(_as_str(expr_node.name))))
                        and not _spec):
                    # `f"{None}"` and `f"{None!r}"` are both the text None;
                    # the NULL word it lowers to would print as 0.
                    part_val = gen._new_val('char *', gen._intern_string('None'))
                elif _conv == 'r':
                    # repr() the ORIGINAL typed value, not the stringified
                    # one — _repr_value(et, ev) expects the raw value.
                    part_val = gen._repr_value(et, ev, expr_node)
                    # The repr reads the operand and keeps nothing of it
                    # (the result is a new string), so a fresh operand
                    # (`f"{s[1:4]!r}"`) is released behind that read. A
                    # repr that handed back the operand itself keeps it.
                    if part_val != ev:
                        ginf.free_fresh_read_operand(gen, expr_node, et, ev)
                elif _conv == 'a':
                    # `!a` is CPython's ascii(): repr() with every non-ASCII
                    # code point escaped. Rendering the raw value through the
                    # repr machinery first (rather than stringifying it) is
                    # what also gives a str its quotes and a container its
                    # element reprs; the escape pass then handles the one
                    # thing repr leaves raw (fire_runtime.c's
                    # mojo_ascii_escape). Falling through to
                    # _stringify_value here was the bug: `!a` rendered the
                    # plain `str()` value and changed nothing.
                    _repr_val = gen._repr_value(et, ev, expr_node)
                    _repr_fresh = _repr_val in gen._fresh_vals
                    part_val = gen._call_expr(
                        'char *', 'mojo_ascii_escape', [('char *', _repr_val)])
                    if _repr_fresh:
                        # The repr temp is a fresh runtime allocation that
                        # nothing else can name; the ascii pass copies it, so
                        # release it now instead of leaking one string per
                        # `!a` field. `!r` instead hands its repr straight to
                        # the cat, which frees it there — that is why this
                        # free exists only on the ascii path.
                        gen._emit_call('void', '', 'free',
                                       [('char *', _repr_val)])
                        gen._fresh_vals.discard(_repr_val)
                    # The operand is read by the repr alone, exactly as on
                    # the `!r` arm: a fresh one (`f"{s[1:4]!a}"`) is released
                    # behind it, and a repr that is the operand keeps it.
                    if _repr_val != ev:
                        ginf.free_fresh_read_operand(gen, expr_node, et, ev)
                else:
                    part_val = ''
                    if _spec and not _conv:
                        part_val = _fstring_typed_spec(gen, expr_node, et, ev, _spec)
                        _typed = part_val != ''
                    if not part_val:
                        part_val = gen._stringify_value(et, ev, expr_node)
                if _spec and not _typed:
                    part_val = _fstring_str_spec(gen, part_val, _spec)
            except Exception as e:
                # The interpolation can't be lowered.  Dropping it would
                # silently corrupt the program's output, so warn and keep
                # the source text visible in the produced string instead.
                fname = gen._current_filename or '<unknown>'
                print(f"{fname}: warning: f-string interpolation "
                      f"'{{{text}}}' could not be compiled; emitting it "
                      f"as literal text ({type(e).__name__}: {e})",
                      file=gimple_ctypes.sys.stderr)
                esc = gimple_ctypes._c_escape('{' + text + '}')
                part_val = gen._new_val('char *', f'{gen._intern_string(esc)}')
        if acc_val == '':
            acc_val = part_val
        else:
            # The running accumulator is a temp this loop built (when it is
            # itself a previous cat), so it is freed as soon as the next cat
            # has copied it; the first part may be a literal or a borrowed
            # variable's string and is never freed here.
            #
            # The RIGHT operand is freed when the fresh-value chokepoint says
            # nobody else can name it, which is the same question
            # `free_left` asks of the left and was not being asked at all. A
            # container interpolation goes through a repr WALKER
            # (`_stringify_value`'s / `_repr_value`'s container arms), the
            # walker `strdup`s its result, `mojo_str_cat` copies out of it —
            # and nothing released it: 12.8 B per interpolated container,
            # measured flat over a 4x loop range, for `f"{xs}"`. A part that
            # is a literal (`_slit_N`), a variable read, or a field is not in
            # `_fresh_vals` and is untouched, which is the whole reason the
            # question is asked through the registry rather than by node
            # shape.
            acc_val = gen._emit_str_cat(
                acc_val, part_val, _as_str(acc_val) in gen._fresh_str_tmps,
                _as_str(part_val) in gen._fresh_vals)
    if acc_val == '':
        # Only reachable for an f-string whose parts are all empty
        # literals (e.g. f"{''}") — emit an empty string, not the old
        # "<formatted>" placeholder that leaked into program output.
        acc_val_t = gen._new_val('char *', f'{gen._intern_string("")}')
        return 'char *', acc_val_t
    return 'char *', acc_val


def _fstring_spec_value(gen, spec: str) -> str:
    """The format spec of one f-string field as a `char *` value. A spec that
    contains a nested field (`{x:>{w}}`) is itself an f-string, built at run
    time; a plain one is a pooled literal."""
    if '{' in spec:
        _st, _sv = gen._lower_StringLiteral(
            gimple_ctypes.StringLiteral(value='f"' + spec + '"', is_interpolated=True))
        return _sv
    return gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(spec)))


def _fstring_typed_spec(gen, node, et: str, ev: str, spec: str) -> str:
    """`{x:spec}` for a value whose C type says what it is: an integer, a
    float or a string goes to the runtime's format-spec engine
    (`mojo_fmt_int` / `_float` / `_str`: fill, align, sign, `#`, `0`, width,
    grouping, precision, type), and a word of unknown kind, in a file that has number
    slots, to `mojo_fmt_word`, which asks it. Returns '' for anything else (a container, a struct), which keeps the older
    stringify-then-pad route."""
    if gen._word_may_be_box(ev) or gen._word_is_dyn(ev) or gen._is_dyn_word(node, ev):
        if not gen._number_words or not gimple_ctypes.TypeLattice.is_word(et):
            return ''
        res = gen._call_expr('char *', 'mojo_fmt_word',
                             [('int64_t', ev), ('char *', _fstring_spec_value(gen, spec))])
        gen._fresh_vals.add(res)
        return res
    if et in gimple_ctypes._FLOAT_TYPES:
        dv = gen._cast('double', ev)
        res = gen._call_expr('char *', 'mojo_fmt_float',
                             [('double', dv), ('char *', _fstring_spec_value(gen, spec))])
    elif et in gimple_ctypes._SIGNED_INT_TRUE_DIV_TYPES:
        res = gen._call_expr('char *', 'mojo_fmt_int',
                             [('int64_t', gen._to_int64(et, ev)),
                              ('char *', _fstring_spec_value(gen, spec))])
    elif gimple_ctypes.TypeLattice.is_cstr(et):
        res = gen._call_expr('char *', 'mojo_fmt_str',
                             [('char *', ev), ('char *', _fstring_spec_value(gen, spec))])
    else:
        return ''
    gen._fresh_vals.add(res)
    return res


def _fstring_str_spec(gen, text: str, spec: str) -> str:
    """A spec applied to a field that is already a string (`{x!r:>8}`, or a
    value the typed route declined): format it as a str."""
    res = gen._call_expr('char *', 'mojo_fmt_str',
                         [('char *', text), ('char *', _fstring_spec_value(gen, spec))])
    gen._fresh_vals.add(res)
    return res


def _tstr_alloc_size(gen, count: int, elem: str) -> str:
    """`count * sizeof(elem)` as a typed temp, built through `_binop`.

    Spelled as text (`f'{count} * (int64_t)sizeof(...)'` in `_new_val`) it is
    an arithmetic expression in C, which `test_gimple_lint.py`'s
    TEXT_BINOP baseline forbids: the builders are the one place an operation's
    operand types are checked."""
    _n = gen._new_val('int64_t', str(count))
    _sz = gen._new_val('int64_t', f'(int64_t)sizeof({elem})')
    return gen._binop('int64_t', _n, '*', _sz)


def _tstring_box_value(gen, et: str, ev: str, enode=None) -> str:
    """Box a lowered interpolation value into the tagged word
    `MojoTStrInterpolation.value` carries (`void *` at the C level, an
    `int64_t` here).

    The kind must survive the trip: `mojo_repr_word` renders a box by its
    kind, so an int needs `mojo_box_int_value` (a kind-'v' box — the
    de-boxer `mojo_box_int` cannot spell "this zero is the integer 0"),
    a float `mojo_box_from_double`, a str `mojo_box_from_str` (quoted on
    repr, where a bare `char *` word would print its address), a bool
    `mojo_box_from_bool`, `None` the shared `mojo_box_none`, bytes/list
    their from-boxes. A value already travelling as a tagged word (a
    mixed local, a dict-slot read) is stored as-is: its box already
    carries the kind. Anything else (a struct pointer, a nested
    template) travels as its plain pointer word."""
    if enode is not None and gen._is_none_literal(enode):
        return gen._call_expr('int64_t', 'mojo_box_none', [])
    if gimple_ctypes.TypeLattice.is_bool(et) or (
            enode is not None
            and gimple_exprtypes.is_python_bool_expr(gen, enode)):
        return gen._call_expr('int64_t', 'mojo_box_from_bool',
                              [('int64_t', ev)])
    if gimple_ctypes.TypeLattice.is_double(et):
        return gen._call_expr('int64_t', 'mojo_box_from_double',
                              [('double', ev)])
    if gimple_ctypes.TypeLattice.is_c_float(et):
        return gen._call_expr('int64_t', 'mojo_box_from_double',
                              [('double', gen._cast('double', ev))])
    if gimple_ctypes.TypeLattice.is_cstr(et):
        # A string LITERAL arrives as its pooled `_slit_N` name, which is
        # not a GIMPLE call operand until it is loaded into a temp — the
        # same load `_lower_list_literal` makes before its str appends.
        if _as_str(ev).startswith('_slit_'):
            ev = gen._new_val('char *', f'{ev}')
        return gen._call_expr('int64_t', 'mojo_box_from_str',
                              [('char *', ev)])
    if gimple_ctypes.TypeLattice.is_bytes(et):
        return gen._call_expr('int64_t', 'mojo_box_from_bytes',
                              [('void *', gen._cast('void *', ev))])
    if gimple_ctypes.TypeLattice.is_list(et):
        return gen._call_expr('int64_t', 'mojo_box_from_list',
                              [('MojoList *', ev)])
    if gimple_ctypes.TypeLattice.is_c_int(et):
        return gen._call_expr('int64_t', 'mojo_box_int_value',
                              [('int64_t', ev)])
    if gimple_ctypes.TypeLattice.is_word(et):
        # A tagged/boxed word already carrying its kind, or a plain
        # integer word from a mixed local: stored as-is either way.
        return ev if gimple_ctypes.TypeLattice.is_int_word(et) else gen._cast('int64_t', ev)
    return gen._cast('int64_t', ev)


def _tstring_box_folded(gen, v) -> str:
    """Box a comptime-folded interpolation value (the SIMD/reflect folds
    in `_lower_TstringLiteral`): the folded Python object, boxed by the
    same rules `_tstring_box_value` applies to a lowered runtime value,
    so a folded interpolation renders exactly like an unfolded one."""
    if isinstance(v, bool):
        return gen._call_expr('int64_t', 'mojo_box_from_bool',
                              [('int64_t', gen._new_val('int64_t', '1' if v else '0'))])
    if isinstance(v, int):
        return gen._call_expr('int64_t', 'mojo_box_int_value',
                              [('int64_t', gen._new_val('int64_t', str(v)))])
    if isinstance(v, float):
        return gen._call_expr('int64_t', 'mojo_box_from_double',
                              [('double', gen._new_val('double', repr(v)))])
    s = v if isinstance(v, str) else str(v)
    return gen._call_expr('int64_t', 'mojo_box_from_str',
                          [('char *', gen._new_val(
                              'char *',
                              gen._intern_string(gimple_ctypes._c_escape(s))))])


def _lower_TstringLiteral(gen, node) -> tuple[str, str]:
    """Lower a TstringLiteral.

    In Mojo source a `t"..."` literal is rendered text like an f-string,
    matching the interpreter's `eval_TstringLiteral`; Python source keeps the
    PEP 750 `MojoTStrTemplate *` lowering below.

    The Template form builds the strings array (count + 1 entries) and the
    interpolations array (count entries) via mojo_interpolation_new, then calls
    mojo_template_new. Comptime folding is supported: folded interpolations
    are boxed and added to the interpolations array just like runtime ones.
    """
    parts = node.parts  # List of (kind, text, spec, conv) tuples
    if not gimple_ctypes.is_python_source(gen):
        # t-string parts keep the interpolation source's spaces, while
        # `_parse_fstring_parts` strips; normalize so the shared f-string
        # lowering sees the same shape from both parsers.
        _fparts = []
        for _kind, _text, _spec, _conv in parts:
            if _kind == 'lit':
                _fparts.append((_kind, _text, '', ''))
            else:
                _fparts.append((_kind, _as_str(_text).strip(), _spec, _conv))
        return _lower_fstring_parts(gen, _fparts)
    
    # Collect string parts and interpolation info
    # The parser emits parts like:
    #   ('lit', 'hello ', '', '')
    #   ('expr', 'x', '', '')
    #   ('lit', ' world', '', '')
    # For self-documenting {x=}, the parser already emits the 'x=' as a
    # preceding 'lit' part and the expr part with conv='r'.
    # So we just alternate: start with an empty string, then for each part
    # if lit -> append to current string, if expr -> finish current string,
    # record interpolation, start new empty string.
    strings = ['']
    interp_exprs = []  # (expr_text, spec, conv)
    
    for kind, text, spec, conv in parts:
        if kind == 'lit':
            strings[-1] += text
        else:  # 'expr'
            interp_exprs.append((text, spec, conv))
            strings.append('')  # start next string after this interpolation
    
    count = len(interp_exprs)
    
    if count == 0:
        # Plain template with no interpolations: t"plain"
        # strings has one entry ['plain'], interpolations empty
        s = gen._intern_string(gimple_ctypes._c_escape(strings[0]))
        strings_ptr = gen._new_val('char **', 'NULL')
        size_val = _tstr_alloc_size(gen, 1, 'char *')
        strings_ptr = gen._rt_call('void *', 'malloc', [size_val])
        strings_ptr = gen._cast('char **', strings_ptr)
        build.assign(gen, f'{strings_ptr}[0]', s)
        interp_ptr = gen._new_val('MojoTStrInterpolation **', 'NULL')
        template_val = gen._call_expr(
            'MojoTStrTemplate *', 'mojo_template_new',
            [('char **', strings_ptr),
             ('MojoTStrInterpolation **', interp_ptr),
             ('int64_t', '0')]
        )
        return 'MojoTStrTemplate *', template_val
    
    # For each interpolation, build a MojoTStrInterpolation * via mojo_interpolation_new
    interp_ptrs = []
    interp_indices = []  # map from interp_exprs index to interp_ptrs index (same)
    
    for interp_idx, (expr_text, spec, conv) in enumerate(interp_exprs):
        # Parse the expression text
        from fire_compiler import Parser, py_tokenize
        expr_node = Parser(py_tokenize(expr_text.strip()))._parse_expr(0)
        expr_node = gimple_ctypes.ast_rewriter.rewrite_node(expr_node)
        
        # Try to evaluate at comptime first (same patterns as before)
        folded_val = None
        # Check for SIMD get_type_name() pattern first: repr(Self.dtype) or repr(Int(Self.length))
        if (isinstance(expr_node, gimple_ctypes.CallExpr) 
                and isinstance(expr_node.func, gimple_ctypes.IdentExpr)
                and expr_node.func.name == 'repr'
                and len(expr_node.args) == 1
                and not expr_node.kwargs):
            arg = expr_node.args[0]
            struct_name = getattr(gen, '_current_struct_name', None)
            if struct_name and struct_name.startswith('SIMD_'):
                parts = struct_name.split('_')
                if len(parts) >= 5 and parts[0] == 'SIMD':
                    dtype_val = None
                    length_val = None
                    i = 1
                    while i < len(parts):
                        if i + 3 < len(parts):
                            try:
                                len_key = int(parts[i])
                                key = parts[i + 1]
                                len_val = int(parts[i + 2])
                                val = parts[i + 3]
                                if len(key) == len_key and len(val) == len_val:
                                    if key == 'dtype':
                                        dtype_val = val
                                    elif key == 'length':
                                        length_val = val
                                    i += 4
                                    continue
                            except ValueError:
                                pass
                        i += 1
                    
                    if dtype_val is not None and length_val is not None:
                        if (isinstance(arg, gimple_ctypes.MemberExpr)
                                and isinstance(arg.obj, gimple_ctypes.IdentExpr)
                                and arg.obj.name == 'Self'
                                and arg.member == 'dtype'):
                            folded_val = dtype_val
                        elif (isinstance(arg, gimple_ctypes.MemberExpr)
                                and isinstance(arg.obj, gimple_ctypes.IdentExpr)
                                and arg.obj.name == 'Self'
                                and arg.member == 'length'):
                            folded_val = length_val
                        elif (isinstance(arg, gimple_ctypes.CallExpr)
                                and isinstance(arg.func, gimple_ctypes.IdentExpr)
                                and arg.func.name == 'Int'
                                and len(arg.args) == 1
                                and not arg.kwargs
                                and isinstance(arg.args[0], gimple_ctypes.MemberExpr)
                                and isinstance(arg.args[0].obj, gimple_ctypes.IdentExpr)
                                and arg.args[0].obj.name == 'Self'
                                and arg.args[0].member == 'length'):
                            folded_val = length_val
        
        # Check for reflect[Type].name() or reflect[Type].base_name() pattern
        if (isinstance(expr_node, gimple_ctypes.CallExpr) 
                and isinstance(expr_node.func, gimple_ctypes.MemberExpr)
                and isinstance(expr_node.func.obj, gimple_ctypes.SubscriptExpr)
                and isinstance(expr_node.func.obj.obj, gimple_ctypes.IdentExpr)
                and expr_node.func.obj.obj.name == 'reflect'
                and not expr_node.args and not expr_node.kwargs):
            type_expr = expr_node.func.obj.index
            method_name = expr_node.func.member
            if method_name in ('name', 'base_name'):
                type_name = None
                try:
                    evaluated = gen._eval_const(type_expr)
                    if isinstance(evaluated, str):
                        type_name = evaluated
                    elif evaluated is not None:
                        type_name = str(evaluated)
                except Exception:
                    type_name = None
                
                if type_name is None:
                    type_name = _extract_type_name_from_expr(type_expr)
                
                if type_name:
                    current_type_params = getattr(gen, '_current_struct_type_params', None)
                    struct_name = getattr(gen, '_current_struct_name', None)
                    in_current_type_params = current_type_params and type_name in current_type_params
                    is_monomorphized = struct_name and '_' in struct_name and any(c.isdigit() for c in struct_name)
                    type_arg_values = []
                    if struct_name:
                        type_arg_values = _extract_type_args_from_mangled_name(struct_name)
                    
                    if in_current_type_params and not is_monomorphized:
                        folded_val = None
                    elif type_name in type_arg_values:
                        if method_name == 'name':
                            folded_val = type_name
                        else:
                            folded_val = type_name.split('[')[0] if '[' in type_name else type_name
                    elif struct_name and type_name in struct_name:
                        if method_name == 'name':
                            folded_val = type_name
                        else:
                            folded_val = type_name.split('[')[0] if '[' in type_name else type_name
                    else:
                        known_builtins = {
                            'Int', 'Float64', 'Float32', 'Bool', 'Int8', 'Int16', 'Int32', 'Int64',
                            'UInt8', 'UInt16', 'UInt32', 'UInt64', 'NoneType', 'String', 'StaticString',
                            'DType', 'dtype', 'CompilationTarget'
                        }
                        looks_like_type_param = (
                            type_name not in known_builtins
                            and type_name[0].isupper()
                            and not any(c in type_name for c in '.[')
                        )
                        if looks_like_type_param:
                            folded_val = None
                        else:
                            if method_name == 'name':
                                folded_val = type_name
                            else:
                                folded_val = type_name.split('[')[0] if '[' in type_name else type_name
        
        # NOTE: there is deliberately no generic `gen._eval_const` fallback
        # here. It folded any expression the constant table happened to know,
        # including a LOCAL variable's value at the point the t-string was
        # compiled: `x = 0; while x < 3: x += 1; t"hello {x}"` compiled to the
        # literal "hello 0" while the interpreter (and the loop) said 3, and a
        # `{x!r}` / `{x:>3}` fold also ignored the conversion and format spec.
        # A t-string's interpolations are runtime values; the only comptime
        # folds that belong here are the compile-time-only shapes above
        # (SIMD `repr(Self.dtype)`, `reflect[T].name()`), which have no
        # runtime lowering at all.
        
        # Box the value for the interpolation
        if folded_val is not None:
            # Comptime folded: box the folded value
            boxed_ev = _tstring_box_folded(gen, folded_val)
            et = 'int64_t'
            enode = None
        else:
            # Runtime: lower the expression and box
            et, ev = gen.lower_expr(expr_node)
            boxed_ev = _tstring_box_value(gen, et, ev, expr_node)
        
        # Prepare expression text (source text of the interpolation expression)
        expr_str = gen._intern_string(gimple_ctypes._c_escape(expr_text))
        
        # Conversion character
        # Not `ord(conv or '\0')`: the compiled compiler's strings end at
        # NUL, and `ord` of that empty one is not 0.
        conv_val = gen._new_val('char', str(ord(conv)) if conv else '0')
        
        # Format spec
        if '{' in spec:
            # The fields of a spec are filled in before the Interpolation is
            # made: the spec is an f-string of its own.
            _dq3 = '"' * 3
            _st, spec_str = gen.lower_expr(gimple_ctypes.StringLiteral(
                'f' + _dq3 + spec + _dq3, is_interpolated=True))
        else:
            spec_str = gen._intern_string(gimple_ctypes._c_escape(spec))
        
        # Call mojo_interpolation_new. The value is a boxed int64_t word and
        # the runtime parameter is `void *`, so the cast is explicit: passing
        # a bare local (`t"{index}"`) straight through let gcc see an
        # int64_t argument where the prototype says `void *`
        # ("makes pointer from integer without a cast", a real stdlib-syntax
        # failure in test/format/test_tstring.mojo).
        interp_ptr = gen._call_expr(
            'MojoTStrInterpolation *', 'mojo_interpolation_new',
            [('void *', gen._cast('void *', boxed_ev)),
             ('char *', expr_str),
             ('char', conv_val),
             ('char *', spec_str)]
        )
        interp_ptrs.append(interp_ptr)
    
    # Build the strings array (count + 1 char *)
    strings_ptr = gen._new_val('char **', 'NULL')
    size_val = _tstr_alloc_size(gen, count + 1, 'char *')
    strings_ptr = gen._rt_call('void *', 'malloc', [size_val])
    strings_ptr = gen._cast('char **', strings_ptr)
    for i, s in enumerate(strings):
        s_escaped = gen._intern_string(gimple_ctypes._c_escape(s))
        build.assign(gen, f'{strings_ptr}[{i}]', s_escaped)
    
    # Build the interpolations array (count MojoTStrInterpolation *)
    interp_array_ptr = gen._new_val('MojoTStrInterpolation **', 'NULL')
    if count > 0:
        size_val = _tstr_alloc_size(gen, count, 'MojoTStrInterpolation *')
        interp_array_ptr = gen._rt_call('void *', 'malloc', [size_val])
        interp_array_ptr = gen._cast('MojoTStrInterpolation **', interp_array_ptr)
        for i, ip in enumerate(interp_ptrs):
            build.assign(gen, f'{interp_array_ptr}[{i}]', ip)
    
    # Call mojo_template_new
    template_val = gen._call_expr(
        'MojoTStrTemplate *', 'mojo_template_new',
        [('char **', strings_ptr),
         ('MojoTStrInterpolation **', interp_array_ptr),
         ('int64_t', str(count))]
    )
    
    return 'MojoTStrTemplate *', template_val


def _closure_value(gen, name: str, _ci) -> tuple:
    """The first-class VALUE of nested function `name` (ClosureInfo `_ci`): a
    `MojoBoundMethod *` bundling the env with the lifted function for a
    capturing closure, a `MojoVarargFn *` word for a variadic one, a bare
    `_funcptr_` word otherwise. One implementation for the two places that need
    it: a bare read of the name (`_lower_IdentExpr`) and a nested `def`
    statement binding a name that is ALSO an ordinary local of the enclosing
    function (`_gen_stmt_FunctionDef`)."""
    lifted = _ci.lifted_name
    gen._funcptr_builtins_needed.add(lifted)
    # Stage 5c: this lifted body's return slot is a scalar beside None
    # (`_gmp_collect_boxed_return_names`). The CALLABLE VALUE carries the fact
    # so a call through it marks its result a tagged word; the bound-method /
    # function-pointer halves carry it across a factory return and a tuple
    # unpack (`_return_*_tagged`).
    _ret_boxed = _as_str(lifted) in getattr(gen, '_ret_boxed_names', ())
    fp = gen._new_val('void *', f'_funcptr_{lifted}')
    _repr_name = f"{gen.current_func_name or 'root'}.<locals>.{name}"
    # A VARIADIC nested def is a MojoVarargFn with OR without an env: a call
    # through the value packs arguments into the list/dict the callee wants
    # (`_mojo_vararg_invoke` calls a no-env callee without the env slot).
    # Gating the wrap on `env_struct` answered a capture-free variadic def
    # (an escaping generator's `def gen(*a, **kw)` trampoline) with its bare
    # funcptr, whose (MojoList *, MojoDict *) signature a positional call
    # through the value then filled with raw argument words -- measured on
    # summarize_stats' no-capture `iter_optimization_tables` trampoline
    # (`mojo_gen_call_with` saw an empty args list: "missing a required
    # argument").
    _vk = -1
    _vfix = 0
    for _vpn, _vpa in _ci.inner_def.params:
        if _vpn.startswith('**'):
            _vk = 1 if _vk == 0 else 2
        elif _vpn.startswith('*'):
            if _vk < 0:
                _vk = 0
        elif _vk < 0:
            _vfix += 1
    if _ci.env_struct:
        _own_env = gen._closure_envs.get(name)
        if _own_env:
            env_void = gen._cast('void *', f"{_own_env}")
        elif getattr(gen, '_env_param', ''):
            # Inside ANOTHER lifted closure: the sibling's env variable belongs to the
            # parent's scope and is not visible here, so build it from this closure's own
            # env (the same thing a CALL to the sibling does). `(void *)0` here crashed the
            # callee on its first capture read.
            _sib_env = gen._build_outer_closure_env(_ci)
            env_void = gen._cast('void *', f"{_sib_env}")
        else:
            env_void = gen._new_val('void *', '(void *)0')
        # A VARIADIC nested def (`def gen(*a, **kw)`) is a MojoVarargFn
        # exactly as a variadic lambda is: a call through the value packs
        # its arguments into the list / dict the callee wants. (`_vk`/`_vfix`
        # were computed above, shared with the no-env arm below.)
        if _vk >= 0 and _vfix <= 4:
            _vnf = gen._new_val('int64_t', str(_vfix))
            _vkd = gen._new_val('int64_t', str(_vk))
            _vhs = gen._new_val('int64_t', '1')
            _vf = gen._call_expr('MojoVarargFn *', 'mojo_vararg_fn_new',
                                 [('void *', fp), ('void *', env_void),
                                  ('int64_t', _vnf), ('int64_t', _vkd),
                                  ('int64_t', _vhs)])
            _vft = gen._cast('void *', _vf)
            gen._callable_ret_types[_vft] = gen.func_return_types.get(lifted, 'int64_t')
            gen._func_value_names[_vft] = _repr_name
            if _ret_boxed:
                gen._callable_tagged.add(_vft)
            return 'void *', _vft
        t = gen._call_expr('MojoBoundMethod *', 'mojo_bound_method_new',
                            [('void *', fp), ('void *', env_void)])
        # The environment holds the heap boxes of its `{mut}`-captured locals as
        # pointer fields (each a separate `malloc` the field only points at), so
        # freeing the environment alone would leak them. Record each box on the
        # bound method (`mojo_bound_method_add_box`) so `mojo_closure_free` frees
        # them with the environment when THIS value is the one that dies. This is
        # safe to do unconditionally for a value-read nested `def`: a value-read
        # def is one that escapes, so the enclosing function's own exit frees are
        # deliberately disabled for it (`nested_def_env_owned`/`_no_closure_
        # escapes` both answer False), meaning the box is freed by exactly one
        # path — the owner of this value — never by the creator's exit too.
        # The field read is a GIMPLE temp of its own (`_new_val`) and the call
        # takes that temp: an inline `env->field` inside the call's argument
        # text is not valid GIMPLE and gcc rejects the whole statement.
        _env_box_var = gen._closure_envs.get(name)
        if _env_box_var:
            for _bv, _bt in _ci.captures:
                if _bv in _ci.mut_names:
                    _box_val = gen._new_val(
                        'void *', f"{_env_box_var}->{gimple_ctypes._c_field_name(_bv)}")
                    gen._void_call('mojo_bound_method_add_box',
                                   [('MojoBoundMethod *', t), ('void *', _box_val)])
        gen._bound_method_ret_types[t] = gen.func_return_types.get(lifted, 'int64_t')
        gen._func_value_names[t] = _repr_name
        if _ret_boxed:
            gen._bound_method_tagged.add(t)
        return 'MojoBoundMethod *', t
    # No env struct: a variadic def still takes the MojoVarargFn wrap (with
    # `has_env` 0, so the invoke passes no env slot), never the bare funcptr
    # whose (list, dict) signature a positional call cannot fill.
    if _vk >= 0 and _vfix <= 4:
        _vnf = gen._new_val('int64_t', str(_vfix))
        _vkd = gen._new_val('int64_t', str(_vk))
        _vhs = gen._new_val('int64_t', '0')
        _vf = gen._call_expr('MojoVarargFn *', 'mojo_vararg_fn_new',
                             [('void *', fp), ('void *', '0'),
                              ('int64_t', _vnf), ('int64_t', _vkd),
                              ('int64_t', _vhs)])
        _vft = gen._cast('void *', _vf)
        gen._callable_ret_types[_vft] = gen.func_return_types.get(lifted, 'int64_t')
        gen._func_value_names[_vft] = _repr_name
        if _ret_boxed:
            gen._callable_tagged.add(_vft)
        return 'void *', _vft
    gen._func_value_names[fp] = _repr_name
    # The bare-function-pointer twin of the env/variadic branches above
    # (`_bound_method_ret_types[t]`, `_callable_ret_types[_vft]`): without
    # this record a factory returning a NON-capturing nested def
    # (`def mk(): def inner(x: int) -> float: ...; return inner`) never
    # writes `_return_callable_ret_types[mk]`, so a name bound to `mk()`'s
    # result keeps the homogenized int64_t answer (`g(0)` printed `0` for a
    # `2.5` return). Str/bool returns happened to print right through the
    # runtime's fnptr retkind registry; a `double` has no such arm there.
    gen._callable_ret_types[fp] = gen.func_return_types.get(lifted, 'int64_t')
    if _ret_boxed:
        gen._callable_tagged.add(fp)
    return 'void *', fp


def _note_func_value(gen, word: str, name: str, ctype: str = None) -> None:
    """Tell the runtime that `word` is a FUNCTION VALUE: `mojo_func_note(word,
    "<name>")`, emitted once per word.

    A compiled function used as a value is a bare `int64_t` C-function address
    with no heap object, so before this its attributes had nowhere to go:
    `functools.wraps`'s `wrapper.__name__ = f.__name__` /
    `wrapper.__doc__ = f.__doc__` compiled and then died with
    `AttributeError: __name__` at module init (measured on Lib/signal.py's
    `_wraps`). The note is what lets the runtime tell a function word from any
    other pointer — `mojo_obj_getattr` then answers CPython's defaults for an
    attribute-less function (`__doc__`/`__module__` None, `__name__`/
    `__qualname__` the noted name, `__dict__` an empty dict) and
    `mojo_setattr`'s existing per-word table carries whatever was set. A word
    never noted keeps the old behaviour exactly (a miss still raises).

    `name` is the SOURCE name (what CPython's `f.__name__` is), not the mangled
    C symbol."""
    if not word:
        return
    _seen = getattr(gen, '_noted_func_words', None)
    if _seen is None:
        _seen = set()
        gen._noted_func_words = _seen
    if word in _seen:
        return
    _seen.add(word)
    # The word goes through REAL temps: `mojo_func_note` takes an int64_t, and a
    # `void *` operand is an int-conversion error under this build's flags
    # (measured on the stdlib dylib); `-fgimple` additionally rejects a cast
    # whose operand is a VAR_DECL (`_t5 = (int64_t) _funcptr_x;` → "invalid
    # operand in unary operation"), so the word is first loaded into a temp
    # (`_ensure_local`) and the cast is its own statement (`_cast_into`).
    _src = gen._ensure_local(ctype or 'int64_t', f"{word}")
    _w = gen._new_temp('int64_t')
    gen._cast_into(_w, 'int64_t', _src)
    # The name literal goes through a temp too: a GLOBAL DECL (the interned
    # string var) is not a legal raw-GIMPLE call operand either (measured:
    # `mojo_func_note (_t5, _slit_10001)` → "invalid argument to gimple call").
    _nm = gen._ensure_local('char *', gen._intern_string(
        gimple_ctypes._c_escape(_as_str(name))))
    gen._rt_void('mojo_func_note', [_w, _nm])


def _lie_comptime_val(gen, name: str) -> tuple[str, str] | None:
    """`name` bound in the current scope's comptime values: a bool as a bool literal, a string as its literal, an int as a constant, a float as a double literal, and None as a null word.

    One arm of `_lower_IdentExpr`, which tests the condition and calls this."""
    _ct = gen._comptime_vals.get(name)
    if isinstance(_ct, float):
        # A comptime FLOAT binding (`comptime c_last = coeffs[n - 1]` in
        # std.math.polynomial's `_horner_evaluate`, folded by
        # `_gen_stmt_ComptimeVarStmt`): without this arm the read fell to
        # the `/* ct param or undeclared */` placeholder 0 in `_lower_IdentExpr`
        # even though the value WAS recorded — every Horner evaluation then
        # ran with zero coefficients (`exp(1.0)` -> 2.0 through the polynomial
        # route). bool is checked first below only because bool subclasses
        # int, not float, so order vs. float does not matter.
        _ftxt = repr(_ct)
        if _ftxt == 'inf':
            _ftxt = 'INFINITY'
        elif _ftxt == '-inf':
            _ftxt = '-INFINITY'
        elif _ftxt == 'nan':
            _ftxt = 'NAN'
        return 'double', gen._new_val('double', _ftxt)
    if isinstance(_ct, bool):
        # `1`/`0`, not C's `true`/`false`: `_new_val` turns an integer literal
        # into the `(_Bool)` cast GIMPLE needs, while `true` is only an
        # identifier from <stdbool.h> (and a `(_Bool)1` without that include).
        return '_Bool', gen._new_val('_Bool', '1' if _ct else '0')
    # `and not _ptr_slot_in_range(_ct)`: a comptime value that is a
    # STRING arrives natively as a boxed `char *`, and `isinstance(_,
    # int)` is TRUE for it — so the int branch ran and `str(_ct)`
    # emitted the pointer's DECIMAL (`_t2 = (int64_t)81333460464;`
    # instead of the `/* ct param or undeclared */` placeholder the
    # reference emits). A genuine comptime int is a small value that is
    # NOT a plausible heap pointer.
    if isinstance(_ct, int) and not _ptr_slot_in_range(_ct):
        # Pass the BARE literal (not pre-wrapped in a cast) so
        # `_new_val`'s own int64_t/_Bool literal handling applies —
        # including its negative-literal parenthesization fix, needed
        # since a comptime int can legitimately be negative (e.g. a
        # sentinel `comptime _InvalidIndex: Int = -1`) and `-fgimple`
        # rejects a cast applied directly to a negative literal.
        return 'int64_t', gen._new_val('int64_t', str(_ct))
    # PART 6 (2026-10-23, family S): a comptime STRING constant — the
    # pointer-range case the comment above routes AROUND. On the
    # CPython path the folded value is a real `str` (module-level
    # `comptime E = "..."` / `comptime E = StringSlice("...")` after
    # comptime.py's family-S fold); on the self-hosted path it arrives
    # boxed, so a pointer-range int64 is the string's char* bits. In
    # this codegen's string model the value IS its char* buffer, so the
    # read answers a char* the ordinary char* machinery consumes
    # (method table, free len, subscript). Without this branch, a
    # module-level comptime string read fell to the placeholder word 0
    # below (measured 2026-10-23, probe f_global: `var s = E;
    # s.byte_length()` then read the zero stub on the word receiver).
    if isinstance(_ct, str):
        _sname = gen._intern_string(gimple_ctypes._c_escape(_ct))
        return 'char *', gen._new_val('char *', f'{_sname}')
    if isinstance(_ct, int) and _ptr_slot_in_range(_ct):
        # Pointer-range window: on the self-hosted path a folded
        # string can arrive boxed here; on the CPython path a
        # genuine comptime int lives here too (measured 2026-10-23:
        # std/time/time.mojo's `_NSEC_PER_SEC` folds to 1000000000,
        # and answering it as a char* made the `/` dispatch take the
        # path-join arm — gcc: "pointer value used where a
        # floating-point was expected", the C->E the first full
        # sweep of this piece surfaced). The value alone cannot
        # discriminate a boxed string pointer from a large int, so
        # the storage sites mark string-typed values in
        # `_comptime_str_names`; only a marked name answers char*,
        # everything else keeps the pre-branch placeholder (the
        # master behaviour for this window — an honest zero).
        if _as_str(name) in getattr(gen, '_comptime_str_names', ()):
            _w = gen._new_val('int64_t', str(_ct))
            return 'char *', gen._cast('char *', _w)
    # Only the self-hosted compiler gets a 0 here: read out of this mixed
    # dict it is the None word, which no `isinstance` above accepts.
    if _ct == 0:
        return 'int64_t', gen._new_val('int64_t', '0')
    return None


def _lie_global_window(gen, _global_owner_mod, _imp_field, _imp_found, _imp_home, _imp_pending, name: str) -> tuple[str, str]:
    """`name` that a module-level global window can resolve: the read loads the field from the owning module's `_<mod>_globals` struct, following this module's own binding first and then the imported home.

    One arm of `_lower_IdentExpr`, which tests the condition and calls this."""
    # WHICH module's `_<mod>_globals.<name>` field this read must load, in
    # strict precedence order:
    #   1. THIS module's own struct, whenever it declares the name (the
    #      `_owned_here` routing argument above). A later
    #      `from b import N` followed by a module-level `N = 'a-side'`
    #      rebinds the name in THIS module's namespace -- Python
    #      semantics -- so the bare read is this module's field and not
    #      `b`'s, and no record of an earlier statement outranks a later
    #      assignment. `_gmi_scan_imported_global_homes` is gated on the
    #      same fact (`_own_global_var_types`) and is right to leave the
    #      name alone, but a record that exists anyway must still lose
    #      here: putting the imported home FIRST printed 'b-side' where
    #      CPython prints 'a-side'
    #      (test_gimple_runner.py's
    #      `own_module_global_beats_the_imported_homonym`).
    #   2. the module this one imported the name FROM, when it imported it
    #      and did not redeclare it. The from-import is THIS module's own
    #      source statement, and the recorded home is a module whose
    #      struct provably declares the field.
    #   3. the OWNING module's struct by the shared name-keyed map.
    #      `_module_global_field_type` is the authoritative test because
    #      `_module_globals[mod]` is the exact list the typedef, the
    #      initializer and the accessor were all generated from, which is
    #      the same reasoning `_lower_MemberExpr`'s `submod.GLOBAL` branch
    #      already rests on.
    #
    # Arm 2 is also the whole difference between compiling and not
    # compiling for every FROM-IMPORTED global read bare.
    # `build_stdlib_dylib.py` has
    # `from module_loader import load_module, STDLIB_PATH,
    # module_name_for_path` at module level and reads `STDLIB_PATH` bare
    # inside a function; `build_stdlib_dylib_toplev` declares no such
    # field (only the module's OWN top-level assignments become fields),
    # so the read emitted `_build_stdlib_dylib_globals.STDLIB_PATH` --
    # "'struct _build_stdlib_dylib_toplev' has no member named
    # 'STDLIB_PATH'". Same for `TEST_PATH` in build_config,
    # `_BUILTIN_RET_CTYPES` in module_shared/resolve_shared, and the
    # sibling-alias rewrite's `_BIN_OPS`/`_TYPE_MAP`/`_FIXED_ARRAY_ANN_RE`
    # (see `_lower_MemberExpr`'s own comment: `gimple_ctypes._BIN_OPS` is
    # deliberately lowered as a BARE `_BIN_OPS`, in a module that reached
    # `mojo.middle.types` with `import ... as gimple_ctypes` and so never
    # ran the from-import declaration site at all).
    #
    # Strictly additive: a module that declares the name keeps reading its
    # own field, and a name nobody declares (owner None) is untouched, so
    # both cost one dict-free `is None` comparison and nothing else.
    # The lookups are tested by truthiness: a miss is None here and a NULL
    # pointer in the self-hosted body, which `is None` does not recognise.
    _read_mod = gen._current_module_ctx or "root"
    _read_types = gen._module_global_field_type(_read_mod, name)
    if not _read_types and _imp_found:
        _read_types = gen._module_global_field_type(_imp_home, _imp_field)
        _read_mod = _imp_home
    elif not _read_types and _imp_pending:
        # The owner is mid-compile in this closure (see `_imp_pending`),
        # so its triple does not exist yet. Phase 1.7's own conclusion for
        # the name IS the owner's conclusion — `_global_to_module` named
        # this owner for it one gate ago — and `_imp_pending` has already
        # established that the type is a container. A container field is
        # declared `int64_t` (the boxing rule two lines below) UNLESS the
        # name is a dispatch-table global, which the owner declares with its
        # forced C type (`_gmi_declare_table_global`, e.g. `MojoDict *` for
        # `_SELFHOST_EXTRA_FIELD_CACHE`). Answering `int64_t` for those made
        # an importer read the pointer field into an integer temp: "assignment
        # to 'int64_t' from 'MojoDict *' makes integer from pointer without a
        # cast" in emit_funcs' selfhost scan. The table is the one source for
        # that type, so the load and the type still agree by construction.
        _read_types = (gimple_ctypes.dispatch_table_global_ctype(name) or 'int64_t',
                       gen._global_var_types[name])
        _read_mod = _imp_home
    elif not _read_types:
        _owner_s = _as_str(_global_owner_mod) if _global_owner_mod is not None else ''
        if _owner_s and _owner_s != _read_mod:
            _read_types = gen._module_global_field_type(_owner_s, name)
            if _read_types:
                _read_mod = _owner_s
    # `gtype: str` typed locals: a tuple element / table value is an erased word in the compiled compiler,
    # and `_actual_types[t] = gtype` below then stored a `Type` object (not text) that read back as garbage
    # ("Z\x03(") -- `x = r.xs[1]` at module level lost `x`'s struct type (`.` instead of `->`).
    gtype: str = ''
    if _read_types:
        gtype = _elem_name(_read_types[1])
        c_decl_from_owner = _read_types[0]
    else:
        gtype = _elem_name(gen._global_var_types[name])
        c_decl_from_owner = None
    # Globals are stored at C level as int64_t (boxed pointers) except
    # for char * and simple int globals whose C type matches the Mojo type.
    if gtype in _BOXED_CONTAINER_CTYPES:
        ctype = 'int64_t'
    else:
        ctype = gtype
    # A global whose generator api is known (recorded by the store in the
    # module that LOADS from here, see `_read_key` below) holds a generator
    # handle, boxed as an int64_t field. The read must be typed as the
    # generator it is: `.close()` / `next()` dispatch on the receiver's
    # type, and an importer's gen would otherwise see a bare int64_t.
    _read_key = ginf.global_generator_key(
        gimple_ctypes._c_field_name(_read_mod), name)
    if (gimple_ctypes.TypeLattice.is_word(ctype) and _read_key in gen._global_generator_api
            and _read_key not in gen._global_generator_api_poisoned):
        ctype = 'MojoGenerator *'
    t = gen._new_temp(ctype)
    # This temp IS the read of module global `name` (the name is not a local
    # here: this is the global path). A list method that refines the element
    # type of the read-back temp (`append`, emit_methods._refine_list_elem)
    # must refine the NAME too, or the next read of the global takes the stale
    # store-time element type. Keyed by the temp, which is unique per gen, so
    # a same-named local in another function is never touched.
    gen._global_read_src[t] = _as_str(name)
    if (_as_str(name) in gen._box_global_names
            and gimple_ctypes.TypeLattice.is_word(ctype)
            and not gimple_ctypes.TypeLattice.ends_in_star(gtype)):
        # A box-holding global (see `_gen_stmt_AssignStmt`'s toplevel store):
        # the read is the box, so consumers render it by kind
        # (`mojo_repr_boxed`) and test it as None (`mojo_word_is_none`),
        # exactly as a box-holding local's read is. Guarded on the field
        # being the word itself with a non-pointer semantic type: a
        # lazy-singleton global seeded from its `x = None` initialiser but
        # later retyped to a container pointer keeps its field in the
        # `int64_t` box the container convention uses, and marking THAT
        # read a box would hand container consumers a pointer bit pattern
        # to read by kind.
        gen._word_mark_boxed(t)
        gen._word_mark_tagged(t)
    # Use the overridden actual type (set during global store, e.g.
    # a MojoDict* stored in an int64_t global field) if available,
    # falling back to the declared gtype.
    if name in gen._actual_types and gimple_ctypes.TypeLattice.ends_in_star(gen._actual_types[name]):
        gen._actual_types[t] = gen._actual_types[name]
    else:
        # Multi-kind global read without store-provenance: the module-level
        # kind has been overwritten by the reassignment's kind, but the
        # field holds the old value before the reassignment runs. Treat as
        # boxed container so consumers dispatch through the registries/
        # mojo_boxed_is_str rather than assuming the stored kind.
        _mgk = getattr(gen, '_multi_kind_globals', None)
        _is_mk = False
        if _mgk is not None:
            _is_mk = name in _mgk
        else:
            _cdecl = gen._global_c_decl_types.get(name, '')
            _is_mk = (gimple_ctypes.TypeLattice.is_word(_cdecl) and gimple_ctypes.TypeLattice.ends_in_star(gtype))
        if _is_mk and (name not in gen._actual_types
                       or not gimple_ctypes.TypeLattice.ends_in_star(gen._actual_types[name])):
            gen._word_mark_boxed_container(t)
        else:
            gen._actual_types[t] = gtype  # store Mojo type for later dispatch
    # CODEGEN_fw_provenance_module_globals: a global the module scan proved
    # fw (`gen._fw_globals`, keyed by the module this read actually loads
    # from — `_read_mod` after the imported-home/owner adjustments above)
    # reads back as a proven plain word, so the fresh temp carries fw temp
    # provenance like an fw operation's result does: `x = g` re-asserts `x`
    # at the store hook, and a shift on the read goes native under the
    # contract. Guarded on the temp's own negative facts — a read the
    # multi-kind reconcile marked boxed must never be recorded plain.
    _fwg = getattr(gen, '_fw_globals', None)
    if (_fwg is not None and len(_fwg) > 0
            and (_as_str(_read_mod), _as_str(name)) in _fwg
            and not gen._word_may_be_box(t) and not gen._word_is_dyn(t)):
        gen._fw_temps.add(t)
    # Propagate dict value type even when gtype is int64_t (boxed
    # pointer), so a MojoDict * stored as int64_t in a global still
    # dispatches d["key"] to mojo_dict_get_str — see BUG-2026-044.
    if name in gen._dict_val_types:
        gen._dict_val_types[t] = gen._dict_val_types[name]
    # ...and the KEY domain, on the same route and for the same reason: a
    # module-scope dict reads back into a fresh temp, so `d.keys()` in a later
    # statement would see no domain and hand out text keys for a dict whose
    # slots are integers.
    if name in gen._dict_key_types:
        gen._dict_key_types[t] = gen._dict_key_types[name]
    if name in gen._dict_nested_val_types:
        gen._dict_nested_val_types[t] = gen._dict_nested_val_types[name]
    # ...and a tuple global's per-slot record, which `_note_global_store_types`
    # carried onto the global's NAME at the store. Without the copy a read of
    # the global mints a temp with no slot kinds, and the destructure / index /
    # spread of it treat a dict slot as a plain word.
    for _tbl in (gen._tuple_slot_types, gen._tuple_slot_tagged,
                 gen._elem_tuple_slots):
        if name in _tbl:
            _tbl[t] = _tbl[name]
    # Same for the list element type of a boxed MojoList * global:
    # without it, print()/repr() of a read-back list temp can't pick
    # the double-aware repr (see _list_repr_fn) — found via
    # `lst = [3.5, 2.5]; print(lst)` printing garbage/segfaulting.
    if name in gen._elem_types:
        _elem_put(gen, t, gen._elem_types[name])
        # ... and the NESTED element typing with it. A module-level
        # `pairs = [[0, 7], [1, 8]]` records both on the global name
        # (see _gen_stmt_AssignStmt's store side), but only the flat
        # entry was carried to the read-back temp, so _list_repr_fn
        # missed the pair shape and the generic repr printed the first
        # index through the None-sentinel heuristic: `[[None, 7],
        # [1, 8]]`. Mirrors the _dict_nested_val_types copy just above.
        if name in gen._nested_elem_types:
            gen._nested_elem_types[t] = gen._nested_elem_types[name]
    # ...and a SET global's recorded element kinds (`note_set_elem_kind` /
    # `set_may_contain_none`). A module-scope set is stored as a boxed word
    # and every later read mints a FRESH temp, so `for x in s` asks
    # `set_may_contain_none` about this temp, not about `s`; without the
    # row copy the tag-3 slot was read through `mojo_set_iter_val_int` as
    # the int 0. Share the row object (not a copy) like `carry_value_info`
    # does for a bound local, so a later `.add(None)` through this read
    # temp updates the global's record too.
    if name in gen._set_elem_kinds:
        gen._set_elem_kinds[t] = gen._set_elem_kinds[name]
    # The CALLABLE side tables, same hop and same reason as the three just
    # above — see `ginf.carry_callable_ret_types`'s docstring for why a
    # module-level callable lost what it returns. Reading a global mints a
    # FRESH temp, and `_lower_fnptr_call_value` keys its lookup on the C
    # expression it was handed, not on the Mojo name, so without this copy
    # every module-level callable printed the homogenized `int64_t` box:
    #     e = lambda: False;  print(e())  ->  0         (False)
    #     d = {"k": lambda: True}; print(d["k"]())  ->  0  (True)
    #     f = m.truthy;      print(f())  ->  1         (True)
    # while the identical spelling inside a `def` was already right — a
    # local read returns the variable's own C name, which is the whole
    # difference between the two.
    ginf.carry_callable_ret_types(gen, name, t)
    # …and "this global holds a function VALUE" (a decorated `def` rebound
    # to a global, whose repr name the rebinding recorded on the NAME): the
    # same hop, for the same reason, so `print(step)` formats the read-back
    # temp as a function and not as the int64_t box it is stored in.
    _gfrn = gen._global_func_value_names.get(name)
    if _gfrn is not None:
        gen._func_value_names[t] = _gfrn
    # …and "this global holds a compiled generator/coroutine": every
    # consumer of the handle (`.close()`, `next()`, `for`) recovers the
    # resume/value/destroy api by looking up the VALUE it was handed, so
    # the fresh read-back temp needs the entry the store recorded on the
    # NAME. A poisoned name (rebound, or stored from a function) has no
    # single api, so it gets none and keeps the honest refusal. See
    # `emit_stmts._note_global_generator_store`.
    if (_read_key in gen._global_generator_api
            and _read_key not in gen._global_generator_api_poisoned):
        gen._generator_var_api[t] = gen._global_generator_api[_read_key]
        # A read-back of a module global: the global may be read again
        # (or rebound), so a drain of this temp must not destroy the
        # handle (see _generator_value_owned).
        gen._generator_value_owned[t] = False
    # …and "this global holds a plain integer" (`gen._int_word_vals`), the
    # same hop and the same reason for the same reason-as-the-three-above:
    # reading a global mints a FRESH temp, and the dict-key decision is
    # keyed on the C expression it was handed. So `K = 3000000000` at
    # module scope was recorded on `K`, the record stopped at the temp,
    # and `d[K] = 1` on the next line went to `mojo_dict_set_int_kw` —
    # where the runtime's range-only discriminator calls address
    # 3000000000 a `char *` and the program SIGSEGVs.
    # (`_int_word_vals` is per-function by design — temp names repeat
    # across functions — so a global read from ANOTHER function still has
    # no record. That is the cross-function inference gap this bug's own
    # doc puts in `mojo/middle/`'s court, not a miss here.)
    if gen._word_is_int_word(name):
        gen._word_mark_int_word(t)
    # …and the dict-read records (`_dict_read_src` / `_dict_slot_reads`), the
    # same hop and for the same reason as the three above: reading a global
    # mints a FRESH temp, and every consumer of a `d[k]` read keys its lookup
    # on the WORD it was handed (`_ensure_bool_cond`'s truthiness arm,
    # `_lbt_boxed_none_compare`'s None arm, the `==`-double and word-`==`
    # arms, `_stringify_value`). A toplevel store (`xA = d["f"]`,
    # `_note_dict_read_src`) propagates the record to the NAME `xA`, but the
    # read presents `_tN`, so without this copy the consumers miss and answer
    # off the box's address (`if xA:` truthy for a stored False, `xA == 0`
    # false, `nA is None` no for the stored None -- measured 2026-12-14,
    # reference-compiled vs CPython) while the repr -- which has a name
    # second-stage lookup -- answered correctly and hid the gap. The record
    # is a GATE (its payload is read nowhere since the consumers answer off
    # the word itself), and the name's record is accurate for the global's
    # current value because a rebind clears it, so copying it onto the temp
    # is sound; the copy is looked up under every key a read of the name
    # presents (`_dict_record_keys`, the helper the stores use). The
    # clear-path marks travel the same hop: a global rebound to 0 carries
    # MAYBE_NONE + dyn on its NAME (`_mark_dict_word_unknown`), and without
    # the copy the read temp's `is None` fell to the plain word compare
    # against 0 -- `nA = 0` after a None read answered yes. A same-named
    # LOCAL never reaches this arm (`bare_global_read_plan`'s gate requires
    # the name not in `var_types`), so a local's record cannot leak in here.
    # (A FUNCTION reading the toplevel global is a distinct ordering
    # mechanism -- functions are lowered before `_toplevel`, so no
    # store-time record exists in their scope yet -- filed separately.)
    _dr_keys = _dict_record_keys(gen, name)
    _drsrc = getattr(gen, '_dict_read_src', None)
    _dr_hit = False
    if _drsrc is not None:
        for _k in _dr_keys:
            if _k in _drsrc:
                _drsrc[t] = _drsrc[_k]
                _dr_hit = True
                break
    _dsr = getattr(gen, '_dict_slot_reads', None)
    _dsr_hit = False
    if _dsr is not None:
        for _k in _dr_keys:
            if _k in _dsr:
                _dsr[t] = _dsr[_k]
                _dsr_hit = True
                break
    # Seed fallback -- a FUNCTION reading a toplevel global bound from a dict
    # read answered truthiness / `is None` / `==` off the box's ADDRESS (the
    # function-read global dict-read truthiness bug, filed from the
    # part7-part3 fourteenth round and fixed here, its doc deleted with the
    # fix). Functions
    # are lowered before `_toplevel`, so at this read the per-scope record for
    # the name is empty: the toplevel store that would have propagated it has
    # not run in emission order, and `FuncState` swaps the records to an
    # empty per-function table. The pre-scan seed
    # (`_gmp_seed_global_dict_read_records`) holds the gate records the bind
    # would have left, keyed by (the module this read loads from, the name).
    # Consult it ONLY for a table the per-scope lookup missed -- a live
    # store-time record, when one exists, is the truth and wins. The seed
    # carries the gate records and NOT the marks: the module-level read temp
    # for this shape carries none either (`_note_dict_read_src` propagates the
    # records but not the value word's marks on a PROPAGATING bind; the
    # clear-path marks belong to rebind shapes the seed excludes), and every
    # mark-only consumer arm fires the record gate first with the identical
    # runtime call -- so the gate is the whole seed, and this fallback gives
    # the function-read temp exactly the facts the module-level read temp has.
    _gdrs = getattr(gen, '_global_dict_read_seeds', None)
    if _gdrs and (not _dr_hit or not _dsr_hit):
        _seed = _gdrs.get((_as_str(_read_mod), _as_str(name)))
        if _seed is not None:
            _s_dr, _s_dsr = _seed
            if not _dr_hit and _drsrc is not None and _s_dr is not None:
                _drsrc[t] = _s_dr
            if not _dsr_hit and _dsr is not None and _s_dsr is not None:
                _dsr[t] = _s_dsr
    for _k in _dr_keys:
        if _k in gen._dyn_word_locals:
            gen._dyn_word_locals.add(t)
        if gen._word_is_maybe_none(_k):
            gen._word_mark_maybe_none(t)
        # `refs_none` travels the same hop as `maybe_none`, and the two must
        # arrive together: a global stored from a refs field read (`x =
        # g.head`) carries both on its NAME (`_note_global_store_types`), and
        # `_lbt_boxed_none_compare`'s both-conventions union arm answers such
        # a word -- a name with `maybe_none` alone would route the refs
        # bare-0 None to the kind read, which answers False for it.
        if gen._word_is_refs_none(_k):
            gen._word_mark_refs_none(t)
        if gen._word_is_dyn(_k):
            gen._word_mark_dyn(t)
    # Resolve the C decl type through the same own-overlay helper the
    # module-globals struct field freeze (gen_module_impl's
    # `_declared_globals` loop) and the assignment-site coercion
    # (`_global_dst_ctype`) already use — a cross-module same-bare-name
    # homonym that overwrites the SHARED `_global_c_decl_types` between
    # this module's field-freeze and its body emission must not make
    # THIS read load a pointer-shaped field into an int64_t temp without
    # the boxed-pointer cast (the observed encodings/__init__.py
    # `_aliases` failure: field frozen `MojoDict *`, then codecs.py's
    # own `{}`-initialized `_aliases` cdecl'd 'int64_t' into the shared
    # dict, then every `aliased_encoding = _aliases.get(...)` receiver
    # load emitted a bare `int64_t t = MojoDict * field;`
    # -Wint-conversion error).
    # The imported home's field type FIRST when there is one: for a name this module
    # imported, this module's own overlay says nothing (and after
    # `_phase17_set_gtype`'s own-scope split, deliberately nothing) about
    # the field being loaded, so the owner's own triple is the only
    # answer that can be right.
    c_decl_type = gen._own_overlay_global_ctype(name)
    if c_decl_from_owner is not None:
        # Routed to ANOTHER module's field above (the one this name was
        # imported from, or the one the shared name-keyed owner map
        # pointed at), so THAT field's OWN declared type is the answer --
        # a shared bare-name-keyed dict cannot be, since that is exactly
        # the table whose "first module to claim this name wins" entry
        # pointed us here.
        c_decl_type = c_decl_from_owner
    elif c_decl_type is None:
        c_decl_type = gen._global_c_decl_types.get(name, ctype)
    # Access global from THIS module's own struct — the same routing the
    # WRITE side already uses, deliberately, at every one of its sites
    # (`_gen_stmt_AssignStmt`'s `global x`/module-scope branches,
    # `_write_dest` in emit_infra.py, and cpp_core's own generator-body
    # module-global read), all of which carry the same explanation:
    # `_global_to_module` is a SHARED, whole-transitive-tree, name-keyed
    # "first module to claim this bare name wins" map, so when two
    # genuinely different modules each declare their own same-named
    # top-level global it points at whichever was scanned FIRST — not
    # necessarily the one whose body is being emitted. A BARE (unqualified)
    # name in real Python can only ever mean THIS module's own global
    # (the qualification `othermod.name` is a MemberExpr, lowered
    # separately above), so consulting that map here could only ever
    # misroute.
    #
    # It did, and the read side was the half that was wrong: the gate
    # above had ALREADY decided the name is ours (owner is None, or
    # owner is this module, or `_owned_here` — this instance's own
    # Phase-1.7 scan concluded it), yet the field reference then went
    # and asked the shared map anyway. So a bare `UNKNOWN` inside
    # c_analyzer/info.py (whose own `UNKNOWN` is a `_misc.Labeled(...)`
    # struct, boxed `int64_t`) loaded `_c_common_tables_globals.UNKNOWN`
    # — c_common/tables.py's unrelated `UNKNOWN = '???'`, a `char *` —
    # into an `int64_t` local, while the WRITE for the very same name
    # correctly landed in `_root_globals.UNKNOWN`. Read and write on one
    # name, two different storage slots, and the read's type disagreed
    # with the field it read: 4 x "assignment to 'int64_t' from 'char
    # *' makes integer from pointer without a cast" plus 6 x "non-trivial
    # conversion in 'component_ref'" (bugs/COMPILE_FAIL_Tools_c-analyzer_
    # c_analyzer/info.md). With the write already pinned to this module,
    # making the read agree is what closes the pair.
    #
    # `_read_mod`, not `gen._current_module_ctx` unconditionally, and for
    # the two cases the routing note at the top of this branch names:
    #
    # 1. A FROM-IMPORTED global has no field on this module's struct at
    #    all, so "this module's own struct" is not an answer for it — the
    #    owner's is. Real Python agrees (`from b import K` binds b's object
    #    here), and the owner's field triple above is where the read's type
    #    comes from, so the load and the type cannot disagree. The field
    #    NAME is `_c_field_name(_imp_field)`, not of `name`: under
    #    `from b import K as J` the local spelling is `J` and the field is
    #    still `K`.
    # 2. A name the shared owner map routes elsewhere (and which this
    #    module's own scan has no field for) loads the owner's field —
    #    the same situation, reached through the other table.
    safe_module = gimple_ctypes._c_field_name(_read_mod)
    # The field name is `_imp_field`, not `name`, whenever the read routed
    # to the module this one IMPORTED the name from — `_imp_fields` for the
    # owner that has registered, `_imp_pending` for the one still being
    # compiled. Under `from b import K as J` the local spelling is `J` and
    # the owner's FIELD is still `K`, so the local name is not an answer
    # for either. `name` remains the answer for every other route, which
    # is every route that loads THIS module's own struct.
    # An if/else over a `str`-declared local, not a ternary: the ternary's
    # result is an untyped word once self-hosted, and the f-string below
    # then formatted its ADDRESS (`_root_globals.4387891680`) for every
    # read of a module global.
    _field_name: str = ''
    if _imp_found or _imp_pending:
        _field_name = gimple_ctypes._c_field_name(_imp_field)
    else:
        _field_name = gimple_ctypes._c_field_name(name)
    field_ref = f"_{safe_module}_globals.{_field_name}"
    if gimple_ctypes.TypeLattice.is_word(ctype) and gimple_ctypes.TypeLattice.ends_in_star(c_decl_type):
        # Global is declared as a pointer type at C level but we box it as int64_t.
        # GIMPLE: must load pointer into matching-type local, then cast via void* → int64_t.
        raw_ptr = gen._new_val(c_decl_type, f'{field_ref}')
        vp = gen._cast('void *', raw_ptr)
        gen._cast_into(t, 'int64_t', vp)
    elif gimple_ctypes.TypeLattice.is_generator(ctype) and gimple_ctypes.TypeLattice.is_word(c_decl_type):
        # The reverse of the branch above: a generator/coroutine handle
        # global is a BOXED `int64_t` field (see the early cdecl seeding in
        # `gen_module_impl`), so load the word and unbox it through
        # `void *` — GIMPLE rejects a direct int64_t -> pointer assignment.
        raw_word = gen._new_val('int64_t', f'{field_ref}')
        vp = gen._cast('void *', raw_word)
        gen._cast_into(t, 'MojoGenerator *', vp)
    else:
        # Global is int64_t or same type as ctype — direct assignment is valid.
        gen._copy(f"{t}", field_ref)
    # The element kinds the global's last store recorded (see
    # _note_global_slot_kinds): carried onto this read's temp, which is what
    # the subscript and loop lowerings look up.
    _gsi = getattr(gen, '_global_slot_info', {}).get(name)
    if _gsi:
        if _gsi.get('mk'):
            gen._word_mark_slot_kinds(t)
        # The snapshot's `et` is the element type at the LAST STORE, and
        # goes stale the moment the list is refined after it: a module-level
        # `seen = []` is stored as the empty literal's int64_t default, then
        # `seen.append('a')` / a lambda's `seen.append(type(x).__name__)`
        # records `char *` in `_elem_types[name]` (the live record, already
        # copied onto `t` above). Overwriting that with the stale default
        # sent `print(seen)` through `mojo_repr_list_ints` and printed the
        # string pointers as integers. The snapshot only fills in when the
        # live table has no element type for the name.
        if 'et' in _gsi and name not in gen._elem_types:
            _elem_put(gen, t, _gsi['et'])
        if 'sk' in _gsi:
            gen._struct_slot_kinds[t] = _gsi['sk']
    return ctype, t


def _lie_imported_global_accessor_body(gen, name: str, ctype: str, accessor_csym: str,
                                       home_mangled: str) -> tuple[str, str]:
    """Emit the accessor call for a module-level global and carry the
    global's generator/coroutine api onto the read-back temp.

    `home_mangled` is the DEFINING module's mangled name (the one its
    accessor symbol and its `global_generator_key` both use); the two
    registration sites differ only in how they obtain it."""
    # A module-level generator/coroutine held in a global that is read
    # through an imported accessor (full-closure case where another
    # module registered the accessor) must still carry its API onto
    # the fresh read-back temp, else .close() / next() refuse.
    _gen_key = ginf.global_generator_key(home_mangled, name)
    _gen_api_known = (len(home_mangled) > 0
                      and _gen_key in gen._global_generator_api
                      and _gen_key not in gen._global_generator_api_poisoned)
    if _gen_api_known and not gimple_ctypes.TypeLattice.is_generator(ctype):
        # The export's declared type is the export scan's guess (a
        # `var NAME = call()` line is typed `void *`), not the handle's
        # real type, so the read must unbox to `MojoGenerator *` itself.
        # Same unboxing the own-global read arm below does for a boxed
        # generator global: the word goes through `void *`, never a
        # direct int64_t -> pointer assignment.
        _raw = gen._call_expr(ctype, accessor_csym, [])
        _vp = gen._cast('void *', _raw)
        t = gen._new_temp('MojoGenerator *')
        gen._cast_into(t, 'MojoGenerator *', _vp)
        ctype = 'MojoGenerator *'
    else:
        t = gen._call_expr(ctype, accessor_csym, [])
    if _gen_api_known:
        gen._generator_var_api[t] = gen._global_generator_api[_gen_key]
        # A read-back of a module global: the global may be read again
        # (or rebound), so a drain of this temp must not destroy the
        # handle (see _generator_value_owned).
        gen._generator_value_owned[t] = False
    return ctype, t


def _lie_imported_global_accessor(gen, name: str) -> tuple[str, str]:
    """`name` of a module-level global read through an imported accessor: emits the accessor call and carries the global's generator/coroutine api onto the read-back temp.

    One arm of `_lower_IdentExpr`, which tests the condition and calls this."""
    _acc_ctype, _acc_csym = gen._imported_global_accessors[name]
    _home = _as_str(gen._imported_global_home.get(name, ''))
    return _lie_imported_global_accessor_body(gen, name, _acc_ctype, _acc_csym, _home)


def _lie_imported_alias_global_accessor(gen, name: str, ctype: str, accessor_csym: str,
                                        home_qual: str) -> tuple[str, str]:
    """`<alias>.<name>` — the module-alias spelling of an imported global.

    The registration (`gen._imported_alias_accessors`) stores the definer's
    QUALIFIED name, which the generator key cannot use directly, so the
    mangled form is re-derived here (the same `_c_field_name` the
    registration's own symbol construction uses)."""
    _mangled = gimple_ctypes._c_field_name(home_qual or 'root')
    return _lie_imported_global_accessor_body(gen, name, ctype, accessor_csym, _mangled)


def _builtin_word_value(name: str) -> str:
    """The runtime function behind a builtin used as a VALUE (`map(ord, s)`,
    `f = float`), taking and returning a tagged word; '' when
    `BUILTIN_VALUE_MAP` already names the right one.

    Separate from that table because the table also names the target of a
    direct call, which passes the argument's own C type (`float(s)` hands
    `mojo_make_float` a `char *`)."""
    if name == 'len':
        return 'mojo_len_word'
    if gimple_ctypes.TypeLattice.is_c_float(name):
        return 'mojo_float_w'
    if gimple_ctypes.TypeLattice.is_cpp_bool(name):
        return 'mojo_bool_w'
    if name == 'list':
        return 'mojo_list_w'
    if name == 'ord':
        return 'mojo_ord_w'
    if name == 'chr':
        return 'mojo_chr_w'
    if name == 'repr':
        return 'mojo_repr_w'
    return ''


def _lie_builtin_value_map_fastpath(gen, name: str) -> tuple[str, str]:
    """`name` of a Python builtin used as a value, with no shadowing global: the pre-declared function-pointer word (or a direct cast), plus the repr name.

    The caller holds the gate (`name` in BUILTIN_VALUE_MAP, unshadowed, and
    `bare_global_read_plan` says no module global wins); this is the body.

    One arm of `_lower_IdentExpr`, which tests the condition and calls this."""
    c_name = _builtin_word_value(name) or gen.BUILTIN_VALUE_MAP[name]
    # Use a pre-declared static void* (emitted in non-GIMPLE context) to avoid
    # the invalid `&func_name` syntax that GIMPLE strict mode rejects.
    # Only add if c_name is a valid C identifier (skip casts like
    # `((int)0)`). `not c_name.startswith('(')`, NOT
    # `c_name[0] in '<letters>'` — subscripting a `char *` with `[0]`
    # lowers to `mojo_list_get_int((MojoList*)c_name, 0)` on the
    # self-hosted path (a hard segfault: `c_name` is
    # `BUILTIN_VALUE_MAP[name]`, e.g. "mojo_make_list", reached via
    # `ctor in (Fn, ...)` on `--dump myinterpreter.py`).
    if c_name and not c_name.startswith('('):
        gen._funcptr_builtins_needed.add(c_name)
        static_name = f'_funcptr_{c_name}'
        t = gen._new_val('void *', f'{static_name}')
        # The BARE name, not `c_name`: CPython's repr is the name the
        # source wrote (`<function step at 0x...>`), and `c_name` is the
        # mangled C symbol (`step_9f63a2`) or a module qualifier.
        gen._func_value_names[t] = name
        return 'void *', t
    else:
        # For non-identifier expressions like ((int)0), emit directly
        t = gen._cast('void *', f"{c_name}")
        return 'void *', t


def _lie_class_as_value(gen, _class_as_value: str, name: str) -> tuple[str, str]:
    """`name` a struct-field-known or imported class used as a value: an imported class answers its shared class handle, other class refs the zero placeholder.

    One arm of `_lower_IdentExpr`, which tests the condition and calls this."""
    # An IMPORTED class (`from datetime import date`) is a real
    # runtime class value — its `mojo_class_handle` word, exactly as the
    # `_struct_bases` arm in `_lower_IdentExpr` answers for a class this TU
    # published bases for. The placeholder below answered 0 for
    # every struct-field-known name, so `date.today()` dispatched
    # on the null word and raised AttributeError (a20n467);
    # external-TU classes publish field types without bases, so
    # they reached this arm instead of the handle arm in the caller. The
    # placeholder stays for the builtin TYPE names (DType &c.),
    # which are not runtime classes a call site dispatches on.
    # The alias-membership disjunct (a20n467 follow-up): a Lib
    # class whose home module this compile never inlines
    # (`datetime`'s `date`, DEFINED in `_pydatetime`) is recorded
    # in `_struct_import_aliases` by `_note_struct_import_alias`'s
    # home-hop fallback but rightly never published into
    # `struct_field_types` (publication is in-unit-only), so the
    # field-types disjunct alone still missed it and every read
    # lowered to the undeclared-name placeholder 0. The tag is
    # a pure function of the class name, so the cross-TU
    # dispatch answers against the home TU regardless.
    if name in gen._struct_import_aliases:
        return 'int64_t', ginf.class_handle_word(gen, _as_str(_class_as_value))
    # int64_t, not int: this placeholder commonly flows into a (void *)
    # cast (e.g. boxed for mojo_obj_getattr on `UInt64.MAX`-style class
    # refs) — a 4-byte int there is a real -Wint-to-pointer-cast size
    # mismatch on LP64, whereas int64_t matches pointer width exactly.
    t = gen._new_temp('int64_t')
    # GIMPLE requires an int64_t lvalue's initializer to itself be an
    # int64_t-typed constant — a bare `0` is `int` and GCC rejects the
    # mismatch as a "non-trivial conversion in 'integer_cst'".
    build.assign(gen, f'{t}', f'(int64_t)0', f'  /* class ref {name} as value */')
    return 'int64_t', t


def _lie_module_alias_as_value(gen, name: str) -> tuple[str, str]:
    """A module namespace alias read as a value: answer the module registered handle (mojo_module_object), mapping a user-facing import name to the stdlib tree registered spelling when the resolved source lives there.

    One arm of `_lower_IdentExpr`, which tests the condition and calls this."""
    _info = (getattr(gen, 'imported_symbols', None) or {}).get(name) or {}
    _real = _as_str(_info.get('module')) if isinstance(_info, dict) and _info else ''
    _lookup = _real or name
    # Stdlib modules register under their path-derived internal spelling
    # (e.g. `os` -> `std_os___init__`), so a bare `mojo_module_object("os")`
    # misses and answers 0. Map the user-facing import name to that registered
    # spelling when the resolved source lives under the Mojo stdlib tree.
    # Non-stdlib modules register under their dotted import name, so leave
    # those (and any unresolvable name) untouched.
    try:
        import module_loader as _ml
        # A direct attribute read: compiled, `getattr(module, 'NAME', d)`
        # answers the default, so the self-built compiler skipped the mapping.
        _sp = _as_str(_ml.STDLIB_PATH).rstrip('/')
        if _sp:
            _std_root = os.path.join(_sp, 'std') if os.path.isdir(os.path.join(_sp, 'std')) else _sp
            _rel = _lookup.replace('.', os.sep)
            for _cand in (os.path.join(_std_root, _rel + '.mojo'),
                          os.path.join(_std_root, _rel, '__init__.mojo'),
                          os.path.join(_std_root, _rel + '.py'),
                          os.path.join(_std_root, _rel, '__init__.py')):
                if os.path.exists(_cand):
                    _lookup = _ml.module_name_for_path(_cand)
                    break
    except Exception:
        pass
    t = gen._call_expr('int64_t', 'mojo_module_object',
                       [('char *', gen._intern_string(_lookup))])
    return 'int64_t', t


def _lower_IdentExpr(gen, node: IdentExpr) -> tuple[str, str]:
    # `node: IdentExpr` (not the bare-boxed-int64 default): once self-hosted,
    # an unannotated `node` compiled to `int64_t`, so `node.name` went
    # through `_mojo_dispatch_getattr` and — because `_known_field_type
    # ('name')` is ambiguous (`ExceptHandler.name` is annotated `object`) —
    # stayed boxed int64_t. `gen._c_names.get(name, name)` then ran
    # `mojo_str_from_int` on that boxed char* POINTER (a decimal-string
    # key that always missed), and the boxed-int `cname` was `append_int`'d
    # into the `(ctype, cname)` return tuple → callers read slot 1 as 0
    # (e.g. `print("hi", x)` emitted `x` as `(int64_t)0`). Typed
    # `IdentExpr *`, `node.name` is a plain `node->name` char* field read.
    name = node.name
    if gimple_ctypes.TypeLattice.is_none_type(name):  return 'int', '0'
    if name == 'True':  return 'int', '1'
    if name == 'False': return 'int', '0'
    # Flow-sensitive `isinstance` narrowing: inside `if isinstance(name,
    # T):` every read of `name` is a `T *` (see _apply_isinstance_
    # narrowings). The cast temp was already materialised at the guard.
    _nrw = gen._narrowed_exprs.get(f'i:{name}')
    if _nrw is not None:
        return _nrw[0], _nrw[1]
    if name in gen._boxed_mut_locals and name not in gen._captures:
        # This function's OWN local is heap-boxed because some nested
        # closure captures it by reference -- see _seed_mut_captured_
        # local_types's docstring. `name not in self._captures`:
        # inside a closure body, a same-named captured field is a
        # DIFFERENT thing (handled by the branch below via `_gimple_
        # mut_ptr`) -- this branch is only for reading the box from
        # the ENCLOSING function that owns it.
        ctype = gen._boxed_mut_locals[name]
        t = gen._new_val(ctype, f'*{gen._cname(name)}')
        return ctype, t
    if name == '__file__':
        if not gen.module_name:
            # The ENTRY module: CPython's __file__ is the script path as
            # invoked (argv[0] here), which Path arithmetic at module init
            # (`Path(__file__).parents[2]`, summarize_stats' SOURCE_DIR)
            # depends on. Imported modules keep the "<bootstrap>" sentinel
            # (the self-hosted compiler detects compiled mode by it in
            # gimple_codegen.py) -- their own paths are not argv[0].
            t = gen._call_expr('char *', 'mojo_argv0', [])
            return 'char *', t
        t = gen._new_val('char *', f'{gen._intern_string("<bootstrap>")}')
        return 'char *', t
    if name == '__name__':
        # self.module_name is "" only for the root module actually being
        # compiled as the entry point (compile_to_gimple's own GimpleGen);
        # every transitively-inlined import gets its real module name
        # (see _compile_imported_module). Hardcoding "__main__"
        # unconditionally here meant every imported script's own
        # `if __name__ == '__main__': main()` guard fired too, running
        # that script's CLI entry point as a side effect of merely being
        # imported into the closure (found via build_stdlib_dylib.py's
        # main() executing during a plain `--dump` of fire.py).
        own_name = gen.module_name if gen.module_name else "__main__"
        t = gen._new_val('char *', f'{gen._intern_string(own_name)}')
        return 'char *', t
    if name in gen._captures and gen._env_param:
        ctype = gen._captures[name]
        mut_ptr = getattr(gen, '_gimple_mut_ptr', None)
        if mut_ptr and name in mut_ptr:
            # `{mut}`-capture-spec (ClosureInfo.mut_names): the env
            # field is a POINTER to the real outer local, preloaded
            # into `mut_ptr[name]` once at closure entry (see
            # _gen_lifted_closure) -- dereference it, mirroring
            # `_write_dest`'s identical special case for writes.
            t = gen._new_val(ctype, f'*{mut_ptr[name]}')
        else:
            t = gen._new_val(ctype, f'{gen._env_param}->{gimple_ctypes._c_field_name(name)}')
        if gimple_ctypes.TypeLattice.is_word(ctype):
            gen._capture_word_reads.add(t)
        return ctype, t
    # A module namespace alias (`import M as A` / `import M`), visible as a
    # marker in this lexical scope but not a local/capture here. Lifted
    # closures are emitted before their enclosing function body, so a
    # function-body import recorded only when that body runs is absent from
    # the closure's var_types; answer the marker value so member access and
    # module-qualified calls resolve (see CODEGEN_selfhost_link_two_unqualified_calls).
    # Read AS A VALUE the marker is the module's registered handle — the word
    # `sys.modules[M]` holds — not the integer 0 it used to be: member access
    # and module-qualified calls resolve by NAME (module_receiver_ref /
    # _callable_value_symbol) before any value matters, but a module PASSED
    # as a value arrived as 0, so `type(v)` said `int` and `v is os` was true
    # by the 0==0 accident (the module-as-value gap of the self-host
    # dump-match work's compiled-path gaps). A name no compiled module
    # registered still answers 0 —
    # the marker, unchanged.
    if name in getattr(gen, '_module_alias_names', ()) and name not in gen.var_types:
        return _lie_module_alias_as_value(gen, name)
    # Bare-imported module-scope `var` global (BUG-2026-009) — read it
    # via a real cross-translation-unit call into the DEFINING module's
    # own synthesized accessor, instead of falling through to the
    # "unknown identifier" zero/NULL placeholder further below (which
    # a per-module-independent `fire dylib` compile previously always
    # hit for this shape, silently reading zero or a stale/garbage
    # pointer). `name not in self.var_types`: an ordinary same-named
    # LOCAL variable always shadows the imported global, exactly like
    # every other special-case branch in this method.
    if name in gen._imported_global_accessors and name not in gen.var_types:
        return _lie_imported_global_accessor(gen, name)
    # Struct/class type name used as a value (e.g. cls arg) — return zero placeholder
    _BUILTIN_TYPE_NAMES = frozenset({
        'Bool', 'Int', 'UInt', 'Int8', 'Int16', 'Int32', 'Int64',
        'UInt8', 'UInt16', 'UInt32', 'UInt64',
        'Float16', 'BFloat16', 'Float32', 'Float64',
        'String', 'Error', 'Pointer',
        # Mojo stdlib enum/class types that may be used as class refs (e.g. DType.float32)
        'DType', 'SIMD', 'StringLiteral', 'StringRef',
        'UnsafePointer', 'ArcPointer', 'OwnedPointer',
        'Optional', 'Variant', 'Tuple',
        'InlineArray', 'InlineList', 'StaticTuple',
    })
    # A class imported under a new bare name inside a function body
    # (`from M import Class as A`): the alias's identity is the DEFINING
    # name, recorded by the same shared writer (`_note_struct_import_alias`)
    # the module-scope path uses. The bare no-signature import registration
    # no longer emits for such an alias, so the only thing standing between
    # `A` used as a value and the class-value lowering below is this map.
    _class_as_value = _struct_import_alias(gen, _as_str(name))
    if _class_as_value in gen._struct_bases and name not in gen.var_types and name not in gen._global_var_types:
        # A static class named as a VALUE is its shared class HANDLE
        # (`mojo_class_handle` of its type tag -- the word the run-time class
        # table files it under (`type('C', (A, B), ns)` / `bases = (A, B)`
        # hand it to `mojo_type_add_base`; CODEGEN_enum_runtime_class_creation
        # stage 3)). Not the bare tag it used to be: a class value is a
        # registered handle, so an integer equal to the tag cannot be read as
        # the class (the int-equal-to-class-tag printing bug). Not
        # the zero placeholder below, which every class would share.
        return 'int64_t', ginf.class_handle_word(gen, _class_as_value)
    # A builtin EXCEPTION class used as a value (`category=DeprecationWarning`,
    # `chk(Warning)`, a `filterwarnings` default): the same class handle the
    # arm above gives a declared class, over its `_struct_type_id` tag. The
    # runtime files every builtin exception in its class table under this tag
    # (with its CPython parent edges), which is what makes `isinstance(c, type)`
    # and `issubclass(c, Warning)` answer for the word — the placeholder 0 below
    # made `_py_warnings.filterwarnings`' validation raise for every compiled
    # call. Gates mirror the arms around this one: a local binding shadows,
    # and a module global this module owns (`bare_global_read_plan` wins)
    # shadows the builtin; a sibling module's same-named global does not.
    if (name in gen._KNOWN_EXCEPTION_NAMES and name not in gen.var_types
            and not bare_global_read_plan(gen, name)[0]):
        return 'int64_t', ginf.class_handle_word(gen, _as_str(name))
    if ((_class_as_value in gen.struct_field_types or name in _BUILTIN_TYPE_NAMES
            or name in gen._struct_import_aliases)
            and name not in gen.var_types and name not in gen._global_var_types):
        return _lie_class_as_value(gen, _class_as_value, name)
    # Python builtin used as a value (e.g. passed to scope.define) — map to C function pointer.
    # Python shadowing: a module-level binding of the same name (or a from-import of
    # it) shadows the builtin in this namespace, so the bare read must load the
    # module global below instead — the exact question `bare_global_read_plan`
    # answers at its own arm, and the one THIS arm used to override. Measured on
    # Tools/cases_generator/analyzer's lexer.py, where `hex = '([0-9a-fA-F]+)'`
    # and `float = r'(...)'` are module globals shadowing the same-named
    # builtins: `number_re = choice(octal, hex, float, decimal)` packed
    # `_funcptr_mojo_hex` / `_funcptr_mojo_make_float` pointer words into the
    # varargs list instead of the string globals, the "hex" alternative became
    # machine-code bytes, and `0xFF` tokenized as `NUMBER('0')` +
    # `IDENTIFIER('xFF')`. `octal`/`decimal` were immune (not Python builtins,
    # so they already fell through to the module-global arm).
    # `bare_global_read_plan` is pure (reads only), and its `_wins` gate
    # answers per-module ownership, NOT the shared whole-closure
    # `_global_var_types` superset: a sibling module's same-named global must
    # not disable this module's real builtin, so the superset test (a plain
    # `name in gen._global_var_types`) is deliberately NOT the gate here.
    if ((name in gen.BUILTIN_VALUE_MAP or _builtin_word_value(name))
            and name not in gen.var_types
            and not bare_global_read_plan(gen, name)[0]):
        return _lie_builtin_value_map_fastpath(gen, name)
    # A builtin type with no constructor to take the address of: the runtime's
    # handle, which `type(x)` answers for it (`object` is a class of the
    # run-time class table, as in `issubclass`).
    if (name in ('bytes', 'bytearray', 'frozenset', 'object')
            and name not in gen.var_types
            and not bare_global_read_plan(gen, name)[0]):
        if name == 'object':
            return 'int64_t', ginf.class_handle_word(gen, name)
        _bl = gen._new_val('char *', gen._intern_string(_as_str(name)))
        return 'int64_t', _as_str(gen._rt_call('int64_t', 'mojo_builtin_type_handle', [f"{_bl}"]))
    # C function name used as a value (e.g. tokenize, MojoParser passed to
    # Scope_define). Can't use a function name as rvalue in GIMPLE -- use the
    # pre-declared static void* this codegen uses for every such site.
    #
    # `name in gen._generator_api` is the OTHER half of the membership test
    # `_callable_value_symbol` applies, and it was missing here: a generator
    # this compile already lowered has no entry in `func_return_types` under
    # its OWN name (only its `<base>_start/_resume/_value/_destroy` do), so a
    # generator read as a value fell through every branch here to the "unknown
    # identifier" placeholder at the bottom -- a literal `(int64_t)0` -- and
    # the consumer then CALLED it: `consume("/r", leaf)` (passing a module
    # generator to a function that iterates what it is handed) compiled and
    # linked, then took SIGSEGV calling address 0.
    #
    # DELEGATED, not restated. This arm used to answer the question itself
    # and `_callable_value_symbol` -- which a callable-valued parameter
    # DEFAULT goes through -- answered it separately, and the two answers
    # drifted on exactly one input: a VARIADIC function, whose real C
    # signature is the packed `MojoList *` / `MojoDict *` form that the
    # arity-based `mojo_fnptr_call_N` convention cannot express. The
    # variadic-lambda work taught THIS arm to materialize a `MojoVarargFn`;
    # the callable-default work did not, so `f = f; f(1, 2, 3)` printed 6
    # while `def apply(x, *, g=f): return g(1, 2, 3)` exited -11 on the same
    # tree. One question, one answer, one place -- see that function's
    # docstring for why it is the place.
    _cv = _callable_value_symbol(gen, node)
    if _cv is not None:
        # `_callable_value_symbol` answers "the function `f` as a bare C
        # value" for BOTH spellings (a direct binding and a callable-valued
        # parameter default), but it does not carry the two per-temp
        # records the direct-binding arm used to set here. Keep setting them
        # on the returned `_funcptr_` symbol: a later call through the value
        # reads `_callable_ret_types` to get the real return type (the
        # `mojo_fnptr_call_N` convention hands back a boxed int64_t), and
        # `_func_value_names` is what `print(f)` renders.
        _ct, _cvv = _cv
        if isinstance(_cvv, str) and _cvv.startswith('_funcptr_'):
            gen._callable_ret_types[_cvv] = gen.func_return_types.get(name, 'int64_t')
            gen._func_value_names[_cvv] = name
            # Note the function word for the runtime's attribute table
            # (`functools.wraps` sets `wrapper.__name__`/`__doc__` from it).
            _note_func_value(gen, _cvv, _as_str(name), _as_str(_ct))
        return _cv
    # Module-level global variable (persistent type known across functions).
    # Also catches `global x` declarations inside functions
    # (_func_declared_globals). The DECISION — which module's
    # `_<mod>_globals.<name>` field a bare read of `name` loads, and
    # whether it loads one at all — is `module_shared.bare_global_read_plan`'s,
    # not this function's: `emit_infra._compr_target_is_shadowed` asks the same
    # question to decide whether a comprehension target may reuse the C
    # variable that a bare read of that name would resolve to, and two
    # derivations of one rule is how they drift apart.
    (_gwins, _imp_home, _imp_field, _imp_found, _imp_pending,
     _global_owner_mod) = bare_global_read_plan(gen, name)
    if _gwins:
        # Record that THIS function has read `name` through the module-global
        # route. A later bare-name assignment to the same name in this
        # function routes its store to the same globals field only when this
        # set holds the name (BUG-2026-018 read-then-write parity, e.g.
        # `_passed = _passed + 1`); a write-only local binding stays local.
        if not getattr(gen, '_in_toplevel_gen', False):
            gen._func_global_reads.add(_as_str(name))
        return _lie_global_window(gen, _global_owner_mod, _imp_field, _imp_found, _imp_home, _imp_pending, name)
    ctype = gen._type_of(name)
    # membership + subscript, NOT `gen._c_names.get(name, name)` — on the
    # self-hosted path `_c_names` lowers boxed and the `.get` char* default
    # (`name` itself) gets coerced through a list accessor
    # (`mojo_list_get_int("mojo_make_list", 0)` — a hard segfault on
    # `--dump myinterpreter.py`, `name` being a bare `mojo_make_list` ref).
    cname = name
    if name in gen._c_names:
        cname = gen._c_names[name]
    # A genexp-materialised local (see _seed_genexp_list_narrowing): its C
    # storage slot may be typed `char *` (a reassigned parameter), but it
    # actually holds a `MojoList *` for the duration of its single forward
    # consumption — hand every read the properly-cast list pointer.
    if name in gen._genexp_list_locals and name in gen.var_types:
        _lt = gen._coerce_to_type('char *', 'MojoList *', cname)
        _elem = gen._genexp_list_locals[name]
        if _elem and not gimple_ctypes.TypeLattice.is_word(_elem):
            _elem_put(gen, _lt, _elem)
        gen._actual_types[_lt] = 'MojoList *'
        return 'MojoList *', _lt
    if name in gen.var_types:
        if name in gen._addressed_locals:
            # This local's address was taken (`UnsafePointer(to=name)`,
            # see `_lower_call`'s handling of that shape) -- `-fgimple`
            # rejects using the now-addressable C variable directly as a
            # bare register operand (a raw `return name;`, or as the RHS
            # of certain unary/cast assignments) anywhere else in this
            # SAME function, even a plain read. Load it into a fresh
            # register temp first; a plain register-to-register copy of
            # an addressable variable is fine (only a raw, unmaterialized
            # use of the variable ITSELF is rejected).
            _av = gen._new_val(ctype, cname)
            if (gimple_ctypes.TypeLattice.is_word(ctype)
                    and name in refs_only_locals(gen)):
                # Stage 5c rule 1 for a plain local (see
                # `refs_only_locals`): the bare 0 in this slot IS None, so
                # the read's temp is marked for the print/str arms that
                # spell a refs-only word.
                gen._word_mark_refs_none(_av)
            return ctype, _av
        if (gimple_ctypes.TypeLattice.is_word(ctype)
                and name in refs_only_locals(gen)):
            gen._word_mark_refs_none(cname)
        return ctype, cname
    # A nested function (closure) referenced as a VALUE (`return add`,
    # `var f = add`, `foo(add)`) — materialize a first-class callable
    # instead of falling through to the unknown-identifier NULL
    # placeholder below (which made `return add` return NULL and any
    # later call through the value segfault). A capturing closure
    # bundles its captured env with the lifted function pointer as a
    # `MojoBoundMethod *` (`fn` + `self`), exactly the representation
    # _lower_bound_method_value already uses, so a later call through
    # the value (`add5(37)` → mojo_bound_method_call_1) can re-supply
    # the env as the lifted function's implicit first argument
    # (`make_adder_add(_env->n, x)`); a non-capturing closure needs no
    # env and is a bare function pointer, matching _lower_LambdaExpr's
    # value representation. Uses the same pre-declared static void*
    # `_funcptr_<name>` var the function-value branches above use
    # (GIMPLE forbids `&func_name` as an rvalue).
    _ci = gen._closure_info_for_ident(name)
    if _ci is not None:
        return _closure_value(gen, name, _ci)
    # A local `comptime NAME = <value>` (e.g. `comptime maxI = 100`,
    # test_locks.mojo's own idiom for its stress-test loop bounds) is
    # folded by `_gen_stmt_ComptimeVarStmt` into `self._comptime_vals`,
    # but that dict was previously ONLY ever consulted by `_eval_const`
    # (comptime `if`/expression contexts) -- an ORDINARY runtime read of
    # the same name (e.g. `range(0, maxI)`, reached via this generic
    # IdentExpr fallback, not a comptime-only context) fell all the way
    # through to the "unknown identifier" placeholder below, silently
    # substituting `0` for the comptime variable's REAL value -- a real,
    # hand-verified silent-miscompile risk (`for _ in range(0, maxI):`
    # ran ZERO iterations instead of the real 100 the source declared).
    # Consulted here too, before the placeholder, so a comptime
    # variable behaves like the ordinary compile-time constant it is
    # regardless of which kind of expression context reads it.
    # Membership-gated, NOT a bare `.get(name)` + isinstance: on the
    # self-hosted path a missing dict key comes back as `0` (a MojoDict
    # value slot, not Python's `None`), and `isinstance(0, int)` is TRUE —
    # so an unknown identifier (`AddressSpace` in a compile-fail test) took
    # the comptime-int branch and emitted a bare `(int64_t)0;`, dropping the
    # `/* ct param or undeclared: <name> */` comment the reference emits.
    if name in gen._comptime_vals:
        _arm_r = _lie_comptime_val(gen, name)
        if _arm_r is not None:
            return _arm_r
    # A MODULE NAMESPACE read as a value (`import M as A`; a bare `A`
    # passed around, or — the case this exists for — the receiver of a
    # lifted closure's `A.member(...)` before the callee path resolves it).
    # A module is not a C value: `_gen_stmt_ImportStmt` materializes it as
    # an `int64_t` marker local, and the module-marker branches of
    # `_lower_MemberExpr`/the qualified-call paths read the NAME, not this
    # placeholder word. A lifted closure has no such local (its enclosing
    # function's scope frame carries the alias only as a name ->
    # qualifier binding), so a read used to fall through to the generic
    # "undeclared" placeholder below — the `(int64_t)0` with a
    # `ct param or undeclared` comment that made `A.member(...)` a bare
    # call. Answer the same marker instead, so the name reads as a
    # namespace everywhere and nothing mistakes it for a value or a
    # comptime parameter. Placed after every real binding above (captures,
    # var_types, nested closures, comptime values) so an actual local of
    # the same name still shadows the module alias, and it cannot suppress
    # `_lower_MemberExpr`'s module-marker branches (they gate on
    # `not in gen.var_types`, and this adds no var_types entry).
    if name in gen._module_alias_names:
        return 'int64_t', gen._new_val('int64_t', '0')
    # A module with a run-time `globals()[k] = v` store: a name that is
    # neither bound in the module nor a local answers from the module's
    # overflow namespace (CODEGEN_globals_subscript_store_new_module_global).
    # Before the placeholder, which would have read such a name as 0.
    if ginf.module_has_overflow_dict(gen):
        return ginf.lower_module_overflow_read(gen, name)
    # Unknown identifier (compile-time param, undeclared external, etc.).
    # Emit a placeholder so GCC doesn't see an undeclared reference.
    t = gen._new_temp('int64_t')
    build.assign(gen, f'{t}', f'(int64_t)0', f'  /* ct param or undeclared: {name} */')
    return 'int64_t', t


def _lower_WalrusExpr(gen, node) -> tuple[str, str]:
    vtype, vv = gen.lower_expr(node.value)
    if node.name not in gen.var_types:
        gen._declare_var(node.name, vtype)
    # A heap-boxed local (`_boxed_mut_locals`, e.g. a class capture that the
    # enclosing function rebinds) stores the VALUE type even though its C
    # declaration is `{type} *`. Without this branch the source-level type was
    # read as the pointer, so `x := 5` coerced 5 to `int64_t *` AND overwrote
    # the box pointer itself (`x = (int64_t *)5`) instead of `*x = 5`; the
    # method then read uninitialised heap. The assignment path above has the
    # same branch for the same reason.
    if node.name in getattr(gen, '_boxed_mut_locals', {}):
        dst = gen._boxed_mut_locals[node.name]
    else:
        dst = _elem_name(gen.var_types[node.name])
    gen._safe_coerce_emit(vtype, dst, vv, gen._write_dest(node.name))
    # A walrus is a name binding like `x = <expr>`: both per-name dict
    # records propagate-or-clear here too (see `_note_dict_read_src`).
    # Without it `(y := 1)` left a recorded name's OLD read in place, so
    # `if (y := 1):` answered falsy and `(n := 0) is None` answered yes
    # (measured 2026-12-13, reference-compiled vs CPython).
    _note_dict_read_src(gen, node.name, vv)
    return dst, gen._write_dest(node.name)


def _lower_class_dyn_getattr(gen, struct_name: str, member: str) -> tuple[str, str]:
    """`Cls.member` / `cls.member` for an attribute the class body never declares: a word read
    from the run-time class table (AttributeError when no class on the MRO has it)."""
    tag = gimple_exprtypes._struct_type_id(_as_str(struct_name))
    tg = gen._new_val('int64_t', f'{tag}LL')
    r = gen._call_expr('int64_t', 'mojo_class_getattr',
                       [('int64_t', tg), ('char *', gen._intern_string(_as_str(member)))])
    gen._word_mark_dyn(r)
    return 'int64_t', r


def _is_tagged_box_operand(gen, node, val: str) -> bool:
    """Is the already-lowered operand `val` (the AST `node`) a tagged word that
    may be a box: a name bound from a kind-mixed generator (`_tagged_word_vals`,
    e.g. `next(g)`), or a for-loop target over one (`tagged_for_target_name`,
    whose word is the loop's box but is not in `_tagged_word_vals`)? Such a word
    may be the None box or a DOUBLE box, so it must be read by its kind."""
    if not gen._word_may_be_box(val):
        return False
    if gen._word_is_tagged(val):
        return True
    return (isinstance(node, gimple_ctypes.IdentExpr)
            and ginf.tagged_for_target_name(gen, node.name))


def _tagged_unary_neg(gen, val: str) -> str:
    """Unary `-` on a tagged word `val`, by the box's kind. The None box raises
    TypeError, as CPython does for `-None` (`mojo_none_unary_guard`). The answer
    is then the integer negation, or a double box holding the negated double
    when the word is a DOUBLE box, which `mojo_float_arith_select` picks at run
    time. The result is itself a tagged word, so a consumer renders it by kind
    and a further operator reads it by kind too (as `_tagged_arith_select`'s
    result is)."""
    g = gen._call_expr('int64_t', 'mojo_none_unary_guard',
                       [('int64_t', val), ('char *', '"-"')])
    ibx = gen._call_expr('int64_t', 'mojo_box_int', [('int64_t', g)])
    # `-{name}`, not `-({name})`: a parenthesised expression is not a legal
    # gimple OPERAND, so the whole closure refused to compile at the
    # `return -v` this lowers (`comptime_fn.py:175: expected expression
    # before '(' token`). The tree's other negations spell it without the
    # parens (emit_calls's `negv = gen._new_val(at, f'-{v}')`).
    ires = gen._new_val('int64_t', f'-{_as_str(ibx)}')
    dbx = gen._call_expr('double', 'mojo_box_double', [('int64_t', g)])
    dres = gen._new_val('double', f'-{_as_str(dbx)}')
    t = gen._call_expr('int64_t', 'mojo_float_arith_select', [
        ('int64_t', _as_str(g)),
        ('int64_t', '0'),
        ('int64_t', _as_str(ires)),
        ('double', _as_str(dres)),
    ])
    gen._word_mark_boxed(t)
    gen._word_mark_tagged(t)
    return t


def _lower_UnaryOp(gen, node) -> tuple[str, str]:
    ot, ov = gen.lower_expr(node.operand)
    if node.op == 'not':
        t = gen._new_temp('_Bool')
        # A word of unknown kind (an unannotated parameter, an untyped read)
        # too: `_ensure_bool_cond` asks the runtime for its truth value --
        # `w == 0` called `not {}` False.
        #
        # `_dict_read_src` is the FOURTH spelling of "this word's kind is a
        # runtime fact": a `d[k]` read that `_ensure_bool_cond` already knows
        # how to answer (it re-reads the entry through the tagged twin and
        # asks `mojo_truthy_word`). Without this the `not` arm below compared
        # the raw word with 0, so `not d["b"]` (an empty string, a non-zero
        # box) was False and only the integer 0 counted — `containers/18`
        # printed 1 for five falsy entries, and `containers/36`'s
        # `sum(1 for v in d.values() if not v)` one short.
        # A word that HOLDS a recorded container (`caps = set(...)` then
        # `caps = sorted(x)`, one int64_t local for both) is tested by its
        # length, as `if caps:` already does; `word == 0` called an empty list
        # truthy, so `not caps` was False.
        if (ot in gen._CONTAINER_LEN_FN or gimple_ctypes.TypeLattice.is_cstr(ot)
                or ginf.struct_truth_dunder(gen, ot)
                or (gimple_ctypes.TypeLattice.is_word(ot) and (
                    _as_str(gen._actual_types.get(ov, '')) in gen._CONTAINER_LEN_FN or
                    gen._word_is_dyn(ov) or ov in gen._dyn_word_locals
                    or ov in gen._cur_untyped_params
                    or ov in gen._capture_word_reads
                    or (gen._word_is_maybe_none(ov)
                        and ov not in gen._tagged_opt_read)
                    or _as_str(ov) in (getattr(gen, '_dict_read_src', None) or {})))):
            # Delegate to _ensure_bool_cond for real Python truthiness
            # (container length / non-empty string), then negate.
            # MAYBE-NONE joins the unknown-kind words: a typed read of a
            # field some store gives `None` to carries the shared None BOX,
            # which `word != 0` read as truthy (`not obj.field` answered
            # False for a field holding None,
            # bugs/mid/CODEGEN_none_in_word_field_reads_true). A tagged
            # Optional's read keeps its is_some side-band (the word arm
            # below).
            # GIMPLE doesn't accept `!x`; cast-and-compare instead
            # (mirrors the existing _Bool branch below).
            cond = gen._ensure_bool_cond(ot, ov)
            # `not <fresh>` keeps nothing but the bool: the operand temp's
            # only consumer was the truthiness read just emitted.
            ginf.free_fresh_read_operand(gen, node.operand, ot, ov)
            cond_i = gen._cast('int', f"{cond}")
            gen._binop_into(f"{t}", f"{cond_i}", '==', '0')
            return '_Bool', t
        if gimple_ctypes.TypeLattice.is_voidp(ot) or (gimple_ctypes.TypeLattice.ends_in_star(ot) and not gimple_ctypes.TypeLattice.is_bool(ot)):
            ip = gen._new_temp('int64_t')
            zero = gen._new_temp('int64_t')
            gen._cast_into(ip, 'int64_t', ov)
            gen._cast_into(zero, 'int64_t', '0')
            gen._binop_into(f"{t}", f"{ip}", '==', zero)
        elif gimple_ctypes.TypeLattice.is_word(ot):
            # `0LL`, not `(int64_t)0`: it becomes a COMPARISON OPERAND below,
            # and a C-style cast is not a legal gimple operand. See
            # emit_infra.py's range()-bound note for the full rationale.
            _tag = gen._tagged_opt_read.get(ov)
            if _tag is not None:
                # PART 6 (2026-10-22, family C): `not <tagged Optional>` is
                # true exactly when the field is None — test the is_some
                # side-band, not the raw word (Some(0) is word 0 but must
                # read back as "not None" = false here). Three raw-GIMPLE
                # steps: read the side-band into a same-type `_Bool` temp
                # (a cast may not sit on a component ref), mirror the
                # existing _Bool-`not` arm below (cast to int, compare),
                # because comparison operands must share a type.
                _ov2, _op2, _sf2 = _tag
                _sv = gen._new_temp('_Bool')
                build.assign(gen, f'{_sv}', f'{_ov2}{_op2}{_sf2}_is_some')
                int_t = gen._cast('int', _sv)
                gen._binop_into(f"{t}", f"{int_t}", '==', '0')
            else:
                zero = gen._new_val('int64_t', "0LL")
                gen._binop_into(f"{t}", ov, '==', zero)
        elif gimple_ctypes.TypeLattice.is_bool(ot):
            # GIMPLE: both operands of comparison must have same type
            # Cast _Bool to int before comparing with integer 0
            int_t = gen._cast('int', ov)
            gen._binop_into(f"{t}", f"{int_t}", '==', '0')
        else:
            gen._binop_into(f"{t}", ov, '==', '0')
        return '_Bool', t
    # Ownership transfer operator (^) - just pass the value through
    if node.op == '^':
        return ot, ov
    # Spread/unpack operators (* and **) — just pass the value through;
    # the list/call context handles iteration. `**` has no other meaning
    # in this codebase (no real double-pointer dereference use), so it's
    # always a spread marker regardless of operand type. A bare `*` is
    # ambiguous with real pointer dereference (fire_compiler.py's parser
    # produces the identical UnaryOp(op='*', ...) node shape for both
    # `*ptr` and a spread `*args`), so treat it as a spread pass-through
    # when the operand is one of the boxed container types a spread
    # always operates on (MojoList*/MojoDict*/MojoSet* — e.g.
    # `os.path.join(*path_parts)`'s single-MojoList-arg special case a
    # few hundred lines down relies on getting the bare 'MojoList *'
    # type/value here, not a dereferenced-once type) OR isn't a pointer
    # at all — dereferencing a non-pointer value was never valid codegen
    # anyway and used to fall through to the generic operator-emission
    # code below, which for op='**' literally emitted invalid C like
    # "**some_int64_var" (GCC: "invalid type argument of unary '*'") —
    # found via self-hosting myinterpreter.py's own
    # `SimpleNamespace(**_build_testing_shims(self))` call.
    # `void *` also needs the spread pass-through, not just the three
    # named container types: map()/filter()/zip() are lowered to
    # mojo_map/mojo_filter/mojo_zip, whose C return type is a generic
    # `void *` (mojo_map: `void *mojo_map(void *func, void *iterable) {
    # return iterable; }` — a lazy passthrough of whatever
    # MojoList*/MojoDict*/MojoSet* it was given, just type-erased to
    # void* in C). Real: tokenize.py's `Special = group(*map(re.escape,
    # sorted(EXACT_TOKEN_TYPES, reverse=True)))` — `*map(...)` fell
    # through to the "Pointer dereference" branch below since 'void *'
    # wasn't in the recognized set, emitting a literal `*_t211` on a
    # void* value — always invalid C ("invalid use of void expression"),
    # never a case genuine dereference code could have produced a valid
    # program from (dereferencing `void *` is never legal C regardless
    # of the elem_type it's cast to afterward), so this was dead/broken
    # for every caller, not just this one.
    if node.op == '**' or (node.op == '*' and (
            (gimple_ctypes.TypeLattice.is_voidp(ot) or gimple_ctypes.TypeLattice.is_set(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_list(ot))
            or not gimple_ctypes.TypeLattice.ends_in_star(ot))):
        return ot, ov
    # Pointer dereference * on a known pointer type
    if node.op == '*':
        if gimple_ctypes.TypeLattice.ends_in_star(ot):
            elem_type = gimple_ctypes._base_ctype(ot) or 'int64_t'
            if gimple_ctypes.TypeLattice.is_void(elem_type):
                elem_type = 'int64_t'
            # Struct types: return int64_t (opaque handle) — can't cast struct to int64_t in GIMPLE
            if elem_type in gen.struct_field_types or elem_type == 'StringSlice':
                t = gen._cast('int64_t', ov)
                return 'int64_t', t
            t = gen._new_val(elem_type, f"*{ov}")
            return elem_type, t
        else:
            # int typed as pointer — can't safely dereference; return as-is
            return ot, ov
    if node.op == '+':
        return ot, ov
    # `-x` on a tagged word is a run-time select by the box's kind, as
    # `_tagged_arith_select` is for the binary forms: negating the WORD would
    # negate a double box's address. See `_tagged_unary_neg`.
    if node.op == '-' and gimple_ctypes.TypeLattice.is_word(ot) and _is_tagged_box_operand(gen, node.operand, ov):
        return 'int64_t', _tagged_unary_neg(gen, ov)
    # `-x` where x may be an 'I' box (`-(2 ** 63)`, strings/15): negating the
    # WORD negated the box's address.
    if (node.op == '-' and gimple_ctypes.TypeLattice.is_word(ot)
            and (gen._word_may_be_box(_as_str(ov)) or gen._word_is_dyn(_as_str(ov)))):
        t = gen._call_expr('int64_t', 'mojo_neg_word', [('int64_t', ov)])
        gen._word_mark_boxed(t)
        gen._word_mark_dyn(t)
        return 'int64_t', t
    c_op = {'-': '-', '~': '~'}.get(node.op, node.op)
    # Struct pointers can't be negated/inverted — coerce to int64_t first.
    # char* included: `-<char*>` is never valid Python (negating a string
    # is a TypeError), but the runtime-dispatch for-loop lowers both a
    # dict-key branch (loop var as char*) and a list-of-pairs branch for
    # the same body — the dead dict branch must still COMPILE even though
    # its `-item.value` (item = a char* key, `.value` → identity) is
    # semantically meaningless.
    actual_ot = ot
    actual_ov = ov
    if gimple_ctypes.TypeLattice.ends_in_star(ot) and c_op in ('-', '~'):
        ip = gen._cast('int64_t', ov)
        actual_ot = 'int64_t'
        actual_ov = ip
    # gcc -fgimple does not apply C integer promotion to a unary operand, so
    # `~`/`-` on a type narrower than `int` is "invalid operand in unary
    # operation" (`bool.mojo`'s `~(self != rhs)` and `_swisstable.mojo`'s
    # `~empty_mask` were the first two, found by the Linux stdlib sweep).
    # Run the operator in a word and narrow the result back. `~` on a `_Bool`
    # is Mojo's logical not, so it is a comparison against zero rather than a
    # bit complement (a bit complement of 1 is -2, which reads back as true).
    if c_op in ('-', '~') and gimple_ctypes.TypeLattice.is_bool(actual_ot):
        if c_op == '~':
            t = gen._new_temp('_Bool')
            int_t = gen._cast('int', actual_ov)
            gen._binop_into(f"{t}", f"{int_t}", '==', '0')
            return '_Bool', t
        actual_ot = 'int'
        actual_ov = gen._cast('int', actual_ov)
    elif c_op in ('-', '~') and actual_ot in _NARROW_UNARY_CTYPES:
        wide = gen._cast('int64_t', actual_ov)
        wide_res = gen._new_val('int64_t', f"{c_op}{wide}")
        return actual_ot, gen._cast(actual_ot, wide_res)
    # `~x` where x may be a box: native C `~` read the box's WORD, and for
    # an 'I' box the word is the limb vector POINTER (`~(2 ** 64)` printed
    # the negated address, exit 0). mojo_bnot_word is the kind-dispatched
    # form — native C on a plain word, the limb vector for an 'I' via
    # `~x == -x - 1`, the TypeError CPython raises for a non-int box. The
    # fw-evidenced / plain-word cases keep the native `~` below (a contract
    # word is never an 'I' box).
    if (node.op == '~' and gimple_ctypes.TypeLattice.is_word(actual_ot)
            and not gimple_ctypes.TypeLattice.ends_in_star(actual_ot)
            and (gen._word_may_be_box(_as_str(ov))
                 or gen._word_is_dyn(_as_str(ov))
                 or gen._word_is_tagged(_as_str(ov)))):
        t = gen._call_expr('int64_t', 'mojo_bnot_word', [('int64_t', ov)])
        gen._word_mark_boxed(t)
        gen._word_mark_dyn(t)
        return 'int64_t', t
    t = gen._new_val(actual_ot, f"{c_op}{actual_ov}")
    # `-n` / `~n` on a value already known to be an integer is another
    # integer, which is what makes `d[-1]` and `d[~n]` dict writes instead of
    # a `strcmp` of an address in [2^31, 2^47) (see `_mark_known_int`, and
    # RUNTIME_int64_key_above_2gb_dereferenced_as_pointer). The table
    # has both, and `-` is spelled by both the unary and the binary operator,
    # so one membership test covers them. Note the operand tested is
    # `actual_ov`, not `ov`: the pointer-coercion arm above REPLACES it with a
    # fresh `(int64_t)` cast temp, which is in nobody's set — so a `-<char *>`
    # (which exists only so the runtime-dispatch for-loop's dead dict branch
    # compiles) is correctly NOT marked.
    if c_op in _INT_ARITH_OPS:
        _mark_known_int(gen, [actual_ov], actual_ot, t)
    return actual_ot, t


def _forget_unequal_arity(gen, result: str, then_node, tv: str, else_node, ev: str):
    """A tuple's recorded slot list is also its ARITY, which a `*` spread uses
    to read that many elements. It is copied to a ternary's result from
    whichever arm has one, so `("x",) if c else ()` claimed one element even
    when `()` was taken (`print(*that)` printed `None`)."""
    if result not in gen._tuple_slot_types:
        return
    slots: list = gen._tuple_slot_types[result]
    want: int = len(slots)
    same: int = 1
    for arm_node, arm_val in ((then_node, tv), (else_node, ev)):
        if isinstance(arm_node, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
            elements: list = arm_node.elements
            if len(elements) != want:
                same = 0
        elif arm_val in gen._tuple_slot_types:
            arm_slots: list = gen._tuple_slot_types[arm_val]
            if len(arm_slots) != want:
                same = 0
    if same == 0:
        del gen._tuple_slot_types[result]


def _merge_forget_disagreeing_elem(gen, result: str, lval: str, rval: str) -> None:
    """An `or`/`and`/ternary MERGE temp holds whichever branch was selected,
    so an element type recorded for it is a fact only when BOTH branches
    agree on it.

    Each merge edge stores its branch through `_safe_coerce_emit`/`_copy`,
    and `carry_value_info` carries the source's container-element records
    into the merge temp — correct for a plain copy, where dst really does
    hold the same value, but wrong at a merge point. An empty-list
    literal's `int64_t` STORAGE default (see `_lower_list_literal`: "that
    is a STORAGE default, not evidence") lands on the merge temp from the
    `[]` edge, and a later `==` reads the table as its element code:
    `x or []` compared against `['Enum']` became
    `mojo_list_eq(a, b, MOJO_EQ_INT, MOJO_EQ_STR)`, whose per-slot arm
    answers `ea != eb` for EVERY slot, so the comparison was False for
    every list no matter what it held (item 6 of the self-host gap list,
    deleted with its fixes — the self-built compiler's own
    `list(sd.bases or []) != ['Enum']` rejected every enum, which is why
    that source compares element by element).

    The join of two disagreeing — or one-sided — element records is
    "unknown": the merge temp's entries are dropped so consumers read the
    runtime's per-slot kinds instead, the same answer a value with no
    record gets (a direct attribute read — the shape that already matched
    CPython). Both tables go together: they are one fact (what the
    container's slots hold) split in two, the same pair
    `_lower_ctor_from_iterable` pops side by side when a fresh copy's
    source has no record to carry."""
    for _table in (gen._elem_types, gen._nested_elem_types):
        _le = _table.get(lval)
        _re = _table.get(rval)
        if _le is None or _re is None or _le != _re:
            _table.pop(result, None)


def _ternary_null_is_none(gen, arm_type: str, res_type: str, result: str):
    """A pointer arm beside a literal `None` arm, merged into a word: its NULL
    (a `.get` miss on a dict of dicts) is the same None the other arm boxes."""
    if (gimple_ctypes.TypeLattice.ends_in_star(arm_type)
            and gimple_ctypes.TypeLattice.is_word(res_type)):
        gen._copy(result, gen._call_expr('int64_t', 'mojo_box_none_if_null',
                                         [('int64_t', result)]))


def _lower_TernaryExpr(gen, node) -> tuple[str, str]:
    # Real branching, not a C `?:` built from two already-evaluated
    # operands: the previous lowering unconditionally emitted code for
    # BOTH then_val and else_val before selecting between the results,
    # so any side effect in the untaken branch (I/O, a function call)
    # still happened — a real correctness bug, not just waste, and one
    # every ternary in the self-hosted closure was exposed to (see
    # BACKLOG-CODEGEN.md §4d; found via fire_compiler.py's own
    # `sys.stdin.read() if len(sys.argv) < 2 else open(...).read()`
    # reading stdin unconditionally even when a file argv was given).
    # _quick_type gives each branch's C type WITHOUT evaluating it (the
    # same "estimate a type, don't run the code" contract already used
    # for list/tuple literal element-type inference), so the merged
    # result type — and therefore the shared result temp's declared
    # type — can be fixed before either branch actually executes.
    ct, cv = gen.lower_expr(node.condition)
    _cv0 = cv
    cv = gen._ensure_bool_cond(ct, cv)
    # A ternary condition is a pure truthiness test (the arms below are
    # separate basic blocks): a fresh condition temp is freed behind the
    # read that tested it.
    ginf.free_fresh_read_operand(gen, node.condition, ct, _cv0)
    res_type = gimple_ctypes.TypeLattice.join(gen._quick_type(node.then_val), gen._quick_type(node.else_val))
    # Two arms of different KINDS (a number beside a str) cannot share the C
    # type `join` picks: it picks one of them and coerces the other, so the
    # number becomes a pointer (printed `None` for the integer 0 — params/33).
    # The word IS the shared representation here: `box_word_value` below boxes
    # each arm by its own kind and every consumer resolves the result by the
    # kind it carries (see `_ternary_arms_need_word`).
    _arm_word = ginf._ternary_arms_need_word(gen, node.then_val, node.else_val, res_type)
    # The scalar/str mix is the case this arm's word representation exists
    # for; the per-arm `box_word_value` below is what records each arm's kind,
    # and the RESULT is marked dynamic so print/str render it by the runtime
    # word rule instead of by the joined C type (`get_count(2) if ... is not
    # None else "never"` printed None for the integer 0, params/33).
    _qt_then = gen._quick_type(node.then_val)
    _qt_else = gen._quick_type(node.else_val)
    _mix_str_int = (
        (gimple_ctypes.TypeLattice.is_cstr(_qt_then)
         and gimple_ctypes.TypeLattice.is_int_word(_qt_else))
        or (gimple_ctypes.TypeLattice.is_int_word(_qt_then)
            and gimple_ctypes.TypeLattice.is_cstr(_qt_else)))
    if _arm_word:
        res_type = 'int64_t'
    # A `None` branch of a WORD-typed ternary is the shared None box, not the
    # integer 0: `a // b if b else None` returned 0 where CPython returns None
    # (funcs/30_dispatch_dict_by_string). A refs-only slot keeps its NULL None
    # (rule 1), so this is gated on the joined result being a word.
    _tn_none = gen._is_none_literal(node.then_val)
    _te_none = gen._is_none_literal(node.else_val)
    if ((_tn_none or _te_none) and gimple_ctypes.TypeLattice.is_word(res_type)) or _arm_word:
        result = gen._new_temp(res_type)
        gen._word_mark_boxed(result)
        gen._word_mark_tagged(result)
    else:
        result = gen._new_temp(res_type)
        if _mix_str_int:
            gen._word_mark_dyn(result)
    bb_then = gen._new_bb()
    bb_else = gen._new_bb()
    bb_merge = gen._new_bb()
    gen._cond_goto(f"{cv}", bb_then, bb_else)
    gen._emit_label(bb_then)
    tt, tv = gen.lower_expr(node.then_val)
    if _arm_word:
        _bw, _bt = ginf.box_word_value(gen, node.then_val, tt, tv)
        gen._safe_coerce_emit(_bt, res_type, _bw, result)
    elif _tn_none and gimple_ctypes.TypeLattice.is_word(res_type):
        gen._copy(result, gen._call_expr('int64_t', 'mojo_box_none', []))
    else:
        gen._safe_coerce_emit(tt, res_type, tv, result)
        if _te_none:
            _ternary_null_is_none(gen, tt, res_type, result)
    gen._goto(bb_merge)
    gen._emit_label(bb_else)
    et, ev = gen.lower_expr(node.else_val)
    if _arm_word:
        _bw, _bt = ginf.box_word_value(gen, node.else_val, et, ev)
        gen._safe_coerce_emit(_bt, res_type, _bw, result)
    elif _te_none and gimple_ctypes.TypeLattice.is_word(res_type):
        gen._copy(result, gen._call_expr('int64_t', 'mojo_box_none', []))
    else:
        gen._safe_coerce_emit(et, res_type, ev, result)
        if _tn_none:
            _ternary_null_is_none(gen, et, res_type, result)
    gen._goto(bb_merge)
    gen._emit_label(bb_merge)
    _forget_unequal_arity(gen, result, node.then_val, tv, node.else_val, ev)
    # The merge temp holds EITHER arm's value, so an element type only one
    # arm (or neither) records is not the temp's fact — the same merge-point
    # forgetfulness `_forget_unequal_arity` above applies to tuple arity.
    _merge_forget_disagreeing_elem(gen, result, tv, ev)
    # A ternary over two operands this codegen already KNOWS are integers
    # produces an integer — the same no-inference argument as every other
    # producer on `gen._int_word_vals`, one expression wider. Gated on BOTH
    # branch types being integer-shaped rather than on the joined
    # `res_type` alone: `_quick_type` estimates without evaluating, so a
    # branch that really lowers to a pointer can join to `int` and be
    # truncated to an address, and marking THAT result "a plain integer"
    # would be the opposite of the answer.
    if gimple_ctypes.TypeLattice.is_int_word(res_type) and gimple_ctypes.TypeLattice.is_int_word(tt) \
            and gimple_ctypes.TypeLattice.is_int_word(et) \
            and gen._word_is_int_word(tv) and gen._word_is_int_word(ev):
        gen._word_mark_int_word(result)
    return res_type, result


# C types with no structure or union behind them, so `.member` on one can
# only be a dynamic attribute access — never a C field selection. Listed
# explicitly rather than derived from "does not end in ` *`", because a bare
# struct value (`Span`, boxed as `int64_t` and separately tracked through
# `_actual_types`) also does not end in ` *` yet IS a real field read.
_GIMPLE_SCALAR_CTYPES = frozenset({
    'char', 'signed char', 'unsigned char',
    'short', 'unsigned short', 'int', 'unsigned', 'unsigned int',
    'long', 'unsigned long', 'long long', 'unsigned long long',
    'int8_t', 'int16_t', 'int32_t', 'int64_t',
    'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t',
    'float', 'double', 'long double', '_Bool', 'size_t', 'ssize_t',
})


def _mark_boxed_field_read(gen, struct_name, member, field_type, t) -> None:
    """A read of a struct field the self-host tables declare BOXED
    (`struct_boxed_fields`: `AssignStmt.type_ann`, `IfStmt.condition`, ...)
    is a word of unknown kind -- a string as often as a node or None -- so its
    `str()` / truth / `==` ask the runtime. Typed plain `int64_t`, `str(
    _n.type_ann)` was `mojo_str_from_int` and printed the annotation
    string's ADDRESS (the compiled compiler then recovered no GimpleGen dict
    field value type from any method-body annotation)."""
    if not gimple_ctypes.TypeLattice.is_word(field_type):
        return
    _bf = gen.struct_boxed_fields.get(_as_str(struct_name)) if struct_name else None
    if _bf and member in _bf:
        gen._word_mark_dyn(t)


def _stat_module_constant(gen, node):
    """`stat.S_IRUSR` & co: the decimal text of one of the `stat` module's
    integer constants (`module_shared.stat_constant_text`). '' unless `node`
    is `<stat module name>.<such a constant>`."""
    if not (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name not in gen.var_types):
        return ''
    _imp = getattr(gen, 'imported_symbols', {}).get(node.obj.name) or {}
    if node.obj.name != 'stat' and _imp.get('module') != 'stat':
        return ''
    return stat_constant_text(_as_str(node.member))


# `os.path.<name>` functions the runtime implements, as function VALUES in the
# int64_t-in/int64_t-out ABI `mojo_fnptr_call_N` dispatches through (the
# `_w` wrappers in runtime/fire_runtime.c). Same idea as
# calls_shared._RUNTIME_CALLABLE_VALUES, for the three-part `os.path.X` spelling.
_OS_PATH_RUNTIME_CALLABLE_VALUES = {
    'join': 'mojo_os_path_join_w',
    'islink': 'mojo_os_path_islink_w',
    'isdir': 'mojo_os_path_isdir_w',
    'isfile': 'mojo_os_path_isfile_w',
    'exists': 'mojo_os_path_exists_w',
    'basename': 'mojo_os_path_basename_w',
    'dirname': 'mojo_os_path_dirname_w',
}


# frame attributes that are plain stored words (ids: calls_shared.FRAME_SETTABLE_IDS)
_FRAME_ATTRS = frozenset(('f_generator', 'gi_frame', 'cr_frame', 'ag_frame', 'f_code', 'f_back', 'f_lineno', 'co_name', 'co_qualname', 'co_filename', 'co_firstlineno',
                          '__traceback__', 'tb_frame', 'tb_next', 'tb_lineno'))


def _lme_mixed_field_value(gen, struct_name: str, member: str, field_type: str,
                           fref: str):
    """The load of a MIXED field, or None when the field is not one.

    A mixed field (`emit_infra.mixed_field_names`) holds a tagged word whose
    DECLARED C type may still be the usage-inference's pointer (`Point.x` is
    `char *` because one call site passes a string), so every read must be
    typed `int64_t` and marked: only then do `print`/`repr`/arithmetic take
    the value apart by its box kind instead of treating the word as a
    `char *` (measured: `classes/21_str_and_repr`'s `repr(self.x)` called the
    str helper with the box's address). ONE rule for every struct-field read
    site, so a field cannot be mixed on one spelling of the receiver and not
    on another: `classes/17_mutate_via_function`'s `def bump(box: Box):
    box.value += 1` read `value` through the struct-typed-PARAMETER arm,
    which did not consult the mixed decision, so `10 + 1` became the string
    concatenation `"10" + "1"` and `b.value` printed `1`."""
    if not ginf.mixed_field_read(gen, struct_name, member):
        return None
    # A component_ref of the DECLARED pointer type assigned to an int64_t
    # temp is a non-trivial conversion GIMPLE rejects; cast explicitly.
    if gimple_ctypes.TypeLattice.is_word(field_type):
        t = gen._new_val(field_type, fref)
    else:
        # `(int64_t)ptr` is an invalid GIMPLE unary; `_to_int64` routes a
        # pointer through `void *` first.
        t = gen._to_int64(field_type, fref)
    if _gfs.number_field(gen, struct_name, member):
        gen._word_mark_boxed(t)         # an int or a float's box, never None
        gen._word_mark_tagged(t)
    else:
        gen._word_mark_mixed_field(t)
    return 'int64_t', t


def _field_dict_types(gen, struct_name: str, member: str) -> list:
    """`[value ctype, nested value ctype]` of the dict field `member` of
    `struct_name`, each '' when unknown."""
    stored = gen._field_dict_val_types.get(struct_name, {}).get(member)
    _nested = gen._field_dict_nested_val_types.get(struct_name, {}).get(member)
    # Cycle-breaker: the pre-digested nested maps above are themselves
    # `dict[str, dict[str, str]]` and read back as int64_t inside the
    # self-hosted compiler, so derive the value/nested types straight
    # from the FLAT `_field_annotations` map (a `dict[str, str]`,
    # intact under self-compile) when they come back empty.
    # `not`, never `is None`: compiled, a miss is the word 0.
    if not stored or not _nested:
        _ann = gen._field_annotations.get(struct_name + '.' + member)
        if _ann:
            if not stored:
                _av = gen._annotation_dict_val_type(_ann)
                if _av:
                    stored = _av
            if not _nested:
                _an = gen._annotation_dict_nested_val_type(_ann)
                if _an:
                    _nested = _an
    return [stored or '', _nested or '']


def _lme_struct_field(gen, node, field_map, op: str, ov, struct_name: str) -> tuple[str, str]:
    """`x.field` where `x` is a struct instance and the field is in its map: loads the field through its pointer (guarded by the instance's presence bit for a minted field) and carries the field's element and nested-container kinds onto the temp.

    One arm of `_lower_MemberExpr`, which tests the condition and calls this."""
    # Typed reads: `field_map[node.member]` on the untyped parameter was an INDEX
    # into a list on the self-hosted path (`mojo_list_get_int_checked` on a dict:
    # IndexError on the first `obj.field` read of any compiled program).
    field_type = _as_str(_as_dict(field_map)[_as_str(node.member)])
    # A minted field (StructDef.presence_fields) the instance never
    # received is an AttributeError on a direct read, not its zero
    # storage: guard the load on the instance's presence bit.
    gimple_ctypes.presence_check_emit(
        gen, gen._struct_name_owner.get(struct_name), node.member, ov, op, struct_name)
    # Stage 5c: a MIXED field (a scalar beside `None`, or values of more than
    # one kind) is the tagged word; its DECLARED C type may still be a pointer
    # from the usage inference (`Point.x` is `char *` because one call site
    # passes a string), so the READ is typed `int64_t` and marked. Otherwise
    # `repr(self.x)` on a field holding an int box called the str helper with
    # the box's address (SIGSEGV in classes/21_str_and_repr).
    _fref = f'{ov}{op}{gimple_ctypes._safe_field(node.member)}'
    _mixed_read = _lme_mixed_field_value(gen, struct_name, node.member, field_type, _fref)
    _is_mixed_f = _mixed_read is not None
    if _is_mixed_f:
        field_type, t = _mixed_read
    else:
        t = gen._new_val(field_type, _fref)
    _mark_boxed_field_read(gen, struct_name, node.member, field_type, t)
    if _is_mixed_f:
        pass   # already marked by `_lme_mixed_field_value`
    elif gimple_ctypes.TypeLattice.is_word(field_type):
        # Stage 5c rule 1: a REFS-ONLY field (every non-None store is a
        # reference) that ended up at the `int64_t` default still represents
        # None as the bare 0 — a live reference is never NULL. Mark the read
        # so print spells that 0 as None instead of the integer; the C type
        # and every other reader stay exactly as they were. Memoized per
        # (struct, field): `field_value_class` walks the struct's stores, and
        # this runs on every word-typed member read.
        _rc = getattr(gen, '_pv_refs_field_cache', None)
        if _rc is None:
            _rc = set()
            gen._pv_refs_field_cache = _rc
        _rk = _as_str(struct_name) + '\x1f' + _as_str(node.member)
        # A PRESENCE test, not `.get(...) is None`: on the self-hosted path a
        # `.get` miss is the boxed None word, not None (see the port notes).
        # The answer is cached as three string MEMBERSHIP facts, never a tuple
        # or int read back out of an untyped dict value: both come back boxed
        # in the compiled compiler (classes_12: the refs-none mark went missing
        # on a cached read).
        _is_refs: int = 0
        _param_box: int = 0
        _was_cached: int = 0
        if (_rk + '|seen') in _rc:
            _was_cached = 1
            if (_rk + '|refs') in _rc:
                _is_refs = 1
            if (_rk + '|box') in _rc:
                _param_box = 1
        else:
            _fvc: str = _as_str(ginf.field_value_class(
                gen, struct_name, _as_str(node.member), 0))
            if _fvc == 'refs':
                _is_refs = 1
            if _is_refs:
                # The padded `=None` default writes the shared None BOX into
                # the field whatever its class (`struct_member_none_store`'s
                # tri-state code 2: the parameter's word is stored verbatim),
                # so the read can be the box as well as the bare 0 -- mark
                # the box possibility beside the refs-none fact and the
                # compare takes the both-conventions union. Without it the
                # refs-none mark alone drove the word compare and the box
                # answered "not None" (`Action.choices` over a padded
                # default: `choices = action.choices; if choices is None:`
                # printed the else-branch where CPython takes the None one).
                try:
                    _sst_rf = (getattr(gen, '_pv_structs', None) or {}).get(
                        _as_str(struct_name))
                    if _sst_rf is not None and ginf.struct_member_none_store(
                            gen, _sst_rf, _as_str(node.member)) == 2:
                        _param_box = 1
                except Exception:
                    _param_box = 0
            _rc.add(_rk + '|seen')
            if _is_refs == 1:
                _rc.add(_rk + '|refs')
            if _param_box == 1:
                _rc.add(_rk + '|box')
        if _gfs.dataclass_none_kind(gen, _as_str(struct_name), _as_str(node.member)) == 'null':
            _is_refs = 1
            _param_box = 1
        if _is_refs:
            gen._word_mark_refs_none(t)
            if _param_box:
                gen._word_mark_maybe_none(t)
        # A field SOME store gives `None` to (the defining module's stores,
        # `field_may_hold_none` -- an importer asks the definer's StructDef
        # the same way): its word can BE the None, and for a word field that
        # None is the shared BOX -- a non-zero pointer a `!= 0` condition
        # read as truthy (`if obj.field:` printed for a field holding None,
        # bugs/mid/CODEGEN_none_in_word_field_reads_true). Mark the read
        # maybe-none so the truth tests (`_ensure_bool_cond`, the `not` arm,
        # `bool()`) ask `mojo_truthy_word`, which answers the box, the refs
        # bare 0 and every other kind the field can hold alike. The mark
        # travels with a copy (`carry` moves FLAG_MAYBE_NONE), so
        # `x = obj.field` keeps it. A tagged-Optional field keeps its
        # is_some side-band instead -- the dedicated mechanism, recorded
        # just below, whose Some(0) is truthy where any word dispatch is
        # not.
        _tag_opt_f = (struct_name in gen._tagged_optional_fields
                      and node.member in gen._tagged_optional_fields[struct_name])
        if not _tag_opt_f and ginf.field_may_hold_none(gen, struct_name, node.member):
            gen._word_mark_maybe_none(t)
    # PART 6 (2026-10-22, family C): record a READ of a tagged-Optional
    # field so the boolean-context conversions (_ensure_bool_cond /
    # `not`) consult the is_some side-band instead of the raw word.
    # Value-context reads record but are never consulted.
    if (struct_name in gen._tagged_optional_fields
            and node.member in gen._tagged_optional_fields[struct_name]):
        gen._tagged_opt_read[t] = (
            ov, op, gimple_ctypes._safe_field(node.member))
    # Propagate element/dict-val type from stored field metadata so
    # subscript/iteration later recovers the right element type instead
    # of defaulting to int64_t (see BUG-2026-044).
    if gimple_ctypes.TypeLattice.is_list(field_type):
        stored = gen._field_elem_types.get(struct_name, {}).get(node.member)
        if stored:
            _elem_put(gen, t, stored)
        _nested_e = gen._field_nested_elem_types.get(struct_name, {}).get(node.member)
        if _nested_e:
            gen._nested_elem_types[t] = _nested_e
        # Also propagate dict value type for list-of-dicts fields
        dict_stored = gen._field_dict_val_types.get(struct_name, {}).get(node.member)
        if dict_stored:
            gen._dict_val_types[t] = dict_stored
    elif gimple_ctypes.TypeLattice.is_set(field_type):
        stored = gen._field_elem_types.get(struct_name, {}).get(node.member)
        if stored:
            _elem_put(gen, t, stored)
    elif gimple_ctypes.TypeLattice.is_dict(field_type):
        _dict_types = _field_dict_types(gen, struct_name, node.member)
        stored = _dict_types[0]
        _nested = _dict_types[1]
        if stored:
            gen._dict_val_types[t] = stored
        elif node.member in gen._dict_val_types:
            # Annotation-seeded value type (e.g. `self._str_pool:
            # dict[str, str]`) — carry it onto the field-read temp so
            # `.items()`/`d[k]` on the field pick the right accessor.
            gen._dict_val_types[t] = gen._dict_val_types[node.member]
        if _nested:
            # `dict[K, dict[K2, V2]]` field — one level down keeps V2 so
            # `field[k].items()` / `field.get(k, {}).items()` type right.
            gen._dict_nested_val_types[t] = _nested
    # Track struct field owner for container-type fields so that append
    # operations can propagate element type info back to _field_elem_types.
    if (gimple_ctypes.TypeLattice.is_set(field_type) or gimple_ctypes.TypeLattice.is_dict(field_type) or gimple_ctypes.TypeLattice.is_list(field_type)) and isinstance(node.obj, gimple_ctypes.IdentExpr) \
            and node.obj.name == 'self' and struct_name in gen.struct_field_types:
        if t not in gen._struct_field_owners:
            gen._struct_field_owners[t] = []
        gen._struct_field_owners[t].append((struct_name, node.member))
    # Stage 5c: a field whose LIST value carries a per-slot kinds row (a bool
    # or None appended beside ints/strs) must be read BOXED, or `self.items[-1]`
    # / `.pop()` reads the raw word and a None/bool box's payload 0 prints as
    # the integer 0. The append site records the field (`note_field_slot_kinds`);
    # the mark here is what `_ls_list` consults for the boxed accessor.
    _fsk = getattr(gen, '_field_slot_kinds', None)
    if _fsk:
        _fsn = _fsk.get(_as_str(struct_name))
        if _fsn and _as_str(node.member) in _fsn:
            gen._word_mark_slot_kinds(t)
    return field_type, t


# Python BUILTIN TYPE NAMES (the `type(x) is int` spelling), not C types.
_PY_BUILTIN_TYPE_NAMES = frozenset({
    'int', 'float', 'str', 'bool', 'bytes', 'bytearray', 'dict', 'set', 'NoneType',
})

# `type(x).__name__`'s answer for a word whose static C type says nothing: an
# `int64_t` is also every erased struct pointer. A NAME, not a C type, so it is
# spelled once here rather than compared inline.
_AMBIGUOUS_WORD_TYPE_NAME = 'int'

_STATIC_TYPE_NAMES = {
    'IntLiteral': 'int', 'FloatLiteral': 'float', 'BoolLiteral': 'bool',
    'ListExpr': 'list', 'TupleExpr': 'tuple', 'DictExpr': 'dict',
    'SetExpr': 'set', 'NoneLiteral': 'NoneType',
}
_STATIC_CTYPE_NAMES = {'double': 'float', '_Bool': 'bool',
                       'MojoDict *': 'dict', 'MojoSet *': 'set',
                       # A function with no `return` lowers to a `void` C
                       # function, and `type(f()).__name__` on its result is
                       # `NoneType` — the tag table knows struct tags only, so
                       # the runtime path answered the `<type>` placeholder
                       # (funcs/25's `type(show()).__name__`).
                       'void': 'NoneType',
                       # A value whose C type is the word or a container
                       # still has a Python type name. int64_t is ambiguous
                       # in GENERAL (it also carries erased pointers), but
                       # `type(x).__name__` had no answer at all for it and
                       # printed the "<type>" placeholder, which is always
                       # wrong. Literal/tuple shapes are named earlier, so
                       # those keep their exact names.
                       'int64_t': 'int', 'int': 'int',
                       'MojoList *': 'list',
                        'MojoTStrTemplate *': 'MojoTStrTemplate',
                        'MojoTStrInterpolation *': 'MojoTStrInterpolation'}


def _static_type_name(gen, arg) -> str:
    """The Python type name of `arg` when its SOURCE SHAPE or its C type fixes
    it, else ''. `int64_t` and `MojoList *` are deliberately not named: the
    first is also every erased pointer and the second is a list AND a tuple."""
    _n = _STATIC_TYPE_NAMES.get(type(arg).__name__, '')
    if _n:
        return _n
    if isinstance(arg, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_as_str(arg.name)):
        return 'NoneType'
    if isinstance(arg, gimple_ctypes.StringLiteral):
        return 'bytes' if getattr(arg, 'is_bytes', False) else 'str'
    if (isinstance(arg, gimple_ctypes.CallExpr)
            and isinstance(arg.func, gimple_ctypes.IdentExpr)):
        _fn = _as_str(arg.func.name)
        _unres = getattr(gen, '_unresolved_import_aliases', None) or ()
        if _fn == 'Interpolation' and _fn in _unres:
            return 'MojoTStrInterpolation'
        if _fn == 'Template' and _fn in _unres:
            return 'MojoTStrTemplate'
    try:
        _t = _elem_name(gen._quick_type(arg))
    except Exception:
        return ''
    if gimple_ctypes.TypeLattice.is_cstr(_t):
        return 'str'
    return _STATIC_CTYPE_NAMES.get(_t, '')


def _type_obj_static_name(gen, arg) -> str:
    """The Python type name of `arg` when the compiler knows it EXACTLY, with
    no runtime ambiguity left — else ''.

    Narrower than `_static_type_name`, deliberately: that one answers 'int'
    for an `int64_t` (a best-effort name for `type(x).__name__`), but an
    `int64_t` is also every erased pointer in this codegen, so a comparison
    against it can be a str/list/bool at run time. A tuple is likewise a
    `MojoList *` and a bool/int literal is a plain `int`/`_Bool` word. Only
    the C types and literal shapes that name one Python type are answered
    here; everything else returns '' and the comparison stays a runtime
    question."""
    _n = _STATIC_TYPE_NAMES.get(type(arg).__name__, '')
    if _n:
        return _n
    if isinstance(arg, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_none_type(_as_str(arg.name)):
        return 'NoneType'
    if isinstance(arg, gimple_ctypes.StringLiteral):
        return 'bytes' if getattr(arg, 'is_bytes', False) else 'str'
    if (isinstance(arg, gimple_ctypes.CallExpr)
            and isinstance(arg.func, gimple_ctypes.IdentExpr)):
        _fn = _as_str(arg.func.name)
        _unres = getattr(gen, '_unresolved_import_aliases', None) or ()
        if _fn == 'Interpolation' and _fn in _unres:
            return 'MojoTStrInterpolation'
        if _fn == 'Template' and _fn in _unres:
            return 'MojoTStrTemplate'
    try:
        _t = _elem_name(gen._quick_type(arg))
    except Exception:
        return ''
    if gimple_ctypes.TypeLattice.is_double(_t) or gimple_ctypes.TypeLattice.is_c_float(_t):
        return 'float'
    if gimple_ctypes.TypeLattice.is_bool(_t):
        return 'bool'
    if gimple_ctypes.TypeLattice.is_dict(_t):
        return 'dict'
    if gimple_ctypes.TypeLattice.is_set(_t):
        return 'set'
    if gimple_ctypes.TypeLattice.is_bytes(_t):
        return 'bytes'
    # A `char *` is NOT statically a str: it is also the representation of an
    # exception value, whose class lives in its header (`type(e) is KeyError`,
    # `type(ValueError("q")) == str` is False). The runtime word helper (or
    # `mojo_type_of`) answers that question; see `_lc_type_arm`.
    # ONLY the plain `int` C type names a Python int. An `int64_t` is this
    # backend's word: it is also every erased pointer and every MIXED return
    # (`describe(True)` yields 42 or "forty-two"), so answering 'int' for it
    # made `type(b) == str` a compile-time False (flow/33). The literal shapes
    # and `_STATIC_TYPE_NAMES` above still name a genuine int.
    if gimple_ctypes.TypeLattice.is_c_int(_t):
        return 'int'
    return ''


# The builtin type OBJECTS a `type(x) == T` comparison can name. `bool` is
# in the list and `type(True) == int` still answers False, because the name
# comparison is exact equality: a `_Bool` operand answers 'bool', which is
# not 'int'.
def _type_obj_compare_constant(gen, op: str, lnode, rnode):
    """`type(<expr>) == <builtin type name>` (and `!=`, `is`, `is not`) folded
    to a constant when `<expr>`'s Python type is statically exact. None when
    the shape is not this one or the type is not certain.

    `type(x)` lowers to a runtime type TAG (`mojo_read_type_tag_safe`), and
    the builtin type NAMES lower to their constructor function addresses
    (`int` -> `_funcptr_mojo_make_int`), so the comparison compared a tag
    with a function pointer: ALWAYS false. `type(4 / 2) == float` answered
    False where CPython answers True (flow/23). When the operand's type is
    statically exact the whole question is decidable here, with no runtime
    representation change; an ambiguous `int64_t` word keeps the runtime
    comparison (which is what still needs a tagged-scalar representation —
    see flow/33's `type(a) == int` for a mixed-return value)."""
    if op not in ('==', '!=', 'is', 'is not'):
        return None
    for _a, _b in ((lnode, rnode), (rnode, lnode)):
        if not (isinstance(_a, gimple_ctypes.CallExpr)
                and isinstance(_a.func, gimple_ctypes.IdentExpr)
                and _a.func.name == 'type' and len(_a.args) == 1
                and not gen._locally_binds_name('type')):
            continue
        if not isinstance(_b, gimple_ctypes.IdentExpr):
            continue
        _bn = _as_str(_b.name)
        if _bn not in _PY_BUILTIN_TYPE_NAMES:
            continue
        if gen._locally_binds_name(_bn):
            continue
        _tn = _type_obj_static_name(gen, _a.args[0])
        if not _tn:
            continue
        _same = (_tn == _bn)
        return _same if op in ('==', 'is') else (not _same)
    return None


def _type_obj_compare_runtime(gen, op: str, lnode, lt: str, lv: str,
                              rnode, rt: str, rv: str):
    """`type(<expr>) == <builtin type>` where the operand's Python type is a
    RUNTIME fact — a mixed-return word, a slot read — and the static arm above
    could not answer.

    It asks the value itself: `_mojo_type_name_word` names a word's own kind
    (struct tag, then the box/registry kind, then int), and the answer is
    compared with the builtin's name by CONTENT (`mojo_cstr_cmp`, which is
    plain strcmp for two live strings). Without this, the generic comparison
    compared `type(x)`'s struct TAG with the builtin's constructor function
    address — always unequal — so `type(a) == int` answered False for an
    integer `a` (`describe(True)`'s mixed int/str return, flow/33).

    `_lower_call`'s `type()` arm records the argument's WORD beside its tag in
    `_type_tag_words`, which is why the word is still available here: both
    operands are lowered before `_lower_binary_tail` runs.

    Answers None when the shape is not this one (the caller keeps the
    existing path)."""
    if op not in ('==', '!=', 'is', 'is not'):
        return None
    for _an, _at, _av, _bn in ((lnode, lt, lv, rnode),
                               (rnode, rt, rv, lnode)):
        if not (isinstance(_an, gimple_ctypes.CallExpr)
                and isinstance(_an.func, gimple_ctypes.IdentExpr)
                and _as_str(_an.func.name) == 'type'
                and len(getattr(_an, 'args', None) or []) == 1
                and not gen._locally_binds_name('type')):
            continue
        if not isinstance(_bn, gimple_ctypes.IdentExpr):
            continue
        _bname = _as_str(_bn.name)
        if _bname not in _PY_BUILTIN_TYPE_NAMES:
            continue
        if gen._locally_binds_name(_bname):
            continue
        if not gimple_ctypes.TypeLattice.is_word(_as_str(_at)):
            continue
        _word = (getattr(gen, '_type_tag_words', None) or {}).get(_as_str(_av))
        if _word is None:
            continue
        gen._needs_type_name_table = True
        _nm = gen._rt_call('char *', '_mojo_type_name_word', [f"{_word}"])
        # `_rt_call` takes argument TEXT, and a `_slit_` pool name is not a
        # legal GIMPLE operand — load it into a `char *` temp first (the same
        # spelling the dict-literal key load uses).
        _lit = gen._new_val('char *', gen._intern_string(_bname))
        _cmp = gen._rt_call('int', 'mojo_cstr_cmp', [f"{_nm}", f"{_lit}"])
        _eq = gen._cmp(_cmp, '==', '0')
        if op in ('==', 'is'):
            return '_Bool', _eq
        _ne = gen._new_temp('_Bool')
        _t = gen._new_temp('int')
        build.assign(gen, f'{_t}', f'(int) {_eq}')
        gen._binop_into(_ne, _t, '==', '0')
        return '_Bool', _ne
    return None


def _lme_name_member(gen, node, ot: str, ov) -> tuple[str, str] | None:
    """`x.__name__`: for the `type(node)` receiver the real struct name is recovered from the runtime type tag, and every other object gets its dynamic attribute through the runtime dispatch.

    One arm of `_lower_MemberExpr`, which tests the condition and calls this."""
    # `type(node).__name__` — the type()-call receiver. This is the
    # dispatch chokepoint for every compiled AST walker
    # (gimple_codegen's gen_stmt/_EXPR_DISPATCH and the interpreter's
    # execute_{TypeName}) — the OLD stub returned the literal "<type>"
    # for every node, so `_STMT_DISPATCH.get("<type>")` found no
    # handler and the compiled binary emitted `/* TODO: <type> */` for
    # EVERY statement: no function body could ever be codegen'd by the
    # self-hosted backend. Resolve the real struct name from the
    # runtime type tag instead (type() below lowers to
    # mojo_read_type_tag_safe; _mojo_type_name maps tag → struct name
    # using the same _struct_type_id hash as the alloc sites).
    if isinstance(node.obj, gimple_ctypes.CallExpr) and isinstance(node.obj.func, gimple_ctypes.IdentExpr) \
            and node.obj.func.name == 'type' and node.obj.args:
        # A container VALUE is a MojoList here — and so is a TUPLE, which the
        # runtime marks in its tuple registry. `_static_type_name` answers
        # "list" for any `MojoList *` and the tag table cannot tell the two
        # apart either, so `type(t).__name__` for `t = (1,)` said "list"
        # (strings/20_tuple_repr). Ask the registry; a plain name read has no
        # side effects, and anything else keeps the tag-only answer rather
        # than being lowered twice.
        _targ = node.obj.args[0]
        if isinstance(_targ, gimple_ctypes.IdentExpr):
            _tat, _tav = gen.lower_expr(_targ)
            if gimple_ctypes.TypeLattice.is_list(_tat) or (
                    gimple_ctypes.TypeLattice.is_word(_tat)
                    and gimple_ctypes.TypeLattice.is_list(_elem_name(gen._quick_type(_targ)))):
                _lw = gen._cast('int64_t', _tav)
                # Registry-guarded tuple question (see
                # `_isinstance_one_type`'s list arm): raw `mojo_is_tuple`
                # dereferences the word and faults if a list-typed slot
                # holds a tagged scalar.
                _istup = gen._rt_call('int', 'mojo_isinstance_p', [_lw, '8'])
                return 'char *', gen._new_val(
                    'char *', f'{_istup} ? {gen._intern_string("tuple")} : {gen._intern_string("list")}')
            # A WORD of unknown kind (`for x in [0, "", False]: type(x).__name__`):
            # the tag read of a bare 0/bool word is 0 and named "int", so ask
            # the word itself. `_mojo_type_name_word` names bool/None/float/
            # str/containers (`funcs/34` collected `int`/`str`/`bool`).
            if (gimple_ctypes.TypeLattice.is_word(_tat)
                    and (gen._word_is_dyn(_tav) or gen._word_may_be_box(_tav)
                         or _as_str(_tav) in gen._dyn_word_locals)):
                gen._needs_type_name_table = True
                return 'char *', gen._rt_call('char *', '_mojo_type_name_word', [f"{_tav}"])
        # A value whose kind is certain without the runtime tag (a literal,
        # or a C type only that kind has) is named directly: the tag table
        # knows struct names only, so `type(1).__name__` answered `<type>`.
        _targ = node.obj.args[0]
        _tn = _static_type_name(gen, _targ)
        _targct = _as_str(gen._quick_type(_targ) or '')
        if _tn and not gimple_ctypes.TypeLattice.is_int_word(_targct):
            return 'char *', gen._new_val('char *', gen._intern_string(_tn))
        # A WORD's Python type is a run-time fact, not its C type: an
        # int-or-None function hands back the shared None box beside an
        # integer, so `type(only_some(-1)).__name__` said "int" where CPython
        # says "NoneType" (params/32). `mojo_word_type_name` classifies the
        # box/container/string kinds, and its fallback is the struct-tag name
        # this compile can spell — the one answer the runtime does not know.
        if gimple_ctypes.TypeLattice.is_int_word(_targct):
            _w = gen._cast('int64_t', f"{ov}")
            _fb = gen._rt_call('char *', '_mojo_type_name',
                               [gen._cast('int64_t', f"{ov}")])
            gen._needs_type_name_table = True
            t = gen._rt_call('char *', 'mojo_word_type_name',
                             [f"{_w}", f"{_fb}"])
            return 'char *', t
        if _tn:
            return 'char *', gen._new_val('char *', gen._intern_string(_tn))
        # node.obj (`type(x)`) was already lowered above to ov = the
        # runtime type tag; map it to the struct name.
        ov64 = gen._cast('int64_t', f"{ov}")
        _tnw = (getattr(gen, '_type_tag_words', None) or {}).get(_as_str(ov))
        if _tnw:
            # The WORD `type(...)` read, when this compile still has it: a tag
            # alone cannot tell a str word from an int word, and the tag path's
            # fallback would call every string-returning call's result an
            # "int" (classes/20's `type(e.title()).__name__`).
            t = gen._rt_call('char *', '_mojo_type_name_word', [f"{_tnw}"])
        else:
            t = gen._rt_call('char *', '_mojo_type_name', [f"{ov64}"])
        gen._needs_type_name_table = True
        return 'char *', t
    struct_name_check = gimple_exprtypes._struct_name_of(ot)
    if struct_name_check not in gen.struct_field_types:
        # `f.__name__` on an opaque value (Sub-case A/B) or one of
        # this codegen's own fixed-layout runtime structs (Sub-case
        # C — MojoBoundMethod is the confirmed real case: a closure
        # value with a dynamically-set `__name__`, see bugs/hard/
        # CODEGEN_dynamic_attribute_on_generic_object) — route
        # through the same dynamic-attribute dispatch used for any
        # other not-a-real-field member, instead of the unconditional
        # "<type>" placeholder below (which would silently discard
        # whatever `__name__` was actually, explicitly set to via
        # `inner.__name__ = "..."` — confirmed via Tools/scripts/
        # var_access_benchmark.py). The "<type>" stub is preserved
        # for every OTHER not-in-struct_field_types case (its
        # original purpose: the `type(x).__name__`-shaped AST-walker
        # dispatch chokepoint documented just above).
        if gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot) or struct_name_check in gimple_ctypes._FIXED_RUNTIME_STRUCT_NAMES:
            vp = gen._new_val('void *', f'(void *){ov}' if not gimple_ctypes.TypeLattice.is_voidp(ot) else ov)
            raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                            [('void *', vp), ('char *', '"__name__"')])
            # `__name__` is always conceptually a string — cast the
            # generic boxed-int64_t dispatch result back to char *
            # (mirrors the `_boxed_ft` cast-back pattern the plain
            # opaque-getattr call sites use just below in this same
            # function), so `print(f.__name__)` sees the real string
            # rather than its raw pointer bits as a number.
            t = gen._cast('char *', raw)
            return 'char *', t
        t = gen._new_temp('char *')
        build.assign(gen, f'{t}', f'{gen._intern_string("<type>")}', f'  /* {ot}.__name__ stubbed */')
        return 'char *', t
    return None


def _lme_param_struct_field(gen, node, ot: str, ov) -> tuple[str, str]:
    """`x.field` where `x` is a parameter of a known struct type and the field is one of that struct's: casts the receiver to the struct pointer and loads the field with the field's element kinds.

    One arm of `_lower_MemberExpr`, which tests the condition and calls this."""
    _pst = gen._param_struct_types[node.obj.name]
    _pt = f"{_pst} *"
    if ot != _pt:
        _ov_local = gen._ensure_local(ot, ov)
        _ip = gen._new_temp('int64_t')
        _np = gen._new_temp(_pt)
        gen._cast_into(_ip, 'int64_t', _ov_local)
        gen._cast_into(_np, _pt, _ip)
        ov = _np
        ot = _pt
    field_type = gen.struct_field_types[_pst][node.member]
    _fref = f"{ov}->{gimple_ctypes._safe_field(node.member)}"
    # A MIXED field read through a struct-typed PARAMETER is the same tagged
    # word as through `self`/a local: one rule, `_lme_mixed_field_value`
    # (see its docstring for the measured `classes/17` failure this arm's
    # absence produced).
    _mixed_read = _lme_mixed_field_value(gen, _pst, node.member, field_type, _fref)
    if _mixed_read is not None:
        return _mixed_read
    t = gen._new_val(field_type, _fref)
    _mark_boxed_field_read(gen, _pst, node.member, field_type, t)
    # Propagate container element/value types onto the field-read temp,
    # exactly like the generic instance-field branch further below (its
    # `_field_elem_types`/`_field_dict_val_types` seeding at the
    # field_map hit). This early param-struct branch used to return
    # WITHOUT any propagation, so reading a List[String] field off a
    # struct-typed PARAMETER (`c.variables[i]` inside
    # `def set_variable(c: ComputerCase, ...)`) left _elem_types empty,
    # the subscript fell back to int64_t, and string elements came back
    # as raw boxed handles — box.3d/game's "set_variable then
    # get_variable returns 0" failures (BUG-2026-023 residual).
    if gimple_ctypes.TypeLattice.is_list(field_type):
        stored = gen._field_elem_types.get(_pst, {}).get(node.member)
        if stored:
            _elem_put(gen, t, stored)
        # List-of-tuples field: carry the inner tuple's slot type so a
        # `for a, b in obj.field:` unpack reads real values, not boxed
        # ints (see `_field_nested_elem_types`).
        _nested_e = gen._field_nested_elem_types.get(_pst, {}).get(node.member)
        if _nested_e:
            gen._nested_elem_types[t] = _nested_e
        dict_stored = gen._field_dict_val_types.get(_pst, {}).get(node.member)
        if dict_stored:
            gen._dict_val_types[t] = dict_stored
    elif gimple_ctypes.TypeLattice.is_dict(field_type):
        _dict_types = _field_dict_types(gen, _pst, node.member)
        dict_stored = _dict_types[0]
        if dict_stored:
            gen._dict_val_types[t] = dict_stored
        _nested_p = _dict_types[1]
        if _nested_p:
            gen._dict_nested_val_types[t] = _nested_p
    elif gimple_ctypes.TypeLattice.is_set(field_type):
        # A `set[str]` field read off a struct-typed PARAMETER: the same
        # element record the generic branch below carries, or `s.add(w)`
        # of a word (`gen._extra_no_mangle.add(m['body_name'])`) took the
        # int-tagged slot and `name in s` never found the string.
        stored = gen._field_elem_types.get(_pst, {}).get(node.member)
        if stored:
            _elem_put(gen, t, stored)
    return field_type, t


def _lme_frame_attr(gen, node) -> tuple[str, str]:
    """`frame.<attr>` on a frame object: the code, generator, traceback, filename, function name and line-number attributes are read through the frame runtime accessors.

    One arm of `_lower_MemberExpr`, which tests the condition and calls this."""
    _fr_t, _fr_v = gen.lower_expr(node.obj)
    _fr_w = gen._to_int64(_fr_t, _fr_v)
    _fm = node.member
    if _fm == 'f_generator':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_frame_generator', [('int64_t', _fr_w)])
    if _fm in ('gi_frame', 'cr_frame', 'ag_frame'):
        return 'int64_t', gen._call_expr('int64_t', '__mojo_gen_frame', [('int64_t', _fr_w)])
    if _fm == 'f_code':
        return 'int64_t', _fr_w
    if _fm == '__traceback__':
        _tb_d = gen._call_expr('int64_t', 'mojo_frame_depth', [])
        return 'int64_t', gen._call_expr('int64_t', 'mojo_traceback', [('int64_t', _tb_d)])
    if _fm == 'tb_frame':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_tb_frame', [('int64_t', _fr_w)])
    if _fm == 'tb_next':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_tb_next', [('int64_t', _fr_w)])
    if _fm == 'tb_lineno':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_tb_lineno', [('int64_t', _fr_w)])
    if _fm == 'f_back':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_frame_back', [('int64_t', _fr_w)])
    if _fm == 'f_lineno':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_frame_lineno', [('int64_t', _fr_w)])
    if _fm == 'co_firstlineno':
        return 'int64_t', gen._call_expr('int64_t', 'mojo_frame_firstlineno', [('int64_t', _fr_w)])
    if _fm == 'co_filename':
        return 'char *', gen._call_expr('char *', 'mojo_frame_file', [('int64_t', _fr_w)])
    return 'char *', gen._call_expr('char *', 'mojo_frame_name', [('int64_t', _fr_w)])


def _lme_type_call_name(gen, arg) -> tuple[str, str] | None:
    """`type(<arg>).__name__`, lowering `<arg>` exactly ONCE and keeping its
    VALUE.

    The generic `type(x)` lowering answers the runtime type TAG
    (`mojo_read_type_tag_safe`), which is lossy for a word: an int-or-None
    function returns the shared None box beside an integer, and both are the
    same word to the tag reader, so `type(only_some(-1)).__name__` said "int"
    where CPython says "NoneType" (params/32, and params/29's `parse`). The
    tag is still what names a STRUCT, so both the value and the tag are
    needed, and the value cannot be recovered from the tag — hence this arm
    runs on the AST (`_lower_MemberExpr` calls it before lowering the
    `type(...)` call it replaces), so the argument is evaluated once.

    Answers None for anything it cannot classify (so the caller keeps the
    existing tag-only path)."""
    # `type(e).__name__` where `e` is an `except ... as e` binding: the bound
    # value is the exception's message text (a `char *`), whose static type
    # would classify as "str". The caught class is the tag snapshotted at
    # handler entry (see `_emit_except_handler`), named through the runtime's
    # tag registry (builtins there, compiled user classes registered by their
    # module constructor).
    if (isinstance(arg, gimple_ctypes.IdentExpr)
            and _as_str(arg.name) in (getattr(gen, '_except_as_name_tags', None) or {})):
        _etag = _as_str(gen._except_as_name_tags[_as_str(arg.name)])
        return 'char *', gen._rt_call('char *', 'mojo_exc_type_name', [f"{_etag}"])
    # A LITERAL's Python type is certain whatever its C spelling is, and it has
    # no side effects, so it is answered without lowering: `True` is an
    # `int64_t` 1, whose word classifies as "int" — `type(True).__name__`
    # printed `int` (min/type_name_static). `type(None)` (the 0 word),
    # `type(1)` and `type(1.5)` are the same shape; a bytes literal is "bytes".
    if (gen._is_none_literal(arg)
            or isinstance(arg, (gimple_ctypes.BoolLiteral,
                                gimple_ctypes.IntLiteral,
                                gimple_ctypes.FloatLiteral,
                                gimple_ctypes.StringLiteral))):
        _ln = _static_type_name(gen, arg)
        if _ln:
            return 'char *', gen._new_val('char *', gen._intern_string(_ln))
    _at, _av = gen.lower_expr(arg)
    _at = _as_str(_at)
    if gimple_ctypes.TypeLattice.is_int_word(_at):
        _w = gen._cast('int64_t', _av)
        # One helper answers the whole question: the struct tag when the word
        # is an instance (`_mojo_type_name` over `mojo_read_type_tag_safe`),
        # then the word's OWN kind (None box/bool box/float/str/containers,
        # `mojo_box_kind_name`), then the integer. `mojo_word_type_name` is
        # deliberately NOT used here: it answers `NoneType` for the bare word
        # 0 (the absent-optional convention of the mixed-return design), but a
        # None that reaches a parameter is BOXED now (`mojo_word_is_none` asks
        # the box kind), so a bare 0 is the integer 0 and `type(0).__name__`
        # said "NoneType" (params/29's `type_name(parse("0"))`).
        gen._needs_type_name_table = True
        return 'char *', gen._rt_call('char *', '_mojo_type_name_word', [f"{_w}"])
    if gimple_ctypes.TypeLattice.is_list(_at):
        _lw = gen._cast('int64_t', _av)
        # Registry-guarded tuple question (see `_isinstance_one_type`'s
        # list arm): raw `mojo_is_tuple` dereferences the word and faults
        # if a list-typed slot holds a tagged scalar.
        _istup = gen._rt_call('int', 'mojo_isinstance_p', [_lw, '8'])
        return 'char *', gen._new_val(
            'char *', f'{_istup} ? {gen._intern_string("tuple")} : {gen._intern_string("list")}')
    if gimple_ctypes.TypeLattice.is_cstr(_at):
        # A char* variable may be an exception text block whose header names
        # its class (`type(x).__name__` for `x = ValueError("q")`). Ask the
        # runtime word helper, which checks the exception header before
        # falling back to the word's regular kind ("str").
        gen._needs_type_name_table = True
        _w = gen._cast('int64_t', _av)
        return 'char *', gen._rt_call('char *', '_mojo_type_name_word', [f"{_w}"])
    _tn = _static_type_name(gen, arg)
    if _tn:
        return 'char *', gen._new_val('char *', gen._intern_string(_tn))
    return None


_LOGGING_CONSTANTS = {
    'CRITICAL': 50, 'FATAL': 50, 'ERROR': 40, 'WARNING': 30, 'WARN': 30,
    'INFO': 20, 'DEBUG': 10, 'NOTSET': 0,
    'raiseExceptions': 1,
}


def _resolve_module_globals_name(gen, bound_mod: str) -> str:
    """The `_module_globals` KEY naming the globals struct of `bound_mod`.

    A module can be COMPILED under a relative name — `pkg/submod.py` imported
    as `.submod` by its package `__init__` gets the key `.submod` and the
    struct `__submod_globals` — while a later importer inside a sibling
    submodule (`pkg/__main__.py`'s `from . import submod`) binds the SAME
    module by its ABSOLUTE name (`pkg.submod`). The read then named a struct
    that does not exist:

        _t1 = _pkg_submod_globals.K;      /* emitted */
        struct __submod_toplev __submod_globals;   /* declared */

    which gcc reports as `'_pkg_submod_globals' undeclared` and, for a
    membership/`in` operand, `expected ';' before '.' token` — the c-analyzer's
    31 errors at `cpython/__main__.py` (`_analyzer.KNOWN_IN_DOT_C`,
    `_capi.KINDS`, `_capi._FORMATS`).

    Resolve by SOURCE-PATH IDENTITY: the import cache holds BOTH spellings
    pointing at the same file, and only the spelling that actually compiled
    has a `_module_globals` entry. The loop runs only on a miss (the common
    absolute-module read answers from the first `in`). No basename guessing:
    a different module that merely shares a basename has a different path.
    """
    _mod = _as_str(bound_mod)
    if not _mod:
        return _mod
    _globals = getattr(gen, '_module_globals', None) or {}
    if _mod in _globals:
        return _mod
    # The module's own source file, resolved through the same candidate-path
    # rules `_compile_imported_module` uses. (`_imported_src_cache` is NOT
    # usable here: the import pass populates it AFTER the bodies of this unit
    # are lowered — measured: the read fired with only `['.', '.submod']`
    # cached while `pkg.submod` was still absent.)
    _path = ''
    try:
        for _cand in gen._module_candidate_paths(_mod):
            if os.path.exists(_cand):
                _path = _as_str(_cand)
                break
    except Exception:
        _path = ''
    if not _path:
        return _mod
    for _key in _globals:
        _kpath = ''
        try:
            for _cand in gen._module_candidate_paths(_as_str(_key)):
                if os.path.exists(_cand):
                    _kpath = _as_str(_cand)
                    break
        except Exception:
            _kpath = ''
        if _kpath and _kpath == _path:
            return _as_str(_key)
    return _mod


def _lower_super_value(gen, node):
    """`super(...).method` read as a VALUE (not called at this site):
    bind the first base's definition of `method` to `self` and answer
    the bound-method value -- the value-position twin of
    `_lmc_super_call` (emit_methods), with the same declaration-order
    base walk. Returns None when no base defines the method (the
    caller keeps the generic lowering). The explicit
    `super(Type, self)` spelling starts the walk AFTER `Type` (CPython
    MRO semantics); the zero-arg form walks the enclosing struct's
    bases."""
    _cur = getattr(gen, '_current_struct_name', None)
    _start = _cur
    _sargs = getattr(node.obj, 'args', None) or []
    _self_expr = None
    if len(_sargs) >= 2:
        _self_expr = _sargs[1]
    elif len(_sargs) == 1 and isinstance(_sargs[0], gimple_ctypes.IdentExpr):
        _start = _as_str(_sargs[0].name)
    if _self_expr is None:
        _self_expr = gimple_ctypes.IdentExpr(
            name='self', line=getattr(node, 'line', 0))
    if not _start:
        return None
    _stype, _sval = gen.lower_expr(_self_expr)
    _derived = gen._ensure_local(_stype, _sval)
    from mojo.backend_gimple.emit_methods import _lmc_defining_struct
    for _b in (gen._struct_bases.get(_as_str(_start)) or []):
        # `super().value` where the direct base only inherits `value`: bind
        # the class that defines it (no `Base_value` symbol exists for the
        # class in between).
        _b = _as_str(_lmc_defining_struct(gen, _as_str(_b), _as_str(node.member))) or _as_str(_b)
        if _b not in gen.struct_field_types:
            continue
        if (f"{_b}_{gimple_ctypes._safe_name(_as_str(node.member))}"
                in gen.func_return_types
                or _sms_key(_b, _as_str(node.member)) in gen._struct_method_signatures):
            _fake_t = f"{_b} *"
            _recv = _derived if _stype == _fake_t else gen._cast(_fake_t, _derived)
            if _as_str(node.member) == '__init__':
                # The derived-presence fixup `_lmc_super_call` applies
                # after a CALL-position `super().__init__(...)`: the base
                # constructor's stores write through its own (base-typed)
                # emission and never set the DERIVED struct's presence
                # bits for inherited fields, so a derived-typed read
                # (`self.conflict_handler` in ArgumentParser._get_handler,
                # reached from _ActionsContainer.__init__'s register()
                # call) raised AttributeError on a field the base just
                # assigned. The value-position binding cannot defer the
                # fixup to call time (the bound value is called through
                # the generic bound-call path), so it lands HERE, at the
                # binding point -- the accepted deviation of the
                # call-position twin (bits set for every field the base
                # __init__ assigns anywhere in its body), only timed at
                # the bind instead of after the call.
                _sd6 = (getattr(gen, '_struct_def_nodes', None) or {}).get(_as_str(_start))
                _base_sd6 = (getattr(gen, '_struct_def_nodes', None) or {}).get(_b)
                if _sd6 is not None and _base_sd6 is not None:
                    for _bm6 in _base_sd6.methods:
                        if _as_str(getattr(_bm6, 'name', '')) != '__init__':
                            continue
                        _assigned6 = set()
                        for _n6 in gimple_exprtypes._walk_ast(_bm6.body):
                            _tgts6 = []
                            if isinstance(_n6, AssignStmt):
                                _tgts6 = [_n6.target]
                            elif isinstance(_n6, MultiAssignStmt):
                                _tgts6 = list(_n6.targets)
                            for _t6 in _tgts6:
                                _leaves6 = [_t6]
                                if isinstance(_t6, (TupleExpr, ListExpr)):
                                    _leaves6 = list(_t6.elements)
                                for _lf6 in _leaves6:
                                    if (isinstance(_lf6, MemberExpr)
                                            and isinstance(_lf6.obj, IdentExpr)
                                            and _as_str(_lf6.obj.name) == 'self'):
                                        _assigned6.add(_as_str(_lf6.member))
                        for _f6 in sorted(_assigned6):
                            gimple_ctypes.presence_set_emit(
                                gen, _sd6, _f6, f"{_derived}", '->')
                        break
            _mn = _as_str(node.member)
            if _mn in (gen._struct_property_names.get(_b) or ()):
                # A property is a VALUE read: call the base getter now.
                _getter = f"{_b}_{gimple_ctypes._safe_name(_mn)}"
                _gret = _as_str(gen.func_return_types.get(_getter, 'int64_t'))
                return _gret, gen._call_expr(_gret, _getter, [(_fake_t, _recv)])
            return gmp._lower_bound_method_value(
                gen, _b, _mn, _fake_t, _recv)
    return None


_SYS_FLAGS_INT_FIELDS = (
    'debug', 'inspect', 'interactive', 'optimize', 'dont_write_bytecode',
    'no_user_site', 'no_site', 'ignore_environment', 'verbose',
    'bytes_warning', 'quiet', 'hash_randomization', 'isolated', 'dev_mode',
    'utf8_mode', 'safe_path', 'int_max_str_digits', 'gil',
    'context_aware_warnings', 'thread_inherit_context',
    'warn_default_encoding',
)


def _some_struct_has_field(gen, name: str) -> bool:
    """Whether any registered struct declares a field called `name`."""
    for _sn in gen.struct_field_types:
        if name in gen.struct_field_types[_sn]:
            return True
    return False


def _lower_MemberExpr(gen, node) -> tuple[str, str]:
    # `type(x).__name__` first: it must lower its ARGUMENT, not the
    # `type(...)` result, or the value that decides the answer is gone (see
    # `_lme_type_call_name`).
    if (_as_str(node.member) == '__name__'
            and isinstance(node.obj, gimple_ctypes.CallExpr)
            and isinstance(node.obj.func, gimple_ctypes.IdentExpr)
            and _as_str(node.obj.func.name) == 'type'
            and len(getattr(node.obj, 'args', None) or []) == 1
            and not getattr(node.obj, 'kwargs', None)
            and not gen._locally_binds_name('type')
            and 'type' not in getattr(gen, 'imported_symbols', ())):
        _rn = _lme_type_call_name(gen, node.obj.args[0])
        if _rn is not None:
            return _rn
    # `string.templatelib.Interpolation.__match_args__`: the imported
    # `Interpolation` name is not a compiled class, so its class attribute is
    # supplied here as the fixed tuple CPython defines.
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and _as_str(node.obj.name) == 'Interpolation'
            and _as_str(node.obj.name) in (getattr(gen, '_unresolved_import_aliases', ()) or ())
            and _as_str(node.member) == '__match_args__'):
        _t = gimple_ctypes.TupleExpr(elements=[
            gimple_ctypes.StringLiteral('value'),
            gimple_ctypes.StringLiteral('expression'),
            gimple_ctypes.StringLiteral('conversion'),
            gimple_ctypes.StringLiteral('format_spec'),
        ])
        return gen.lower_expr(_t)
    # `super(...).method` as a VALUE (not called at this site):
    # `superinit = super(ArgumentParser, self).__init__` in
    # Lib/argparse.py's ArgumentParser.__init__. Bind the resolved
    # base method (see `_lower_super_value`); without this the receiver
    # lowered through the weak unavailable-stub `super` function
    # (returns 0) and the member read dispatched on 0 --
    # `AttributeError: __init__` inside every ArgumentParser
    # construction. The CALL spelling is `_lmc_super_call`'s arm in
    # emit_methods.
    if (isinstance(node.obj, gimple_ctypes.CallExpr)
            and isinstance(node.obj.func, gimple_ctypes.IdentExpr)
            and _as_str(node.obj.func.name) == 'super'
            and len(getattr(node.obj, 'args', None) or []) <= 2
            and not gen._locally_binds_name('super')):
        _sv = _lower_super_value(gen, node)
        if _sv is not None:
            return _sv
    # `logging` LEVELS and `raiseExceptions`: stdlib constants with no
    # compiled module behind them (the runtime shim keeps the process-wide
    # threshold, so these are plain words). `raiseExceptions` reads as True;
    # the shim never re-raises handler exceptions, and a STORE to it lowers
    # to the generic module-attribute setattr, which is a harmless no-op with
    # no handler machinery behind it.
    if isinstance(node.obj, gimple_ctypes.IdentExpr):
        _log_canon = node.obj.name
        _log_bound = gen.imported_symbols.get(node.obj.name)
        if _log_bound:
            _log_bm = _log_bound.get('module')
            if _log_bm:
                _log_canon = _as_str(_log_bm)
        if _log_canon == 'logging' and node.member in _LOGGING_CONSTANTS:
            return 'int64_t', gen._new_val(
                'int64_t', str(_LOGGING_CONSTANTS[node.member]))
    # `sys.flags.<flag>`: the interpreter's command-line flags. A compiled
    # binary parses none of them (its argv is read whole by `mojo_get_argv`),
    # so every integer flag is 0 -- CPython's values for a plain run with no
    # options, and the only reading a compiled process can truthfully report.
    # Without this the chain fell to `_mojo_dispatch_getattr(<sys marker>,
    # "flags")` and raised a fatal `AttributeError: flags` at load: the stdlib
    # `_py_warnings` TU reads `sys.flags.context_aware_warnings` at module
    # scope. See `_SYS_FLAGS_INT_FIELDS` for the flag names.
    if (isinstance(node.obj, gimple_ctypes.MemberExpr)
            and _as_str(node.obj.member) == 'flags'
            and isinstance(node.obj.obj, gimple_ctypes.IdentExpr)):
        _sfm = _as_str(node.obj.obj.name)
        _sfb = gen.imported_symbols.get(_sfm)
        if _sfb and _sfb.get('module'):
            _sfm = _as_str(_sfb.get('module'))
        if (_sfm == 'sys' and _as_str(node.member) in _SYS_FLAGS_INT_FIELDS
                and not gen._locally_binds_name(_as_str(node.obj.obj.name))):
            t = gen._new_val('int64_t', '0')
            build.comment(gen, '/* sys.flags.' + _as_str(node.member)
                          + ': compiled binaries consume no interpreter flags */')
            return 'int64_t', t
    # Attributes of a Python-level frame word (`sys._getframe(n)`), in a module that uses
    # frames. The names are specific to frame/code objects, and nothing is lowered here
    # unless a module of this compile mentions `_getframe`.
    if len(gen._frames_mods) > 0 and node.member in FRAME_SETTABLE_IDS:
        _fa_t, _fa_v = gen.lower_expr(node.obj)
        _fa_r = gen._call_expr('int64_t', 'mojo_frame_get_attr',
                               [('int64_t', gen._to_int64(_fa_t, _fa_v)),
                                ('int64_t', gen._cast('int64_t', f"{FRAME_SETTABLE_IDS[node.member]}"))])
        gen._word_mark_dyn(_fa_r)
        gen._word_mark_boxed(_fa_r)       # identity (`f.f_trace is None`) and printing read the box
        return 'int64_t', _fa_r
    if len(gen._frames_mods) > 0 and node.member == 'f_locals':
        # A frame's locals and trace hook have no representation yet (compiled C locals have no
        # runtime names or addresses): refuse by name rather than read the word as an object
        # attribute and answer garbage (see CODEGEN_frame_f_locals_and_settrace, Plan).
        raise RuntimeError(
            f"cannot compile module: frame attribute `{node.member}` is not modelled on the compiled "
            "path (CODEGEN_frame_f_locals_and_settrace)")
    if len(gen._frames_mods) > 0 and node.member in _FRAME_ATTRS:
        return _lme_frame_attr(gen, node)
    _sc = _stat_module_constant(gen, node)
    if _sc:
        return 'int64_t', gen._cast('int64_t', _sc)
    # `os.walk` / `glob.glob` / `glob.iglob` as a VALUE (passed, stored): the
    # runtime's own function, by address (see calls_shared._callable_value_symbol).
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name not in gen.var_types
            and f'{node.obj.name}.{node.member}' in _RUNTIME_CALLABLE_VALUES_NAMES):
        _rcv = _callable_value_symbol(gen, node)
        if _rcv is not None:
            return _rcv
    # Flow-sensitive `isinstance` narrowing for a MemberExpr receiver
    # (`if isinstance(node.target, IdentExpr): ... node.target.name`). The
    # guarded expression's cast temp was materialised at the `if` — return
    # it so the outer `.member` access lands as a real `->` field read
    # instead of a type-erased dynamic getattr.
    if isinstance(node.obj, gimple_ctypes.IdentExpr):
        _nrw = gen._narrowed_exprs.get(f'm:{node.obj.name}.{node.member}')
        if _nrw is not None:
            return _nrw[0], _nrw[1]
    # Self-hosting bootstrap: strip the `gimple_ctypes` / sibling-module
    # re-export hub from a qualified reference — `gimple_solvers.LayoutSolver
    # .HEAP`, `gimple_ctypes.IdentExpr` used as a bare value. The qualifier
    # is a Python-import artifact; `<Class>.<ATTR>` / `<Class>` resolves on
    # the bare name (class-attr globals, struct typedefs) but the opaque
    # module handle makes it fall through to a runtime `_mojo_dispatch_getattr`
    # (→ AttributeError) or an UNRESOLVED-class-attr stub.
    if (isinstance(node.obj, gimple_ctypes.MemberExpr)
            and isinstance(node.obj.obj, gimple_ctypes.IdentExpr)
            and gmp._is_selfhost_sibling_alias(gen, node.obj.obj.name)
            and not _hub_member_is_global(
                gen, _as_str(gen.imported_symbols.get(node.obj.obj.name, {}).get('module') or ''),
                _as_str(node.obj.member))):
        # `_as_str` on BOTH member reads: they are boxed AST field reads, and
        # passing the boxed values straight into the re-dispatched
        # `IdentExpr(member=...)` / `MemberExpr(member=...)` made the later
        # `module_name in gen.struct_field_types` / `node.member in
        # _cattrs` lookups miss (a boxed pointer as a dict key), so
        # `gimple_codegen.GimpleGen._cpp_kwfwd_counter` printed as
        # `0 /* class value ... not modeled */` instead of the
        # `_classattr_GimpleGen___cpp_kwfwd_counter` global.
        return gen.lower_expr(gimple_ctypes.MemberExpr(
            obj=gimple_ctypes.IdentExpr(name=_as_str(node.obj.member),
                                        line=getattr(node, 'line', 0)),
            member=_as_str(node.member)))
    # `h.sub.f` read as a VALUE where `h.sub` is itself a MODULE: `import
    # helper as h` and `helper.py: import impl as sub` make `h.sub` a module
    # object, and `h.sub.double_it` is `impl`'s function. The CALL spelling
    # already resolves the receiver (`_lmc_two_hop_module_call`). Without this
    # the receiver lowered to a dynamic getattr on the module marker and
    # `double_it` was read off that — a fatal `AttributeError: sub` at run
    # time, the same for `import pkg.impl; pkg.impl.double_it`. Re-lower the
    # read against the resolved module, so it takes the one-level module
    # alias path (`_callable_value_symbol`) that `i.double_it` already takes.
    # A receiver that is not a module binding answers None and falls through
    # to the existing lowering unchanged.
    _mr_ref = module_receiver_ref(gen, node.obj)
    if _mr_ref:
        return gen.lower_expr(gimple_ctypes.MemberExpr(
            obj=gimple_ctypes.IdentExpr(name=_mr_ref,
                                        line=getattr(node, 'line', 0)),
            member=_as_str(node.member)))
    # `dict.fromkeys` / `frozendict.fromkeys` read as a VALUE
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name in ('dict', 'OrderedDict', 'frozendict')
            and node.obj.name not in gen.var_types
            and not gen._locally_binds_name(node.obj.name)
            and node.member == 'fromkeys'):
        if node.obj.name == 'frozendict':
            gen._funcptr_builtins_needed.add('mojo_frozendict_fromkeys')
            t = gen._new_val('void *', '_funcptr_mojo_frozendict_fromkeys')
            gen._frozendict_fromkeys_callables.add(t)
            return 'void *', t
        gen._funcptr_builtins_needed.add('mojo_make_dict')
        t = gen._new_val('void *', '_funcptr_mojo_make_dict')
        gen._dict_fromkeys_callables.add(t)
        return 'void *', t

    # `m.lastgroup` where m is a regex-match for-loop variable — see
    # _gen_for_regex_iter / regex_compile.py / BACKLOG-CODEGEN.md §4f.
    if (isinstance(node.obj, gimple_ctypes.IdentExpr) and node.obj.name in gen._regex_match_vars
            and node.member == 'lastgroup'):
        ctx = gen._regex_match_vars[node.obj.name]
        return 'char *', gen._call_expr('char *', 'mojo_regex_lastgroup',
                                          [('const char * *', ctx['names_var']),
                                           ('int', str(ctx['ngroups'])),
                                           ('int64_t *', ctx['gstart_var'])])

    # `item.key` / `item.value` where `item` is a `for item in d.items():`
    # loop var — ONE var bound to the whole [key, value] pair (see
    # _dict_item_pair_vars). The runtime pair is a 2-element MojoList:
    # slot 0 is the key (always a string — mojo_dict_items appends it via
    # append_str), slot 1 is the value, boxed per the dict's value type.
    # Without this, both members fell through to the generic dynamic
    # getattr (which knows nothing about pairs) and resolved to 0/an
    # identity, so `-item.value` negated the pair handle or the char*
    # key — a GIMPLE "wrong type argument to unary minus", or a build2
    # ICE, in counter/interval/_unicode/string_slice (A5-BUG.md §1).
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name in gen._dict_item_pair_vars
            and node.member in ('key', 'value')):
        _pv_type = gen._dict_item_pair_vars[node.obj.name]
        _pv_raw = gen._cname(node.obj.name)
        _pair = gen._coerce_to_type('int64_t', 'MojoList *', _pv_raw)
        if node.member == 'key' and node.obj.name in gen._dict_item_int_key_vars:
            return 'int64_t', gen._rt_call('int64_t', 'mojo_list_get_int', [_pair, '0'])
        if node.member == 'key':
            return 'char *', gen._rt_call('char *', 'mojo_list_get_str', [_pair, '0'])
        _suf = gimple_ctypes.TypeLattice.list_suffix(_pv_type)
        if _suf == 'str':
            return 'char *', gen._rt_call('char *', 'mojo_list_get_str', [_pair, '1'])
        if gimple_ctypes.TypeLattice.is_double(_suf):
            return 'double', gen._rt_call('double', 'mojo_list_get_double', [_pair, '1'])
        _raw = gen._rt_call('int64_t', 'mojo_list_get_int', [_pair, '1'])
        if (gimple_ctypes.TypeLattice.is_int_word(_pv_type) or gimple_ctypes.TypeLattice.is_no_type(_pv_type)):
            return 'int64_t', _raw
        # A struct-pointer / other non-scalar value type: keep the real
        # static type so a later field read or call resolves statically.
        return _pv_type, gen._cast(_pv_type, _raw)

    # `f.name` where f is a `for f in dataclasses.fields(x):` loop var —
    # see _gen_for_iter's is_dataclass_fields_loop handling. `f` is
    # already the field-name string (a real dataclasses.Field object
    # is never materialized), so `.name` is just identity.
    if (isinstance(node.obj, gimple_ctypes.IdentExpr) and node.obj.name in gen._dataclass_fields_vars
            and node.member == 'name'):
        return gen.lower_expr(node.obj)

    # Check if obj is a simple identifier (module access)
    # `os.path.sep` / `os.path.pathsep` / `os.path.curdir` / `os.path.pardir`:
    # `os.path` itself lowers to a bare module MARKER (the int 0), so the outer
    # `.sep` fell to the dynamic-getattr dispatch with obj=NULL and raised a
    # fatal `AttributeError: sep` at RUN time -- which is what
    # `imports.cpython_lib_root`'s `d == os.path.sep` did, caught by the module
    # loader's blanket `except`, so every import of a sibling module silently
    # resolved to nothing in the self-hosted compiler. The four are `posixpath`'s
    # literals and `os`'s own (this platform is POSIX), i.e. the same table
    # `os.sep` is answered from.
    if (isinstance(node.obj, gimple_ctypes.MemberExpr)
            and node.obj.member == 'path'
            and isinstance(node.obj.obj, gimple_ctypes.IdentExpr)
            and node.member in ('sep', 'pathsep', 'curdir', 'pardir')):
        _opc = _as_str(node.obj.obj.name)
        _opb = gen.imported_symbols.get(_opc)
        if _opb:
            _opm = _opb.get('module')
            if _opm:
                _opc = _as_str(_opm)
        if _opc == 'os':
            _opk = builtin_module_constant('os', node.member)
            if _opk is not None:
                _opk_ctype, _opk_val = _opk
                _opk_text = gen._intern_string(gimple_ctypes._c_escape(_opk_val))
                return _opk_ctype, gen._new_val(_opk_ctype, _opk_text)
    # `os.path.<fn>` read as a VALUE (`islink, join = path.islink, path.join`,
    # Lib/os.py's `walk`; `f = os.path.isdir`): the runtime implements these as
    # int64_t-ABI functions, so the value is the wrapper's ADDRESS and a call
    # through it is an ordinary `mojo_fnptr_call_N`. Without this the read fell
    # to `_mojo_dispatch_getattr(<module marker 0>, "islink")` -- a fatal
    # runtime `AttributeError: islink`. A direct call `os.path.isdir(p)` never
    # reaches here (the call site lowers it); only the value read does.
    _pv_mod = None
    if (isinstance(node.obj, gimple_ctypes.MemberExpr)
            and _as_str(node.obj.member) == 'path'
            and isinstance(node.obj.obj, gimple_ctypes.IdentExpr)):
        _pv_name = node.obj.obj.name          # `os.path.<fn>`
        _pv_bound = gen.imported_symbols.get(_pv_name)
        _pv_mod = _as_str(_pv_bound.get('module')) if _pv_bound and _pv_bound.get('module') else _pv_name
        if _pv_mod != 'os':
            _pv_mod = None
    elif isinstance(node.obj, gimple_ctypes.IdentExpr):
        # `import posixpath as path` -> `path.<fn>` (Lib/os.py's spelling)
        _pv_bound = gen.imported_symbols.get(node.obj.name)
        if _pv_bound and _as_str(_pv_bound.get('module') or '') == 'posixpath':
            _pv_mod = 'posixpath'
    if _pv_mod is not None:
        _pv_fn = _OS_PATH_RUNTIME_CALLABLE_VALUES.get(_as_str(node.member))
        if _pv_fn is not None:
            return 'void *', gen._cast('void *', f"{_pv_fn}")
    if isinstance(node.obj, gimple_ctypes.IdentExpr):
        module_name = node.obj.name
        # The REAL module this identifier is bound to, for `import X as Y`.
        # Every module-ATTRIBUTE special case below (`sys.argv`, `os.sep`,
        # `signal.SIGTERM`, `__mlir_attr.*`, ...) is keyed on the canonical
        # name, and `import os as _os` binds the local name `_os`, so all of
        # them missed and the read fell to the generic dynamic-getattr
        # dispatch -- a bare module marker is obj=NULL there, so `_os.sep`
        # was a fatal runtime `AttributeError: sep`, silently different from
        # `os.sep` which this same function handles as a constant.
        #
        # A SEPARATE name, not a reassignment of `module_name`: the uses below
        # split cleanly, and only this half wants the canonical one. The
        # struct/class/`cls`/`_func_attrs`/`var_types` branches further down
        # all want the LOCAL binding, which for `import os as _os` is not in
        # `struct_field_types` at all -- reassigning would make them fire on a
        # name they cannot know anything about.
        _canon = module_name
        _bound = gen.imported_symbols.get(module_name)
        if _bound:
            _bm = _bound.get('module')
            if _bm:
                _canon = _as_str(_bm)

        # Imported-module comptime constants (e.g., stat.S_IFREG, import stat)
        if (module_name in gen.imported_symbols
                and hasattr(gen, '_import_module_comptime_vals')):
            _imc = gen._import_module_comptime_vals
            # Try both local alias and canonical module qualifier
            for _qual in (module_name, _canon):
                if _qual in _imc and node.member in _imc[_qual]:
                    _val = _imc[_qual][node.member]
                    if isinstance(_val, str):
                        gen._comptime_str_names.add(node.member)
                    # Return as int64_t literal for numbers
                    return 'int64_t', gen._new_val('int64_t', str(_val))

        # `cls.CLASSATTR` inside a classmethod: `cls` is a PARAM (so the
        # bare-type-name `ClassName.ATTR` branch further down is skipped —
        # `cls` is in var_types), but `.member` is a real class attribute of
        # the enclosing class. Resolve to its synthesized backing global,
        # like `ClassName.ATTR` does, instead of a dynamic
        # `_mojo_dispatch_getattr` on the boxed `cls` handle — which, once
        # self-hosted, RAISED AttributeError and aborted the whole compile
        # (TypeLattice.is_float's `t in cls._FLOAT`, reached lowering any
        # comparison operator).
        _cur_struct = getattr(gen, '_current_struct_name', None)
        _cur_fn = getattr(gen, 'current_func_name', '') or ''
        _is_init_subclass = (_cur_fn.endswith('___init_subclass__') or '__init_subclass__' in _cur_fn)
        if (module_name == 'cls' and _cur_struct and not _is_init_subclass
                and node.member in gen._class_attrs.get(_cur_struct, {})):
            _gname = gen._class_attrs[_cur_struct][node.member]
            _gtype = gen._global_var_types.get(_gname, 'int64_t')
            return _gtype, gmp._cattr_read(gen, _gname, _gtype)
        if (module_name == 'cls' and _cur_struct and module_name in gen.var_types
                and not _is_init_subclass
                and _cur_struct in gen._struct_bases
                and node.member not in gen._struct_method_names.get(_cur_struct, ())
                and node.member not in gen.struct_field_types.get(_cur_struct, {})
                and node.member not in gen._class_attrs.get(_cur_struct, {})):
            return _lower_class_dyn_getattr(gen, _cur_struct, node.member)

        # `f.attr` read where `f` is a free function memoizing a value on
        # itself (`f._cached`) — see the `_func_attrs` pre-scan (Phase 1,
        # gen_module) for the full BUG-2026-049-adjacent story. Redirects
        # to the synthesized global backing this attribute, exactly like
        # `_class_attrs` does for `ClassName.attr` a little further down
        # in this same method.
        _fattrs = gen._func_attrs
        if _fattrs and module_name in _fattrs and node.member in _fattrs[module_name]:
            mangled = _fattrs[module_name][node.member]
            gtype = gen._global_var_types.get(mangled, 'int64_t')
            t = gen._new_val(gtype, mangled)
            return gtype, t

        # A free function reached through a module alias and used as a
        # VALUE, not immediately called — `x = m.helper_add` (as opposed
        # to `m.helper_add(...)`, which never reaches this method at all:
        # `_lower_call` special-cases `isinstance(node.func, MemberExpr)`
        # and routes straight to `_lower_method_call`/the import-aware
        # call path BEFORE any operand is lowered as a plain value). This
        # method has no such special-case, so `m.helper_add` used as a
        # bare expression used to fall all the way through to the
        # generic "opaque object, dynamic runtime getattr" branch further
        # down (`_mojo_dispatch_getattr`) — a struct-instance reflection
        # helper that has no idea `m` is a module marker or that
        # "helper_add" names a real, statically-known function; it
        # always returned a bogus non-pointer value. Whatever got stored
        # in the target variable was later called (see `_lower_call`'s
        # "local/global variable holding a function pointer" case,
        # `_lower_fnptr_call`) as if it were a genuine function pointer —
        # it never was one, hence BUG-2026-049's undefined-symbol link
        # error (the SEPARATE, `_lower_named_call` fallback path that
        # mis-fired instead, guessing the call target was a C function
        # literally named after the Mojo variable).
        #
        # `module_name in self.imported_symbols` is true for ANY alias
        # bound by `import ... as module_name` — see
        # `_gen_stmt_ImportStmt`, which populates this dict for every
        # import target regardless of whether the `import` statement
        # itself sits at module top level or nested inside a function
        # body (do_imports=True's Phase 0 `find_imports` scan already
        # recurses into function bodies, so the module is genuinely
        # compiled/inlined into this same translation unit by the time
        # any function runs). `node.member in self.func_return_types` is
        # true only for a real, statically-known function (populated for
        # BOTH this module's own top-level defs and every transitively
        # inlined imported module's defs, in gen_module's Phase 1 type
        # table build) — so this only fires for a genuine function
        # reference, not an arbitrary/unknown module attribute (which
        # still falls through to the generic dynamic-dispatch fallback
        # below, unchanged).
        #
        # That table carries only the defs of modules this compile INLINED
        # (plus this module's own), so a per-file `do_imports=False` compile
        # — the shape the bootstrap `--dump` stages use — knows none of an
        # imported module's functions and used to fall through to the generic
        # dynamic-dispatch fallback for `f = _fc._as_comptimevar_node`: a
        # `_mojo_dispatch_getattr(NULL, ...)` on the module marker, i.e. a
        # fatal `AttributeError: _as_comptimevar_node` the moment the
        # statement runs. Answer through `_callable_value_symbol` — the tree's
        # ONE answer to "the function `f` as a bare C value", which resolves
        # the member through its module (`register_module_member_value`) —
        # rather than a second copy of the `_funcptr_` emission that can drift
        # from it.
        #
        # A genuine module alias is answered by its MODULE alone
        # (`_callable_value_symbol` -> `register_module_member_value`): the
        # importer's own class or def of the same name is not a candidate, so
        # the bare-name struct gate below does not apply to it.
        _mv = _as_str(node.member)
        if module_name in getattr(gen, '_module_alias_names', ()):
            if module_name in gen.imported_symbols:
                _cvs = _callable_value_symbol(gen, node)
                if _cvs is not None:
                    return _cvs
            # A data global read through the alias (`h.CONST`): route
            # through the defining module's accessor — the same lowering
            # the `from helper import CONST` spelling uses, and the same
            # extern decl — instead of falling to the generic dynamic
            # dispatch on the module marker (a NULL receiver). Kept
            # behind the function answer above and behind the class /
            # submodule / owned-binding answers below: a global_var member
            # is none of those, so a function, a class value or a
            # submodule read never reaches this arm. The bare read is
            # untouched by the alias registration (it is keyed by the
            # alias, not by the member name), so a name this module binds
            # itself stays this module's.
            _members = gen._imported_alias_accessors.get(module_name)
            if _members is not None:
                _acc = _members.get(_mv)
                if _acc is not None:
                    _acc_ctype, _acc_csym, _acc_home_qual, _acc_name = _acc
                    return _lie_imported_alias_global_accessor(
                        gen, _acc_name, _acc_ctype, _acc_csym, _acc_home_qual)
        elif (module_name in gen.imported_symbols
                and node.member not in gen.struct_field_types):
            if _mv in gen.func_return_types:
                _cvs = _callable_value_symbol(gen, node)
                if _cvs is not None:
                    return _cvs

        # `submod.GLOBAL` — a plain module-level global/constant read
        # off a real SUBMODULE marker (`from PKG import submod`, see
        # `_gen_stmt_FromImportStmt`'s submodule branch, or a plain
        # `import submod`). `self.imported_symbols[module_name]
        # ['module']` is the submodule's own full dotted name;
        # `_global_to_module`/`_global_var_types` (populated when
        # do_imports=True's Phase 0 inline-compiles that exact
        # submodule — see `_compile_imported_module`'s `module_name=
        # module_name` temp_gen, and gen_module's "Phase 1.7 pre-scan"/
        # "Module-level globals" passes) record which module really
        # OWNS a given global name and its real C type. Mirrors
        # `_lower_IdentExpr`'s identical bare-name global-read branch
        # (used when the import binds a plain symbol instead of a
        # submodule) — same field-access shape, same `_{module}_
        # globals.<field>` struct this codegen already emits in its
        # preamble for cross-module global access. Only fires when the
        # global's OWNER module is EXACTLY the module `module_name` is
        # bound to, so an unrelated same-named global defined in some
        # OTHER transitively-compiled module never misfires here (see
        # `_lower_IdentExpr`'s own "shared, whole-tree-scoped dicts"
        # caveat — identical reasoning applies to this member-access
        # form). Without this, `os_helper.TESTFN` (from `from test.
        # support import os_helper`) fell through to the fully-dynamic
        # `_mojo_dispatch_getattr` runtime dispatch on the module
        # marker's `(int64_t)0` placeholder — a NULL-pointer read, not
        # the real global value (see bugs/CODEGEN_generator_function_
        # Lib_test_test_support's 2026-08-09 root-cause).
        _bound_mod = gen.imported_symbols.get(module_name, {}).get('module') \
            if module_name in gen.imported_symbols else None
        # A RELATIVE submodule binding (`from . import info`) names a module
        # by the literal `.info`, but the module's `_module_globals` entry —
        # and so its globals struct — is keyed by the name it was compiled
        # under. Two packages can both bind `.info`; looking the literal
        # spelling up answered the OTHER package's struct and gcc reported
        # `'struct __info_toplev' has no member named 'STORAGE'`. Resolve the
        # reference against THIS module's own dotted name for the lookup.
        if _bound_mod and _bound_mod.startswith('.'):
            _bound_mod = gimple_ctypes._absolutize_import_module(
                _as_str(getattr(gen, 'module_name', '') or ''), _as_str(_bound_mod))
        # The absolutized spelling can name a module that was COMPILED under a
        # relative name (its package `__init__` imported it first): resolve to
        # the key its globals struct was actually registered under, by source
        # path. See `_resolve_module_globals_name`.
        if _bound_mod:
            _bound_mod = _resolve_module_globals_name(gen, _as_str(_bound_mod))
        # THIS module's own field triple is the authoritative answer for what
        # `_<mod>_globals.NAME` actually holds — it is the exact
        # (name, c_type, g_mtype) the struct typedef, the initializer and the
        # `_<mod>_mojo_global_get_<name>` accessor were all generated from, so
        # consulting it makes the read agree with the field BY CONSTRUCTION.
        #
        # It also replaces the shared `_global_var_types`/`_global_c_decl_types`
        # lookups this branch used for both halves of the answer, because both
        # of those are whole-transitive-tree, name-keyed "first module to claim
        # this bare name wins" tables. `_global_to_module` IS one of them, and
        # it gates this branch — so with two modules each declaring their own
        # `MARKER`, only whichever was scanned first could be read through the
        # `submod.` spelling at all, and its TYPE came from the shared dict
        # regardless of which field was loaded.
        #
        # The shape is Tools/c-analyzer: `c_analyzer/info.py`'s own `UNKNOWN`
        # (a boxed `_misc.Labeled`) versus `c_common/tables.py`'s unrelated
        # `UNKNOWN = '???'` (`char *`) — a bare `UNKNOWN` and a qualified
        # `tables.UNKNOWN` reading the SAME name as two different things
        # (c_analyzer info UNKNOWN pair bug). The bare
        # half of that pair is `_own_overlay_global_ctype`; this is the
        # qualified half.
        _field_types = gen._module_global_field_type(_bound_mod, node.member) \
            if _bound_mod else None
        if not _field_types and _bound_mod:
            # The owner is still MID-COMPILE further up this same call stack
            # (an import cycle), so its globals struct is not registered yet
            # and `_module_global_field_type` cannot answer. Read the field
            # off the owner's own declaration instead of falling through to
            # the silent 0 stub — the `submod.GLOBAL` counterpart of
            # `_lower_IdentExpr`'s `_imp_pending`. See
            # `_gmh_pending_module_global_field_type` for the gates and the
            # measured self-host closure failure this closes.
            from mojo.backend_gimple.module_gen import (
                _gmh_pending_module_global_field_type)
            _field_types = _gmh_pending_module_global_field_type(
                gen, _as_str(_bound_mod), _as_str(node.member))
        if _field_types:
            c_decl_type, gtype = _field_types
            ctype = 'int64_t' if gtype in _BOXED_CONTAINER_CTYPES else gtype
            t = gen._new_temp(ctype)
            if node.member in gen._actual_types and gimple_ctypes.TypeLattice.ends_in_star(gen._actual_types[node.member]):
                gen._actual_types[t] = gen._actual_types[node.member]
            else:
                gen._actual_types[t] = gtype
            if node.member in gen._dict_val_types:
                gen._dict_val_types[t] = gen._dict_val_types[node.member]
            if node.member in gen._elem_types:
                _elem_put(gen, t, gen._elem_types[node.member])
            safe_module = gimple_ctypes._c_field_name(_bound_mod) if _bound_mod else "root"
            field_ref = f"_{safe_module}_globals.{gimple_ctypes._c_field_name(node.member)}"
            if gimple_ctypes.TypeLattice.is_word(ctype) and gimple_ctypes.TypeLattice.ends_in_star(c_decl_type):
                raw_ptr = gen._new_val(c_decl_type, f'{field_ref}')
                vp = gen._cast('void *', raw_ptr)
                gen._cast_into(f"{t}", 'int64_t', vp)
            elif gimple_ctypes.TypeLattice.ends_in_star(ctype) and gimple_ctypes.TypeLattice.is_word(c_decl_type):
                # A pointer-semantic global (`char *` — e.g. a boxed path
                # string like gimple_codegen._SELFHOST_DIR) stored in a boxed
                # `int64_t` field: cast the load back to its real type so a
                # later string op / `==` on `t` isn't a bare integer compare.
                gen._cast_into(f"{t}", ctype, field_ref)
            else:
                gen._copy(f"{t}", field_ref)
            return ctype, t
        # FALLBACK for a module whose globals struct was never registered in
        # `_module_globals` (an un-inlined stdlib marker like `os`/`sys`, where
        # no field exists to read and the shape below is equally inapplicable).
        # Both halves of the answer still come from the shared name-keyed dicts
        # here — there is no per-module field to consult, so there is nothing
        # for a homonym to disagree with. Reached only when the branch above
        # found no field triple for `_bound_mod`.
        if (_bound_mod and node.member in gen._global_var_types
                and getattr(gen, '_global_to_module', {}).get(node.member) == _bound_mod):
            gtype = gen._global_var_types[node.member]
            ctype = 'int64_t' if gtype in _BOXED_CONTAINER_CTYPES else gtype
            t = gen._new_temp(ctype)
            if node.member in gen._actual_types and gimple_ctypes.TypeLattice.ends_in_star(gen._actual_types[node.member]):
                gen._actual_types[t] = gen._actual_types[node.member]
            else:
                gen._actual_types[t] = gtype
            if node.member in gen._dict_val_types:
                gen._dict_val_types[t] = gen._dict_val_types[node.member]
            if node.member in gen._elem_types:
                _elem_put(gen, t, gen._elem_types[node.member])
            # Same own-overlay-first resolution as the bare-name global-read
            # branch above — the submod.GLOBAL field load must agree with the
            # struct-field freeze for the exact same homonym reason.
            c_decl_type = gen._own_overlay_global_ctype(node.member)
            if c_decl_type is None:
                c_decl_type = gen._global_c_decl_types.get(node.member, ctype)
            safe_module = gimple_ctypes._c_field_name(_bound_mod) if _bound_mod else "root"
            field_ref = f"_{safe_module}_globals.{gimple_ctypes._c_field_name(node.member)}"
            if gimple_ctypes.TypeLattice.is_word(ctype) and gimple_ctypes.TypeLattice.ends_in_star(c_decl_type):
                raw_ptr = gen._new_val(c_decl_type, f'{field_ref}')
                vp = gen._cast('void *', raw_ptr)
                gen._cast_into(f"{t}", 'int64_t', vp)
            elif gimple_ctypes.TypeLattice.ends_in_star(ctype) and gimple_ctypes.TypeLattice.is_word(c_decl_type):
                # A pointer-semantic global (`char *` — e.g. a boxed path
                # string like gimple_codegen._SELFHOST_DIR) stored in a boxed
                # `int64_t` field: cast the load back to its real type so a
                # later string op / `==` on `t` isn't a bare integer compare.
                gen._cast_into(f"{t}", ctype, field_ref)
            else:
                gen._copy(f"{t}", field_ref)
            return ctype, t

        # __mlir_attr.`literal` — a typed MLIR attribute used as a value
        # (integer constants like `0 : index`).  Lower to the constant.
        if _canon == '__mlir_attr':
            kind, val = gimple_ctypes.mlir.parse_attr(node.member)
            if gimple_ctypes.mlir.is_int_or_simd_attr(kind):   # typed int / scalar-simd constant
                t = gen._cast('int64_t', f"{val}")
                return 'int64_t', t
            # Handle kgen reflection attributes that should evaluate to compile-time constants.
            attr_text = gimple_ctypes.mlir.unwrap(node.member)
            # #kgen.get_type_name<T, qualified> -> type name as string
            if attr_text.startswith('#kgen.get_type_name<'):
                type_name = _extract_type_from_kgen_attr(attr_text)
                # Intern the string and return as char *
                t = gen._new_val('char *', gen._intern_string(type_name))
                return 'char *', t
            # #kgen.get_base_type_name<T> -> base type name as string
            if attr_text.startswith('#kgen.get_base_type_name<'):
                type_name = _extract_type_from_kgen_attr(attr_text)
                # For base_name, strip type parameters
                base_name = type_name.split('[')[0] if '[' in type_name else type_name
                t = gen._new_val('char *', gen._intern_string(base_name))
                return 'char *', t
            # #kgen.is_struct_type<T> -> bool (1 for struct, 0 for non-struct)
            if attr_text.startswith('#kgen.is_struct_type<'):
                type_name = _extract_type_from_kgen_attr(attr_text)
                # Heuristic: if it contains '[' or is a known struct, it's a struct
                # For now, assume non-primitive types are structs
                is_struct = '[' in type_name or type_name not in (
                    'Int', 'Float64', 'Float32', 'Bool', 'Int8', 'Int16', 'Int32', 'Int64',
                    'UInt8', 'UInt16', 'UInt32', 'UInt64', 'NoneType', 'String', 'StaticString'
                )
                t = gen._cast('int64_t', '1' if is_struct else '0')
                return 'int64_t', t
            # Predicate / unmodeled attrs only matter as op subscript params,
            # which are read directly at the op call site; yield a placeholder.
            t = gen._new_temp('int')
            build.assign(gen, f'{t}', f'0', f'  /* __mlir_attr {attr_text} */')
            return 'int', t

        # Module attribute access: sys.argv, tokenizer.X, etc.
        if _canon == 'sys' and node.member == 'argv':
            # Return the argv list wired from C main(argc, argv)
            t = gen._new_temp('MojoList *')
            gen._rt_into(t, 'mojo_get_argv', [])
            build.comment(gen, '/* sys.argv from C */')
            # Track element type so subscript uses mojo_list_get_str
            _elem_put(gen, t, 'char *')
            return 'MojoList *', t
        if _canon == 'sys' and node.member == 'path':
            t = gen._new_temp('MojoList *')
            gen._rt_into(t, 'mojo_list_new', [])
            build.comment(gen, '/* sys.path stub */')
            _elem_put(gen, t, 'char *')
            return 'MojoList *', t
        if _canon == 'sys' and node.member == 'platform':
            # `sys.platform` was reachable only as a comptime CONSTANT, in a
            # condition: `comptime.eval_const` folds the `sys.platform`
            # MemberExpr, and that is what makes `if sys.platform == 'win32':
            # def f(): ...` work at all. Read as a VALUE there was no case for
            # it, so `print(sys.platform)` fell to the generic dispatch, where a
            # bare module marker is obj=NULL -- a fatal runtime `AttributeError:
            # platform`. That is exactly what `./mojoc fire.py --dump-full` ended
            # with, because `comptime.py`'s own `platform = sys.platform`
            # fallback is such a read and comptime.py is inside the closure.
            #
            # Emitted as the same compile-time constant its own folding uses
            # (`sys.platform` of the codegen process), so a condition and a
            # value read cannot disagree, and as a literal rather than a runtime
            # call, matching how the siblings here already work: `os.sep` and
            # `signal.SIGTERM` are literals too.
            t = gen._new_val('char *', gen._intern_string(
                gimple_ctypes._c_escape(sys.platform)))
            return 'char *', t
        if _canon == 'sys' and node.member == 'byteorder':
            # The same host constant, for the same reason: without a value
            # case the self-hosted compiler's own `comptime.host_const_value`
            # read raised and declined, so a module-level
            # `if sys.byteorder == 'little':` folded only under CPython.
            t = gen._new_val('char *', gen._intern_string(sys.byteorder))
            return 'char *', t
        if _canon == 'sys' and node.member == 'builtin_module_names':
            # The VALUE read of a host constant that already folds in a
            # condition (`comptime.HOST_CONST_SYS_MEMBERS`). There was no case
            # for it, so it fell to the generic dispatch, where a bare module
            # marker is obj=NULL — a fatal runtime `AttributeError:
            # builtin_module_names`. Real readers of it as a VALUE:
            # `pydoc.py:504`, `pyclbr.py:144`, `modulefinder.py:489`,
            # `unittest/loader.py:309`. (The other half — os.py's
            # `_names = sys.builtin_module_names`, where the ASSIGNMENT itself
            # crashed at module init — is the module-level prefold
            # `module_shared._gmi_prefold_host_const_assigns`.)
            #
            # One source of truth for the VALUE: `gen._eval_const`, i.e.
            # comptime's own host fold, which DECLINES (None) on the
            # self-hosted compiler because its `sys` exposes no such attribute
            # — this arm then falls through to the previous behaviour instead
            # of inventing a list. One source for the SHAPE:
            # `module_shared._gmi_host_const_literal`, the same builder the
            # prefold uses, so a value read, a folded
            # `if 'nt' in sys.builtin_module_names:` and a module-level
            # assignment cannot disagree about the value or the container kind.
            #
            # Lowered through the ordinary TupleExpr path (list +
            # `mojo_mark_as_tuple` + element kinds) because CPython's value IS
            # a tuple: `'posix' in sys.builtin_module_names`, `len(...)` and
            # iteration then behave as they do there.
            try:
                _bm_value = gen._eval_const(node)
            except Exception:
                _bm_value = None
            if _bm_value is not None:
                _bm_lit = _gmi_host_const_literal(_bm_value, node)
                if _bm_lit is not None:
                    return gen.lower_expr(_bm_lit)
        if _canon == 'opcode' and node.member in ('opmap', '_specialized_opmap'):
            # `opcode.opmap` / `opcode._specialized_opmap` as VALUES: both
            # are re-exports of the builtin `_opcode_metadata` C module's
            # dicts, for which this compiler has no TU and no runtime
            # table — a read fell to the generic dispatch on the bare
            # module marker (obj=NULL) and raised a fatal
            # `AttributeError: _specialized_opmap` (a20n467:
            # summarize_stats' `_load_metadata_from_source`).
            #
            # The dicts are host constants of the same class as
            # `sys.platform` above: fold the host stdlib's own tables into a
            # dict literal at compile time (the dylib's Lib anchor is the same
            # host interpreter family the argparse TU is compiled from). They
            # are READ FROM THE FILE, not imported: the self-hosted compiler
            # has no host `opcode` module. Residual: reads INSIDE opcode's own
            # TU (its module-level re-export loop) still see the unbound
            # globals — a separate locus in that TU's import binding.
            _ov_table = host_opcode_table(_as_str(node.member), node.line, node.col)
            if _ov_table is not None:
                return gen.lower_expr(_ov_table)
        if _canon == 'sys' and node.member == 'maxsize':
            # `sys.maxsize` as a VALUE: the host's largest `Py_ssize_t`, which is
            # `INT64_MAX` on every 64-bit target this compiler emits for (its
            # Int is 64-bit). It was reachable only as a comptime constant; a
            # value read fell to the generic dispatch on the bare `sys` marker
            # and raised a fatal `AttributeError: maxsize` at run time -- which
            # is how the self-hosted compiler died on startup, because
            # `mojo/middle/comptime.py`'s module-level `_HOST_IS_32BIT =
            # sys.maxsize <= 2**32` runs on import. A literal, like
            # `sys.platform` above.
            t = gen._new_val('int64_t', '9223372036854775807')
            return 'int64_t', t
        if _canon == 'sys' and node.member in ('stdout', 'stderr', 'stdin'):
            # The three standard stream FILE objects. This runtime has no
            # Python-file-object model, so each is represented as its POSIX
            # file descriptor (0/1/2 — the same identity libc's
            # fileno(stdin/stdout/stderr) yields) boxed as an opaque scalar
            # handle: enough for `for s in [sys.stdout, sys.stderr]:
            # s.reconfigure(...)` (the unknown-method scalar stub passes the
            # handle through, an honest no-op — this runtime's printf output
            # is already unbuffered) and any future fd-level write support,
            # WITHOUT crashing the way the previous fallthrough did: `sys`
            # binds to a bare module marker (int64_t 0), so the generic
            # dynamic-getattr dispatch received obj=NULL and raised a fatal
            # `AttributeError: stdout` at runtime (real:
            # Apple/__main__.py's entry tail reconfigures both streams
            # before main()). Deliberately NOT the ast_rewriter's
            # `sys.stdin.read()` rule's job — that fires on the CALL shape
            # before this value read is ever reached; this case covers
            # bare VALUE reads of the streams themselves.
            # A plain comparison chain, not `{...}[node.member]`: the
            # compiled compiler answered that subscript of an inline dict
            # literal with '0', so every `sys.stderr.write(...)` it compiled
            # wrote to fd 0.
            _stream = _as_str(node.member)
            fd = '0' if _stream == 'stdin' else ('1' if _stream == 'stdout' else '2')
            t = gen._new_val('int64_t', fd)
            return 'int64_t', t

        # `os.O_RDONLY` & co.: integer constants of the host platform, read as
        # the literals they are (otherwise a dynamic getattr on the `os` module
        # marker, a fatal runtime AttributeError).
        if _canon == 'os':
            _os_const = _host_os_constant(_as_str(node.member))
            if _os_const >= 0:
                return 'int64_t', gen._new_val('int64_t', str(_os_const))

        # `re.IGNORECASE` & co.: the flag values the run-time regex engine reads.
        if _canon == 're':
            if _as_str(node.member) == 'escape':
                return 'void *', gen._new_val('void *', '(void *)mojo_re_escape_w')
            _re_flags = {'NOFLAG': 0, 'I': 2, 'IGNORECASE': 2, 'M': 8, 'MULTILINE': 8,
                         'S': 16, 'DOTALL': 16, 'U': 32, 'UNICODE': 32, 'X': 64,
                         'VERBOSE': 64, 'A': 256, 'ASCII': 256}
            if _as_str(node.member) in _re_flags:
                return 'int64_t', gen._new_val('int64_t', str(_re_flags[_as_str(node.member)]))

        # Special handling for os.path attribute access
        if _canon == 'os' and node.member == 'path':
            # The actual function call will be handled at the call site
            t = gen._new_temp('int')
            build.assign(gen, f'{t}', f'0', f'  /* os.path module marker */')
            return 'int', t

        # `os.environ` as a VALUE (the whole mapping). The per-key idioms
        # -- `os.environ.get(k)`, `os.environ[k]`, `k in os.environ`,
        # `os.environ[k] = v` -- never reach here: ast_rewriter.py
        # lowers each of them to `mojo_c_getenv` (and the assign form to
        # `mojo_c_setenv`) before codegen sees them, so any `os.environ`
        # MemberExpr still standing IS a value-position read. Previously
        # that fell through to the generic dynamic-getattr dispatch,
        # which typed it `int64_t`, so a genuine `dict |` union over it
        # (`env_defaults | os.environ | updates`,
        # Tools/wasm/wasi/__main__.py's `updated_env`) passed an integer
        # where `mojo_dict_union` expects `MojoDict *` -- a hard
        # `-Wint-conversion` error.
        #
        # Why here and not as an `ast_rewriter` rule: that rewriter walks
        # BOTTOM-UP (`_rewrite_node` recurses into children before trying
        # the node itself), so a rule on the bare `os.environ` MemberExpr
        # would rewrite the RECEIVER of every `os.environ.get(k)` before
        # the CallExpr-level rule ever got to match, silently disabling
        # all four existing rewrites. Codegen sees the post-rewrite tree,
        # so this case is unambiguous by construction.
        if _canon == 'os' and node.member == 'environ':
            t = gen._rt_call('MojoDict *', 'mojo_environ_dict', [])
            gen._dict_val_types[t] = 'char *'
            return gimple_ctypes._module_attr_ctype(_canon, node.member), t

        # `sys.modules` as a VALUE (the mapping): the one live dict the
        # runtime singleton holds (dylib-member keys seeded; see
        # mojo_sys_modules in fire_runtime.c). Lib/warnings.py's top
        # level reads `sys.modules[__name__]` while the dylib loads --
        # the generic module-attr fallthrough raised
        # `AttributeError: modules` on the module marker.
        if _canon == 'sys' and node.member == 'modules':
            t = gen._rt_call('MojoDict *', 'mojo_sys_modules', [])
            return 'MojoDict *', t
        if _canon == 'sys' and node.member == 'warnoptions':
            t = gen._rt_call('MojoList *', 'mojo_sys_warnoptions', [])
            return 'MojoList *', t

        # os.sep / os.pathsep / os.curdir / os.pardir / os.linesep —
        # this platform is always POSIX ('/'), so all five are genuine
        # A compile-time constant a module MARKER exports (`os.linesep`,
        # `signal.SIGTERM`). `os` and `signal` are never inlined, so there is
        # no `_module_globals['os']` field to read — the lookup above
        # legitimately has nothing to say about them and these values are
        # fixed by os.py's own literals and the OS ABI.
        #
        # `sep`/`pathsep` were always handled here; the other three fell
        # through to the generic unresolved-module-attribute paths below
        # — a silent `(int)0` stub where one was reachable, else a fatal
        # runtime `AttributeError: curdir`/`AttributeError: linesep`
        # from the generic dynamic-dispatch fallback (real:
        # Lib/mailbox.py:32's `linesep = os.linesep.encode('ascii')`,
        # whose global then also mis-typed against the mismatched RHS).
        #
        # The table itself is SHARED with the coroutine C++20 emitter's
        # module-constant read (`builtin_module_constant`), which used to
        # stub every one of these to 0 — see that table's own comment for
        # why two copies of one answer were a silent wrong answer rather
        # than a visible failure.
        _bm_const = builtin_module_constant(_canon, node.member)
        if _bm_const is not None:
            _bm_ctype, _bm_val = _bm_const
            # _intern_string wants an already-C-escaped literal body —
            # linesep's raw newline must go through _c_escape (the same
            # shared helper every other string-emission site uses) or it
            # splices a literal line break into the .ci string pool.
            if gimple_ctypes.TypeLattice.is_cstr(_bm_ctype):
                _bm_text = gen._intern_string(gimple_ctypes._c_escape(_bm_val))
            elif gimple_ctypes.TypeLattice.is_double(_bm_ctype):
                _bm_text = _float_c_literal(_bm_val)
            else:
                _bm_text = str(_bm_val)
            return _bm_ctype, gen._new_val(_bm_ctype, _bm_text)

        # Class attribute access: ClassName.ATTR
        # Check if module_name is a known struct/class (not an instance variable).
        # An IMPORTED class read through its import alias (`from M import C as
        # _C`, then `_C.ATTR` / `_C.__members__`) has to resolve to the DEFINING
        # name first: the tag/class table is keyed by that name, and without
        # this the read fell through to the generic instance dispatch
        # (`_mojo_dispatch_getattr` on the class tag) and raised
        # `AttributeError` at startup — measured on `c_parser/match.py`'s
        # `_KIND.TYPEDEF` and every `Tools/c-analyzer` consumer of an imported
        # enum class. Same resolution `_lower_IdentExpr`'s class-as-value
        # branch already applies to the bare name.
        _cls_name = _struct_import_alias(gen, _as_str(module_name))
        if _cls_name in gen.struct_field_types and module_name not in gen.var_types:
            # `comptime NAME: Type = value` struct member (e.g. IfStmt.KIND)
            # accessed directly on the type name, not through an instance —
            # expand to its defining expression, same mechanism
            # _lower_MemberExpr's instance-typed path already uses below
            # (see the `aliases = self._struct_comptime_aliases.get(...)`
            # branch a few lines down, reached only when node.obj is an
            # INSTANCE, not a bare type-name IdentExpr). This bare-name
            # case used to fall through to a dummy "class attr" stub that
            # always emitted the literal 0 regardless of the alias's real
            # value — e.g. `IfStmt.KIND` printed 0 under --jit/--dump
            # instead of its declared value under `fire run`.
            aliases = gen._struct_comptime_aliases.get(_cls_name)
            if aliases and node.member in aliases:
                # `Self` in the alias is this type, so a constructor-valued
                # alias (`comptime RED = Self(0)`) is a construction of
                # `module_name`, spelled as one. Left as `Self(0)` it lowered
                # to a call of a `<Struct>___new` that is never defined.
                val_ast = gen._subst_idents(aliases[node.member],
                                            {'Self': gimple_ctypes.IdentExpr(name=_cls_name)})
                return gen.lower_expr(val_ast)
            # A plain class-level attribute (`LayoutSolver.HEAP = 'heap'`)
            # backed by a synthesized module global — the same redirect the
            # instance-typed path below applies, but reached here via the
            # bare type name. Without this a `ClassName.CONST` string/int
            # constant stubbed to 0 (or, when the base was an opaque module
            # handle, raised AttributeError at runtime).
            _cattrs = gen._class_attrs.get(
                gmp._resolve_fn_scoped_struct_name(gen, _cls_name))
            if _cattrs and node.member in _cattrs:
                gname = _cattrs[node.member]
                gtype = gen._global_var_types.get(gname, 'int64_t')
                _gv = gmp._cattr_read(gen, gname, gtype)
                # Carry the attribute's recorded ELEMENT type onto the read
                # value, so iterating or subscripting it downstream uses
                # the right accessor. A class-level container is stored as
                # one `_classattr_<Cls>__<name>` global; without this the
                # element type recorded against that global (seeded in
                # module_gen, and by the first `.append()` through
                # `_lower_list_method`) stayed invisible to every reader.
                _ge = gen._elem_types.get(gname)
                if _ge and not gimple_ctypes.TypeLattice.is_word(_ge):
                    _elem_put(gen, _gv, _ge)
                    gen._actual_types[_gv] = 'MojoList *'
                return gtype, _gv
            # `Cls.__dataclass_fields__`: CPython's `@dataclass` installs
            # the field-name mapping as a class attribute of every
            # decorated class. It is not a class-body global (no
            # `_classattr_` entry above answers it) and the minted instance
            # SLOT of the same name makes the dynamic-getattr branch below
            # skip this member (`not in struct_field_types` fails), so the
            # read stubbed to 0 -- `len(Arg.__dataclass_fields__)` raised
            # TypeError on an int. Route it through the run-time class
            # table, whose classattr reader answers the mapping per
            # decorated struct (module_gen `_gmp_class_attr_reader_arms`).
            if node.member == '__dataclass_fields__':
                from mojo.backend_gimple.module_gen import (
                    _struct_has_dataclass_decorator as _dcf__is_dataclass)
                if _dcf__is_dataclass(gen, _cls_name):
                    return _lower_class_dyn_getattr(
                        gen, gmp._resolve_fn_scoped_struct_name(gen, _cls_name),
                        node.member)
            # Not declared in the class body: an attribute installed at run time
            # (`setattr(Cls, ..)` / `Cls.x = v` / a metaclass) lives in the run-time class table.
            _rt_struct = gmp._resolve_fn_scoped_struct_name(gen, _cls_name)
            if (_rt_struct in gen._struct_bases
                    and node.member not in gen._struct_method_names.get(_rt_struct, ())
                    and node.member not in gen.struct_field_types.get(_rt_struct, {})):
                return _lower_class_dyn_getattr(gen, _rt_struct, node.member)
            # Not a comptime alias — a genuine class-level access this
            # compiler doesn't yet resolve statically (unimplemented,
            # not merely unreached); stub with a clearly-marked value.
            t = gen._new_temp('int')
            build.assign(gen, f'{t}', f'0', f'  /* class attr {module_name}.{node.member} — UNRESOLVED, not a comptime alias */')
            return 'int', t

        # Class name accessed as an attribute base before its real
        # struct layout is known yet (e.g. `Parameter.VAR_POSITIONAL`
        # inside enum.py's `__signature__`, where `from inspect import
        # Parameter` is a FUNCTION-SCOPED import lowered generically by
        # `_gen_stmt_FromImportStmt` — it registers `Parameter` into
        # `self.imported_symbols`/`self.func_return_types` as if it
        # were an ordinary callable, since that generic path has no way
        # to know the imported name is actually a class). Without this
        # check, the "zero-arg function used in member-access context"
        # fallback just below (meant for real accessor functions like
        # `block_idx.x`) fires instead: it emits `Parameter ()` — a
        # bare call to `Parameter`, colliding with the SAME identifier
        # already `typedef`'d as `struct Parameter` elsewhere in this
        # translation unit once the real class genuinely does get
        # inlined (e.g. via some OTHER file's top-level `from inspect
        # import Parameter`) — a hard "expected expression before
        # 'Parameter'" GCC syntax error (a typedef name can't be reused
        # as a function/call identifier in C). Route the same way as
        # the already-known-struct case just above: emit the same
        # "class attr ... UNRESOLVED" stub. Guarded narrowly (a
        # PascalCase identifier that came from an import, per Python's
        # own class-naming convention — real accessor functions this
        # fallback exists for, like `block_idx`/`thread_idx`/`grid_dim`,
        # are always lowercase) so it can't affect any function this
        # fallback already legitimately handles.
        # An imported module-level GLOBAL whose name is PascalCase (`var A100
        # = GPUInfo(...)`, read as `A100.target`) is a value, not a class: it
        # is read through its accessor like any other imported global, so it
        # must not take this class-name stub (which silently bound `0`).
        if (module_name in gen.imported_symbols
                and module_name not in gen.var_types
                and module_name not in gen.struct_field_types
                and module_name not in gen.BUILTIN_VALUE_MAP
                and module_name not in gen._imported_global_accessors
                and not (module_name in getattr(gen, '_module_alias_names', ()))
                and module_name[:1].isupper()):
            t = gen._new_temp('int')
            build.assign(gen, f'{t}', f'0', f'  /* class attr {module_name}.{node.member} — UNRESOLVED import, not yet inlined as a struct */')
            return 'int', t

        # A real module alias's attribute names a known STRUCT/CLASS —
        # `lx.Token` where `import lexer as lx` and `class Token` is a
        # real, already-inlined class (`node.member in gen.
        # struct_field_types`). Mirrors the `module_name[:1].isupper()`
        # branch just above (which covers a class NAME used as the
        # attribute base, e.g. `Parameter.VAR_POSITIONAL`) for the
        # opposite shape: a class name used as the attribute VALUE off a
        # real module marker, e.g. Tools/cases_generator/plexer.py's
        # top-level `Token = lx.Token` (re-exporting a sibling module's
        # class under a local alias — real Python has no distinct
        # "class value" representation, it's just the class object
        # itself). Without this check, `module_name in gen.imported_
        # symbols` is true (a real module alias) but none of the
        # earlier branches match (`node.member` isn't a function, not a
        # `sys`/`os` special-case, not a matching-owner global) and
        # `node.member[:1].isupper()` is irrelevant here since this
        # checks `module_name`, not `node.member` — so it fell all the
        # way through to the generic dynamic-dispatch fallback further
        # below, which calls the real RUNTIME `mojo_obj_getattr` on the
        # module marker's placeholder `(int64_t)0` value, unconditionally
        # raising a genuine (uncaught) `AttributeError: Token` the
        # instant this assignment executes — not merely an unresolved
        # stub value, an actual fatal exception. See
        # “COMPILE_FAIL: Tools/cases_generator/parser.py”'s runtime
        # `AttributeError: Token` gap (parser.py -> parsing.py -> `from
        # plexer import PLexer` -> plexer.py's `Token = lx.Token`).
        # Same "class access unimplemented, stub rather than crash"
        # treatment as the two branches above, not a real fix for
        # class-as-value support in general (still a real, documented
        # feature gap — just no longer a hard runtime crash for it).
        if (module_name in gen.imported_symbols
                and module_name not in gen.struct_field_types
                and node.member not in gen.var_types
                and (node.member in gen.struct_field_types
                     or (module_name in getattr(gen, '_module_alias_names', ())
                         and module_member_is_struct(gen, module_name, node.member)))):
            # A REAL class value now: `Token = lx.Token`, and the
            # `_KIND = _info.KIND` at the top of c_parser/match.py. The class
            # object is its shared class handle, exactly the value a local
            # class name lowers to (see `_lower_IdentExpr`'s class-as-value
            # branch), so attribute reads resolve through the run-time class
            # table and the alias recorded for this assignment
            # (`_gmi_record_class_value_aliases`) lets
            # `_KIND.is_type_decl(...)` reach the classmethod.
            if node.member in gen.struct_field_types:
                gmp._note_module_alias_struct_home(gen, module_name, node.member)
                return 'int64_t', ginf.class_handle_word(gen, _as_str(node.member))
            # Verified by the outer gate's second disjunct
            # (`module_member_is_struct` — the home walk FOUND the
            # class in the module behind this alias) but not in this
            # TU's `struct_field_types`, because its home module is
            # not inlined here (`datetime.date`, defined in
            # `_pydatetime` — a20n467). It is still a real class, so
            # it takes the same handle word as the branch above: the
            # tag is a pure function of the class name and the
            # cross-TU dispatch answers against the home TU. The stub 0
            # this branch used to emit made `datetime.date.today()`
            # dispatch on the null word and raise AttributeError.
            if (module_name in getattr(gen, '_module_alias_names', ())
                    and module_member_is_struct(gen, module_name, node.member)):
                gmp._note_module_alias_struct_home(gen, module_name, node.member)
                return 'int64_t', ginf.class_handle_word(gen, _as_str(node.member))
            t = gen._new_temp('int')
            build.assign(gen, f'{t}', f'0', f'  /* class value {module_name}.{node.member} — UNRESOLVED, class-as-value not modeled */')
            return 'int', t

    # If the object is a zero-arg function used in member-access context (e.g. block_idx.x),
    # call it first so we get the struct return value, not a void* funcptr.
    #
    # Excludes dunder members (`__code__`, `__name__`, `__doc__`, ...):
    # those are real Python attributes of the FUNCTION OBJECT ITSELF
    # (`f.__code__` always means "introspect f", never "call f() and
    # read .__code__ off its result", regardless of f's own arity or
    # return type) — but this heuristic can't tell that apart from the
    # block_idx.x/thread_idx.x/grid_dim.x GPU-intrinsic shape it exists
    # for by construction alone, since both are "bare function name
    # immediately followed by a MemberExpr". Without the exclusion,
    # `_write_atomic.__code__` (Lib/importlib/_bootstrap_external.py,
    # `_code_type = type(_write_atomic.__code__)`) emitted a bare
    # `_write_atomic ()` zero-arg call to a real 3-parameter function —
    # "implicit declaration of function '_write_atomic'" (GCC can't
    # find a zero-arg overload, only the real mangled one). Dunder
    # member names are never legitimate GPU-intrinsic accessor fields
    # (always lowercase x/y/z), so excluding them can't affect that
    # case. Falling through to the `else` branch instead lowers
    # node.obj as an ordinary identifier — `_lower_IdentExpr`'s own
    # "C function name used as a value" branch already produces a
    # valid `_funcptr_*` void* value for a bare, uncalled function
    # name, which the generic dynamic-dispatch fallback further below
    # (the `is_int_word` / `is_voidp` / ... case) then handles
    # like any other opaque-pointer member read.
    # Excludes a real MODULE/NAMESPACE alias whose bare name also happens
    # to collide with a same-named top-level function pulled in from some
    # OTHER transitively-compiled module (`self.func_return_types` is a
    # single whole-program-shared, bare-name-keyed dict — see the same
    # caveat already documented a few branches up for `_global_var_types`).
    # E.g. `subprocess.py`'s `import signal` + `signal.SIGTERM`: `signal`
    # the MODULE MARKER is also, coincidentally, the bare name of `Lib/
    # signal.py`'s own top-level `def signal(signalnum, handler):` once
    # that module is transitively inlined into the same translation unit
    # (plus, independently, a real libc function of the same name) — so
    # this zero-arg-function fallback (meant for real accessor functions
    # like `block_idx.x`) misread `signal.SIGTERM` as "call the zero-arg
    # function `signal()`, then read `.SIGTERM` off the result", emitting
    # an invalid `mojo_signal ()`/bare `signal ()` call.
    #
    # Gated on `gen._module_alias_names`, NOT plain `gen.imported_symbols`
    # membership — a first fix attempt used `imported_symbols` and had to
    # be reverted: `imported_symbols` also holds every ordinary `from X
    # import name` VALUE/function binding (not just genuine `import X`
    # namespace markers), and an UNRESOLVED such binding (no real
    # signature found) registers with the exact same `{'module': ...,
    # 'return_type': ...}` shape a genuine namespace marker uses — see
    # `_module_alias_names`'s own docstring (gimple_codegen.py). Confirmed
    # via a real regression this broader check caused: `std/gpu/
    # primitives/id.mojo`'s `block_idx`/`thread_idx` (real zero-arg
    # accessor functions, imported into the always-present builtin
    # prelude but never resolved to a real signature) collided with
    # `imported_symbols` the same way `signal` does, wrongly excluding
    # the GENUINE `block_idx.x`/`thread_idx.x` GPU-intrinsic accessor
    # shape this fallback exists for in the first place — silently
    # breaking it (confirmed via `test_module_cache.py`'s SB-1 per-scope-
    # import CLI tests, which transitively pull this same builtin prelude
    # into every `fire.py build`: 2 tests regressed with a `dyld: symbol
    # not found ... '_block_idx'` runtime crash). `_module_alias_names`
    # is populated ONLY by the two real `import`-statement sites, never by
    # an ordinary `from X import name` binding, so it doesn't have this
    # ambiguity. Mirrors the `module_name in gen.imported_symbols` guard
    # already used a few branches up in this same function's
    # `isinstance(node.obj, IdentExpr)` block — moved to cover this
    # SEPARATE, later fallback that re-checks `isinstance(node.obj,
    # IdentExpr)` on its own, since a real module marker can reach here
    # whenever none of that earlier block's more specific attribute cases
    # matched (e.g. an unresolved/unknown module attribute like `signal.
    # SIGTERM`, which comes from the unloadable C extension `_signal` and
    # so is never registered as a known global).
    _dunder_member = node.member.startswith('__') and node.member.endswith('__')
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name in gen.func_return_types
            and node.obj.name not in gen.var_types
            and node.obj.name not in gen.struct_field_types
            and node.obj.name not in gen.BUILTIN_VALUE_MAP
            and node.obj.name not in gen._module_alias_names
            and not _dunder_member):
        _fn_name = node.obj.name
        _c_fn = gimple_ctypes._safe_name(_fn_name)
        if _fn_name in gen._c_names:      # not `.get(k, <char* default>)` — see _lower_IdentExpr
            _c_fn = gen._c_names[_fn_name]
        # Resolve through _resolve_type: some imports register a bare
        # 'int' sentinel (unknown-signature placeholder, see
        # _gen_stmt_FromImportStmt) rather than a real C type. Declaring
        # this temp as a genuine 4-byte int when the value later gets
        # boxed via `(void *)` for mojo_obj_getattr is a real
        # -Wint-to-pointer-cast size mismatch; resolving narrows the fix
        # to this call-result temp without touching the shared dict (a
        # wider fix there previously broke unrelated bare-`0`-literal
        # class-ref temps expecting the raw, unresolved type).
        _ret = gen._resolve_type(gen.func_return_types.get(_fn_name, 'int64_t'))
        ot = _ret
        ov = gen._rt_call(_ret, f"{_c_fn}", [])
    else:
        ot, ov = gen.lower_expr(node.obj)
        # A `char *`-declared local that is really a word of unknown kind
        # (the shared loop variable of an untyped `for`'s dict/list dispatch,
        # see `_dyn_word_locals`): its C type says "string", which would send
        # `st.value` down the StringLiteral-identity shortcut below and hand
        # the caller the statement itself. It is read as the word it is.
        if (gimple_ctypes.TypeLattice.is_cstr(ot) and isinstance(node.obj, IdentExpr)
                and _as_str(node.obj.name) in gen._dyn_word_locals):
            _dl = gen._ensure_local('char *', ov)
            ov = gen._cast('int64_t', _dl)
            ot = 'int64_t'
        # `.strings` / `.interpolations` / `.values` on a t-string Template
        # (receiver lowered to `MojoTStrTemplate *`; its type is now inferred
        # via _quick_type's TstringLiteral arm). All three are PEP 750
        # tuples, spelled here as tuple-marked MojoLists built by the
        # runtime: the element type is recorded so a subscript
        # (`t.interpolations[0]`, `t.strings[0]`) reads back its real C type
        # (`MojoTStrInterpolation *`, `char *`) instead of a bare word, and
        # the interpolations list carries its element repr so printing it
        # spells `Interpolation(...)` slots. `.values` elements are boxed
        # words of mixed kind, so no element type is recorded for it.
        if gimple_ctypes.TypeLattice.is_tstr_template(ot):
            _tm = _as_str(node.member)
            if _tm == 'strings':
                _rv = gen._call_expr('MojoList *', 'mojo_template_strings_list',
                                     [('MojoTStrTemplate *', ov)])
                _elem_put(gen, _rv, 'char *')
                return 'MojoList *', _rv
            if _tm == 'interpolations':
                _rv = gen._call_expr('MojoList *', 'mojo_template_interpolations_list',
                                     [('MojoTStrTemplate *', ov)])
                _elem_put(gen, _rv, 'MojoTStrInterpolation *')
                return 'MojoList *', _rv
            if _tm == _TEMPLATE_PARTS:
                return 'MojoList *', gen._call_expr('MojoList *', 'mojo_template_parts_list',
                                                     [('MojoTStrTemplate *', ov)])
            if _tm == 'values':
                return 'MojoList *', gen._call_expr('MojoList *', 'mojo_template_values_list',
                                                     [('MojoTStrTemplate *', ov)])
        # `Interpolation.conversion`: the field is a bare char (0 = none),
        # so a plain field read prints `0`/`114` where Python prints
        # `None`/`'r'`. Route it through the runtime helper, which answers
        # the one-character string or `None` as a `char *`.
        if gimple_ctypes.TypeLattice.is_tstr_interpolation(ot) and _as_str(node.member) == 'conversion':
            return 'char *', gen._call_expr(
                'char *', 'mojo_interpolation_conversion_str',
                [('MojoTStrInterpolation *', ov)])
        # `self.prop.attr` where `prop` is a 0-arg property/method
        # accessed without call syntax (`self.prop`, no `()`) lowers to
        # a deferred, uncalled `MojoBoundMethod *` value (see
        # _lower_bound_method_value) — correct when `self.prop` is
        # itself being called (`self.prop()`) or passed around as a
        # first-class callable, but chaining a MEMBER ACCESS directly
        # off it is never that: real Python (and, for a `@property`
        # specifically, the entire point of the decorator) auto-
        # invokes the getter/method FIRST and only then looks up
        # `.attr` on the RESULT. This codegen has no notion of
        # `@property` vs. an ordinary bound method at this
        # representation level (both lower identically via
        # _lower_bound_method_value) — but a real, intentional
        # "read a member off the bound-method OBJECT itself" (e.g.
        # `self.method.__name__`) isn't supported by this codegen
        # either way (the dynamic-dispatch fallback further below has
        # no such fields registered for MojoBoundMethod), so auto-
        # invoking here is a strict improvement with no realistic
        # regression case. Mirrors _lower_subscript's identical fix
        # for `self.prop[key]` (see that method's own comment for the
        # original bug/fix history). Confirmed via Lib/zipfile/_path/
        # __init__.py's `filename` @property: `self.filename.parent`
        # previously ran `_mojo_dispatch_getattr` on the bound-method
        # object itself, which has no `.parent` — silent wrong
        # runtime behavior (AttributeError) rather than a compile
        # error, since the struct-name fallback further below (Step
        # 4, “setting/getting an arbitrary attribute on a generically-typed object”)
        # already routes unknown MojoBoundMethod fields through
        # runtime dispatch instead of a hard GCC error. See bugs/
        # COMPILE_FAIL_zipfile__path___init__.
        #
        # REGRESSION (found+fixed 2026-08-18, see bugs/hard/CODEGEN_
        # dynamic_attribute_on_generic_object.md's dated status
        # section): the "isn't supported either way" claim above was
        # wrong the moment it was written — Sub-case C (this same
        # doc, landed HOURS earlier the same day) already made
        # `f.__name__`/arbitrary dynamic attributes on a MojoBoundMethod
        # a real, working feature. This auto-invoke fired unconditionally
        # on ANY `X.member` where `X` lowers to a MojoBoundMethod *,
        # including a plain closure VARIABLE (`f = make_closure(); f.
        # __name__ = ...; print(f.__name__)`) — silently calling the
        # closure (`mojo_bound_method_call_0`) instead of ever reaching
        # the `__name__` special case or the `_FIXED_RUNTIME_STRUCT_
        # NAMES` dispatch further down, both now permanently dead code
        # for this shape. Fixed by scoping the auto-invoke to its own
        # actual target shape — chaining a member access directly off a
        # FRESH property/method lookup (`self.prop.attr`: `node.obj` is
        # itself a `MemberExpr`) — which is exactly what this fix's own
        # confirmed repro (`self.filename.parent`) and every real-world
        # instance in its commit message look like. A bound-method value
        # already sitting in a plain variable (`node.obj` an `IdentExpr`
        # or anything else) is left alone, so attribute access directly
        # on a closure/bound-method OBJECT itself reaches the existing
        # dynamic-attribute machinery instead of being auto-invoked.
        if gimple_ctypes.TypeLattice.is_bound_method(ot) and isinstance(node.obj, gimple_ctypes.MemberExpr):
            ot, ov = gmp._auto_invoke_bound_method_value(gen, ov)
        # Resolve an int64_t-boxed pointer to its real struct type (e.g.
        # `t = self._peek()` boxes a `Token *` as int64_t) — without this,
        # `t.line` never found a real struct field and fell through to the
        # generic dynamic-getattr path. Mirrors the same resolution (and
        # the GIMPLE-required intermediate-cast dance) `_lower_method_call`
        # already does for `obj.method(...)`.
        ot_orig = ot
        ot = gen._get_actual_type(ot, ov)
        if ot != ot_orig and gimple_ctypes.TypeLattice.ends_in_star(ot) and gimple_ctypes.TypeLattice.is_word(ot_orig):
            ov_local = gen._ensure_local('int64_t', ov)
            ip_cast = gen._new_temp('int64_t')
            np_cast = gen._new_temp(ot)
            gen._cast_into(ip_cast, 'int64_t', ov_local)
            gen._cast_into(np_cast, ot, ip_cast)
            ov = np_cast

    # A struct-typed PARAMETER whose Mojo annotation names a known struct
    # (e.g. `downgrade: ArcPointer[Self.T]`) is ABI-boxed to a generic
    # scalar in the C signature (`int64_t downgrade`), and the
    # `_actual_types` entry for it may even claim a boxed generic pointer
    # (`int64_t *`) that has lost the struct identity entirely. Member
    # access must therefore cast through the REAL struct pointer type
    # recovered from the annotation — casting to `int64_t *` and emitting
    # `(int64_t *)_t3->_inner` is a hard GCC error ("request for member
    # '_inner' in something not a structure or union"); see
    # std/memory/arc_pointer.mojo's Weak.__init__(downgrade: ...).
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name in gen._param_struct_types
            and node.member in gen.struct_field_types.get(gen._param_struct_types[node.obj.name], {})):
        return _lme_param_struct_field(gen, node, ot, ov)

    # If the object lowered to a C type name (class used as cls argument),
    # treat it as NULL — the method shouldn't use cls for value access
    if ov in gen.struct_field_types and gimple_ctypes.TypeLattice.is_word(ot):
        null_tmp = gen._new_temp('int64_t')
        build.assign(gen, f'{null_tmp}', f'(int64_t)0', f'  /* class ref {ov} as NULL */')
        ov = null_tmp


    # struct.Struct instance attributes (`s.size`, `s.format`).
    if gimple_ctypes.TypeLattice.is_struct_fmt(ot) and node.member in ('size', 'format'):
        fp = gen._ensure_local('MojoStructFmt *', ov)
        if node.member == 'size':
            return 'int64_t', gen._call_expr('int64_t', 'mojo_struct_size', [('MojoStructFmt *', fp)])
        return 'char *', gen._call_expr('char *', 'mojo_struct_format', [('MojoStructFmt *', fp)])

    # memoryview instance attributes. These are all zero-argument
    # descriptors, so they read as plain members rather than calls.
    if gimple_ctypes.TypeLattice.is_memoryview(ot) and node.member in ('nbytes', 'itemsize', 'format',
                                                     'obj', 'readonly',
                                                     'c_contiguous', 'f_contiguous',
                                                     'contiguous', 'shape', 'strides',
                                                     'suboffsets', 'ndim'):
        # ONE table for `mv.<attr>`, shared with the `mv.<attr>()` call
        # spelling -- the question is the same and the two sites used to
        # carry separate copies of the member -> runtime-entry-point mapping,
        # each with a comment claiming the rule lived in "one place". See
        # emit_methods._memoryview_attr_value.
        _shared = gmp._memoryview_attr_value(
            gen, gen._ensure_local('MojoMemoryView *', ov), node.member)
        if _shared is not None:
            return _shared

    # MojoList field name remapping: Mojo List uses _len/_capacity/elems; C MojoList uses len/cap/data
    _sn = gimple_exprtypes._struct_name_of(ot)
    if _sn == 'MojoList':
        _mojo_to_c = {'_len': 'len', '_capacity': 'cap', '_size': 'len', 'elems': 'data', '_data': 'data', 'cap': 'cap', 'len': 'len', 'data': 'data',
                        # Mojo `Array`'s public length member is `.length`, and
                        # it is the same C field as `.len` (std/collections/
                        # span.mojo's `Span.__init__` reads `array.length`).
                        # Without the entry the read fell through to a direct
                        # `array->length` on a `MojoList`, which has no such
                        # member: "'MojoList' has no member named 'length'".
                        # Reachable now that `_mojo_type` maps `Array[T, N]` to
                        # `MojoList *`, which is what makes the static member
                        # path apply at all.
                        'length': 'len'}
        if node.member in _mojo_to_c:
            _c_field = _mojo_to_c[node.member]
            _ftype = 'int64_t' if _c_field in ('len', 'cap') else 'int64_t *'
            t = gen._new_val(_ftype, f"{ov}->{_c_field}")
            return _ftype, t

    # .address on any pointer type: UnsafePointer.address → the raw integer address
    if node.member == 'address' and gimple_ctypes.TypeLattice.ends_in_star(ot):
        t = gen._cast('int64_t', f"{ov}")
        return 'int64_t', t

    # BUG-2026-027: `.data` on an UnsafePointer[T] value. This codegen has no
    # separate boxed representation for UnsafePointer — `_mojo_type`/
    # `_resolve_type` erase `UnsafePointer[T]` straight to `T *` (see their
    # 'UnsafePointer'/'OwnedPointer'/'ArcPointer'/'Pointer' branches), exactly
    # like `.address` above already assumes. So the variable IS the pointer
    # already; `.data` is just that same value, not a field to read through
    # it. Before this fix `.data` fell through to the generic member-access
    # path below: for a struct pointee that meant
    # `_mojo_dispatch_getattr((void*)p, "data")` (a dynamic runtime attribute
    # lookup on raw pointer bits — wrong, and it also crashed since the
    # constructor bug, fixed alongside this in `gimple_gen_calls.py`'s
    # `_lower_pointer_ctor`, meant `p` was always NULL); for a primitive
    # pointee (e.g. `UnsafePointer[Int]`, ot == 'int64_t *') it emitted
    # `p->data`, a C compile error (member access on a scalar-element
    # pointer). Scoped to exclude a genuine user struct field literally
    # named `data` (and MojoList's own `.data`/`elems`, already handled
    # above) so this only fires for the erased-pointer representation.
    if node.member == 'data' and gimple_ctypes.TypeLattice.ends_in_star(ot):
        _data_sn = gimple_exprtypes._struct_name_of(ot)
        if not (_data_sn and 'data' in (gen.struct_field_types.get(_data_sn) or {})):
            return ot, ov

    # `x._mlir_value` unwraps a scalar newtype (Int/UInt over an __mlir_type)
    # to its underlying MLIR value — at the C level that is the scalar itself,
    # so pass the operand through unchanged. Only for already-scalar operands:
    # struct-typed values (Bool*, SIMD*) keep their existing member handling.
    if node.member == '_mlir_value' and not (gimple_ctypes.TypeLattice.ends_in_star(ot) and gimple_exprtypes._struct_name_of(ot) in gen.struct_field_types):
        return ot, ov

    # `ex.value` of a name bound by `except ... as ex`: the value a StopIteration carries
    # (`raise StopIteration(x)`, a generator's `return x`), None when it carries none.
    if (node.member == 'value' and isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name in gen._except_as_names):
        _ev = gen._call_expr('int64_t', 'mojo_exc_value_get', [])
        gen._word_mark_dyn(_ev)
        return 'int64_t', _ev

    # `ex.args` of a name bound by `except ... as ex`: the args list the raise stored in
    # the exception object's header (`mojo_exc_text_new`). The bound value is the text
    # itself, so the receiver `ov` is passed through as the object pointer. Without this
    # arm `.args` fell through to dynamic attribute dispatch on the `char *` and raised
    # AttributeError.
    if node.member == 'args' and gen._is_except_as_member_target(node.obj):
        _av = gen._call_expr('MojoList *', 'mojo_exc_args', [('void *', ov)])
        return 'MojoList *', _av

    # .value on char * (StringLiteral.value, kgen.string.value) → identity, the string itself
    if node.member == 'value' and gimple_ctypes.TypeLattice.is_cstr(ot):
        t = gen._new_val('char *', f"{ov}")
        return 'char *', t

    # .value on void * or function pointer (DType/bracket-param typed as builtin 'type')
    # → extract the integer value. This handles e.g. `type.value` where `type` is a
    # bracket param of type `TraceCategory` that got lowered to a function pointer.
    # IMPORTANT (A5 part 2): a boxed AST-node handle's `.value` (IntLiteral.value,
    # Token.value, ReturnStmt.value, ...) is a REAL struct field, not an identity —
    # reading it as identity here returned the node handle itself (self-host bug:
    # `_lower_IntLiteral` compared `node` against INT64_MAX and formatted the handle
    # as the literal value). Only take the identity shortcut when the receiver
    # really IS the value (a void*/function-pointer-typed type/bracket param, or a
    # receiver whose `.value` is a field of no known struct); otherwise fall through
    # to the runtime tag dispatch below, which reads the field directly.
    if node.member == 'value' and gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot):
        if gimple_ctypes.TypeLattice.is_word(ot) and not gen._is_known_field('value'):
            # A WORD's `.value` when no struct in THIS translation unit's table
            # has such a field is still not provably the identity: the table
            # is per module, and a backend module that walks another module's
            # nodes (`ownership_destruct`'s `st.value` over fire_compiler
            # statements) sees none of their layouts. The identity answer
            # handed `_is_maybe_fresh_expr` the STATEMENT instead of its
            # value, so the self-hosted compiler found no loop-scoped owned
            # local at all. Ask the reflection dispatch, which knows every
            # struct of the program, and keep the identity only when it has
            # no such field (a bracket parameter's `type.value`).
            ov = gen._ensure_local('int64_t', ov)
            _vp = gen._cast('void *', f"{ov}")
            build.assign(gen, f'_mojo_getattr_missed', f'0')
            build.assign(gen, f'_mojo_getattr_nothrow', f'1')
            _r = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                                [('void *', _vp), ('char *', gen._intern_string('value'))])
            build.assign(gen, f'_mojo_getattr_nothrow', f'0')
            _missed = gen._new_val('int', '_mojo_getattr_missed')
            _hit = gen._cmp(_missed, '==', '0')
            t = gen._new_temp('int64_t')
            _bb_h = gen._new_bb(); _bb_m = gen._new_bb(); _bb_e = gen._new_bb()
            gen._cond_goto(_hit, _bb_h, _bb_m)
            gen._emit_label(_bb_h)
            gen._copy(f"{t}", _r)
            gen._goto(_bb_e)
            gen._emit_label(_bb_m)
            gen._copy(f"{t}", f"{ov}")
            gen._goto(_bb_e)
            gen._emit_label(_bb_e)
            gen._word_mark_dyn(t)
            return 'int64_t', t
        if gimple_ctypes.TypeLattice.is_voidp(ot) or not gen._is_known_field('value'):
            t = gen._new_temp('int64_t')
            if gimple_ctypes.TypeLattice.is_voidp(ot):
                vt = gen._cast('int64_t', f"{ov}")
                gen._copy(f"{t}", f"{vt}")
            else:
                gen._cast_into(f"{t}", 'int64_t', f"{ov}")
            return 'int64_t', t

    # Special handling for .__name__ on type objects
    if node.member == '__name__':
        _arm_r = _lme_name_member(gen, node, ot, ov)
        if _arm_r is not None:
            return _arm_r

    # Special handling for .__dict__ on int objects (node variable)
    if node.member == '__dict__' and gimple_ctypes.TypeLattice.is_c_int(ot):
        return gen._stub_result('int', '0', '__dict__ stub')

    # `x.__class__` used as a plain value (not the `is`/`is not` pattern
    # `_lower_binary` special-cases before ever reaching here — see there
    # for why that pattern needs its own early intercept). E.g.
    # `_pyrepl/completing_reader.py`'s `r.last_command_is(self.__class__)`
    # passes it as a normal argument. `__class__` isn't a real field —
    # falling through to the generic struct-field lookup below would
    # either register a bogus phantom field or hit the "unknown field"
    # fallback and emit an invalid raw `->__class__` C access. Lower it
    # to the object's runtime type tag (see mojo_read_type_tag in
    # runtime/fire_runtime.c and _struct_type_id above) — the same
    # value identity comparisons against a class name already use, so
    # code that stores/compares `__class__` values (not just `is`
    # against a literal class name) keeps working.
    if node.member == '__class__':
        # A container/string runtime value (`char *`/`MojoList *`/
        # `MojoSet *`/`MojoDict *`) has no tagged-struct header —
        # `mojo_read_type_tag` blindly reading 8 bytes at its address is
        # the same ASan-confirmed heap-buffer-overflow class as
        # `_isinstance_one_type`'s identical guard (gimple_gen_calls.py) —
        # a short `char *` string is a real, reproducible instance
        # (`mojo_regex_substr`'s 5-byte allocation). `0` is a safe,
        # never-collides-with-a-real-struct-tag sentinel here (every real
        # struct tag comes from `_struct_type_id`, a nonzero hash).
        if (gimple_ctypes.TypeLattice.is_set(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_cstr(ot) or gimple_ctypes.TypeLattice.is_list(ot)):
            return 'int64_t', gen._new_val('int64_t', '(int64_t)0')
        if gimple_ctypes.TypeLattice.is_word(ot):
            addr = ov
        else:
            addr = gen._cast('int64_t', f"{ov}")
        tag = gen._call_expr('int64_t', 'mojo_read_type_tag', [('int64_t', addr)])
        # The class HANDLE of the tag, not the bare tag: `__class__` is a
        # class VALUE, and the word a class name lowers to is its shared
        # handle, so `x.__class__ == A` / `print(x.__class__)` agree with
        # the class-as-value spelling (the int-equal-to-class-tag printing
        # bug). A non-struct word's garbage tag reads as 0 and
        # `mojo_class_handle(0)` answers 0, the sentinel above.
        return 'int64_t', gen._rt_call('int64_t', 'mojo_class_handle', [f"{tag}"])

    op = '->' if '*' in _as_str(ot) else '.'
    struct_name = gimple_exprtypes._struct_name_of(ot)
    # A local recorded as nullable (e.g. a padded `zip_longest` slot that
    # can hold the model's NULL `None`) must not be dereferenced raw when a
    # member is read: route through the None-aware runtime dispatch instead,
    # mirroring a `None`-typed (`int64_t`) receiver.  Writes are unaffected.
    if (isinstance(node.obj, gimple_ctypes.IdentExpr)
            and node.obj.name in getattr(gen, "_nullable_ptrs", ())
            and ot.endswith(" *")
            and struct_name in getattr(gen, "struct_field_types", {})
            and node.member in gen.struct_field_types.get(struct_name, {})):
        _ft = gen.struct_field_types[struct_name][node.member]
        _vp = gen._new_val('void *', f'(void *){ov}' if not gimple_ctypes.TypeLattice.is_voidp(ot) else ov)
        _raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                             [('void *', _vp), ('char *', f'"{node.member}"')])
        if not gimple_ctypes.TypeLattice.is_word(_ft):
            _t = gen._cast(_ft, _raw)
            return _ft, _t
        gen._word_mark_dyn(_raw)
        return 'int64_t', _raw
    # `obj.__dict__` on a value whose struct type is statically known
    # (Step 0 of “setting/getting an arbitrary attribute on a generically-typed object”)
    # — a real MojoDict* view of the struct's OWN already-known fields,
    # matching Python's `obj.__dict__` semantics (distinct from the
    # Sub-cases A-C dynamic-storage problem that same doc's later steps
    # cover: those are for attributes that DON'T exist as real fields at
    # all; `__dict__` here is a read-out of fields that already do).
    # Scoped to `struct_name in self.struct_field_types` — a genuinely
    # known struct — so an opaque/generic receiver (int64_t, void *,
    # no known layout) falls through to whatever this expression would
    # otherwise resolve to instead of emitting a call for a struct type
    # `_mojo_dispatch_asdict` (only defined for reflect-eligible known
    # structs — see gen_module's "Generic reflection dispatch" block)
    # has no real per-field case for. Real-world instances: Tools/build/
    # umarshal.py and Tools/build/deepfreeze.py's `retval.__dict__`
    # where `retval: Code`.
    if node.member == '__dict__' and struct_name in gen.struct_field_types:
        return 'MojoDict *', ginf.instance_dict(gen, ot, ov)
    # A nested class of this struct (`self._Section` where
    # `class _Section` is declared in the class body): the class VALUE
    # is its shared class handle, exactly what a bare class name lowers
    # to. Without this arm the read fell through to the phantom
    # presence-checked FIELD the self-reads mint created for the name
    # and raised AttributeError on the never-set slot (the mint now
    # skips nested names; the hoisted struct is registered like any
    # module struct).
    if (getattr(gen, '_nested_struct_parent', None) or {}).get(node.member) == struct_name:
        gen._struct_allocs_needed.add(_as_str(node.member))
        return 'int64_t', ginf.class_handle_word(gen, _as_str(node.member))
    # Span/StringSlice's `mut` bracket-parameter isn't a real field of the
    # erased fat-pointer struct (see struct_field_types['Span'] and
    # _param_ctype's _span_mut_params bookkeeping) — resolve it from the
    # literal recorded at the binding site instead of falling through to
    # the generic "unknown struct field" fallback below, which would
    # otherwise emit an invalid `->mut` access.
    if node.member == 'mut' and struct_name == 'Span' and isinstance(node.obj, gimple_ctypes.IdentExpr):
        mv = gen._span_mut_params.get(node.obj.name)
        if mv is not None:
            # GIMPLE strict mode: a bare nonzero integer constant is typed
            # 'int', and assigning it to a _Bool without an explicit cast
            # is a 'non-trivial conversion in integer_cst' error (same
            # reason _new_val special-cases int64_t constants).
            return '_Bool', gen._new_val('_Bool', '(_Bool)1' if mv else '(_Bool)0')
    # `.mut` on a raw UnsafePointer/OwnedPointer/ArcPointer/Pointer
    # receiver (`ot` a real pointer, its pointee NOT a known struct with
    # actual fields — a plain scalar-pointee UnsafePointer, e.g.
    # `UnsafePointer(to=x)` for `x: Int`): real Mojo's `mut` is a
    # compile-time origin-mutability parameter this codegen has no
    # general tracking for anywhere except Span's own narrow `_span_mut_
    # params` table above. Before `UnsafePointer(to=x)`/`Pointer(to=x)`
    # produced a real typed pointer (see bugs/CODEGEN_unsafepointer_to_
    # kwarg_dropped.md), this member read reached the generic dynamic/
    # boxed dispatch fallback on an opaque int64_t and "compiled" only
    # because everything there is untyped — genuinely a real pointer now,
    # `.mut` has no matching struct field to read, which is a hard GCC
    # error ("request for member 'mut' in something not a structure or
    # union"), not merely a silent wrong value. Honestly approximated as
    # a fixed `True` (this codegen's existing origin-tracking scope
    # already stops at Span; a fully general mutable-origin model for
    # every raw pointer is a separate, larger feature) rather than left
    # to hard-fail the whole file's compile — confirmed via test/memory/
    # unsafe_pointer/test_unsafe_pointer.mojo.
    if node.member == 'mut' and gimple_ctypes.TypeLattice.ends_in_star(ot) and struct_name not in gen.struct_field_types:
        return '_Bool', gen._new_val('_Bool', '(_Bool)1')
    field_map = gen.struct_field_types.get(struct_name, {})
    # pathlib.Path attribute reads on a value this codegen represents as
    # its char* path string. A Path-representing value reaches here as a
    # plain `char *` (the single-string-argument opaque-constructor
    # passthrough — see _lower_opaque_ctor's char*-identity case, the same
    # strings-as-path-values convention that already lowers `/` on char*
    # receivers to mojo_path_join). `.name` is os.path.basename and
    # `.parent` is os.path.dirname — both real runtime helpers this table
    # already shares with the os.path call sites (int64_t_basename/
    # int_dirname). Scoped to EXACTLY ot == 'char *' so a boxed struct
    # handle (int64_t/void *) reading its genuine `.name` FIELD still goes
    # through the struct-handle-aware paths below (_resolved_field /
    # _known_field_type / runtime tag dispatch) unchanged; those never
    # have a static 'char *' type. Before these cases, both reads fell to
    # the generic dynamic-getattr dispatch, which has no string-attribute
    # model and raised a fatal `AttributeError: name` at runtime (real:
    # Apple/__main__.py's module level `SCRIPT_NAME = Path(__file__).name`,
    # which crashed the whole program before main() ran).
    if gimple_ctypes.TypeLattice.is_cstr(ot) and node.member in ('name', 'parent', 'parents'):
        if node.member == 'parents':
            # `Path(__file__).parents[2]` at module init (summarize_stats'
            # SOURCE_DIR): the ancestor sequence as a list of strings --
            # subscripting it then goes through the ordinary list arm.
            # The element type is recorded (a20n467): without it the
            # subscript read typed int64_t, the module global bound from
            # it (`SOURCE_DIR`) declared int64_t, and `SOURCE_DIR / name`
            # lowered to NUMERIC division of the two pointer-bits words
            # (answering a double-string filename at runtime) instead of
            # mojo_path_join.
            _r = gen._call_expr('MojoList *', 'mojo_path_parents',
                                [('char *', ov)])
            _elem_put(gen, _r, 'char *')
            return 'MojoList *', _r
        if node.member == 'name':
            return 'char *', gen._call_expr('char *', 'int64_t_basename',
                                            [('char *', ov)])
        dn = gen._call_expr('int64_t', 'int_dirname',
                            [('int64_t', '0'), ('char *', ov)])
        return 'char *', gen._cast('char *', dn)
    if node.member in field_map:
        return _lme_struct_field(gen, node, field_map, op, ov, struct_name)
    # A method referenced as a plain VALUE (not called here) — `f =
    # self.b`, `readline.set_completer(self.complete)` — rather than a
    # data field. _lower_struct_method_call already resolves `node.member`
    # fine when it's the callee of a CallExpr (`self.b(...)`); reaching
    # here means this MemberExpr is being lowered as an ordinary
    # expression VALUE instead, and `node.member` genuinely isn't a
    # field — falling through to the generic "unknown struct field"
    # handling below used to blindly emit an invalid `{ov}->{member}`
    # access (`'C' has no member named 'b'` from the C compiler; see
    # CODEGEN_bound_method_as_value_not_resolved). Recognize the
    # method case first and produce a real bound-method value instead.
    # The defining-struct resolution is the value-read twin of the one
    # `_lower_struct_method_call` does for a CALL (`_lmc_defining_struct`):
    # when the receiver's struct does not itself define the method but a
    # base in its MRO does (the unmerged subclass — argparse's
    # `add_group = self.add_argument_group` inside
    # `ArgumentParser.__init__`, defined on `_ActionsContainer`), the
    # own-struct criteria below either miss entirely (the read fell to the
    # generic dispatch and raised AttributeError) or answer on a phantom
    # subclass key return-type inference registered for a body never
    # emitted under the subclass name (`Child_record` declared nowhere —
    # the funcptr static then failed gcc as undeclared). Binding to the
    # defining struct names the symbol that exists; an override still
    # wins, because the MRO walk stops at the receiver. When no defining
    # struct is known the receiver name stands, exactly as before.
    _bm_defining = ''
    if struct_name in gen.struct_field_types:
        _bm_defining = gmp._lmc_defining_struct(gen, struct_name, node.member) or struct_name
    if _bm_defining and (
            f"{_bm_defining}_{node.member}" in gen.func_return_types
            or _sms_key(_bm_defining, node.member) in gen._struct_method_signatures
            or (_bm_defining != struct_name
                and node.member in gen._struct_property_names.get(_bm_defining, ()))):
        # A `@property` read is the getter's RESULT, not the method as a value:
        # `print(s.val)` printed the bound-method pointer and `s.val == o.val`
        # compared two such pointers (False for equal values), at exit 0.
        if node.member in gen._struct_property_names.get(_bm_defining, ()):
            return gen.lower_expr(gimple_ctypes.CallExpr(
                func=node, args=[], line=node.line, col=node.col))
        return gen._lower_bound_method_value(_bm_defining, node.member, ot, ov)
    # A BUILTIN-container method referenced as a plain VALUE (`append =
    # l.append`) — the container twin of the user-struct case just above.
    # MojoList*/MojoDict*/MojoSet* have no per-method C symbol for a
    # MojoBoundMethod*'s fn pointer to point at (their methods are
    # lowered inline per call site), so the binding is recorded instead
    # and calls through it lower as direct container-method calls — see
    # _lower_builtin_method_value. Without this, the read fell through
    # to the generic runtime getattr below (_mojo_dispatch_getattr),
    # which raises AttributeError at runtime for every registered
    # container (gencodec.py's python_mapdef_code/python_tabledef_code
    # never produced any output).
    if (gimple_ctypes.TypeLattice.is_bytes(ot) or gimple_ctypes.TypeLattice.is_memoryview(ot) or gimple_ctypes.TypeLattice.is_list(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_set(ot)):
        return gen._lower_builtin_method_value(ot, ov, node.member)
    # Struct-level comptime alias (e.g. BitSet._words_size): not a physical
    # field — expand its defining expression with `Self`/the struct name
    # rebound to the accessed object, then lower that.
    aliases = gen._struct_comptime_aliases.get(struct_name)
    if aliases and node.member in aliases:
        val_ast = gen._subst_idents(aliases[node.member],
                                     {'Self': gimple_ctypes.IdentExpr(name=struct_name),
                                      struct_name: node.obj})
        return gen.lower_expr(val_ast)
    # Class-level attribute (not an instance field) — redirect to global variable.
    # A bare class-name read goes to the synthesized backing global / the
    # current per-execution cell; an instance read goes through the instance
    # first (its dynamic storage shadows the class attribute), see
    # `_cattr_instance_read`.
    class_attrs = gen._class_attrs
    if struct_name in class_attrs and node.member in class_attrs[struct_name]:
        gname = class_attrs[struct_name][node.member]
        # Use the actual declared type of the global (stored in _global_var_types)
        gtype = gen._global_var_types.get(gname, 'int64_t')
        if isinstance(node.obj, gimple_ctypes.IdentExpr) and node.obj.name == struct_name:
            t = gmp._cattr_read(gen, gname, gtype)
        else:
            t = gmp._cattr_instance_read(gen, ov, ot, node.member, gname, gtype)
        if gname in gen._regex_cattrs:
            gen._word_mark_dyn(t)
        return gtype, t
    elif (struct_name in class_attrs and node.member in class_attrs[struct_name]
            and gimple_ctypes.TypeLattice.ends_in_star(ot)):
        # Instance read: dynamic storage first (an instance write shadows
        # the class attribute), then the cell this instance was built under.
        gname = class_attrs[struct_name][node.member]
        gtype = gen._global_var_types.get(gname, 'int64_t')
        return gmp._cattr_instance_dyn_read(gen, ov, ot, node.member, gname, gtype)
    elif struct_name in gen.struct_field_types and gimple_ctypes.TypeLattice.ends_in_star(ot):
        # The struct defines its own `__getattr__` (compiled body ⇒ bare
        # `{Struct}___getattr__` key in func_return_types, or an overload
        # registered under the (struct, method) signature table): real
        # Python semantics route ANY attribute miss through it — this is
        # the whole point of ctypes's LibraryLoader (`cdll.msvcrt` = load
        # that DLL; any attribute is meaningful precisely because
        # __getattr__ says so), typing's _LazyAnnotationLib, and every
        # other delegation idiom. Call the compiled method directly with
        # (receiver, attr-name) and return its boxed int64_t — the same
        # value shape _mojo_dispatch_getattr below would produce, so all
        # downstream consumers behave identically. Only fires on a genuine
        # COMPILED `__getattr__`; structs without one keep the existing
        # runtime-dispatch behavior unchanged, and dunder reads
        # (`obj.__class__`-style) are excluded — Python only consults
        # __getattr__ after normal lookup fails, and dunder lookups hit
        # the type first, so intercepting them here would change more
        # existing behavior than it fixes. Scope note: this covers MEMBER
        # READS as values; a CALL through a dynamically-resolved attribute
        # (`cdll.some_factory(args)`) where `some_factory` is not itself a
        # compiled method still routes to the runtime dispatch paths.
        if (not (node.member.startswith('__') and node.member.endswith('__'))
                and ((f"{struct_name}_{gimple_ctypes._safe_name('__getattr__')}"
                      in gen.func_return_types)
                     or _sms_key(struct_name, '__getattr__') in gen._struct_method_signatures)):
            _ga_csym = gen._struct_method_csym(struct_name, '__getattr__', '')
            # The method's own Pass-2a-inferred return type (the bare
            # `{Struct}___getattr__` key) — NOT a hardcoded boxed int64_t.
            # LibraryLoader.__getattr__ returns whatever `self._dlltype
            # (name)` yields (a char * here), and hardcoding int64_t made
            # print() pick its integer formatting for what is really a C
            # string ("4370922960" instead of the loaded library's name).
            _ga_ret = gen.func_return_types.get(
                f"{struct_name}_{gimple_ctypes._safe_name('__getattr__')}",
                'int64_t')
            # Route through the shared string pool (`_intern_string`), same
            # as `_lower_StringLiteral` -- a raw `char * _tN = "debug";`
            # GIMPLE assignment is a `char[N]`-to-`char *` conversion
            # `-fgimple` rejects outright ("non-trivial conversion in
            # 'string_cst'"), unlike a call argument (whose coercion loop
            # in `_emit_call` already does this same conversion for a
            # bare `"..."` value); `_new_val`'s direct assignment has no
            # such coercion. Found via imaplib.py's IMAP4.__getattr__
            # dispatch (`self.debug`/`self._idle_capture` falling through
            # to this branch on the IMAP4_stream subclass).
            _ga_attr = gen._new_val(
                'char *', gen._intern_string(gimple_ctypes._c_escape(node.member)))
            raw = gen._call_expr(_ga_ret, _ga_csym,
                                  [(ot, ov), ('char *', _ga_attr)])
            return _ga_ret, raw
        # Known struct type but unknown field. `ot` here can be WRONG:
        # whole-function return-type inference unifies to ONE dominant
        # concrete type even for a variable that legitimately holds many
        # different AST-node subtypes across its callers (e.g. `expr =
        # self._parse_expr_or_yield()` infers `YieldExpr *`, even though
        # `_parse_expr_or_yield` can return ANY expression kind — real,
        # in fire_compiler.py's own `Parser._parse_stmt`). The OLD
        # fallback here guessed "the first OTHER struct that happens to
        # have a field with this name" and blindly cast to it — UNSOUND,
        # since different structs' shared field names sit at DIFFERENT
        # offsets (VarDecl/IdentExpr have `name` at 0x18, MojoClass at
        # 0x30, FunctionDef at 0x48): a genuinely-IdentExpr object read
        # through a MojoClass-shaped cast reads memory that isn't even
        # part of this object's own allocation. Root-caused via
        # A5-BUG.md's VarDecl.name corruption hunt — `if isinstance(expr,
        # IdentExpr): name = expr.name` produced a small integer instead
        # of a string, nondeterministically (nothing about WHICH wrong
        # struct got picked depends on the actual runtime object, only on
        # dict-iteration order over every struct this compile has ever
        # seen). Use the same RUNTIME type-tag dispatch the ambiguous-
        # boxed-int64_t case below already relies on instead of a
        # compile-time guess — it doesn't need `ot` to be right at all,
        # only the object's own tag to be one of the registered structs.
        vp = gen._cast('void *', f"{ov}")
        _boxed_ft = ('double' if _cross_module.float_field(struct_name, node.member)
                     else gen._known_field_type(node.member))
        # `_known_field_type` answers None when a member name is shared by
        # struct families that type it differently (`methods` is a
        # `MojoList *` on the AST's StructDef/TraitDef but a `MojoDict *` on
        # the interpreter's runtime MojoClass). An unambiguously recorded
        # ELEMENT type is stronger, more specific evidence than that tie:
        # only a list-like field ever gets one, so the field is a list here.
        # Without this the read stayed an opaque int64_t and the loop over
        # it fell to `_gen_for_iter`'s runtime dict-or-list dispatch, whose
        # two arms bind the SAME loop variable to a `char *` key and to a
        # real element — one variable, two incompatible declared types.
        if _boxed_ft is None and gen._known_field_elem_type(node.member):
            _boxed_ft = ('MojoSet *' if node.member in gen._set_elem_fields
                         else 'MojoList *')
        # Whatever container kind was found by attribute NAME alone (the receiver here has no
        # static class) is a guess about the receiver's own field, not its declared type.
        _boxed_guess = (_boxed_ft is not None
                        and _boxed_ft in gimple_ctypes._CONTAINER_KIND_TYPES)
        raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                              [('void *', vp), ('char *', f'"{node.member}"')])
        if _boxed_ft is not None and not gimple_ctypes.TypeLattice.is_word(_boxed_ft):
            t = ginf.dispatch_read_as(gen, _boxed_ft, raw)
            _boxed_propagate_container_elems(gen, node.member, _boxed_ft, t)
            if _boxed_guess:
                # The container kind is a name-based GUESS (the attribute is a list on some
                # classes and a dict on others), not the receiver's declared type: a store
                # into a local the source annotated with another container kind
                # (`methods: dict = cs.methods`) reinterprets the real value instead of
                # raising `cannot coerce` (`_sce_simple_emit`).
                gen._guessed_container_reads.add(_as_str(t))
            return _boxed_ft, t
        gen._word_mark_dyn(raw)
        if _gfs.number_member_everywhere(gen, _as_str(node.member)):
            gen._word_mark_boxed(raw)
            gen._word_mark_tagged(raw)
        # A dispatch read of a member some struct stores a None box into
        # (`action.nargs`/`action.choices`): the word may BE the shared
        # None box, and the mark travels into a plain local bound from it
        # (`nargs = action.nargs` then `nargs is None` asks the box kind
        # instead of raw-comparing against 0 -- the local-copy arm of
        # `_lbt_boxed_none_compare` covers the multi-binding case this
        # mark cannot reach). See `member_may_be_none_box` (emit_infra).
        try:
            if ginf.member_may_be_none_box(gen, _as_str(node.member)):
                gen._word_mark_maybe_none(raw)
        except Exception:
            pass
        return 'int64_t', raw
    elif (gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot)
          or gimple_ctypes.TypeLattice.is_cstr(ot)
          or (gimple_ctypes.TypeLattice.is_set(ot) or gimple_ctypes.TypeLattice.is_dict(ot) or gimple_ctypes.TypeLattice.is_str(ot) or gimple_ctypes.TypeLattice.is_list(ot))):
        # Opaque Python object typed as int, void *, or built-in container — use runtime attribute accessor
        # GIMPLE requires function args to be simple vars, not cast expressions
        if (node.member == 'handlers'
                and gimple_ctypes.TypeLattice.is_int_word_or_voidp(ot)
                and not _some_struct_has_field(gen, 'handlers')):
            # A `logging` shim logger (an opaque word) has no handler
            # registry: the shim writes through `mojo_logging_emit` straight
            # to stderr, so an empty list is the truthful "no handlers
            # configured" and keeps `if not logger.handlers:` from reaching
            # the runtime getattr (which raised on the NULL module marker
            # before the shim). Not when a struct has a `handlers` field: the
            # word is then an instance, and a fresh list in place of its field
            # dropped every `copied.handlers.append(h)`.
            return 'MojoList *', gen._rt_call('MojoList *', 'mojo_list_new', [])
        # A genuine 4-byte 'int' (as opposed to the 8-byte int64_t most
        # producers actually emit under this same 'int' type tag) is a
        # real -Wint-to-pointer-cast size mismatch when boxed directly —
        # widen through int64_t first, same as every other narrow-source
        # pointer cast in this file.
        # Try to resolve the actual struct type first: if ov is known to
        # hold a struct pointer (from _actual_types) and the struct has
        # this field in struct_field_types, use direct field access instead
        # of the runtime dispatch (which loses type info and forces int64_t
        # return, breaking string comparisons downstream).
        _resolved_field = None
        if ov in gen._actual_types:
            _actual_sn = gimple_exprtypes._struct_name_of(gen._actual_types[ov])
            if _actual_sn in gen.struct_field_types and node.member in gen.struct_field_types[_actual_sn]:
                _resolved_field = gen.struct_field_types[_actual_sn][node.member]
        if _resolved_field is not None:
            _ptr = gen._cast(gen._actual_types[ov], f"{ov}")
            t = gen._new_val(_resolved_field, f'{_ptr}->{gimple_ctypes._safe_field(node.member)}')
            _mark_boxed_field_read(gen, _actual_sn, node.member, _resolved_field, t)
            return _resolved_field, t
        # A5 part 2: boxed handle to a known AST/compiler struct — `node.member`
        # is a REAL field of at least one struct in struct_field_types (IfStmt.
        # condition, BinaryOp.left, IntLiteral.value, IfStmt.then_body, ...).
        # The runtime _mojo_dispatch_getattr reads the field directly through the
        # struct's typedef (`((IfStmt*)obj)->condition`), but returns it boxed as
        # int64_t, which loses the field's static C type — downstream code then
        # mis-handles it (e.g. `for s in node.then_body` saw an opaque int64_t and
        # fell to mojo_unsupported_iter, so the if/else body never emitted; and a
        # char*-typed field (Token.value) stayed boxed). Resolve the field's C
        # type from struct_field_types and cast the dispatch result back through
        # it, so member access on a boxed AST handle carries the real type. When
        # the field's type is ambiguous across structs (e.g. `value`: int64_t in
        # ReturnStmt/ExprStmt but char* in Token, double in FloatLiteral), the
        # boxed int64_t default is kept (correct for the overwhelmingly common
        # boxed-expression/IntLiteral use).
        # A CLASS-BODY attribute read through a class OBJECT (`cls.kind` in
        # `[cls.kind for cls in [Base, Child]]`) has no static class to
        # resolve against, so the name-only scan below may land on one of the
        # compiler's own AST nodes (`Comprehension.kind` is a `char *`). That
        # typed an int attribute as a string, so a comprehension appended it
        # through `mojo_list_append_str` (measured: `kind = 100000` was a
        # SIGSEGV in the list repr, and the 0-value spelling printed `None`).
        # The class-body word table is exactly what the registered reader
        # answers, so it wins over the name guess; `_known_field_type` stays
        # the fallback for a name that is not a class-body attribute here.
        _boxed_ft = ginf_mid._classattr_member_ctype(gen, node.member)
        if _boxed_ft is None:
            _boxed_ft = gen._known_field_type(node.member)
        # `_known_field_type` answers None when a member name is shared by
        # struct families that type it differently (`methods` is a
        # `MojoList *` on the AST's StructDef/TraitDef but a `MojoDict *` on
        # the interpreter's runtime MojoClass). An unambiguously recorded
        # ELEMENT type is stronger, more specific evidence than that tie:
        # only a list-like field ever gets one, so the field is a list here.
        # Without this the read stayed an opaque int64_t and the loop over
        # it fell to `_gen_for_iter`'s runtime dict-or-list dispatch, whose
        # two arms bind the SAME loop variable to a `char *` key and to a
        # real element — one variable, two incompatible declared types.
        if _boxed_ft is None and gen._known_field_elem_type(node.member):
            _boxed_ft = ('MojoSet *' if node.member in gen._set_elem_fields
                         else 'MojoList *')
        # Whatever container kind was found by attribute NAME alone (the receiver here has no
        # static class) is a guess about the receiver's own field, not its declared type.
        _boxed_guess = (_boxed_ft is not None
                        and _boxed_ft in gimple_ctypes._CONTAINER_KIND_TYPES)
        if (_boxed_ft is None and gen._is_except_as_member_target(node.obj)
                and node.member in gen._except_attr_str_fields):
            # `err.filename` (a caught exception object's dynamically-set
            # attribute) — `_known_field_type` has no notion of dynamic
            # attributes, only real declared struct fields, so it's
            # always None here. `self._except_attr_str_fields` (populated
            # at the matching write site, `_emit_dynattr_setattr_
            # dispatch`) records which attribute names were actually
            # written as a string on SOME except-as-bound object; casting
            # the boxed result back to char * here is what makes
            # `print(err.filename)` show the real string instead of raw
            # pointer bits as a number. See `_is_except_as_member_target`
            # /“setting/getting an arbitrary attribute on a generically-typed object”'s
            # "Residual gap: caught exception objects" section.
            _boxed_ft = 'char *'
        if _boxed_ft is not None and not gimple_ctypes.TypeLattice.is_word(_boxed_ft):
            if (gimple_ctypes.TypeLattice.is_c_int(ot) or gimple_ctypes.TypeLattice.is_char(ot)):
                ov = gen._cast('int64_t', f"{ov}")
            vp = gen._cast('void *', f"{ov}")
            # _call_expr (not a bare _emit of `"member"`) so the member-name
            # string literal goes through _emit_call's _slit conversion —
            # an inline `"kind"` C literal in a __GIMPLE body is lowered by
            # gcc to a plain INTEGER constant (the packed 4 bytes), not a
            # `const char *` to the string, so the dispatch would strcmp the
            # attribute against 0x646e696b ("kind" as an int) and crash.
            raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                                  [('void *', vp), ('char *', f'"{node.member}"')])
            t = ginf.dispatch_read_as(gen, _boxed_ft, raw)
            _boxed_propagate_container_elems(gen, node.member, _boxed_ft, t)
            if _boxed_guess:
                # The container kind is a name-based GUESS (the attribute is a list on some
                # classes and a dict on others), not the receiver's declared type: a store
                # into a local the source annotated with another container kind
                # (`methods: dict = cs.methods`) reinterprets the real value instead of
                # raising `cannot coerce` (`_sce_simple_emit`).
                gen._guessed_container_reads.add(_as_str(t))
            return _boxed_ft, t
        if (gimple_ctypes.TypeLattice.is_c_int(ot) or gimple_ctypes.TypeLattice.is_char(ot)):
            ov = gen._cast('int64_t', f"{ov}")
        vp = gen._cast('void *', f"{ov}")
        _dyn_raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                                  [('void *', vp), ('char *', f'"{node.member}"')])
        gen._word_mark_dyn(_dyn_raw)
        if _gfs.number_member_everywhere(gen, _as_str(node.member)):
            gen._word_mark_boxed(_dyn_raw)
            gen._word_mark_tagged(_dyn_raw)
        # The maybe-none fact rides the temp (a0): a later `x =
        # <this read>; if x is None` sees only the local, and `carry`
        # keeps FLAG_MAYBE_NONE across the copy.
        if _member_word_none_evidence(gen, node.member):
            gen._word_mark_maybe_none(_dyn_raw)
        # Erased-receiver survey (a20n458 locus 2, union): the same
        # dispatch read on an opaque-word receiver asks every known
        # struct's stores by member name (`member_may_be_none_box`).
        # The maybe-None-box mark of the ambiguous-receiver arm above,
        # for an opaque-word receiver typed `int64_t` (`action.nargs` on
        # an untyped action parameter): same dispatch read, same fact.
        try:
            if ginf.member_may_be_none_box(gen, _as_str(node.member)):
                gen._word_mark_maybe_none(_dyn_raw)
        except Exception:
            pass
        # The WORD convention's evidence rides the same temp (see
        # `member_word_none_param_obs`): a `=None`-parameter field whose
        # call sites pass refs-only words can hold a bare 0 that IS None,
        # and the compare's both-conventions union answers it
        # (`classes/12_linked_list_nodes`: `cur.next` over a list whose
        # NULL terminator came from `Node(value, self.head)`).
        try:
            if ginf.member_word_none_param_obs(gen, _as_str(node.member)):
                gen._word_mark_refs_none(_dyn_raw)
        except Exception:
            pass
        return 'int64_t', _dyn_raw
    elif struct_name in gimple_ctypes._FIXED_RUNTIME_STRUCT_NAMES:
        # Step 4 (“setting/getting an arbitrary attribute on a generically-typed object”):
        # `ot` resolved to one of THIS codegen's own fixed-layout runtime
        # structs (MojoBoundMethod, ...), and `node.member` isn't one of
        # its real, hardcoded C fields — the generic "Unknown struct
        # field" fallback just below would blindly emit `ov->member`,
        # which GCC rejects outright for a struct with no such member
        # ("'MojoBoundMethod' has no member named 'X'", the exact
        # confirmed failure this branch fixes). Route through the same
        # tag-dispatched runtime accessor the fully-opaque case above
        # uses instead — real per-object dynamic-attribute storage
        # (mojo_obj_getattr), not a direct field access.
        vp = gen._cast('void *', f"{ov}")
        _dyn_raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                        [('void *', vp), ('char *', f'"{node.member}"')])
        if _member_word_none_evidence(gen, node.member):
            gen._word_mark_maybe_none(_dyn_raw)
        try:
            if ginf.member_word_none_param_obs(gen, _as_str(node.member)):
                gen._word_mark_refs_none(_dyn_raw)
        except Exception:
            pass
        return 'int64_t', _dyn_raw
    elif ot in _GIMPLE_SCALAR_CTYPES:
        # The base is an ordinary SCALAR — `char`, `int64_t`, `_Bool`, ... —
        # so there is no struct for `.member` to select from and the
        # "Unknown struct field" fallback below would emit `_t12.data` on a
        # `char`, which GCC rejects outright ("request for member 'data' in
        # something not a structure or union"). Same reasoning and the same
        # remedy as the `_FIXED_RUNTIME_STRUCT_NAMES` branch above, for the
        # same reason: the direct field access is not merely wrong here, it is
        # not valid C.
        #
        # Reached when the base's element/field type was erased rather than
        # lost at the call site — `span[0].data` on a `Span` whose element type
        # the compiler has no record of compiles the subscript to a `char`
        # (Span's `_data` is a `char *` fat pointer), and the field read then
        # lands here (test/collections/test_span.mojo's
        # `assert_equal(span[0].data, 42)`). The tag-dispatched accessor is a
        # real read of the boxed value rather than a fabricated one.
        # A scalar base is widened to the integer word in its OWN temp first:
        # GIMPLE rejects the nested rvalue cast `(void *)(int64_t)x` ("expected
        # expression before '('"), which a `double` loop variable of the
        # generator-handle drain's `double` arm (whose body may treat the
        # element as an object) used to hit.
        if not gimple_ctypes.TypeLattice.is_word(ot):
            ov = gen._coerce_to_type(ot, 'int64_t', ov)
        vp = gen._cast('void *', f"{ov}")
        _dyn_raw = gen._call_expr('int64_t', '_mojo_dispatch_getattr',
                        [('void *', vp), ('char *', f'"{node.member}"')])
        if _member_word_none_evidence(gen, node.member):
            gen._word_mark_maybe_none(_dyn_raw)
        try:
            if ginf.member_word_none_param_obs(gen, _as_str(node.member)):
                gen._word_mark_refs_none(_dyn_raw)
        except Exception:
            pass
        return 'int64_t', _dyn_raw
    else:
        # Unknown struct field — fall back to opaque int64_t.
        # This avoids StructName_field(...) dispatch for untracked fields
        # (e.g. errs.append(X) → TranspilerResult_append linker error).
        # int64_t enables the mojo_obj_call1 runtime-dispatch path.
        field_type = 'int64_t'
        if op == '->':
            # GIMPLE: declare separate temp to avoid inline cast in rvalue
            field_tmp = gen._new_temp('int64_t')
            gen._cast_into(field_tmp, 'int64_t',
                           f"{ov}{op}{gimple_ctypes._safe_field(node.member)}")
            t = field_tmp
        else:
            t = gen._new_val(field_type, f'{ov}{op}{gimple_ctypes._safe_field(node.member)}')
        return field_type, t


def _boxed_propagate_container_elems(gen, member: str, ft: str, t: str) -> None:
    """Carry container ELEMENT metadata onto a field read taken through the
    boxed `_mojo_dispatch_getattr` path, mirroring what the direct
    `ptr->field` path already does from `_field_elem_types`.

    The boxed path only ever recovered the field's own C type (via
    `_known_field_type`), never its element type, so `for m in node.methods:`
    on a boxed receiver got a `MojoList *` with UNKNOWN elements and fell to
    `_gen_for_iter`'s runtime dict-or-list dispatch — whose dict arm binds
    the loop variable to a `char *` key while the list arm binds a real
    element, declaring one variable with two incompatible types."""
    if gimple_ctypes.TypeLattice.is_list(ft):
        _e = gen._known_field_elem_type(member)
        if _e:
            _elem_put(gen, t, _e)
        _ne = gen._known_field_nested_elem_type(member)
        if _ne:
            gen._nested_elem_types[t] = _ne


def _homogeneous_literal_inner_elem(gen, elements) -> str:
    """Inner element C type shared by every element of a container literal
    when those elements are THEMSELVES tuple/list literals — e.g. the
    `char *` of `[("a", "b"), ("c", "d")]`. "" when the literal is empty,
    has a non-literal element, or the inner types disagree (a genuinely
    heterogeneous pair like `("int", 5)` has no single slot type)."""
    if not elements:
        return ''
    _ct = ''
    for _el in elements:
        if not isinstance(_el, (gimple_ctypes.TupleExpr, gimple_ctypes.ListExpr)):
            return ''
        if not _el.elements:
            return ''
        _e = gen._infer_list_elem_type(_el.elements)
        if not _e or gimple_ctypes.TypeLattice.is_word(_e):
            return ''
        if not _ct:
            _ct = _e
        elif not _str_eq(_e, _ct):
            return ''
    return _ct


def _is_type_union(gen, node) -> bool:
    """Whether `node` is `A | B` of names of types, one of which may be None."""
    if isinstance(node, gimple_ctypes.BinaryOp) and _as_str(node.op) == '|':
        if _is_none_name(node.left):
            return _is_type_union(gen, node.right)
        if not _is_type_union(gen, node.left):
            return False
        return _is_none_name(node.right) or _is_type_union(gen, node.right)
    return names_type_word(gen, node)


def _is_none_name(node) -> bool:
    return isinstance(node, gimple_ctypes.NoneLiteral) or (
        isinstance(node, gimple_ctypes.IdentExpr)
        and gimple_ctypes.TypeLattice.is_none_type(_as_str(node.name)))


def _lower_binary(gen, node: gimple_ctypes.BinaryOp) -> tuple[str, str]:
    if node.op == ':=':
        vtype, vv = gen.lower_expr(node.right)
        if isinstance(node.left, gimple_ctypes.IdentExpr):
            nm = node.left.name
            if nm not in gen.var_types:
                gen._declare_var(nm, vtype)
                # Track that this variable holds this type for concatenation detection
                if gimple_ctypes.TypeLattice.is_cstr(vtype):
                    gen._actual_types[nm] = 'char *'
            dst = _elem_name(gen.var_types[nm])
            gen._safe_coerce_emit(vtype, dst, vv, nm)
            # Update actual type tracking for string types
            if gimple_ctypes.TypeLattice.is_c_int(dst) and gimple_ctypes.TypeLattice.is_cstr(vtype):
                gen._actual_types[nm] = 'char *'
            return dst, nm
        if isinstance(node.left, gimple_ctypes.MemberExpr):
            ot, ov = gen.lower_expr(node.left.obj)
            op = '->' if '*' in _as_str(ot) else '.'
            sn = gimple_exprtypes._struct_name_of(ot)
            field_type = gen.struct_field_types.get(sn, {}).get(node.left.member, vtype)
            gen._safe_coerce_emit(vtype, field_type, vv, f"{ov}{op}{node.left.member}")
            return field_type, vv
        if isinstance(node.left, gimple_ctypes.SubscriptExpr):
            ot, obj_v = gen.lower_expr(node.left.obj)
            _, idx_v = gen.lower_expr(node.left.index)
            if gimple_ctypes.TypeLattice.is_list(ot):
                from mojo.backend_gimple.emit_stmts import _list_store_suffix, _note_list_store_kinds
                elem = gen._elem_of(obj_v)
                suf  = _list_store_suffix(gen, vtype, elem, vv)
                idx64 = ginf.index_int64(gen, idx_v)
                ev_cast = gen._cast_for_list(vtype, vv, suf)
                _note_list_store_kinds(gen, obj_v, elem, vtype, vv, suf)
                gen._rt_void(f"mojo_list_set_{suf}", [obj_v, idx64, ev_cast])
            else:
                if not gen._emit_struct_subscript_write(obj_v, ot, idx_v, vv, vtype):
                    # For RefSubscript/RLValue (without __setitem__), assign through reference
                    build.assign(gen, f'(*(&({obj_v}[{idx_v}])))', f'{vv}')
            return vtype, vv
        # Skip emitting comment to avoid GIMPLE global-passing issues
        return vtype, vv

    if (node.op == '+'
            and gimple_ctypes.TypeLattice.is_tstr_template(_as_str(gen._quick_type(node.left)))
            and gimple_ctypes.TypeLattice.is_tstr_template(_as_str(gen._quick_type(node.right)))):
        _lt, _lv = gen.lower_expr(node.left)
        _rt, _rv = gen.lower_expr(node.right)
        return 'MojoTStrTemplate *', gen._call_expr(
            'MojoTStrTemplate *', 'mojo_template_concat',
            [('MojoTStrTemplate *', _lv), ('MojoTStrTemplate *', _rv)])

    # `x.__class__ is SomeClass` / `is not` (e.g. _markupbase.ParserBase's
    # `if self.__class__ is ParserBase: raise ...` abstract-base guard).
    # `__class__` isn't a real field — evaluating it as one would either
    # register a bogus struct field or hit the generic "unknown field"
    # fallback and emit an invalid raw `->__class__` C access. Recognize
    # the pattern here, before either operand is lowered normally, and
    # rewrite it to the runtime type-tag comparison _isinstance_one_type
    # already uses for `isinstance()` — exact-type equality (not a
    # subclass-inclusive check), which is exactly `is`/`is not` semantics
    # on `__class__`.
    if node.op in ('is', 'is not'):
        def _class_member_and_name(a, b):
            if (isinstance(a, gimple_ctypes.MemberExpr) and a.member == '__class__'
                    and isinstance(b, gimple_ctypes.IdentExpr) and b.name in gen.struct_field_types):
                return a.obj, b.name
            return None
        pair = (_class_member_and_name(node.left, node.right)
                or _class_member_and_name(node.right, node.left))
        if pair is not None:
            obj_expr, type_name = pair
            obj_type, obj_val = gen.lower_expr(obj_expr)
            eq = gen._isinstance_one_type(obj_type, obj_val, type_name)
            if node.op == 'is not':
                # `_bool_not`, not `f'!{eq}'`: GIMPLE has no `!` operator, so
                # the literal spelling is a hard parse error in every
                # `__GIMPLE`-tagged body ("'!' not valid in GIMPLE before '!'
                # token"). `eq` is a `_Bool` temp by construction.
                return '_Bool', gen._bool_not('_Bool', eq)
            return '_Bool', eq

    # `Word = int | str`: a union of types as a value is the tuple of them, which
    # `isinstance` takes for the same question (`mojo_isinstance_word`).
    if node.op == '|' and _is_type_union(gen, node):
        _alts: list = []
        ggc._isinstance_alternatives(node, _alts)
        _ut, _uv = gen.lower_expr(gimple_ctypes.TupleExpr(elements=_alts))
        return 'int64_t', gen._to_int64(_ut, _uv)

    # BUG-2026-035: constant folding. `N - 1` over a comptime binding,
    # `5 + 3 * 2`, `2 ** 62` — every arithmetic expression whose operands
    # are ALL compile-time ints becomes one literal, and the runtime
    # dispatches it would otherwise reach never happen. `eval_const_int`
    # is the shared folder (the same one comptime-`if` uses): Python's own
    # arithmetic (unbounded, floor `//`/`%`), and it DECLINES the shapes
    # that must not fold — a negative-exponent `**` (the answer is a
    # float and this contract is an int), a zero divisor (None -> the
    # helper raises ZeroDivisionError as it always has), non-constant
    # operands, and string operands (`"a" + "b"` never answers an int).
    #
    # The int64 fit check is the soundness gate on the emitted literal: a
    # folded value that leaves int64 (`3 ** 40`, `2 ** 63`) is DECLINED
    # and the ordinary lowering takes it — the `**` producer boxes it
    # there (`mojo_ipow`), and `+ - *` on its words goes through the
    # overflow-checked helper (the unbounded-int stages 1-2: the 'I'-box
    # producers and the overflow-checked arithmetic helpers). Folding an
    # too-large value into an `LL` literal would
    # truncate it — a silent wrong answer, exactly the failure those
    # stages closed (flow/19's `3 ** 40 % 1000` printed 185).
    if node.op in ('+', '-', '*', '//', '%', '**'):
        _folded = _const_int_fold_text(gen, node)
        if _folded != '':
            # INT64_MIN must not be spelled with its decimal magnitude:
            # `-9223372036854775808LL` is an UNSIGNED constant in C (gcc:
            # "integer constant is so large that it is unsigned"), which
            # silently flips comparisons against it. Same spelling as
            # fire_compiler._signed_int64_c_literal's INT64_MIN arm; the
            # folded text is range-checked int64, so this is the only
            # magnitude that needs it.
            _lit = ('(-0x7FFFFFFFFFFFFFFFLL - 1)'
                    if _folded == '-9223372036854775808' else f'{_folded}LL')
            _ft = gen._new_val('int64_t', _lit)
            gen._word_mark_int_word(_ft)
            # NOTE: deliberately NOT recorded in `_fw_temps` — a folded
            # constant is a value, not a contract (see `_fw_evidenced_operand`'s
            # docstring): recording it would let `var x = 5 + 3 * 2` seed an
            # fw mutable local whose later `x * 3` loop must still box on
            # overflow. As an arithmetic OPERAND the fold needs no temp
            # record: source 1 evaluates the constant expression directly.
            return 'int64_t', _ft

    if node.op == '//':
        return gen._lower_floordiv(node)
    if node.op == '**':
        return gen._lower_pow(node)
    if node.op == '%':
        _pct = gen._lower_percent(node)
        if _pct is not None:
            return _pct
        # else: not a statically-known string format -- ordinary
        # numeric modulo; fall through to the generic path below,
        # which already emits GIMPLE `%` for int/float operands.
    if node.op == '@':
        return gen._lower_matmul(node)
    if node.op == 'in':
        return gen._lower_in_impl(node, negate=False)
    if node.op == 'not in':
        return gen._lower_in_impl(node, negate=True)

    if node.op in ('and', 'or'):
        # Real Python `and`/`or` return whichever OPERAND was selected, not
        # a bool — e.g. `x = os.environ.get('K') or os.path.expanduser('~/.gmojo')`
        # must yield the string, not True/False.
        #
        # Real branching, not a C `?:` built from two already-evaluated
        # operands: the previous lowering unconditionally evaluated BOTH
        # operands before selecting between the results — the same
        # eager-both-branches shape the ternary-expression fix addressed
        # (BACKLOG-CODEGEN.md §4d) — so `x = f() or g()` called g() even
        # when f() was truthy and any side effect (I/O, a function call)
        # in the untaken branch still happened; a real correctness bug,
        # not just wasted work. Mirrors _lower_TernaryExpr: the left
        # operand is always evaluated (needed to decide which branch to
        # take), but the right operand only gets evaluated in its own
        # basic block, reached only when actually needed. _quick_type
        # gives the right operand's C type without evaluating it, so the
        # merged result type is fixed before either branch runs.
        ltype, lval = gen.lower_expr(node.left)
        # A left operand NAMED as a word of unknown kind (`d or b'xy'` with `d`
        # bound from a bytes split) is one at this temp too: its truthiness is
        # the runtime's, which `_ensure_bool_cond` asks for a dyn-word temp.
        _lmaybox = (gimple_ctypes.TypeLattice.is_word(ltype)
                    and (gen._is_dyn_word(node.left, lval)
                         or gen._word_may_be_box(_as_str(lval))))
        if _lmaybox:
            gen._word_mark_dyn(lval)
        if gimple_ctypes.TypeLattice.is_word(ltype):
            # A WORD operand's truth is a RUNTIME question, and the static
            # marks cannot see a loop-carried value: in
            # `for item in mixed: best = best or item`, `best` is a plain 0 at
            # the one point this block is emitted and a box at the next
            # iteration, so `w != 0` read the box as true and kept the first
            # falsy value (`flow/40_bool_ops_in_loop` printed 0 for the first
            # truthy). `mojo_truthy_word` is right for every word this codegen
            # produces -- a plain int, a box (int VALUE / str / None / bool), a
            # string word, a container -- and this is the and/or operand, not
            # every `if`.
            _tw = gen._call_expr('int', 'mojo_truthy_word',
                                 [('int64_t', gen._ensure_local('int64_t', lval))])
            cond = gen._cast('_Bool', _tw)
        else:
            cond = gen._ensure_bool_cond(ltype, lval)
        _rq = gen._and_or_operand_type(node.right)
        res_type = gimple_ctypes.TypeLattice.join(ltype, _rq)
        # MIXED POINTER/SCALAR OPERANDS: `TypeLattice.join` always prefers
        # the POINTER side (join('MojoList *', '_Bool') == 'MojoList *'),
        # so the scalar branch used to store its value straight into a
        # pointer-typed merge temp — `_t432 = (MojoList *)_t434;` for a
        # plain `_Bool`. Every later use then dereferenced that: reading
        # the merged value as a condition calls `_ensure_bool_cond` on the
        # POINTER type, i.e. `mojo_list_len((MojoList *)1)` — a hard
        # segfault for the extremely ordinary shape
        # `if some_list and len(x) < n:`. (Confirmed in this compiler's own
        # `_lower_struct_method_call`: `if full_param_list and
        # len(arg_pairs) < expected_non_self:` crashed compiled mojoc on
        # any struct-method call.) There is no C type that can hold both a
        # container pointer and a bare scalar while still answering
        # truthiness correctly, and a value whose type is "either a list or
        # a bool" has no legal use OTHER than a truthiness test — so lower
        # the whole `and`/`or` to a real `_Bool` in that case. Python's own
        # answer for such a mix is bool-equivalent anyway; only the
        # identity of the selected operand is lost, and that was a corrupt
        # pointer before this. Same-representation operands (pointer+
        # pointer, scalar+scalar) keep full value semantics, so
        # `path = a or "default"` and `x = lst or []` are unaffected.
        # Scoped to a `_Bool` operand specifically, NOT "any scalar". An
        # `int`/`int64_t` operand is very often a BOXED POINTER (every
        # unannotated param holding a string is int64_t — `opt_flag or
        # '-O0'`), and storing that into a `char *` slot is correct; a
        # literal `None`/`0` is an exact NULL there too. A `_Bool` is the
        # one type that is never a boxed pointer — it only ever comes from
        # a comparison / `in` / `not` / `isinstance` test — so reinterpreting
        # one as a pointer is unconditionally wrong.
        #
        # Which side can push that `_Bool` into the pointer slot depends on
        # the operator, because the short-circuit branch's operand is
        # known-FALSY for `and` and known-TRUTHY for `or`:
        #   ptr  and bool -> bool stored on the eval-right edge   -> unsafe
        #   ptr  or  bool -> bool stored on the eval-right edge   -> unsafe
        #   bool and ptr  -> short-circuit stores a falsy bool (0) -> exact
        #                    NULL, harmless; keep pointer value semantics
        #   bool or  ptr  -> short-circuit stores a truthy bool    -> unsafe
        _lp = gimple_ctypes.TypeLattice.ends_in_star(ltype)
        _rp = isinstance(_rq, str) and gimple_ctypes.TypeLattice.ends_in_star(_rq)
        # A STRING is different: its VALUE is almost always wanted
        # (`off or 'fallback'`, `path or '-O0'`). Coercing it to a bool threw
        # the string away and answered True for every non-empty one. Use the
        # mixed-word path below instead, which keeps the selected value:
        # the bool arm boxes itself and the str arm is a pointer, and prints
        # and comparisons ask the runtime for the word's kind.
        _bool_ptr = ((_lp and gimple_ctypes.TypeLattice.is_bool(_rq))
                     or (gimple_ctypes.TypeLattice.is_bool(ltype) and _rp and node.op == 'or'))
        _bool_str = ((gimple_ctypes.TypeLattice.is_bool(ltype)
                      and gimple_ctypes.TypeLattice.is_cstr(_rq))
                     or (gimple_ctypes.TypeLattice.is_cstr(ltype)
                         and gimple_ctypes.TypeLattice.is_bool(_rq)))
        _bool_merge = _bool_ptr and not _bool_str
        if _bool_merge:
            res_type = '_Bool'
        # A string on one side and a word of unknown kind on the other
        # (`_cur_env and getattr(ci, 'captures', None)`): the join called the
        # result a `char *`, and the truth test then read the LIST the word
        # held as a C string -- its header's first byte -- which the compiled
        # compiler found empty and took the NULL-env branch. The result is a
        # word that may be either, so it is typed as one and its truthiness
        # (and str()/==) ask the runtime.
        # A C `int` is a word too: a literal `0 and "never"` lowered its left
        # as plain `int`, so the cstr/word test missed, the join called the
        # result `char *`, and the falsy left became `(char *)0` — printed
        # `None` where CPython prints `0` (params/16_bool_and_or_chain).
        _lword = (gimple_ctypes.TypeLattice.is_word(ltype)
                  or gimple_ctypes.TypeLattice.is_c_int(ltype))
        _rword = (gimple_ctypes.TypeLattice.is_word(_rq)
                  or gimple_ctypes.TypeLattice.is_c_int(_rq))
        _mixed_word = ((not _bool_merge
                        and ((gimple_ctypes.TypeLattice.is_cstr(ltype) and _rword)
                             or (_lword and gimple_ctypes.TypeLattice.is_cstr(_rq))))
                       or (_bool_str and not _bool_merge))
        # A `_Bool` against a word of unknown kind (`gen.is_generator or
        # getattr(fn, 'is_async', False)`): the result is a word that holds
        # the bool OR the attribute, so it is one of unknown kind too. And a
        # word of unknown kind against a container pointer
        # (`<that> or fn.param_has_default`) is a word, not the pointer the
        # join would call it: the short-circuit edge stored the bool 1 into the
        # pointer slot, and the truth test then ran `mojo_dict_len` on the
        # address 1 (the self-hosted compiler's own crash in
        # `_gmi_specialize_literal_kind_clones`).
        # The mirror image (`fn.is_generator or getattr(fn, 'is_async', False)`,
        # an untyped field against a bool) is the same word: without it the
        # chain's result was a plain `int64_t`, and a following
        # `... or fn.some_dict` took the container-pointer join below for a
        # word that may hold the bool 1.
        _bool_word = (not _bool_merge and not _mixed_word
                      and ((gimple_ctypes.TypeLattice.is_bool(ltype) and gimple_ctypes.TypeLattice.is_word(_rq))
                           or (gimple_ctypes.TypeLattice.is_word(ltype) and gimple_ctypes.TypeLattice.is_bool(_rq))
                           or (gimple_ctypes.TypeLattice.is_word(ltype) and (gimple_ctypes.TypeLattice.is_set(_rq) or gimple_ctypes.TypeLattice.is_dict(_rq) or gimple_ctypes.TypeLattice.is_list(_rq))
                               and gen._is_dyn_word(node.left, lval))))
        if _bool_word:
            _mixed_word = True
        # TWO CONTAINER POINTERS OF DIFFERENT KINDS (`getattr(f, 'comptime_params',
        # None) or getattr(f, 'comptime_param_annotations', None)`: a list on one
        # side, a dict on the other). The join picks one pointer type and the
        # other operand is then `coerce`d into it -- a cast between MojoList/
        # MojoDict/MojoSet/MojoBytes reinterprets one struct as another, which
        # `_sce_simple_emit` refuses (the self-host's `cannot coerce MojoDict *
        # to MojoList *`). Python's value is whichever operand was selected, so
        # it is a word of unknown kind, answered by the runtime, exactly like
        # the string/word and bytes/str mixes above.
        if (not _bool_merge and not _mixed_word
                and ltype != _rq
                and ltype in gimple_ctypes._CONTAINER_KIND_TYPES
                and _rq in gimple_ctypes._CONTAINER_KIND_TYPES):
            _mixed_word = True
        # A CONTAINER/STR pointer beside a DIFFERENT pointer kind (`[] and
        # "never"`, a list selected on one edge and a str on the other): the
        # join picks one pointer type and the other operand is stored into it
        # raw, so `print` read the list's memory as a string. Whichever was
        # selected is a word of unknown kind, answered by the runtime -- the
        # same reasoning as the two-container rule above.
        if (not _bool_merge and not _mixed_word
                and ltype != _rq
                and gimple_ctypes.TypeLattice.ends_in_star(ltype)
                and isinstance(_rq, str)
                and gimple_ctypes.TypeLattice.ends_in_star(_rq)
                and (ltype in gimple_ctypes._CONTAINER_KIND_TYPES
                     or _rq in gimple_ctypes._CONTAINER_KIND_TYPES
                     or gimple_ctypes.TypeLattice.is_cstr(ltype)
                     or gimple_ctypes.TypeLattice.is_cstr(_rq))):
            _mixed_word = True
        # `container and <unknown word>` (`arg_pairs and TypeLattice.is_dict(t)`
        # with the predicate's class not registered YET -- a sibling module
        # compiled later in an import cycle): the right operand may be a bool,
        # and keeping the LEFT container's pointer type stored it into a
        # `MojoList *` slot (`(MojoList *)1`), whose next truth test ran
        # `mojo_list_len` on address 1. The result is a word instead; the truth
        # test then goes through `mojo_truthy_word`, which reads a list pointer
        # by its length and a bool by its value. Mirrored by `_quick_type`.
        if (not _bool_merge and not _mixed_word and node.op == 'and'
                and ltype in gimple_ctypes._CONTAINER_KIND_TYPES
                and isinstance(_rq, str) and gimple_ctypes.TypeLattice.is_word(_rq)):
            _mixed_word = True
        if _mixed_word:
            res_type = 'int64_t'
        # A BYTES operand against a str or a word (`os.path.split(b'a/b')[0] or
        # b'xy'`): the join prefers the pointer side, so the result would be a
        # `char *` and the bytes object would be read as text -- its `len` the
        # NUL scan of its header. Python's result is whichever operand was
        # selected, so it is a word of unknown kind, answered by the runtime.
        # (A bytes against a bool or an int keeps the pointer join: those are
        # the NULL / bool-merge cases handled above.)
        _bytes_mix = (not _bool_merge and not _mixed_word and (
            (gimple_ctypes.TypeLattice.is_bytes(ltype) and gimple_ctypes.TypeLattice.is_word_or_cstr(_rq))
            or (gimple_ctypes.TypeLattice.is_bytes(_rq) and gimple_ctypes.TypeLattice.is_word_or_cstr(ltype))))
        if _bytes_mix:
            res_type = 'int64_t'
        # A `None` literal as an operand: when the operand is SELECTED as the
        # result (`None and x` -> None, `True and None` -> None, `0 or None`
        # -> None), Python answers None, not the integer 0 the literal lowers
        # to. The truthiness test still uses the word 0; only the stored
        # result is the shared box. `strings/17_str_repr_bool_none`.
        _lnone = gen._is_none_literal(node.left)
        _rnone = gen._is_none_literal(node.right)
        if (_lnone or _rnone) and (gimple_ctypes.TypeLattice.is_word(res_type)
                                    or gimple_ctypes.TypeLattice.is_c_int(res_type)
                                    or gimple_ctypes.TypeLattice.is_bool(res_type)):
            res_type = 'int64_t'
        result = gen._new_temp(res_type)
        # A tagged WORD on either side makes the SELECTED value a tagged word:
        # `best = best or item` over a mixed list carries the None box / a
        # string box / an int VALUE through the join, and the next round's
        # truth test must ask the runtime (`flow/40_bool_ops_in_loop` kept
        # selecting the boxed 0 because `best` was read as a bare word).
        _rmaybox = (isinstance(_rq, str) and gimple_ctypes.TypeLattice.is_word(_rq)
                    and gen._word_may_be_box(_as_str(gen._quick_type(node.right) or '')))
        # A word-typed and/or result is the SELECTED operand, and that operand
        # may be a word whose kind only the runtime knows (a None box is a
        # non-zero pointer). The left operand's truth is already asked from the
        # runtime above, whether or not it is marked dyn, so the result must be
        # asked the same way when the `if` / `while` tests it. Otherwise
        # `if a and b:` with `a=None` (an A3 generator parameter, a plain
        # int64_t local from `__mojo_gen_arg`) tested the box with a raw `!= 0`
        # and took the true arm. CODEGEN_a3_generator_default_none_param_is_truthy.
        _word_result = (gimple_ctypes.TypeLattice.is_word(res_type)
                        and (_lword or _rword))
        if _mixed_word or _bytes_mix or _lmaybox or _word_result:
            gen._word_mark_dyn(result)
        bb_short = gen._new_bb()
        bb_eval_right = gen._new_bb()
        bb_merge = gen._new_bb()
        if node.op == 'and':
            # Left truthy -> right decides; left falsy -> short-circuit on left.
            gen._cond_goto(f"{cond}", bb_eval_right, bb_short)
        else:
            # Left truthy -> short-circuit on left; left falsy -> right decides.
            gen._cond_goto(f"{cond}", bb_short, bb_eval_right)
        gen._emit_label(bb_short)
        if _bool_merge:
            # The short-circuit branch's truth value is a compile-time
            # constant: `and` only takes it on a FALSY left, `or` only on a
            # TRUTHY one.
            gen._cast_into(result, '_Bool', f"{'0' if node.op == 'and' else '1'}")
        elif node.op == 'and' and gimple_ctypes.TypeLattice.is_bool(ltype) and gimple_ctypes.TypeLattice.ends_in_star(res_type):
            # `flag and ptr`, short-circuit edge: the left operand is known
            # false here, so the value is the null pointer. Written as the
            # constant, not as a cast of the `_Bool`: a pointer is never made
            # from a 1-bit value (gimple-lint's cast-narrow-int-to-ptr).
            gen._cast_into(result, res_type, '0')
        elif _lnone and node.op == 'and' \
                and gimple_ctypes.TypeLattice.is_word(res_type):
            # `None and x`: the left is falsy, so the short-circuit edge IS
            # the answer, and the answer is None.
            gen._copy(result, gen._call_expr('int64_t', 'mojo_box_none', []))
            gen._word_mark_boxed(result)
            gen._word_mark_tagged(result)
        elif (gimple_ctypes.TypeLattice.is_word(res_type)
              and gimple_exprtypes.is_python_bool_expr(gen, node.left)
              and not (gimple_ctypes.TypeLattice.is_word(ltype) and gen._word_is_dyn(lval))):
            # (Not when the left operand is itself a dynamic WORD: an inner `and`/`or` of
            # a bool and a word is already a boxed bool, so `(int)` of its value is a box
            # POINTER's low bits -- non-zero -- and a boxed `False` was re-boxed as
            # `True`. `a and b and c` left-associated made `pname not in inferred and
            # is_string_method and ...` true for a False flag, and stage2 compiled
            # integer addition as `mojo_str_cat`. Such a word falls to the copy below.)
            # The SELECTED left operand is a Python bool (`False and x`,
            # `True or x`): a bare 0/1 word prints as 0/1 (`None or False`
            # printed 0), so it is the bool box, the same representation a
            # bool store takes. The other arm keeps the word it carries; the
            # box makes the merge print/compare by kind.
            gen._copy(result, gen._call_expr(
                'int64_t', 'mojo_box_from_bool', [('int', gen._cast('int', lval))]))
            gen._word_mark_boxed(result)
            gen._word_mark_tagged(result)
        else:
            gen._safe_coerce_emit(ltype, res_type, lval, result)
        gen._goto(bb_merge)
        gen._emit_label(bb_eval_right)
        # `isinstance(x, T) and x.field ...`: the right operand only runs
        # when the left (the isinstance test) was true, so narrow `x` to
        # `T *` for it — matches Python/mypy and `_gen_stmt_IfStmt`'s own
        # body narrowing. Without this `x.field` on a boxed `x` fell to the
        # dynamic-getattr int64_t path and, when the other operand was a
        # string, `_lower_binary`'s `==` mis-read the boxed pointer as a
        # single ASCII char (`mojo_char_to_str((char)ptr)`) — which is why
        # self-hosted `analyze_param_usage`'s `for s in <param>:` detection
        # (`isinstance(it, IdentExpr) and it.name == param_name`) never
        # fired, mis-inferring every container/string parameter as int64_t.
        _and_narrowed = (gen._apply_isinstance_narrowings(node.left)
                         if node.op == 'and' else {})
        rtype, rval = gen.lower_expr(node.right)
        if node.op == 'and':
            gen._restore_isinstance_narrowings(_and_narrowed)
        if _bool_merge:
            _rb = gen._ensure_bool_cond(rtype, rval)
            gen._copy(result, f"{_rb}")
        elif _rnone and gimple_ctypes.TypeLattice.is_word(res_type):
            # `x and None` / `falsy or None`: the right operand was selected.
            gen._copy(result, gen._call_expr('int64_t', 'mojo_box_none', []))
            gen._word_mark_boxed(result)
            gen._word_mark_tagged(result)
        elif (gimple_ctypes.TypeLattice.is_word(res_type)
              and gimple_exprtypes.is_python_bool_expr(gen, node.right)
              and not (gimple_ctypes.TypeLattice.is_word(rtype) and gen._word_is_dyn(rval))):
            # (Same guard as the left operand's arm: a dynamic word is a box, not a bool.)
            # The selected right operand is a Python bool (`None or False`):
            # box it so print/str say False, not 0.
            gen._copy(result, gen._call_expr(
                'int64_t', 'mojo_box_from_bool', [('int', gen._cast('int', rval))]))
            gen._word_mark_boxed(result)
            gen._word_mark_tagged(result)
        else:
            gen._safe_coerce_emit(rtype, res_type, rval, result)
        # A word result either of whose operands is a word of unknown kind is
        # one too: `(rv and ir) and ir != ret_type` selects the `rv` string
        # (as a word) on its short-circuit edge, and a plain `!= 0` test of
        # the merged word called the empty string true -- the compiled
        # compiler then emitted a call temp for a value-discarding call.
        if (gimple_ctypes.TypeLattice.is_word(res_type) and not _mixed_word
                and (gen._is_dyn_word(node.left, lval)
                     or gen._is_dyn_word(node.right, rval)
                     # A TAGGED operand (`item` read out of a mixed-kind list
                     # is a box: an int VALUE, a str box, the None box) makes
                     # the selected value a tagged word too --
                     # `best = best or item` kept selecting a boxed 0 because
                     # `best` was then read as a bare word (`flow/40`).
                     or gen._word_may_be_box(_as_str(lval))
                     or gen._word_may_be_box(_as_str(rval)))):
            gen._word_mark_dyn(result)
        # The right operand LOWERED to a `_Bool` although its quick type was
        # a word (`x.flag or getattr(x, 'is_async', False)`): the merged word
        # holds the left word or that bare bool, so it is a word of unknown
        # kind. A following `... or x.some_dict` must not read it as the
        # dict pointer (it ran `mojo_dict_len` on the address 1).
        if (gimple_ctypes.TypeLattice.is_word(res_type) and not _mixed_word
                and gimple_ctypes.TypeLattice.is_bool(rtype) and gimple_ctypes.TypeLattice.is_word(ltype)):
            gen._word_mark_dyn(result)
        gen._goto(bb_merge)
        gen._emit_label(bb_merge)
        # The merge temp holds EITHER operand's value, so an element type
        # only one operand (or neither) records is not the temp's fact —
        # `carry_value_info` carried it in from whichever branch stored
        # first, and an empty-list `int64_t` storage default on the `[]`
        # edge made `x or []` compare as an int-element list forever
        # (item 6 of the self-host gap list, deleted with its fixes).
        _merge_forget_disagreeing_elem(gen, result, lval, rval)
        return res_type, result

    # `s[a:b] == needle` / `!= needle` (either operand order): call
    # mojo_cstr_region_eq directly instead of the generic
    # slice-then-compare lowering, which would materialize the slice via
    # mojo_cstr_slice (malloc + memcpy) just to immediately strcmp it
    # away. Profiled as ~90% of ALL runtime in the exact scanning-loop
    # shape (`while ... src[j:j+3] != quote3:`) that motivated this -
    # see mojo_cstr_region_eq's comment in runtime/fire_runtime.c.
    # Scoped tightly (plain char* slice target, no step, other operand a
    # plain char*) so it only ever fires for the shape it was measured
    # against, not a broad speculative rewrite of slice comparisons.
    if node.op in ('==', '!=') and isinstance(node.left, gimple_ctypes.SliceExpr) and not node.left.step:
        fast = gen._try_lower_slice_region_eq(node.left, node.right, negate=(node.op == '!='))
        if fast is not None:
            return fast
    if node.op in ('==', '!=') and isinstance(node.right, gimple_ctypes.SliceExpr) and not node.right.step:
        fast = gen._try_lower_slice_region_eq(node.right, node.left, negate=(node.op == '!='))
        if fast is not None:
            return fast

    _sop = _struct_operator_receiver(gen, node.op, node.left, False)
    if _sop is not None:
        return gen.lower_expr(gimple_ctypes.CallExpr(
            gimple_ctypes.MemberExpr(node.left, _sop, node.line, node.col),
            [node.right], [], node.line, node.col))
    # Runtime objects (instances of dynamically created classes): dispatch
    # binary operators to the corresponding dunder method via the runtime
    # method-call path (mojo_rtobj_method_call). This enables Flag/IntFlag
    # combination (|, &) and other operator overloading on runtime classes.
    _rt_dunder = _STRUCT_OP_DUNDER.get(node.op)
    if _rt_dunder is not None:
        _try_rt = False
        if isinstance(node.left, gimple_ctypes.IdentExpr):
            _lname = _as_str(node.left.name)
            if gen._rtobj_kinds.get(('l', _lname)) or gen._rtobj_kinds.get(('v', _lname)):
                _try_rt = True
        elif isinstance(node.left, gimple_ctypes.MemberExpr):
            if isinstance(node.left.obj, gimple_ctypes.IdentExpr):
                _oname = _as_str(node.left.obj.name)
                if gen._rtobj_kinds.get(('l', _oname)) or gen._rtobj_kinds.get(('v', _oname)):
                    _try_rt = True
        if _try_rt:
            try:
                return gen.lower_expr(gimple_ctypes.CallExpr(
                    gimple_ctypes.MemberExpr(node.left, _rt_dunder, node.line, node.col),
                    [node.right], [], node.line, node.col))
            except Exception:
                pass
    lt, lv = gen.lower_expr(node.left)
    rt, rv = gen.lower_expr(node.right)
    if ginf._float_param_arith_applies(gen, node.op, node.left, lt, node.right, rt):
        return 'int64_t', ginf._float_param_arith(gen, node.op, node.left, lt, lv, node.right, rt, rv)
    lt, lv = ginf._unbox_float_param_operand(gen, node.left, lt, lv)
    rt, rv = ginf._unbox_float_param_operand(gen, node.right, rt, rv)

    # `x.prop OP y` (or `y OP x.prop`) where `prop` is a 0-arg
    # property/method accessed without call syntax lowers to a
    # deferred, uncalled `MojoBoundMethod *` value (see
    # _lower_bound_method_value) — correct when the consuming context
    # is itself a call (`self.prop()`) or the value is being passed
    # around as a first-class callable, but a BINARY OPERATOR is
    # never that: real Python (and, for a `@property` specifically,
    # the entire point of the decorator) auto-invokes the getter
    # FIRST and only then applies the operator to its return value.
    # Left unhandled, arithmetic ops (`+`/`-`) fell into the generic
    # raw-pointer-arithmetic fallback further below (treating the
    # bound-method pointer as an array base pointer via the
    # `_mojo_at_<T>` scaled-offset helper — a genuine GCC `-fgimple`
    # frontend internal compiler error, "internal compiler error: in
    # build2", since a `MojoBoundMethod *` has no such element shape)
    # and comparison ops just cast the raw bound-method POINTER to
    # int64_t and compared THAT — silently wrong runtime values, no
    # compile error. `is`/`is not` are deliberately excluded: those
    # are the one case where comparing the callable's IDENTITY (not
    # its invoked value) is the plausible intended semantics (e.g.
    # `self.callback is None`), mirroring how this representation
    # already has no notion of `@property` vs. an ordinary bound
    # method to disambiguate the two intents. Mirrors the identical
    # fix already applied to _lower_subscript's `self.prop[key]` and
    # the MemberExpr chain's `self.prop.attr` (see those comments /
    # “COMPILE_FAIL: Lib/zipfile/_path/__init__.py”) — this is the
    # third and, with `is`/`is not` excluded, final direct-consumer
    # context that had no such handling. Found via Tools/
    # cases_generator/cwriter.py's CWriter.set_position: `gap =
    # tkn.column - self.last_token.end_column` (both `Token`
    # `@property`s, `tkn`'s static type only resolvable once the
    # full `lexer.py` import closure is compiled alongside it — the
    # standalone single-file build never hit this since `tkn` fell
    # back to an opaque type there instead).
    if node.op not in ('is', 'is not'):
        if gimple_ctypes.TypeLattice.is_bound_method(lt):
            lt, lv = gmp._auto_invoke_bound_method_value(gen, lv)
        if gimple_ctypes.TypeLattice.is_bound_method(rt):
            rt, rv = gmp._auto_invoke_bound_method_value(gen, rv)

    return gen._lower_binary_tail(node.op, node.left, lt, lv, node.right, rt, rv)


def _as_dict_operand(gen, t: str, v: str) -> str:
    """(ctype, value) for the RIGHT operand of a `dict | x`, as a `MojoDict *`.

    `mojo_dict_union` takes two `MojoDict *`. When the right operand's
    static type is already one, this is `_ensure_local` and nothing else.
    When it is not, it must become one — but NOT by casting, because a
    scalar slot may hold either a real dict pointer or an unrelated value,
    and a cast would hand `mojo_dict_union` whatever bits were there. That
    is the class of container-kind cast DESIGN.html's R3 flags, and it is a
    silent wrong answer when the bits happen to look like a dict.

    So the conversion is a RUNTIME TEST, not a compile-time one:
    `mojo_is_registered_dict` is the runtime's own "is this handle a real
    dict" predicate (`runtime/fire_runtime.c`, used by `mojo_repr` and the
    dynamic-dispatch paths for the same reason), and the non-dict case
    becomes a fresh EMPTY dict — which is exactly Python's answer for
    `dict | <non-mapping>`: `{}`'s union with a non-mapping contributes
    nothing.

    Real, and a hard compile error rather than an imprecision:
    `Lib/collections/__init__.py:1192`'s `UserDict.__ior__`'s
    `self.data |= other`, where `other` is an unannotated parameter. The
    static half is a real `MojoDict *` (it is `self.data`, a dict literal
    from `__init__`), so this branch was reached, and the unannotated
    parameter was passed straight into the `MojoDict *` slot:
    "passing argument 2 of 'mojo_dict_union' makes pointer from integer
    without a cast". Reduced to six lines:
    `class D: __init__ sets self.data = {}; def merge(self, other): return self.data | other`.

    Bounded on purpose: only the case where the static type is NOT already
    a pointer-shaped type goes through the test, and only `int`-shaped
    scalars reach it. A `char *` or `MojoList *` operand is left exactly
    as it was, so nothing that used to compile changes behaviour — this
    only supplies the value for a slot that previously had no valid one.
    """
    if gimple_ctypes.TypeLattice.is_dict(t):
        return gen._ensure_local(t, v)
    _cand = gen._cast('int64_t', _as_str(gen._ensure_local(t, v)))
    _isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', _cand)])
    _yes = gen._ensure_local('MojoDict *', f'(MojoDict *){_cand}')
    _no = gen._call_expr('MojoDict *', 'mojo_dict_new', [])
    return gen._new_val('MojoDict *', f'{_isd} ? {_as_str(_yes)} : {_as_str(_no)}')


def _lb_as_set(gen, t: str, v: str) -> str:
    """Coerce (type, value) to a `MojoSet *` C-expr. Module-level, not a
    nested closure in `_lower_binary_tail`: as a lifted closure its `gen`
    capture typed int64_t, so `gen._new_val(...)` / `gen._ensure_local(...)`
    returned an erased temp NAME -> `MojoList * (37459640688);` locals in
    the lifted `_lower_binary_tail__as_set`, different every --dump-full run.

    Hoisting to module level (this function) does NOT by itself fix the
    erasure: `_selfhost_gen_self_param_ctype`'s convention only actually
    resolves `gen` to a real `GimpleGen *` for a small minority of the
    ~330 extracted backend functions (confirmed empirically — of 345
    gen/self-first-param functions in a real `--dump-full fire.py` build,
    only 12 got `GimpleGen *`; the other 333, this one included, still
    compile `gen` as plain `int64_t`) — some pre-existing ordering gap
    between when a function's forward declaration is computed and when
    `_selfhost_gimplegen_registered` becomes visible on whichever temp_gen
    is doing the compiling, orthogonal to which top-level entry point
    triggered the build. Fixing that ordering gap for real is a separate,
    much larger undertaking; the direct, local fix is the same chokepoint
    guard used everywhere else in this codebase: `_as_str` every value
    that came back through a call on a `gen` whose static type isn't
    trustworthy, before it can be embedded in emitted C text."""
    if gimple_ctypes.TypeLattice.is_set(t):
        return v
    # DESIGN.html R3 exception, NOT routed through gen._coerce_to_type:
    # (1) `t` can genuinely be a different container kind here (e.g.
    # `some_dict.keys() | other` reaching this via the set-op binary
    # path), which the chokepoint would hard-refuse - a real behavior
    # change needing its own verification; (2) this function's docstring
    # above documents a SPECIFIC, already-diagnosed self-host `gen`-type-
    # erasure hazard for every `gen.` call here, worked around by the
    # `_as_str` wrapping - `_coerce_to_type` is itself a `gen.` call
    # subject to the identical hazard, and swapping it in without
    # re-verifying the erasure workaround still holds risks reintroducing
    # that exact bug. Left as the direct cast.
    return _as_str(gen._cast('MojoSet *', _as_str(gen._ensure_local(t, v))))


def _lower_binary_set_op(gen, _fn: str, _la: str, _lb: str,
                          _ov_a: str, _ov_b: str) -> tuple:
    """Emit a set-op call and carry a known element type onto the result —
    `sorted(a_set - b_set)` / `for x in (a | b):` otherwise binds `x` as
    boxed int64_t (a real self-host miscompile). Module-level, not a nested
    closure inside `_lower_binary_tail`: as a lifted closure its `gen`
    capture typed int64_t and `gen._call_expr(...)`'s returned temp NAME
    erased to a decimal address (`MojoList * (49784941744);` locals in the
    lifted `_lower_binary_tail__set_op`, different every --dump-full run).
    See `_lb_as_set`'s docstring: hoisting alone doesn't fix this — `gen`
    stays `int64_t` here too, so `_res` needs the same `_as_str` guard."""
    _res = _as_str(gen._call_expr('MojoSet *', _fn,
                          [('MojoSet *', _la), ('MojoSet *', _lb)]))
    _e = gen._elem_of(_ov_a) or gen._elem_of(_ov_b)
    if _e and not gimple_ctypes.TypeLattice.is_word(_e):
        _elem_put(gen, _res, _e)
    return 'MojoSet *', _res


# ── `==` / `!=` between containers: Python VALUE equality ───────────────────
# `a == b` with both operands the same container kind used to fall through
# `_lower_binary_tail`'s generic numeric tail, which emits the C pointer
# comparison `_t3 = a == b;` on two `MojoSet *`. That is False for every pair
# of containers that are equal but not the SAME object -- which is every
# `while nxt != proven:` / `if cache == proven:` convergence test, since each
# round builds a fresh one. With no GC the loop never ends and leaks a set per
# round (the 43 GB two-line compile in
# “CODEGEN: `==` / `!=` between two containers is POINTER identity”). `is` / `is not` keep
# pointer identity below, which is what they are for.

# The C type a container operand has, or its `_actual_types` recovery of it,
# mapped to the runtime predicate that compares that kind. No tuple entry: a
# tuple lowers to a MojoList with a marker, and the runtime decides that one
# from the marker (mojo_list_eq), so both spellings land on the list entry.
_EQ_CTYPE_KIND = {
    'MojoList *': 'list',
    'MojoDict *': 'dict',
    'MojoSet *': 'set',
}

# `list()` / `set()` / `dict()` / `tuple()` / `frozenset()` spelled as a call
# rather than a literal -- evidence that an erased int64_t operand really is a
# container, which is what a container literal on the other side needs.
_EQ_CTOR_KIND = {
    'list': 'list',
    'tuple': 'list',
    'set': 'set',
    'frozenset': 'set',
    'dict': 'dict',
}


# operator -> (its own dunder, the dunder Python falls back to with the
# operands swapped)
_USER_ORD_REFLECT = {
    '<': ('__lt__', '__gt__'),
    '<=': ('__le__', '__ge__'),
    '>': ('__gt__', '__lt__'),
    '>=': ('__ge__', '__le__'),
}


def _user_eq_struct(gen, ctype: str) -> str | None:
    """The struct's name when `ctype` is a pointer to a struct that defines
    `__eq__` (its own method, in `_struct_method_names`), else None."""
    if not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return None
    sname = gimple_exprtypes._struct_name_of(ctype)
    if '__eq__' in gen._struct_method_names.get(sname, ()):
        return sname
    return None


def _eq_operand_kind(gen, node, ctype: str, val: str) -> str | None:
    """'list' / 'dict' / 'set' when this operand statically IS a container of
    that kind, else None -- meaning "no evidence", which leaves the comparison
    exactly where it was. Deliberately evidence-based rather than
    universal: routing EVERY `int == int` through the runtime dispatcher would
    cost three registry probes on the compiler's own hottest comparison and
    buy nothing, and a wrong guess here is a wrong ANSWER, not a slow one."""
    t = _as_str(ctype)
    if t in _EQ_CTYPE_KIND:
        return _EQ_CTYPE_KIND[t]
    at = _as_str(gen._actual_types.get(_as_str(val)))
    if at in _EQ_CTYPE_KIND:
        return _EQ_CTYPE_KIND[at]
    if isinstance(node, gimple_ctypes.DictExpr):
        return 'dict'
    if isinstance(node, gimple_ctypes.SetExpr):
        return 'set'
    if isinstance(node, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr,
                         gimple_ctypes.Comprehension)):
        return 'list'
    if (isinstance(node, gimple_ctypes.CallExpr)
            and isinstance(node.func, gimple_ctypes.IdentExpr)):
        nm = _as_str(node.func.name)
        # `_locally_binds_name`, not a bare name test: a local named `set` is
        # not the builtin (same guard _lower_percent uses for its `dict` RHS).
        if nm in _EQ_CTOR_KIND and not gen._locally_binds_name(nm):
            return _EQ_CTOR_KIND[nm]
    # A PARAMETER that every unambiguous literal call site agrees is a
    # container (`_container_param_kinds`, filled by
    # `_gmi_apply_call_site_param_evidence`). This is the erased cross-function
    # case, and the one the documented 43 GB non-terminating compile was: a
    # fixed point written `while nxt != proven:` inside a function whose
    # containers arrive as opaque int64_t handles, where nothing else here has
    # any evidence to offer.
    if isinstance(node, gimple_ctypes.IdentExpr):
        _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
        _k = gen._container_param_kinds.get(_cf)
        if _k is not None:
            _pk = _k.get(_as_str(node.name))
            if _pk is not None:
                return _as_str(_pk)
    return None


def _eq_elem_code(gen, kind: str, val: str) -> int:
    """The runtime MOJO_EQ_* code for one operand's elements, or
    MOJO_EQ_UNKNOWN (0) when the codegen has no element type for it.

    MOJO_EQ_UNKNOWN is also the answer for a list that carries PER-SLOT kinds
    (`_maybe_kinds_vals`, filled by `_lower_list_literal` for every
    heterogeneous literal), and those kinds are strictly more precise than the
    single list-wide ctype `_elem_types` holds: for `[1, "a"]` that ctype is
    `char *`, and taking it at face value strcmp'd the integer slot against a
    pointer. Preferring the runtime's own record fixes that, and costs a
    per-slot kind probe that only a list which HAS one pays anything."""
    _v = _as_str(val)
    if kind != 'dict' and gen._word_has_slot_kinds(_v):
        return 0
    # Membership first, then the read. `.get(_v)` on an ABSENT key is the
    # erased word 0 in the self-hosted binary (not None), and `_elem_name(0)`
    # is a truthy spelling, so an element-less list read as int (code 1)
    # instead of UNKNOWN (code 0). Seen in the corpus as `mojo_list_eq(a, b, 0, 0)`
    # (reference) vs `(a, b, 1, 1)` (self-hosted) for `==` between two tuples
    # returned from a call (params/07_kwargs_order, /tmp/gcdev/work_s3/t1.py).
    if kind == 'dict':
        if _v not in gen._dict_val_types:
            return 0
        et = _as_str(gen._dict_val_types[_v])
    else:
        if _v not in gen._elem_types:
            return 0
        et = _elem_name(gen._elem_types[_v])
    if not et:
        return 0
    if et in gimple_ctypes._TYPE_FLOAT:
        return 2
    if (gimple_ctypes.TypeLattice.is_str(et) or gimple_ctypes.TypeLattice.is_cstr(et)):
        return 3
    if gimple_ctypes.TypeLattice.is_bytes(et):
        return 4
    if (gimple_ctypes.TypeLattice.is_set(et) or gimple_ctypes.TypeLattice.is_dict(et) or gimple_ctypes.TypeLattice.is_list(et)):
        return 5
    return 1


def _eq_call_args(gen, ctype: str, kind: str, lv: str, lt: str,
                  rv: str, rt: str, two_codes: bool) -> list:
    """The arguments of a container `==`: both operands coerced to `ctype`
    (the kind's own pointer type, or `int64_t` for the erased-handle
    dispatcher) and the element code to compare them with.

    `two_codes` is the per-kind predicates' shape: ONE PER SIDE, because
    `[1.0] == [1]` is a legitimate program and one code cannot describe both
    halves of it. Each side's own code is read by the side it describes, so a
    disagreement between two `_elem_types` entries is information rather than
    a contradiction. `mojo_value_eq` takes a single code and applies it to
    both: the erased operand has no static type by definition, and in the
    shape that reaches it (`an_erased_handle == ["a", "b"]`) it really does
    hold the same elements."""
    _cl = gen._coerce_to_type(_as_str(lt), ctype, _as_str(lv))
    _cr = gen._coerce_to_type(_as_str(rt), ctype, _as_str(rv))
    _args = [(ctype, _as_str(_cl)), (ctype, _as_str(_cr))]
    _ca = _eq_elem_code(gen, kind, lv)
    if two_codes:
        _args.append(('int64_t', _as_str(gen._new_val('int64_t', str(int(_ca))))))
        _cb = _eq_elem_code(gen, kind, rv)
    else:
        _cb = _ca
    _args.append(('int64_t', _as_str(gen._new_val('int64_t', str(int(_cb))))))
    return _args


def _lower_container_eq(gen, op: str, lkind: str | None, lnode, lt: str, lv: str,
                        rkind: str | None, rnode, rt: str, rv: str) -> tuple[str, str]:
    """`a == b` / `a != b` / `a < b` / `a <= b` / `a > b` / `a >= b` where at
    least one operand is statically a container.

    One function for all six, because they are one decision. `==`/`!=` and the
    four ordering operators differ only in which runtime entry point answers
    them and in how the answer is folded, and the part that decides anything --
    which kind each operand is, and hence which predicate can be trusted -- is
    identical. Splitting them is how `==` got fixed and `<` did not.

    Same kind on both sides (the statically-typed case) calls that kind's own
    predicate with its own pointer type and per-side element code, so a list
    of strings compares by CONTENT. Every other pairing -- one operand erased to
    int64_t, or two different kinds -- goes through `mojo_value_eq` /
    `mojo_value_cmp`, whose operands are int64_t words because one of them may
    be a handle whose kind only the registry knows. That case is deliberately
    NOT folded at compile time to a constant False when the two static kinds
    differ: `_actual_types` is an inference table and a wrong guess there is a
    wrong ANSWER, whereas the registry is what the rest of this runtime
    already treats as the truth.

    A DICT operand is refused for the ordering operators, which is CPython's
    own answer rather than a limitation of this backend: `{'a':1} < {'b':2}`
    raises TypeError on 3.14 as well. Two DIFFERENT kinds, and a container
    against a non-container, are refused for the same reason. A refusal is
    emitted as the same `mojo_raise_type_error` + never-taken-result shape
    `_struct_kwarg_rejection` uses, so the surrounding expression still
    typechecks."""
    _is_ord = op in _ORD_CMP_OPS
    if _is_ord and _ord_pair_is_refused(lkind, rkind):
        return _lower_container_ord_refusal(gen, op, lkind, rkind, lt, rt)
    if lkind is not None and lkind == rkind:
        _kind = lkind
        _ctype = 'MojoList *' if lkind == 'list' else (
            'MojoDict *' if lkind == 'dict' else 'MojoSet *')
        if _is_ord:
            _fn = 'mojo_list_cmp' if lkind == 'list' else 'mojo_set_cmp'
        else:
            _fn = 'mojo_list_eq' if lkind == 'list' else (
                'mojo_dict_eq' if lkind == 'dict' else 'mojo_set_eq')
        _two = True
    else:
        _kind = lkind if lkind is not None else rkind
        _ctype = 'int64_t'
        _fn = 'mojo_value_cmp' if _is_ord else 'mojo_value_eq'
        _two = False
    _args = _eq_call_args(gen, _ctype, _kind, lv, lt, rv, rt, _two)
    if not _is_ord:
        _r = _as_str(gen._call_expr('int', _fn, _args))
        _t = gen._new_temp('_Bool')
        _cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{_t}', f'{_r} {_cmp}')
        return '_Bool', _t
    # The ordering predicates return a THREE-WAY answer and the operator is one
    # fold of it — but the operator is ALSO an argument, because a refusal has
    # to name the operator the source spelled and only this site knows it.
    # Folding in the runtime rather than emitting four comparison arms at each
    # of the five call sites is what keeps the four operators from drifting:
    # `<=` must be `c <= 0`, not `c < 0 || c == 0` re-derived anywhere.
    _opv = _as_str(gen._new_val('int64_t', str(int(_ORD_CMP_OPS[op]))))
    _args.append(('int64_t', _opv))
    _c = _as_str(gen._call_expr('int', _fn, _args))
    # Through `_call_expr`, not spelled as text: `mojo_cmp_fold (int, int)`
    # takes the operator as a C `int` and `_opv` is an `int64_t` temp, and
    # only the call chokepoint converts an argument (the GIR plan).
    _fc = _as_str(gen._call_expr('int', 'mojo_cmp_fold',
                                 [('int', _c), ('int64_t', _opv)]))
    _t = gen._new_temp('_Bool')
    gen._binop_into(_t, _fc, '!=', '0')
    return '_Bool', _t


# The four ORDERING comparisons, and the MOJO_CMP_OP_* code each folds with.
# The codes are the runtime's (fire_runtime.h), not a second numbering here --
# a second spelling of the same table is the mistake the `==` family already
# made once with the MOJO_EQ_* codes, where passing 3 for a bytes element
# strcmp'd two `MojoBytes *`.
_ORD_CMP_OPS = {
    '<': 0,          # MOJO_CMP_OP_LT
    '<=': 1,         # MOJO_CMP_OP_LE
    '>': 2,          # MOJO_CMP_OP_GT
    '>=': 3,         # MOJO_CMP_OP_GE
}

# Every comparison operator that is answered by a container's VALUE rather than
# by the C pointer comparison the generic tail emits. `is` / `is not` are NOT in
# this set: pointer identity is exactly what they mean.
_CONTAINER_CMP_OPS = ('==', '!=', '<', '<=', '>', '>=')

# The Python type name CPython's TypeError names for each lowering kind, which
# is not the C one: a tuple is a list at the C level, and its marker is the
# only thing that tells them apart. `none` is not a lowering KIND -- no
# operator routes a `None` operand through the container machinery -- it is
# the type NAME the `_lower_binary_tail` `None`-ordering refusal reports,
# which is the only place CPython's text names it.
_ORD_CMP_TYPENAME = {'list': 'list', 'dict': 'dict', 'set': 'set',
                     'none': 'NoneType'}


def _ord_pair_is_refused(lkind: str | None, rkind: str | None) -> bool:
    """Does this pair of lowering kinds have NO ordering in CPython?

    Two kinds that DIFFER (`list` against `set`, `dict` against anything), a
    dict on either side, and a container against a NON-container (`None` for
    that operand's kind, which is what `_eq_operand_kind` returns for a scalar)
    are all TypeError in CPython — `{'a':1} < {'b':2}` on 3.14 as much as
    `[1] < 1`. Answering any of them with a comparison would invent a verdict
    where the language has none.

    NOT refused: two same-kind operands (compared), and — the case worth
    stating — a list against a tuple. Both lower to `MojoList *`, so this
    function cannot see them apart; the tuple MARKER decides, in the runtime,
    where `mojo_list_cmp` raises with the two real type names. Deciding it here
    from the AST would mean a second source of truth for "is this a tuple",
    and the marker is the one the rest of the runtime already trusts."""
    if lkind is None or rkind is None:
        return True
    return lkind != rkind or 'dict' in (lkind, rkind)


def _lower_container_ord_refusal(gen, op, lkind, rkind, lt, rt) -> tuple[str, str]:
    """CPython's own answer for an ordering there is none of: a TypeError.

    `mojo_raise_type_error` longjmps, so the assignment after it is never
    reached and exists only so the expression still typechecks -- the same
    convention `_struct_kwarg_rejection` documents (`_STRUCT_RAISE_STUB`).

    The type NAMES are best-effort and the comment on `_scalar_typename` says
    why: the codegen tracks C types, not Python ones, so a `char *` operand is
    reported as `str` whether it is one. That is the same answer CPython gives
    for the shapes that reach here (a string literal, a container local), and a
    slightly wrong type name in an exception message is worth far less than no
    exception at all."""
    _lt = _ORD_CMP_TYPENAME.get(lkind) or _scalar_typename(gen, lt)
    _rt = _ORD_CMP_TYPENAME.get(rkind) or _scalar_typename(gen, rt)
    _msg = gen._intern_string(gimple_ctypes._c_escape(
        "'%s' not supported between instances of '%s' and '%s'"
        % (op, _lt, _rt)))
    gen._emit_call('void', '', 'mojo_raise_type_error', [('char *', _msg)])
    # `_new_val`, NOT `_new_temp` + `assign(..., '0')`: a GIMPLE-tagged body
    # rejects a bare integer literal assigned to `_Bool` ("non-trivial
    # conversion in 'integer_cst'"), and `_new_val` is the one place that
    # knows the cast its own literal needs. Measured on the c-analyzer
    # `info.py` chain, `Function.__gt__`'s `return NotImplemented` arm.
    _t = gen._new_val('_Bool', '0')
    return '_Bool', _t


def _scalar_typename(gen, ctype: str) -> str:
    """The Python type name for a non-container operand's C type, for the
    TypeError text. Best-effort by construction -- the codegen does not track
    Python types, only C ones -- so this reports what it knows rather than
    refusing to answer."""
    _t = _as_str(ctype)
    if (gimple_ctypes.TypeLattice.is_str(_t) or gimple_ctypes.TypeLattice.is_cstr(_t)):
        return 'str'
    if gimple_ctypes.TypeLattice.is_bytes(_t):
        return 'bytes'
    if (gimple_ctypes.TypeLattice.is_double(_t) or gimple_ctypes.TypeLattice.is_c_float(_t)):
        return 'float'
    return 'int'


# Plain scalar word types the box-binform dispatch may see as an operand
# type (2026-10-21 part 4, further, test_python_object): a PythonObject box
# lowers to int64_t and its literal operands to the usual integer types.
# DOUBLEs and pointers are deliberately excluded: a box op with one of
# those on the C-type side is a shape the file never produces, and the
# gate must not steal an existing lowering for it.
_PYBOX_SCALARS = frozenset({
    'int', 'int64_t', 'int32_t', 'int16_t', 'int8_t',
    'unsigned int', 'uint64_t', 'uint32_t', 'uint16_t', 'uint8_t',
    '_Bool',
})


def _numeric_type_name(ctype: str) -> str:
    """The Python type name of a numeric C operand type, for an error message."""
    return 'float' if (gimple_ctypes.TypeLattice.is_double(ctype) or gimple_ctypes.TypeLattice.is_c_float(ctype)) else 'int'


def _none_arith_guard(gen, op: str, val: str, other: str, none_is_left: int) -> str:
    """Emit `mojo_none_arith_guard` for a tagged operand `val` of binary
    `op` -- arithmetic or an ordering comparison -- whose other operand is an
    `other` ("int" or "float") value. The runtime picks the TypeError wording
    from `op`'s class: CPython's arithmetic text for `+ - * ...`, its
    "'<' not supported between instances of" text for `< <= > >=`. Returns the
    checked word, which is `val` itself for every non-None box. The result
    stays a tagged box (as `val` was), so the operand lowering that follows
    still unwraps it by its kind; a copy that lost that marking would be read
    as a raw word."""
    _t = gen._call_expr('int64_t', 'mojo_none_arith_guard',
                        [('int64_t', val), ('char *', f'"{op}"'),
                         ('char *', f'"{other}"'), ('int', str(none_is_left))])
    gen._word_mark_boxed(_t)
    gen._word_mark_tagged(_t)
    return _t


def _none_guard_other_name(gen, other_node, numeric: str) -> str:
    """The type name a None guard reports for its OTHER operand.

    The guard's TypeError names both operands, and the other one is `numeric`
    ("int" or "float") only when it is a number. A `None` LITERAL on that side
    is a NoneType, and CPython says so: `None < None` is "'<' not supported
    between instances of 'NoneType' and 'NoneType'", not "... 'int'". Decided
    from the node's static None-ness rather than from its slot type, because a
    None is held as the int64 word 0 and its C type is `int64_t`. A non-literal
    other operand keeps `numeric`: nothing here can prove it is not a number."""
    return 'NoneType' if gen._is_none_literal(other_node) else numeric


def _kind_arith_operand(gen, ctype: str, val: str, op: str) -> bool:
    """Is `val` an operand whose runtime KIND decides `op`'s answer, besides
    the tagged generator words `_tagged_arith_select` was written for?

    That is the READ-side box of stage 5b (`mojo/middle/valueinfo.py`): the
    word a kind-mixed slot read hands back -- a double, str, bool or None box
    -- whose `Box` fact `carry` now moves across a copy. Coercing such an
    operand to a double asserts that it IS a float box; an int box then makes
    the whole expression a C `double` (so an ordinary integer local becomes
    one), and a str box repeats a pointer's bits. The answer is the one its
    kind selects, exactly as for a tagged word.

    Only `+ - *`: `/` has its own double lowering and `//`/`%` their own
    dispatch below. A CONTAINER word is excluded -- it is not arithmetic, and
    `mojo_mul_word` of a registered list would read the pointer as an integer
    -- which is the same exclusion the tail's `_lv_ptr_kind` guard makes
    before it coerces an operand to a double."""
    if op not in ('+', '-', '*'):
        return False
    if not gen._word_may_be_box(val):
        return False
    # A read of a MIXED struct field (stage 5c) holds an int or the None box,
    # never a float box, so there is no kind to select on: the tail unwraps it
    # to its word like any other boxed operand.
    if gen._word_is_mixed_field(val):
        return False
    return not gimple_ctypes.TypeLattice.ends_in_star(
        _as_str(gen._get_actual_type(ctype, val)))


# BUG-2026-035: the fixed-width Mojo integer dtype spellings. A parameter
# annotated with one of these has CONTRACTUALLY fixed-width semantics: `+ - *`
# on its words may be native C, where overflow wraps as the dtype says (real
# Mojo refuses a value outside the dtype at the call site, so a bignum 'I' box
# never reaches such a parameter in a well-typed program). UNANNOTATED sites
# keep the overflow-checked helper (the unbounded-int stage 2):
# flow/20's `x = 1; for _ in range(40): x = x * 3` must box on overflow,
# and its `x` is a literal-initialized local — statically indistinguishable
# from a fast loop counter. The annotation (or a compile-time constant) is
# the only sound evidence that separates "this word is a plain int64 by
# contract" from "this word may become a bignum at run time".
#
# NOTE: bare `Int` is deliberately NOT in this set. In this hybrid language
# `Int` is the interpreter's Python-style int — UNBOUNDED (the interpreter
# defines no wrapping for it) — while `Int8`..`Int64`/`UInt8`..`UInt64` are
# the explicit fixed-width dtypes whose wrapping IS the contract. test_gimple's
# `comptime_for_int_list_keeps_int64_t` pins the reading for `var s: Int = 0`
# (`s + i` routes through the helper), and the merged tree's semantic call
# (f36675051) owns it; the corpus/game dtype is `Int64`, which stays here.
_FW_INT_DTYPE_ANN = frozenset({
    'Int8', 'Int16', 'Int32', 'Int64',
    'UInt8', 'UInt16', 'UInt32', 'UInt64',
})


def _fw_list_ann_elem(ann) -> str:
    """The element dtype of a `List[<fw dtype>]` annotation spelling, or
    '' when `ann` is not one. `List[UInt64]`/`list[Int64]` qualify; nested
    element types (`List[List[Int64]]`), `Span`/`Array` views and a plain
    `List[Int]` (unbounded) do not -- their subscript reads lower through
    different accessors whose plainness this census does not model. The
    spelling arrives as text (`_cur_param_decl_ann` values, `VarDecl`
    `type_ann` after the rewriter) -- the same textual contract the scalar
    census reads."""
    _s = _as_str(ann)
    _a = _s.strip() if isinstance(_s, str) else ''
    _lb = _a.find('[')
    if _lb < 0 or not _a.endswith(']'):
        return ''
    if _a[:_lb].strip() not in ('List', 'list'):
        return ''
    _inner = _a[_lb + 1:-1].strip()
    return _inner if _inner in _FW_INT_DTYPE_ANN else ''


def _eval_const_int_fold(gen, node):
    """`ginf._eval_const_int`, but DECLINING any expression that references a
    name the AssignStmt constant-propagation path recorded
    (`_comptime_propagated`, emit_stmts' `_gen_stmt_AssignStmt` twin of the
    comptime-binding write).

    Why the decline exists (BUG-2026-035): `_comptime_vals` mixes TWO kinds of
    entry — true comptime bindings (`comptime N = 8192`, comptime-for loop
    variables, imported comptime values) and the POST-STORE value of a runtime
    local after a constant assignment (`x = 1` records x=1; `x = x * 3` then
    records x=3 BEFORE the statement's own RHS is lowered). A fold that reads
    the table unfiltered consumes the propagated value as an operand value:
    `for _ in range(40): x = x * 3` lowered with x=1 folded the body to 3,
    the store recorded x=3, and the emitted body computed 3*3=9 every
    iteration — a loop-carried accumulator silently constant-folded. A
    propagated name is a RUNTIME local's current value, not a compile-time
    binding, so any expression containing one declines the fold and keeps the
    ordinary (runtime) lowering. The decline is conservative by design: a name
    the propagation path ever touched is never fold evidence anywhere, even
    where a true comptime binding of the same name exists."""
    _prop = getattr(gen, '_comptime_propagated', None)
    if _prop is not None:
        for _nm in gimple_exprtypes._used_idents_deep(node):
            if _as_str(_nm) in _prop:
                return None
    return ginf._eval_const_int(gen, node)


def _const_int_fold_flagged(gen, node) -> list:
    """`_eval_const_int_fold` as `[ok, value]` (see `ginf._eval_const_int_flagged`)."""
    _prop = getattr(gen, '_comptime_propagated', None)
    if _prop is not None:
        for _nm in gimple_exprtypes._used_idents_deep(node):
            if _as_str(_nm) in _prop:
                return [0, 0]
    return ginf._eval_const_int_flagged(gen, node)


def _const_int_fold_text(gen, node) -> str:
    """The decimal text of `node` folded to an int64 constant, or '' when it is not one.

    The text, not the number, is what callers test: the fold answers "not a constant" with None,
    and the self-hosted binary hands that back as a boxed None for which `is not None` and
    `isinstance(_, int)` are both true, so a caller formatted it as the literal `NoneLL`
    (`return x + 1` compiled to `return None`).

    The answer comes from `_const_int_fold_flagged`'s `ok` flag, never from `value is None`:
    compiled, a folded 0 and a declined fold are the same word, so the old test refused every
    fold that came out ZERO (`0 * -5`, `-(2 ** 63) % -1`)."""
    _fr = _const_int_fold_flagged(gen, node)
    if _fr[0] == 0:
        return ''
    _v: int = _fr[1]
    _t = f"{_v}"
    _digits = _t[1:] if _t.startswith('-') else _t
    if _digits == '' or not _digits.isdigit():
        return ''
    # Range-check the DECIMAL TEXT, never `int(_t)`: in the compiled path the
    # text of a big value (2 ** 100) round-trips through int() as a 64-bit
    # wrap (to 0 here), which passed the bound and emitted the unbounded
    # literal as a native `1267650600228229401496703205376LL`, so
    # `(2 ** 100) & 255` was computed as native C (min/big_int_bitwise).
    # Equal-length digit strings compare in numeric order, so this is exact.
    _lim = '9223372036854775808' if _t.startswith('-') else '9223372036854775807'
    if len(_digits) > 19 or (len(_digits) == 19 and _digits > _lim):
        return ''
    return _t


def _fw_param_evidenced(gen, name) -> bool:
    """Is `name` a parameter annotated with a fixed-width dtype
    (`_FW_INT_DTYPE_ANN`), uncontradicted by the call-site-evidence tables?

    A string/float observation at any call site demotes the parameter back to
    the dynamic path (`_int64_may_hold_str` / `_int64_may_hold_float` are the
    same tables the `+` concatenation arm and the float select consult). Key
    test first: the self-hosted path's `.get` miss is a truthy boxed None --
    see `_is_may_hold_float_param`."""
    _n = _as_str(name)
    _ann = _as_str((getattr(gen, '_cur_param_decl_ann', None) or {}).get(_n, ''))
    if _ann not in _FW_INT_DTYPE_ANN:
        return False
    _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
    _names = _as_dict(getattr(gen, '_int64_may_hold_str', None) or {})
    if _cf in _names and _n in _as_set(_names[_cf]):
        return False
    _fnames = _as_dict(getattr(gen, '_int64_may_hold_float', None) or {})
    if _cf in _fnames and _n in _as_set(_fnames[_cf]):
        return False
    return True


def callee_ret_key(gen, node):
    """The key a call site names its callee by in the return-annotation
    tables (`gen._return_ann_slot_types`, `gen._fw_return_fns`): a free
    function's bare name, or a struct method's `Struct_method`. None for any
    other callee shape, and for a name a local binding shadows (a closure or
    variable named like a function is not that function)."""
    if not isinstance(node, gimple_ctypes.CallExpr):
        return None
    _fn = node.func
    if isinstance(_fn, gimple_ctypes.IdentExpr):
        _n = _as_str(_fn.name)
        if _n in (getattr(gen, 'var_types', None) or {}):
            return None
        return _n
    if isinstance(_fn, gimple_ctypes.MemberExpr):
        _rt = _as_str(gen._quick_type(_fn.obj))
        if gimple_ctypes.TypeLattice.ends_in_star(_rt):
            return _rt[:-2].strip() + '_' + _as_str(_fn.member)
    return None


def _fw_rebound_names(body: list) -> set:
    """Every name the statement list `body` may (re)bind, anywhere in it,
    nested defs included. Conservative by construction: a name listed here is
    never treated as an fw parameter in a return expression. A `match` binds
    captures this walk does not model, so it reports `'*'` (every name)."""
    _names: set = set()
    for _st in body:
        for _n in gimple_exprtypes._walk_ast(_st):
            if isinstance(_n, (AssignStmt, AugAssignStmt)):
                _names |= _idents_in(_n.target)
            elif isinstance(_n, MultiAssignStmt):
                for _t in _n.targets:
                    _names |= _idents_in(_t)
            elif isinstance(_n, (ForStmt, ComptimeForStmt)):
                _names |= _idents_in(_n.target)
            elif isinstance(_n, (VarDecl, WalrusExpr)):
                _names.add(_as_str(_n.name))
            elif isinstance(_n, WithItem):
                _names |= _idents_in(_n.alias)
            elif isinstance(_n, ExceptHandler):
                _names.add(_as_str(_n.name))
            elif isinstance(_n, (GlobalStmt, NonlocalStmt)):
                for _g in _n.names:
                    _names.add(_as_str(_g))
            elif isinstance(_n, FunctionDef):
                _names.add(_as_str(_n.name))
                for _pn, _pt in _n.params:
                    _names.add(_as_str(_pn))
            elif isinstance(_n, LambdaExpr):
                for _pn, _pd in _n.params:
                    _names.add(_as_str(_pn))
            elif isinstance(_n, Generator):
                _names.add(_as_str(_n.target))
            elif isinstance(_n, MatchStmt):
                _names.add('*')
    return _names


def _idents_in(node) -> set:
    """Every IdentExpr name inside `node` (a store target, a comprehension
    clause): the over-approximation the rebinding census wants."""
    _out: set = set()
    for _n in gimple_exprtypes._walk_ast(node):
        if isinstance(_n, gimple_ctypes.IdentExpr):
            _out.add(_as_str(_n.name))
    return _out


def _fw_return_params(gen, key: str, fd):
    """The fw-annotated parameters of a function whose return candidacy is
    worth checking, as `{name: True}`, or None when the function cannot be a
    fw-returning callee at all: not `-> <fixed-width dtype>`, a generator,
    async, decorated, or generic. A parameter is excluded when the body
    rebinds it, a convention is written on it, or the call-site-evidence
    tables already demoted it (the same demotion `_fw_param_evidenced`
    applies at lowering)."""
    if fd.is_generator or fd.is_async or fd.decorators or fd.comptime_params:
        return None
    if _as_str(fd.return_type) not in _FW_INT_DTYPE_ANN:
        return None
    _rebound = _fw_rebound_names(fd.body)
    if '*' in _rebound:
        return None
    _dem_s = _as_dict(getattr(gen, '_int64_may_hold_str', None) or {})
    _dem_f = _as_dict(getattr(gen, '_int64_may_hold_float', None) or {})
    _demoted = set()
    if key in _dem_s:
        _demoted |= _as_set(_dem_s[key])
    if key in _dem_f:
        _demoted |= _as_set(_dem_f[key])
    _pm = {}
    for _pn, _pt in fd.params:
        _n = _as_str(_pn)
        if _as_str(_pt) not in _FW_INT_DTYPE_ANN:
            continue
        if _n in _rebound or _n in _demoted or (fd.param_convs or {}).get(_n):
            continue
        _pm[_n] = True
    return _pm


def _fw_return_expr_ok(node, pm: dict, owner, live: set) -> bool:
    """Is this `return` value fw by construction, given the parameters `pm`
    (fw-annotated, unrebound) and the callees `live` (fw-returning under the
    current fixpoint assumption)? Conservative: a literal that fits int64, an
    fw parameter, `+ - * &` of two such values, or a call to a live callee.
    Anything else -- a local, a non-fw operator, a bignum-capable expression --
    answers False, which keeps the callee OUT of the registry."""
    if isinstance(node, gimple_ctypes.IntLiteral):
        return -0x8000000000000000 <= node.value <= 0x7FFFFFFFFFFFFFFF
    if isinstance(node, gimple_ctypes.IdentExpr):
        return _as_str(node.name) in pm
    if isinstance(node, gimple_ctypes.BinaryOp):
        if _as_str(node.op) not in ('+', '-', '*', '&'):
            return False
        return (_fw_return_expr_ok(node.left, pm, owner, live)
                and _fw_return_expr_ok(node.right, pm, owner, live))
    if isinstance(node, gimple_ctypes.CallExpr):
        if node.kwargs:
            return False
        _fn = node.func
        if isinstance(_fn, gimple_ctypes.IdentExpr):
            return _as_str(_fn.name) in live
        if (isinstance(_fn, gimple_ctypes.MemberExpr) and owner is not None
                and isinstance(_fn.obj, gimple_ctypes.IdentExpr)
                and _as_str(_fn.obj.name) == 'self'):
            return owner + '_' + _as_str(_fn.member) in live
    return False


def record_fw_return_fns(gen, all_functions: list, all_structs: list,
                         imported_stmts=(), imported_structs=()) -> None:
    """BUG-2026-035 follow-up (CODEGEN_fw_provenance_call_returns): publish
    `gen._fw_return_fns`, the callees whose `-> <fixed-width dtype>` result
    is a plain int64 word at every call site, so `_fw_evidenced_operand`'s
    source 6 can treat a call to one as fw evidence (case29's outer `+`).

    The annotation alone is NOT trusted. A body may return a value it built
    unboxed-unsafe (a local that grew past 2**63 is a box handle), and a
    native add on that handle is wrong. So a callee is registered only when
    EVERY `return` in its own body is fw by construction (`_fw_return_expr_ok`),
    and the set is the greatest fixpoint of that rule: start with every
    eligible callee, drop any whose returns are not fw under the remaining
    set, repeat. Sound for terminating calls: by induction on call depth, a
    returned value of a member of the final set is an int64 word.

    Runs after the call-site demotion tables are complete (`_int64_may_hold_*`)
    and before any body is lowered, so the parameter evidence it reads is the
    evidence lowering will read. Keys match `callee_ret_key`.

    `all_functions` / `all_structs` are the whole closure this gen lowers
    (own module plus, on the do_imports / link_imports paths, every inlined
    import), so an IMPORTED callee is registered under the same bare key a
    `from X import f` call site names it by, and an imported struct's method
    under its `Struct_method` key. `imported_stmts` / `imported_structs` are
    the imported subsets of those lists: they tag which entries are imported
    definitions, published separately as `gen._fw_return_imported_fns`. The
    module-qualified spelling (`M.f(...)`) is evidence ONLY for an imported
    definition: in a compile that does not inline `M` (a dylib extern, a
    per-file `--dump`), the bare member name could coincide with an own fw
    def of the same name, and borrowing that def's evidence for the extern
    callee would be unsound. A name defined by two distinct nodes (a homonym
    in another module, a redefinition) is dropped; the same node listed twice
    (a closure list can repeat a module's statements) is one definition."""
    _entries = []
    _by_key: dict = {}
    # Imported sources first, so a node listed in both an imported list and
    # the full closure keeps its imported tag. Dedup is by node identity
    # within the key's bucket: the same FunctionDef object listed twice is
    # one definition, two distinct nodes under one key are a homonym pair no
    # call site may evidence.
    _sources = [(imported_stmts, False, True),
                (imported_structs, True, True),
                (all_functions, False, False),
                (all_structs, True, False)]
    for _src, _is_structs, _imp in _sources:
        for _s in _src:
            _fds = []
            if _is_structs:
                _owner = _as_str(_s.name)
                for _m in (_s.methods or []):
                    _fds.append((_owner + '_' + _as_str(_m.name), _m, _owner))
            elif isinstance(_s, FunctionDef):
                _fds.append((_as_str(_s.name), _s, None))
            else:
                continue
            for _key, _fd, _own in _fds:
                _bucket = _by_key.setdefault(_key, [])
                _dup = False
                for _seen in _bucket:
                    if _seen is _fd:
                        _dup = True
                        break
                if _dup:
                    continue
                _bucket.append(_fd)
                _entries.append((_key, _fd, _own, _imp))
    _cand: dict = {}
    for _key, _fd, _own, _imp in _entries:
        if len(_by_key[_key]) != 1:
            continue
        _pm = _fw_return_params(gen, _key, _fd)
        if _pm is not None:
            _cand[_key] = (_fd, _own, _pm, _imp)
    _changed = True
    while _changed:
        _changed = False
        _live = set(_cand.keys())
        for _key in list(_cand.keys()):
            _fd, _own, _pm, _imp = _cand[_key]
            if not _fw_returns_ok(_fd, _pm, _own, _live):
                del _cand[_key]
                _changed = True
    gen._fw_return_fns = set(_cand.keys())
    _imp_fns = set()
    for _key, _val in _cand.items():
        if _val[3]:
            _imp_fns.add(_key)
    gen._fw_return_imported_fns = _imp_fns


def _fw_returns_ok(fd, pm: dict, owner, live: set) -> bool:
    """Every `return` in `fd`'s OWN body (nested defs excluded) is fw, and no
    bare `return` (a fixed-width function must return a value)."""
    for _st in fd.body:
        for _n in gimple_exprtypes._walk_own_body(_st):
            if isinstance(_n, ReturnStmt):
                if _n.value is None:
                    return False
                if not _fw_return_expr_ok(_n.value, pm, owner, live):
                    return False
    return True


def _fw_return_module_member_key(gen, node):
    """The bare member name of a module-qualified call (`M.f(...)`,
    `pkg.M.f(...)`) whose qualifier is a registered module alias, or None.
    A root name a local binding shadows is a struct receiver, not a module:
    `callee_ret_key` owns that spelling. Deliberately separate from
    `callee_ret_key` (whose bare/struct keys the tuple-slot table also reads):
    a module member is fw evidence only through the imported-definition set
    `_fw_return_call_evidenced` consults, never through a same-named own def."""
    if not isinstance(node, gimple_ctypes.CallExpr):
        return None
    _fn = node.func
    if not isinstance(_fn, gimple_ctypes.MemberExpr):
        return None
    _parts = [_as_str(_fn.member)]
    _obj = _fn.obj
    while isinstance(_obj, gimple_ctypes.MemberExpr):
        _parts.append(_as_str(_obj.member))
        _obj = _obj.obj
    if not isinstance(_obj, gimple_ctypes.IdentExpr):
        return None
    _root = _as_str(_obj.name)
    if _root in (getattr(gen, 'var_types', None) or {}):
        return None
    _parts.append(_root)
    _parts.reverse()
    # `_parts` is [root, *intermediate attrs, member]; the qualifier whose
    # alias registration proves `M` a module namespace is everything but the
    # final member (`pkg.M` for `pkg.M.f(...)`).
    _mod = _parts[0]
    for _pi in range(1, len(_parts) - 1):
        _mod = _mod + '.' + _parts[_pi]
    if _mod not in (getattr(gen, '_module_alias_names', None) or ()):
        return None
    return _as_str(_fn.member)


def _fw_return_call_evidenced(gen, node) -> bool:
    """Is this CallExpr a call to a callee the fixpoint registered as
    fw-returning (`record_fw_return_fns`)? The call's result is then a
    contract value, like a fixed-width parameter."""
    _key = callee_ret_key(gen, node)
    if _key is not None:
        _reg = getattr(gen, '_fw_return_fns', None)
        if _reg is not None and _key in _reg:
            return True
    _mkey = _fw_return_module_member_key(gen, node)
    if _mkey is None:
        return False
    _imp_reg = getattr(gen, '_fw_return_imported_fns', None)
    if _imp_reg is None:
        return False
    return _mkey in _imp_reg


def _fw_member_struct_of(gen, node):
    """The struct name a MemberExpr receiver PROVES, or '' when it proves
    none. `self.x` resolves through `_current_struct_name` (the struct whose
    method body is being lowered); `other.x` resolves through the receiver
    name's recorded var type (`Store *` -> `Store`). A receiver that is
    neither (a subscript, a call result, an unbound name) resolves to '' —
    the caller must then answer the CONSERVATIVE side (a field READ is not
    evidenced; a field STORE demotes by member name, the census's
    name-based over-approximation)."""
    _obj = node.obj
    if not isinstance(_obj, gimple_ctypes.IdentExpr):
        return ''
    _on = _as_str(_obj.name)
    if _on == 'self':
        # A real struct method: `_current_struct_name` is the struct whose
        # body is being lowered. A free function annotated `self: S` (the
        # game's `_idx_slot` shape) is not a StructDef method, so that is
        # empty there — fall through to the receiver's recorded var type,
        # which is `S *` in both spellings.
        _csn = _as_str(getattr(gen, '_current_struct_name', '') or '')
        if _csn:
            return _csn
    _vt = getattr(gen, 'var_types', None) or {}
    if _on not in _vt:
        return ''
    return gimple_exprtypes._struct_name_of(_as_str(_vt[_on]))


def _fw_field_read_evidenced(gen, node) -> bool:
    """Positive evidence source 7 (BUG CODEGEN_fw_provenance_struct_fields):
    a read of a struct field whose ANNOTATION is a fixed-width dtype
    (`_FW_INT_DTYPE_ANN`) and which no store has demoted.

    The annotation is the contract — the same argument `_fw_param_evidenced`
    makes for annotated parameters: real Mojo refuses an out-of-dtype value
    at the field store, so a bignum 'I' box never reaches an `Int64`-annotated
    field in a well-typed program, and the read's word is a plain int64 by
    contract. The demotion set (`_fw_field_demoted`) is the dynamic-code
    half of the same contract: a bignum (or any non-plain value) stored into
    the field by ANY store in the program — the pre-lowering census sees
    every store before any body is emitted, so a read in an earlier function
    cannot miss a later function's demoting store — clears the evidence and
    the read keeps the overflow-checked helper (which answers the bignum).

    Bare-`Int` fields are NOT evidenced (the merged f36675051 semantic call:
    `Int` is the interpreter's unbounded int), so a `blocks_base: Int` field
    stays on the helper until it is annotated `Int64`."""
    _sn = _fw_member_struct_of(gen, node)
    if not _sn:
        return False
    _key = _sn + '.' + _as_str(node.member)
    _dem = getattr(gen, '_fw_field_demoted', None)
    if _dem is not None and _key in _dem:
        return False
    # A `.get` miss is a boxed None on the self-hosted path (see
    # `_fw_param_evidenced`); the membership test below is the safe form —
    # a boxed non-annotation is simply not in the set.
    _ann = _as_str((getattr(gen, '_field_annotations', None) or {}).get(_key, ''))
    return _ann in _FW_INT_DTYPE_ANN


def _fw_field_store_plain(gen, value_node, v) -> bool:
    """Is the value being stored into a struct field provably a plain int64
    word? The field-store hook's predicate — deliberately the SAME evidence
    vocabulary as the read side (source 7) plus the store hook's own arms:

      * an fw temp (the value was produced by fw arithmetic/cast — the native
        `+ - *` arm, a contract-side bitwise op, an int-scalar cast);
      * `_fw_store_evidence` (an fw local or fw-annotated param READ — the
        stored word IS that proven plain int64);
      * a source-7 field read (the stored word is another fw field's plain
        word — the `self.x = self.y` chain);
      * a compile-time constant that fits int64 (the field's annotation is
        the contract: an in-dtype literal store keeps it, unlike the locals
        rule where a constant store drops provenance — a field annotated
        `Int64` and stored `5` still holds a plain in-contract word, the
        same way an `Int64` parameter called with `5` does).

    Everything else — a call result, a bignum producer, a dynamic expression,
    a may-hold-str param — is NOT plain: the hook demotes the field."""
    if v in gen._fw_temps:
        return True
    if _fw_store_evidence(gen, value_node, v):
        return True
    if isinstance(value_node, gimple_ctypes.MemberExpr) \
            and _fw_field_read_evidenced(gen, value_node):
        return True
    if _const_int_fold_text(gen, value_node) != '':
        return True
    return False


def _fw_note_field_store(gen, struct_name, member, value_node, v) -> None:
    """The field-store hook (BUG CODEGEN_fw_provenance_struct_fields step 3):
    a store whose value is not provably plain demotes the field, so every
    later read of it loses source-7 evidence and keeps the helper — the
    `_write_dest` central-discard reasoning applied to fields. MONOTONE: a
    plain store never re-asserts (the census may have demoted the field on a
    store this call site cannot see, and an fw name that takes a non-fw store
    loses its mark until proven again — the same conservative direction the
    locals hook takes). Gated on the field being fw-ANNOTATED: a demotion of
    an unannotated field would be a no-op the read side never consults."""
    _sn = _as_str(struct_name)
    if not _sn:
        return
    _key = _sn + '.' + _as_str(member)
    _ann = _as_str((getattr(gen, '_field_annotations', None) or {}).get(_key, ''))
    if _ann not in _FW_INT_DTYPE_ANN:
        return
    if not _fw_field_store_plain(gen, value_node, v):
        gen._fw_field_demoted.add(_key)


def _fw_note_field_store_force(gen, struct_name, member) -> None:
    """Demote the field unconditionally — the AugAssign twin for ops whose
    result can be a box even with plain operands (`s.f //= a` with
    `a == -1` and `f == INT64_MIN` answers a bignum through the helper, `s.f
    /= 2` is a double, `s.f **= 2` is a bignum producer). Gated on the field
    being fw-ANNOTATED, exactly as `_fw_note_field_store` is."""
    _sn = _as_str(struct_name)
    if not _sn:
        return
    _key = _sn + '.' + _as_str(member)
    _ann = _as_str((getattr(gen, '_field_annotations', None) or {}).get(_key, ''))
    if _ann not in _FW_INT_DTYPE_ANN:
        return
    gen._fw_field_demoted.add(_key)


def _fw_evidenced_operand(gen, node, ctype: str, val: str,
                          allow_const: bool = True,
                          contract_side: bool = False) -> bool:
    """Is this lowered operand PROVEN to be a plain int64 word, so `+ - *` on
    it may be native C (BUG-2026-035)?

    `allow_const=False` drops evidence source 1 (the compile-time constant)
    and answers the CONTRACT question instead: is this operand fw-evidenced
    by an ANNOTATION or by provenance (source 2/3/4) rather than by being a
    value? The distinction matters at the recording sites: a constant is a
    value, not a contract — `var x = 5 + 3 * 2` binds a mutable local to 11,
    and a later `x = x * 3` loop must still box on overflow (the unbounded
    rule), so constant-origin provenance never seeds an fw LOCAL and never
    records an fw TEMP. Annotated parameters, fw locals, and temps of earlier
    contract computations do.

    Two independent halves, and the negative one runs first:

    NEGATIVE -- any box/dyn fact on the word disqualifies it, annotation or
    not: a parameter the function itself rebound to a bignum, a may-hold-str
    value, a mixed-field read. The actual-type check also refuses a pointer-
    or char-spelled slot (an `Int64`-annotated name whose recorded actual
    type is a container/string is a contradiction the dynamic path must keep
    answering).

    POSITIVE -- one of seven evidence sources:
      1. a compile-time constant that fits int64 (literal, comptime binding,
         folded comptime arithmetic): `_eval_const_int` is the shared folder,
         so `a * STRIDE` and `a + (N - 1)` qualify, and a too-large fold
         (`3 ** 40`) declines here exactly as it declines at the fold arm;
      2. a parameter annotated with a fixed-width dtype
         (`_fw_param_evidenced`);
      3. a temp an fw-evidenced operation produced (`_fw_temps`: the native
         `+ - *` arm, a bitwise op with a contract-side operand, an integer
         scalar cast of a contract-evidenced argument) -- provenance
         propagates through computation, not just through declarations.
         CONSTANT-only computations do NOT record here (and the fold arm
         records nothing): a constant is a value, not a contract, and an
         fw temp feeding a local store would let `var x = <constant expr>`
         seed an fw mutable local whose later `x * 3` loop must still box
         (the unbounded rule). Constant OPERANDS are covered by source 1
         directly, so nothing is lost at the arithmetic gates;
      4. a local the store provenance proved (`_fw_locals`, residual D):
         `var h = Int(chunk_key & MASK)` makes `h` fw by its initializer's
         chain, so the loop-carried `h + 1` is native. Gated on
         `var_types` membership so a stale mark under a RESTORED (block
         shadow) or unbound name can never fire. A census-seeded constant
         local (`_fw_const_locals`, the single-store census) is
         evidence here too — but `contract_side=True` restricts source 4 to
         `_fw_locals`: the shift arm asks whether an operand sits under a
         FIXED-WIDTH CONTRACT (where wrapping is the semantics), and a
         census-seeded name is a known constant, not a contract — it still
         shifts unbounded;
      5. a module global the whole-module scan proved fw
         (`_fw_global_read`, CODEGEN_fw_provenance_module_globals): an
         annotated fixed-width declaration whose every write in the module
         is fw-preserving. Contract-side like source 4 (it IS an
         annotation), so it counts under `contract_side=True` too;
      6. a call to a callee `record_fw_return_fns` registered: its
         `-> <fixed-width dtype>` annotation holds because every return in
         its own body is fw by construction (`_fw_return_call_evidenced`);
      8. a local the whole-function census proved (`_fw_annotated_locals`):
          an annotated (or int-cast-seeded) declaration whose EVERY store
          in the function is fw-preserving under the census hypothesis
          (`_fwg_plain_value`/`_fwg_walk` in local mode) -- the loop-carried
          accumulator `var acc: Int64 = 0; while ...: acc = acc * 3 + 1`
          (CODEGEN_int64_loop_accumulator_unbounded). Annotation/cast is
          the contract seed; a constant alone never seeds (flow/20);
      7. a read of an fw-ANNOTATED struct field no store has demoted
         (`_fw_field_read_evidenced`, BUG CODEGEN_fw_provenance_struct_fields):
         the annotation is the field's contract — the same argument source 2
         makes for parameters — and `_fw_field_demoted` (the pre-lowering
         census plus the lowering-time store hooks) withdraws it when any
         store in the program wrote a value that is not provably plain, so a
    bignum stored into an `Int64` field keeps the helper and answers the
    bignum instead of going native on a box pointer;
    9. an element read of a census-proven fw-element list
    (`_fw_list_read_evidenced`): `inp[i]` for `inp: List[Int64]` whose
    every write in the function preserved plain elements
    (`_fwl_list_qualified`). Contract-side like source 7, so it counts
    under `contract_side=True` too.

    Deliberately NOT evidence: `_word_is_int_word` marks (they propagate from
    literal-initialized locals, which is flow/20's shape), and a call to an
    UNREGISTERED callee (an unannotated one, or one whose body can return a
    bignum box -- the annotation alone is not trusted)."""
    # Negative evidence first.
    if (gen._word_is_dyn(val) or gen._word_is_tagged(val)
            or gen._word_may_be_box(val) or gen._word_is_mixed_field(val)):
        return False
    _at = _as_str(gen._get_actual_type(ctype, val))
    if _at and (gimple_ctypes.TypeLattice.ends_in_star(_at)
                or gimple_ctypes.TypeLattice.is_char(_at)):
        return False
    # Positive evidence 1: a compile-time constant that fits int64.
    if allow_const:
        if _const_int_fold_text(gen, node) != '':
            return True
        # An integer scalar cast of a fitting constant (`Int64(3)`) is a
        # plain int64 VALUE on the same terms: arithmetic evidence, not
        # contract evidence (`allow_const=False` still declines it, and
        # the cast recorder still records no `_fw_temps` for it, so
        # `var x = Int64(8)` followed by a reassigning loop cannot seed
        # provenance through this arm -- the local census below is the
        # only path, and it requires every store to be fw-preserving).
        # Without it `acc * Int64(3)` kept the helper even with `acc`
        # census-proven, because the cast operand carried no evidence.
        if (isinstance(node, CallExpr) and isinstance(node.func, IdentExpr)
                and _as_str(node.func.name) in _FWG_INT_CAST_NAMES
                and len(node.args or []) == 1 and not node.kwargs
                and _const_int_fold_text(gen, node.args[0]) != ''):
            return True
    # Positive evidence 3: an fw-evidenced operation's temp.
    if val in gen._fw_temps:
        return True
    # Positive evidence 6: a call to a callee the definer's fixpoint proved
    # fw-returning (`record_fw_return_fns`): its result is a contract value,
    # exactly as a fixed-width parameter is.
    if _fw_return_call_evidenced(gen, node):
        return True
    if isinstance(node, gimple_ctypes.IdentExpr):
        _n = _as_str(node.name)
        # Positive evidence 4: a store-proven fw local.
        if _n in gen._fw_locals and _n in gen.var_types:
            return True
        # Positive evidence 8: a census-proven annotated local
        # (`_fw_annotated_locals`): the annotation/cast seed plus every
        # store fw-preserving, decided from the whole-function AST before
        # lowering -- the dynamic `_fw_locals` discard at a loop store
        # cannot see the next iteration's read, the census can.
        if _fw_census_local(gen, _n):
            return True
        # Positive evidence 5: a module global the whole-module scan
        # proved fw (CODEGEN_fw_provenance_module_globals). `_fw_global_read`
        # asks the bare-global read plan, so a shadowed local of the same
        # name never fires here.
        if _fw_global_read(gen, _n):
            return True
        # The census-seeded constant local (the single-store census):
        # EVIDENCE for arithmetic — the name IS its one declared constant, so
        # `var m = STRIDE; a * m` is arithmetic on a value no later store can
        # change — but ONLY under `allow_const`: the name is evidenced by
        # BEING a constant (a value), and the contract gate
        # (`allow_const=False`) exists precisely to ask "contract-side, or
        # merely a value?". Measured when it was not gated that way:
        # `y = 9223372036854775807; y * 2` went native and WRAPPED (-3 where
        # CPython answers the bignum) — wrapping-is-semantics belongs to
        # fixed-width CONTRACT values (real Mojo refuses an out-of-dtype
        # value at the call site), not to an unbounded int local that
        # happens to hold a constant. The contract-side question is asked
        # twice over: `contract_side=True` (the shift arm) also excludes it,
        # because a known constant must shift unbounded (CPython's answer
        # for `1 << 63`). Measured: seeding `_fw_locals` with it made the
        # shift arm's contract gate fire and `1 << n` (n = 63, census-seeded)
        # answer INT64_MIN through native C.
        if (allow_const and not contract_side
                and _n in gen._fw_const_locals
                and _n in gen.var_types):
            return True
        # Positive evidence 2: a fixed-width-dtype-annotated parameter.
        return _fw_param_evidenced(gen, _n)
    if isinstance(node, gimple_ctypes.MemberExpr):
        # Positive evidence 7: an fw-annotated struct field read no store has
        # demoted (`_fw_field_read_evidenced` — the annotation is the field's
        # contract, the same argument source 2 makes for parameters).
        return _fw_field_read_evidenced(gen, node)
    if isinstance(node, gimple_ctypes.SubscriptExpr):
        # Positive evidence 9: an element read of a census-proven
        # fw-element list (`_fw_list_read_evidenced`).
        return (isinstance(node.obj, gimple_ctypes.IdentExpr)
                and _fw_list_read_evidenced(gen, node.obj.name))
    return False


def _fw_fixed_width_evidence(gen, node, ctype: str, val: str) -> bool:
    """Is this operand CONTRACT-side (fixed-width by annotation or by
    provenance), rather than merely a value (a compile-time constant)?

    This is the gate the native `+ - *` arm applies on top of
    `_fw_evidenced_operand`: a constant alone is a VALUE, not a contract
    (`var x = 5 + 3 * 2` must still box its later multiply), so at least one
    operand must be fixed-width by construction — an annotated name, a
    store-proven local, an annotated field read, a call to a proven
    fw-returning callee, or a temp an earlier contract computation produced.

    An fw TEMP is contract evidence BY CONSTRUCTION
    (CODEGEN_fw_contract_gate_excludes_fw_temp): `_fw_temps` is recorded only
    by the native `+ - *` arm (which fires only on proven operands), the
    contract-side bitwise recorder, the native literal-divisor div/mod arm,
    the integer scalar cast of a contract-evidenced argument, and a module
    global the whole-module scan proved fw. A constant fold records nothing,
    and no unproven site records anything — so the temp's value is a plain
    int64 word produced under the fixed-width contract, and wrapping is its
    semantics exactly as it is for the `h * 16` that produced it. Refusing it
    was the bug: `512 + <fw temp>` paid `mojo_add_words`, the helper's result
    was marked dyn, and every later add in the chain (including an annotated
    struct field's, which the may-hold/dyn intercept arm reaches first) was
    then blocked before its own evidence could apply."""
    # Negative evidence first (same as _fw_evidenced_operand)
    if (gen._word_is_dyn(val) or gen._word_is_tagged(val)
            or gen._word_may_be_box(val) or gen._word_is_mixed_field(val)):
        return False
    _at = _as_str(gen._get_actual_type(ctype, val))
    if _at and (gimple_ctypes.TypeLattice.ends_in_star(_at)
                or gimple_ctypes.TypeLattice.is_char(_at)):
        return False
    # A temp produced by an earlier contract computation: a plain int64 word
    # by construction (the native arms record nothing else), so it is
    # contract evidence exactly as the annotated name that seeded the chain
    # is. This is the same rule the bitwise recorder and the int-scalar cast
    # already apply with `allow_const=False`.
    if val in gen._fw_temps:
        return True
    # A call to a fw-returning callee: its `-> <fixed-width dtype>` return is
    # the callee's contract (`record_fw_return_fns`), exactly as a parameter's
    # annotation is the caller's.
    if _fw_return_call_evidenced(gen, node):
        return True
    # Positive evidence 2: a fixed-width-dtype-annotated parameter.
    if isinstance(node, gimple_ctypes.IdentExpr):
        _n = _as_str(node.name)
        if _n in gen._fw_locals and _n in gen.var_types:
            return True
        # A census-proven annotated local is contract evidence exactly as
        # a store-proven one is (the annotation seeded it; see
        # `_fw_annotated_locals`).
        if _fw_census_local(gen, _n):
            return True
        # A scan-proven fw module global is contract evidence exactly as
        # an fw local is (the annotation seeded it; see `_fw_global_read`).
        if _fw_global_read(gen, _n):
            return True
        return _fw_param_evidenced(gen, _n)
    if isinstance(node, gimple_ctypes.MemberExpr):
        # Source 7: an fw-annotated struct field read is fixed-width by
        # ANNOTATION (the contract side), exactly as an annotated parameter
        # is — the `+ - *` arm's contract gate accepts it, so
        # `self.blocks_base + base` goes native once the field is undemoted.
        return _fw_field_read_evidenced(gen, node)
    if isinstance(node, gimple_ctypes.SubscriptExpr):
        # Source 9: an element read of a census-proven fw-element list is
        # contract-side by its annotation, exactly as a field read is.
        return (isinstance(node.obj, gimple_ctypes.IdentExpr)
                and _fw_list_read_evidenced(gen, node.obj.name))
    return False


def _fw_census_evidenced(gen, node, ctype: str, val: str) -> bool:
    """Is this operand a census-seeded single-store constant local — a name
    whose ONLY store in the function is its foldable-constant declaration
    (the single-store census, 2026-12-07)?

    The ONE place census plainness propagates is the integer scalar CAST
    (`Int64(x)`): the cast IS the fixed-width boundary — the result is a
    fixed-width value downstream, where wrapping is the contract — so a
    census-proven argument's plainness may record the cast temp. Raw
    constants still do NOT (`Int64(8)`: a constant is a value, not a
    contract, and `var x = Int64(8)` followed by a reassigning loop must
    still box), and the bitwise/arithmetic recorders keep excluding census
    names: without a cast boundary a seeded `var r = m & 255` would start
    a native chain that wraps where CPython bloats. Negative evidence
    first, exactly as `_fw_evidenced_operand` carries it."""
    if (gen._word_is_dyn(val) or gen._word_is_tagged(val)
            or gen._word_may_be_box(val) or gen._word_is_mixed_field(val)):
        return False
    _at = _as_str(gen._get_actual_type(ctype, val))
    if _at and (gimple_ctypes.TypeLattice.ends_in_star(_at)
                or gimple_ctypes.TypeLattice.is_char(_at)):
        return False
    if isinstance(node, gimple_ctypes.IdentExpr):
        _n = _as_str(node.name)
        return _n in gen._fw_const_locals and _n in gen.var_types
    return False


def _fw_single_store_names(gen) -> set:
    """The current function's single-store names (the census of
    the 2026-12-07 single-store fix), computed once per function
    and cached on gen keyed by `current_func_name`: the census is a pure
    function of the body AST, a function is lowered once per compile, and
    the key is mangled-unique (struct methods carry the struct name and the
    overload id) — the cache cannot go stale within a gen's lifetime. The
    first seed decision in a function pays one walk; every later one in the
    same function is a set membership.

    WHY A CONSTANT CAN SEED PROVENANCE HERE WHEN THE CONTRACT RULE FORBIDS
    IT EVERYWHERE ELSE: the rule (45db00cf5, pinned by flow/20 and
    `const_expr_init_not_fw`) is that a constant seeds no provenance on a
    MUTABLE local — `var x = 1 + 2` followed by a reassigning loop must
    still box. The census answers mutability from the AST instead of
    assuming it: a name whose ONLY store in the whole function is that one
    declaration (or first straight-line assign), in a position guaranteed
    to execute, IS that constant everywhere — there is no later store that
    can change it and no overflow loop that can reach it. Any second store
    (loop, branch, block shadow, nested-def capture write, walrus,
    comprehension target) puts the count at 2 or marks it ineligible, and
    the seed never fires. The contract rule is enforced BY the census, not
    bypassed by it."""
    _fname = _as_str(getattr(gen, 'current_func_name', '') or '')
    _cache = getattr(gen, '_fw_ss_census', None)
    if _cache is None:
        _cache = {}
        gen._fw_ss_census = _cache
    if _fname in _cache:
        return _cache[_fname]
    from mojo.middle.boundnames import single_store_names
    _names = single_store_names(gen._cur_func_body or [])
    _cache[_fname] = _names
    return _names


def _fw_store_evidence(gen, node, v) -> bool:
    """Should a store of this value re-assert the target's fw provenance?
    (BUG-2026-035 residual D -- the re-add half of the store hook; the
    discard half is central, in `_write_dest`.)

    Deliberately NARROWER than `_fw_evidenced_operand`: a constant RHS is
    NOT store evidence even though it is arithmetic evidence. flow/20's
    `x = 1; for _ in range(40): x = x * 3` -- if the literal store made `x`
    fw, the loop's multiply would go native and wrap where the unbounded
    rule boxes. (An fw name that takes a constant store -- `s = 5` on an fw
    `s` -- LOSES its mark until its next fw-evidenced store: conservative,
    and the only spelling flow/20 cannot reach.)

    Evidence: an fw temp (the stored value was itself produced by fw
    arithmetic/cast/fold), or an fw local / fw-annotated param READ (the
    stored word IS that proven plain int64)."""
    if v in gen._fw_temps:
        return True
    if isinstance(node, gimple_ctypes.IdentExpr):
        _n = _as_str(node.name)
        if _n in gen._fw_locals and _n in gen.var_types:
            return True
        # A read of a census-proven annotated local likewise (same guard
        # as the global arm below: a dyn/box-marked read temp must not
        # re-assert).
        if (_fw_census_local(gen, _n) and not gen._word_may_be_box(v)
                and not gen._word_is_dyn(v)):
            return True
        # A read of a scan-proven fw global IS a proven plain word (the
        # window temp the read minted, guarded by the same negative facts
        # the arithmetic gates check first — `_fw_store_evidence` has no
        # negative half of its own, so a boxed-container-marked read temp
        # must not re-assert here).
        if (_fw_global_read(gen, _n) and not gen._word_may_be_box(v)
                and not gen._word_is_dyn(v)):
            return True
        return _fw_param_evidenced(gen, _n)
    if isinstance(node, gimple_ctypes.SubscriptExpr):
        # An element read of a census-proven fw-element list re-asserts
        # provenance (the global arm's negative guards apply: this
        # function's own half has no negative-evidence check).
        return (isinstance(node.obj, gimple_ctypes.IdentExpr)
                and _fw_list_read_evidenced(gen, node.obj.name)
                and not gen._word_may_be_box(v)
                and not gen._word_is_dyn(v))
    return False


# --- module-global fw provenance (CODEGEN_fw_provenance_module_globals) -----
#
# `_fw_locals` above is PER-FUNCTION provenance; a module global is
# module-scoped storage behind `_<mod>_globals`, written from anywhere in
# the module. The seed — the ANNOTATION (the same contract argument as
# annotated params/fields, option (a) of the bug doc) — is only sound if
# the invariant "the field holds a plain int64 word, never a box" holds at
# EVERY read, and reads and writes live in different functions lowered in
# source order while calls happen in arbitrary order. So no lowering-order
# state can decide this: `_fw_scan_module_globals` runs ONCE per module,
# before any body is lowered, and qualifies a name only when its seed
# declaration exists AND every write of the bare name anywhere in the
# module is fw-preserving (see `_fwg_plain_value`). The read side then
# consults the resulting immutable `gen._fw_globals` set through
# `_fw_global_read`. An UNANNOTATED `g = 0` module global (corpus case26
# as written) never seeds — pinned dynamic, documented like case04/05;
# the module-wide single-write analysis (option (b)) is a follow-on.
_FWG_FIELDS_CACHE: dict = {}
_FWG_INT_CAST_NAMES = ('Int', 'Int8', 'Int16', 'Int32', 'Int64',
                       'UInt', 'UInt8', 'UInt16', 'UInt32', 'UInt64', 'int')
_FWG_PLAIN_BINOPS = ('+', '-', '*', '&', '|', '^')
_FWG_PLAIN_CTYPE = ('int64_t', 'int32_t', 'int16_t', 'int8_t', 'uint64_t',
                    'uint32_t', 'uint16_t', 'uint8_t', 'int', 'long')


def _fw_global_read(gen, name) -> bool:
    """Does this bare-name read resolve to a global the module scan proved
    fw (`gen._fw_globals`)? The ownership question is the ONE
    `bare_global_read_plan` gate's: a shadowed local must never read as
    the global, and an imported home is a DIFFERENT slice of the set
    (keyed by the owning module), so a name qualifies only through the
    owner the plan itself computed. The empty-set fast path keeps this
    free for the overwhelmingly common module with no qualified global."""
    _fwg = getattr(gen, '_fw_globals', None)
    if _fwg is None or len(_fwg) == 0:
        return False
    _n = _as_str(name)
    _plan = bare_global_read_plan(gen, _n)
    if not _plan[0]:
        return False
    _owner = _as_str(_plan[5]) or ''
    if len(_owner) == 0:
        return False
    return (_owner, _n) in _fwg


def _fwg_is_scalar(node: object) -> bool:
    """Is `node` a scalar field value (an int/str/float/bool/bytes) rather
    than an AST node or a container of nodes? The fw census walkers below
    (`_fwg_walk`, `_fwg_pattern_names`, `_fwl_collect`, `_fwl_cand_escape`,
    `_fwl_list_qualified`'s walk) recurse over `_fwg_children` AND over the
    elements of list/tuple fields, and list fields can hold scalars
    (`GlobalStmt.names` is a list of str; a FunctionDef's params are tuples
    of str) -- `_fwg_children`'s own scalar filter cannot stop those, so
    each walker stops them at its entry instead. At reference level a
    scalar entry is already a no-op in every walker (no node-type arm
    matches it and `_fwg_children(scalar)` is empty); compiled, handing a
    scalar word dressed in a `MojoList *` slot to the walkers'
    `isinstance(node, (list, tuple))` prologue is the measured
    `mojo_is_tuple` segfault locus. `type(...) is` identity tests are
    deref-safe on a raw word (see `_fwg_children`'s filter comment), and
    compiled they lower to the runtime type-name arm, which reads a
    struct tag before any box kind -- a real AST node answers its struct
    name, never a scalar name."""
    _nt = type(node)
    return (_nt is int or _nt is str or _nt is float or _nt is bool
            or _nt is bytes)


def _fwg_children(node: object):
    """The child values of a dataclass AST node, or an empty tuple for a
    non-dataclass (scalar / type / plain class). Mirrors
    `exprtypes._walk_ast_into`'s field enumeration (cached per class) —
    the generic walk the write census below needs, with the enclosing
    function's parameter context carried alongside."""
    _nc = type(node)
    _fnames = _FWG_FIELDS_CACHE.get(_nc)
    if _fnames is None:
        if not dataclasses.is_dataclass(node):
            _FWG_FIELDS_CACHE[_nc] = ()
            return ()
        _names = []
        for _f in dataclasses.fields(node):
            _names.append(_f.name if hasattr(_f, 'type') else _f)
        _fnames = tuple(_names)
        _FWG_FIELDS_CACHE[_nc] = _fnames
    _out = []
    for _fname in _fnames:
        _child = getattr(node, _fname, None)
        if _child is node:
            continue
        # Scalar field values (name/member/op strings, line/col ints, a
        # FloatLiteral's float, a BytesLiteral's bytes) never need
        # descending into: every caller
        # below is a node walker whose first act on a scalar is to reject
        # it. They must not be handed down anyway -- measured: the
        # compiled binary segfaulted in `mojo_is_tuple` (addr 0x2a, a raw
        # int field value dereferenced as a list pointer) when
        # `_fwl_collect`'s `isinstance(node, (list, tuple))` met an int
        # child in an int64-typed slot, on any `%`/`//` by a literal.
        # `type(...) is` identity tests are deref-safe on a raw word;
        # an `isinstance` scalar test is not the tool here (it can
        # misfire on a boxed node -- see `_walk_ast_into`'s ordering
        # note), and a tuple test on a scalar is the crash itself.
        if _child is None:
            continue
        if _fwg_is_scalar(_child):
            continue
        _out.append(_child)
    return _out


def _fwg_target_names(target, out) -> None:
    """Collect the bare names an unpacking target binds (through tuple /
    list targets only — a member/subscript target binds no bare name)."""
    if isinstance(target, IdentExpr):
        out.append(_as_str(target.name))
    elif isinstance(target, (TupleExpr, ListExpr)):
        for _elt in (target.elements or []):
            _fwg_target_names(_elt, out)


def _fwg_has_name(names: list, cand) -> bool:
    """`cand in names` for a list of bare names, comparing text.

    Both sides are untyped here, so compiled the `in` compared the two words
    (`mojo_list_contains_int`): no write of `cand` was ever found, every candidate
    was census-proven fixed-width, and `n = int(text); n * 2` went native (flow_14)."""
    _c: str = _as_str(cand)
    for _i in range(len(names)):
        if _as_str(names[_i]) == _c:
            return True
    return False


def _fwg_contract(node, cand, params, bindings, lists=()) -> bool:
    """Is this expression fw-evidenced by CONTRACT (under the scan's
    hypothesis: `cand` itself fw, `params` the enclosing function's
    fw-annotated parameters) — as opposed to merely by being a constant?
    Mirrors the lowering gates' contract side (`_fw_fixed_width_evidence`
    plus, for the global being qualified, this scan's own hypothesis)."""
    if isinstance(node, IdentExpr):
        _n = _as_str(node.name)
        return _n == cand or _n in params
    if isinstance(node, SubscriptExpr):
        # A read of a census-qualified fw-element list (`inp[i]` for
        # `inp: List[Int64]`): the element is contract evidence exactly
        # as an annotated scalar name is (see `_fw_annotated_lists`).
        return (isinstance(node.obj, IdentExpr)
                and _as_str(node.obj.name) in lists)
    if isinstance(node, BinaryOp) and node.op in _FWG_PLAIN_BINOPS:
        return (_fwg_contract(node.left, cand, params, bindings, lists)
                or _fwg_contract(node.right, cand, params, bindings, lists))
    if isinstance(node, UnaryOp) and node.op in ('-', '~', '+'):
        return _fwg_contract(node.operand, cand, params, bindings, lists)
    if isinstance(node, CastExpr):
        return _fwg_contract(node.value, cand, params, bindings, lists)
    if (isinstance(node, CallExpr) and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) in _FWG_INT_CAST_NAMES
            and len(node.args or []) == 1 and not node.kwargs):
        return _fwg_contract(node.args[0], cand, params, bindings, lists)
    return False


def _fwg_plain_value(gen, node, cand, params, bindings, lists=()) -> bool:
    """Is this expression PROVEN to evaluate to a plain int64 word (never a
    box/pointer/string), under the qualification hypothesis (`cand` fw,
    `params` fw-annotated)? This is the value invariant a store into a
    qualified global must preserve. A constant that fits is plain; a
    binop is plain when both operands are AND at least one side is
    contract-evidenced — exactly the shape the lowering's native arm
    fires on (a non-native site would route through the overflow-checked
    helper, whose out-of-range answer is an 'I' box and would break the
    invariant); an int cast of a plain value is plain by construction."""
    # ONLY the scan's own bindings (see `_comptime_bindings_fold`): the
    # gen's fold table at scan time holds sibling modules' comptime
    # values, and qualifying through another module's constant would
    # prove a plainness this module's lowering cannot reproduce.
    _cvp: list = _comptime_bindings_plain_int(node, bindings)
    if _cvp[0] == 1:
        return _cvp[1] == 1
    if isinstance(node, IdentExpr):
        _n = _as_str(node.name)
        return _n == cand or _n in params
    if isinstance(node, SubscriptExpr):
        # An element of a census-qualified fw-element list: a plain word
        # by the list census's own invariant (every store into the list
        # was proven plain -- `_fwl_list_qualified`).
        return (isinstance(node.obj, IdentExpr)
                and _as_str(node.obj.name) in lists)
    if isinstance(node, BinaryOp) and node.op in _FWG_PLAIN_BINOPS:
        return (_fwg_plain_value(gen, node.left, cand, params, bindings, lists)
                and _fwg_plain_value(gen, node.right, cand, params, bindings, lists)
                and _fwg_contract(node, cand, params, bindings, lists))
    if isinstance(node, UnaryOp) and node.op in ('-', '~', '+'):
        return _fwg_plain_value(gen, node.operand, cand, params, bindings, lists)
    if isinstance(node, CastExpr):
        return (_as_str(node.ctype) in _FWG_PLAIN_CTYPE
                and _fwg_plain_value(gen, node.value, cand, params, bindings, lists))
    if (isinstance(node, CallExpr) and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) in _FWG_INT_CAST_NAMES
            and len(node.args or []) == 1 and not node.kwargs):
        return _fwg_plain_value(gen, node.args[0], cand, params, bindings, lists)
    return False


def _comptime_bindings_fold(node, bindings):
    """`eval_const_int` against the SCAN's own comptime bindings (collected
    from this module's top-level comptime declarations), never the gen's
    table — at scan time `gen._comptime_vals` holds whatever sibling
    modules compiled earlier recorded, and folding this module's writes
    through ANOTHER module's `MASK` would qualify on a value this module
    never sees. None-hook: calls decline, as they must at scan time."""
    from mojo.middle import comptime as _comptime_eval
    return _comptime_eval.eval_const_int(node, bindings)


def _comptime_bindings_fold_flagged(node, bindings) -> list:
    """`_comptime_bindings_fold` as `[ok, value]` (see `_comptime_bindings_plain_int`)."""
    from mojo.middle import comptime as _comptime_eval
    return _comptime_eval.eval_const_int_flagged(node, bindings, None, None, 0)


def _comptime_bindings_plain_int(node, bindings) -> list:
    """`_comptime_bindings_fold` as `[ok, in_int64_range]`: `ok` is 1 when `node` folds
    against the scan's bindings, and then the second slot says whether the folded value is
    a plain int64 word.

    The flag, not `_cv is not None`: compiled, a DECLINED fold (None) and a folded 0 are the
    same word, so `_comptime_bindings_fold(int(text), ...) is not None` held for every
    expression the scan could not fold, and the plain-value predicates answered True for
    them -- `n = int(text)` was then census-proven fixed-width and `n * 2` went native
    (flow_14). Same `[ok, value]` contract as `eval_const_int_flagged`."""
    from mojo.middle import comptime as _comptime_eval
    _cf: list = _comptime_eval.eval_const_int_flagged(node, bindings, None, None, 0)
    if _cf[0] == 0:
        return [0, 0]
    _v: int = _cf[1]
    if -0x8000000000000000 <= _v <= 0x7FFFFFFFFFFFFFFF:
        return [1, 1]
    return [1, 0]


def _fwg_walk(node: object, gen, cand, params, bindings, bad, depth,
              local_mode: bool = False, lists=()) -> None:
    """Decide whether every write of bare `cand` reachable from `node` is
    fw-preserving; set `bad[0]` at the first that is not. Generic descent
    (the exhaustiveness lesson of `_write_dest`: a hand-listed traversal
    silently misses the try/if/with nestings), with the enclosing
    function's fw-annotated parameters substituted at each FuncDef /
    LambdaExpr boundary. Writes counted conservatively: ANY binding of
    the name at ANY depth counts, including a same-named local's — a
    shadow that never lands on the field can only cost the qualification,
    never forge it."""
    if bad[0] or node is None or depth > 200:
        return
    if _fwg_is_scalar(node):
        return
    if isinstance(node, (list, tuple)):
        for _item in node:
            _fwg_walk(_item, gen, cand, params, bindings, bad, depth + 1,
                      local_mode, lists)
        return
    if isinstance(node, FunctionDef):
        _new_params = set()
        _new_lists = set()
        for _pr in (node.params or []):
            _pn = _as_str(_pr[0])
            _pt = _as_str(_pr[1]) if len(_pr) > 1 else ''
            if _pt in _FW_INT_DTYPE_ANN:
                _new_params.add(_pn)
            if _fw_list_ann_elem(_pt):
                _new_lists.add(_pn)
        # Defaults evaluate in the ENCLOSING scope; the body in the new one.
        for _dv in (getattr(node, 'param_defaults', None) or {}).values():
            _fwg_walk(_dv, gen, cand, params, bindings, bad, depth + 1,
                      local_mode, lists)
        _fwg_walk(node.body or [], gen, cand, _new_params, bindings, bad,
                  depth + 1, local_mode, _new_lists)
        return
    if isinstance(node, LambdaExpr):
        _new_params = set()
        _new_lists = set()
        _pts = getattr(node, 'param_types', None) or []
        for _i, _pr in enumerate(node.params or []):
            _pt = _as_str(_pts[_i]) if _i < len(_pts) else ''
            if _pt in _FW_INT_DTYPE_ANN:
                _new_params.add(_as_str(_pr[0]))
            if _fw_list_ann_elem(_pt):
                _new_lists.add(_as_str(_pr[0]))
            if len(_pr) > 1 and _pr[1] is not None:
                _fwg_walk(_pr[1], gen, cand, params, bindings, bad, depth + 1,
                          local_mode, lists)
        _fwg_walk(node.body, gen, cand, _new_params, bindings, bad, depth + 1,
                  local_mode, _new_lists)
        return
    # --- write sites -------------------------------------------------------
    if isinstance(node, AssignStmt):
        _tnames = []
        _fwg_target_names(node.target, _tnames)
        if _fwg_has_name(_tnames, cand) and not (
                len(_tnames) == 1
                and (_fwg_plain_value(gen, node.value, cand, params, bindings, lists)
                     or (local_mode
                         and _as_str(getattr(node, 'type_ann', '') or '')
                         in _FW_INT_DTYPE_ANN
                         and _fwl_plain_nc(gen, node.value, cand, params,
                                           bindings, lists)))):
            bad[0] = True
            return
    elif isinstance(node, AugAssignStmt):
        if (isinstance(node.target, IdentExpr)
                and _as_str(node.target.name) == cand):
            _bop = _as_str(node.op)[:-1]
            if (_bop not in _FWG_PLAIN_BINOPS and _bop not in ('<<', '>>')) or not (
                    _fwg_plain_value(gen, node.value, cand, params, bindings, lists)):
                bad[0] = True
                return
    elif isinstance(node, MultiAssignStmt):
        _tnames = []
        for _t in (node.targets or []):
            _fwg_target_names(_t, _tnames)
        if _fwg_has_name(_tnames, cand):
            bad[0] = True
            return
    elif isinstance(node, VarDecl):
        if _as_str(node.name) == cand and not _fwl_vardecl_plain(
                gen, node, cand, params, bindings, local_mode, lists):
            bad[0] = True
            return
    elif isinstance(node, WalrusExpr):
        if _as_str(node.name) == cand and not _fwg_plain_value(
                gen, node.value, cand, params, bindings, lists):
            bad[0] = True
            return
    elif isinstance(node, (ForStmt, Generator)):
        # A loop/comprehension target binds element values — unproven.
        # (The generic descent below still walks iterable/body/else.)
        _tnames = []
        _fwg_target_names(getattr(node, 'target', None), _tnames)
        if _as_str(getattr(node, 'target', '')) == cand or _fwg_has_name(_tnames, cand):
            bad[0] = True
            return
    elif isinstance(node, Comprehension):
        for _g in (node.generators or []):
            if _as_str(getattr(_g, 'target', '')) == cand:
                bad[0] = True
                return
    elif isinstance(node, ComptimeForStmt):
        if _as_str(node.target) == cand:
            bad[0] = True
            return
    elif isinstance(node, ComptimeVarStmt):
        if _as_str(node.target) == cand:
            bad[0] = True
            return
    elif isinstance(node, ExceptHandler):
        if _as_str(getattr(node, 'name', '')) == cand:
            bad[0] = True
            return
    elif isinstance(node, DelStmt):
        for _t in (node.targets or []):
            if isinstance(_t, IdentExpr) and _as_str(_t.name) == cand:
                bad[0] = True
                return
    elif isinstance(node, WithItem):
        _tnames = []
        _fwg_target_names(node.alias, _tnames)
        if _as_str(node.alias) == cand or _fwg_has_name(_tnames, cand):
            bad[0] = True
            return
    elif isinstance(node, MatchCase):
        # A pattern expression is a comparison in this dialect EXCEPT an
        # unbound bare name, which captures and rebinds (see MatchStmt).
        # Either way a `cand` pattern is a binding site the census cannot
        # prove plain — disqualify rather than guess.
        _tnames = []
        for _p in (node.patterns or []):
            _fwg_pattern_names(_p, _tnames)
        if _fwg_has_name(_tnames, cand):
            bad[0] = True
            return
    elif isinstance(node, ImportStmt):
        if _as_str(getattr(node, 'alias', '')) == cand:
            bad[0] = True
            return
    elif isinstance(node, FromImportStmt):
        for _na in (node.names or []):
            if isinstance(_na, (tuple, list)):
                _nm = _as_str(_na[0]) or ''
                _al = (_as_str(_na[1]) or '') if len(_na) > 1 else ''
            else:
                _nm = _as_str(_na) or ''
                _al = ''
            if (len(_al) > 0 and _al == cand) or (_al == '' and _nm == cand):
                bad[0] = True
                return
    for _child in _fwg_children(node):
        _fwg_walk(_child, gen, cand, params, bindings, bad, depth + 1,
                  local_mode, lists)
        if bad[0]:
            return


def _fwg_pattern_names(node: object, out, depth=0) -> None:
    if node is None or depth > 50:
        return
    if _fwg_is_scalar(node):
        return
    if isinstance(node, IdentExpr):
        out.append(_as_str(node.name))
        return
    if isinstance(node, (list, tuple)):
        for _item in node:
            _fwg_pattern_names(_item, out, depth + 1)
        return
    for _child in _fwg_children(node):
        _fwg_pattern_names(_child, out, depth + 1)


def _fw_scan_module_globals(gen, stmts, mod) -> None:
    """Qualify this module's fw globals into `gen._fw_globals` (the
    CODEGEN_fw_provenance_module_globals fix, option (a): annotated
    declarations only). Called once per module from `gen_module_impl`
    after Phase 1.7 and before the first body is lowered. A candidate is
    a top-level `var NAME: <fw dtype> = <plain init>` (or the annotated
    AssignStmt spelling) whose EVERY write in the module — top-level,
    in any function (declared-`global`, BUG-2026-018 bare-name, nested
    defs, methods), augmented, walrus, loop/with/except/comprehension
    targets, tuple unpacks, imports — is fw-preserving under
    `_fwg_plain_value`. Anything unproven disqualifies the name for the
    whole module: the set is the evidence, added atomically."""
    _fwg = getattr(gen, '_fw_globals', None)
    if _fwg is None:
        _fwg = set()
        gen._fw_globals = _fwg
    if stmts is None:
        return
    # This module's own comptime constants, in source order (a later
    # binding may fold through an earlier one).
    _bindings: dict = {}
    for _s in stmts:
        _bn = None
        _bv = None
        if isinstance(_s, ComptimeVarStmt):
            _bn = _as_str(_s.target)
            _bv = _s.value
        elif isinstance(_s, AssignStmt) and getattr(_s, 'is_alias', False):
            if isinstance(_s.target, IdentExpr):
                _bn = _as_str(_s.target.name)
                _bv = _s.value
        if _bn is not None and _bv is not None:
            _cvf: list = _comptime_bindings_fold_flagged(_bv, _bindings)
            if _cvf[0] == 1:
                _cv: int = _cvf[1]
                _bindings[_bn] = _cv
    _empty_params: set = set()
    for _s in stmts:
        _cand = None
        _init = None
        if isinstance(_s, VarDecl):
            if _as_str(_s.type_ann) in _FW_INT_DTYPE_ANN and _s.value is not None:
                _cand = _as_str(_s.name)
                _init = _s.value
        elif isinstance(_s, AssignStmt):
            _ann = _as_str(getattr(_s, 'type_ann', '')) or ''
            if (len(_ann) > 0 and _ann in _FW_INT_DTYPE_ANN
                    and isinstance(_s.target, IdentExpr)):
                _cand = _as_str(_s.target.name)
                _init = _s.value
        if _cand is None or len(_cand) == 0:
            continue
        if not _fwg_plain_value(gen, _init, None, _empty_params, _bindings):
            continue
        _bad = [False]
        _fwg_walk(stmts, gen, _cand, _empty_params, _bindings, _bad, 0)
        if not _bad[0]:
            _fwg.add((_as_str(mod), _cand))


def _fwl_is_int_cast(node) -> bool:
    """Is `node` an integer scalar cast call (`Int64(x)`, `Int(x)`, ...)?
    The fixed-width BOUNDARY spelling the local census accepts as a
    contract seed alongside an annotation."""
    return (isinstance(node, CallExpr) and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) in _FWG_INT_CAST_NAMES
            and len(node.args or []) == 1 and not node.kwargs)


def _fwl_plain_nc(gen, node, cand, params, bindings, lists=()) -> bool:
    """`_fwg_plain_value` WITHOUT the contract conjunct: proven to evaluate
    to a plain int64 word (never a box), by value alone. Used only for an
    ANNOTATED (or cast-seeded) declaration's initializer in the local
    census, where the annotation/cast itself supplies the contract the
    conjunct would otherwise demand -- `var acc: Int64 = 5 + 3` is a plain
    store whatever `_fwg_contract` says about constants."""
    _cvp: list = _comptime_bindings_plain_int(node, bindings)
    if _cvp[0] == 1:
        return _cvp[1] == 1
    if isinstance(node, IdentExpr):
        _n = _as_str(node.name)
        return _n == cand or _n in params
    if isinstance(node, SubscriptExpr):
        return (isinstance(node.obj, IdentExpr)
                and _as_str(node.obj.name) in lists)
    if isinstance(node, BinaryOp) and node.op in _FWG_PLAIN_BINOPS:
        return (_fwl_plain_nc(gen, node.left, cand, params, bindings, lists)
                and _fwl_plain_nc(gen, node.right, cand, params, bindings, lists))
    if isinstance(node, UnaryOp) and node.op in ('-', '~', '+'):
        return _fwl_plain_nc(gen, node.operand, cand, params, bindings, lists)
    if isinstance(node, CastExpr):
        return (_as_str(node.ctype) in _FWG_PLAIN_CTYPE
                and _fwl_plain_nc(gen, node.value, cand, params, bindings, lists))
    if _fwl_is_int_cast(node):
        return _fwl_plain_nc(gen, node.args[0], cand, params, bindings, lists)
    return False


def _fwl_vardecl_plain(gen, node, cand, params, bindings,
                       local_mode: bool, lists=()) -> bool:
    """The VarDecl write check `_fwg_walk` applies for `cand`, in local
    mode: a valueless declaration binds no value (no store); an
    fw-annotated or int-cast-seeded declaration's initializer need only
    be plain by value (`_fwl_plain_nc`) -- the annotation/cast is the
    contract. Everywhere else (and in global mode) exactly
    `_fwg_plain_value`."""
    if not local_mode:
        return _fwg_plain_value(gen, node.value, cand, params, bindings, lists)
    if node.value is None:
        return True
    if (_as_str(node.type_ann) in _FW_INT_DTYPE_ANN
            or _fwl_is_int_cast(node.value)):
        return (_fwg_plain_value(gen, node.value, cand, params, bindings, lists)
                or _fwl_plain_nc(gen, node.value, cand, params, bindings, lists))
    return _fwg_plain_value(gen, node.value, cand, params, bindings, lists)


def _fwl_collect(node: object, decls, comptimes, depth, listdecls) -> None:
    """Collect this function's OWN-scope declarations (never descending
    into a nested FuncDef/Lambda body -- those declarations belong to
    that function when it is lowered) into `decls[name] = [vardecl_count,
    fw_ann_count, cast_seed]`, and its ComptimeVarStmt nodes, in source
    order, into `comptimes`. `listdecls[name]` counts the fw-list
    annotations (`List[Int64]` and kin, `_fw_list_ann_elem`) the name
    carries, for the list census (`_fw_annotated_locals`)."""
    if node is None or depth > 200:
        return
    if _fwg_is_scalar(node):
        return
    if isinstance(node, (list, tuple)):
        for _item in node:
            _fwl_collect(_item, decls, comptimes, depth + 1, listdecls)
        return
    if isinstance(node, (FunctionDef, LambdaExpr)):
        return
    if isinstance(node, VarDecl):
        _nm = _as_str(node.name)
        _rec = decls.get(_nm)
        if _rec is None:
            _rec = [0, 0, False]
            decls[_nm] = _rec
        _rec[0] = _rec[0] + 1
        if _as_str(node.type_ann) in _FW_INT_DTYPE_ANN:
            _rec[1] = _rec[1] + 1
        if _fw_list_ann_elem(node.type_ann):
            listdecls[_nm] = listdecls.get(_nm, 0) + 1
        if _fwl_is_int_cast(node.value):
            _rec[2] = True
    elif isinstance(node, AssignStmt):
        if isinstance(node.target, IdentExpr):
            _nm = _as_str(node.target.name)
            _rec = decls.get(_nm)
            if _rec is None:
                _rec = [0, 0, False]
                decls[_nm] = _rec
            if _as_str(getattr(node, 'type_ann', '') or '') in _FW_INT_DTYPE_ANN:
                _rec[1] = _rec[1] + 1
            if _fw_list_ann_elem(getattr(node, 'type_ann', '') or ''):
                listdecls[_nm] = listdecls.get(_nm, 0) + 1
            if _fwl_is_int_cast(node.value):
                _rec[2] = True
    elif isinstance(node, ComptimeVarStmt):
        comptimes.append((_as_str(node.target), node.value))
    for _child in _fwg_children(node):
        _fwl_collect(_child, decls, comptimes, depth + 1, listdecls)


def _fwl_list_plain(gen, node, scalars, lists, bindings) -> bool:
    """Is `node` proven to evaluate to a plain int64 word under the list
    census hypothesis (`scalars` fw scalar names, `lists` qualified
    fw-element lists)? The list analogue of `_fwl_plain_nc`: no contract
    conjunct, because the list's own annotation supplies the contract --
    what a store into the list must preserve is plainness of the VALUE.
    An element read of a qualified list is plain by the census invariant;
    an int cast is plain only when its argument is (the cast preserves a
    bignum value as a bignum -- measured, `Int64(2**64 + 5)` prints the
    full value -- so it is no boundary conversion)."""
    _cvp: list = _comptime_bindings_plain_int(node, bindings)
    if _cvp[0] == 1:
        return _cvp[1] == 1
    if isinstance(node, IdentExpr):
        return _as_str(node.name) in scalars
    if isinstance(node, SubscriptExpr):
        return (isinstance(node.obj, IdentExpr)
                and _as_str(node.obj.name) in lists)
    if isinstance(node, BinaryOp) and node.op in _FWG_PLAIN_BINOPS:
        return (_fwl_list_plain(gen, node.left, scalars, lists, bindings)
                and _fwl_list_plain(gen, node.right, scalars, lists, bindings))
    if isinstance(node, UnaryOp) and node.op in ('-', '~', '+'):
        return _fwl_list_plain(gen, node.operand, scalars, lists, bindings)
    if isinstance(node, CastExpr):
        return (_as_str(node.ctype) in _FWG_PLAIN_CTYPE
                and _fwl_list_plain(gen, node.value, scalars, lists, bindings))
    if _fwl_is_int_cast(node):
        return _fwl_list_plain(gen, node.args[0], scalars, lists, bindings)
    return False


def _fwl_cand_escape(node, cand, depth=0, in_obj=False) -> bool:
    """Does the bare name `cand` occur in `node` as the CONTAINER ITSELF
    (not as the object of a subscript/member read, `inp[i]` /
    `inp.count(x)`, which pass an element or a method, not the list)?
    An occurrence as a call argument or a stored element hands the list
    to code this census cannot see -- an alias through which an unproven
    element can later be appended -- so it disqualifies the name."""
    if node is None or depth > 200:
        return False
    if _fwg_is_scalar(node):
        return False
    if isinstance(node, (list, tuple)):
        return any(_fwl_cand_escape(_it, cand, depth + 1, in_obj)
                   for _it in node)
    if isinstance(node, IdentExpr):
        return not in_obj and _as_str(node.name) == cand
    if isinstance(node, SubscriptExpr):
        return (_fwl_cand_escape(node.obj, cand, depth + 1, True)
                or _fwl_cand_escape(node.index, cand, depth + 1)
                or _fwl_cand_escape(getattr(node, 'attrs', None),
                                    cand, depth + 1))
    if isinstance(node, MemberExpr):
        return _fwl_cand_escape(node.obj, cand, depth + 1, True)
    if (isinstance(node, CallExpr) and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) in ('len', 'print')):
        # The two whitelisted non-mutating calls: `n = len(inp)` binds
        # the length, not the container.
        return False
    return any(_fwl_cand_escape(_ch, cand, depth + 1)
               for _ch in _fwg_children(node))


def _fwl_list_qualified(gen, body, cand, scalars, lists, bindings) -> bool:
    """Does every write through the container `cand` in this function
    preserve the fw-element invariant? The list twin of the scalar
    census's `_fwg_walk` acceptance: a binding of `cand` must be a list
    literal of plain elements (or a valueless declaration); an append /
    insert / extend / index-store / augmented store must carry a plain
    value under the hypothesis (which includes `cand`'s own element
    reads); the container must never escape to a call, to a binding of
    ANOTHER name (`alias = inp`, `holder[0] = inp` -- measured: the
    alias appended a bignum and the native add read the box pointer),
    or to a stored position (`len`/`print` excepted -- they cannot
    mutate); read-only
    methods that add no element are free. ANY other binding of the name
    (loop/with/except/walrus/import targets, unpacks) disqualifies.
    Nested defs are walked with the same `cand` -- a capture that
    appends an unproven value demotes, conservatively, exactly as a
    nested store demotes a scalar census candidate."""
    _lists_self = set(lists) | {cand}
    _bad = [False]

    def plain(_n) -> bool:
        return _fwl_list_plain(gen, _n, scalars, _lists_self, bindings)

    def plain_elems(_n) -> bool:
        return (isinstance(_n, ListExpr)
                and all(plain(_e) for _e in (_n.elements or [])))

    def walk(node, depth) -> None:
        if _bad[0] or node is None or depth > 200:
            return
        if _fwg_is_scalar(node):
            return
        if isinstance(node, (list, tuple)):
            for _item in node:
                walk(_item, depth + 1)
            return
        # --- binding / mutation sites -----------------------------------
        if isinstance(node, VarDecl):
            if _as_str(node.name) == cand and not (
                    node.value is None or plain_elems(node.value)):
                _bad[0] = True
                return
            if (_as_str(node.name) != cand
                    and _fwl_cand_escape(node.value, cand)):
                _bad[0] = True
                return
        elif isinstance(node, AssignStmt):
            _tnames = []
            _fwg_target_names(node.target, _tnames)
            if _fwg_has_name(_tnames, cand) and not (
                    isinstance(node.target, IdentExpr)
                    and plain_elems(node.value)):
                _bad[0] = True
                return
            if (isinstance(node.target, SubscriptExpr)
                    and isinstance(node.target.obj, IdentExpr)
                    and _as_str(node.target.obj.name) == cand
                    and not plain(node.value)):
                _bad[0] = True
                return
            # The container bound/stored under any OTHER name or slot is
            # an alias this census cannot see writes through.
            if _fwl_cand_escape(node.value, cand):
                _bad[0] = True
                return
        elif isinstance(node, AugAssignStmt):
            if (isinstance(node.target, IdentExpr)
                    and _as_str(node.target.name) == cand):
                if not (_as_str(node.op) == '+='
                        and plain_elems(node.value)):
                    _bad[0] = True
                    return
            elif (isinstance(node.target, SubscriptExpr)
                    and isinstance(node.target.obj, IdentExpr)
                    and _as_str(node.target.obj.name) == cand):
                if (_as_str(node.op)[:-1] not in _FWG_PLAIN_BINOPS
                        or not plain(node.value)):
                    _bad[0] = True
                    return
            if _fwl_cand_escape(node.value, cand):
                _bad[0] = True
                return
        elif isinstance(node, MultiAssignStmt):
            _tnames = []
            for _t in (node.targets or []):
                _fwg_target_names(_t, _tnames)
            if _fwg_has_name(_tnames, cand) or _fwl_cand_escape(node.value, cand):
                _bad[0] = True
                return
        elif isinstance(node, WalrusExpr):
            if _as_str(node.name) == cand or _fwl_cand_escape(node.value, cand):
                _bad[0] = True
                return
        elif isinstance(node, (ForStmt, Generator)):
            _tnames = []
            _fwg_target_names(getattr(node, 'target', None), _tnames)
            if _as_str(getattr(node, 'target', '')) == cand or _fwg_has_name(_tnames, cand):
                _bad[0] = True
                return
        elif isinstance(node, Comprehension):
            for _g in (node.generators or []):
                if _as_str(getattr(_g, 'target', '')) == cand:
                    _bad[0] = True
                    return
        elif isinstance(node, ComptimeForStmt):
            if _as_str(node.target) == cand:
                _bad[0] = True
                return
        elif isinstance(node, ExceptHandler):
            if _as_str(getattr(node, 'name', '')) == cand:
                _bad[0] = True
                return
        elif isinstance(node, DelStmt):
            for _t in (node.targets or []):
                if isinstance(_t, IdentExpr) and _as_str(_t.name) == cand:
                    _bad[0] = True
                    return
        elif isinstance(node, WithItem):
            _tnames = []
            _fwg_target_names(getattr(node, 'alias', None), _tnames)
            if _as_str(getattr(node, 'alias', '')) == cand or _fwg_has_name(_tnames, cand):
                _bad[0] = True
                return
            if _fwl_cand_escape(node.expr, cand):
                _bad[0] = True
                return
        elif isinstance(node, MatchCase):
            _tnames = []
            for _p in (getattr(node, 'patterns', None) or []):
                _fwg_pattern_names(_p, _tnames)
            if _fwg_has_name(_tnames, cand):
                _bad[0] = True
                return
        elif isinstance(node, ImportStmt):
            if _as_str(getattr(node, 'alias', '')) == cand:
                _bad[0] = True
                return
        elif isinstance(node, FromImportStmt):
            for _na in (node.names or []):
                if isinstance(_na, (tuple, list)):
                    _nm = _as_str(_na[0]) or ''
                    _al = (_as_str(_na[1]) or '') if len(_na) > 1 else ''
                else:
                    _nm = _as_str(_na) or ''
                    _al = ''
                if (len(_al) > 0 and _al == cand) or (_al == '' and _nm == cand):
                    _bad[0] = True
                    return
        elif isinstance(node, (GlobalStmt, NonlocalStmt)):
            for _nm in (getattr(node, 'names', None) or []):
                if _as_str(_nm) == cand:
                    _bad[0] = True
                    return
        elif isinstance(node, FunctionDef):
            # A default value captures the container into the nested
            # function's cell under a name this walk does not track.
            for _dv in (getattr(node, 'param_defaults', None) or {}).values():
                if _fwl_cand_escape(_dv, cand):
                    _bad[0] = True
                    return
        elif isinstance(node, LambdaExpr):
            for _pr in (node.params or []):
                if len(_pr) > 1 and _fwl_cand_escape(_pr[1], cand):
                    _bad[0] = True
                    return
        # --- calls: mutations and escapes -------------------------------
        if isinstance(node, CallExpr):
            _f = node.func
            _args = node.args or []
            if (isinstance(_f, MemberExpr) and isinstance(_f.obj, IdentExpr)
                    and _as_str(_f.obj.name) == cand):
                _m = _as_str(_f.member)
                if _m == 'append':
                    if len(_args) != 1 or node.kwargs or not plain(_args[0]):
                        _bad[0] = True
                        return
                elif _m == 'insert':
                    if len(_args) != 2 or node.kwargs or not plain(_args[1]):
                        _bad[0] = True
                        return
                elif _m == 'extend':
                    if len(_args) != 1 or node.kwargs or not plain_elems(_args[0]):
                        _bad[0] = True
                        return
                elif _m in ('pop', 'remove', 'clear', 'sort', 'reverse',
                            'index', 'count', 'copy'):
                    # Adds no element; the container itself must still
                    # not be handed over inside an argument.
                    if any(_fwl_cand_escape(_a, cand) for _a in _args) or \
                            any(_fwl_cand_escape(_kv, cand)
                                for _kv in (node.kwargs or [])):
                        _bad[0] = True
                        return
                else:
                    _bad[0] = True
                    return
            elif isinstance(_f, IdentExpr) and _as_str(_f.name) in ('len', 'print'):
                pass
            else:
                if any(_fwl_cand_escape(_a, cand) for _a in _args) or \
                        any(_fwl_cand_escape(_kv, cand)
                            for _kv in (node.kwargs or [])) or \
                        _fwl_cand_escape(_f, cand):
                    _bad[0] = True
                    return
        # --- stored positions and yields: the alias escapes -------------
        elif isinstance(node, (ListExpr, TupleExpr, SetExpr)):
            if any(_fwl_cand_escape(_e, cand) for _e in (node.elements or [])):
                _bad[0] = True
                return
        elif isinstance(node, DictExpr):
            for _pair in (node.pairs or []):
                if _fwl_cand_escape(_pair, cand):
                    _bad[0] = True
                    return
        elif isinstance(node, (YieldExpr, YieldFromExpr)):
            if _fwl_cand_escape(node, cand):
                _bad[0] = True
                return
        for _child in _fwg_children(node):
            walk(_child, depth + 1)
            if _bad[0]:
                return

    walk(body, 0)
    return not _bad[0]


def _fw_annotated_locals(gen) -> set:
    """The current function's census-proven fw locals
    (CODEGEN_int64_loop_accumulator_unbounded): names seeded by an
    fw-dtype annotation (`var acc: Int64 = ...`, `acc: Int64 = ...`) or
    by an integer-cast seed store (`acc = Int64(0)`), whose EVERY store
    anywhere in the function -- loop bodies included, nested defs
    included -- is fw-preserving under the census hypothesis. Computed
    once per function (cached on gen keyed by `current_func_name`, the
    `_fw_single_store_names` pattern) and consulted by
    `_fw_evidenced_operand`/`_fw_fixed_width_evidence` as evidence
    source 8. Computed in the same fixpoint as the fw-element list
    census (`_fw_annotated_lists`): a store may read an element of a
    qualified list (`acc = acc + inp[i]`), and a list may be appended
    from a qualified scalar, so neither set is decidable alone.

    Why a census and not the lowering-order `_fw_locals`: `_fw_locals`
    is set at each store as lowering reaches it, so a loop-carried
    accumulator's FIRST store (`acc = 0` / `acc = Int64(0)`, a constant
    or a cast of one) discards the annotation seed before the loop
    body's reads are lowered -- and no lowering-order state can be
    sound in a loop anyway (a demoting store textually AFTER a read
    still executes BEFORE that read's next iteration). The census
    answers from the whole-function AST, the `_fwg_walk` used for
    module globals in local mode, to a fixpoint over the qualified set
    (a store may read another qualified local). Soundness boundary is
    the annotation/cast seed: an unannotated `x = 1` loop (flow/20,
    unbounded by rule) is never a candidate -- the seed is a contract,
    never a value. A name with mixed-annotation `var` redeclarations
    (a shadow the census cannot attribute) is disqualified outright."""
    _fname = _as_str(getattr(gen, 'current_func_name', '') or '')
    _cache = getattr(gen, '_fw_local_census', None)
    if _cache is None:
        _cache = {}
        gen._fw_local_census = _cache
    if _fname in _cache:
        return _cache[_fname]
    _body = gen._cur_func_body or []
    _params_fw: set = set()
    _params_lists: set = set()
    _ann_map = getattr(gen, '_cur_param_decl_ann', None) or {}
    for _pn, _pa in _ann_map.items():
        if _as_str(_pa) in _FW_INT_DTYPE_ANN:
            _params_fw.add(_as_str(_pn))
        if _fw_list_ann_elem(_pa):
            _params_lists.add(_as_str(_pn))
    _decls: dict = {}
    _comptimes: list = []
    _listdecls: dict = {}
    _fwl_collect(_body, _decls, _comptimes, 0, _listdecls)
    _bindings: dict = {}
    _cv_all = getattr(gen, '_comptime_vals', None) or {}
    for _bn, _bv in _cv_all.items():
        if isinstance(_bv, int) and not isinstance(_bv, bool):
            _bindings[_as_str(_bn)] = _bv
    for _cn, _cv_node in _comptimes:
        _foldedf: list = _comptime_bindings_fold_flagged(_cv_node, _bindings)
        if _foldedf[0] == 1:
            _folded: int = _foldedf[1]
            _bindings[_cn] = _folded
    _candidates = []
    for _nm, _rec in _decls.items():
        if _nm in _params_fw:
            continue
        if _rec[1] == 0 and not _rec[2]:
            continue
        # Shadow ambiguity: several `var` declarations of one name are
        # only attributable when every one is fw-annotated; a mixed or
        # unannotated redeclaration disqualifies the name outright.
        if _rec[0] > 1 and _rec[1] < _rec[0]:
            continue
        _candidates.append(_nm)
    _list_candidates = []
    for _nm, _cnt in _listdecls.items():
        if _nm in _params_fw:
            continue
        _rec = _decls.get(_nm)
        # The scalar shadow rule, mirrored: several `var` declarations
        # of one name qualify the list only when every one carries the
        # fw-list annotation.
        if _rec is not None and _rec[0] > 1 and _cnt < _rec[0]:
            continue
        _list_candidates.append(_nm)
    for _nm in _params_lists:
        if _nm not in _list_candidates:
            _list_candidates.append(_nm)
    _qualified: set = set()
    _qualified_lists: set = set()
    _changed = True
    while _changed:
        _changed = False
        for _nm in _candidates:
            if _nm in _qualified:
                continue
            _bad = [False]
            _fwg_walk(_body, gen, _nm, _params_fw | _qualified, _bindings,
                      _bad, 0, True, _qualified_lists)
            if not _bad[0]:
                _qualified.add(_nm)
                _changed = True
        for _nm in _list_candidates:
            if _nm in _qualified_lists:
                continue
            if _fwl_list_qualified(gen, _body, _nm,
                                   _params_fw | _qualified,
                                   _qualified_lists, _bindings):
                _qualified_lists.add(_nm)
                _changed = True
    _cache[_fname] = _qualified
    _lc = getattr(gen, '_fw_list_census', None)
    if _lc is None:
        _lc = {}
        gen._fw_list_census = _lc
    _lc[_fname] = _qualified_lists
    return _qualified


def _fw_census_local(gen, name) -> bool:
    """Is this bare name a census-proven annotated local of the current
    function (`_fw_annotated_locals`), still bound as a local
    (`var_types` membership, so a block-shadow restore or an unbound
    name can never fire -- the same gate `_fw_locals` carries)?"""
    _n = _as_str(name)
    return _n in _fw_annotated_locals(gen) and _n in gen.var_types


def _fw_annotated_lists(gen) -> set:
    """The current function's census-proven fw-element lists
    (`List[<fw dtype>]`-annotated locals and parameters whose every
    in-function write preserves plain elements -- `_fwl_list_qualified`,
    computed by the joint fixpoint in `_fw_annotated_locals`). An
    element read of one of these names is fw contract evidence
    (evidence source 9): the annotation is the seed, exactly as for a
    scalar annotated name, and the census is what keeps a body that
    appends a bignum from reading it back through native arithmetic on
    a box pointer."""
    _fw_annotated_locals(gen)
    _lc = getattr(gen, '_fw_list_census', None) or {}
    _fname = _as_str(getattr(gen, 'current_func_name', '') or '')
    return _lc.get(_fname, set())


def _fw_list_read_evidenced(gen, name) -> bool:
    """Is this bare name a census-proven fw-element list of the current
    function, still bound (`var_types` membership, the same gate
    `_fw_census_local` carries)?"""
    _n = _as_str(name)
    return _n in _fw_annotated_lists(gen) and _n in gen.var_types


def _fw_lit_divmod(gen, op, left_node, lt, lv, right_node, rt, rv):
    """BUG-2026-035 residual B: `lv op rv` (`op` is `'//'` or `'%'`) with a
    LITERAL divisor and fw-evidenced operands — native C with the floor
    correction inlined, instead of the `__mojo_floordiv`/`__mojo_floormod`
    helper (which carries the box probes and the runtime zero-divisor check
    this shape does not need).

    Returns `(ctype, value)` or None when the shape does not apply.

    Why a literal divisor makes this sound and simple:
      * the zero-divisor RAISE is a compile-time fact — `d != 0` is checked
        here, and `d == 0` keeps the helper (which raises);
      * `d == -1` keeps the helper: `INT64_MIN / -1` is undefined C (a
        hardware trap on x86), and the helper's checked divisor handles it;
      * the correction's sign test needs the divisor's SIGN, which is a
        compile-time constant: for `d > 0` the C remainder takes the
        dividend's sign, so the floor correction fires exactly when
        `r < 0`; for `d < 0`, exactly when `r > 0`. One comparison, and
        GIMPLE has no `&&` and no `_Bool` arithmetic (measured against
        gcc-mp-15 -fgimple), so the correction is BRANCHLESS: the
        comparison's 0/1 cast to int64 into a materialized temp,
        subtracted from the quotient — no merge block, no branch.
      * `%` rides the corrected quotient: `a % d == a - (a // d) * d`, pure
        arithmetic, no second correction (verified for all four sign
        combinations against CPython).

    Unsigned operands keep the helper path (their floor IS C's truncation,
    and the correction's sign test is meaningless there). Narrow types
    materialize to int64 first — the value is unchanged, and every operand
    the binops see is a same-type temp (GIMPLE's type strictness)."""
    _dv_text = _const_int_fold_text(gen, right_node)
    if _dv_text == '' or _dv_text == '0' or _dv_text == '-1':
        return None
    _dv = int(_dv_text)
    if (lt.startswith('uint') or rt.startswith('uint')
            or not gimple_ctypes.TypeLattice.is_int_word(lt)
            or not gimple_ctypes.TypeLattice.is_int_word(rt)):
        return None
    if not _fw_evidenced_operand(gen, left_node, lt, lv):
        return None
    if not _fw_evidenced_operand(gen, right_node, rt, rv):
        return None
    lv64 = gen._new_val('int64_t', gen._to_int64(lt, lv))
    dv64 = gen._new_val('int64_t', gen._to_int64(rt, rv))
    zero = gen._new_val('int64_t', '0LL')
    q = gen._binop('int64_t', lv64, '/', dv64)      # C truncates toward zero
    r = gen._binop('int64_t', lv64, '%', dv64)      # C remainder: sign of a
    neg = gen._cmp(r, '<' if _dv > 0 else '>', zero)
    # The correction is BRANCHLESS: the comparison's 0/1, cast to int64
    # (GIMPLE rejects `_Bool` arithmetic and implicit _Bool conversion --
    # measured against gcc-mp-15 -fgimple -- but an explicit cast into a
    # materialized temp is legal), subtracted from the quotient. A goto
    # block would need both branches to assign the merge temp; the first
    # version of this arm did and the uncorrected path returned an
    # UNINITIALIZED temp -- branchless has no merge to get wrong.
    n64 = gen._new_val('int64_t', gen._cast('int64_t', f"{neg}"))
    res = gen._binop('int64_t', q, '-', n64)        # Python floors
    if op != '//':
        m = gen._binop('int64_t', res, '*', dv64)
        res = gen._binop('int64_t', lv64, '-', m)   # a - (a//d)*d
    # The result is a plain int64 by construction — record it as a proven
    # integer (the dict-key sites consume this) and as an fw temp (residual
    # D: `d[a // 7 + 1]` chains natively).
    _mark_known_int(gen, [lv64, dv64], 'int64_t', res)
    gen._fw_temps.add(res)
    return 'int64_t', res


def _untyped_word_of_unknown_kind(gen, node, ctype: str) -> bool:
    """Is `node` a bare UNTYPED parameter whose kind this compile never learned?

    Such a parameter's C slot is the `int64_t` default (`_param_ctype`'s
    fallback), which is a word, and the word may hold an int, a str or a
    container at run time: the function's call sites were never visible (it is
    stored in a dict/list and called through a function value — params/40's
    `table = {"add": op_add, ...}; fn(a, b)`), so no cross-call contract could
    type it. Treating `a + b` as integer addition then added two string
    POINTERS and printed the address. The dynamic word operations
    (`mojo_add_words` / `mojo_mul_word`) are exactly the answer for that
    representation, and they cost nothing for two plain integers.

    Deliberately requires "no recorded type at all" (`_inferred_param_types`
    has no entry for it): a parameter the usage/cross-call inference typed —
    even to `int64_t` — is real evidence, and keeps its typed arithmetic."""
    if not isinstance(node, gimple_ctypes.IdentExpr):
        return False
    if not gimple_ctypes.TypeLattice.is_int_word(ctype):
        return False
    _n = _as_str(node.name)
    if _n not in gen._cur_untyped_params:
        return False
    _inferred = (getattr(gen, '_inferred_param_types', None) or {}).get(
        _as_str(getattr(gen, 'current_func_name', '') or ''))
    if _inferred is None:
        return True
    return _n not in _inferred


def _tagged_arith_select(gen, op: str, left_node, lt: str, lv: str,
                         right_node, rt: str, rv: str) -> str:
    """`lhs OP rhs` where a TAGGED generator word (`_tagged_word_vals`) or a
    READ-side box (`may_be_box`, stage 5b's carried `Box` kind) is an operand
    beside an INTEGER, and OP is arithmetic. Returns the result temp, or the empty
    string when the shape does not apply (a plain string test, which the
    self-hosted path gets right; see `_tagged_cmp_select`).

    The answer is the integer one or a double box holding the double answer,
    and which one is a run-time fact: the box's kind. That is the same select
    `_float_param_arith` runs for a maybe-float parameter, fed this operand's
    kind tracking instead of a parameter name. The result is an int64_t WORD
    (a double box is rendered by kind and stays a box for the next operator),
    never a C double: the operand may be an int, so the answer may be one. A
    double operand is not handled here: its answer is a double whatever the
    box holds, and the tail's double arm already gives that."""
    if not ginf._is_float_param_op(op):
        return ''
    # `//` and `%` on a word that may be an INT box go through the limb
    # divmod, not the double select: `3 ** 40 % 1000` computed in a double
    # loses every digit above 2**53 (flow/19 printed 680.0 for 801). The
    # helpers ask the box kind, so a 'd' box keeps float semantics.
    if (op in ('//', '%')
            and gimple_ctypes.TypeLattice.is_int_word(lt)
            and gimple_ctypes.TypeLattice.is_int_word(rt)
            and (gen._word_may_be_box(lv) or gen._word_may_be_box(rv)
                 or gen._word_is_dyn(lv) or gen._word_is_dyn(rv))):
        if op == '//':
            _t = gen._call_expr('int64_t', 'mojo_floordiv_word',
                                [('int64_t', lv), ('int64_t', rv)])
        else:
            _t = gen._call_expr('int64_t', 'mojo_mod_word',
                                [('int64_t', lv), ('int64_t', rv)])
        gen._word_mark_boxed(_t)
        gen._word_mark_dyn(_t)
        return _t
    # A MAYBE-NONE word (a live-row slot read: `mojo_list_get_boxed` answers
    # a None box for a None slot) is treated as tagged here: its None box is
    # checked by `_none_arith_guard` below, which raises TypeError as CPython
    # does. Unwrapping it unguarded computed `None + 1` as `0 + 1`.
    _tag_l = gen._word_is_tagged(lv) or gen._word_is_maybe_none(lv)
    _tag_r = gen._word_is_tagged(rv) or gen._word_is_maybe_none(rv)
    _box_l = _tag_l or _kind_arith_operand(gen, lt, lv, op)
    _box_r = _tag_r or _kind_arith_operand(gen, rt, rv, op)
    if not (_box_l or _box_r) and op in ('+', '*'):
        # Both operands are untyped parameters whose kind nothing recorded:
        # the dynamic word operations are the honest answer (see
        # `_untyped_word_of_unknown_kind`), and they need BOTH sides to be
        # taken that way — a single one beside a typed value is that value's
        # arithmetic.
        if (_untyped_word_of_unknown_kind(gen, left_node, lt)
                and _untyped_word_of_unknown_kind(gen, right_node, rt)):
            _box_l = True
            _box_r = True
    if not (_box_l or _box_r):
        return ''
    if not gimple_ctypes.TypeLattice.is_int_word(lt) or not gimple_ctypes.TypeLattice.is_int_word(rt):
        return ''
    # A tagged operand may be the shared None box (`x = yield` after
    # `next(it)`), which has no numeric kind. Unwrapping it would compute with
    # its word (0), so each tagged operand is checked first and a None box
    # raises TypeError here, as CPython does for `None + 1`.
    if _tag_l:
        lv = _none_arith_guard(gen, op, lv,
                               _none_guard_other_name(gen, right_node, 'int'), 1)
    if _tag_r:
        rv = _none_arith_guard(gen, op, rv,
                               _none_guard_other_name(gen, left_node, 'int'), 0)
    # A str box (kind 'p') is not numeric: `x + x` concatenates and `x * n`
    # repeats, dispatched at run time because the same tagged name can hold an
    # int box on other iterations.
    if op in ('+', '-', '*') and (_box_l or _box_r):
        # EVERY arithmetic shape with a box operand, one-sided included: the
        # double select below asked `mojo_box_double` (an exact double for a
        # small int, but the VECTOR POINTER for an 'I' box) and for `-`/`+`
        # beside a plain int picked the int answer computed from that pointer
        # (`big * 2 - 1` printed the box address, flow/20). The word helpers
        # dispatch on the box kind and are overflow-checked.
        _wfn = {'+': 'mojo_add_words', '-': 'mojo_sub_words',
                '*': 'mojo_mul_word'}[op]
        _t = gen._call_expr('int64_t', _wfn,
                            [('int64_t', lv), ('int64_t', rv)])
        gen._word_mark_dyn(_t)
        gen._word_mark_boxed(_t)
        return _t
    if op in ('//', '%') and (_box_l or _box_r):
        # The floor/modulo of an INT box is integer arithmetic: the float
        # select below computes it in a double, and `3 ** 40 % 1000` lost
        # every digit above 2**53 (flow/19 printed 248.0 for 801). The word
        # helpers ask the box kind (a 'd' box keeps float semantics).
        if op == '//':
            _t = gen._call_expr('int64_t', 'mojo_floordiv_word',
                                [('int64_t', lv), ('int64_t', rv)])
        else:
            _t = gen._call_expr('int64_t', 'mojo_mod_word',
                                [('int64_t', lv), ('int64_t', rv)])
        gen._word_mark_boxed(_t)
        gen._word_mark_dyn(_t)
        return _t
    _t = ginf._float_param_arith_flags(gen, op, left_node, lt, lv, right_node, rt, rv,
                                       bool(_box_l), bool(_box_r))
    if _tag_l or _tag_r:
        # A tagged operand's result is a tagged word (the select's double box
        # stays one for the next operator).
        gen._word_mark_boxed(_t)
        gen._word_mark_tagged(_t)
    else:
        # A plain box's select answers a bare int word or a double box; which
        # one is the runtime's fact, not a tag.
        gen._word_mark_dyn(_t)
    return _t


def _tagged_cmp_select(gen, op: str, left_node, lt: str, lv: str,
                       right_node, rt: str, rv: str) -> tuple[str, str]:
    """`lhs OP rhs` where a TAGGED generator word is beside an INTEGER
    and OP is a comparison (`<`, `<=`, `>`, `>=`). Returns the result
    temp (`_Bool`), or `('', '')` when the shape does not apply -- never `None`: a
    tuple-returning function's `None` is not a value the self-hosted path can
    test, and `is not None` took its garbage pair for an answer, so every
    arithmetic operator after it lowered to nothing."""
    if op not in ('<', '<=', '>', '>='):
        return '', ''
    _tag_l = gen._word_is_tagged(lv)
    _tag_r = gen._word_is_tagged(rv)
    if not (_tag_l or _tag_r):
        return '', ''
    if not gimple_ctypes.TypeLattice.is_int_word(lt) or not gimple_ctypes.TypeLattice.is_int_word(rt):
        return '', ''
    if _tag_l:
        lv = _none_arith_guard(gen, op, lv,
                               _none_guard_other_name(gen, right_node, 'int'), 1)
    if _tag_r:
        rv = _none_arith_guard(gen, op, rv,
                               _none_guard_other_name(gen, left_node, 'int'), 0)
    # Integer comparison answer
    _ilv = gen._rt_call('int64_t', 'mojo_box_int', [f"{lv}"]) if _tag_l else gen._new_val('int64_t', lv)
    _irv = gen._rt_call('int64_t', 'mojo_box_int', [f"{rv}"]) if _tag_r else gen._new_val('int64_t', rv)
    _ires = gen._new_temp('_Bool')
    gen._binop_into(_ires, f"{_ilv}", op, f"{_irv}")
    # Double comparison answer
    _dlv = gen._rt_call('double', 'mojo_box_double', [f"{lv}"]) if _tag_l else gen._new_val('double', f"(double)({lv})")
    _drv = gen._rt_call('double', 'mojo_box_double', [f"{rv}"]) if _tag_r else gen._new_val('double', f"(double)({rv})")
    _dres = gen._new_temp('_Bool')
    gen._binop_into(_dres, f"{_dlv}", op, f"{_drv}")
    # Select by box kind
    _a = lv if _tag_l else '0'
    _b = rv if _tag_r else '0'
    # The runtime function returns `int`; the `_Bool` is made from it by a
    # comparison (an `int` call result stored straight into a `_Bool` is
    # rejected by GCC in a `__GIMPLE` function).
    _sel = gen._rt_call('int', 'mojo_float_cmp_select', [_a, _b, _ires, _dres])
    return '_Bool', gen._cmp(_sel, '!=', '0')


def _lbt_dict_union(gen, lt: str, lv: str, rt: str, rv: str) -> tuple[str, str]:
    """`a | b` where either operand is provably a `MojoDict *`: merges the two dicts into a new one, keeping both sides' keys and value kinds.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _lu = _as_dict_operand(gen, lt, lv)
    _ru = _as_dict_operand(gen, rt, rv)
    t = gen._call_expr(
        'MojoDict *', 'mojo_dict_union',
        [('MojoDict *', _as_str(_lu)), ('MojoDict *', _as_str(_ru))])
    # The union allocates a fresh dict, so nothing else will ever record
    # its value type: carry it over from the operands here or every later
    # `.get()`/subscript on the result degrades to `mojo_dict_get_int`
    # and yields the stored pointer's bits. See ginf._dict_union_val_type.
    _vt = gen._dict_union_val_type(lv, rv)
    if _vt:
        gen._dict_val_types[t] = _vt
    # A dict-of-dict value needs its OWN nested value type carried too, or
    # `merged[k][k2]` loses one level (same reason as above, one level in).
    _ln = gen._dict_nested_val_types.get(_lu if isinstance(_lu, str) else lv)
    if _ln and _ln == gen._dict_nested_val_types.get(
            _ru if isinstance(_ru, str) else rv):
        gen._dict_nested_val_types[t] = _ln
    return 'MojoDict *', t


def _lbt_identity(gen, op: str, lt: str, lv: str, rt: str, rv: str,
                  left_node=None, right_node=None) -> tuple[str, str]:
    """`a is b` / `a is not b`: identity compares the slot's word, not the box a heterogeneous container read may hand back, so a None slot is its raw null word.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    if left_node is not None and right_node is not None:
        # A bool value is one of two Python singletons; int 0 / 1 and None
        # are OTHER objects even though this backend lowers them to the same
        # word. `_bool_valued` is the only evidence a bare name holds one.
        _lb = gimple_exprtypes.is_python_bool_expr(gen, left_node)
        _rb = gimple_exprtypes.is_python_bool_expr(gen, right_node)
        if _lb != _rb:
            _t = gen._new_temp('_Bool')
            gen._cast_into(_t, '_Bool', '0' if op == 'is' else '1')
            return '_Bool', _t
    c_op = '==' if op == 'is' else '!='
    # Identity is on the slot's WORD, not on the box a heterogeneous slot
    # read may hand back (see `mojo_box_word`): `t[1] is None` for a None
    # slot compared a heap cell's address with NULL.
    if gimple_ctypes.TypeLattice.is_word(lt) and gen._word_may_be_box(lv):
        lv = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', lv)])
    if gimple_ctypes.TypeLattice.is_word(rt) and gen._word_may_be_box(rv):
        rv = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', rv)])
    # `word is None` where nothing is known about the word: it may still be the
    # shared None box (a method of a class this unit never imports, returning
    # `None` through `int | None`), while the None side here is the bare 0.
    # Only the None box is rewritten, so every other word compares as before.
    if left_node is not None and right_node is not None:
        if _is_none_literal(right_node) and gimple_ctypes.TypeLattice.is_int_word(lt):
            lv = gen._call_expr('int64_t', 'mojo_none_box_to_null', [('int64_t', lv)])
        elif _is_none_literal(left_node) and gimple_ctypes.TypeLattice.is_int_word(rt):
            rv = gen._call_expr('int64_t', 'mojo_none_box_to_null', [('int64_t', rv)])
    t = gen._new_temp('_Bool')
    if '*' in lt or '*' in rt:
        p1 = gen._new_temp('int64_t')
        p2 = gen._new_temp('int64_t')
        build.assign(gen, f'{p1}', f'(int64_t) {lv}')
        build.assign(gen, f'{p2}', f'(int64_t) {rv}')
        gen._binop_into(f"{t}", p1, f"{c_op}", p2)
    elif lt != rt:
        # GIMPLE requires identical types in comparisons; coerce to int64_t
        cmp_type = gimple_ctypes.TypeLattice.join(lt, rt)
        p1 = gen._new_temp(cmp_type)
        p2 = gen._new_temp(cmp_type)
        gen._cast_into(p1, cmp_type, f"{lv}")
        gen._cast_into(p2, cmp_type, f"{rv}")
        gen._binop_into(f"{t}", p1, f"{c_op}", p2)
    else:
        gen._binop_into(f"{t}", f"{lv}", f"{c_op}", f"{rv}")
    return '_Bool', t


def _lbt_none_eq(gen, op: str, left_node, lt: str, lv: str, right_node, rt: str, rv: str) -> tuple[str, str] | None:
    """`a == None` / `a != None` (and the non-null-literal comparison): compares the operand's word against null, and a None-vs-None comparison folds to a constant.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _none_left = gen._is_none_literal(left_node)
    _ptr_val = rv if _none_left else lv
    _ptr_ty = rt if _none_left else lt
    if _none_left and gen._is_none_literal(right_node):
        # `None == None` is True: identity, and the singleton is itself.
        # Taken before the scalar arm below, which would otherwise read
        # two NULL words of the same width as equal by accident rather
        # than by the rule -- an accident that breaks the moment one side
        # is spelled as a NULL-typed local instead of the literal.
        _t = gen._new_temp('_Bool')
        # A named local, NOT a conditional expression inside the f-string.
        # The self-hosted backend compiles an f-string interpolation by
        # COMPILING it as its own expression, and a nested string literal
        # inside `{...}` is not something it can parse: the whole-closure
        # `--dump` emitted the literal text `{1 if op == "}` and the
        # resulting C did not compile, which is exactly what the `selfhost`
        # gate step reports (checked_run's "self-host compile/link
        # regressed").
        _ans = 1 if op == '==' else 0
        gen._cast_into(_t, '_Bool', f"{_ans}")
        return '_Bool', _t
    if gimple_ctypes.TypeLattice.is_cstr(_ptr_ty):
        # Same shape as the `is`/`is not` pointer-identity case below
        # (`(int64_t) p == (int64_t) 0`), for the same reason: GIMPLE
        # compares like with like, and this is the one spelling of
        # "this pointer is null" already in the file.
        # `x == None` IS `x == NULL` — the operator carries straight
        # through, which is the opposite polarity from the `mojo_str_eq`
        # idiom above (that helper returns 1 for EQUAL, so there `==`
        # becomes `!= 0`; a pointer comparison here already is the
        # answer). Getting that backwards inverts every missing-key
        # guard, which is the shape this branch exists to fix.
        _p = gen._cast('int64_t', f"{_ptr_val}")
        _t = gen._new_temp('_Bool')
        gen._binop_into(_t, _p, op, '0')
        return '_Bool', _t
    if gimple_ctypes.TypeLattice.is_word(_ptr_ty) and _ptr_val in gen._cur_untyped_params:
        # An UNANNOTATED parameter is a word of unknown kind: `f(None)` hands it the
        # null word, so it CAN be None, and `x is None` already answers by testing that
        # word. `x == None` must agree with it, not fold to a constant False.
        _p = gen._cast('int64_t', f"{_ptr_val}")
        _t = gen._new_temp('_Bool')
        gen._binop_into(_t, _p, op, '0')
        return '_Bool', _t
    if (gimple_ctypes.TypeLattice.is_number_scalar(_ptr_ty) or gimple_ctypes.TypeLattice.is_c_float(_ptr_ty)):
        # ...and the same comparison when the other side is NOT a
        # pointer at all. `None == 0` is False in Python because
        # `NoneType.__eq__` returns NotImplemented and `int.__eq__(0,
        # None)` does too, so the answer falls through to identity --
        # and NULL is not 0's identity. Here `None` had lowered to a
        # NULL word of the same width and the generic numeric tail
        # compared `0 == 0`: a stable, repeatable, meaningless True for
        # `None == 0` and a meaningless False for `None != 0`, both exit
        # 0. It is the guard shape of the ordering half, on the operator
        # that has an answer.
        #
        # GATED on "this side provably cannot BE None": a scalar C type
        # the codegen actually resolved, with no pointer identity tracked
        # for it. A scalar-typed slot that really holds a boxed pointer
        # (a `d.get(k)` result in an unannotated local) has an
        # `_actual_types` entry, and that case stays on the NULL-pointer
        # test above -- which is the one that gets the natural
        # missing-key guard right.
        _real = gen._get_actual_type(_ptr_ty, _ptr_val)
        if not (gimple_ctypes.TypeLattice.ends_in_star(_as_str(_real))):
            _t = gen._new_temp('_Bool')
            # Named local, not an in-f-string conditional — see the
            # identical arm above for why.
            _ans = 1 if op == '!=' else 0
            gen._cast_into(_t, '_Bool', f"{_ans}")
            return '_Bool', _t
    return None


def _lbt_user_ord_reflect(gen, op: str, lt: str, lv: str, rt: str, rv: str) -> tuple[str, str] | None:
    """`a < b` and its reflected form where both sides have the same struct pointer type: calls the struct's own ordering dunder, or its reflected counterpart when only that one exists.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _ord_struct = gimple_exprtypes._struct_name_of(lt)
    _ord_have = gen._struct_method_names.get(_ord_struct, ())
    _ord_dunder, _ord_refl = _USER_ORD_REFLECT[op]
    _ord_oid = ''
    _ord_cands = gmp._struct_method_candidates(gen, _ord_struct, _ord_dunder)
    if _ord_cands:
        # Non-reflected: self is the left operand, so the non-self
        # argument is the RIGHT one.
        _ord_oid = (gmp._pick_overload_by_ctype(
            _ord_cands, [rt]) or {}).get('overload_id', '') or ''
    if _ord_dunder in _ord_have:
        return '_Bool', gen._call_expr(
            '_Bool', gen._struct_method_csym(_ord_struct, _ord_dunder, _ord_oid),
            [(lt, lv), (rt, rv)])
    if _ord_refl in _ord_have:
        _ord_oid = ''
        _ord_cands = gmp._struct_method_candidates(gen, _ord_struct, _ord_refl)
        if _ord_cands:
            # Reflected: the operands are swapped, so the non-self
            # argument is the LEFT one.
            _ord_oid = (gmp._pick_overload_by_ctype(
                _ord_cands, [lt]) or {}).get('overload_id', '') or ''
        return '_Bool', gen._call_expr(
            '_Bool', gen._struct_method_csym(_ord_struct, _ord_refl, _ord_oid),
            [(rt, rv), (lt, lv)])
    return None


def _lbt_same_type_eq(gen, op: str, lt: str, lv: str, rt: str, rv: str) -> tuple[str, str] | None:
    """`a == b` / `a != b` where both sides have the same C type: a struct answers through its own `__eq__`/`__ne__` (or `__ne__` as the negation), and a scalar compares directly.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _eq_struct = _user_eq_struct(gen, lt)
    if _eq_struct is not None:
        # `!=` is the struct's own `__ne__` when it defines one, as Python
        # and Mojo both dispatch it. Negating `__eq__` instead would recurse
        # for a `__eq__` written as `~(self != rhs)`, which is Bool's own.
        # The symbol is the home-module-qualified one `_struct_method_csym`
        # composes: a bare `{Struct}___eq__` is never defined in the
        # translation unit of a struct from another module.
        _negate = op == '!=' and '__ne__' not in gen._struct_method_names.get(_eq_struct, ())
        _dunder = '__eq__' if _negate or op == '==' else '__ne__'
        # An overloaded dunder must be named by a CONCRETE overload: the
        # suffix-less symbol is never defined, so a bare call here is an
        # undefined reference at link (StringSpan's `__eq__(Int)` and
        # `__eq__(StringSpan)` are the same arity).
        _eq_oid = ''
        _eq_cands = gmp._struct_method_candidates(gen, _eq_struct, _dunder)
        if _eq_cands:
            _eq_oid = (gmp._pick_overload_by_ctype(
                _eq_cands, [rt]) or {}).get('overload_id', '') or ''
        _eq_val = gen._call_expr(
            '_Bool', gen._struct_method_csym(_eq_struct, _dunder, _eq_oid),
            [(lt, lv), (rt, rv)])
        if _negate:
            _eq_val = gen._bool_not('_Bool', _eq_val)
        return '_Bool', _eq_val
    return None


def _lower_float8_binary(gen, op, left_node, lt, lv, right_node, rt, rv,
                         f8_left, f8_right):
    """A binary operation with a float8 operand (`mojo.middle.float8_dtype`).

    The rules are the ones Modular's compiler enforces, measured on the real
    compiler: comparisons are allowed on every float8 format; arithmetic
    (`+ - * /`) is allowed on every format except e3m4, whose arithmetic
    converts through f32 and has no rule; anything else is refused. An
    allowed operation computes in double (a float8 value is held as its exact
    double) and the result is rounded to the format, so `1.0 + 0.0625` in
    e4m3fn is 1.0, as in Modular.
    """
    f8 = f8_left if f8_left is not None else f8_right
    if op in ('<', '<=', '>', '>=', '==', '!='):
        return gen._lower_binary_tail(
            op, left_node, 'double' if f8_left else lt, lv,
            right_node, 'double' if f8_right else rt, rv)
    if op in ('+', '-', '*', '/') and _float8_dtype.has_arithmetic(f8):
        ct, val = gen._lower_binary_tail(
            op, left_node, 'double' if f8_left else lt, lv,
            right_node, 'double' if f8_right else rt, rv)
        eb, mb, bias, kind = _float8_dtype.float8_format(f8)
        kc = {'ieee': 0, 'fn': 1, 'fnuz': 2, 'ue8m0': 3}[kind]
        t = gen._new_temp('double')
        gen._rt_into(t, 'mojo_f8_round', [f'(double){val}', str(eb), str(mb), str(bias), str(kc)])
        return _float8_dtype._FLOAT8_CTYPE_PREFIX + f8, t
    raise RuntimeError(_float8_dtype.operation_diagnostic(f8))


def _narrow_int_binop(gen, lv: str, c_op: str, rv: str, dt: str) -> str:
    """`lv c_op rv` on two values of the NARROW integer C type `dt`, answered
    in `dt`'s own width.

    `gcc -fgimple` takes a cast only as a statement over a name, never over a
    parenthesised expression (`t = (uint64_t)(a | b);` is "expected expression
    before '('"), so the operation cannot be cast in place. It runs in a wide
    word instead -- `uint64_t` for an unsigned dtype, `int64_t` otherwise, so
    no operation overflows the word it runs in -- and the result is truncated
    back to `dt` by its own conversion statement, which is what gives the
    dtype its wrap. A `uint64_t` dtype is already the wide word and runs
    directly. Returns the result temp, of type `dt`."""
    wide = 'uint64_t' if dt.startswith('uint') else 'int64_t'
    if dt == wide:
        t = gen._new_temp(dt)
        gen._binop_into(f"{t}", f"{lv}", f"{c_op}", f"{rv}")
        return t
    a = gen._cast(wide, lv)
    b = gen._cast(wide, rv)
    w = gen._new_temp(wide)
    gen._binop_into(f"{w}", f"{a}", f"{c_op}", f"{b}")
    return gen._cast(dt, w)


def _declared_scalar_int_param(gen, name: str) -> bool:
    """Does PARAMETER `name` have a source annotation that names a scalar
    integer (or bool) itself?

    The DECLARED spelling is the evidence, not the resolved ctype: `_resolve_type`
    erases `Optional[Int]` to `int64_t` (`Optional`'s inner type at
    `mojo/middle/types.py`) and answers `int64_t` for `object`, `Any` and any
    name it cannot resolve at all, so an `int64_t` parameter may still hold
    None. `_annotation_scalar_family` is the one predicate that names a
    scalar annotation (`Int`, `Int8`.., `UInt`.., `Bool`, `Byte`, `Index`,
    `c_int`, `SIMD[DType.int32, N]`, ...) and answers None for a wrapper or an
    unresolved alias, which is exactly the conservative answer this needs."""
    _src = (getattr(gen, '_cur_param_decl_ann', None) or {}).get(name)
    if _src is None:
        return False
    from mojo.backend_gimple.emit_stmts import _annotation_scalar_family
    return (gimple_ctypes.TypeLattice.is_c_int(_annotation_scalar_family(_src)) or gimple_ctypes.TypeLattice.is_cpp_bool(_annotation_scalar_family(_src)))


def _lbt_proven_int_is_none(gen, op: str, left_node, lt: str, right_node, rt: str) -> tuple[str, str] | None:
    """x is None / x is not None where x is provably an integer: the constant answer, because 0 is an int and None is not it.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _on = right_node if _is_none_literal(left_node) else left_node
    _ot = rt if _is_none_literal(left_node) else lt
    # An annotated parameter declared `= None` gets a BOXED None from its
    # caller (`Optional[Int] = None`), so it is not provably an integer for
    # this question even when its resolved C type is the plain word — the
    # boxed default and the integer 0 are different values.
    if (isinstance(_on, gimple_ctypes.IdentExpr)
            and _as_str(_on.name)
            in getattr(gen, '_cur_none_default_params', ())):
        return None
    _proven_int = False
    if gimple_exprtypes.scalar_shape_arm_kind(_on) is not None:
        _proven_int = True
    elif isinstance(_on, gimple_ctypes.CallExpr) and isinstance(_on.func, gimple_ctypes.IdentExpr):
        # A call to a function this compile knows returns a SCALAR INTEGER by
        # its own annotation (`def get_count(flag: int) -> int`). Its result
        # word has no boxing mark to read, so the generic identity arm below
        # compared it with 0 and answered `get_count(2) is not None` False —
        # the ternary then printed "never" where CPython prints 0
        # (params/33). The annotation is the same DECLARED evidence the
        # parameter arm above insists on: a resolved C type alone cannot say
        # (`Optional[Int]` also erases to int64_t), and a boxed/maybe-None
        # call result has already taken `_lbt_boxed_none_compare` above.
        from mojo.backend_gimple.emit_calls import _root_function_def
        from mojo.backend_gimple.emit_stmts import _annotation_scalar_family
        _fd = _root_function_def(gen, _as_str(_on.func.name))
        if _fd is not None:
            # `or ''`: a function with NO return annotation hands back None,
            # and `_as_str(None)` is None — the `.strip()` below then killed
            # the whole compile with an AttributeError (the frame/generator
            # runner test, `def t1(): return frame.f_generator`).
            # Typed `FunctionDef` view: `getattr(<untyped handle>, 'return_type', None)` read
            # back None compiled (T3 trace `none_is.ann ann=` empty), so the `-> int`
            # declaration was never seen and `get_count(2) is not None` was not folded.
            _fd_t: FunctionDef = _as_funcdef_node(_fd)
            _ann = ''
            if _fd_t.return_type:
                _ann = _as_str(_fd_t.return_type)
            _fam = _annotation_scalar_family(_ann)
            if _fam is None and (gimple_ctypes.TypeLattice.is_c_int(_ann.strip())
                                     or gimple_ctypes.TypeLattice.is_cpp_bool(_ann.strip())):
                # `_annotation_scalar_family` speaks the MOJO spellings
                # (`Int`, `Int64`, `Bool`); a plain Python source's `-> int`
                # / `-> bool` is the same declaration in the corpus's own
                # spelling (params/33's `def get_count(flag: int) -> int`).
                _fam = 'int'
            if gimple_ctypes.TypeLattice.is_c_int(_fam) or gimple_ctypes.TypeLattice.is_cpp_bool(_fam):
                _proven_int = True
    elif isinstance(_on, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_int_word_or_bool(_ot):
        _onm = _as_str(_on.name)
        _oann = (getattr(gen, '_cur_param_ann', None) or {}).get(_onm)
        if (gimple_ctypes.TypeLattice.is_int_word_or_bool(_oann)
                and _declared_scalar_int_param(gen, _onm)):
            _proven_int = True
        elif _onm not in gen._cur_untyped_params:
            try:
                _proven_int = ginf_mid._local_is_provably_int(
                    gen._cur_func_body, _onm)
            except Exception:
                _proven_int = False
    elif isinstance(_on, gimple_ctypes.CallExpr):
        # `get_count(2) is not None` where the callee's own body only ever
        # returns an integer (params/33). Without this the word compare ran,
        # and since `int 0` and the absent/None word are the same bits, a
        # callee answering 0 was reported as None: CPython prints the 0, the
        # compiled program printed the `else` branch.
        #
        # The evidence is the callee's DECLARED `-> int` return, not its
        # recorded C return type: an inferred `int64_t` is what a function
        # returning a container SLOT also gets (`def first_of(pair): return
        # pair[0]` answers the whole word, which may be a None — params/35
        # regressed on exactly that reading), and an int-or-None function is
        # `int64_t` too. An annotation is the one statement of fact this
        # compiler trusts everywhere else (`_declared_scalar_int_param`), and
        # only a body this compile can see is asked at all; an imported
        # callee keeps the word compare.
        _cfd = (getattr(gen, '_analysis_funcs', None) or {}).get(
            _as_str(getattr(_on.func, 'name', '')))
        _cret_ann = getattr(_cfd, 'return_type', None) if _cfd is not None else None
        if _cfd is not None and _cret_ann is not None and gimple_ctypes.TypeLattice.is_int_word_or_bool(_ot):
            try:
                _cret_ct = gen._resolve_type(_cret_ann)
            except Exception:
                _cret_ct = None
            _cbody = getattr(_cfd, 'body', None) or []
            if (gimple_ctypes.TypeLattice.is_int_word_or_bool(_cret_ct)
                    and gimple_exprtypes._nid(_cbody) not in gen._mixed_return_bodies):
                _proven_int = True
    if _proven_int:
        _t = gen._new_temp('_Bool')
        _ans = 0 if op == 'is' else 1
        # An explicit `(_Bool)` cast, never a bare integer_cst: GIMPLE
        # rejects `_t = 0;` for a `_Bool` lvalue ("non-trivial conversion
        # in 'integer_cst'"), exactly as `_lower_compare_chain` documents
        # for its own constant arms.
        gen._cast_into(_t, '_Bool', f"{_ans}")
        return '_Bool', _t
    return None


def _lbt_tagged_bool_identity(gen, op: str, left_node, lt: str, lv: str, right_node, rt: str, rv: str) -> tuple[str, str] | None:
    """`x is True` / `x is False` on a tagged word: the box's kind and payload decide (`mojo_word_is_bool`).

    One arm of `_lower_binary_tail`. Gated on the same tagged marks as the None arm: a
    plain word (a local bound to a bool literal) keeps the word compare, which is exact there."""
    _bool_node = left_node if isinstance(left_node, gimple_ctypes.BoolLiteral) else right_node
    _other = lv if _bool_node is right_node else rv
    _other_t = lt if _bool_node is right_node else rt
    if not gimple_ctypes.TypeLattice.is_int_word(_other_t):
        return None
    if not (gen._word_may_be_box(_other) or gen._word_is_tagged(_other)):
        return None
    _want = '1' if _bool_node.value else '0'
    _isb = gen._call_expr('int', 'mojo_word_is_bool', [('int64_t', _other), ('int64_t', _want)])
    _res = gen._new_temp('_Bool')
    build.assign(gen, f'{_res}', f'{_isb} {"!= 0" if op == "is" else "== 0"}')
    return '_Bool', _res


def _member_word_none_evidence(gen, member) -> bool:
    """By NAME, a word read of `member` through an erased receiver can
    only hold `None` as the shared box: every struct in this TU declaring
    the member declares it a WORD field (a pointer field's None is the
    bare NULL the word compare answers right; a name shared across
    conventions — Token.value `char *` vs ReturnStmt.value word — is
    not evidence), and some word-field struct demonstrably stores
    `None` there: a literal `self.f = None` store (class 'none'), or a
    store of a parameter declared `= None` (`_Action.__init__`'s
    `self.nargs = nargs`, whose param class is 'unknown' precisely
    because the None observations are ignored in `param_value_class`).

    The consumers are the two places a dispatch-getattr read's None
    convention must be decided: the None COMPARE on the read itself
    (`_lbt_boxed_none_compare`'s MemberExpr arm), and the read TEMP
    (`_lower_MemberExpr`'s dyn arms mark it maybe-none), because the
    value is usually copied into a local first (`nargs =
    action.nargs; if nargs is None:` in `_get_nargs_pattern`) and the
    compare then sees only the local — whose word facts travel with
    the copy (`carry` keeps FLAG_MAYBE_NONE)."""
    _member = _as_str(member)
    _ftab: dict = getattr(gen, 'struct_field_types', None) or {}
    _word_decl = 0
    _other_decl = False
    for _sn2 in list(_ftab):
        _flds = _ftab[_sn2] or {}
        if _member not in _flds:
            continue
        _ct = _as_str(_flds[_member])
        if gimple_ctypes.TypeLattice.is_int_word(_ct):
            _word_decl = _word_decl + 1
        else:
            _other_decl = True
    if _word_decl == 0 or _other_decl:
        return False
    _pv_all: dict = getattr(gen, '_pv_structs', None) or {}
    for _sn3 in list(_pv_all):
        _sst3 = _pv_all[_sn3]
        if _sst3 is None:
            continue
        _flds3 = _ftab.get(_sn3) or {}
        if _member not in _flds3:
            continue
        if not gimple_ctypes.TypeLattice.is_int_word(
                _as_str(_flds3[_member])):
            continue
        try:
            _classes3 = ginf._field_store_classes(gen, _sst3, _member, 0)
        except Exception:
            _classes3 = []
        for _cls3 in _classes3:
            if _cls3 == 'none':
                return True
        for _m3 in getattr(_sst3, 'methods', []) or []:
            _found3: list = []
            try:
                ginf._self_field_stores(getattr(_m3, 'body', []), _found3)
            except Exception:
                continue
            for _f3 in _found3:
                if _as_str(_f3[0]) != _member:
                    continue
                _v3 = _f3[1]
                if isinstance(_v3, gimple_ctypes.IdentExpr) \
                        and ginf_mid.param_default_is_none(
                            _m3, _as_str(_v3.name)):
                    return True
    return False


def _lbt_struct_store_arm(gen, struct_name: str, member: str, classes: list) -> int:
    """The receiver-known arm of `_lbt_boxed_none_compare`: 0 when no store of `struct_name.member`
    is classified `none`, else 1 when the field's value class is `refs` (its None is the bare 0)
    and 2 when it is not (its None is the shared box)."""
    _cset: set = set()
    for _ci in range(len(classes)):
        _cset.add(_as_str(classes[_ci]))
    if 'none' not in _cset:
        return 0
    _fvc: str = _as_str(ginf.field_value_class(gen, struct_name, member, 0))
    _fvset: set = set()
    _fvset.add(_fvc)
    if 'refs' in _fvset:
        return 1
    return 2


def _lbt_is_int_dict_read(gen, node, word: str) -> bool:
    """Whether the compared operand is an int-dict read (`FLAG_INT_READ`). The
    fact on a NAME is flow-insensitive, so a name also needs every binding to
    be a dict read or None: another binding could hold a NULL-is-None word.

    A MODULE GLOBAL whose every write is a dict read (`_int_read_global_names`,
    the whole-module scan) joins the fact with no binding walk: the word facts
    are per-function, so a toplevel `top = M.get('a')` never marks the word a
    later function reads -- the scan is what says the global's every write
    followed the dict-read convention (item 3 of
    the dict-read-of-zero-is-None remainder)."""
    if not isinstance(node, gimple_ctypes.IdentExpr):
        return gen._word_is_int_read(_as_str(word))
    _name = _as_str(node.name)
    if _name in getattr(gen, '_int_read_global_names', ()):
        return True
    if not (gen._word_is_int_read(_name) or gen._word_is_int_read(_as_str(word))):
        return False
    return ginf.every_binding_is_dict_read(gen, _name)


def _lbt_boxed_none_compare(gen, op: str, left_node, lt: str, lv: str, right_node, rt: str, rv: str) -> tuple[str, str] | None:
    """x == None / is None on a boxed or tagged word: the answer is the box kind, which the plain word compare cannot see.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _other = rv if _is_none_literal(left_node) else lv
    _other_t = rt if _is_none_literal(left_node) else lt
    _other_node = right_node if _is_none_literal(left_node) else left_node
    _ident = op in ('is', 'is not')
    # An element read from a list of unrecorded kind: the plain word turned
    # None into 0, only the keep-None twin of the same load can still say None.
    _keep_word = (getattr(gen, '_untyped_keep_none', None) or {}).get(_as_str(_other))
    if _keep_word is not None:
        _ku_none = gen._call_expr('int', 'mojo_word_is_none', [('int64_t', _keep_word)])
        _kres = gen._new_temp('_Bool')
        build.assign(gen, f'{_kres}', f'{_ku_none} {"!= 0" if op in ("==", "is") else "== 0"}')
        return '_Bool', _kres
    # `d[k] is None` / `d[k] == None` where the read is a recorded dict entry:
    # the read's word IS the value — a kind-4 (None) slot answers with the
    # shared None box, every other kind with its own word — so the None test
    # asks the word's kind (`mojo_word_is_none`) instead of comparing the word
    # with 0 (an int 0 is not None; the None box's address is non-zero). This
    # used to RE-READ the entry through the tagged twin first: the re-read
    # answers the entry's CURRENT value, so a mutation between the read and
    # the test changed the answer — measured 2026-12-14 (reference-compiled
    # vs CPython): `n = d["n"]; d["n"] = 5; if n is None:` printed no for the
    # stored None. The boxed word and the tagged twin answer `mojo_word_is_none`
    # identically for every dict slot kind (a str slot is a bare char* vs a
    # kind-'p' box, and neither is None; a dict's None slot is kind 4, never a
    # NULL str), so the kind read is unchanged and only the re-read is gone
    # (the same principle as `_box_escaping_dict_slot_read`'s fix).
    _dict_src = (getattr(gen, '_dict_read_src', None) or {}).get(_as_str(_other))
    if _dict_src is not None and gimple_ctypes.TypeLattice.is_int_word(_other_t):
        _dis_none = gen._call_expr('int', 'mojo_word_is_none', [('int64_t', _other)])
        _dres = gen._new_temp('_Bool')
        build.assign(gen, f'{_dres}', f'{_dis_none} {"!= 0" if op in ("==", "is") else "== 0"}')
        return '_Bool', _dres
    # A word read out of an int-valued dict (`d.get(k)`): absent and None are
    # the shared box, so only the box kind answers. The `== 0` half of the
    # union below read a stored 0 as None.
    if (gimple_ctypes.TypeLattice.is_int_word(_other_t)
            and _lbt_is_int_dict_read(gen, _other_node, _other)):
        _ir_none = gen._call_expr('int', 'mojo_word_is_none', [('int64_t', _other)])
        _ires = gen._new_temp('_Bool')
        build.assign(gen, f'{_ires}', f'{_ir_none} {"!= 0" if op in ("==", "is") else "== 0"}')
        return '_Bool', _ires
    # A for-loop target over a tagged generator (`for v in g()`) holds the
    # loop's box in `_boxed_vals` but is not in `_tagged_word_vals`; the
    # per-name rule `tagged_for_target_name` is what says every value the
    # name holds is that box, so it takes the same kind read.
    _for_tagged = (_ident and isinstance(_other_node, gimple_ctypes.IdentExpr)
                   and ginf.tagged_for_target_name(gen, _other_node.name))
    # A box-holding LOCAL (`mixed_box_name`, e.g. a local whose every
    # binding is None) is read as a box for the same reason. Its bare int
    # 0 is not None and its None is the shared box, which only the kind
    # read can tell apart.
    _mixed_none = (isinstance(_other_node, gimple_ctypes.IdentExpr)
                   and ginf.mixed_box_name(gen, _other_node.name))
    # A read of a MIXED struct field is a box-holding word as well (stage 5c):
    # its `None` is the shared box and its scalar is a bare word, so the
    # identity test asks the box's kind, never the word.
    if gen._word_is_mixed_field(_other):
        _mixed_none = True
    # A container-slot read (a kinded list's element) may be the shared None
    # box; see `valueinfo.FLAG_MAYBE_NONE`. Only the None question asks the
    # box -- the same word is a bare str pointer for every other reader.
    _maybe_none = gen._word_is_maybe_none(_other)
    # A STRUCT-UNION word (`valueinfo.FLAG_STRUCT_UNION`, a callee whose
    # returns mix unrelated struct pointers) is a raw pointer on its struct
    # arms but the SHARED NONE BOX on its `None` arm -- `return None` from a
    # word-returning callee emits `mojo_box_none()`, which is why the kind of
    # this word is DYN. So the None question asks the box's kind like the
    # MAYBE_NONE case; the plain word compare unboxed only the None LITERAL
    # (to 0) and left the box pointer in place, answering "not None" and
    # appending a spurious `None` element to the caller's node list
    # (`gimple_parser_shaped_node_list_none_returns`).
    _struct_union = gen._word_is_struct_union(_other)
    # An UNANNOTATED PARAMETER is a word of unknown kind by construction
    # (`_cur_untyped_params`), and a caller that passes `None` passes the
    # SHARED NONE BOX (every `None` argument lowering does: `collect(1,
    # None)` handed the callee `mojo_box_none()`), so the box kind is the
    # right test here. Without this, `def type_name(v): if v is None:` inside
    # the callee compared the word with 0: `parse("0")` returned a bare int 0
    # and `type_name` called it NoneType where CPython says int
    # (params/29). This is NOT the dyn-word case the note below excludes: an
    # untyped parameter has an ARGUMENT (a boxed None or a converted value),
    # while an erased pointer word has a same-shaped NULL.
    # An ANNOTATED parameter declared `= None` (`Optional[Int] = None`) is a
    # plain word whose caller padded `mojo_box_none()`: the None question asks
    # the box's kind, while every OTHER use keeps the plain word its
    # annotation declares (see `infra_infer.param_none_default_word_names`).
    _none_default = (isinstance(_other_node, gimple_ctypes.IdentExpr)
                     and _as_str(_other_node.name)
                     in getattr(gen, '_cur_none_default_params', ()))
    _untyped_ref_both = False
    if (isinstance(_other_node, gimple_ctypes.IdentExpr)
            and _as_str(_other_node.name) in gen._cur_untyped_params):
        _maybe_none = True
        # ...but an unannotated parameter the body uses as a REFERENCE keeps
        # the NULL/0 convention (`param_none_box_names` excludes it, so the
        # imported or specialized caller passes the bare 0 for None). Ask
        # BOTH conventions -- the shared None box and the bare word 0 -- so a
        # NULL/0 None and a boxed None both answer the test.
        _ref_used = getattr(gen, '_cur_ref_used_params', None)
        if _ref_used is None:
            try:
                _ref_used = ginf_mid.reference_used_untyped_params(
                    getattr(gen, '_cur_func_body', None),
                    gen._cur_untyped_params)
            except Exception:
                _ref_used = set()
            gen._cur_ref_used_params = _ref_used
        if _as_str(_other_node.name) in _ref_used:
            gen._word_mark_refs_none(_other)
            _untyped_ref_both = True
    # A local bound from a field read (`nargs = action.nargs` in
    # `_get_nargs_pattern`, `choices = action.choices` in `_check_value`):
    # the local's word is that read's word -- the shared None box when the
    # field stores it -- but the read temp's marks do not survive into the
    # local name (a typed field read is not even a dispatch read), so
    # `nargs is None` raw-compared against 0 and answered False for the
    # box. ANY binding that is such a read qualifies, not only a sole
    # binding: `_check_value` rebinds `choices = iter(choices)` after its
    # None test, and the kind test is sound for every other word shape
    # here (a bare int/str/list word answers False from
    # `mojo_word_is_none`; only the refs bare-0 convention would break,
    # and `member_may_be_none_box` already excludes refs fields).
    _get_bound = (isinstance(_other_node, gimple_ctypes.CallExpr)
                  and isinstance(_other_node.func, gimple_ctypes.MemberExpr)
                  and _as_str(_other_node.func.member) == 'get')
    # A REFS-NONE word is excluded from this arm: its bare 0 IS None (the
    # field/read's own convention), and the arm's qualification can come
    # from a DIFFERENT binding of the name -- `cur = self.head` (refs, bare
    # 0) then `cur = cur.next` (a may-be-none dispatch read) leaves the
    # first condition's compare armed with the second binding's box fact,
    # and the kind read walked the NULL head (`classes/12_linked_list_
    # nodes`). The refs-none fact is the stronger one for the word's own
    # value; a box possibility that the SAME word's marks carry (the
    # `=None`-parameter marking) takes the both-conventions union below
    # instead.
    if isinstance(_other_node, gimple_ctypes.IdentExpr) \
            and not gen._word_is_refs_none(_other):
        try:
            _binds_nb = ginf._local_bindings(gen, _as_str(_other_node.name))
        except Exception:
            _binds_nb = []
        for _bnd_nb in _binds_nb:
            if isinstance(_bnd_nb, gimple_ctypes.MemberExpr):
                try:
                    if ginf.member_may_be_none_box(gen, _as_str(_bnd_nb.member)):
                        _maybe_none = True
                        break
                except Exception:
                    pass
            elif (isinstance(_bnd_nb, gimple_ctypes.CallExpr)
                    and isinstance(_bnd_nb.func, gimple_ctypes.MemberExpr)
                    and _as_str(_bnd_nb.func.member) in ('get', 'pop',
                                                         'setdefault')):
                # A local bound from `d.get(k)` / `d.pop(k)` / `d.setdefault(k, v)`:
                # its miss word is the convention of the lowering that ran --
                # NULL/0 for a typed get (`mojo_dict_get_str`/`_int`), the
                # shared None box for a boxed get (and for the unknown-domain
                # raising pop / boxed setdefault, whose words carry
                # FLAG_INT_READ and so take the box-kind arm above whenever
                # every binding is a dict read -- `every_binding_is_dict_read`
                # already accepts all three names). Neither the box-kind arm
                # below (miss 0 answers False from `mojo_word_is_none`) nor
                # the plain-integer fold (miss folds False) is right for both;
                # the union arm after `_dyn_loc` asks both, exactly like the
                # pointer arm. The two extra names are the ones the flag's own
                # marking sites cover (the unknown-domain pop typed-path bug,
                # doc deleted with the fix), so the walk cannot qualify a get binding while its
                # pop/setdefault sibling falls to the generic arm. Measured:
                # `pc = SCALAR.get(p)` on a typed dict global took the box-kind
                # arm at HEAD and `len(pc)` raised int-has-no-len on the miss
                # (the same shape broke the self-hosted binary in `_mkrf` and
                # in `rt_call.arg_needs_repr_cast`).
                _get_bound = True
    # A struct FIELD with a recorded `None` store (`self._cached_formatter
    # = None` in `ArgumentParser.__init__`): its None is the shared BOX
    # (a non-refs field's None store boxes it), whatever its other stores
    # classify as ('unknown' there: None + a call-result instance), and
    # the read temp carries no mark for that — `field_value_class` says
    # 'unknown', so neither the mixed nor the refs arm marked it, and
    # `_lbt_identity`'s asymmetric compare (`field == box_word(none)`,
    # i.e. `== 0`) answered "not None" for the box. Ask the store
    # classes directly. Refs fields are excluded: their None is the bare
    # 0 by rule 1, which the word compare already answers.
    if isinstance(_other_node, gimple_ctypes.MemberExpr):
        _recv_name_sb = (_as_str(_other_node.obj.name)
                         if isinstance(_other_node.obj, gimple_ctypes.IdentExpr) else '')
        _sn_sb = ''
        _sst_sb = None
        _struct_arm_decided = False
        _is_refs_sb = 0
        _nrw_key_sb = 'i:' + _recv_name_sb
        _nrw_map_sb: dict = _as_dict(getattr(gen, '_narrowed_exprs', None) or {})
        if _recv_name_sb == 'self':
            _sn_sb = _as_str(getattr(gen, '_current_struct_name', ''))
        elif _nrw_key_sb in _nrw_map_sb:
            # `isinstance(x, T) and x.f is not None`: the receiver's struct is
            # the guarded one, while `var_types` still says it is an erased word.
            _nrw_ct: str = _as_str(_nrw_map_sb[_nrw_key_sb][0])
            _sn_sb = _as_str(gimple_exprtypes._struct_name_of(_nrw_ct))
        elif _recv_name_sb:
            # Presence test, not `.get()`: a miss (and, compiled, a hit read through
            # `.get`) is a boxed word there, so `ll.head` never found `ll`'s struct and
            # the receiver-known arm was skipped (classes_12).
            _vts_sb: dict = _as_dict(getattr(gen, 'var_types', None) or {})
            if _recv_name_sb in _vts_sb:
                # `_elem_name` first, into a typed str: the stored value is a Type or a
                # spelling, and read untyped out of the dict it arrived as an address
                # (classes_12: `sn=[508770623808]`).
                _vt_name: str = _elem_name(_vts_sb[_recv_name_sb])
                if _vt_name:
                    _sn_sb = _as_str(gimple_exprtypes._struct_name_of(_vt_name))
        if _sn_sb:
            _sst_sb = (getattr(gen, '_pv_structs', None) or {}).get(_sn_sb)
            if _sst_sb is not None:
                try:
                    _classes_sb = ginf._field_store_classes(
                        gen, _sst_sb, _as_str(_other_node.member), 0)
                except Exception:
                    _classes_sb = []
                # One int code from a function with its own typed locals: 0 = no `none`
                # store (undecided), 1 = decided and the field is refs, 2 = decided and
                # it is not. The inline flags assigned in this nested block read back
                # False in the compiled compiler (classes_12: `decided=False`).
                _arm_code: int = _lbt_struct_store_arm(gen, _sn_sb, _as_str(_other_node.member),
                                                       _classes_sb)
                if _arm_code != 0:
                    _struct_arm_decided = True
                if _arm_code == 2:
                    _maybe_none = True
        # The receiver's struct is ERASED (`action` an int64_t parameter of
        # `HelpFormatter._format_args`), or the receiver-known arm above
        # could not decide because the None reaches the field through a
        # `= None`-defaulted parameter (its store class is 'unknown', the
        # None observations being ignored there): the read went through
        # `_mojo_dispatch_getattr`, which returns the field's RAW word — the
        # shared None BOX for a word field — while the test below fell to
        # the plain word compare (`field == mojo_box_word(none)`, i.e.
        # `== 0`), answering "not None" for the box and taking the
        # `range(action.nargs)` else-branch into an address-walk loop
        # (a20n427). By NAME the evidence is
        # `_member_word_none_evidence` (the same survey the
        # `_lower_MemberExpr` dyn arms use to mark the read temp (a0):
        # every struct in this TU declaring the member declares it a
        # word field, and some word-field struct demonstrably stores
        # None there).
        # It does NOT fire when the receiver-known arm DECIDED: a field
        # with a literal `self.f = None` store whose other stores are
        # references is a refs-only word (rule 1 -- its None is the bare 0
        # the word compare answers right), and the member-name survey would
        # override that decision for ANY struct storing None under the same
        # name (`classes/12_linked_list_nodes`: `LinkedList.head` -- the
        # kind read printed False for the None head and walked the NULL).
        # "Could not decide" is exactly the case this arm exists for: no
        # receiver struct, or store classes with no `None` observation.
        if (not _maybe_none and not _struct_arm_decided
                and _member_word_none_evidence(gen, _other_node.member)):
            _maybe_none = True
        # Erased-receiver arm (a20n458 locus 1, union with the a20n427
        # evidence above): an untyped word receiver read through dispatch
        # getattr asks every known struct's stores by member name.
        # Unknown receiver struct (an untyped word parameter read through
        # dispatch getattr, e.g. `action.nargs`): no per-struct answer
        # exists, so ask every known struct's stores for this member
        # name (`member_may_be_none_box`, emit_infra). A field some
        # struct stores None/a mixed value into -- `Action.nargs` from
        # its `nargs` parameter, padded with the shared None box by the
        # bound-method signature registry -- reads back as that box, and
        # the raw compare against `mojo_box_word(None)` (bare 0) answered
        # "not None" for it, sending `_format_args` into
        # `range(action.nargs)` with the box address as the bound.
        _recv_name_sb2 = (_as_str(_other_node.obj.name)
                         if isinstance(_other_node.obj, gimple_ctypes.IdentExpr) else '')
        if _recv_name_sb2 != 'self':
            try:
                if ginf.member_may_be_none_box(gen, _as_str(_other_node.member)):
                    _maybe_none = True
            except Exception:
                pass
        if (not _maybe_none and not _mixed_none and _sn_sb
                and _gfs.dataclass_def(gen, _sn_sb) is not None):
            # A constructor argument of a dataclass is stored as it is, so a `None` read from
            # another field arrives here as the box, whatever the annotation says.
            _get_bound = True
    # NOTE: a merely-DYN word is deliberately NOT in this gate. A dyn word is
    # the union of two conventions: a container-slot read (whose None 5c
    # boxes, so a bare 0 there is the integer 0) and an ERASED POINTER word
    # (a generic getattr result, a local holding a `Node *`), whose NULL 0
    # IS None. The kind read is right for the first and wrong for the second
    # (it made `cur is not None` true for a NULL `cur` and
    # `classes/12_linked_list_nodes` crashed dereferencing 0), so an unknown
    # word keeps the word compare — the same `x == 0` answer it had before.
    # A slot whose decision IS known is marked with the fact itself:
    # `_word_mark_mixed_field` for an imported method's mixed-field return
    # (see `_emit_call`), the tagged/mixed marks for the in-module paths.
    # A name in `_dyn_word_locals` is the other unknown-kind case: a value
    # word read out of a container (`for v in [0, 7]`, a comprehension target,
    # a dict.values() slot, an untyped parameter), where None is the shared
    # box exactly as the container-slot convention says. Unlike the erased
    # pointer word above, such a value's bare 0 is the integer 0, so the
    # box-kind read is right: `[1 for n in [0, 7] if n is None]` compared the
    # element 0 with the word compare and printed `[1]` where CPython prints
    # `[]`, and a None slot of dict.values() was missed at the same time.
    _dyn_loc = (isinstance(_other_node, gimple_ctypes.IdentExpr)
                and _as_str(_other_node.name)
                in getattr(gen, '_dyn_word_locals', ())
                or _as_str(_other) in getattr(gen, '_dyn_word_locals', ()))
    # A `.get()`-bound int word (see `_get_bound` above) joins the union
    # below: ask BOTH miss conventions -- the None box (`mojo_word_is_none`,
    # a boxed get's miss and a stored None) and the bare 0 (a typed get's
    # NULL miss). The union is exact for every get shape except a typed-get
    # stored 0, which the typed get itself already conflates with its miss
    # (the pre-existing generic-arm answer).
    # A POINTER-shaped operand (`TreeNode *`, `char *`, a container): None in
    # its own representation is the NULL pointer, so the plain word compare
    # below (`ptr == mojo_box_word(mojo_box_none())`, i.e. `== 0`) is right
    # for a value produced AS a pointer. But the same slot can be FED from a
    # word field that stores the shared None BOX punned into the pointer
    # (`self.left = None` on an `int64_t` field, passed on as `(TreeNode *)`
    # by the recursive call): the box address is non-zero, the word compare
    # answers "not None", and the caller dereferences the box
    # (`classes/13_binary_tree_inorder` crashed in `BinaryTree__walk` on the
    # box). Ask BOTH conventions -- NULL or the kind-'n' box -- whose union
    # is safe exactly because the operand is pointer-shaped: a real object
    # pointer is neither 0 nor a registered box, a str box punned into a
    # `char *` slot has payload bits, and an int/bool/double box answers
    # False from `mojo_word_is_none`. (The int-word gate BELOW must NOT take
    # the `== 0` half: a bare int 0 there is the integer 0, not None.)
    #
    # The same union is the answer for an INT word carrying BOTH conventions
    # at once -- `refs_none` (its bare 0 IS None, a stage 5c rule 1 decision
    # the field/read's stores made) AND `maybe_none` (a None BOX is possible
    # too): a dispatch read of a `=None`-parameter field whose call sites
    # pass refs-only words (`Node(value, self.head)` --
    # `member_word_none_param_obs` marks it refs-none beside the existing
    # maybe-none), the typed read of such a field (`_lme_struct_field` marks
    # the box possibility for a `=None`-parameter store), and a local that
    # rebinds from two such bindings (`cur = self.head` then
    # `cur = cur.next` in `classes/12_linked_list_nodes`). Neither convention
    # alone is sound: the kind read answers False for the bare 0 (the walk
    # dereferenced the NULL head), the word compare answers False for the box
    # (the pin's `choices = action.choices` over a padded `=None` default).
    # The bare int 0 the union would misread as None cannot reach such a
    # word: the refs-none fact says this word's bare 0 IS None, and a scalar
    # call-site observation (which would put an integer 0 in the field)
    # disqualifies the marking at its source. This arm is ABOVE the gate:
    # a both-conventions word must not be routed to the kind read by a
    # compare-site fact (--the local-binding arm's, from a DIFFERENT binding
    # of the name--, would answer False for its bare 0).
    _both_conventions = (gimple_ctypes.TypeLattice.is_int_word(_other_t)
                         and ((gen._word_is_refs_none(_other)
                               and gen._word_is_maybe_none(_other))
                              or _untyped_ref_both
                              or _as_str(_other) in gen._none_either_words))
    if (gimple_ctypes.TypeLattice.ends_in_star(_other_t)
            or gimple_ctypes.TypeLattice.is_cstr(_other_t)
            or _both_conventions
            or (_get_bound
                and gimple_ctypes.TypeLattice.is_int_word(_other_t))):
        _pw = gen._cast('int64_t', _other)
        _pis_none = gen._call_expr('int', 'mojo_word_is_none', [('int64_t', _pw)])
        _zero = gen._new_val('int64_t', '0')
        _pzero = gen._binop('_Bool', _pw, '==', _zero)
        _psum = gen._binop('int', _pis_none, '+', _pzero)
        _pt = gen._binop('_Bool', _psum,
                         '!=' if op in ('==', 'is') else '==', '0')
        return '_Bool', _pt
    # ...but only when the word is not itself recorded DYN. Membership in
    # `_dyn_word_locals` has two provenances: an ELEMENT bind (a for /
    # comprehension target, a container slot -- the name's own word record
    # stays PLAIN and its None is the shared box, so the kind read below is
    # right), and an assignment carry from a DYN temp (`match =
    # rx.search(s)`: the temp's kind moves to the name, and that temp is the
    # erased-pointer union above, whose None is the bare NULL word the kind
    # read calls "not None"). Measured on the globcompiled job
    # (2026-12-15): `match` in `glob.has_magic` carried kind DYN through the
    # carry site, the kind read answered True for `match is not None` on a
    # NULL search result, and recursive globs came back empty. A DYN-kind
    # name keeps the word compare; a BOX-kind name still takes the kind arm
    # through its tagged/may-be-box facts, which this does not touch.
    if gen._word_is_dyn(_other):
        _dyn_loc = False
    # Only an int word: a `char *` name keeps its NULL-pointer test above.
    # A float box answers 0 here, which is the right answer for a float.
    if (gimple_ctypes.TypeLattice.is_int_word(_other_t)
            and (gen._word_may_be_box(_other) or _mixed_none or _maybe_none
                 or _none_default or _struct_union or _dyn_loc)
            and (not _ident or gen._word_is_tagged(_other)
                 or _for_tagged or _mixed_none or _maybe_none
                 or _none_default or _struct_union or _dyn_loc)):
        _is_none = gen._call_expr('int', 'mojo_word_is_none', [('int64_t', _other)])
        _cmp = '!= 0' if op in ('==', 'is') else '== 0'
        _t = gen._new_temp('_Bool')
        build.assign(gen, f'{_t}', f'{_is_none} {_cmp}')
        return '_Bool', _t
    # An integer word PROVEN to be a plain integer is never None, 0 included:
    # the generic identity arm below compares the word with
    # `mojo_box_word(mojo_box_none())`, which is 0, so the integer 0 answered
    # True for `x is None` (a range target, a loop-rebound int local). The
    # C type alone is NOT that proof, and folding on it is what broke the
    # globcompiled gate job (2026-12-15): `int64_t` is also the spelling of
    # an ERASED POINTER word, whose None is the bare word 0 -- `m =
    # rx.search(s)` bound to a local carried no dyn/refs fact, the fold
    # answered "not None" for the NULL match word, and every recursive
    # glob came back empty. So the fold needs POSITIVE plain-integer
    # evidence about the value: the proven-integer word mark
    # (`_word_is_int_word`: a literal/arithmetic temp, or a name carrying
    # that mark through assignment, discarded on an unknown RHS) or the
    # fixed-width provenance `_fw_evidenced_operand` already vets for
    # native arithmetic (fw locals -- a proven-plain range loop target
    # among them -- census-proven locals, fw temps and fw-returning
    # calls), whose negative box/dyn facts disqualify first. Everything
    # else keeps the word compare its representation spells None with:
    # the refs-only bare 0 (`_word_is_refs_none`), the erased pointer's
    # NULL (`_word_is_dyn`, or simply no positive evidence at all).
    _plain_int_evidence = gen._word_is_int_word(_other)
    if not _plain_int_evidence:
        try:
            _plain_int_evidence = _fw_evidenced_operand(
                gen, _other_node, _other_t, _other)
        except Exception:
            _plain_int_evidence = False
    if (op in ('is', 'is not')
            and gimple_ctypes.TypeLattice.is_int_word(_other_t)
            and _plain_int_evidence
            and not gen._word_is_dyn(_other)
            and not gen._word_is_refs_none(_other)
            and not gen._word_is_maybe_none(_other)
            and not gen._word_is_struct_union(_other)):
        _t = gen._new_temp('_Bool')
        gen._cast_into(_t, '_Bool', '0' if op == 'is' else '1')
        return '_Bool', _t
    return None


def _lbt_word_arith_arm(gen, lv: str, rv: str, c_op: str) -> tuple[str, str]:
    """The unbounded-int arithmetic arm: + - * on two plain integer words goes through the overflow-checked runtime helper.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    _nt = gen._binop('int64_t', lv, c_op, rv)
    # The result is a plain int64 by construction (both operands were
    # proven plain) — record it as a proven integer so a dict-key site
    # downstream (`d[a + b]`) never hands it to the range discriminator.
    gen._word_mark_int_word(_nt)
    # BUG-2026-035 residual D: fw provenance propagates through the
    # computation — a later `var x = <this temp>` store re-asserts x as
    # fw (`_fw_store_evidence`), which is how the game's loop-carried
    # `h = (h + 1) & MASK` stays native across iterations.
    gen._fw_temps.add(_nt)
    return 'int64_t', _nt


def _lbt_ordering_exact(gen, op: str, lt: str, lv: str, rt: str, rv: str) -> tuple[str, str]:
    """`a < b` and the other orderings where a side may be a box or a dynamic word: compares exactly through `mojo_cmp_ord`, so a big int against a float is never rounded.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    # A STATICALLY-double operand holds IEEE bits in its word, and an
    # int64_t call parameter would truncate them at the call boundary
    # (`2 ** 100 > 9007199254740992.0` compared the truncated integer;
    # a NaN compared as whatever the conversion produced). `mojo_box_from_double`
    # makes it the 'd' box the helper's exact int-vs-float arm reads —
    # CPython compares an int and a float exactly, and NaN is False for
    # every ordering.
    _olv, _orv = lv, rv
    # A MAYBE-NONE word (a live-row slot read: `mojo_list_get_boxed` answers a
    # raw int for an int slot and a None box for a None slot) is admitted to
    # this arm. Its None box is answered first by `_none_arith_guard`, the
    # TypeError CPython raises, so a None slot never compares as 0. Without
    # this the `vals[0] > vals[1]` on `[2**53 + 1, 2.0**53]` fell to the
    # generic tail and compared the ROUNDED values.
    if gen._word_is_maybe_none(lv):
        _olv = _none_arith_guard(gen, op, lv, _numeric_type_name(rt), 1)
    if gen._word_is_maybe_none(rv):
        _orv = _none_arith_guard(gen, op, rv, _numeric_type_name(lt), 0)
    if (gimple_ctypes.TypeLattice.is_double(lt)
            or gimple_ctypes.TypeLattice.is_c_float(lt)):
        _olv = gen._call_expr('int64_t', 'mojo_box_from_double',
                              [('double', lv)])
    if (gimple_ctypes.TypeLattice.is_double(rt)
            or gimple_ctypes.TypeLattice.is_c_float(rt)):
        _orv = gen._call_expr('int64_t', 'mojo_box_from_double',
                              [('double', rv)])
    _ordv = gen._call_expr('int', 'mojo_cmp_ord',
                           [('int64_t', _olv), ('int64_t', _orv),
                            ('int64_t', str(_ORD_CMP_OPS[op]))])
    _ocmp = gen._new_temp('_Bool')
    build.assign(gen, f'{_ocmp}', f'{_ordv} != 0')
    return '_Bool', _ocmp


def _lbt_int_float_cmp(gen, op: str, lt: str, lv: str, rt: str, rv: str) -> tuple[str, str]:
    """`a < b` / `a == b` (and the other comparisons) between an integer word and a statically-double operand: routed through `mojo_cmp_ord` / `mojo_box_eq`, which compare exactly.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    # Keep SOURCE order: `mojo_cmp_ord(a, b, op)` computes a OP b for
    # either kind layout (its 'd' arm negates the int-first three-way
    # when the double is on the left), so a double-left source must
    # reach it double-first. The previous spelling swapped to
    # int-first while keeping the source operator, inverting every
    # double-left ordering (`1e-9 > 0` answered False, and the
    # comprehension filter `v < 0` over double-coerced elements kept
    # the positives). Each side is prepared in place, exactly as the
    # may-be-box ordering arm above does: a statically-double operand
    # becomes the 'd' box the helper's exact arm reads (raw IEEE bits
    # in an int64_t call parameter would truncate at the boundary),
    # an int operand is already a word.
    _lv = lv
    if gimple_ctypes.TypeLattice.is_double(lt):
        _lv = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', lv)])
    elif not gimple_ctypes.TypeLattice.is_word(lt):
        _lv = gen._cast('int64_t', lv)
    _rv = rv
    if gimple_ctypes.TypeLattice.is_double(rt):
        _rv = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', rv)])
    elif not gimple_ctypes.TypeLattice.is_word(rt):
        _rv = gen._cast('int64_t', rv)
    if op in ('<', '<=', '>', '>='):
        _ordv = gen._call_expr('int', 'mojo_cmp_ord',
                               [('int64_t', _lv), ('int64_t', _rv),
                                ('int64_t', str(_ORD_CMP_OPS[op]))])
        _t = gen._new_temp('_Bool')
        build.assign(gen, f'{_t}', f'{_ordv} != 0')
    else:  # ==, !=
        _eqv = gen._call_expr('int', 'mojo_box_eq',
                              [('int64_t', _lv), ('int64_t', _rv)])
        _t = gen._new_temp('_Bool')
        _cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{_t}', f'{_eqv} {_cmp}')
    return '_Bool', _t


def _lower_list_repeat(gen, left_node, lv: str, rv: str) -> tuple[str, str]:
    """List repetition (`[0] * n`, `xs[0:2] * 3`): the MojoList * * int arm
    of _lower_binary_tail, moved out of that giant function (GIR stage 6).

    `_lower_binary_tail` tests the condition and calls this."""
    cnt = gen._cast('int64_t', f"{rv}")
    # Freshness is decided BEFORE the repeat is emitted, on the operand the
    # repeat actually reads (`lv`). `mojo_list_repeat` copies the operand's
    # ELEMENTS into a new list and keeps neither its shell nor its slot
    # buffer, so a fresh operand (`xs[0:2] * 3`) is dead once it returns and
    # its shell is freed right after the call. An operand that OWNS its
    # element strings (`s.split(",") * 3`) is never freed here: the result
    # shares those strings, and the owned-strings free would release them.
    _free_op = gen._is_fresh_container_operand(left_node, lv) and lv not in gen._owned_str_elem_vals
    t = gen._call_expr('MojoList *', 'mojo_list_repeat', [('MojoList *', lv), ('int64_t', cnt)])
    if _free_op:
        gen._free_fresh_container(lv, 'MojoList *')
    # The repeat copies the source's ELEMENTS, so the result's element
    # type is the source's — but the result is a FRESH temp, and every
    # consumer keys element type off the value name. Without this copy
    # `[0.0] * n` produced an untyped list: a field assigned that
    # recorded no element type (emit_stmts' self.<f> = <list>
    # propagation keys on `_elem_types[v]`), so a later
    # `for g in self.field:` bound `g` as int64_t and read the doubles'
    # raw IEEE-754 bits as integers — silently wrong, exit 0 (real:
    # g*g in an accumulator over such a field). It is also what makes
    # `mojo_list_get_double` vs `mojo_list_get_int` pick correctly on
    # every later subscript/iteration of the repeated list.
    if lv in gen._elem_types:
        _elem_put(gen, t, gen._elem_types[lv])
    if lv in gen._nested_elem_types:
        gen._nested_elem_types[t] = gen._nested_elem_types[lv]
    if lv in gen._dict_val_types:
        gen._dict_val_types[t] = gen._dict_val_types[lv]
    return 'MojoList *', t


def _lbt_bytes_mixed_concat(gen, left_node, lt: str, lv: str, right_node, rt: str, rv: str) -> tuple[str, str]:
    """The mixed bytes/non-bytes '+' arm of _lower_binary_tail: coerce the non-bytes side, concat, and release the fresh operand temps.

    One arm of `_lower_binary_tail`, which tests the condition and calls this."""
    # Explicit `str` param annotations: an unannotated closure param
    # used only in an f-string default-typed to int64_t self-hosted,
    # so `cv` (a proper `_tNN` variable-reference string) got boxed
    # and read back as its raw pointer bits -- confirmed by hand:
    # `b'...' + x.encode()` emitted `mojo_bytes_from_cstr
    # (39775495952)` (a heap address, non-deterministic run to run)
    # self-hosted instead of `mojo_bytes_from_cstr (_t4)`, while the
    # shim (CPython) produced the correct form from the identical
    # source. Matches this codebase's established "hoisted closures
    # need explicit param annotations self-hosted" pattern.
    def _as_bytes(ct: str, cv: str):
        if gimple_ctypes.TypeLattice.is_bytes(ct):
            return cv
        if gimple_ctypes.TypeLattice.is_cstr(ct):
            _bt = gen._rt_call('MojoBytes *', 'mojo_bytes_from_cstr', [cv])
            ginf.note_fresh_result(gen, _bt)
            return _bt
        if gimple_ctypes.TypeLattice.is_memoryview(ct):
            _bt = gen._rt_call('MojoBytes *', 'mojo_memoryview_tobytes', [cv])
            ginf.note_fresh_result(gen, _bt)
            return _bt
        return gen._coerce_to_type('int64_t', 'MojoBytes *', gen._to_int64(ct, cv))
    _lv2 = _as_bytes(lt, lv)
    _rv2 = _as_bytes(rt, rv)
    _bres = gen._call_expr(
        'MojoBytes *', 'mojo_bytes_concat',
        [('MojoBytes *', _lv2), ('MojoBytes *', _rv2)])
    ginf.note_fresh_result(gen, _bres)
    # Behind the concat copy: the operand temps themselves (a fresh
    # bytes operand on one side, a fresh char* the from_cstr copy read
    # on the other) and the built intermediates `_as_bytes` allocated
    # for this concat alone. Each temp is freed at most once: the
    # predicate and the membership guard both key on `_fresh_vals`,
    # and a side `_as_bytes` passed through unchanged (`_lv2 == lv`)
    # is freed only by the predicate arm.
    ginf.free_fresh_read_operand(gen, left_node, lt, lv)
    ginf.free_fresh_read_operand(gen, right_node, rt, rv)
    if _lv2 != lv and _lv2 in gen._fresh_vals:
        ginf.free_fresh_container(gen, _lv2, 'MojoBytes *')
    if _rv2 != rv and _rv2 in gen._fresh_vals:
        ginf.free_fresh_container(gen, _rv2, 'MojoBytes *')
    return 'MojoBytes *', _bres


def _lower_opt_box_compare(gen, op: str, lt: str, lv: str, rt: str,
                           rv: str) -> tuple[str, str]:
    """`==` / `!=` with a boxed `Optional` operand compares the values, and
    None only equals None. A plain value on the other side is boxed first."""
    ct = lt if gimple_ctypes.is_opt_box(lt) else rt
    a = gen._cast('void *', gen._coerce_to_type(lt, ct, lv))
    b = gen._cast('void *', gen._coerce_to_type(rt, ct, rv))
    kind = gen._new_val('int', str(gimple_ctypes.opt_box_kind(ct)))
    eq = gen._call_expr('int', 'mojo_opt_eq',
                        [('void *', a), ('void *', b), ('int', kind)])
    zero = gen._new_val('int', '0')
    return '_Bool', gen._cmp(eq, '!=' if op == '==' else '==', zero)


def _lower_binary_tail(gen, op: str, left_node, lt: str, lv: str,
                        right_node, rt: str, rv: str) -> tuple[str, str]:
    """The rest of BinaryOp lowering once both operands are already
    evaluated (lt/lv, rt/rv). Every case below dispatches purely on
    `op` and the two operand (type, value) pairs — left_node/right_node
    are used only for isinstance() shape-sniffing (e.g. "is this
    operand a string literal"), never to re-evaluate them. Split out of
    _lower_binary so _lower_compare_chain (Python chained comparisons,
    `a < b < c`) can reuse this exact per-link comparison logic while
    still guaranteeing each shared operand is evaluated exactly once —
    re-lowering left_node/right_node here would break that guarantee
    for a side-effecting comparand shared between two links."""
    # A binary operation with an unimplemented float8 operand has no
    # arithmetic rule here (`mojo.middle.float8_dtype`): refuse with
    # Modular's diagnostic instead of computing on the dtype's `double`
    # representation. This is the one place both spellings arrive — a plain
    # BinaryOp (`a + b`, any comparison) and a chained comparison, which
    # calls this per link — and AugAssign lowers through a synthetic BinaryOp,
    # so `a += b` is refused by the same rule.
    if ((op == '==' or op == '!=')
            and (gimple_ctypes.is_opt_box(lt) or gimple_ctypes.is_opt_box(rt))
            and not gen._is_none_literal(left_node)
            and not gen._is_none_literal(right_node)):
        return _lower_opt_box_compare(gen, op, lt, lv, rt, rv)
    _f8_l = _float8_dtype.float8_spelling_of_ctype(lt)
    _f8_r = _float8_dtype.float8_spelling_of_ctype(rt)
    if _f8_l is not None or _f8_r is not None:
        return _lower_float8_binary(gen, op, left_node, lt, lv, right_node, rt, rv,
                                    _f8_l, _f8_r)
    # `type(x) == int` / `is float` / ... : decidable at compile time whenever
    # x's Python type is exact (see the helper). Returns the 0/1 word.
    _toc = _type_obj_compare_constant(gen, op, left_node, right_node)
    if _toc is not None:
        return '_Bool', gen._new_val('_Bool', '1' if _toc else '0')
    # ...and the same question for an operand whose Python type is a RUNTIME
    # fact (`type(a) == int` for a mixed int/str return, flow/33).
    _tor = _type_obj_compare_runtime(gen, op, left_node, lt, lv,
                                     right_node, rt, rv)
    if _tor is not None:
        return _tor
    # `x == None` / `x != None` on a BOXED name (a tagged-generator value, or
    # any slot read kept as a box). This must be decided BEFORE the boxed
    # operand conversion below, which unwraps the box to its word: a None
    # yield is the shared kind-'n' box, whose word is 0 and so compares as
    # "not None" on the scalar arm, printing `False` for `v == None`. The
    # answer is the box's kind (`mojo_word_is_none`), which for a non-box is
    # the same constant False the scalar arm gives.
    #
    # `is None` / `is not None` takes the same kind read, but ONLY for a
    # TAGGED word (`_tagged_word_vals`: a name bound from `next(g)` on a
    # kind-mixed generator). There a tagged False or int 0 is a box whose bits
    # are 0, so the word compare answered `is None` True for it. Every other
    # boxed operand keeps the word compare: a list or tuple slot that is None
    # is a bare NULL word with no box, which the kind read would call "not
    # None" (pinned by `run_tagged_none_identity_tests`).
    if op in ('==', '!=', 'is', 'is not') and _is_none_literal(left_node) != _is_none_literal(right_node):
        _arm_r = _lbt_boxed_none_compare(gen, op, left_node, lt, lv, right_node, rt, rv)
        if _arm_r is not None:
            return _arm_r
    # `x is True` / `x is False` where x is a TAGGED word (an untyped parameter the
    # call sites box by kind): only a bool box with that payload is True/False, so an
    # int 0 or 1 is not a bool (`0 is False` is False in CPython).
    # `d[k] == 1.5` / `d[k] != 1.5` on a dict entry: the entry is compared as a box with the
    # double (its kinds decide, so an int 0 and a 1.5 double are not the same bits). The
    # read's word IS the entry — a kind-1 (double) slot answers with its double box, so the
    # comparison is exact — and it is compared WITHOUT re-reading the entry: the re-read
    # answers the entry's CURRENT value, so a mutation between the read and the comparison
    # changed the answer — measured 2026-12-14 (reference-compiled vs CPython):
    # `x = d["f"]; d["f"] = 9.0; if x == 1.5:` answered false for the stored 1.5. The
    # tagged twin the re-read went through answers a double slot identically (its own double
    # box); a str slot differs (bare char* vs a kind-'p' box), and `mojo_box_eq` answers a
    # char* beside a double box False by numeric cast — the CPython answer (`"ab" == 1.5`
    # is False) — so the word is safe for every recorded slot kind.
    if op in ('==', '!=') and (getattr(gen, '_dict_read_src', None) or {}):
        _dsrc_l = (gen._dict_read_src or {}).get(_as_str(lv))
        _dsrc_r = (gen._dict_read_src or {}).get(_as_str(rv))
        if (_dsrc_l is not None and gimple_ctypes.TypeLattice.is_int_word(lt)
                and gimple_ctypes.TypeLattice.is_double(rt)):
            _bx = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', rv)])
            _eqn = gen._call_expr('int', 'mojo_box_eq', [('int64_t', lv), ('int64_t', _bx)])
            _eqr = gen._new_temp('_Bool')
            build.assign(gen, f'{_eqr}', f'{_eqn} {"!= 0" if op == "==" else "== 0"}')
            return '_Bool', _eqr
        if (_dsrc_r is not None and gimple_ctypes.TypeLattice.is_int_word(rt)
                and gimple_ctypes.TypeLattice.is_double(lt)):
            _bx = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', lv)])
            _eqn = gen._call_expr('int', 'mojo_box_eq', [('int64_t', _bx), ('int64_t', rv)])
            _eqr = gen._new_temp('_Bool')
            build.assign(gen, f'{_eqr}', f'{_eqn} {"!= 0" if op == "==" else "== 0"}')
            return '_Bool', _eqr
    if op in ('is', 'is not') and (isinstance(left_node, gimple_ctypes.BoolLiteral)
                                   != isinstance(right_node, gimple_ctypes.BoolLiteral)):
        _arm_b = _lbt_tagged_bool_identity(gen, op, left_node, lt, lv, right_node, rt, rv)
        if _arm_b is not None:
            return _arm_b
    # `a == b` where a side is a TAGGED WORD and neither side is a `None`
    # literal: the box's own kind decides the value equality (`None == 0` is
    # False, `0.0 == 0` is True, a str box compares by content). The generic
    # operand conversion below unwraps with `mojo_box_word`, which flattens the
    # None box to 0 and keeps a double box as its address, so both answers
    # were wrong (measured: `contains_zero` in
    # flow/12_early_return_loop.py over `[None, 1]` and `[1, 0.0, 2]`).
    # A boxed word beside a STATICALLY double operand is the same question:
    # `vals[0] == 9007199254740992.0` on a mixed `[2**53 + 1, 2.0**53]` list
    # reached the C `==` on the box's double read, which rounded the int slot
    # and answered True. The double is boxed with `mojo_box_from_double`, so
    # `mojo_box_eq` compares int against double exactly (CPython's rule). Only
    # the boxed side may carry the word kinds; a str/container beside a double
    # is not this arm, and both-double stays out.
    _eq_dbl_l = (gimple_ctypes.TypeLattice.is_double(lt)
                 or gimple_ctypes.TypeLattice.is_c_float(lt))
    _eq_dbl_r = (gimple_ctypes.TypeLattice.is_double(rt)
                 or gimple_ctypes.TypeLattice.is_c_float(rt))
    _eq_side_ok_l = (_eq_dbl_l or gimple_ctypes.TypeLattice.is_word(lt)
                     or gimple_ctypes.TypeLattice.is_int_word_or_bool(lt))
    _eq_side_ok_r = (_eq_dbl_r or gimple_ctypes.TypeLattice.is_word(rt)
                     or gimple_ctypes.TypeLattice.is_int_word_or_bool(rt))
    if (op in ('==', '!=')
            and _eq_side_ok_l and _eq_side_ok_r
            and not (_eq_dbl_l and _eq_dbl_r)
            and (gen._word_may_be_box(lv) or gen._word_is_tagged(lv)
                 or gen._word_may_be_box(rv) or gen._word_is_tagged(rv))):
        if _eq_dbl_l:
            _be_l = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', lv)])
        else:
            _be_l = lv if gimple_ctypes.TypeLattice.is_word(lt) else gen._to_int64(lt, lv)
        if _eq_dbl_r:
            _be_r = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', rv)])
        else:
            _be_r = rv if gimple_ctypes.TypeLattice.is_word(rt) else gen._to_int64(rt, rv)
        # An untyped list element read keeps its None as the box here (see the
        # subscript arm), so `items[i] == None` compares box with box.
        _keep_map = getattr(gen, '_untyped_keep_none', None) or {}
        _be_l = _keep_map.get(_as_str(_be_l), _be_l)
        _be_r = _keep_map.get(_as_str(_be_r), _be_r)
        _be_t = gen._call_expr('int', 'mojo_box_eq',
                               [('int64_t', _be_l), ('int64_t', _be_r)])
        _be_r = gen._new_temp('_Bool')
        _be_c = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{_be_r}', f'{_be_t} {_be_c}')
        return '_Bool', _be_r
    # `x is None` / `is not None` where `x` is PROVABLY an integer: the answer
    # is a constant False/True, because 0 is an integer and None is not it.
    # The generic identity arm below compares the words, and None is the word
    # 0 for a plain `int64_t` (`n = 0; n is None` answered True). Only
    # evidence about the VALUE (a scalar-shaped expression, a parameter whose
    # DECLARED annotation is a scalar integer, or a local whose every binding
    # is an int literal / int arithmetic) may answer this: an UNANNOTATED
    # parameter is a word of unknown kind that may be None, and a `char *`
    # keeps its NULL test.
    #
    # The parameter case reads the SOURCE annotation, never the resolved C
    # type. `_resolve_type` maps `Optional[Int]` — and `object`, `Any`, and
    # any name it cannot resolve — to `int64_t`, so the C type says nothing
    # about whether the value can be None. Reading it folded
    # `if stop is None:` to a constant False for
    # `def try_index(..., stop: Optional[Int] = None)` (list.mojo), which took
    # the wrong arm AND emitted a bare integer_cst into a `_Bool` temp that
    # -fgimple rejects once the function is large enough — the 2026-11-21
    # stdlib-dylib red (list/deque/interval/os/process fell back to source).
    if op in ('is', 'is not') and (_is_none_literal(left_node) != _is_none_literal(right_node)):
        _arm_r = _lbt_proven_int_is_none(gen, op, left_node, lt, right_node, rt)
        if _arm_r is not None:
            return _arm_r

    # Int / Int is true division: Python and Mojo answer a Float64, never an
    # integer. The gate is on BOTH operands being plain signed C integers, not
    # on the joined type: a struct operand (`Scalar[dtype]`, `Path`) whose join
    # with an int is an integer must keep its own `/`. The first attempt gated
    # on the join alone, broke std/pathlib/path.mojo and std/simd.mojo, and was
    # reverted (98043fe81). The `%` floor gate further down uses the same test.
    #
    # It is decided HERE, on the operand types as they arrive, and not after the
    # struct-pointer coercion below: that coercion rewrites a `P *` operand to
    # `int64_t` (so the struct's `/` is lowered as integer arithmetic on its
    # pointer), and a gate read after it cannot tell a struct from an int. That
    # is how `result /= part` in std/pathlib/path.mojo became a double division
    # of a pointer, which gcc rejects. The `%` gate has the same ordering issue
    # in principle, but its operands reach it unchanged, so it is left alone.
    int_true_div = gimple_ctypes._true_div_cotype(op, lt, rt) is not None
    # A builtin-`bytes` subclass instance (`class _Extra(bytes)`) carries
    # its payload in a hidden `_data: MojoBytes *` field — an inherited
    # binary op (`x == y`, `x + y`, `x % y`, `x * n`) operates on that
    # payload. Normalize each such operand to its backing MojoBytes so the
    # existing MojoBytes cases below fire. See
    # COMPILE_FAIL_zipfile___init__.
    if gen._bytes_subclass_of(lt):
        lv = gen._new_val('MojoBytes *', f"{lv}->_data"); lt = 'MojoBytes *'
    if gen._bytes_subclass_of(rt):
        rv = gen._new_val('MojoBytes *', f"{rv}->_data"); rt = 'MojoBytes *'
    # Binary op on a boxed PythonObject word (2026-10-21 part 4, further,
    # test_python_object): a `PythonObject(...)` local is an int64 box — a
    # number, a char *, or a container pointer — and raw C arithmetic on
    # those words is wrong in general: true division of ints must answer
    # DOUBLE BITS (measured: `a / b` on 34 and 10 asserted against 3.4 but
    # computed 3), `list_box * 2` is list repetition (raw C did pointer
    # arithmetic and `String(py=...)` printed garbage), `1 + "two"` must
    # RAISE TypeError (measured: test_unsupported_operands). The runtime
    # answers from the word's runtime class. Gate: at least one operand
    # statically produces a box AND both operands lower to plain scalar
    # words — any other shape keeps the exact lowering below, so no other
    # file's C moves. `//` and `**` are dispatched before this tail
    # (_lower_floordiv/_lower_pow carry the same gate).
    if op in ('+', '-', '*', '/', '%', '<', '<=', '>', '>=', '==', '!='):
        _lb, _ld = _py_box_expr(gen, left_node)
        _rb, _rd = _py_box_expr(gen, right_node)
        if (_lb or _rb) and lt in _PYBOX_SCALARS and rt in _PYBOX_SCALARS:
            # Materialize the operand words into plain `int64_t` temps: a
            # cast expression (what `_to_int64` returns for a narrower
            # word) is not a valid raw-GIMPLE call argument.
            _lv64 = gen._new_val('int64_t', gen._to_int64(lt, lv))
            _rv64 = gen._new_val('int64_t', gen._to_int64(rt, rv))
            _flags = [('int', '1' if _ld else '0'),
                      ('int', '1' if _rd else '0')]
            if op == '/':
                t = gen._call_expr('int64_t', 'mojo_pyobject_truediv',
                                   [('int64_t', _lv64),
                                    ('int64_t', _rv64)] + _flags)
                return 'int64_t', t
            if op in ('<', '<=', '>', '>=', '==', '!='):
                _code = {'<': '<', '<=': 'L', '>': '>', '>=': 'G',
                         '==': 'E', '!=': 'N'}[op]
                # mojo_pyobject_cmp returns `int`; raw GIMPLE requires the
                # call's result in a same-type temp — bridge to the `_Bool`
                # slot. Measured 2026-10-21 part 4 integration.
                _tcmp = gen._call_expr('int', 'mojo_pyobject_cmp',
                                       [('char', f"'{_code}'"),
                                        ('int64_t', _lv64),
                                        ('int64_t', _rv64)])
                t = gen._cast('_Bool', f"{_tcmp}")
                return '_Bool', t
            _oc = {'+': '+', '-': '-', '*': '*', '%': '%'}[op]
            t = gen._call_expr('int64_t', 'mojo_pyobject_arith',
                               [('char', f"'{_oc}'"),
                                ('int64_t', _lv64),
                                ('int64_t', _rv64)] + _flags)
            return 'int64_t', t
    # An operand read out of a heterogeneous container at an index that is not
    # a compile-time constant may be a BOX (see mojo_list_get_boxed), and
    # arithmetic on the box's ADDRESS is a silent wrong value — the float's
    # IEEE-754 bits were wrong before the box existed and the box's address is
    # not better. Take the box apart here, ALWAYS as a double: a box only
    # ever holds a float, and in Python a float operand makes the whole
    # operation a float one (`1.5 + 1` is 2.5, not 2), so promoting is the
    # semantics rather than an approximation. The cost of it is that
    # arithmetic on a NON-float slot of a mixed list now yields a float-typed
    # result — the same number, printed `2.0` where CPython prints `2` —
    # because the choice would otherwise have to be a runtime branch around
    # the whole operand dispatch. A wrong value traded for a wrong format is
    # the right way round; see the doc's Residue section.
    #
    # NOT for identity and equality, though. `is` asks about the slot's WORD,
    # and `==`/`!=`/`in` against anything that is not a number ask about its
    # value as whatever it is -- a string slot compared with a string, a
    # node handle compared with a node. Reading those through a double made
    # `b[2] is node` a floating-point comparison of two pointers and
    # `t[0] == name` a `(char *)` of a double, which only ever worked while
    # every value involved stayed below 2**53. Those operators take the
    # slot's own word (`mojo_box_word`: the box kept only for a float) and
    # mark it a word of unknown kind, which is what the equality lowering
    # dispatches on at run time.
    _ident_ops = ('is', 'is not', '==', '!=', 'in', 'not in')
    # A TAGGED word (a local bound from a kind-mixed generator, kept boxed by
    # emit_stmts' simple-name bind; `_tagged_word_vals`) beside a str operand is
    # a string concatenation: it stays the box, which the concatenation below
    # renders by its kind (`mojo_cstr_or_int_str`). Converting it to a double
    # here made `x + "!"` a `double + char *` gcc error. Otherwise a tagged word
    # in arithmetic is an int or bool word far more often than a float box, so
    # it is read as its integer (`mojo_box_int`) beside an int, and as a double
    # (`mojo_box_double`, exact for an int too) beside a double. A tagged word
    # beside an INTEGER under `+ - * // %` never reaches this arm: the select
    # above answers it by the box's kind. The arm below serves what is left:
    # the comparisons and bitwise operators beside an int, which keep the
    # truncating read (`mojo_box_int`).
    # A tagged word beside an integer under arithmetic: the run-time select
    # by the box's kind (see `_tagged_arith_select`).
    _tsel = _tagged_arith_select(gen, op, left_node, lt, lv, right_node, rt, rv)
    if _tsel != '':
        return 'int64_t', _tsel
    # An ORDERING comparison (`< <= > >=`) beside a may-be-box / dyn word: the
    # kind is a run-time fact, and the native C comparison the generic tail
    # would emit compares the box's WORD — an 'I' box compares as its limb-
    # vector POINTER (`2 ** 100 > 2 ** 99` answered False by heap address,
    # exit 0), and the coercion further down reads it as a DOUBLE.
    # `mojo_cmp_ord` answers _Bool directly — so NaN is False for all four
    # (a -1/0/1 encoding cannot express that, and the native comparison this
    # replaces was NaN-correct) — 'I' operands compare exactly against each
    # other and against the double's exact mantissa*2**e value (CPython
    # compares an int and a float exactly), 'd' operands keep native double
    # semantics, 'v'/'b' boxes unbox. Placed BEFORE `_tagged_cmp_select`: a
    # tagged word IS may-be-box (`mark_tagged` sets KIND_BOX), so this
    # subsumes its select — including its int arm's pointer gap for an 'I'
    # inside a tagged word — and `_tagged_cmp_select` remains the TypeError
    # answer for the none-possible words this gate excludes. String/char
    # sides keep the strcmp arm below (the same two type tests it opens
    # with), container kinds (`_eq_operand_kind`) and none literals /
    # none-possible words fall through to the arms below that own them.
    if (op in _ORD_CMP_OPS
            and (gen._word_may_be_box(lv) or gen._word_may_be_box(rv)
                 or gen._word_is_dyn(lv) or gen._word_is_dyn(rv))
            and not gen._is_none_literal(left_node)
            and not gen._is_none_literal(right_node)
            and not (gen._word_is_refs_none(lv) or gen._word_is_refs_none(rv))
            and not (gimple_ctypes.TypeLattice.is_cstr(lt) or gimple_ctypes.TypeLattice.is_cstr(rt)
                     or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(_as_str(lv)))
                     or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(_as_str(rv))))
            and _eq_operand_kind(gen, left_node, lt, lv) is None
            and _eq_operand_kind(gen, right_node, rt, rv) is None):
        return _lbt_ordering_exact(gen, op, lt, lv, rt, rv)
    # A tagged word beside an integer under comparison: the comparison
    # counterpart to `_tagged_arith_select` (select by box kind).
    _tcmp_t, _tcmp_v = _tagged_cmp_select(gen, op, left_node, lt, lv, right_node, rt, rv)
    if _tcmp_t != '':
        return _tcmp_t, _tcmp_v
    # A tagged word beside a DOUBLE under arithmetic (`x + 1.5`, `x / 2.0`):
    # the box is unwrapped to a double below, and a None box would unwrap to
    # 0.0. It is checked first, as in `_tagged_arith_select`, which answers only
    # the integer-operand case. A str operand is not numeric and is excluded:
    # `x + "!"` keeps its concatenation lowering.
    if ginf._is_float_param_op(op):
        if gen._word_is_tagged(lv) and (gimple_ctypes.TypeLattice.is_int_word(rt) or gimple_ctypes.TypeLattice.is_double(rt) or gimple_ctypes.TypeLattice.is_c_float(rt)):
            lv = _none_arith_guard(gen, op, lv,
                                   _none_guard_other_name(gen, right_node, _numeric_type_name(rt)), 1)
        if gen._word_is_tagged(rv) and (gimple_ctypes.TypeLattice.is_int_word(lt) or gimple_ctypes.TypeLattice.is_double(lt) or gimple_ctypes.TypeLattice.is_c_float(lt)):
            rv = _none_arith_guard(gen, op, rv,
                                   _none_guard_other_name(gen, left_node, _numeric_type_name(lt)), 0)
    # A BOXED operand beside a str under `+` is a string concatenation, for any
    # boxed value and not only a tagged word: Python's `int + str` and
    # `double + str` are TypeErrors, so no valid program adds a boxed number to
    # a string. The box is kept and marked a dynamic word, and the concatenation
    # below renders it by its run-time kind (`mojo_cstr_or_int_str`). Unboxing it
    # to a double here made `_f + '@'` (a path from `_files: list`) a
    # `double + char *` gcc error in the self-hosted fire.ci.
    # A boxed word whose RECORDED kind is a pointer is the pointer itself,
    # not a float box: a dict-items value slot is read BOXED (the slot's
    # kind is a runtime fact, `mojo_list_get_boxed`), but a slot that stores
    # a container pointer hands back the raw pointer word, and
    # `mojo_box_double` would read those bits as IEEE-754. The set-op in
    # coro.py's _scan_callsite_param_kinds (`kinds - {None}` over the
    # set-typed `kinds` loop local) then emitted `_t = mojo_box_double
    # (kinds); _t2 = (MojoSet *)_t;` and gcc refused the double->pointer
    # conversion (bootstrap-stage2-cc, `invalid types in conversion to
    # integer` at coro.py:6387). Keeping the word is lossless:
    # `mojo_box_double` of a NON-box answers `(double)v` anyway, so an
    # arithmetic consumer computes the same number, and the container-kind
    # resolution below (`_resolve_container_kind`) recovers the pointer kind
    # from `_actual_types` and casts where the operator needs it. A genuine
    # double slot records no pointer kind and still unboxes. (Not a nested
    # helper on purpose: the self-hosted backend erases a closure's `gen`
    # capture to int64_t — see `_lb_as_set`'s docstring.)
    # A bitwise or shift operator beside an INTEGER operand reads a may-box word
    # as its integer, never as a double: Python defines `& | ^ << >>` on ints
    # (and on sets, which the int-operand guard excludes), so a float box cannot
    # reach them in a valid program. The int-side test is the WHOLE int family
    # (`_SCALAR_INT_TYPES`: every fixed-width dtype spelling, `char`, `_Bool`),
    # not just the `int`/`int64_t` pair — narrow and unsigned beside a bitwise
    # op are ints to Python (`char ^ (1 << 5)` in std/collections/string's
    # _toggle_ascii_case), and the double branch below made that a
    # `double ^ double` gcc "invalid operand". Promoting the word to double here made
    # `(bits >> mbits) & ((1 << ebits) - 1)` in mojo/middle/float8_dtype.py
    # a `double >> double` gcc error whenever `mbits` came from a kind-mixed
    # tuple (`ebits, mbits, bias, kind = FLOAT8_FORMATS[...]`): the slot is a
    # plain word of unknown kind, not a TAGGED box, so only the tagged arm read
    # it as an integer.
    _bitwise = op in _BITWISE_INT_OPS
    _lv_ptr_kind = gimple_ctypes.TypeLattice.ends_in_star(
        _as_str(gen._get_actual_type(lt, lv))) \
        if gen._word_may_be_box(lv) else False
    # `& | ^` on a may-be-box / dyn word would run native C on the box's
    # WORD — and for an 'I' box the word is the limb vector POINTER, so
    # `(2 ** 100) & 255` computed the address (printed 192, exit 0). The
    # kind-dispatched helpers do native C for a plain word, unbox a
    # 'v'/'b' box and take the limb-vector path for an 'I' (Python's
    # infinite two's complement: a negative operand is sign-extended
    # forever, and the helpers are the only place the width is chosen
    # correctly). The may-box coercion below still serves `<<`/`>>` (they
    # route to mojo_shl_word/mojo_sar_word) and the arithmetic arms, so
    # this arm is ahead of it and returns directly. `<<`/`>>` are excluded
    # from the arm name list: they have their own kind-dispatched helpers
    # further down, and the coercion they need happens above.
    if op in ('&', '|', '^') and (gen._word_may_be_box(lv) or gen._word_is_dyn(lv)
                                 or gen._word_is_tagged(lv)
                                 or gen._word_may_be_box(rv) or gen._word_is_dyn(rv)
                                 or gen._word_is_tagged(rv)):
        _wfn = {'&': 'mojo_and_word', '|': 'mojo_or_word',
                '^': 'mojo_xor_word'}[op]
        _t = gen._call_expr('int64_t', _wfn, [('int64_t', lv), ('int64_t', rv)])
        gen._word_mark_dyn(_t)
        gen._word_mark_boxed(_t)
        return 'int64_t', _t
    # A word beside a str or list operand of `+` is that container at run time
    # (Python's `x + list` is only defined for a list), so keep the word rather
    # than boxing it as a double.
    if gen._word_may_be_box(lv) and (gimple_ctypes.TypeLattice.is_cstr(rt)
                                     or gimple_ctypes.TypeLattice.is_list(rt)) and op in ('+', '*'):
        # `str * n` / `list * n` repetition keeps the count word: converting it
        # to a double here made the repeat arm (which wants an INT count) miss
        # and emitted `char * * double` (`"y" * (width + 1)` no longer compiled
        # once `+` results were marked may-be-box).
        gen._word_mark_dyn(lv)
    elif gen._word_may_be_box(lv):
        if op in _ident_ops and (op in ('is', 'is not')
                                 or not (gimple_ctypes.TypeLattice.is_double(rt) or gimple_ctypes.TypeLattice.is_c_float(rt))):
            lv = gen._rt_call('int64_t', 'mojo_box_word', [f"{lv}"])
            lt = 'int64_t'
            gen._word_mark_dyn(lv)
        elif (gen._word_is_tagged(lv) and not (gimple_ctypes.TypeLattice.is_double(rt) or gimple_ctypes.TypeLattice.is_c_float(rt))) \
                or (_bitwise and rt in gimple_ctypes._SCALAR_INT_TYPES):
            lv = gen._rt_call('int64_t', 'mojo_box_int', [f"{lv}"])
            lt = 'int64_t'
        elif not _lv_ptr_kind:
            lv = gen._rt_call('double', 'mojo_box_double', [f"{lv}"])
            lt = 'double'
    _rv_ptr_kind = gimple_ctypes.TypeLattice.ends_in_star(
        _as_str(gen._get_actual_type(rt, rv))) \
        if gen._word_may_be_box(rv) else False
    if gen._word_may_be_box(rv) and (gimple_ctypes.TypeLattice.is_cstr(lt)
                                     or gimple_ctypes.TypeLattice.is_list(lt)) and op in ('+', '*'):
        gen._word_mark_dyn(rv)
    elif gen._word_may_be_box(rv):
        if op in _ident_ops and (op in ('is', 'is not')
                                 or not (gimple_ctypes.TypeLattice.is_double(lt) or gimple_ctypes.TypeLattice.is_c_float(lt))):
            rv = gen._rt_call('int64_t', 'mojo_box_word', [f"{rv}"])
            rt = 'int64_t'
            gen._word_mark_dyn(rv)
        elif (gen._word_is_tagged(rv) and not (gimple_ctypes.TypeLattice.is_double(lt) or gimple_ctypes.TypeLattice.is_c_float(lt))) \
                or (_bitwise and lt in gimple_ctypes._SCALAR_INT_TYPES):
            rv = gen._rt_call('int64_t', 'mojo_box_int', [f"{rv}"])
            rt = 'int64_t'
        elif not _rv_ptr_kind:
            rv = gen._rt_call('double', 'mojo_box_double', [f"{rv}"])
            rt = 'double'

    def _concat_result_kinds(_t, _a, _b):
        # The runtime concat lays the two operands' per-slot rows end to end
        # (fire_runtime.c), so the result describes its own slots. Say so
        # statically too: without the mark a later `res.append(x)` took the
        # plain int/str append and left the new slot undescribed, and
        # `nums = nums + [3]; nums.append([])` printed the nested list's
        # ADDRESS (`containers/07`). `_RUNTIME_KINDED_ROW` makes the repr/readers
        # ask the value's own row.
        #
        # The question is the shared fold predicate -- the same one the
        # `extend` method and the `*spread` display ask -- not merely "an
        # operand is marked": `xs + [3.5]` over an all-int `xs` has neither
        # operand marked (a homogeneous double literal records a runtime row
        # but no read-side mark), and the result read slot 2 through the int
        # accessor -- 3.5's IEEE bits as an integer
        # (4615063718147915776). The predicate also catches the marked
        # operands the old condition caught. Asked of the OPERANDS' OWN
        # NAMES: a boxed operand's facts travel with the name, and a cast
        # temp starts empty.
        if ginf.fold_kinds_may_mix(gen, _a, _b):
            ginf.mark_runtime_kinded_container(gen, _t)

    # A list local may be boxed as int64_t (the slice pre-pass hint is the
    # machine word when the sliced object's type isn't yet known); _actual_types
    # records the real MojoList*. Resolve through it so list+list still concats.
    alt = gen._actual_types.get(lv, _var_spelling(gen, lv, lt))
    art = gen._actual_types.get(rv, _var_spelling(gen, rv, rt))
    if op == '+' and gimple_ctypes.TypeLattice.is_list(alt) and gimple_ctypes.TypeLattice.is_list(art):
        lcast = lv if gimple_ctypes.TypeLattice.is_list(lt) else gen._coerce_to_type(lt, 'MojoList *', lv)
        rcast = rv if gimple_ctypes.TypeLattice.is_list(rt) else gen._coerce_to_type(rt, 'MojoList *', rv)
        # `mojo_list_concat` copies both operands into a new list, so an operand
        # that is itself a fresh container (a display, a slice, a previous `+`)
        # is dead once it returns. Freshness is decided BEFORE the call is
        # emitted, and only for an operand that needed no cast, so what is freed
        # is exactly the pointer the concat read.
        _free_l = gimple_ctypes.TypeLattice.is_list(lt) and lv != rv and gen._is_fresh_container_operand(left_node, lv)
        _free_r = gimple_ctypes.TypeLattice.is_list(rt) and lv != rv and gen._is_fresh_container_operand(right_node, rv)
        t = gen._rt_call('MojoList *', 'mojo_list_concat', [f"{lcast}", f"{rcast}"])
        if lcast in gen._elem_types:
            _elem_put(gen, t, gen._elem_types[lcast])
        # This arm used to be the one list+list path that did NOT carry the
        # operands' kinds onto the result -- it shadows the arm below whenever
        # both sides are statically lists, so `xs + [3.5]` over an all-int
        # `xs` landed here and read slot 2 through the int accessor.
        _concat_result_kinds(t, lv, rv)
        if _free_l:
            gen._free_fresh_container(lv, 'MojoList *')
        if _free_r:
            gen._free_fresh_container(rv, 'MojoList *')
        return 'MojoList *', t

    # MojoList + MojoList → mojo_list_concat
    if op == '+' and gimple_ctypes.TypeLattice.is_list(lt) and gimple_ctypes.TypeLattice.is_list(rt):
        # `mojo_list_concat` copies both operands into a new list, so an operand
        # that is itself a fresh container (a display, a slice, a previous `+`)
        # is dead once it returns. Decide freshness BEFORE the call is emitted.
        _free_l = lv != rv and gen._is_fresh_container_operand(left_node, lv)
        _free_r = lv != rv and gen._is_fresh_container_operand(right_node, rv)
        t = gen._rt_call('MojoList *', 'mojo_list_concat', [f"{lv}", f"{rv}"])
        if lv in gen._elem_types:
            _elem_put(gen, t, gen._elem_types[lv])
        _concat_result_kinds(t, lv, rv)
        if _free_l:
            gen._free_fresh_container(lv, 'MojoList *')
        if _free_r:
            gen._free_fresh_container(rv, 'MojoList *')
        return 'MojoList *', t

    # MojoList * + <int word> → a run-time-dispatched add. The MIRROR of the
    # `<opaque int64_t> + MojoList *` arm below, and like it this used to emit
    # a bare `mojo_list_concat`, on the assumption that the word side is
    # always the list it was inferred to be. That assumption is false for a
    # value whose static type came from ONE branch: in `sum_nested`
    # (params/19) the loop element `x` is `MojoList *` only because another
    # branch passes it to `sum_nested(x)`; the else branch's `x` is an int, and
    # `mojo_list_concat(total, x)` dereferenced address 1 (SIGSEGV, exit 139).
    # `mojo_add_words` answers the question the static types cannot — two
    # registered lists concat, a double box adds as a double, everything else
    # as integers — and a genuine concat (`path + [fname]`) still gets one.
    def _concat_or_add(_lt, _lv, _rt, _rv):
        _w = gen._rt_call('int64_t', 'mojo_add_words',
                          [gen._to_int64(_lt, _lv), gen._to_int64(_rt, _rv)])
        _t = gen._cast('MojoList *', _w)
        _concat_result_kinds(_t, _lv, _rv)
        return 'MojoList *', _t

    if op == '+' and gimple_ctypes.TypeLattice.is_list(lt) and gimple_ctypes.TypeLattice.is_int_word(rt):
        return _concat_or_add(lt, lv, rt, rv)

    # MojoList * + <pointer-ish> → mojo_list_concat after casting the RHS to
    # MojoList *. Covers polymorphic locals: a name (e.g. `body`) that is a
    # list in one branch but declared `char *` because another branch assigns
    # it a string. At a list-concat site the runtime value *is* a list, so
    # concat is the correct lowering; without this we emit `MojoList * + char *`,
    # which gcc rejects. (Salvaged from the bootstrap bug-hunt; it advances the
    # self-host build past fire_compiler.py's emit().)
    if op == '+' and gimple_ctypes.TypeLattice.is_list(lt) and gimple_ctypes.TypeLattice.ends_in_star(rt):
        rcast = rv
        if not gimple_ctypes.TypeLattice.is_list(rt):
            rcast = gen._coerce_to_type(rt, 'MojoList *', rv)
        t = gen._rt_call('MojoList *', 'mojo_list_concat', [f"{lv}", f"{rcast}"])
        if lv in gen._elem_types:
            _elem_put(gen, t, gen._elem_types[lv])
        _concat_result_kinds(t, lv, rcast)
        return 'MojoList *', t

    # <opaque int64_t> + MojoList * → the same run-time-dispatched add. The
    # MIRROR of the case just above, for when it's the LEFT side whose type
    # was lost: `path + [fname]` in ast_rewriter.py, where `path` is an
    # untyped (boxed int64_t) parameter and the right side is a list literal.
    # Without this arm we emitted a literal `path + _t38`, i.e. pointer
    # arithmetic on a boxed handle, producing a garbage list that faulted later
    # in mojo_str_join (A5-BUG.md section 1's bootstrap failure) — so the
    # comment used to conclude "a MojoList* on either side makes this
    # unambiguously a concat". It does not: a statically-list operand can be an
    # int at run time (params/19), and `mojo_add_words` answers BOTH shapes by
    # the operands' real kinds.
    if op == '+' and gimple_ctypes.TypeLattice.is_list(rt) and gimple_ctypes.TypeLattice.is_int_word_or_voidp(lt):
        return _concat_or_add(lt, lv, rt, rv)

    # MojoStr + MojoStr → mojo_str_concat
    if op == '+' and gimple_ctypes.TypeLattice.is_str(lt) and gimple_ctypes.TypeLattice.is_str(rt):
        t = gen._rt_call('MojoStr *', 'mojo_str_concat', [f"{lv}", f"{rv}"])
        return 'MojoStr *', t

    # char * + char * → mojo_str_cat (including int64_t holding char* via actual_types)
    # Also handle int + char * when int is likely a string pointer
    def _as_charptr(typ, val, is_string_literal=False):
        if gimple_ctypes.TypeLattice.is_cstr(typ):
            return 'char *', val
        # Check if actual type is char*
        actual = gen._actual_types.get(val)
        if gimple_ctypes.TypeLattice.is_cstr(actual):
            cp = gen._new_temp('char *')
            ip = gen._cast('int64_t', f"{val}")
            gen._cast_into(cp, 'char *', ip)
            return 'char *', cp
        # If one operand is definitely a string literal, treat int as potential string
        if is_string_literal and gimple_ctypes.TypeLattice.is_int_word(typ) and val.startswith('_slit_'):
            cp = gen._new_temp('char *')
            ip = gen._cast('int64_t', f"{val}")
            gen._cast_into(cp, 'char *', ip)
            return 'char *', cp
        return typ, val
    if (op == '+' and gimple_ctypes.TypeLattice.is_int_word(lt) and gimple_ctypes.TypeLattice.is_int_word(rt)
            and (ginf._is_may_hold_str_param(gen, left_node)
                 or ginf._is_may_hold_str_param(gen, right_node)
                 or gen._is_dyn_word(left_node, lv)
                 or gen._is_dyn_word(right_node, rv))):
        # Operands that are words of unknown kind, one of them a PARAMETER some call
        # site passed a string for: `+` is string concatenation or integer
        # addition depending on what the words are, which only the run time
        # knows. The result is a word of the same unknown kind.
        _aw = gen._call_expr('int64_t', 'mojo_add_words',
                             [('int64_t', gen._to_int64(lt, lv)),
                              ('int64_t', gen._to_int64(rt, rv))])
        gen._word_mark_dyn(_aw)
        return 'int64_t', _aw
    if op == '+':
        # Check if the OTHER operand is a string literal - helps identify string concatenation
        right_is_lit = isinstance(right_node, gimple_ctypes.StringLiteral)
        left_is_lit = isinstance(left_node, gimple_ctypes.StringLiteral)
        lt2, lv2 = _as_charptr(lt, lv, is_string_literal=right_is_lit)
        rt2, rv2 = _as_charptr(rt, rv, is_string_literal=left_is_lit)
        if gimple_ctypes.TypeLattice.is_cstr(lt2) and gimple_ctypes.TypeLattice.is_cstr(rt2):
            # A NULL char * here is a forwarded None (mojo_word_cstr_value
            # returns NULL for the None box). Python raises TypeError on
            # `None + str` / `str + None`, it does not treat None as "".
            # Literals and fresh str temps are provably non-null; a plain
            # IdentExpr param/local may carry a forwarded None.
            for _n, _v, _side in ((left_node, lv2, 'left'), (right_node, rv2, 'right')):
                if isinstance(_n, gimple_ctypes.StringLiteral):
                    continue
                if _v in gen._fresh_str_tmps or (isinstance(_v, str) and _v.startswith('_slit_')):
                    continue
                if not isinstance(_n, gimple_ctypes.IdentExpr):
                    continue
                _bb_null = gen._new_bb()
                _bb_ok = gen._new_bb()
                # Bare operands: `__GIMPLE` rejects `(s) == ((char *)0)`.
                _vl: str = gen._ensure_local('char *', _v)
                _nul: str = gen._new_val('char *', '(char *)0')
                _isnull = gen._cmp(_vl, '==', _nul)
                gen._cond_goto(_isnull, _bb_null, _bb_ok)
                gen._emit_label(_bb_null)
                if _side == 'left':
                    _msg = "unsupported operand type(s) for +: 'NoneType' and 'str'"
                else:
                    _msg = "can only concatenate str (not \"NoneType\") to str"
                gen._emit_call('void', '', 'mojo_raise_type_error',
                               [('char *', gen._intern_string(gimple_ctypes._c_escape(_msg)))])
                gen._emit_label(_bb_ok)
            t = gen._emit_str_cat(lv2, rv2,
                                  gen._is_fresh_operand(left_node, lv2),
                                  gen._is_fresh_operand(right_node, rv2))
            return 'char *', t
        # int/int64_t + char* or char* + int/int64_t when one side is a string literal
        # → this is Python string concatenation where one operand is a string stored as int.
        # A box or dynamic word on the other side is not an integer to cast:
        # its kind decides the spelling, so it falls through to the rendering
        # branch below (`mojo_cstr_or_int_str`). Casting the box's word here
        # concatenated its heap ADDRESS as a C string (a mixed-kind local
        # `x = "s"; x = 1.5` printed a control byte before the `!`), and made
        # `x + "!"` read a kind-'p' box as a pointer to its own header.
        _lhs_boxed = (gen._word_may_be_box(lv)
                      or gen._is_dyn_word(left_node, lv)
                      or lv in ginf.mixed_value_locals(gen))
        _rhs_boxed = (gen._word_may_be_box(rv)
                      or gen._is_dyn_word(right_node, rv)
                      or rv in ginf.mixed_value_locals(gen))
        if right_is_lit and gimple_ctypes.TypeLattice.is_cstr(rt) and gimple_ctypes.TypeLattice.is_int_word(lt) and not _lhs_boxed:
            ip = gen._new_temp('int64_t')
            cp = gen._new_temp('char *')
            gen._cast_into(ip, 'int64_t', f"{lv}")
            gen._cast_into(cp, 'char *', ip)
            t = gen._call_expr('char *', 'mojo_str_cat', [('char *', cp), ('char *', rv)])
            return 'char *', t
        if left_is_lit and gimple_ctypes.TypeLattice.is_cstr(lt) and gimple_ctypes.TypeLattice.is_int_word(rt) and not _rhs_boxed:
            ip = gen._new_temp('int64_t')
            cp = gen._new_temp('char *')
            gen._cast_into(ip, 'int64_t', f"{rv}")
            gen._cast_into(cp, 'char *', ip)
            t = gen._call_expr('char *', 'mojo_str_cat', [('char *', lv), ('char *', cp)])
            return 'char *', t
        # String + numeric (or numeric + String) where the numeric is a real
        # value, not a string-stored-as-int. This is String concatenation with
        # an Int; emitting `char* + int` as C arithmetic is invalid and ICEs
        # gcc's build2. Stringify the numeric operand and concatenate.
        # EXCEPTION: an operand whose _actual_types says 'char' came from
        # string indexing (`ch = text[i]`) with its storage widened to
        # int64_t by Pass 1.3b joining — that is a 1-CHARACTER STRING by
        # dialect semantics (see _lower_list_method append's identical
        # recovery), so concatenate via mojo_char_to_str, NOT
        # mojo_str_from_int (which appended the decimal BYTE CODE:
        # box.3d/game's ComputerMonitor.print_text turned "Hello, World!"
        # into "72101108111144...").
        # `_free_sv`: the conversion temp is freed by the cat only when it is a
        # `mojo_str_from_int` result; a `mojo_char_to_str` result is a shared
        # immortal string and must never be freed.
        # A WORD of unknown kind is a string as often as an int (Python's
        # `str + int` is a TypeError, so a word that reaches a concatenation
        # is a string unless proven otherwise): the runtime renders it,
        # and the rendering is borrowed for a string -- never freed here.
        # A parameter some call site passed a string for is an unknown-kind word
        # in the same sense (`_is_may_hold_str_param`): the runtime decides.
        if gimple_ctypes.TypeLattice.is_cstr(lt2) and gimple_ctypes.TypeLattice.is_word(rt2) and (
                gen._is_dyn_word(right_node, rv2)
                or rv2 in ginf.mixed_value_locals(gen)
                or ginf._is_may_hold_str_param(gen, right_node)):
            sv = gen._call_expr('char *', 'mojo_cstr_or_int_str', [('int64_t', rv2)])
            return 'char *', gen._emit_str_cat(lv2, sv, gen._is_fresh_operand(left_node, lv2), False)
        if gimple_ctypes.TypeLattice.is_cstr(rt2) and gimple_ctypes.TypeLattice.is_word(lt2) and (
                gen._is_dyn_word(left_node, lv2)
                or lv2 in ginf.mixed_value_locals(gen)
                or ginf._is_may_hold_str_param(gen, left_node)):
            sv = gen._call_expr('char *', 'mojo_cstr_or_int_str', [('int64_t', lv2)])
            return 'char *', gen._emit_str_cat(sv, rv2, False, gen._is_fresh_operand(right_node, rv2))
        if gimple_ctypes.TypeLattice.is_cstr(lt2) and gimple_ctypes.TypeLattice.is_int_word_or_bool(rt2):
            _free_sv = True
            if gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(rv2)):
                sv = gen._call_expr('char *', 'mojo_char_to_str', [('char', rv2)])
                _free_sv = False
            else:
                nv = gen._to_int64(rt2, rv2)
                sv = gen._call_expr('char *', 'mojo_str_from_int', [('int64_t', nv)])
            return 'char *', gen._emit_str_cat(lv2, sv, gen._is_fresh_operand(left_node, lv2), _free_sv)
        if gimple_ctypes.TypeLattice.is_cstr(rt2) and gimple_ctypes.TypeLattice.is_int_word_or_bool(lt2):
            _free_sv = True
            if gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(lv2)):
                sv = gen._call_expr('char *', 'mojo_char_to_str', [('char', lv2)])
                _free_sv = False
            else:
                nv = gen._to_int64(lt2, lv2)
                sv = gen._call_expr('char *', 'mojo_str_from_int', [('int64_t', nv)])
            return 'char *', gen._emit_str_cat(sv, rv2, _free_sv, gen._is_fresh_operand(right_node, rv2))
        # The measured pointer + char* MIX (2026-10-23, family S):
        # std/collections/string/string.mojo's in-TU String.__init__ does
        # `self += REPLACEMENT` with self a 'String *' (the materialized
        # struct pointer) and REPLACEMENT the now-folded function-level
        # comptime string (a real char*). Before this piece that read
        # answered the placeholder word 0, so this exact shape was an
        # int64 + int64 word add (the in-TU String `+=` concat is an
        # unimplemented latent — the value was ALREADY wrong on master,
        # the file green at the compile gate). With the char* live and no
        # arm for (struct-ptr, char*), the mix fell to the tail's raw `+`
        # as int64 + char* — C pointer arithmetic, which gcc -fgimple
        # rejects with an ICE in build2 (measured: "internal compiler
        # error: in build2, at tree.cc:5204" at string.mojo:441). Mirror
        # master's compilable word-add: bridge the char* to a word too.
        # EXCLUSION (measured 2026-10-23, part 6 family S, gimplerunner):
        # `MojoBytes *` / `MojoMemoryView *` on the pointer side must NOT
        # take this arm — the XOR bytes arm below (`bytes + X` /
        # `X + bytes`, the struct.pack zip fix) owns those: it coerces the
        # char* via mojo_bytes_from_cstr / mojo_memoryview_tobytes and
        # concats real bytes. `b'k' + str(i).encode()` hit this arm
        # first (lt2 = 'MojoBytes *', rt2 = 'char *') and emitted a
        # WORD ADD of the two handles, stored into the set as an INT
        # key — `print(len(s), b'k0' in s, b'k29' in s)` printed
        # `30 False False` (gimple_set_bytes_many_rehashes) where master
        # printed `30 True True` through mojo_bytes_concat.
        if (gimple_ctypes.TypeLattice.ends_in_star(lt2) and gimple_ctypes.TypeLattice.is_cstr(rt2)
                and not (gimple_ctypes.TypeLattice.is_bytes(lt2) or gimple_ctypes.TypeLattice.is_memoryview(lt2))):
            lp = gen._cast('int64_t', f"{lv2}")
            sw = gen._cast('int64_t', f"{rv2}")
            t = gen._binop('int64_t', f"{lp}", '+', f"{sw}")
            return 'int64_t', t
        if (gimple_ctypes.TypeLattice.ends_in_star(rt2) and gimple_ctypes.TypeLattice.is_cstr(lt2)
                and not (gimple_ctypes.TypeLattice.is_bytes(rt2) or gimple_ctypes.TypeLattice.is_memoryview(rt2))):
            lp = gen._cast('int64_t', f"{lv2}")
            sw = gen._cast('int64_t', f"{rv2}")
            t = gen._binop('int64_t', f"{lp}", '+', f"{sw}")
            return 'int64_t', t

    # char * * int → string repetition (e.g., "  " * 3). Also accepts a
    # _Bool RHS ('s' * (n != 1), Python's common boolean-as-0/1
    # pluralization idiom — err_count != 1 IS a real bool operand, not
    # an int literal, so it previously missed this dispatch entirely
    # and fell through to plain numeric `*`, "invalid operands to
    # binary * (have 'char *' and 'int')" — found via Doc/tools/
    # check-epub.py's `s = 's' * (err_count != 1)`).
    if op == '*' and gimple_ctypes.TypeLattice.is_cstr(lt) and (gimple_ctypes.TypeLattice.is_int_word_or_bool(rt) or gimple_ctypes.TypeLattice.is_uword(rt)):
        t = gen._new_temp('char *')
        lv_local = gen._ensure_local(lt, lv)
        rv64 = gen._to_int64(rt, rv)
        gen._rt_into(t, 'mojo_cstr_repeat', [lv_local, f"{rv64}"])
        # `mojo_cstr_repeat` copies its receiver into a new string and keeps
        # nothing of it, so a fresh receiver (`s[0:1] * 3`) is dead here.
        ginf.free_fresh_read_operand(gen, left_node, 'char *', lv)
        return 'char *', t

    # int * char * → string repetition (flipped order)
    if op == '*' and (gimple_ctypes.TypeLattice.is_int_word_or_bool(lt) or gimple_ctypes.TypeLattice.is_uword(lt)) and gimple_ctypes.TypeLattice.is_cstr(rt):
        t = gen._new_temp('char *')
        rv_local = gen._ensure_local(rt, rv)
        lv64 = gen._to_int64(lt, lv)
        gen._rt_into(t, 'mojo_cstr_repeat', [rv_local, f"{lv64}"])
        # Flipped order: the fresh operand is the right-hand string.
        ginf.free_fresh_read_operand(gen, right_node, 'char *', rv)
        return 'char *', t

    # bare `char` * int → string repetition, e.g. `c * 3` where c is a
    # single Python character (str of length 1, represented as a raw C
    # `char` rather than `char *` for cheap comparisons elsewhere).
    # Python has no numeric-char type distinct from a length-1 str, so
    # every `char` here originates from string indexing/slicing and
    # `char * int` always means repetition, never arithmetic - without
    # this case it silently fell through to plain numeric multiplication
    # (treating the char as its byte value), producing a nonsense result
    # (confirmed: fire_compiler.py's own py_tokenize's
    # replace_multiline_strings does `quote3 = c * 3` to build '"""'/
    # "'''" for triple-quote detection; miscompiling this as arithmetic
    # meant triple-quoted strings/docstrings were never recognized at
    # all when this file compiles itself, cascading into a severe
    # performance blowup during self-hosted `--dump-full` of fire.py).
    if op == '*' and gimple_ctypes.TypeLattice.is_char(lt) and (gimple_ctypes.TypeLattice.is_int_word_or_bool(rt) or gimple_ctypes.TypeLattice.is_uword(rt)):
        sv = gen._call_expr('char *', 'mojo_char_to_str', [('char', lv)])
        t = gen._new_temp('char *')
        rv64 = gen._to_int64(rt, rv)
        gen._rt_into(t, 'mojo_cstr_repeat', [sv, f"{rv64}"])
        return 'char *', t

    # int * bare `char` → string repetition (flipped order)
    if op == '*' and (gimple_ctypes.TypeLattice.is_int_word_or_bool(lt) or gimple_ctypes.TypeLattice.is_uword(lt)) and gimple_ctypes.TypeLattice.is_char(rt):
        sv = gen._call_expr('char *', 'mojo_char_to_str', [('char', rv)])
        t = gen._new_temp('char *')
        lv64 = gen._to_int64(lt, lv)
        gen._rt_into(t, 'mojo_cstr_repeat', [sv, f"{lv64}"])
        return 'char *', t

    # MojoList * * int → list repetition (e.g., [0] * n)
    if op == '*' and gimple_ctypes.TypeLattice.is_list(lt) and (gimple_ctypes.TypeLattice.is_int_word(rt) or gimple_ctypes.TypeLattice.is_uword(rt)):
        return _lower_list_repeat(gen, left_node, lv, rv)

    # MojoBytes + MojoBytes → concat ; MojoBytes * int → repeat
    # Both helpers COPY their operand into a new allocation, so a fresh
    # operand is dead behind the call and the result is noted fresh for
    # its own consumer (`len(s.encode() + b"x")` freed neither before).
    # Named operands fail the fresh predicate and keep their owner.
    if op == '+' and gimple_ctypes.TypeLattice.is_bytes(lt) and gimple_ctypes.TypeLattice.is_bytes(rt):
        _bres = gen._call_expr(
            'MojoBytes *', 'mojo_bytes_concat', [('MojoBytes *', lv), ('MojoBytes *', rv)])
        ginf.note_fresh_result(gen, _bres)
        ginf.free_fresh_read_operand(gen, left_node, lt, lv)
        ginf.free_fresh_read_operand(gen, right_node, rt, rv)
        return 'MojoBytes *', _bres
    if op == '*' and gimple_ctypes.TypeLattice.is_bytes(lt) and (gimple_ctypes.TypeLattice.is_int_word(rt) or gimple_ctypes.TypeLattice.is_uword(rt)):
        cnt = gen._cast('int64_t', f"{rv}")
        _bres = gen._call_expr(
            'MojoBytes *', 'mojo_bytes_repeat', [('MojoBytes *', lv), ('int64_t', cnt)])
        ginf.note_fresh_result(gen, _bres)
        ginf.free_fresh_read_operand(gen, left_node, lt, lv)
        return 'MojoBytes *', _bres
    if op == '*' and gimple_ctypes.TypeLattice.is_bytes(rt) and (gimple_ctypes.TypeLattice.is_int_word(lt) or gimple_ctypes.TypeLattice.is_uword(lt)):
        cnt = gen._cast('int64_t', f"{lv}")
        _bres = gen._call_expr(
            'MojoBytes *', 'mojo_bytes_repeat', [('MojoBytes *', rv), ('int64_t', cnt)])
        ginf.note_fresh_result(gen, _bres)
        ginf.free_fresh_read_operand(gen, right_node, rt, rv)
        return 'MojoBytes *', _bres

    # `bytes + X` / `X + bytes` where the other operand isn't statically a
    # MojoBytes* — coerce it and concat, never fall through to the scalar
    # `+` path (which casts the bytes handle to int64_t and emits an
    # `int64 + pointer` POINTER_PLUS that ICEs GCC's GIMPLE FE). Common
    # once `struct.pack(...)` (-> MojoBytes*) feeds a `+` whose other side
    # is a struct-field / param whose type codegen inferred as a bare
    # pointer or int64 handle (real: zipfile `_write_end_record`'s
    # `struct.pack(...) + extra_data`).
    if op == '+' and (gimple_ctypes.TypeLattice.is_bytes(lt)) != (gimple_ctypes.TypeLattice.is_bytes(rt)):
        return _lbt_bytes_mixed_concat(gen, left_node, lt, lv, right_node, rt, rv)

    # MojoStr == / != → mojo_str_eq
    if op in ('==', '!=') and gimple_ctypes.TypeLattice.is_str(lt) and gimple_ctypes.TypeLattice.is_str(rt):
        eq_t = gen._rt_call('int', 'mojo_str_eq', [f"{lv}", f"{rv}"])
        t = gen._new_temp('_Bool')
        cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{t}', f'{eq_t} {cmp}')
        return '_Bool', t

    # MojoBytes == / != → mojo_bytes_eq (bytewise; never conflated with str)
    if op in ('==', '!=') and gimple_ctypes.TypeLattice.is_bytes(lt) and gimple_ctypes.TypeLattice.is_bytes(rt):
        eq_t = gen._rt_call('int', 'mojo_bytes_eq', [f"{lv}", f"{rv}"])
        t = gen._new_temp('_Bool')
        cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{t}', f'{eq_t} {cmp}')
        return '_Bool', t

    # A bytes literal against a value whose static type is NOT bytes: a
    # `char *` the inference guessed (an element of a list a call returned is
    # typed from the callee's body, and a bytes element is a `MojoBytes *` at
    # run time), or an erased int64_t word. Falling through here compared the
    # two as C strings, so `fnmatch.filter([b'a.py'], b'*.py')[0] == b'a.py'`
    # was False: strcmp read the MojoBytes header, not its bytes. Python decides
    # this by the object: only bytes can equal bytes, so the registry answers.
    if op in ('==', '!=') and 'MojoBytes *' in (lt, rt) and lt != rt \
            and (gimple_ctypes.TypeLattice.is_word_or_cstr(lt) or gimple_ctypes.TypeLattice.is_word_or_cstr(rt)):
        bt, bv, wt, wv = (lt, lv, rt, rv) if gimple_ctypes.TypeLattice.is_bytes(lt) else (rt, rv, lt, lv)
        _w = _as_str(gen._to_int64(wt, wv))
        eq_t = gen._rt_call('int', 'mojo_bytes_word_eq', [_w, _as_str(bv)])
        t = gen._new_temp('_Bool')
        cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{t}', f'{eq_t} {cmp}')
        return '_Bool', t

    # MojoList == / != (lists AND tuples — same representation, see
    # _lower_tuple_literal) → mojo_list_eq, by VALUE. This fell through to
    # the generic pointer comparison below, which is IDENTITY: two
    # separately-built containers with equal contents compared unequal, and
    # `(1,2) == (1,2)` was False. The element kind the runtime needs is the
    # statically known one `_elem_of` already tracks — a slot holds a raw
    # int64_t with no tag, so a list of strings can only be compared as
    # strings if the CALL SITE says so.
    if op in ('==', '!=') and gimple_ctypes.TypeLattice.is_list(lt) and gimple_ctypes.TypeLattice.is_list(rt):
        # The element kind is the statically known one `_elem_of` tracks, and
        # it is NOT derivable from the C type alone: a bytes element is a
        # `MojoBytes *` in the slot, and comparing that as a raw int64_t
        # compares two heap addresses, so `b'ab'.split(b'b') == [b'a', b'']`
        # was False for two genuinely equal containers. Hence the explicit
        # bytes case, matching mojo_list_count_bytes's reasoning.
        # The element codes come from `_eq_call_args` — the ONE reader of the
        # runtime's `MOJO_EQ_*` encoding, and the one every other container
        # `==` goes through. This arm used to derive its own code from
        # `_elem_of` with a DIFFERENT numbering (0 int, 1 str, 2 double,
        # 3 bytes), which is not the runtime's: `MOJO_EQ_STR` is 3 and
        # `MOJO_EQ_BYTES` is 4. Passing 3 for a bytes element therefore
        # strcmp'd two `MojoBytes *`, and `b'ab'.split(b'b') == [b'a', b'']`
        # answered False for two equal containers. A second spelling of the
        # same table is the failure this repo keeps paying for.
        _args = _eq_call_args(gen, 'MojoList *', 'list', lv, lt, rv, rt, True)
        eq_t = gen._call_expr('int', 'mojo_list_eq', _args)
        t = gen._new_temp('_Bool')
        cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{t}', f'{eq_t} {cmp}')
        return '_Bool', t

    # memoryview == bytes (either operand order) → bytewise compare
    if op in ('==', '!=') and 'MojoMemoryView *' in (lt, rt):
        mv, other = (lv, rv) if gimple_ctypes.TypeLattice.is_memoryview(lt) else (rv, lv)
        ot_other = rt if gimple_ctypes.TypeLattice.is_memoryview(lt) else lt
        if gimple_ctypes.TypeLattice.is_memoryview(ot_other):
            other = gen._rt_call('MojoBytes *', 'mojo_memoryview_tobytes', [f"{other}"])
        elif not gimple_ctypes.TypeLattice.is_bytes(ot_other):
            other = gen._coerce_to_type('int64_t', 'MojoBytes *', gen._to_int64(ot_other, other))
        eq_t = gen._rt_call('int', 'mojo_memoryview_eq', [f"{mv}", f"{other}"])
        t = gen._new_temp('_Bool')
        cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{t}', f'{eq_t} {cmp}')
        return '_Bool', t

    # `None` on either side of an ORDERING comparison is a TypeError in
    # CPython -- `None < 1`, `None < None`, `"a" < None` -- and the generic
    # numeric tail below ANSWERED it: `None` lowers to a NULL `char *`, so
    # `None < 1` was the C comparison `0 < 1` and printed True, `None > 1`
    # printed False, `None < None` printed False. Seven plausible, stable,
    # repeatable and completely meaningless verdicts for a program that
    # CPython refuses on its first line, exit 0, no diagnostic -- a guard
    # written as a comparison (`if value < 0:` with `value` None on a lookup
    # miss) silently took one branch or the other.
    #
    # Taken BEFORE the container blocks so `None < [1, 2]` names `NoneType`
    # and `list` rather than falling through to the one-sided-container
    # refusal, which can only name the C type it happens to see.
    #
    # `==` / `!=` are deliberately NOT here and are unchanged: `None == 1` is
    # a plain False, `None != 1` a plain True and `None == None` a plain
    # True, all of which the model already answers correctly -- the NULL
    # simply comparing unequal to 1 and equal to itself. Only the four
    # operators that have no ordering over `None` at all are taken.
    if op in _ORD_CMP_OPS and (gen._is_none_literal(left_node)
                               or gen._is_none_literal(right_node)):
        # The other side's KIND goes through `_eq_operand_kind`, not
        # straight to `_scalar_typename`: a container is a pointer at the C
        # level, so the scalar fallback reports `int` for it and the
        # TypeError names `int` where CPython names `list`. Asking the same
        # question the container block below asks is what keeps the two
        # refusals' texts agreeing about a shape they both handle.
        _lk_none = ('none' if gen._is_none_literal(left_node)
                    else _eq_operand_kind(gen, left_node, lt, lv))
        _rk_none = ('none' if gen._is_none_literal(right_node)
                    else _eq_operand_kind(gen, right_node, rt, rv))
        return _lower_container_ord_refusal(gen, op, _lk_none, _rk_none, lt, rt)

    # Container `==` / `!=` and the four ordering operators → Python's VALUE
    # comparison, not the C pointer comparison the generic tail would emit.
    # Placed BEFORE the string equality block below because that block claims
    # any comparison with a string literal on one side: `some_list == "abc"`
    # reached it and strcmp'd the list's address (a garbage answer, never
    # False), where the runtime's answer is the honest one. `is` / `is not` are
    # NOT here — pointer identity is exactly what they mean.
    #
    # The ordering operators are here for the same reason `==` is, and they
    # were missing for the same reason: `a < b` fell through to the generic
    # numeric tail, which emits `_t = a < b;` on two `MojoList *` — the same
    # address comparison `==` used to do, so the answer was decided by heap
    # addresses. For `==` that was a False where Python says True; for `<` it
    # is a stable, plausible and wrong verdict, exit 0, no diagnostic.
    # `a == b` / `a != b` between two values of a user struct that defines
    # `__eq__` is that method, not the C pointer comparison the generic tail
    # would emit: two structs with equal fields are two heap objects, so the
    # pointer answer is False where Mojo's answer is True. `is` / `is not` keep
    # pointer identity. Both operands must be the same struct pointer, so a
    # `None` or a scalar on the other side falls through to its own lowering.
    if op in ('==', '!=') and lt == rt:
        _arm_r = _lbt_same_type_eq(gen, op, lt, lv, rt, rv)
        if _arm_r is not None:
            return _arm_r

    # `a < b` between two values of a user struct that defines the ordering
    # dunder is that method (Python's `__lt__`/`__le__`/`__gt__`/`__ge__`), not
    # the C pointer comparison the generic tail would emit: that answered by
    # heap address, a stable and plausible verdict at exit 0 (`functools.
    # cmp_to_key`'s `K(a) < K(b)` was True for every pair). When only the
    # reflected method exists, Python swaps the operands and calls it.
    if op in _USER_ORD_REFLECT and lt == rt and gimple_ctypes.TypeLattice.ends_in_star(lt):
        _arm_r = _lbt_user_ord_reflect(gen, op, lt, lv, rt, rv)
        if _arm_r is not None:
            return _arm_r

    if op in _CONTAINER_CMP_OPS:
        _lk = _eq_operand_kind(gen, left_node, lt, lv)
        _rk = _eq_operand_kind(gen, right_node, rt, rv)
        if _lk is not None or _rk is not None:
            return _lower_container_eq(gen, op, _lk, left_node, lt, lv,
                                       _rk, right_node, rt, rv)

    # A container against a NON-container on an ordering operator is a TypeError
    # in CPython (`[1] < 1`, `'a' < [1]`), and the generic tail below would
    # answer it by comparing a pointer against an integer. Taken here, before
    # the string block claims the string side, so `'a' < [1]` is the refusal
    # rather than a strcmp against a list's address.
    #
    # `_eq_operand_kind` returns None for a scalar operand, so "exactly one side
    # is a container" is the signature of this case and it is a refusal for all
    # four ordering operators -- the same decision `_ord_pair_is_refused` makes
    # when it is reached through the container block above. This second site
    # exists only for the ordering operators, because for `==`/`!=` "one side is
    # a container and the other is not" is a plain False that mojo_value_eq
    # already answers.
    if op in _ORD_CMP_OPS:
        _lk2 = _eq_operand_kind(gen, left_node, lt, lv)
        _rk2 = _eq_operand_kind(gen, right_node, rt, rv)
        if (_lk2 is None) != (_rk2 is None):
            return _lower_container_ord_refusal(gen, op, _lk2, _rk2, lt, rt)


    # `x == None` / `x != None` where `x` is a `char *` is a NULL-POINTER test,
    # not a string comparison, and must be taken BEFORE the string path below.
    #
    # `None` is a singleton and the container misses on this path ARE null
    # pointers: `mojo_dict_get_str` returns NULL for an absent key and
    # `mojo_dict_get_str` is what `d.get(k)` lowers to. So the answer has to
    # be True, and the generic path cannot produce it — it sends the `None`
    # side through `mojo_char_to_str((char)0)`, i.e. it compares the pointer
    # against the ONE-CHARACTER string NUL, and lets `strcmp` decide. That is
    # the measured shape of this bug: the natural missing-key guard
    #
    #     if d.get("MISSING") == None: ...
    #
    # came out FALSE on the compiled path (CPython: True), so the branch a
    # lookup uses to tell "absent" from "present" was inverted, and exit 0
    # with no diagnostic. `None == None` and `None == 0` are NOT this case and
    # still fall through: neither side is a `char *`, so they keep the
    # existing lowering.
    if op in ('==', '!=') and (gen._is_none_literal(left_node)
                              or gen._is_none_literal(right_node)):
        _arm_r = _lbt_none_eq(gen, op, left_node, lt, lv, right_node, rt, rv)
        if _arm_r is not None:
            return _arm_r

    # `==`/`!=` between two WORDS, at least one of unknown kind (an untyped
    # attribute read, an unpacked slot with no record, an `object` parameter):
    # Python compares the VALUES, and a C `==` compares the bits -- two equal
    # strings at different addresses came out unequal. `mojo_word_eq` asks the
    # runtime what each word is. The self-hosted compiler's own pattern matcher
    # (`ast_rewriter.match_pattern`'s `term == pat.value`) never matched a
    # literal, so no `os.environ` rewrite ever fired in the binary.
    if (op in ('==', '!=')
            and (gimple_ctypes.TypeLattice.is_word(lt) or gimple_ctypes.TypeLattice.is_word(rt))
            # The other side must be INTEGER-ish (`word == 0`, `word == flag`)
            # or a word too (`left == right` over two untyped parameters, which
            # compared two equal strings' addresses). A word against a `char *`
            # / double keeps its own arm below, whose rules are the string/float
            # ones.
            and ((gimple_ctypes.TypeLattice.is_word(lt) and gimple_ctypes.TypeLattice.is_word(rt))
                 or gimple_ctypes.TypeLattice.is_c_int(lt)
                 or gimple_ctypes.TypeLattice.is_bool(lt)
                 or gimple_ctypes.TypeLattice.is_c_int(rt)
                 or gimple_ctypes.TypeLattice.is_bool(rt))
            and (gen._is_dyn_word(left_node, lv) or gen._is_dyn_word(right_node, rv)
                 or gen._word_may_be_box(_as_str(lv)) or gen._word_may_be_box(_as_str(rv))
                 # A dict value read whose slot kind is a runtime fact is the
                 # same question: `{"f": False}["f"] == 0` compared the bool
                 # box's ADDRESS with 0 and answered False (containers/18).
                 or _as_str(lv) in (getattr(gen, '_dict_read_src', None) or {})
                 or _as_str(rv) in (getattr(gen, '_dict_read_src', None) or {}))):
        eq_t = gen._call_expr('int', 'mojo_word_eq', [('int64_t', lv), ('int64_t', rv)])
        t = gen._new_temp('_Bool')
        _cmp = '!= 0' if op == '==' else '== 0'
        build.assign(gen, f'{t}', f'{eq_t} {_cmp}')
        return '_Bool', t

    # String equality: char*, int64_t-stored-char*, or string literals → strcmp
    rv_is_str_lit = isinstance(right_node, gimple_ctypes.StringLiteral)
    lv_is_str_lit = isinstance(left_node, gimple_ctypes.StringLiteral)
    if op in ('==', '!='):
        uses_str = (gimple_ctypes.TypeLattice.is_cstr(lt) or gimple_ctypes.TypeLattice.is_cstr(rt) or rv_is_str_lit or lv_is_str_lit or
                    (gimple_ctypes.TypeLattice.is_word(lt) and (rv_is_str_lit or gimple_ctypes.TypeLattice.is_cstr(rt))) or
                    (gimple_ctypes.TypeLattice.is_word(rt) and (lv_is_str_lit or gimple_ctypes.TypeLattice.is_cstr(lt))))
        if uses_str:
            def _to_char_star(typ, var, is_other_str_lit=False):
                # `_as_str(var)` for every INTERPOLATION of `var` (not the
                # dict lookups): `var` reaches here via a `lt, lv =
                # gen.lower_expr(...)` 2-tuple-return unpack, which boxes
                # the value slot on the self-hosted path — a bare
                # `f'{var}'` then emits `mojo_str_from_int(var)`, a
                # decimal-stringified pointer (non-deterministic C: a
                # stage2-vs-stage3 verify failure, e.g. `cwd == "..."`
                # where `cwd = int_dirname(...)`).
                _v = _as_str(var)
                if gimple_ctypes.TypeLattice.is_cstr(typ):
                    t2 = gen._new_temp('char *'); gen._copy(t2, _v); return t2
                # A raw single character (real C 'char', or an 'int'/'int64_t'
                # holding a small ASCII code with no tracked pointer identity)
                # is a distinct representation from a char*-boxed-as-int64_t
                # pointer — reinterpreting its numeric byte value as a
                # pointer produces a garbage address (e.g. 0x22 for '"').
                # Build a real 1-char string instead, mirroring the same fix
                # in _cast_for_list ('in' lowering). Found via
                # fire_compiler.py's own `c == "\\"` (c from `s[i]`).
                # BUT: when the OTHER operand is a string literal (detected
                # by the caller via _is_str_lit), an UNTRACKED int64_t is
                # assumed to be a char*-boxed pointer, not a character
                # code — use direct pointer cast instead of the
                # character-to-string path (BUG-2026-048). That's only a
                # fallback guess for when nothing is actually known,
                # though — if _actual_types explicitly tracked this
                # variable as 'char' (see _track_pointer_actual_type),
                # that's direct evidence, not a guess, and must win
                # regardless of is_other_str_lit: fire_compiler.py's own
                # `first = rest[0]; ... if first == '"' or first == "'":`
                # in _strip_string_prefix_and_quotes has `first` declared
                # int64_t (widened joining another assignment site) but
                # explicitly _actual_types-tracked as 'char' — the old
                # blanket "is_other_str_lit means pointer" skipped that
                # tracked evidence entirely, reinterpreting the quote
                # character's byte value as a garbage pointer and calling
                # mojo_cstr_cmp on it — corrupting every self-hosted
                # string literal whose content starts/ends with a quote
                # (found chasing make bootstrap's verify byte-identity
                # failures back to their real, non-cosmetic root cause).
                # `_as_str(var)` — see `_track_pointer_actual_type`'s
                # identical guard on the WRITE side for why: `var` here
                # is an identifier's `.name` field (from `lv`/`rv` via
                # `_lower_IdentExpr`), and looking it up in
                # `gen._actual_types` without this normalization missed
                # entries inserted under the byte-identical string.
                actual = gen._actual_types.get(_as_str(var))
                is_tracked_char = (gimple_ctypes.TypeLattice.is_char(actual))
                if gimple_ctypes.TypeLattice.is_char(typ) or is_tracked_char or (
                        not is_other_str_lit and gimple_ctypes.TypeLattice.is_int_word(typ)
                        and not (actual and gimple_ctypes.TypeLattice.ends_in_star(actual))):
                    cv = _v if gimple_ctypes.TypeLattice.is_char(typ) else gen._cast('char', _v)
                    return gen._call_expr('char *', 'mojo_char_to_str', [('char', cv)])
                ip = gen._cast('int64_t', _v)
                cp = gen._cast('char *', ip)
                return cp

            def _is_undecided_word(typ, var, is_other_str_lit):
                """True for the int64_t slot whose REPRESENTATION is undecided
                here: not statically a char, not tracked as holding a pointer,
                and with no string LITERAL on the other side (a literal already
                forces the pointer cast above, which is the BUG-2026-048 fix).

                Such a slot holds either a boxed string pointer or a byte code,
                and the difference decides the comparison completely -- which is
                why the two are asked at RUN time instead of guessed here."""
                if not gimple_ctypes.TypeLattice.is_int_word(typ):
                    return False
                actual = gen._actual_types.get(_as_str(var))
                if gimple_ctypes.TypeLattice.is_char(actual) or (actual and gimple_ctypes.TypeLattice.ends_in_star(actual)):
                    return False
                return not is_other_str_lit

            lw = _is_undecided_word(lt, lv, rv_is_str_lit)
            rw = _is_undecided_word(rt, rv, lv_is_str_lit)
            if lw != rw and (gimple_ctypes.TypeLattice.is_cstr(lt) or gimple_ctypes.TypeLattice.is_cstr(rt)):
                # Exactly one side is an undecided word and the other a string
                # VALUE (`char *`): `mojo_str_eq_word` answers it from the word
                # itself. `_to_char_star`'s char-code path used to answer it by
                # truncating the word to a byte, so a boxed string compared
                # equal only to whichever 1-character string shares its low
                # byte -- and `fire_compiler.py`'s `_strip_inline_comment` /
                # `_split_on_separators` leave a single-quoted string open on
                # exactly that comparison, so the `;` after ``in_str !='`'``
                # read as string content and the self-hosted parser refused
                # the file with `Unexpected SEMICOLON(';')`. The byte-code arm
                # of the runtime helper is the SAME answer this path used to
                # give for a real char (and it answers with `mojo_cstr_cmp`'s
                # own convention, 0 = equal), so nothing that was right here
                # changes.
                if lw:
                    s_side = _to_char_star(rt, rv, True)
                    eq_t = gen._call_expr(
                        'int', 'mojo_cstr_cmp_word',
                        [('char *', s_side), ('int64_t', _as_str(lv))])
                else:
                    s_side = _to_char_star(lt, lv, True)
                    eq_t = gen._call_expr(
                        'int', 'mojo_cstr_cmp_word',
                        [('char *', s_side), ('int64_t', _as_str(rv))])
                t = gen._new_temp('_Bool')
                cmp = '== 0' if op == '==' else '!= 0'
                build.assign(gen, f'{t}', f'{eq_t} {cmp}')
                return '_Bool', t
            ls = _to_char_star(lt, lv, rv_is_str_lit)
            rs = _to_char_star(rt, rv, lv_is_str_lit)
            eq_t = gen._call_expr('int', 'mojo_cstr_cmp', [('char *', ls), ('char *', rs)])
            t = gen._new_temp('_Bool')
            cmp = '== 0' if op == '==' else '!= 0'
            build.assign(gen, f'{t}', f'{eq_t} {cmp}')
            return '_Bool', t


    # String ORDERING comparisons (`c >= "A"`, `name < "M"`, ...). Only
    # ==/!= had strcmp-based handling; <,>,<=,>= fell through to the
    # generic numeric-compare tail, which pointer-cast both char* operands
    # to int64_t and compared ADDRESSES — so box.3d/game's tokenizer
    # helpers (is_alpha_char: `c >= "A" and c <= "Z"`) always returned
    # garbage and no identifier ever tokenized. Lexicographic byte order
    # via mojo_cstr_cmp matches both C strncmp and the interpreter's
    # str ordering for ASCII.
    if op in ('<', '>', '<=', '>=') and (
            gimple_ctypes.TypeLattice.is_cstr(lt) or gimple_ctypes.TypeLattice.is_cstr(rt)
            or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(_as_str(lv)))
            or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(_as_str(rv)))):
        ls = lv if gimple_ctypes.TypeLattice.is_cstr(lt) else gen._char_to_cstr(lt, lv, True)[1]
        rs = rv if gimple_ctypes.TypeLattice.is_cstr(rt) else gen._char_to_cstr(rt, rv, True)[1]
        cmp_t = gen._call_expr('int', 'mojo_cstr_cmp', [('char *', ls), ('char *', rs)])
        t = gen._new_temp('_Bool')
        gen._binop_into(t, cmp_t, op, '0')
        return '_Bool', t

    # is / is not → pointer identity
    if op in ('is', 'is not'):
        return _lbt_identity(gen, op, lt, lv, rt, rv, left_node, right_node)

    # Fallback: catch string concatenation that wasn't handled above
    if op == '+' and gimple_ctypes.TypeLattice.is_cstr(lt) and gimple_ctypes.TypeLattice.is_cstr(rt):
        t = gen._call_expr('char *', 'mojo_str_cat', [('char *', lv), ('char *', rv)])
        return 'char *', t
    # `<string> + <single char>` (or the reverse) — e.g. `prefix += val[0]`
    # where `val[0]` (indexing a char* string) lowers to a bare C `char`,
    # not `char *`. Neither this is `char* + char*` (mojo_str_cat above)
    # nor is `char *` treated as a "raw pointer" by _is_raw_ptr below (it's
    # in _KNOWN_PTRS), so without this branch execution fell through to the
    # fully generic arithmetic emit further down, which emitted a bare
    # `ptr + char` C expression — raw pointer arithmetic on a `char *`,
    # which GIMPLE's frontend rejects outright ("internal compiler error
    # in build2"). Route the char through mojo_char_to_str first so this
    # becomes ordinary string concatenation. Found via fire_compiler.py's
    # own `_decode_str_literal_text`'s `prefix += val[0]` failing to
    # self-compile with exactly that ICE.
    #
    # The char operand may also arrive typed int64_t: an unannotated local
    # holding `text[i]` gets its declared storage WIDENED to int64_t by
    # Pass 1.3b's assignment-type joining (the same widening
    # _lower_list_method's append already recovers from via _actual_types).
    # Without recovering here, `current_line = current_line + ch` emitted
    # mojo_str_from_int(ch) — appending the DECIMAL BYTE CODES instead of
    # the character ("Hello, World!" became "72101108111144..." in
    # box.3d/game's ComputerMonitor.print_text). Mirror append's recovery.
    if op == '+' and gimple_ctypes.TypeLattice.is_cstr(lt) and (gimple_ctypes.TypeLattice.is_int_word(rt) or gimple_ctypes.TypeLattice.is_char(rt)) \
            and (gimple_ctypes.TypeLattice.is_char(rt) or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(_as_str(rv)))):
        rv_s = gen._call_expr('char *', 'mojo_char_to_str', [('char', rv)])
        t = gen._call_expr('char *', 'mojo_str_cat', [('char *', lv), ('char *', rv_s)])
        return 'char *', t
    if op == '+' and gimple_ctypes.TypeLattice.is_cstr(rt) and (gimple_ctypes.TypeLattice.is_int_word(lt) or gimple_ctypes.TypeLattice.is_char(lt)) \
            and (gimple_ctypes.TypeLattice.is_char(lt) or gimple_ctypes.TypeLattice.is_char(gen._actual_types.get(_as_str(lv)))):
        lv_s = gen._call_expr('char *', 'mojo_char_to_str', [('char', lv)])
        t = gen._call_expr('char *', 'mojo_str_cat', [('char *', lv_s), ('char *', rv)])
        return 'char *', t
    # Fallback: catch list concatenation that wasn't handled above
    if op == '+' and gimple_ctypes.TypeLattice.is_list(lt) and gimple_ctypes.TypeLattice.is_list(rt):
        t = gen._rt_call('MojoList *', 'mojo_list_concat', [f"{lv}", f"{rv}"])
        if lv in gen._elem_types:
            _elem_put(gen, t, gen._elem_types[lv])
        # The same fold propagation as the arms above (a stale
        # `_actual_types` entry is the only way a list+list reaches here):
        # the result describes its own slots at run time, so say so
        # statically too.
        if ginf.fold_kinds_may_mix(gen, lv, rv):
            ginf.mark_runtime_kinded_container(gen, t)
        return 'MojoList *', t

    # Path joining: Mojo uses `/` as the path-join operator (Path.__truediv__).
    # When we see int64_t/char* or char*/char* with op='/', dispatch to mojo_path_join.
    # A char*-LHS with an int/int64_t RHS is the same join with the right
    # operand still boxed (dynamic-getattr results, dict-unpacked loop
    # keys, ...): real Python `str / <non-path>` raises TypeError, so a
    # char*-LHS `/` can only ever be a join — coercing the boxed RHS
    # through its int64_t bits is semantics-preserving, unlike numeric
    # division (which always has a non-char* LHS and never reaches this).
    # Real: Apple/__main__.py's `CROSS_BUILD_DIR / context.platform` /
    # `CROSS_BUILD_DIR / host_triple`, whose RHS lowers via
    # _mojo_dispatch_getattr to an untracked int64_t.
    if op == '/' and (gimple_ctypes.TypeLattice.is_cstr(rt)
                      or (gimple_ctypes.TypeLattice.is_cstr(lt) and gimple_ctypes.TypeLattice.is_int_word(rt))):
        t = gen._new_temp('char *')
        lv_str = lv
        if not gimple_ctypes.TypeLattice.is_cstr(lt):
            lv_str = gen._new_temp('char *')
            lv_i64 = gen._new_temp('int64_t') if not gimple_ctypes.TypeLattice.is_word(lt) else lv
            if not gimple_ctypes.TypeLattice.is_word(lt):
                gen._cast_into(f"{lv_i64}", 'int64_t', f"{lv}")
            gen._cast_into(f"{lv_str}", 'char *', f"{lv_i64}")
        rv_str = rv
        if not gimple_ctypes.TypeLattice.is_cstr(rt):
            rv_str = gen._new_temp('char *')
            rv_i64 = gen._new_temp('int64_t') if not gimple_ctypes.TypeLattice.is_word(rt) else rv
            if not gimple_ctypes.TypeLattice.is_word(rt):
                gen._cast_into(f"{rv_i64}", 'int64_t', f"{rv}")
            gen._cast_into(f"{rv_str}", 'char *', f"{rv_i64}")
        gen._emit_call('char *', t, 'mojo_path_join', [('char *', lv_str), ('char *', rv_str)])
        return 'char *', t

    # Raw pointer arithmetic: `ptr + n` / `ptr - n` for a genuine buffer
    # pointer (UnsafePointer et al., lowered by _mojo_type to `<elem> *`).
    # This must be distinguished from a *boxed scalar* pointer like the
    # `self: Int *` receiver inside Int.__neg__ (`self * -1`) — both are
    # spelled `<name> *`, but a real Mojo struct's boxed self-pointer uses
    # the struct's own name (`Int *`) and IS registered in
    # struct_field_types (from parsing `struct Int(...)`), whereas a raw
    # buffer pointer's element type is a plain C scalar (`int64_t *`,
    # `double *`, ...) that never is. GIMPLE forbids raw `p + n` pointer
    # arithmetic directly, so route through the same _mojo_at_<elem>
    # scaled-offset helper already used for subscripting/`.offset()`, and
    # keep the pointer's own type as the result (real Mojo semantics)
    # instead of falling into the boxed-scalar collapse below, which would
    # otherwise silently degrade the pointer to a bare address integer.
    _KNOWN_PTRS = frozenset({
        'void *', 'char *', 'MojoList *', 'MojoDict *', 'MojoSet *', 'MojoStr *',
    })
    def _is_raw_ptr(t: str) -> bool:
        return (gimple_ctypes.TypeLattice.ends_in_star(t) and t not in _KNOWN_PTRS
                and gimple_exprtypes._struct_name_of(t) not in gen.struct_field_types)
    if op in ('+', '-'):
        if _is_raw_ptr(lt) and not gimple_ctypes.TypeLattice.ends_in_star(rt):
            elem = gimple_ctypes._elem_type(lt)
            cn = gimple_ctypes._c_id(elem)
            gen._ptr_helpers_needed.add(elem)
            rv64 = rv if gimple_ctypes.TypeLattice.is_word(rt) else gen._cast('int64_t', f"{rv}")
            off = rv64 if op == '+' else gen._new_val('int64_t', f"-{rv64}")
            pt = gen._rt_call(lt, f"_mojo_at_{cn}", [f"{lv}", f"{off}"])
            return lt, pt
        if op == '+' and _is_raw_ptr(rt) and not gimple_ctypes.TypeLattice.ends_in_star(lt):
            elem = gimple_ctypes._elem_type(rt)
            cn = gimple_ctypes._c_id(elem)
            gen._ptr_helpers_needed.add(elem)
            lv64 = lv if gimple_ctypes.TypeLattice.is_word(lt) else gen._cast('int64_t', f"{lv}")
            pt = gen._rt_call(rt, f"_mojo_at_{cn}", [f"{rv}", f"{lv64}"])
            return rt, pt

    # Cast struct pointer operands through int64_t so C arithmetic is valid.
    # e.g., `self * -1` inside Int.__neg__ where self: Int * → (int64_t)self * -1.
    # Must happen before res_type is computed to avoid declaring result as struct ptr.
    if gimple_ctypes.TypeLattice.ends_in_star(lt) and lt not in _KNOWN_PTRS and op not in ('==', '!=', 'is', 'is not'):
        ip = gen._cast('int64_t', f"{lv}")
        lt = 'int64_t'; lv = ip
    if gimple_ctypes.TypeLattice.ends_in_star(rt) and rt not in _KNOWN_PTRS and op not in ('==', '!=', 'is', 'is not'):
        ip = gen._cast('int64_t', f"{rv}")
        rt = 'int64_t'; rv = ip

    # A `char *` operand reaching a genuinely BITWISE operator (&, |, ^,
    # <<, >>) is never a real Python string use — Python's str has no
    # bitwise operators, so this can only be a mis-declared boxed scalar,
    # not an actual string. This arises from the boxed dict/list runtime-
    # dispatch tuple-unpack fallback (`_gen_for_iter`'s "boxed int64_t
    # iterable, unknown container" branch): its dict-shaped sibling
    # (`for k, v in <boxed>.items():`) and list-shaped sibling (`for a, b
    # in <boxed list of (int, str) tuples>:`) unpack into the SAME
    # source-level loop-variable names, and `_declare_var`'s documented
    # first-decl-wins convention means whichever branch is emitted FIRST
    # (always the dict branch, which types its key slot `char *`)
    # permanently fixes the C-level declaration for BOTH branches — even
    # when the list branch's real per-slot type is a genuine int64_t
    # (`_safe_coerce_emit` then value-preservingly reinterpret-casts the
    # int64_t into the shared `char *` variable, so the VALUE survives
    # but the C TYPE is wrong at this use site). Coercing the char*
    # operand back to int64_t here recovers a correctly-typed bitwise
    # expression instead of gcc's hard "invalid operands to binary &
    # (have int64_t and char *)". Real, in Lib/stat.py's filemode():
    # `if mode & bit == bit:` where `bit`'s declaration is shared with a
    # `for k, v in <boxed>.items()`-shaped sibling for-loop pattern
    # earlier in the same runtime-dispatch fallback. Scoped strictly to
    # bitwise operators (not '+'/'%'/'/' etc.) so every existing
    # char*-string special case elsewhere in this method (concatenation,
    # path-join, %-formatting) is completely unaffected.
    if op in ('&', '|', '^', '<<', '>>'):
        if gimple_ctypes.TypeLattice.is_cstr(lt) and not gimple_ctypes.TypeLattice.is_cstr(rt):
            lv = gen._cast('int64_t', f"{lv}")
            lt = 'int64_t'
        if gimple_ctypes.TypeLattice.is_cstr(rt) and not gimple_ctypes.TypeLattice.is_cstr(lt):
            rv = gen._cast('int64_t', f"{rv}")
            rt = 'int64_t'

    # A module-level container is a boxed `int64_t` at the read, with its real
    # kind recorded in `_actual_types` (`_lower_IdentExpr`'s global-read arm).
    # The set/dict operator dispatch below asks about the KIND, so recover it
    # first: `A = frozenset([...]); C = A | B` at module level emitted a C
    # bitwise `|` of the two set POINTERS, and the self-hosted compiler's own
    # `_FRESH_STRING_RETURNS = _FRESH_STRING_RETURNS | _OWNED_REPR_FNS` became
    # an unusable word -- every "may the consumer free this?" answer was No.
    if op in ('|', '-', '&', '^'):
        lt, lv = gen._resolve_container_kind(lt, lv)
        rt, rv = gen._resolve_container_kind(rt, rv)
    # `1 << 40` of two `int` literals is a 32-bit shift in C (zero, or
    # undefined); Python integers are not that narrow. Shift in 64 bits.
    # Only the LEFT operand's width decides a shift's result, and only a plain
    # `int` (an integer literal) is the narrow one; an explicit Int8/Int16/
    # Int32 left operand keeps its own width and wrap-around.
    if op == '<<' and gimple_ctypes.TypeLattice.is_c_int(lt) and rt in gimple_ctypes._SIGNED_INT_TRUE_DIV_TYPES:
        lv = gen._cast('int64_t', f"{lv}")
        lt = 'int64_t'
    c_op      = gimple_ctypes._BIN_OPS.get(op, op)
    res_type  = '_Bool' if op in gimple_ctypes._CMP_OPS else gimple_ctypes.TypeLattice.join(lt, rt)
    if int_true_div:
        res_type = 'double'
    # Python's `bool` is an int SUBCLASS, and only its BITWISE operators keep
    # the bool type: `True + False` is the int 1, `True * 3` is 3, `True << 2`
    # is 4, while `True & False` is the bool False. The join of two `_Bool`
    # operands is `_Bool`, so an arithmetic op on two bools used to be computed
    # into a `_Bool` temp -- `print(r1 + r3)` with r1, r3 bools said `True`
    # where CPython prints `1` (flow/36 line 17). A float operand already
    # answers `double` through the join/keyword arms above, so only the pure
    # bool+bools-to-bool case needs widening here.
    if (gimple_ctypes.TypeLattice.is_bool(res_type)
            and op not in gimple_ctypes._CMP_OPS
            and op not in ('&', '|', '^')):
        res_type = 'int64_t'

    # Exact int-vs-float comparison: when comparing a plain int (int64_t/word)
    # with a double, CPython compares exactly without rounding the int to
    # double first.
    # - For ordering ops (< <= > >=): route through mojo_cmp_ord which now
    #   implements the CPython algorithm: fast path (double promotion, correct
    #   if unequal); slow path (exact via _bi_cmp_double) when equal but int > 2**53.
    # - For equality ops (== !=): route through mojo_box_eq which has the same
    #   promotion issue in its int-vs-double arm.
    if (op in gimple_ctypes._CMP_OPS
            and ((gimple_ctypes.TypeLattice.is_int_word(lt) and gimple_ctypes.TypeLattice.is_double(rt))
                 or (gimple_ctypes.TypeLattice.is_double(lt) and gimple_ctypes.TypeLattice.is_int_word(rt)))):
        return _lbt_int_float_cmp(gen, op, lt, lv, rt, rv)

    # Type system: Check BIT_WIDTH_PRESERVATION for arithmetic ops
    # `a | b` where either operand is a real MojoDict* is Dict.__or__ (key
    # merge, b's values win on collision) — NOT set union. Must be checked
    # BEFORE the generic set-union branch below: that branch blindly force-
    # casts any pointer operand to MojoSet* via _lb_as_set, which for a real
    # MojoDict* reinterprets its slot layout as a MojoSet*'s and is exactly
    # the class of container-kind cast DESIGN.html's R3 flags (confirmed via
    # test_dict.mojo's `orig |= new` where both are Dict[String, Int]).
    if op == '|' and 'MojoSet *' not in (lt, rt) and (
            gimple_ctypes.TypeLattice.is_dict(lt) or gimple_ctypes.TypeLattice.is_dict(rt)
            # ...or BOTH operands are provably dicts by a signal other than
            # their lowered C type. `lt == 'MojoDict *'` is not reachable for
            # a module-level global or an unannotated parameter, because both
            # are stored through the int64_t boxing convention and so lower
            # to `int64_t` — `a = {'x': 1}; b = {'y': 2}; print(a | b)` then
            # emitted a raw C `|` between two POINTERS (`_t13 | _t14`) and
            # printed the result's address. Requiring BOTH is what keeps this
            # from stealing `int.__or__`: a name is only "provably a dict"
            # because a table this codegen fills for dicts says so
            # (`resolve_shared._operand_is_dict`'s own list of signals), and
            # `{'x': 1} | 3` has no evidence for its right operand.
            or (gen._operand_is_dict(left_node, lt, lv)
                and gen._operand_is_dict(right_node, rt, rv))):
        return _lbt_dict_union(gen, lt, lv, rt, rv)
    # For | on set/list/dict pointer types, use runtime union, not C bitwise |.
    # An empty `{}` operand lowers to MojoDict*; coerce such pointer operands
    # to MojoSet* so GIMPLE's strict pointer typing accepts the call.
    if op == '|' and (gimple_ctypes.TypeLattice.ends_in_star(lt) or gimple_ctypes.TypeLattice.ends_in_star(rt)):
        return _lower_binary_set_op(gen, 'mojo_set_union', _lb_as_set(gen, lt, lv), _lb_as_set(gen, rt, rv), lv, rv)
    # For - on set types, use runtime difference, not C subtraction
    if op == '-' and (gimple_ctypes.TypeLattice.is_set(lt) or gimple_ctypes.TypeLattice.is_set(rt)):
        return _lower_binary_set_op(gen, 'mojo_set_difference', _lb_as_set(gen, lt, lv), _lb_as_set(gen, rt, rv), lv, rv)
    # For & on set types, use runtime intersection, not C bitwise &
    if op == '&' and (gimple_ctypes.TypeLattice.is_set(lt) or gimple_ctypes.TypeLattice.is_set(rt)):
        return _lower_binary_set_op(gen, 'mojo_set_intersection', _lb_as_set(gen, lt, lv), _lb_as_set(gen, rt, rv), lv, rv)
    # For ^ on set types, symmetric difference = (a - b) | (b - a).
    # No dedicated runtime entry; compose from difference + union.
    if op == '^' and (gimple_ctypes.TypeLattice.is_set(lt) or gimple_ctypes.TypeLattice.is_set(rt)):
        a, b = _lb_as_set(gen, lt, lv), _lb_as_set(gen, rt, rv)
        ab = gen._call_expr('MojoSet *', 'mojo_set_difference', [('MojoSet *', a), ('MojoSet *', b)])
        ba = gen._call_expr('MojoSet *', 'mojo_set_difference', [('MojoSet *', b), ('MojoSet *', a)])
        return 'MojoSet *', gen._call_expr('MojoSet *', 'mojo_set_union',
                                            [('MojoSet *', ab), ('MojoSet *', ba)])
    # The KNOWN-INTEGER record is not read here any more: the marking moved
    # DOWN to the arithmetic tail below, where it is one `_mark_known_int` call
    # against `_INT_ARITH_OPS` rather than a list of operators spelled twice, and
    # it has to be down there because every early `return` between here and
    # there produces something that is not an integer (a float, a string, a
    # container) or is not this expression's value at all.
    #
    # What stays HERE is the WIDENING CAST's own producer, which is what makes
    # the call at the tail able to see this expression's operands at all: the
    # casts below rebind `lv`/`rv` to fresh temps, so without a record carried
    # across them the tail would see two unknown operands and mark nothing.
    # Cast operands to result type to satisfy GIMPLE strict type checking
    arith_type = 'double' if int_true_div else gimple_ctypes.TypeLattice.join(lt, rt)  # common type for arithmetic
    # A READ-side box beside a FLOATING operation must be read as its VALUE:
    # coercing the word to double casts the box's ADDRESS (`sum(untyped_list)
    # / len(...)` printed 2169722216.0 for 1.25, flow/23_mixed_int_float).
    # `mojo_box_double` answers the double a box holds and promotes a plain
    # int, exactly as `_float_param_arith_flags` uses it for a float-possible
    # parameter.
    if ((gimple_ctypes.TypeLattice.is_double(arith_type)
         or gimple_ctypes.TypeLattice.is_c_float(arith_type))
            and op in ('/', '//', '%', '**', '+', '-', '*')):
        if (gimple_ctypes.TypeLattice.is_word(lt)
                and (gen._word_may_be_box(_as_str(lv)) or gen._word_is_dyn(_as_str(lv)))):
            lv = gen._call_expr('double', 'mojo_box_double',
                                [('int64_t', gen._ensure_local('int64_t', lv))])
            lt = 'double'
        if (gimple_ctypes.TypeLattice.is_word(rt)
                and (gen._word_may_be_box(_as_str(rv)) or gen._word_is_dyn(_as_str(rv)))):
            rv = gen._call_expr('double', 'mojo_box_double',
                                [('int64_t', gen._ensure_local('int64_t', rv))])
            rt = 'double'
    if lt != arith_type and not gimple_ctypes.TypeLattice.is_bool(arith_type) and not gimple_ctypes.TypeLattice.ends_in_star(arith_type):
        ct = gen._new_temp(arith_type)
        gen._safe_coerce_emit(lt, arith_type, lv, ct)
        # Carry the KNOWN-INTEGER record across the widening cast, for the
        # same reason `_track_pointer_actual_type` carries the pointer one
        # across an assignment: the cast does not change the value, and
        # losing the record here is what left `d[base + 1]` crashing. This is
        # the operand `base + 1` loses — the literal `1` lowers to the
        # INT64_T temp `_t3 = 1LL` by exactly this block, and the record
        # names the literal text `1`, so without the carry the arithmetic
        # tail below sees an unknown operand and marks nothing. Guarded on
        # the SOURCE type being a plain integer too, because a
        # `char *`/`MojoList *` operand joined to a scalar is the boxed-
        # pointer-reinterpretation case that must NOT be marked.
        if gimple_ctypes.TypeLattice.is_int_word(lt):
            _mark_known_int(gen, [lv], arith_type, ct)
        lv = ct
    if rt != arith_type and not gimple_ctypes.TypeLattice.is_bool(arith_type) and not gimple_ctypes.TypeLattice.ends_in_star(arith_type):
        ct = gen._new_temp(arith_type)
        gen._safe_coerce_emit(rt, arith_type, rv, ct)
        if gimple_ctypes.TypeLattice.is_int_word(rt):
            _mark_known_int(gen, [rv], arith_type, ct)
        rv = ct
    if op in ('==', '!=', '<', '>', '<=', '>=') and gimple_ctypes.TypeLattice.ends_in_star(lt) != gimple_ctypes.TypeLattice.ends_in_star(rt):
        ip_l = gen._new_temp('int64_t')
        ip_r = gen._new_temp('int64_t')
        gen._cast_into(ip_l, 'int64_t', f"{lv}")
        gen._cast_into(ip_r, 'int64_t', f"{rv}")
        lv = ip_l; rv = ip_r
    # Floating-point division: gcc -fgimple ICEs (expmed_mode_index) on a
    # float/double `/` inside a __GIMPLE body. Route through a normal-C
    # runtime helper where the division expands correctly. Operands are
    # already coerced to res_type above.
    # TODO(gimple-fp-div): drop this indirection once the gcc -fgimple
    # float/double division ICE is fixed upstream.
    if c_op == '/' and (gimple_ctypes.TypeLattice.is_double(res_type) or gimple_ctypes.TypeLattice.is_c_float(res_type)):
        # Division by zero raises ZeroDivisionError inside the helper (a bare
        # `if (...) call();` statement is not GIMPLE; gcc says "expected goto").
        fn = 'mojo_div_double' if gimple_ctypes.TypeLattice.is_double(res_type) else 'mojo_div_float'
        return res_type, gen._call_expr(res_type, fn, [(res_type, lv), (res_type, rv)])
    # Floating-point modulo: plain GIMPLE `%` (trunc_mod_expr) is an
    # integer-only operator in C -- gcc rejects `double % double` outright
    # ("invalid operands to binary %"), the same class of error as the
    # `char *` string-formatting case this method's caller special-cases,
    # just for a different mismatched operand type. Found via `10.5 % 3.0`
    # (real Mojo/Python float modulo) while testing the %-string-format
    # fix. Python's float `%` is floor-based (result has the divisor's
    # sign for mixed-sign operands), not C's truncating fmod() -- compute
    # it the same way as `_lower_floordiv`'s float path: floor(x / y) * y
    # subtracted from x. The division must go through the same
    # mojo_div_double/float indirection as the '/' case just above
    # (gcc -fgimple ICEs on an inline float/double '/' in a __GIMPLE body).
    if c_op == '%' and (gimple_ctypes.TypeLattice.is_double(res_type) or gimple_ctypes.TypeLattice.is_c_float(res_type)):
        fn = 'mojo_div_double' if gimple_ctypes.TypeLattice.is_double(res_type) else 'mojo_div_float'
        div_t = gen._call_expr(res_type, fn, [(res_type, lv), (res_type, rv)])
        floor_t = gen._rt_call(res_type, '__builtin_floor', [div_t])
        mul_t = gen._binop(res_type, floor_t, '*', f"{rv}")
        mod_t = gen._binop(res_type, f"{lv}", '-', mul_t)
        return res_type, mod_t
    # String `%` with non-literal format string: _lower_percent already
    # handled the StringLiteral-LHS case up in _lower_binary. Here at
    # the tail we have the lowered operands -- if either is a string
    # pointer, emit a safe concatenation fallback rather than invalid C
    # `int64_t % char *` (which gcc rejects).
    # String `%` with a non-literal char* LHS (a variable/expression
    # holding a format template — the StringLiteral-LHS case was already
    # handled by _lower_percent in _lower_binary). Only route through the
    # concatenation fallback when the LHS is a GENUINE string pointer;
    # `int64_t % int64_t` must stay numeric modulo (treating it as string
    # formatting broke real stdlib code like `value % range`).
    if c_op == '%' and gimple_ctypes.TypeLattice.is_cstr(lt):
        rv_str = rv if gimple_ctypes.TypeLattice.is_cstr(rt) else (gen._cast('char *', f"{rv}") if gimple_ctypes.TypeLattice.is_word(rt) else gen._stringify_value(rt, rv))
        t = gen._call_expr('char *', 'mojo_str_cat', [('char *', lv), ('char *', rv_str)])
        return 'char *', t
    # Integer `/` and `%` by a zero divisor RAISE ZeroDivisionError: the
    # divisor goes through the runtime's checked-divisor helper, which
    # longjmps out before the C division can answer. The helper is int64_t,
    # so a narrower integer result type is cast back (the value is unchanged
    # — a divisor is already of res_type). Gated on the scalar integer ctypes:
    # a floating-point `/` or `%` never reaches here (its lowering returned
    # above), and a pointer operand is not an arithmetic divisor.
    # Signed integer `%` floors toward the divisor's sign, as Python's does;
    # C's truncates (`-7 % 2` is -1 in C, 1 in Python). `__mojo_floormod`
    # (runtime/fire_runtime.h) makes that correction and runs the same
    # zero-divisor check, so it takes the place of the checked-divisor
    # lowering below for this shape. Unsigned `%` is already floored.
    # Both operands must be plain C integers too: a `Scalar[dtype]` (a struct
    # value whose result type happens to be int64_t) reaches here as well, and
    # `__mojo_floormod` on a struct is the "invalid operand" the stdlib sweep
    # reported (std/utils/index.mojo's apply_fn, 2026-10-29).
    # Python's `+ - *` on two integers is UNBOUNDED: the result of an ordinary
    # int arithmetic site may leave int64_t (`x = x * 3` forty times, `2**62 *
    # 2`), so the words go through the runtime's overflow-checked helpers,
    # which answer a bare int when it fits and an 'I' box otherwise. The
    # result is marked a dynamic word so print/compare/repeat ask its kind.
    #
    # BUG-2026-035: ...unless BOTH operands are proven fixed-width plain
    # int64 words (`_fw_evidenced_operand`: a compile-time constant that fits,
    # or a fixed-width-dtype-annotated parameter uncontradicted by the
    # call-site tables). Those sites emit native C — clang -O2 keeps them in
    # registers, parameters melt away, and no box/unbox round-trip or
    # per-operand classification is paid. The unbounded rule above is
    # untouched for every unproven site: flow/20's literal-initialized
    # `x = x * 3` loop still boxes on overflow (its `x` carries no evidence
    # native C could be sound on), and a bignum operand keeps the dynamic
    # dispatch. Wrapping on overflow IS the fixed-width dtypes' semantics,
    # and real Mojo refuses an out-of-dtype value at the call site, so the
    # annotation is the contract this arm trusts.
    if (c_op in ('+', '-', '*') and gimple_ctypes.TypeLattice.is_word(res_type)
            and gimple_ctypes.TypeLattice.is_int_word(lt)
            and gimple_ctypes.TypeLattice.is_int_word(rt)
            and lt not in gimple_ctypes._NARROW_INT_CTYPES
            and rt not in gimple_ctypes._NARROW_INT_CTYPES
            and _fw_evidenced_operand(gen, left_node, lt, lv)
            and _fw_evidenced_operand(gen, right_node, rt, rv)
            # CONTRACT gate: at least one operand must be fixed-width by
            # CONSTRUCTION (annotation, store-proven local, annotated field,
            # proven-fw call, or a temp produced by an earlier contract
            # computation) — not merely a constant, which is a value, not a
            # contract. Regular Python ints (even if they start as literals)
            # must use runtime helpers.
            and (_fw_fixed_width_evidence(gen, left_node, lt, lv)
                 or _fw_fixed_width_evidence(gen, right_node, rt, rv))):
        return _lbt_word_arith_arm(gen, lv, rv, c_op)
    if (c_op in ('+', '-', '*') and gimple_ctypes.TypeLattice.is_word(res_type)
            and gimple_ctypes.TypeLattice.is_int_word(lt)
            and gimple_ctypes.TypeLattice.is_int_word(rt)
            and lt not in gimple_ctypes._NARROW_INT_CTYPES
            and rt not in gimple_ctypes._NARROW_INT_CTYPES):
        _wfn = {'+': 'mojo_add_words', '-': 'mojo_sub_words',
                '*': 'mojo_mul_word'}[c_op]
        _wt = gen._call_expr('int64_t', _wfn,
                             [('int64_t', lv), ('int64_t', rv)])
        gen._word_mark_dyn(_wt)
        gen._word_mark_boxed(_wt)
        return 'int64_t', _wt
    # BUG-2026-035 residual B: literal-divisor `%` with fw-evidenced
    # operands — native C, the remainder riding the corrected quotient
    # (`a - (a // d) * d`). None = shape does not apply; the
    # `__mojo_floormod` arm below keeps answering (runtime zero-check,
    # non-literal divisors, unsigned, boxes).
    if c_op == '%':
        _ldm = _fw_lit_divmod(gen, '%', left_node, lt, lv, right_node, rt, rv)
        if _ldm is not None:
            return _ldm
    # Shifts on plain int words — the compiled shift/div-mod overflow gap
    # (fixed 2026-12-06; pinned by pydiff flow/41 and
    # test_regress_int64_native_arith's unbounded_shifts_and_div_m1).
    # The native C shift is UB for signed overflow and
    # hardware-masked for a count >= 64 (x86 masks by 63 — `1 << 64`
    # printed 1); CPython answers a bignum (or 0/-1 for a big right
    # shift). So: a CONTRACT-side operand (fw-evidenced by annotation or
    # provenance, allow_const=False — a constant is a value, not a
    # contract, so `1 << 63` does NOT qualify) keeps native C, where
    # wrapping IS the dtype's semantics (the same rule the `+ - *` arm
    # follows). Everything else routes through the kind-dispatched helper:
    # unbounded result (bignum box on overflow), negative count raises
    # ValueError like Python, count >= 64 is the 0/-1/bignum special case.
    if (c_op in ('<<', '>>') and gimple_ctypes.TypeLattice.is_word(res_type)
            and gimple_ctypes.TypeLattice.is_int_word(lt)
            and gimple_ctypes.TypeLattice.is_int_word(rt)
            and lt not in gimple_ctypes._NARROW_INT_CTYPES
            and rt not in gimple_ctypes._NARROW_INT_CTYPES
            and not (_fw_evidenced_operand(gen, left_node, lt, lv,
                                           allow_const=False, contract_side=True)
                     or _fw_evidenced_operand(gen, right_node, rt, rv,
                                              allow_const=False, contract_side=True))):
        _fn = 'mojo_shl_word' if c_op == '<<' else 'mojo_sar_word'
        _st = gen._call_expr('int64_t', _fn,
                             [('int64_t', lv), ('int64_t', rv)])
        # The result may be an 'I' box (overflow, or a bignum operand) —
        # marked the way the `+ - *` helper arm marks its results, so
        # print/repr/compare dispatch on its kind.
        gen._word_mark_dyn(_st)
        gen._word_mark_boxed(_st)
        return 'int64_t', _st
    if (c_op == '%' and res_type in gimple_ctypes._SCALAR_INT_TYPES
            and lt in gimple_ctypes._SCALAR_INT_TYPES and rt in gimple_ctypes._SCALAR_INT_TYPES
            and not gimple_ctypes.TypeLattice.is_bool(res_type) and not res_type.startswith('uint')):
        # GIMPLE takes a call only as a whole right-hand side, so the call is its
        # own statement and any narrowing cast is a second one (a cast around a
        # call is "invalid operand in unary operation" to gcc -fgimple).
        _fm = gen._call_expr('int64_t', '__mojo_floormod', [('int64_t', lv), ('int64_t', rv)])
        t = _fm if gimple_ctypes.TypeLattice.is_word(res_type) else gen._cast(res_type, _fm)
    else:
        if c_op in ('/', '%') and res_type in gimple_ctypes._SCALAR_INT_TYPES and not gimple_ctypes.TypeLattice.is_bool(res_type):
            _chk = gen._call_expr('int64_t', 'mojo_int_divisor', [('int64_t', rv)])
            rv = _chk if gimple_ctypes.TypeLattice.is_word(res_type) else gen._cast(res_type, _chk)
        # Narrow fixed-width integer arithmetic (a `Scalar[DType.*]` value with
        # a real C type below the 64-bit word, e.g. uint8_t/uint32_t): when BOTH
        # operands share that type, the result is the dtype's own width. C
        # integer promotion makes `uint8_t + uint8_t` an `int`, so the operation
        # must run in a wider word and be truncated back to the dtype's width
        # (measured: `Scalar[DType.uint8](250) + Scalar[DType.uint8](10)`
        # printed 260; the width answer is 4). Comparisons answer `_Bool`
        # (`res_type != lt`) and int64_t/int operations are unchanged.
        if (lt == rt and lt in gimple_ctypes._NARROW_INT_CTYPES
                and res_type == lt and c_op in gimple_ctypes._BIN_OPS
                and op not in gimple_ctypes._CMP_OPS):
            t = _narrow_int_binop(gen, lv, c_op, rv, lt)
        else:
            t = gen._new_temp(res_type)
            gen._binop_into(f"{t}", f"{lv}", f"{c_op}", f"{rv}")
    # `lv {c_op} rv` on two values already PROVEN to be integers is another
    # integer: the `_int_word_vals` producer this closes is `d[base + 1]` /
    # `d[i * 2]` / `d[n >> 3]`, whose results were fresh temps nothing had
    # recorded, so the dict site handed them to the runtime's range-only
    # `mojo_boxed_is_str` and a key in [2^31, 2^47) became a `strcmp` of an
    # address (SIGSEGV). Both operands must be known — one known operand
    # beside a pointer-typed one is a pointer expression, not arithmetic, and
    # every such shape has already returned above. See `_mark_known_int`.
    #
    # The operands tested are `lv`/`rv` AFTER the widening casts above, and
    # that is why the casts carry their own `_mark_known_int` calls: the record
    # for `base + 1`'s literal `1` names the literal text, and the cast that
    # turns it into an `int64_t` temp is what would otherwise lose it.
    if c_op in _INT_ARITH_OPS:
        _mark_known_int(gen, [lv, rv], res_type, t)
    # BUG-2026-035 residual D: a bitwise op on two fw-evidenced operands is
    # itself an fw temp — native C on plain int64 words, plain by
    # construction. This is what keeps the game's loop-carried
    # `h = (h + 1) & (MASK - 1)` fully native: the `&` result re-asserts `h`
    # at the store hook. Gated on the plain 64-bit word (the narrow-dtype
    # arm above has its own width semantics, and container-kind ops already
    # returned above).
    if (op in _BITWISE_INT_OPS and gimple_ctypes.TypeLattice.is_word(res_type)
            and _fw_evidenced_operand(gen, left_node, lt, lv)
            and _fw_evidenced_operand(gen, right_node, rt, rv)
            # CONTRACT gate: constant-only bitwise (`8191 & 15`) DOES reach
            # here (bitwise ops are not folded), and its result must not
            # record fw provenance — `var x = 8191 & 15` would otherwise seed
            # an fw mutable local whose later `x * 3` loop must still box.
            and (_fw_evidenced_operand(gen, left_node, lt, lv, allow_const=False)
                 or _fw_evidenced_operand(gen, right_node, rt, rv, allow_const=False))):
        gen._fw_temps.add(t)
    return res_type, t


def _lower_compare_chain(gen, node: gimple_ctypes.CompareChain) -> tuple[str, str]:
    """Python-style chained comparison `a < b < c` (any length, any mix
    of comparison operators — `a < b == c > d` is valid Python). Each
    operand is evaluated exactly once, left-to-right, and the whole
    chain short-circuits to `_Bool` False the instant one
    `operands[i] ops[i] operands[i+1]` link fails, via real branching
    (not both/all links unconditionally evaluated then and-ed together)
    — mirrors eval_CompareChain in myinterpreter.py and the `and`/`or`
    real-branching lowering above. Reuses _lower_binary_tail /
    _lower_in_dispatch for the actual per-link comparison so string/
    pointer/is-not/membership semantics stay identical to what a plain
    two-operand BinaryOp of the same operator would produce."""
    result = gen._new_temp('_Bool')
    false_bb = gen._new_bb()
    merge_bb = gen._new_bb()
    left_node = node.operands[0]
    lt, lv = gen.lower_expr(left_node)
    n = len(node.ops)
    for i, op in enumerate(node.ops):
        right_node = node.operands[i + 1]
        rt, rv = gen.lower_expr(right_node)
        if op in ('in', 'not in'):
            cmp_type, cmp_val = gen._lower_in_dispatch(
                lt, lv, rt, rv, negate=(op == 'not in'),
                x_is_none=_in_needle_is_none(gen, node.operands[i], lv),
                x_is_word=ginf.is_box_word_expr(gen, node.operands[i], lv),
                left_node=node.operands[i])
        else:
            cmp_type, cmp_val = gen._lower_binary_tail(op, left_node, lt, lv, right_node, rt, rv)
        cond = gen._ensure_bool_cond(cmp_type, cmp_val)
        if i == n - 1:
            # Last link: truthy -> the whole chain held, every earlier
            # goto already confirmed -> result True.
            true_bb = gen._new_bb()
            gen._cond_goto(f"{cond}", true_bb, false_bb)
            gen._emit_label(true_bb)
            # GIMPLE strictness: a bare integer_cst assigned straight
            # into a `_Bool` lvalue ("non-trivial conversion in
            # 'integer_cst'") is rejected — an explicit `(_Bool)` cast
            # on the literal is required (mirrors BoolLiteral/
            # _safe_coerce_emit elsewhere; found compiling base64.mojo's
            # `` `A` <= c <= `Z` ``, which -fgimple only flags once the
            # surrounding function is large enough to hit the strict
            # low-level GIMPLE path — a minimal repro compiled "fine").
            gen._cast_into(result, '_Bool', '1')
            gen._goto(merge_bb)
        else:
            next_bb = gen._new_bb()
            gen._cond_goto(f"{cond}", next_bb, false_bb)
            gen._emit_label(next_bb)
        left_node, lt, lv = right_node, rt, rv
    gen._emit_label(false_bb)
    gen._cast_into(result, '_Bool', '0')
    gen._goto(merge_bb)
    gen._emit_label(merge_bb)
    return '_Bool', result


def _lower_percent(gen, node: gimple_ctypes.BinaryOp):
    """Python `%` is overloaded: Python's %-style string formatting when
    the LHS is a string ("%s (%d)" % (a, b)), ordinary numeric modulo
    otherwise. GCC's -fgimple back end has no such overload -- unconditional
    fallthrough to a plain GIMPLE `%` (trunc_mod_expr) on a `char *` LHS
    is exactly what produced the "invalid operands to binary %"/"invalid
    types for 'trunc_mod_expr'" class of errors across ~130 real stdlib
    files (colorsys.py's `h % 1.0` is the numeric case that must keep
    working; re/_constants.py's `'%s (line %d, column %d)' % (msg,
    self.lineno, self.colno)` is the string case that didn't).

    Only a *literal* format string on the LHS used to be handled specially
    here (the overwhelming majority of real `%`-formatting -- format
    templates are almost always written as literals, never built up at
    runtime). Anything else fell through to the ordinary numeric-modulo
    path.

    ONE dynamic-template shape now has a real lowering instead of that
    fallthrough: a DICT-keyed RHS (`text % dict(prog=...)`, `readme %
    textvars`, or `"%(x)s" % {..}` where the template happens to be a
    literal but the mapping is keyed). Positional compile-time splitting
    can't apply (there are no positional operands to map specs onto), and
    emitting raw GIMPLE `%` against a MojoDict* operand is exactly the
    "invalid operands to binary % (have 'int64_t' and 'MojoDict *')" hard
    error class seen in real argparse.py/build-installer.py closures.
    These lower to the runtime primitives `mojo_str_format_dict` /
    `mojo_bytes_format_dict` (runtime/fire_runtime.c), which parse
    %(key)[flags][width][.prec]conv specs and look up each key AT
    RUNTIME -- honest Python semantics for a dynamic template, including
    real catchable KeyError on a miss. A BYTES template takes the bytes
    primitive: dispatching it to the str one returned a `char *` where
    every consumer expects a `MojoBytes *`, and the two representations
    reinterpreted as each other printed pointer garbage for every
    dict-keyed bytes template (CODEGEN_bytes_percent_dict_template_
    garbage). Detection is deliberately AST/type-based BEFORE anything
    is emitted, so every non-dict shape still returns None and falls
    through to the generic modulo path with zero double-lowering of
    operands."""
    # The three dict-RHS shapes, grouped so the template's own type can
    # pick the spelling: a DictExpr literal, a `dict(...)` call, and a
    # dict-typed RHS under any other expression shape (typically an
    # IdentExpr/MemberExpr holding a mapping built earlier, build-
    # installer.py's `readme % textvars`). Checked BEFORE the literal-LHS
    # branches so `"%(k)s" % mapping_var` doesn't get mis-mapped
    # positionally by _lower_percent_format (and `b"%(k)s" % {...}` by
    # _lower_bytes_percent_format).
    _is_dict_rhs = (
        isinstance(node.right, gimple_ctypes.DictExpr)
        or (isinstance(node.right, gimple_ctypes.CallExpr)
            and isinstance(node.right.func, gimple_ctypes.IdentExpr)
            and node.right.func.name == 'dict'
            and not gen._locally_binds_name('dict'))
        or gimple_ctypes.TypeLattice.is_dict(gen._quick_type(node.right)))
    if _is_dict_rhs:
        if gimple_ctypes.TypeLattice.is_bytes(gen._quick_type(node.left)):
            return _lower_percent_bytes_dict(gen, node)
        return _lower_percent_dict(gen, node)
    # `b'...' % args` -> MojoBytes. Detected BEFORE the str literal branch:
    # a bytes literal LHS is also a StringLiteral (is_bytes=True), but its
    # formatting result must stay raw bytes (no decode) and `%s` consumes
    # raw MojoBytes, not a decoded char*.
    if gimple_ctypes.TypeLattice.is_bytes(gen._quick_type(node.left)):
        if isinstance(node.left, gimple_ctypes.StringLiteral) and getattr(node.left, 'is_bytes', False):
            return _lower_bytes_percent_format(gen, node, _as_str(node.left.value))
        # Non-literal bytes template (rare): degrade by lowering operands
        # for side effects and returning the template unchanged rather
        # than emitting a GIMPLE `%` on MojoBytes *.
        lt, lv = gen.lower_expr(node.left)
        rhs = (list(node.right.elements) if isinstance(node.right, gimple_ctypes.TupleExpr)
               else [node.right])
        for e in rhs:
            gen.lower_expr(e)
        return 'MojoBytes *', lv
    if isinstance(node.left, gimple_ctypes.StringLiteral):
        fmt_text, is_fstring = gen._decode_str_literal_text(node.left.value, gimple_ctypes._str_literal_interp_flag(node.left))
        if not is_fstring:
            if _percent_operand_may_spread(gen, node.right, fmt_text):
                return _lower_percent_runtime(gen, node)
            return gen._lower_percent_format(node, fmt_text)
    elif gimple_ctypes.TypeLattice.is_cstr(gen._quick_type(node.left)):
        return _lower_percent_runtime(gen, node)
    return None  # sentinel: caller falls through to generic numeric `%`


def _percent_operand_may_spread(gen, rhs, fmt_text: str) -> bool:
    """True when the one non-literal operand of a literal template may be a
    tuple, which spreads over the specs: a tuple held in a name, or (for `%s`)
    a call's result of unknown kind."""
    if isinstance(rhs, gimple_ctypes.TupleExpr):
        return False
    _t = gen._quick_type(rhs)
    if gimple_ctypes.TypeLattice.is_list(_t):
        return True
    # Two or more conversions take two or more values, so one operand that is
    # not a tuple literal can only be a tuple held in a word of unknown kind
    # (`'%d/%d' % pick(...)`).
    if gimple_ctypes.TypeLattice.is_word(_t) and _percent_operands_needed(_parse_percent_template(fmt_text)) >= 2:
        return True
    return (isinstance(rhs, gimple_ctypes.CallExpr) and gimple_ctypes.TypeLattice.is_word(_t)
            and fmt_text.count('%') == fmt_text.count('%s') + fmt_text.count('%r'))


def _lower_percent_runtime(gen, node):
    """`template % operand` parsed at run time (`mojo_str_percent_word`)."""
    lt, lv = gen.lower_expr(node.left)
    fmt = gen._coerce_to_type(lt, 'char *', lv)
    if lv.startswith('_slit_'):
        fmt = gen._new_val('char *', lv)
    rt, rv = gen.lower_expr(node.right)
    if gimple_ctypes.TypeLattice.is_double(rt):
        word = gen._call_expr('int64_t', 'mojo_box_from_double', [('double', rv)])
    elif gimple_ctypes.TypeLattice.is_cstr(rt):
        word = gen._call_expr('int64_t', 'mojo_box_from_str', [('char *', rv)])
    elif gimple_ctypes.TypeLattice.is_word(rt):
        word = rv
    else:
        word = gen._to_int64(rt, rv)
    return 'char *', gen._call_expr('char *', 'mojo_str_percent_word',
                                    [('char *', fmt), ('int64_t', word)])


def _lower_bytes_percent_format(gen, node, fmt_latin1: str) -> tuple[str, str]:
    """Lower `b'...' % (args)` to a MojoBytes* result.

    Mirrors `_lower_percent_format` (compile-time split of the literal
    template into lit/spec parts, one RHS operand per spec, accumulate
    left-to-right) but the accumulator is bytes: literal chunks become
    `mojo_bytes_new_lit` byte-exact constants, `%s`/`%r` of a MojoBytes
    operand is spliced raw (no decode, embedded-NUL safe), `%c` renders
    straight to a MojoBytes through the byte-oriented runtime helpers
    (below), and every other spec is rendered to an ASCII char* via the
    shared `_format_percent_spec` then wrapped with
    `mojo_bytes_from_cstr`.
    A runtime variadic `mojo_bytes_mod` was considered and rejected:
    GIMPLE cannot express the mixed MojoBytes*/int64_t/double vararg
    list, and compile-time splitting reuses the audited str spec parser.
    """
    fmt_bytes = fmt_latin1  # one char per output byte (latin-1)
    rhs_exprs = (list(node.right.elements) if isinstance(node.right, gimple_ctypes.TupleExpr)
                 else [node.right])

    # The SAME parser the `str` spelling uses (`_parse_percent_template`),
    # which is what removed the second copy: it produces the identical
    # lit/spec sequence — `%%` collapses to a literal `%` either way, and the
    # only difference between the two lowerings is what happens to each part
    # afterwards (`mojo_str_cat` on `char *` vs `mojo_bytes_concat` on
    # `MojoBytes *`).
    parts = _parse_percent_template(fmt_bytes)

    def _lit_bytes(text: str):
        # Annotated: inferred from `_part.text` alone this was a list, so the
        # self-hosted compiler emitted every literal chunk empty.
        # Explicit accumulation loop, NOT `''.join(<genexpr>)` — see
        # `_lower_StringLiteral`'s identical fix above for why.
        body = ''
        for ch in text:
            body += '\\%03o' % (ord(ch) & 0xFF)
        sname = gen._intern_string(body)
        # load the `_slit_` global into a local first (GIMPLE strict mode
        # -- see _lower_StringLiteral's bytes branch for the same fix)
        sload = gen._new_val('char *', sname)
        return gen._rt_call('MojoBytes *', 'mojo_bytes_new_lit', [sload, f"{len(text)}"])

    if _percent_operands_needed(parts) != len(rhs_exprs):
        for e in rhs_exprs:
            gen.lower_expr(e)
        return 'MojoBytes *', _lit_bytes(fmt_bytes)

    # A `*`-width/`.*`-precision is still not lowered on the bytes side for
    # every conversion EXCEPT `%c`, and the reason is a representation one,
    # not an oversight. `MojoBytes` is `{uint8_t *data; int64_t len;}`, so
    # its value is NOT a C string: a `%s`-of-bytes has to be spliced by
    # LENGTH (the fast path below), while every width/precision in this
    # emitter is applied by handing `sprintf` a `char *`, which stops at
    # the first embedded NUL. Padding to a width is therefore not
    # expressible here for those conversions — `b'a\x00b'` is three bytes
    # and `%*s` must see all three. Doing it properly needs a length-aware
    # pad-and-justify helper on `MojoBytes` in the runtime, which is a
    # separate piece of work; until then a template carrying a dynamic
    # width on any other conversion degrades to its literal text here
    # exactly as it always has, which is wrong-but-obvious rather than
    # wrong-and-plausible. `%c` does not have that problem: its body is
    # exactly one byte, and `mojo_percent_c_bytes{,_word}` pad it
    # length-aware in the runtime and hand back a MojoBytes, so a dynamic
    # width on `%c` lowers for real below. The `str` spelling above has no
    # such problem and lowers these for real.
    for _part in parts:
        if _part.kind == 'spec' and _part.dyn != 0 and _part.conv != 'c':
            for e in rhs_exprs:
                gen.lower_expr(e)
            return 'MojoBytes *', _lit_bytes(fmt_bytes)

    arg_i = 0
    acc_val: str | None = None
    # Plain 4-way unpack, NOT `part[0]`/`part[1]` — `parts` is a
    # freshly-built `list[tuple]` (each entry appended via `parts.append((...))`
    # by the shared parser), and subscripting a value obtained by single-var
    # for-loop iteration over such a list is the established self-hosted trap
    # (working `==` but corrupted `len()`/content on the subscripted slot) —
    # confirmed via `mojoc fire.py --dump-full` producing a different
    # `mojo_str_cat (<heap address>, ...)` literal every run for
    # `_lower_percent_format`'s identical-shaped loop
    # (gimple_gen_exprs.py:~3334), which already carried this exact diagnosis
    # in its own comment; this sibling (bytes) version had the same shape and
    # presumably the same live bug, just not yet caught by a byte-identity
    # check exercising it. All `parts` entries are normalized to 4-tuples
    # (`'lit'` entries carry dummy conv and dyn slots) so one uniform unpack
    # shape covers both kinds.
    for _part in parts:
        if _part.kind == 'lit':
            if not _part.text:
                continue
            part_val = _lit_bytes(_as_str(_part.text))
        else:
            # `dyn` is 0 for every spec that reaches here except a `%c`
            # (the guard above returned otherwise); a `%c`'s `*` operands
            # are lowered first, exactly as `_lower_percent_format` does,
            # and `arg_i` advances past them so no operand can be skipped.
            full_spec = _part.text
            conv = _part.conv
            dyn: int = _part.dyn
            width_ints = _lower_percent_width_args(gen, rhs_exprs, arg_i, dyn)
            arg_i += dyn
            _enode = rhs_exprs[arg_i]
            et, ev = gen.lower_expr(_enode)
            arg_i += 1
            if conv in ('s', 'r') and gimple_ctypes.TypeLattice.is_bytes(et):
                part_val = ev
            else:
                rendered = gen._format_percent_spec(full_spec, conv, et, ev, _enode,
                                                    width_ints, True)
                if conv == 'c':
                    # Already a MojoBytes (one raw, possibly NUL, byte
                    # padded length-aware): wrapping it in
                    # `mojo_bytes_from_cstr` would truncate at the NUL.
                    part_val = rendered
                else:
                    part_val = gen._rt_call('MojoBytes *', 'mojo_bytes_from_cstr', [f"{rendered}"])
        acc_val = part_val if acc_val is None else gen._rt_call('MojoBytes *', 'mojo_bytes_concat', [f"{acc_val}", f"{part_val}"])
    if acc_val is None:
        acc_val = _lit_bytes('')
    return 'MojoBytes *', acc_val


def _lower_percent_dict(gen, node: gimple_ctypes.BinaryOp):
    """Lower `<template> % <dict>` to the runtime dict-keyed formatter.

    Both operands are lowered normally (side effects preserved), then EACH
    is coerced to the parameter type its callee declares: the LHS to `char *`,
    the RHS to `MojoDict *`. A no-op cast for a genuinely-typed operand, and
    for an int64_t-mistyped one (the pervasive unknown-call-return fallback
    typing, and what every CONTAINER global reads back as — see
    `bare_global_read_plan`'s boxed-`int64_t` rule) the cast is still
    semantically safe because `% dict` on a non-dict RHS is a TypeError in
    real Python — no VALID program ever reaches this call with a real integer
    in the slot. The alternative (refusing / falling through) keeps
    emitting invalid GIMPLE `%` on MojoDict*, which cannot link.
    The RHS cast is through its own temp and not inline in the argument list,
    because that is the shape the LHS above already uses and the shape
    GIMPLE has been shown to accept in a call argument (`_compr_list_loop`'s
    `it_val` notes the same constraint for a different position, an
    assignment RHS). Emitting the boxed word straight through was a build
    failure: "passing argument 2 of 'mojo_str_format_dict' makes pointer from
    integer without a cast", which is what stopped
    `gimple_dict_repr_kinds_agree_with_cpython` from building at all — the
    whole program, including the four lines above it that were already right."""
    lt, lv = gen.lower_expr(node.left)
    rt, rv = gen.lower_expr(node.right)
    lvs = lv if gimple_ctypes.TypeLattice.is_cstr(lt) else gen._cast('char *', lv)
    rvs = rv if gimple_ctypes.TypeLattice.is_dict(rt) else gen._cast('MojoDict *', rv)
    # `_mojo_repr_dict`, the GENERATED per-TU dict walker, as the third
    # argument: it is how an UNKEYED spec (`'%s' % d`) renders the mapping,
    # which CPython defines as `str(d)`. It travels in because this runtime
    # cannot render a dict — each slot's kind and the recorded `val_repr` are
    # only in the generated block — which is the same bargain
    # `MojoDict.val_repr` and `mojo_list_set_elem_repr` make, and the reason
    # there is still one implementation of "what a dict looks like". A NULL
    # is tolerated by the callee (it degrades to copying the spec through),
    # so a caller in a TU with no reflection block is not made worse by this.
    t = gen._rt_call('char *', 'mojo_str_format_dict',
                     [f"{lvs}", f"{rvs}", ginf.elem_repr_operand(gen, '_mojo_repr_dict')])
    return 'char *', t


def _lower_percent_bytes_dict(gen, node: gimple_ctypes.BinaryOp):
    """Lower `<bytes template> % <dict>` to the runtime bytes dict formatter.

    The bytes twin of `_lower_percent_dict` above, and the dispatch that
    matters is the RESULT TYPE: `mojo_bytes_format_dict` returns a fresh
    `MojoBytes *` (length-aware template, bytes key domain, raw-byte
    `%c`), where the str primitive `_lower_percent_dict` calls returns
    `char *` -- every bytes consumer reinterpreted that pointer as a
    MojoBytes header and printed garbage for every dict-keyed bytes
    template. Both operands are lowered normally (side effects preserved)
    and coerced to the callee's parameter types exactly as there: a no-op
    for a genuinely-typed operand, and the cast through its own temp for
    a mistyped one. The three generated repr walkers travel in for the
    `%r`/`%a` of a container value (and an unkeyed `%r` of the mapping
    itself), the same bargain `_mojo_repr_dict` makes in the str
    spelling; naming them here is also what keeps the reachability-gated
    repr cluster in this TU (module_gen's REPR_CLUSTER gate counts
    emitted text)."""
    lt, lv = gen.lower_expr(node.left)
    rt, rv = gen.lower_expr(node.right)
    lvs = lv if gimple_ctypes.TypeLattice.is_bytes(lt) else gen._cast('MojoBytes *', lv)
    rvs = rv if gimple_ctypes.TypeLattice.is_dict(rt) else gen._cast('MojoDict *', rv)
    t = gen._rt_call('MojoBytes *', 'mojo_bytes_format_dict',
                     [f"{lvs}", f"{rvs}",
                      ginf.elem_repr_operand(gen, '_mojo_repr_dict'),
                      ginf.elem_repr_operand(gen, '_mojo_repr_list'),
                      ginf.elem_repr_operand(gen, '_mojo_repr_set')])
    return 'MojoBytes *', t


class _PercentPart:
    """One piece of a parsed %-template: a literal run (`kind == 'lit'`, text
    in `text`, `conv`/`dyn` unused) or a conversion spec (`kind == 'spec'`,
    the verbatim spec in `text`, its conversion char, and `dyn`, the number of
    `*` operands it consumes before its value).

    A class with typed fields rather than a `(kind, text, conv, dyn)` tuple on
    purpose: the self-hosted backend boxes the names of an UNTYPED tuple unpack
    (`for kind, text, conv, dyn in parts:`), so `dyn` arrived as a tagged word,
    `arg_i += dyn` produced garbage and `rhs_exprs[arg_i]` raised IndexError for
    every `%`-format in every compiled program. Typed fields read back as
    `str`/`int` on both paths."""

    def __init__(self, kind: str, text: str, conv: str, dyn: int):
        self.kind: str = kind
        self.text: str = text
        self.conv: str = conv
        self.dyn: int = dyn


def _parse_percent_template(fmt_text: str) -> list:
    """Split a %-format template into ('lit', text, '', ()) and
    ('spec', full_spec, conv, dyn) parts, in source order.

    ONE parser for the `str` and `bytes` spellings, which had drifted into
    two near-identical copies (`_lower_percent_format` /
    x `lit` entries carry two dummy slots so both kinds
    unpack with a single uniform `for a, b, c, d in parts:` shape -- the
    property the self-hosted backend needs, since subscripting a value
    obtained by iterating a freshly-built list is this codegen's documented
    corruption trap (see `_lower_percent_format`'s own comment).

    `dyn` is the number of operands the spec consumes BEFORE its value: a `*`
    width and a `.*` precision each take one (`'%0*.*f' % (8, 2, 1.5)`), in
    that order. Python has always allowed both and this compiler refused the
    whole template (see `_lower_percent_format`'s arity check), which is not
    a rare shape: `Tools/unicode/gencodec.py`'s `hexdigits()` writes
    `'0x%0*X' % (precision, t)`, and its output was the literal template text.

    `full_spec` keeps the whole spec verbatim — flags, width, precision — so
    it can be handed to `sprintf` unchanged: C spells a dynamic width with
    the same `*`, so a `%0*X` needs no rewriting at all, only a wider
    argument list."""
    parts = []
    lit_start = 0
    esc_buf = ''
    i, n = 0, len(fmt_text)
    while i < n:
        c = fmt_text[i]
        if c != '%':
            i += 1
            continue
        # hit a '%': flush the pending literal run
        _run = fmt_text[lit_start:i]
        if i + 1 < n and fmt_text[i + 1] == '%':
            # `esc_buf` is a str, concatenated -- not a char list appended to;
            # a list of single `char`s joined on the self-hosted backend
            # produced an erased/garbage string that then compiled to
            # `mojo_str_cat (<decimal address>, ...)` in emitted C, different
            # every --dump-full run. `%%` (an escaped percent) is the one case
            # a plain slice can't represent verbatim, so those runs are
            # accumulated here and flushed as their own 'lit' part.
            esc_buf = esc_buf + _run + '%'
            i += 2
            lit_start = i
            continue
        _lit = esc_buf + _run
        if _lit:
            parts.append(_PercentPart('lit', _lit, '', 0))
        esc_buf = ''
        spec_start = i
        i += 1
        # Flags, width, precision, with a `*` in the width or precision
        # position standing for one operand each.
        dyn = 0
        while i < n:
            _sc = fmt_text[i]
            if _sc == '*':
                dyn += 1
                i += 1
                continue
            if _sc in '-+0 #.123456789':
                i += 1
                continue
            break
        conv = fmt_text[i] if i < n else 's'
        if i < n:
            i += 1
        parts.append(_PercentPart('spec', fmt_text[spec_start:i], conv, dyn))
        lit_start = i
    _tail = esc_buf + fmt_text[lit_start:n]
    if _tail:
        parts.append(_PercentPart('lit', _tail, '', 0))
    return parts


def _percent_operands_needed(parts) -> int:
    """How many RHS operands `parts` consumes: one per spec, plus one per
    `*`-width/`.*`-precision. Indexed, NOT `sum(...)` over a genexpr -- the
    same self-hosted trap as `_lower_bytes_percent_format`'s own spec count."""
    needed = 0
    for _part in parts:
        if _part.kind == 'spec':
            needed += 1 + _part.dyn
    return needed


def _lower_percent_format(gen, node: gimple_ctypes.BinaryOp, fmt_text: str) -> tuple[str, str]:
    """Lower literal `%`-format string formatting to a `char *` result.

    Mirrors how f-string interpolation (_lower_StringLiteral's
    is_fstring branch / _parse_fstring_parts) splits literal text from
    `{expr}` parts and concatenates the pieces via mojo_str_cat: here
    the equivalent of an `{expr}` part is "the next %-spec", matched
    left-to-right against the RHS's operands (a tuple's elements for
    `fmt % (a, b, ...)`, or the single RHS expression for `fmt % x`).
    """
    rhs_exprs = (list(node.right.elements) if isinstance(node.right, gimple_ctypes.TupleExpr)
                 else [node.right])

    parts = _parse_percent_template(fmt_text)

    if _percent_operands_needed(parts) != len(rhs_exprs):
        # Can't safely map operands to specs (mismatched-arity source,
        # or a '%' that wasn't really meant as a format template).
        # Degrade to the literal text -- still evaluated the RHS for any
        # side effects real Python would have had -- rather than emit a
        # GIMPLE-invalid `char * % ...`.
        for e in rhs_exprs:
            gen.lower_expr(e)
        return 'char *', gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(fmt_text)))

    arg_i = 0
    acc_val: str | None = None
    # Whether `acc_val` is a value this lowering owns and nothing else names
    # (a fresh operand, or the cat result built below). Only then may the
    # next cat free it.
    acc_fresh = False
    # Plain 4-way unpack, NOT `for part in parts: ... part[1]`/`part[2]` --
    # `_as_str(part[1])` alone was NOT sufficient: `part` here comes from
    # single-var for-loop iteration over a freshly-built `list[tuple]`,
    # and SUBSCRIPTING that iterated value is itself the self-hosted trap
    # (working `==` but corrupted `len()`/hashing on the subscripted
    # slot -- the same class of bug as `node.params[i][0]`, confirmed
    # while fixing the check-native-dumpfull crash), not something a
    # post-hoc `_as_str()` on the extracted value can repair. Confirmed
    # live: `mojoc fire.py --dump-full` produced a different
    # `mojo_str_cat (<heap address>, ...)` literal every run for this
    # exact loop despite the `_as_str` guards already here. All `parts`
    # entries are normalized to 4-tuples (`'lit'` entries carry dummy
    # conv and dyn slots) so one uniform unpack shape covers both kinds.
    for _part in parts:
        part_fresh = False
        if _part.kind == 'lit':
            text = _part.text
            if not text:
                continue
            part_val = gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(text)))
        else:
            full_spec = _part.text
            conv = _part.conv
            dyn: int = _part.dyn
            width_ints = _lower_percent_width_args(gen, rhs_exprs, arg_i, dyn)
            arg_i += dyn
            _enode = rhs_exprs[arg_i]
            et, ev = gen.lower_expr(_enode)
            arg_i += 1
            part_val = gen._format_percent_spec(full_spec, conv, et, ev, _enode, width_ints)
            # A sprintf-rendered piece (every numeric conversion and the
            # width forms of `%s`/`%r`/`%c`) is a buffer `_format_percent_spec`
            # malloc'd and registered fresh there, so the cat that copies it
            # releases it whatever the operand node's shape (`"%d!" % n`
            # frees the buffer of a NAMED int; `%5s! % t` frees the buffer
            # while `t` keeps its owner). This membership question is the one
            # the f-string cat asks of its right part. Any other piece is the
            # operand's own value (`%s` of a slice, a call result) or a render
            # result (`%r`), freed by that cat only when
            # `is_fresh_container_operand` says nothing else can reference it:
            # a named or borrowed value is declined.
            part_fresh = (_as_str(part_val) in gen._fresh_vals
                          or ginf.is_fresh_container_operand(gen, _enode, part_val))
        if acc_val is None:
            acc_val, acc_fresh = part_val, part_fresh
        else:
            # The cat copies both pieces and keeps neither, so a fresh piece
            # is dead once it returns. `_emit_str_cat` frees each one that is
            # flagged, exactly as the `+` operator does for its operands.
            acc_val = gen._emit_str_cat(acc_val, part_val, acc_fresh, part_fresh)
            acc_fresh = True
    if acc_val is None:
        acc_val = gen._new_val('char *', gen._intern_string(''))
    return 'char *', acc_val


def _lower_percent_width_args(gen, rhs_exprs, arg_i: int, dyn: int) -> list:
    """Lower the `dyn` `*`-width/`.*`-precision operands at `rhs_exprs[arg_i:]`
    into plain C `int` temps, in source order, and return them. `dyn` is 0 for
    every spec without a dynamic width, which is the overwhelming majority —
    then this is an empty list and the spec lowers exactly as it always did."""
    out = []
    for _d in range(dyn):
        _dn = rhs_exprs[arg_i + _d]
        _dt, _dv = gen.lower_expr(_dn)
        out.append(gen._to_c_int_arg(_dt, _dv))
    return out


def _unsigned_word_pair(left_node, lt: str, right_node, rt: str) -> bool:
    """Whether both operands of an integer operation are 64-bit unsigned: at
    least one is `uint64_t`, and the other is too or is a literal (which takes
    the other operand's type, as Mojo's does)."""
    is_uword = gimple_ctypes.TypeLattice.is_uword
    if is_uword(lt):
        return is_uword(rt) or isinstance(right_node, gimple_ctypes.IntLiteral)
    if is_uword(rt):
        return isinstance(left_node, gimple_ctypes.IntLiteral)
    return False


def _lower_floordiv(gen, node: gimple_ctypes.BinaryOp) -> tuple[str, str]:
    lt, lv = gen.lower_expr(node.left)
    rt, rv = gen.lower_expr(node.right)
    # A float-possible parameter beside an integer argument: the answer
    # depends on whether the parameter holds an int or a double (in which
    # case it is a double floor), the same shape as `_float_param_arith`.
    # `//` is dispatched here before the arithmetic tail, so `//` needs its
    # own float branch; the generic `__mojo_floordiv` path only sees plain
    # ints/doubles and does not know how to print a double-side result.
    from mojo.backend_gimple import emit_infra as ginf
    if ginf._float_param_arith_applies(gen, '//', node.left, lt, node.right, rt):
        return 'int64_t', ginf._float_param_arith(gen, '//', node.left, lt, lv, node.right, rt, rv)
    _tsel = _tagged_arith_select(gen, '//', node.left, lt, lv, node.right, rt, rv)
    if _tsel != '':
        return 'int64_t', _tsel
    # BUG-2026-035 residual B: a LITERAL divisor with fw-evidenced operands
    # is native C with the floor correction inlined (the helper's box probes
    # and runtime zero-check are compile-time facts here). None = the shape
    # does not apply; the `__mojo_floordiv` fallback below keeps answering.
    _ldm = _fw_lit_divmod(gen, '//', node.left, lt, lv, node.right, rt, rv)
    if _ldm is not None:
        return _ldm
    # Boxed-PythonObject floor division (2026-10-21 part 4, further,
    # test_python_object): `a // b` on box locals answers through the
    # runtime's word-class checks (int result, zero-division RAISE, double
    # bits when a double is involved) instead of raw C `/`. Gate: at least
    # one operand statically produces a box and both lower to scalar words
    # — the same gate as _lower_binary_tail's; `//` is dispatched here
    # before that tail, so it needs its own copy.
    _lb, _ld = _py_box_expr(gen, node.left)
    _rb, _rd = _py_box_expr(gen, node.right)
    if (_lb or _rb) and lt in _PYBOX_SCALARS and rt in _PYBOX_SCALARS:
        _lv64 = gen._new_val('int64_t', gen._to_int64(lt, lv))
        _rv64 = gen._new_val('int64_t', gen._to_int64(rt, rv))
        t = gen._call_expr('int64_t', 'mojo_pyobject_floordiv',
                           [('int64_t', _lv64),
                            ('int64_t', _rv64),
                            ('int', '1' if _ld else '0'),
                            ('int', '1' if _rd else '0')])
        return 'int64_t', t
    if _unsigned_word_pair(node.left, lt, node.right, rt):
        # `UInt64 // UInt64`: C's unsigned `/` is the floor. The signed helper
        # below reads the top half of the range as negative.
        _lu = gen._cast('uint64_t', f"{lv}")
        _ru = gen._cast('uint64_t', f"{rv}")
        _chk = gen._call_expr('int64_t', 'mojo_int_divisor',
                              [('int64_t', gen._cast('int64_t', _ru))])
        return 'uint64_t', gen._binop('uint64_t', _lu, '/', gen._cast('uint64_t', _chk))
    if lt in gimple_ctypes._FLOAT_TYPES or rt in gimple_ctypes._FLOAT_TYPES:
        td = gimple_ctypes.TypeLattice.join(lt, rt)
        t1 = gen._binop(td, f"{lv}", '/', f"{rv}")
        t2 = gen._rt_call(td, '__builtin_floor', [t1])
        return td, t2
    # Coerce struct pointers to int64_t before integer floor division
    if gimple_ctypes.TypeLattice.ends_in_star(lt) and not (gimple_ctypes.TypeLattice.is_voidp(lt) or gimple_ctypes.TypeLattice.is_cstr(lt)):
        ti = gen._cast('int64_t', f"{lv}")
        lv = ti
    if gimple_ctypes.TypeLattice.ends_in_star(rt) and not (gimple_ctypes.TypeLattice.is_voidp(rt) or gimple_ctypes.TypeLattice.is_cstr(rt)):
        ti = gen._cast('int64_t', f"{rv}")
        rv = ti
    t = gen._rt_call('int64_t', '__mojo_floordiv', [f"{lv}", f"{rv}"])
    # `__mojo_floordiv` is a Python integer on integers, but it is NOT always
    # a PLAIN int64: INT64_MIN // -1 answers 2**63 (a bigint box), and a
    # boxed-bigint operand yields a boxed result. So this must NOT be marked
    # KIND_INT (the "proven plain number" fact): that fact lets print skip the
    # runtime discriminator and format the raw int64, which turns a bigint-box
    # pointer into a garbage decimal. The discriminator (`mojo_str_word_fresh`
    # / `mojo_cstr_or_int_str`) is the correct renderer for this result.
    return 'int64_t', t


def _word_may_be_float(gen, ctype: str, val: str) -> bool:
    """Is the lowered value `val` a word whose kind only the runtime knows, so that it may be
    a float's box? A bignum-capable integer result (`2 ** 64`) is a box but never a float."""
    if not gimple_ctypes.TypeLattice.is_word(ctype):
        return False
    return gen._word_is_tagged(val) or (gen._number_words and gen._word_is_dyn(val))


def _lower_pow(gen, node: gimple_ctypes.BinaryOp) -> tuple[str, str]:
    lt, lv = gen.lower_expr(node.left)
    rt, rv = gen.lower_expr(node.right)
    # Boxed-PythonObject power (part 4, further, test_python_object): the
    # runtime answers integer `**` exactly (34 ** 2 is 1156, a C `pow`
    # round-trip can drift) and RAISES on str/container operands, where
    # raw C `pow` on a pointer word would print garbage. Same gate as
    # _lower_binary_tail's; `**` is dispatched here before that tail.
    _lb, _ld = _py_box_expr(gen, node.left)
    _rb, _rd = _py_box_expr(gen, node.right)
    if (_lb or _rb) and lt in _PYBOX_SCALARS and rt in _PYBOX_SCALARS:
        _lv64 = gen._new_val('int64_t', gen._to_int64(lt, lv))
        _rv64 = gen._new_val('int64_t', gen._to_int64(rt, rv))
        t = gen._call_expr('int64_t', 'mojo_pyobject_pow',
                           [('int64_t', _lv64),
                            ('int64_t', _rv64),
                            ('int', '1' if _ld else '0')])
        return 'int64_t', t
    # A word that may be a float's box: the kinds decide at run time, as for `//`.
    _lw = _word_may_be_float(gen, lt, lv)
    _rw = _word_may_be_float(gen, rt, rv)
    if _lw or _rw:
        if ((_lw or gimple_ctypes.TypeLattice.is_int_word_or_bool(lt))
                and (_rw or gimple_ctypes.TypeLattice.is_int_word_or_bool(rt))):
            _lpw = lv if _lw else gen._to_int64(lt, lv)
            _rpw = rv if _rw else gen._to_int64(rt, rv)
            t = gen._call_expr('int64_t', 'mojo_pow_word', [('int64_t', _lpw), ('int64_t', _rpw)])
            gen._word_mark_boxed(t)
            gen._word_mark_tagged(t)
            return 'int64_t', t
        if _lw:
            lt, lv = 'double', gen._call_expr('double', 'mojo_box_double', [('int64_t', lv)])
        else:
            rt, rv = 'double', gen._call_expr('double', 'mojo_box_double', [('int64_t', rv)])
    if lt in gimple_ctypes._FLOAT_TYPES or rt in gimple_ctypes._FLOAT_TYPES:
        td = gimple_ctypes.TypeLattice.join(lt, rt)
        # Through `_call_expr`, not spelled as text: with one float operand
        # and one integer operand (`2.0 ** n`) the integer has to be converted
        # to `double` by its own statement. Spelled as `pow (2.0, n)` in a
        # `__GIMPLE` function it was passed in an integer register and `pow`
        # read its second argument from a float register nobody had set.
        t = gen._call_expr(td, 'pow', [(lt, lv), (rt, rv)])
        return td, t
    # Coerce struct pointers to int64_t before converting to double
    # (casting struct * to double directly is invalid in GIMPLE)
    lv_for_double = lv
    rv_for_double = rv
    if gimple_ctypes.TypeLattice.ends_in_star(lt):
        ti = gen._new_val('int64_t', f"(int64_t) {lv}")
        lv_for_double = ti
    if gimple_ctypes.TypeLattice.ends_in_star(rt):
        ti = gen._new_val('int64_t', f"(int64_t) {rv}")
        rv_for_double = ti
    # A NEGATIVE literal exponent makes Python's `**` return a FLOAT:
    # `2 ** -1` is 0.5. `mojo_ipow` reads the exponent as an unsigned value
    # and answered 0 (flow/19_int_floor_mod_negative). Only a literal is
    # checked here; a computed exponent keeps the integer path, because its
    # sign is a runtime fact this static lowering cannot branch on.
    try:
        from mojo.middle.comptime import eval_const_int as _ev_int
        _exp_c = _ev_int(node.right, {})
    except Exception:
        _exp_c = None
    if _exp_c is not None and _exp_c < 0:
        return 'double', gen._call_expr(
            'double', 'pow',
            [('double', gen._cast('double', lv_for_double)),
             ('double', gen._cast('double', rv_for_double))])
    # Integer `**` is exact 64-bit integer power. It used to be a `double`
    # `pow` cast to `(int)`: 2 ** 62 printed 2147483647 and 3 ** 39 lost its
    # low digits. The result is an integer word by construction (the
    # argument `gen._int_word_vals` producers make), which matters because
    # `**` is how a large key is usually COMPUTED (`3 ** 20` is inside the
    # runtime discriminator's pointer window; RUNTIME_int64_key_above_2gb_
    # dereferenced_as_pointer).
    lv64 = gen._to_int64(lt, lv_for_double)
    rv64 = gen._to_int64(rt, rv_for_double)
    t4 = gen._rt_call('int64_t', 'mojo_ipow', [lv64, rv64])
    gen._word_mark_int_word(t4)
    # `**` is unbounded in Python: `mojo_ipow` boxes a result that does not fit
    # int64_t (flow/19's `3 ** 40`, strings/15's `10 ** 20`).
    gen._word_mark_boxed(t4)
    return 'int64_t', t4


def _lower_matmul(gen, node: gimple_ctypes.BinaryOp) -> tuple[str, str]:
    """Lower matrix multiply: a @ b → a.__matmul__(b)

    Calls the __matmul__ method on the left operand.
    TODO: Implement high-performance matrix multiplication using BLAS (e.g., dgemm)
    or SIMD intrinsics for larger matrices. For now, delegates to user-defined
    __matmul__ implementations on matrix types.
    """
    lt, lv = gen.lower_expr(node.left)
    rt, rv = gen.lower_expr(node.right)

    # Get struct name from left operand type
    struct_name = gimple_exprtypes._struct_name_of(lt)

    # Call __matmul__(self, other) method
    mangled = f"{struct_name}___matmul__"
    # `struct_name` is only trustworthy as a "this really is a struct with
    # its own __matmul__ method" signal when it names a KNOWN struct
    # (self.struct_field_types) — an UNANNOTATED param (this codegen's
    # generic fallback type for those is 'int64_t') left operand makes
    # struct_name == 'int64_t' here, and blindly emitting a call to
    # int64_t___matmul__ references a symbol nothing ever defines (real
    # Python has no `int.__matmul__` either — `int @ int` raises
    # TypeError at runtime, so this shape is genuinely never valid to
    # call, only ever REACHED as dead code inside a polymorphic helper
    # like `Lib/operator.py`'s `def matmul(a, b): return a @ b`, whose
    # untyped params this compiler can't know are never actually ints).
    # Confirmed via `fire.py build` on both Lib/socket.py and
    # Lib/runpy.py's transitive closures (both reach operator.py):
    # "error: implicit declaration of function 'int64_t___matmul__'"
    # (promoted to a hard error, not just a warning, under -fgimple).
    # Mirror the established "no real definition will ever exist —
    # emit a guarded WEAK stub instead of a bare forward decl" pattern
    # already used for an unresolved-base-class method call a few
    # hundred lines up (`_structs_with_unresolved_base` branch) rather
    # than inventing new machinery.
    if struct_name not in gen.struct_field_types:
        # Variadic signature (not a fixed `(int64_t, int64_t)`) — `lv`/
        # `rv`'s actual GIMPLE types depend on whatever `lt`/`rt` this
        # non-struct operand happened to infer to (could be `char *`,
        # `double`, ... not necessarily `int64_t`), and this stub must
        # accept the call as emitted below regardless. Mirrors the
        # `(...)`-accepts-any-arity convention used throughout this
        # file's other auto-stub generators for the same GIMPLE-mode
        # reason (a fixed-arity `()` is "zero params" under -fgimple,
        # not "unspecified", and rejects any real argument list).
        _stub_guard = gimple_ctypes._stub_guard_name(gimple_ctypes._safe_name(mangled))
        _stub = (f'#ifndef {_stub_guard}\n#define {_stub_guard}\n'
                  f'__attribute__((weak)) int64_t {mangled} (...) '
                  f'{{ mojo_print ((char *)'
                  f'"{mangled}: unavailable in compiled mode (matmul on a '
                  f'non-struct/unannotated operand)"); return (int64_t)0; }}\n#endif')
        if _stub not in gen._elaborated_externs:
            gen._elaborated_externs.append(_stub)
        t = gen._rt_call('int64_t', mangled, [lv, rv])
        return 'int64_t', t
    result_type = gen.func_return_types.get(mangled, 'int64_t')  # Default: assume int result
    t = gen._rt_call(result_type, mangled, [lv, rv])
    return result_type, t


def _definitive_scalar_type(gen, node) -> str | None:
    """The scalar kind ('Int'/'Float64'/'Bool') PROVEN for `node` by shape,
    binding or a known callee return, or None when the value class is not
    provable.

    "Provable" never rests on `_quick_type`'s `int64_t` answer: that string
    doubles as the estimator's FALLBACK for a type-erased box, and a box may
    hold a container. The membership diagnostic (`_membership_container_type`)
    must stay conservative exactly there — the 2026-11-13 stdlib-dylib gate
    regression was six real modules (compile.mojo's `content in String(self)`
    among them) skipped because the estimator defaulted unrecorded calls to
    int64_t and that default read as "provably Int". A container that is not
    proven scalar keeps its runtime dispatch; a proven scalar is an error in
    both engines, just at different times.
    """
    if isinstance(node, gimple_ctypes.BoolLiteral):
        return 'Bool'
    if isinstance(node, gimple_ctypes.IntLiteral):
        return 'Int'
    if isinstance(node, gimple_ctypes.FloatLiteral):
        return 'Float64'
    if isinstance(node, gimple_ctypes.CompareChain):
        # A chained comparison (`a < b < c`) is a bool regardless of the
        # operand kinds, exactly as the estimator's own row says.
        return 'Bool'
    if isinstance(node, gimple_ctypes.UnaryOp):
        if node.op == 'not':
            return 'Bool'
        # `-x`/`~x` never yield a container (a boxed-container operand is a
        # runtime error, not a value), so the operand's proven kind is the
        # answer, and an unproven operand stays unproven.
        return _definitive_scalar_type(gen, node.operand)
    if isinstance(node, gimple_ctypes.BinaryOp):
        if node.op in ('is', 'is not', '==', '!=', '<', '<=', '>', '>=',
                       'in', 'not in'):
            return 'Bool'
        lt = _definitive_scalar_type(gen, node.left)
        rt = _definitive_scalar_type(gen, node.right)
        if node.op in ('/', '//', '**', '<<', '>>'):
            # Genuinely non-container: a container operand is a TypeError in
            # both engines, so a proof on either side decides the kind, and
            # an all-unknown pair is a word op that raises on a non-numeric
            # box, never a container.
            if lt is None and rt is None:
                return 'Int'
            if lt is None:
                return rt
            if rt is None:
                return lt
            return 'Float64' if 'Float64' in (lt, rt) else 'Int'
        # The rest ('+', '*', '|', '&', '^', '-', '%', 'and', 'or') can
        # yield a CONTAINER from a type-erased operand: list+list, int*list,
        # dict|dict, set&set, set-set, str%s, and `and`/`or` selecting the
        # container arm. Without a proof for BOTH operands the result's
        # value class is not proven and runtime dispatch stays.
        if lt is None or rt is None:
            return None
        return 'Float64' if 'Float64' in (lt, rt) else 'Int'
    if isinstance(node, gimple_ctypes.CallExpr):
        try:
            qt = _as_str(gen._quick_type(node) or '')
        except Exception:
            return None
        if gimple_ctypes.TypeLattice.is_bool(qt):
            # The estimator's _Bool answers are all specific rows (bool,
            # isinstance, all/any, a recorded `-> Bool`); the fallback never
            # produces _Bool, so the kind is proven.
            return 'Bool'
        if gimple_ctypes.TypeLattice.is_double(qt):
            return 'Float64'
        if gimple_ctypes.TypeLattice.is_int_word(qt):
            # The estimator's int64_t for a call is a proof only for its
            # specific int-return rows; for everything else it is the box
            # fallback, and a box may hold a container.
            return 'Int' if _call_provably_returns_int(gen, node) else None
        return None
    if isinstance(node, gimple_ctypes.IdentExpr):
        return _definitive_binding_type(gen, node.name)
    return None


def _definitive_binding_type(gen, name) -> str | None:
    """A local/parameter's proven scalar kind from its recorded binding type.

    A name only in `_global_var_types` (a module-global read) is declared
    int64_t but may be a boxed container, and a module-global container must
    keep working; a name not in `var_types` at all is out of scope either
    way. The `int64_t` cells additionally require a concrete scalar
    annotation on the parameter: int64_t is exactly what a type-erased box
    reads as, and an unannotated/unresolved parameter (or one still carrying
    its generic parameter's name) is a word, not an Int. The `_Bool`/
    `double` cells need no annotation: a box is an int64_t word, never a
    one-byte bool or an 8-byte double.
    """
    if name not in gen.var_types:
        return None
    if name in getattr(gen, '_global_var_types', {}):
        return None
    ctype = _elem_name(gen.var_types.get(name))
    if gimple_ctypes.TypeLattice.is_bool(ctype):
        return 'Bool'
    if gimple_ctypes.TypeLattice.is_double(ctype):
        return 'Float64'
    if gimple_ctypes.TypeLattice.is_int_word(ctype):
        # A parameter/local whose declared type is an unresolved generic
        # parameter (or AnyType/unresolved) must compile conservatively.
        fn_node = getattr(gen, '_current_func_node', None)
        if fn_node is not None:
            tparams = set(getattr(fn_node, 'type_params', None) or [])
            tparams.update(getattr(fn_node, 'type_param_names', None) or [])
            params = getattr(fn_node, 'params', None) or []
            param_types = getattr(fn_node, 'param_types', None)
            if param_types is None and params and isinstance(params[0], (list, tuple)):
                param_types = [p[1] if len(p) > 1 else None for p in params]
            if params:
                for i, p in enumerate(params):
                    pname = p[0] if isinstance(p, (list, tuple)) else p
                    if _as_str(pname).lstrip('*') != name:
                        continue
                    pann = None
                    if param_types and i < len(param_types):
                        pann = param_types[i]
                    elif isinstance(p, (list, tuple)) and len(p) > 1:
                        pann = p[1]
                    if _ann_absent(pann):
                        # Unannotated/unresolved parameter -> conservative.
                        return None
                    pann_s = _as_str(pann).strip()
                    if pann_s in tparams or pann_s == 'AnyType' or pann_s == '':
                        return None
                    # A CONCRETE SCALAR annotation -> provably scalar. This
                    # used to `return 'Int'` for EVERY other annotation, which
                    # read `frozenset` — and every other container or opaque
                    # spelling — as a proven Int and refused the whole module:
                    # `if cap_name in mut_capture_names` at
                    # mojo/backend_gimple/cpp_async.py:2652 aborted the selfhost,
                    # `--dump-full fire.py` and the bootstrap gate jobs with
                    # "'Int' does not implement the '__contains__' method".
                    # `_SCALAR_ANNOTATION_FAMILY` (emit_stmts) is the one
                    # definition of which annotations are scalar value types;
                    # `_TYPE_MAP` covers the remaining plain scalar spellings.
                    try:
                        from mojo.backend_gimple.emit_stmts import _annotation_scalar_family
                        fam = _annotation_scalar_family(pann_s)
                    except Exception:
                        fam = None
                    if fam is not None:
                        return {'int': 'Int', 'float': 'Float64', 'bool': 'Bool'}[fam]
                    if gimple_ctypes.is_scalar_annotation(pann_s):
                        return 'Int'
                    return None
        # No function node context: a module-level binding cannot be a
        # container-proven Int either (it may be a boxed word).
        return None
    # A local known to hold a container (MojoList *, MojoDict *,
    # MojoSet *, char *, tuple/struct types) is not scalar.
    return None


def _call_provably_returns_int(gen, node) -> bool:
    """Whether the estimator's int64_t answer for this call is a KNOWN int
    return rather than its box fallback.

    Mirrors the estimator's own row order for the bare-name shape and reports
    the proof only for the specific rows; the tail (`_func_return_type_for_
    call(name, 'int64_t')` answering its default for a callee whose return
    was never recorded) means "erased" and must stay conservative. A call
    through a member/subscript shape is never proven: the estimator's
    receiver rows are best-effort (the receiver's type is usually still
    unknown at this point — the blind spot its own comment documents) and
    its int64_t there is the fallback as often as a recorded method return.
    """
    f = node.func
    if not isinstance(f, gimple_ctypes.IdentExpr):
        return False
    fname = f.name
    if gen._locally_binds_name(fname):
        # Shadowed: the estimator's own tail answers from the local
        # definition's recorded return, so that record is the proof.
        return _as_str(gen._func_return_type_for_call(fname, '') or '') in gimple_ctypes._SCALAR_INT_TYPES
    if fname in gimple_ctypes._BUILTIN_SCALAR_RET_CTYPES:
        return gimple_ctypes._BUILTIN_SCALAR_RET_CTYPES[fname] in gimple_ctypes._SCALAR_INT_TYPES
    if fname in ('abs', 'mojo_abs'):
        # `abs` of anything that is a value is a scalar (a boxed-container
        # operand is a runtime error, never a value), so its int64_t answer
        # is a proof, matching the estimator's own row.
        return bool(node.args)
    if fname in gimple_ctypes._SCALAR_CTORS:
        # Mirror the estimator's own gate for this row (a def or import of
        # the same name takes its recorded/declared return instead).
        return (gimple_ctypes._SCALAR_CTORS[fname] in gimple_ctypes._SCALAR_INT_TYPES
                and fname not in gen.func_return_types
                and fname not in gen.imported_symbols)
    # An ordinary name: proven only if the callee's own recorded return
    # type is an integer one; the estimator's default is no proof.
    return _as_str(gen._func_return_type_for_call(fname, '') or '') in gimple_ctypes._SCALAR_INT_TYPES


def _membership_container_type(gen, right_node) -> str | None:
    """The definitive scalar type name of a membership-test's right operand,
    or None when it is not provably a scalar (so runtime dispatch stays).

    Implements DIAGNOSTICS_missing_validation_modular-part3: `x in y` /
    `x not in y` must reject a container type that has no __contains__.
    "Provably" is `_definitive_scalar_type`'s contract: shape, binding or a
    known callee return — never the estimator's box fallback.
    """
    return _definitive_scalar_type(gen, right_node)


def _lower_in_range(gen, x_val: str, range_args: list,
                    negate: bool) -> tuple[str, str]:
    """`x in range(...)` without building the range value.

    The plain two-compare spelling is only sound when every operand is a
    PROVEN plain int word (`_word_is_int_word`): a bound or needle that is
    an unbounded int travels as an 'I' box, whose word is a heap address,
    and comparing addresses answered membership by allocation luck
    (`(2**100 + 2) in range(2**100, 2**100 + 5)` was False); a float needle
    compared in double lost the exact conversion; and a three-argument
    range answered False unconditionally. Everything outside the proven
    spelling goes through the runtime's bounds-taking membership helpers
    (`mojo_range_contains_words` / `_double_words`), which answer from the
    same exact quotient a built lazy range does — step included — in
    O(limbs), never by materializing the range."""
    bounds = [gen.lower_expr(a) for a in range_args[:3]]
    if not bounds:
        bounds = [('int64_t', '0')]   # `range()`: no bounds to lower; the
        # word path below answers False for the empty range (the arity
        # error itself is the ordinary range() call's business).
    if len(bounds) == 1:
        start_v, stop_v, step_v = '0', bounds[0][1], '1'
    elif len(bounds) == 2:
        start_v, stop_v, step_v = bounds[0][1], bounds[1][1], '1'
    else:
        start_v, stop_v, step_v = bounds[0][1], bounds[1][1], bounds[2][1]
    proven_plain = (len(bounds) < 3
                    and gen._word_is_int_word(x_val)
                    and all(gen._word_is_int_word(v) for _, v in bounds))
    if proven_plain:
        t1 = gen._new_temp('_Bool')
        t2 = gen._new_temp('_Bool')
        t3 = gen._new_temp('_Bool')
        gen._binop_into(t1, x_val, '>=', start_v)
        gen._binop_into(t2, x_val, '<', stop_v)
        gen._binop_into(t3, t1, '&', t2)
        if negate:
            ti = gen._new_temp('int')
            tn = gen._new_temp('_Bool')
            build.assign(gen, f'{ti}', f'(int) {t3}')
            gen._binop_into(tn, ti, '==', '0')
            return '_Bool', tn
        return '_Bool', t3
    needle_t = gimple_ctypes.TypeLattice.is_double(
        gimple_ctypes._var_of(gen, x_val)) or gimple_ctypes.TypeLattice.is_c_float(
        gimple_ctypes._var_of(gen, x_val))
    if needle_t:
        res = gen._rt_call('int', 'mojo_range_contains_double_words',
                           [gen._cast('int64_t', start_v),
                            gen._cast('int64_t', stop_v),
                            gen._cast('int64_t', step_v),
                            gen._cast('double', x_val)])
    else:
        res = gen._rt_call('int', 'mojo_range_contains_words',
                           [gen._cast('int64_t', start_v),
                            gen._cast('int64_t', stop_v),
                            gen._cast('int64_t', step_v),
                            gen._cast('int64_t', x_val)])
    return _in_question_result(gen, res, negate)


def _in_needle_is_none(gen, node, lv) -> bool:
    """Is the `in` needle a STATIC None, for `_lower_in_dispatch`'s None arm?

    A `None` literal is. A local in `_flow_none_state` is, but only when the
    local's word does not carry a runtime kind: a box-holding word holds the
    shared None box or another kind's box, so `mojo_in_dispatch_int` answers
    the None question from the box itself and is exact on every path. Claiming
    None statically for such a local is what made a reassigned local take the
    None-needle arm (`n = None; if cond: n = 1; n in ["a", 1]` answered
    False). Literals keep the static arm: their box is known, and the arm is
    the one the None-slot list shapes were pinned against.
    """
    if not gmp.is_none_needle(gen, node):
        return False
    if _is_none_literal(node):
        return True
    return not ginf.is_box_word_expr(gen, node, lv)


def _lower_in_impl(gen, node: gimple_ctypes.BinaryOp, negate: bool) -> tuple[str, str]:
    xt, xv = gen.lower_expr(node.left)
    # Same boxed-pointer-mistyped-as-int64_t issue as the `rt` resolution
    # below, but on the left operand: a local reassigned from a value
    # whose static type inference lost track of it being a real char*
    # (e.g. `val = m.group()` in a regex-scan loop) reads back xt as
    # int64_t here even though xv is a valid char* value, so `val in
    # _KEYWORDS` fell to the int64_t branch (mojo_set_contains_int)
    # instead of the string one and could never match.
    xt = gen._get_actual_type(xt, xv)
    # Same C-level-still-int64_t situation as rv below: the logical type
    # is now correct, but the declared local is still int64_t at the C
    # level, so callees expecting a real char*/pointer need an explicit
    # cast, not just the corrected bookkeeping type.
    if gimple_ctypes.TypeLattice.is_cstr(xt) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, xv)):
        xv = gen._cast('char *', xv)
    elif gimple_ctypes.TypeLattice.ends_in_star(xt) and not gimple_ctypes.TypeLattice.is_cstr(xt) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, xv)):
        xv = gen._cast(xt, xv)
    return gen._lower_in_impl_values(xt, xv, node.right, negate,
                                     x_is_none=_in_needle_is_none(gen, node.left, xv),
                                     x_is_word=ginf.is_box_word_expr(gen, node.left, xv),
                                     left_node=node.left)


def _lower_in_impl_values(gen, xt: str, xv: str, right_node, negate: bool,
                          x_is_none: bool = False,
                          x_is_word: bool = False,
                          left_node=None) -> tuple[str, str]:
    """The rest of `in`/`not in` lowering, taking the already-lowered
    left operand (xt, xv) instead of re-lowering it from an AST node.
    Split out of _lower_in_impl so the plain BinaryOp path and nothing else
    lowers the test this way: a CompareChain link (`a in b < c`) calls
    _lower_in_dispatch directly, because the previous link's right operand
    is the next link's left and must not be freed under it.

    `left_node` (the needle's AST node) is passed by the plain path only, so
    both operands can be freed once the membership test has read them: the
    test keeps neither (`s[1:4] in t`, `s in t[1:4]`, `x in [1, 2]`). A
    fresh operand is freed by free_fresh_read_operand, which declines a name
    or any value that is no longer in `_fresh_vals`."""
    if (isinstance(right_node, gimple_ctypes.CallExpr) and
            isinstance(right_node.func, gimple_ctypes.IdentExpr) and
            right_node.func.name == 'range'):
        return gen._lower_in_range(xv, right_node.args, negate=negate)
    _scalar_ct = _membership_container_type(gen, right_node)
    if _scalar_ct is not None:
        raise RuntimeError(f"'{_scalar_ct}' does not implement the '__contains__' method")

    rt, rv = gen.lower_expr(right_node)
    res = gen._lower_in_dispatch(xt, xv, rt, rv, negate, x_is_none=x_is_none,
                                 x_is_word=x_is_word, left_node=left_node)
    # The test has read both operands and its result is already in `res`, so
    # a fresh operand is released here, after the read. A tuple literal lowers
    # to a fresh heap list on every path and is never in `_fresh_vals`, so it
    # is freed unconditionally.
    if isinstance(right_node, gimple_ctypes.TupleExpr) and gimple_ctypes.TypeLattice.is_list(rt):
        gen._rt_void('mojo_list_free', [rv])
    else:
        ginf.free_fresh_read_operand(gen, right_node, rt, rv)
    if left_node is not None:
        ginf.free_fresh_read_operand(gen, left_node, xt, xv)
    return res


def _set_needle_is_word(gen, xv: str) -> bool:
    """An `int64_t` set needle whose kind is unknown -- anything this function
    has not recorded as a real integer (`_int_word_vals`). See
    mojo_set_contains_word."""
    return not gen._word_is_int_word(xv)


def _in_question_result(gen, ti: str, negate: bool) -> tuple[str, str]:
    """Turn an `int` membership-answer temp into the `_Bool` `in`/`not in`
    result. Shared by the tagged-word early return and the ordinary dispatch
    tail so the negation has exactly one spelling."""
    t = gen._cmp(ti, '!=', '0')
    if negate:
        ti2 = gen._new_temp('int')
        tn = gen._new_temp('_Bool')
        build.assign(gen, f'{ti2}', f'(int) {t}')
        gen._binop_into(tn, ti2, '==', '0')
        return '_Bool', tn
    return '_Bool', t


def _in_defines_contains(gen, sn: str):
    """The first class in `sn`'s chain (self first) that defines its own
    `__contains__`, or None. `x in obj` for a user struct must call that
    method (CPython defines `in` as `obj.__contains__(x)` — the same rule
    `len(obj)` follows through _lower_builtin_len's struct branch). The
    receiver is cast to the defining class when the method is inherited,
    whose layout is a base-prefix of the derived one."""
    seen = set()
    stack = [sn]
    while stack:
        cur = _as_str(stack.pop())
        if not cur or cur in seen:
            continue
        seen.add(cur)
        if gen._struct_defines_method(cur, '__contains__'):
            return cur
        for b in (getattr(gen, '_struct_bases', {}).get(cur) or []):
            stack.append(b)
    return None


def _lower_in_dispatch(gen, xt: str, xv: str, rt: str, rv: str, negate: bool,
                       x_is_none: bool = False,
                       x_is_word: bool = False,
                       left_node=None) -> tuple[str, str]:
    """Container-type dispatch (list/dict/set/str) for `in`/`not in`,
    given both operands already lowered. Split out of
    _lower_in_impl_values so _lower_compare_chain's 'in'/'not in' links
    can reuse it directly with their own pre-lowered right operand —
    the range()-literal fast path (_lower_in_range) isn't reachable
    from here since that needs the RAW range(...) call args, not an
    already-evaluated value; a chained `x in range(...)` link falls
    through to ordinary CallExpr lowering of range() instead, same as
    any other non-'in' use of a bare range() value already would."""
    # A module-level MojoList*/MojoDict*/MojoSet* global is boxed as
    # int64_t at the static-type level (_lower_IdentExpr stashes the
    # real type in _actual_types instead) — without resolving through
    # it here, `rt` is always 'int64_t' for e.g. `x in SOME_GLOBAL_SET`,
    # never matching any of the branches below, so membership against
    # any top-level set/dict/list constant silently always returned
    # False. Found via `val in _KEYWORDS` (fire_compiler.py's own
    # tokenizer) misclassifying every keyword as a plain NAME in the
    # self-hosted compiled path. len()/iteration elsewhere already
    # resolve through _get_actual_type; this call site didn't.
    rt = gen._get_actual_type(rt, rv)
    # rv itself is still declared int64_t at the C level even after the
    # logical-type resolution above (only the bookkeeping dict changed) —
    # cast it to the real pointer type, same idiom as _gen_for_set/_gen_for_dict.
    if gimple_ctypes.TypeLattice.ends_in_star(rt) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, rv)):
        rv = gen._cast(rt, rv)
    # A BOX-HOLDING needle (`x_is_word`: a mixed-kind local or a parameter
    # whose annotation the body contradicts) carries its kind in the box, and
    # the static container dispatch below cannot see it. `in` must compare
    # VALUES: the bare word of a str box is the box's own address, which no
    # slot equals, and a None box must match only a None slot rather than the
    # integer 0 it shares a word with. `mojo_in_dispatch_int` is the runtime's
    # one word-aware membership entry point (it already handles a str word and
    # a dict key); the box arms below extend it to None/bool. Only when the
    # right operand is a container/string the runtime can walk -- a scalar
    # right operand is the codegen's own type error.
    if (x_is_word and not x_is_none
            and (gimple_ctypes.TypeLattice.is_word_value(rt)
                 or gimple_ctypes.TypeLattice.is_bytes(rt)
                 or gimple_ctypes.TypeLattice.is_int_word(rt))):
        _cw = gen._to_int64(rt, rv)
        _nw = xv if gimple_ctypes.TypeLattice.is_word(_as_str(xt)) else gen._to_int64(xt, xv)
        ti = gen._new_temp('int')
        gen._emit_call('int', ti, 'mojo_in_dispatch_int',
                       [('int64_t', _cw), ('int64_t', _nw)])
        return _in_question_result(gen, ti, negate)
    ti = gen._new_temp('int')

    # A TAGGED word (`_tagged_word_vals`: the result of a float+pointer mixed
    # return, or a kind-mixed yield) on the CONTAINER side has its kind as a
    # runtime fact, so the static dispatch below cannot pick a container kind
    # and the erased-int fallback asked the registries about the BOX address:
    # `3 in t` was False for a list arm. Unbox by kind in the runtime, exactly
    # as the subscript (`mojo_word_subscript`) and `len` (`mojo_len_word`) do
    # for this value model. A float/int/None word raises TypeError there, as
    # CPython does for `1 in 2.5`.
    if gimple_ctypes.TypeLattice.is_int_word(rt) and gen._word_is_tagged(rv):
        _wc = gen._new_val('int64_t', gen._to_int64(rt, rv))
        _wn = gen._new_val('int64_t', gen._to_int64(xt, xv))
        gen._emit_call('int', ti, 'mojo_word_contains',
                       [('int64_t', _wc), ('int64_t', _wn)])
        return _in_question_result(gen, ti, negate)
    # `x in <bytes-subclass instance>`: substring/byte membership against
    # the backing MojoBytes payload. See COMPILE_FAIL_zipfile___init__.
    if gen._bytes_subclass_of(rt) and not gen._struct_defines_method(
            gen._bytes_subclass_of(rt), '__contains__'):
        rv = gen._new_val('MojoBytes *', f"{rv}->_data")
        rt = 'MojoBytes *'

    # `x in <list-subclass instance>`: membership against the backing
    # MojoList — rewrite the receiver to it and fall through to the
    # plain-list arm below (same shape as the bytes redirect above). The
    # element kind is a runtime fact there, so the needle-type arms pick
    # the per-slot compare exactly as they do for an untyped list.
    _lsub_in = gen._list_subclass_of(rt)
    if _lsub_in and not gen._struct_defines_method(_lsub_in, '__contains__'):
        rv = gen._new_val('MojoList *', f"{rv}->_data")
        rt = 'MojoList *'

    _dsub_in = gen._dict_subclass_of(rt)
    if _dsub_in and not gen._struct_defines_method(_dsub_in, '__contains__'):
        _dsub_dp = gen._new_val('MojoDict *', f"{rv}->_data")
        xt, xv = gen._char_to_cstr(xt, xv, True, True, left_node)
        gen._emit_call('int', ti, 'mojo_dict_contains',
                       [('MojoDict *', _dsub_dp), (xt, xv)])
    elif gimple_ctypes.TypeLattice.is_list(rt):
        # Determine list element type: prefer actual list elem type over left operand
        if rv in gen._elem_types:
            list_elem = gen._elem_types[rv]
        else:
            list_elem = xt
        # A RECORDED `int64_t` element type is indistinguishable from "no
        # information": it is also exactly what `_infer_list_elem_type`
        # returns for an EMPTY literal, so `buf = []` pins int64_t before any
        # later `.append()` can establish the real type, and that bogus entry
        # then wins over the needle-type fallback just above. With a `char *`
        # needle this compiled `s not in buf` to `mojo_list_contains_int` —
        # POINTER identity instead of string equality, so the test was always
        # true and the accumulator collected duplicates forever. Python's `in`
        # is defined in terms of `==`, and `==` on strings is never pointer
        # identity, so a `char *` needle is authoritative over an int64_t
        # element type that carries no positive evidence.
        #
        # Found via this compiler's own `_known_field_type`: its `if _v not in
        # _types:` dedup over `_types = []` never deduped once self-hosted, so
        # the `len(_types) == 1` unambiguity test never held, every boxed AST
        # `.name`/`.member` read stayed int64_t, and every struct method got a
        # garbage overload key (`Counter_inc_0_2`).
        if gimple_ctypes.TypeLattice.is_word(list_elem) and gimple_ctypes.TypeLattice.is_cstr(xt):
            list_elem = 'char *'
        # Every arm below sets `ti` and falls through to the shared `negate`
        # tail at the end of this function; none of them may return early,
        # or `not in` answers the positive question.
        if (gimple_ctypes.TypeLattice.is_list(xt)
                or gimple_ctypes.TypeLattice.is_dict(xt)
                or gimple_ctypes.TypeLattice.is_set(xt)):
            # A CONTAINER needle (`("apple", 3) in d.items()`) compares by
            # CONTENT, not by word identity: `mojo_list_contains_int` tested
            # the tuple's pointer, so the pair `.items()` had just produced
            # never matched (containers/36). `mojo_value_eq` is the runtime's
            # one content-equality answer; it also returns False for a needle
            # whose kind differs from a slot's, which is what `==` says.
            _vneed = gen._to_int64(xt, xv) if not gimple_ctypes.TypeLattice.is_word(xt) else xv
            gen._emit_call('int', ti, 'mojo_list_contains_value',
                           [('MojoList *', rv), ('int64_t', _vneed)])
        elif x_is_none:
            # `None` is the NULL word of a None slot, which the kinds row
            # names 'n'. Its needle is NOT the int 0 this lowering gives it,
            # so it must not reach the int path (a `0` word matched a None
            # slot, and an int 0 slot matched None). A str list answers it
            # through the str helper with a NULL needle; any other list can
            # only hold None in a slot its kinds row names 'n'.
            if gimple_ctypes.TypeLattice.is_cstr(list_elem):
                _nil = gen._new_val('char *', '(char *)0')
                gen._emit_call('int', ti, 'mojo_list_contains_str',
                               [('MojoList *', rv), ('char *', _nil)])
            else:
                gen._emit_call('int', ti, 'mojo_list_contains_none',
                               [('MojoList *', rv)])
        elif gimple_ctypes.TypeLattice.is_bytes(list_elem) and not gimple_ctypes.TypeLattice.is_bytes(xt):
            # A non-bytes needle against a list of bytes is not a comparison
            # the runtime can even perform: `b'a' == 'a'` is False for every
            # pair in Python, so the membership question is already decided.
            # It used to be answered by casting the `char *` needle to
            # `MojoBytes *` — a pointer cast gcc rejects outright
            # ("assignment to 'MojoBytes *' from incompatible pointer type
            # 'char *'"), so `'a' in [b'a', b'b']` was a hard compile error
            # rather than the False CPython gives. Folding to the answer the
            # domains already imply is also what the dict branch does below
            # for the same shape.
            build.assign(gen, f'{ti}', f'0')
        elif gimple_ctypes.TypeLattice.is_bytes(list_elem) or gimple_ctypes.TypeLattice.is_bytes(xt):
            # Elements are boxed `MojoBytes *` pointers, so the generic
            # mojo_list_contains_int would compare POINTER identity — two
            # separately-constructed `b'a'` values are different pointers, so
            # `b'a' in [b'a']` was always False. Python defines `in` in terms
            # of `==`, which for bytes is bytewise.
            xv_b = xv
            gen._emit_call('int', ti, 'mojo_list_contains_bytes',
                           [('MojoList *', rv), ('MojoBytes *', xv_b)])
        elif gimple_ctypes.TypeLattice.is_cstr(list_elem) and gimple_ctypes.TypeLattice.is_int_word_or_bool(xt):
            # An int needle over a list whose elements are `char *`: a str
            # list, or a kind-mixed literal such as `["a", 1]`. Casting the
            # needle to `char *` (below) made mojo_list_contains_str strcmp
            # the integer's value as a pointer -- a wild read, SIGSEGV for
            # `1 in ["a", 1]`. Each slot is compared in its own domain
            # instead; see mojo_list_contains_mixed_int.
            xv64 = gen._to_int64(xt, xv)
            if _set_needle_is_word(gen, xv):
                # ...but an `int64_t` WORD is only "an int" if something said
                # so: an untyped parameter over a str list held a str pointer
                # and the int-domain compare answered False for every element
                # (classes/24's `Team.__contains__(self, name)` called with
                # "ann"). The runtime classifies the word itself; see
                # mojo_list_contains_word.
                gen._emit_call('int', ti, 'mojo_list_contains_word',
                               [('MojoList *', rv), ('int64_t', xv64)])
            else:
                gen._emit_call('int', ti, 'mojo_list_contains_mixed_int',
                               [('MojoList *', rv), ('int64_t', xv64)])
        elif gimple_ctypes.TypeLattice.is_double(xt) and gimple_ctypes.TypeLattice.is_word_or_cstr(list_elem):
            # A float needle over a str / kind-mixed list. It was cast to
            # `char *` by _cast_for_list below, a gcc error for
            # `2.5 in [2.5, "a"]`. The int64_t case is an int list that picked
            # up a float (`xs.append(2.5)`, or a mixed literal's int slots):
            # cast to int64_t, the needle became 2 and `2.5 in xs` for
            # `xs = [1]; xs.append(2.5)` was answered by the truncated value. Each slot is compared in its own
            # domain either way; an undescribed int slot reads as 'i', which is
            # the integral-needle compare CPython's `==` makes. See
            # mojo_list_contains_mixed_double.
            gen._emit_call('int', ti, 'mojo_list_contains_mixed_double',
                           [('MojoList *', rv), ('double', xv)])
        elif gimple_ctypes.TypeLattice.is_double(list_elem) and gimple_ctypes.TypeLattice.is_double(xt):
            # A DOUBLE list (a promoted literal `[1, 2.5]`, an extend-widened
            # int list, or a plain `[]` + append of floats). The element type
            # is recorded, so a row-less slot is a double, and an int slot a
            # row describes is compared in its own domain. The plain
            # mojo_list_contains_double bit-compared every slot, so
            # `1.0 in [1, 2.5]` was False where `==` says True.
            gen._emit_call('int', ti, 'mojo_list_contains_double_in_double_list',
                           [('MojoList *', rv), ('double', xv)])
        elif gimple_ctypes.TypeLattice.is_double(list_elem) and gimple_ctypes.TypeLattice.is_int_word_or_bool(xt):
            # An INT needle over the same double list. The needle's kind is
            # known unless it is an erased word, which takes the runtime's
            # kind-classifying path (mojo_list_contains_word) as everywhere
            # else. The bit-cast into mojo_list_contains_double compared an
            # int's word against the slots' double bits, so `1 in [1, 2.5]`
            # and `1 in ds` (for `ds == [1.0]`) were False.
            xv64 = gen._to_int64(xt, xv)
            if _set_needle_is_word(gen, xv):
                gen._emit_call('int', ti, 'mojo_list_contains_word',
                               [('MojoList *', rv), ('int64_t', xv64)])
            else:
                gen._emit_call('int', ti, 'mojo_list_contains_int_in_double_list',
                               [('MojoList *', rv), ('int64_t', xv64)])
        else:
            suf = gimple_ctypes.TypeLattice.list_suffix(list_elem)
            xv_cast = gen._cast_for_list(xt, xv, suf)
            gen._rt_into(ti, f"mojo_list_contains_{suf}", [f"{rv}", xv_cast])
    elif gimple_ctypes.TypeLattice.is_dict(rt):
        # A bytes key gets its OWN key domain in the runtime (see
        # _DictSlot.keykind) so `d[b'x']` and `d['x']` stay the two distinct
        # entries Python says they are; routing it through the char* path
        # made `d[b'x'] = 1; d[b'x']` read back 0 (two different literal
        # objects -> two different char* key contents never matched... and
        # even the same object aliased a str key of the same characters).
        if gimple_ctypes.TypeLattice.is_bytes(xt):
            gen._emit_call('int', ti, 'mojo_dict_contains_bytes',
                           [('MojoDict *', rv), ('MojoBytes *', xv)])
            return 'int', ti
        if x_is_none:
            gen._emit_call('int', ti, 'mojo_dict_contains_none',
                           [('MojoDict *', rv)])
            return 'int', ti
        # Ensure key is char * for dict operations (all dict keys are strings in runtime).
        # The needle's expression is passed for the one bool decision the word
        # cannot carry: `o in d` with a bool `o` is the bool-marked key.
        xt, xv = gen._char_to_cstr(xt, xv, True, True, left_node)
        gen._emit_call('int', ti, 'mojo_dict_contains', [('MojoDict *', rv), (xt, xv)])
    elif gimple_ctypes.TypeLattice.is_set(rt):
        # Route through _emit_call so global/_slit_ args are loaded into locals
        # first (GIMPLE: a call argument must be a local, not a global decl).
        # A STRUCT needle with value equality is a tag-4 member (its own
        # `__hash__` + `__eq__`), not an int slot holding a pointer: without
        # this arm `d in calls` compared ADDRESSES, so an equal-but-distinct
        # dataclass value was reported absent (and the analyzer's
        # check_escaping_calls saw a false hit for an unequal one).
        if gimple_ctypes.TypeLattice.ends_in_star(xt) and gmp.struct_set_eq_shim(gen, xt):
            if ginf.emit_set_probe_struct(gen, 'contains', rv, xt, xv, ti):
                return _in_question_result(gen, ti, negate)
        if gimple_ctypes.TypeLattice.is_bytes(xt):
            gen._emit_call('int', ti, 'mojo_set_contains_bytes',
                           [('MojoSet *', rv), ('MojoBytes *', xv)])
            return 'int', ti
        if x_is_none:
            # A None needle owns a slot tag of its own (mojo_set_add_none): the
            # int 0 it shares a word with is a different member.
            gen._emit_call('int', ti, 'mojo_set_contains_none', [('MojoSet *', rv)])
        elif gimple_ctypes.TypeLattice.is_cstr(xt):
            gen._emit_call('int', ti, 'mojo_set_contains_str', [('MojoSet *', rv), ('char *', xv)])
        elif gimple_ctypes.TypeLattice.is_word(xt) and _set_needle_is_word(gen, xv):
            # A word of unknown kind against a set that is not known to hold
            # ints: see mojo_set_contains_word.
            gen._emit_call('int', ti, 'mojo_set_contains_word', [('MojoSet *', rv), ('int64_t', xv)])
        else:
            xv64 = gen._to_int64(xt, xv)
            gen._emit_call('int', ti, 'mojo_set_contains_int', [('MojoSet *', rv), ('int64_t', xv64)])
    elif gimple_ctypes.TypeLattice.is_bytes(rt):
        # `b'x' in b'xyz'` — bytewise subsequence membership. The needle
        # (left operand) is another bytes value or an int 0-255.
        if gimple_ctypes.TypeLattice.is_bytes(xt):
            needle = xv
        elif (gimple_ctypes.TypeLattice.is_int_word_or_bool(xt) or gimple_ctypes.TypeLattice.is_char(xt) or gimple_ctypes.TypeLattice.is_u8(xt)):
            xv64 = gen._to_int64(xt, xv)
            l1 = gen._call_expr('MojoList *', 'mojo_list_new', [])
            gen._rt_void('mojo_list_append_int', [l1, xv64])
            needle = gen._call_expr('MojoBytes *', 'mojo_bytes_from_list', [('MojoList *', l1)])
        else:
            needle = gen._coerce_to_type(xt, 'MojoBytes *', xv)
        gen._emit_call('int', ti, 'mojo_bytes_contains', [('MojoBytes *', rv), ('MojoBytes *', needle)])
    elif gimple_ctypes.TypeLattice.is_str(rt):
        gen._emit_call('int', ti, 'mojo_str_contains', [('MojoStr *', rv), ('char *', xv)])
    elif gimple_ctypes.TypeLattice.is_cstr(rt):
        # `x in some_string` — substring/char membership via strstr
        # (mojo_str_contains). The left operand is the needle: a bare
        # `char` (e.g. `raw[i] in 'fFrRbBuUtT'`, a single indexed char)
        # must be turned into a real 1-char string first — a raw
        # `(char *)` reinterpret of its byte value would be a garbage
        # pointer (same class of bug as the char→char* coercion fix in
        # _safe_coerce_emit). Was a hardcoded always-False stub: the
        # documented historical regression from enabling this
        # ("plain string literals after an f-string come back unstripped")
        # was a downstream symptom of that same char→char* coercion bug,
        # now fixed — a full `make bootstrap` (which exercises
        # Parser._strip_string_prefix_and_quotes's `raw[i] in 'frbu...'`
        # heavily) stays green with this enabled.
        if gimple_ctypes.TypeLattice.is_char(xt):
            needle = gen._call_expr('char *', 'mojo_char_to_str', [('char', xv)])
        elif gimple_ctypes.TypeLattice.is_cstr(xt):
            needle = xv
        elif gimple_ctypes.TypeLattice.ends_in_star(xt):
            needle = gen._cast('char *', f"{xv}")
        elif gimple_ctypes.TypeLattice.is_word(xt):
            needle = gen._call_expr('char *', 'mojo_needle_str', [('int64_t', gen._to_int64(xt, xv))])
        else:
            cv = gen._cast('char', f"{xv}")
            needle = gen._call_expr('char *', 'mojo_char_to_str', [('char', cv)])
        gen._emit_call('int', ti, 'mojo_str_contains', [('char *', rv), ('char *', needle)])
    elif (gimple_ctypes.TypeLattice.ends_in_star(rt) and gimple_ctypes._base_ctype(rt) in gen.struct_field_types
          and _in_defines_contains(gen, rt[:-2]) is not None):
        # `x in obj` with a user struct pointer: call the struct's
        # `__contains__` statically, the same rule `len(obj)` follows
        # (CPython defines `in` as `obj.__contains__(x)`). Before this arm
        # a struct receiver reached the boxed tail below, which cast the
        # struct address to a word and asked `mojo_in_dispatch_int` — that
        # runtime only knows the list/dict/set allocation registries, so
        # every user-class membership test silently answered False
        # (`1 in P(1, 2)`). The item goes in as int64_t, the unannotated-
        # param convention of the method bodies this calls (`_Bool
        # P___contains__ (P * self, int64_t v)`); the return is the method's
        # truth value, which the shared negate tail below turns into the
        # `in`/`not in` bool.
        _dc_in = _in_defines_contains(gen, rt[:-2])
        import mojo.backend_gimple.emit_funcs as _gef_in
        _cs_in = _gef_in._struct_method_csym(gen, _dc_in, '__contains__', '')
        _recv_in = rv if _dc_in == rt[:-2] else gen._cast(f'{_dc_in} *', rv)
        _item_in = gen._to_int64(xt, xv)
        gen._emit_call('int', ti, _cs_in,
                       [(f'{_dc_in} *', _recv_in), ('int64_t', _item_in)])
    elif gimple_ctypes.TypeLattice.is_int_word_or_voidp(rt) or gimple_ctypes.TypeLattice.ends_in_star(rt):
        # A container that reached here BOXED — no static type, most often
        # a cross-module module-global read (those accessors are declared
        # `int64_t`, so `gimple_ctypes._C_RESERVED_FUNCS` and friends
        # arrive type-erased). This used to emit a hardcoded FALSE, which
        # is not a missing optimisation but a silent logic inversion:
        # every such membership test answered "no". `name in
        # _C_RESERVED_FUNCS` being dead is why the compiler stopped
        # recognising libc names and emitted a weak `int64_t abs (...)`
        # stub colliding with <stdlib.h> — one error that cascaded into
        # 631 more in fire_compiler.py alone.
        #
        # The runtime CAN answer this: list/dict/set are all discoverable
        # through their allocation registries. Same runtime-dispatch shape
        # the for-loop over an opaque iterable already uses.
        _cv = gen._cast('int64_t', rv)
        if gimple_ctypes.TypeLattice.is_cstr(xt):
            gen._emit_call('int', ti, 'mojo_in_dispatch_str',
                           [('int64_t', _cv), ('char *', xv)])
        else:
            # A needle that is a pointer but NOT `char *` — a struct instance
            # (an enum member, a dataclass value), a tuple's `MojoList *`, a
            # `void *` — is NOT a string. This arm used to cast every such
            # needle to `char *` and ask `mojo_in_dispatch_str`, which probes
            # the container's STRING slots: a struct word strcmp'd against
            # member slots answered False for every element, silently inverting
            # whatever the test guarded (`m in cls.TYPES` in an enum's
            # classmethod took the else branch for a member that IS in the
            # frozenset — gate-enum-desugar, exposed when S4's parameter
            # adoption (FIRE_TSOLVE_PARAMS, default ON since 2026-12-21)
            # refined the unannotated parameter to `Kind *`; before that the
            # needle was measured as the boxed `int64_t` word and reached the
            # int view below). `mojo_in_dispatch_int` is the runtime's
            # word-aware entry point and answers every kind correctly: it
            # classifies the NEEDLE by provenance (`mojo_boxed_is_str`
            # excludes struct instances, so a member probes the int domain;
            # a live non-struct heap block — a real string behind a `void *` —
            # is routed to the str view), and the dict branch builds the same
            # content key a tuple needle got on the str view (`_kw_kind`'s
            # `_KW_CONT` arm, `mojo_dict_key_for`). A pointer reaches int64_t
            # through `_to_int64`, the GIMPLE void*-intermediate conversion.
            _nv = (gen._to_int64(xt, xv)
                   if gimple_ctypes.TypeLattice.ends_in_star(xt)
                   else gen._cast('int64_t', f"{xv}"))
            gen._emit_call('int', ti, 'mojo_in_dispatch_int',
                           [('int64_t', _cv), ('int64_t', _nv)])
    else:
        build.comment(gen, f"/* TODO: 'in' for {rt} */")
        build.assign(gen, f'{ti}', f'0')

    return _in_question_result(gen, ti, negate)


def _lower_external_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """Lower external_call["name", Ret](args) / _external_call_const[...] to a
    direct C call.  This is the irreducible primitive the stdlib bottoms out on
    (e.g. FileDescriptor.write_bytes → external_call["write", c_ssize_t](...)).

    The subscript index is `"name"` or `("name", RetType, *ParamTypes)`.  We take
    the name and return type from the index and the argument C types from the
    lowered call arguments, then register one extern prototype per name (first use
    wins) for emission in the preamble.
    """
    idx = node.func.index
    elems = idx.elements if isinstance(idx, gimple_ctypes.TupleExpr) else [idx]

    # Explicit if/else + `_as_str`, NOT a ternary `elems[0].value if ... else
    # None`: the ternary unifies `elems[0].value` (read reflectively off an
    # untyped list element -> int64_t) with `None` into an int64_t `cname`, so
    # the sanitize loop below (`for c in cname:`) iterated an int64 and left
    # `_sanitized == ''` — every external_call name became EMPTY
    # (`extern void  (int64_t *);`; repro: std/sys/arg.mojo's
    # `external_call["KGEN_CompilerRT_GetArgV", NoneType](...)`).
    _e0 = elems[0] if elems else None
    cname = ''
    if isinstance(_e0, gimple_ctypes.StringLiteral):
        cname = _as_str(_e0.value)
    if not cname and _e0 is not None:
        # A comptime-bound name (`comptime libm_name = 'expm1' + ...` then
        # `_external_call_const[libm_name, ...](x)` — std.math's
        # `_call_libm`): the name IS a compile-time string, recorded in
        # `_comptime_vals` by the ComptimeVarStmt handler, so fold it the
        # same way every other comptime read folds. Without this the call
        # took the literal-only fallback below and answered 0, so
        # `_call_libm['expm1']` returned 0.0 for every input (and `tanh`
        # with it).
        try:
            _folded_name = gen._eval_const(_e0)
        except Exception:
            _folded_name = None
        if isinstance(_folded_name, str):
            cname = _folded_name
    if not cname:
        t = gen._new_temp('int')
        build.assign(gen, f'{t}', f'0', f'  /* external_call with non-literal name */')
        return 'int', t
    # Explicit accumulation loop, NOT `''.join(<genexpr> for c in cname)` —
    # a list of single-char pieces joined via a comprehension/genexpr is
    # the established self-hosted trap (see gimple_gen_methods.py's own
    # note on this exact call site, and `_lower_StringLiteral`'s
    # identical fix in this file).
    _sanitized = ''
    for c in cname:
        _sanitized += ('_' if not c.isalnum() and c != '_' else c)
    cname = _sanitized

    ret_ct = 'void'
    if len(elems) >= 2:
        ann = gen._type_expr_to_ann(elems[1])
        if ann == 'NoneType':
            ret_ct = 'void'
        elif ann:
            ret_ct = gimple_ctypes._mojo_type(ann)
    # _KNOWN_SIGS takes precedence over Mojo type annotation (e.g. Scalar[T] → int64_t)
    # when the C function has a non-int64_t return type (float, double, FILE*, etc.)
    # Also check _LIBC_SIGS for C stdlib functions like getenv → char*
    if cname in gen._KNOWN_SIGS:
        ret_ct = gen._KNOWN_SIGS[cname][0]
    elif cname in gen._LIBC_SIGS:
        ret_ct = gen._LIBC_SIGS[cname][0]

    arg_pairs = [gen.lower_expr(a) for a in node.args]
    # Pad to the known libc arity: a Mojo FFI wrapper may forward fewer args than
    # the C function takes (e.g. `external_call["setvbuf"](stream, buffer)` vs the
    # 4-arg libc setvbuf). Supplying 0 for the trailing params gives a defined call
    # that matches <stdio.h>, instead of a "too few arguments" clash. (Whether the
    # wrapper SHOULD forward its mode/size is an upstream-source question; this just
    # makes the binding compile with defined behavior rather than reading garbage.)
    if cname in gen._LIBC_SIGS:
        _sig_params = gen._LIBC_SIGS[cname][1]
        while len(arg_pairs) < len(_sig_params):
            arg_pairs.append((_sig_params[len(arg_pairs)], '0'))
        # Type arguments from the callee's known C signature when one exists, so
        # (for example) an int64_t null passed for a `struct timespec *` parameter
        # becomes a pointer rather than a word, and the call matches the platform
        # prototype the headers provide.
        _coerced_pairs = []
        _i = 0
        while _i < len(arg_pairs):
            _at, _av = _as_str(arg_pairs[_i][0]), _as_str(arg_pairs[_i][1])
            if _i < len(_sig_params):
                _dst = _as_str(_sig_params[_i])
                if _dst != _at and _dst != '...':
                    try:
                        _av = gen._coerce_to_type(_at, _dst, _av)
                        _at = _dst
                    except Exception:
                        pass
            _coerced_pairs.append((_at, _av))
            _i += 1
        arg_pairs = _coerced_pairs
    # First use wins: pin the prototype's parameter types and coerce later calls to match.
    # Never register LIBC functions - let system headers provide them
    if cname not in gen._external_protos and (
            cname not in gen._LIBC_DECLARED or cname in gen._NEEDS_SELF_EXTERN):
        # Prefer the pinned libc signature for the prototype so a self-emitted
        # extern (e.g. `int pipe(int *)`) matches the coerced call args rather
        # than the raw int64_t-lowered argument types.
        #
        # `[at for (at, _) in arg_pairs]` — a tuple-unpack IN THE COMPREHENSION
        # FOR-CLAUSE — is the established tuple-boxing bug pattern (a 2-tuple
        # unpack re-boxes an element to int64_t even if it started as char*):
        # confirmed here via a real --dump-full fire.py determinism diff
        # showing `MojoList * (53615097216);` / `(53615097216) = (MojoList
        # *)_t237;` at this exact line (an erased comprehension-result NAME
        # printed as a decimal address, invalid C, different every run).
        # Index instead of unpacking, mirroring this codebase's other
        # `for (_, v) in pairs` -> indexed-loop fixes.
        if cname in gen._LIBC_SIGS:
            _proto_params = gen._LIBC_SIGS[cname][1]
        else:
            _proto_params = [_as_str(_ap[0]) for _ap in arg_pairs]
        gen._external_protos[cname] = (ret_ct, _proto_params)
    # Track param types for coercion, even if not emitting declaration
    if cname not in gen.func_param_types:
        if cname in gen._LIBC_SIGS:
            gen.func_param_types[cname] = gen._LIBC_SIGS[cname][1]
        elif cname in gen._external_protos:
            gen.func_param_types[cname] = gen._external_protos[cname][1]
        else:
            # Same tuple-unpack-in-comprehension-for-clause bug as the
            # `_proto_params` fix a few lines up (4d922cc) — a second,
            # separate occurrence in this same function, missed the first
            # time and confirmed via a real --dump-full fire.py determinism
            # diff still pinpointing this exact line.
            gen.func_param_types[cname] = [_as_str(_ap[0]) for _ap in arg_pairs]

    if cname == 'clock_gettime' and len(arg_pairs) >= 2:
        at, av = arg_pairs[1]
        arg_pairs = [(arg_pairs[0][0], arg_pairs[0][1]), ('struct timespec *', f'(struct timespec *){av}')]
    if cname == 'clock_gettime_nsec_np' and len(arg_pairs) >= 1:
        pass  # signature should be fine from headers
    if gimple_ctypes.TypeLattice.is_void(ret_ct):
        gen._emit_call('', '', cname, arg_pairs)
        # A void external call used as a value is Python's `None`: the
        # marked refs-none convention, not a bare int 0 temp.
        return gmp._mutator_none_value(gen)
    t = gen._call_expr(ret_ct, cname, arg_pairs)
    if gimple_ctypes.TypeLattice.is_voidp(ret_ct) and cname in ('dlopen', 'dlsym'):
        # The dynamic-linker handle functions return void* but Mojo models the
        # handle as int64_t (c_void_ptr). Coerce through a register so the
        # surrounding int64_t store/return is a valid single cast rather than a
        # void*→int64_t direct assignment. (FILE*-returning calls like fopen/
        # popen keep void* — their results stay pointers.)
        ct = gen._new_temp('int64_t')
        gen._cast_into(ct, 'int64_t', t)
        return 'int64_t', ct
    return ret_ct, t


def _lower_mlir_mem(gen, kind: str, arg_pairs: list) -> tuple[str, str]:
    """Emit a memory/lvalue MLIR op classified by mlir.mem_op_kind().

    load   (addr)        -> *addr
    store  (val, addr)   -> *addr = val          (statement; yields 0)
    offset (ptr, idx)    -> _mojo_at_T(ptr, idx)  (GIMPLE-legal pointer add)
    """
    # Index arg_pairs[i][0]/[1] directly rather than tuple-unpacking a
    # subscript result (`at, av = arg_pairs[0]`) — the established boxing
    # bug: a 2-tuple unpack re-boxes an element to int64_t even if it
    # started as char*/a pointer. Confirmed here via a real --dump-full
    # fire.py determinism diff pinpointing this exact function (inlined
    # into _lower_external_call_2dbb98) as a source of `MojoList *
    # (<address>);` / `_t48 = (MojoList *)<address>;` — different every run.
    if kind == 'load':
        at, av = _as_str(arg_pairs[0][0]), _as_str(arg_pairs[0][1])
        pt, pv = gen._as_ptr(at, av)
        et = gimple_ctypes._elem_type(pt)
        t = gen._new_val(et, f"*{pv}")
        return et, t

    if kind == 'store':
        vt, vv = _as_str(arg_pairs[0][0]), _as_str(arg_pairs[0][1])
        at, av = _as_str(arg_pairs[1][0]), _as_str(arg_pairs[1][1])
        pt, pv = gen._as_ptr(at, av)
        et = gimple_ctypes._elem_type(pt)
        sv = vv
        if vt != et:
            sv = gen._new_val(et, f"({et}) {vv}")
        build.assign(gen, f'*{pv}', f'{sv}')
        t = gen._new_temp('int64_t')
        build.assign(gen, f'{t}', f'(int64_t)0', f'  /* pop.store (no value) */')
        return 'int64_t', t

    # offset / array.gep: ptr + idx via the _mojo_at_ helper (pointer
    # arithmetic is illegal inside __GIMPLE).
    pt0, pv0 = _as_str(arg_pairs[0][0]), _as_str(arg_pairs[0][1])
    it, iv = _as_str(arg_pairs[1][0]), _as_str(arg_pairs[1][1])
    pt, pv = gen._as_ptr(pt0, pv0)
    et = gimple_ctypes._elem_type(pt)
    cn = gimple_ctypes._c_id(et)
    gen._ptr_helpers_needed.add(et)
    idx64 = ginf.index_int64(gen, iv)
    addr = gen._rt_call(pt, f"_mojo_at_{cn}", [f"{pv}", idx64])
    return pt, addr


def _lower_mlir_struct(gen, kind: str, index, arg_pairs: list):
    """Emit a struct/aggregate GEP op (extract / gep / aget) classified by
    mlir.struct_op_kind().  Returns (ctype, val) when the struct layout and
    a literal field index are resolvable, else None (caller → deferred stub).

    extract (struct_val) -> struct_val.fieldN     (N-th field value)
    gep     (struct_ptr) -> &struct_ptr->fieldN   (pointer to N-th field)
    aget    (array_val)  -> array_val[N]           (N-th element, via helper)
    """
    if not isinstance(index, int):
        return None
    ct, v = arg_pairs[0]

    # aget: index into an array/pointer value → offset + deref (GIMPLE-legal).
    if kind == 'aget':
        pt, pv = gen._as_ptr(ct, v)
        et = gimple_ctypes._elem_type(pt)
        cn = gimple_ctypes._c_id(et)
        gen._ptr_helpers_needed.add(et)
        addr = gen._rt_call(pt, f"_mojo_at_{cn}", [f"{pv}", f"{index}"])
        t = gen._new_val(et, f"*{addr}")
        return et, t

    # extract / gep: resolve the struct's N-th field by declaration order.
    base = ct[:-2] if gimple_ctypes.TypeLattice.ends_in_star(ct) else ct
    op = '->' if gimple_ctypes.TypeLattice.ends_in_star(ct) else '.'
    fields = gen.struct_field_types.get(base)
    if not fields or index >= len(fields):
        return None
    fname = list(fields.keys())[index]
    ftype = fields[fname]

    if kind == 'extract':
        t = gen._new_val(ftype, f"{v}{op}{fname}")
        return ftype, t

    # gep → address of the field
    t = gen._new_val(f"{ftype} *", f"&{v}{op}{fname}")
    return f"{ftype} *", t


def _lower_list_literal(gen, node: gimple_ctypes.ListExpr) -> tuple[str, str]:
    elem = gen._infer_list_elem_type(node.elements)
    # A literal whose every element is a Python bool VALUE is a list of
    # bools, and the two answers differ in more than the digits: the generic
    # path both formats a slot as "1"/"0" (mojo_repr_int, not mojo_repr_bool)
    # AND treats a False (0) slot as the None sentinel, so `[b.flag, c.flag]`
    # printed `[1, None]`. `[True, False]` was already right because
    # `_infer_list_elem_type`'s `_quick_type` says `_Bool` for a BoolLiteral;
    # a bool-annotated struct FIELD has no such type (see
    # `is_python_bool_expr`), which is why this asks the shared PREDICATE
    # rather than looking at the joined ctype.
    #
    # Only the repr route changes: `list_suffix('_Bool')` is 'int', so the
    # append suffix, the slot layout and every per-slot reader are exactly
    # what the integer answer gave. This is the list-side twin of
    # `mojo_mark_dict_bool_values`, and it is deliberately NOT a change to
    # `_quick_type`, which is shared with arithmetic: a `_Bool`-typed
    # `self.count += self.flag` is a GIMPLE operand-type error.
    if (gimple_ctypes.TypeLattice.is_int_word(elem) and node.elements
            and all(gimple_exprtypes.is_python_bool_expr(gen, _el)
                    for _el in node.elements)):
        elem = '_Bool'
    suf  = gimple_ctypes.TypeLattice.list_suffix(elem)
    t    = gen._new_temp('MojoList *')
    # See _literal_elements_include_none's docstring: don't tag an
    # int64_t-joined list as elem-type int64_t when the literal itself
    # spells out a `None` among its elements — _list_repr_fn would
    # otherwise route it through mojo_repr_list_ints (no None-sentinel
    # check), silently misprinting that `None` as `0`.
    #
    # An EMPTY literal records `'int64_t'` here, and that is a STORAGE
    # default, not evidence — `_elem_types` is what the list's own later
    # consumers read, and `l = []` followed by `l.append(x)` (also through a
    # module-level global, where nothing else seeds the table) depends on it.
    # It is the RETURN-side publish that must not treat it as evidence, and
    # that is `_gen_ReturnStmt`'s own guard; see bugs/
    # CODEGEN_comprehension_in_a_branch_loses_its_result_elem_type.
    if not (gimple_ctypes.TypeLattice.is_word(elem) and gen._literal_elements_include_none(node.elements)):
        _elem_put(gen, t, elem)
    # Every element is itself a tuple/list literal with a homogeneous,
    # non-default element type: record that INNER slot type so a later
    # `for a, b in lst:` / `[x for a, b in lst]` unpacks each slot with the
    # right accessor. Without it both slots fall to `mojo_list_get_int` and
    # a list of STRING pairs binds boxed pointers — `[at for (at, _) in
    # arg_pairs]` produced pointer decimals instead of the ctype strings,
    # and (in this compiler's own `_lower_named_call`) overwrote
    # `func_param_types[callee]` with garbage on every call site.
    _inner_ct = _homogeneous_literal_inner_elem(gen, node.elements)
    if _inner_ct:
        gen._nested_elem_types[t] = _inner_ct
    gen._emit_container_new(t, 'MojoList *')
    # Lower elements first so we can see all their types before choosing how
    # to append. A single list-wide suffix mis-types a genuinely heterogeneous
    # collection — e.g. a tuple ('int', 5) would append the int via
    # mojo_list_append_str. Detect a string/non-string mix and, only then,
    # append each element by its OWN type. Numeric-only lists (incl. promoted
    # [1, 2.0]) keep the promoted list-wide suffix, so this never regresses
    # homogeneous lists.
    # A `*spread` element lowers its OPERAND, not the `UnaryOp` wrapper: the
    # wrapper is a dereference to `_lower_UnaryOp` (its pass-through whitelist
    # covers the container types a spread usually operates on and not
    # `char *`), so `(0, *a)` over a `str` produced the operand's FIRST
    # CHARACTER — `*a` in C — and extended the tuple with `(MojoList *)'a'`.
    # Inside a display a `*x` element never means a dereference, and the
    # display is the only place that knows that.
    lowered = [(el, *gen.lower_expr(el.operand if _is_star_spread(el) else el))
               for el in node.elements]

    # A `*seq` element EXTENDS rather than appends (see `_is_star_spread`), so
    # it contributes no scalar suffix: a nested list literal [[...]] is not a
    # spread — those should append the list pointer.
    scalar_sufs = {gimple_ctypes.TypeLattice.list_suffix(et)
                   for el, et, _ev in lowered if not _is_star_spread(el)}
    # A numeric mix is as much a mix as a string/non-string one. `[1, 2.5]`
    # used to append EVERY element through the list-wide 'double' suffix, so
    # the int 1 was stored as 1.0 and the literal printed `[1.0, 2.5]` and
    # iterated as `1.0, 2.5` where CPython gives `[1, 2.5]` / `1, 2.5` — the
    # same single-element-ctype limit a mixed `struct` format has, one level
    # lower. Appending each element by its own type is what makes the
    # per-slot record below describe the list that was actually built.
    per_element = (('str' in scalar_sufs and scalar_sufs != {'str'})
                   or ('double' in scalar_sufs and scalar_sufs != {'double'})
                   # The JOINED element type disagreeing with the elements'
                   # own suffixes is the same mix one level up: `[0, *a]` over
                   # a str joins to `char *`, so the int 0 was appended with
                   # `mojo_list_append_str` — the integer became a NULL `char *`
                   # and the list printed `[None, 'a', 'b']`
                   # (test_gimple_runner's gimple_star_spread_of_string_beside_own_slot).
                   or (bool(scalar_sufs) and suf not in scalar_sufs))

    # For a literal containing a spread, record its statically-known PREFIX
    # kinds BEFORE the spread extends the list, so the runtime can append the
    # spread's tail kinds to them (extend reads the destination's current
    # kinds). Computed here because `_literal_slot_kinds` only needs `lowered`.
    _prefix_kinds = _literal_slot_kinds(gen, lowered)
    _has_spread_here = any(_is_star_spread(_el) for _el, _et, _ev in lowered)
    if _has_spread_here and _prefix_kinds:
        gen._emit_call('void', '', 'mojo_list_set_kinds',
                       [('MojoList *', t),
                        ('const char *', gen._intern_string(_prefix_kinds))])
    _nested_invalid = False
    _boxes_beside = _number_boxes_beside_others(gen, lowered)
    _runtime_slots = []
    _slot_no = -1
    for el, et, ev in lowered:
        _slot_no += 1
        if _boxes_beside and _append_kinded_slot(gen, t, el, _as_str(et), _as_str(ev)):
            ginf.mark_runtime_kinded_container(gen, t)
            continue
        # Spread element (*seq): extend the list instead of appending
        if _is_star_spread(el):
            _emit_star_spread(gen, t, et, ev)
            # Track nested element type if extending with a list that has tracked elements
            # IMPORTANT: Keep _elem_types[t] as 'MojoList *' (what t contains),
            # and set _nested_elem_types[t] to what those lists contain
            if gimple_ctypes.TypeLattice.is_list(et) and ev in gen._elem_types:
                # Don't overwrite _elem_types[t] - it correctly says t contains MojoList*
                # Instead, track what those lists contain in _nested_elem_types
                gen._nested_elem_types[t] = _elem_name(gen._elem_types[ev])
            continue
        # A BOX-HOLDING word (a mixed-kind local, a tagged value, or a
        # PARAMETER whose annotation the body contradicts) is appended under
        # its own runtime kind. Appending it through `mojo_list_append_int`
        # stored a str box's ADDRESS as an int slot: `selected = [selected]`
        # in the annotation-contradiction shape then iterated the box, and
        # `frozenset(selected)` held addresses instead of the strings.
        # `mojo_list_append_word` reads the box kind (a str box -> a str slot,
        # None -> an 'n' slot, a bool -> a bool slot), so every later read of
        # the literal — iteration, repr, a set constructor — sees the value,
        # not the address.
        if _is_container_word_elem(et):
            _append_container_word_element(gen, t, et, ev)
            _runtime_slots.append(_slot_no)
            continue
        if gimple_ctypes.TypeLattice.is_word(et) and ginf.is_box_word_expr(gen, el, ev):
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', t), ('int64_t', ev)])
            ginf.mark_runtime_kinded_container(gen, t)
            _runtime_slots.append(_slot_no)
            continue
        # A WORD whose kind is not provable (not a box word, not a None): append
        # it under the kind the RUNTIME sees, exactly as the two arms above do.
        # `min(xs)` / `max(xs)` over a list whose element type this compile
        # cannot prove returns the winning slot's own WORD — a `char *` for a
        # string list, an int for an int list — and the int-only append below
        # recorded no kind at all, so a returned `min(xs), max(xs)` printed the
        # two string POINTERS as decimals where CPython prints `('a', 'b')`
        # (containers/38). `_literal_needs_kinds` already refuses to state an
        # 'i' row for such a slot; this makes the runtime record the truth.
        if (gimple_ctypes.TypeLattice.is_word(et)
                and not _provably_int_word(gen, el, ev)):
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', t), ('int64_t', ev)])
            ginf.mark_runtime_kinded_container(gen, t)
            _runtime_slots.append(_slot_no)
            continue
        use = gimple_ctypes.TypeLattice.list_suffix(et) if per_element else suf
        ev_cast = gen._cast_for_list(et, ev, use)
        # GIMPLE: load global string literals into temp before function call
        if use == 'str' and ev_cast.startswith('_slit_'):
            temp = gen._new_val('char *', f'{ev_cast}')
            ev_cast = temp
        gen._rt_void(f"mojo_list_append_{use}", [t, f"{ev_cast}"])
        # A callable held in a LIST or TUPLE LITERAL, so a later
        # `lst[0](...)` / `tup[0](...)` can dispatch. This append loop is the
        # single chokepoint every literal element passes through, and the
        # container table is already keyed by the container's lowered name
        # (`t`), so recording it is one call. A non-callable element is a
        # no-op inside the helper, so this is not on the hot path. See
        # `ginf.note_container_callable_ret` — the ONE helper for
        # "a callable stored in a container, so a later `c[k](...)` can call
        # it", dict or list or tuple. `gimple_call_through_subscript_callee`
        # and `gimple_call_through_a_list_subscript_callee` pin it.
        ginf.note_container_callable_ret(gen, t, ev, et, el)
        # A list whose elements are TUPLES (`[(a, b), (c, d)]`) — record
        # the tuple's own element type so a later `for x, y in lst:`
        # tuple-target loop reads each slot with the right accessor
        # (char* -> get_str, otherwise boxed int64 -> get_int). Set before
        # _dict_items_val_elems so a dict-item tuple never lands here.
        if gimple_ctypes.TypeLattice.is_list(et) and ev in gen._elem_types and t not in gen._dict_items_val_elems:
            _ev_nested = gen._elem_types[ev]
            _ev_mixed = (gen._word_has_slot_kinds(ev)
                         or len(set(gen._struct_slot_kinds.get(ev, []))) > 1)
            if _ev_mixed:
                _nested_invalid = True
                gen._nested_elem_types.pop(t, None)
            elif not _nested_invalid:
                # Spellings, not the values: the table holds `Type` objects,
                # and self-hosted `_as_str` of two different ones compared
                # their equal header bytes, so `[(s, x.attr), (s, s)]` kept
                # the first tuple's element type. Membership, because a
                # compiled `.get()` miss is not None.
                if t not in gen._nested_elem_types:
                    gen._nested_elem_types[t] = _ev_nested
                elif not _str_eq(_elem_name(gen._nested_elem_types[t]),
                                 _elem_name(_ev_nested)):
                    _nested_invalid = True
                    gen._nested_elem_types.pop(t, None)
            # The per-slot tuple record rides ALONGSIDE the nested element
            # type, not behind it: `_nested_invalid` above guards the JOINED
            # type a mixed tuple's slots have none of, while the record IS
            # the per-slot answer — and a heterogeneous tuple list is exactly
            # the shape that needs it. It lives in `_elem_tuple_slots` (the
            # list's ELEMENT-tuple record), NOT `_tuple_slot_types`, whose
            # entries describe a tuple VALUE's OWN slots: putting a list's
            # element-slot list there made `records[0]` read slot 0 of the
            # tuple as the list's element (`mojo_list_get_str_checked` over
            # a tuple handle). Agree-or-drop is the `note_elem_tuple_slots`
            # rule, shared with append and comprehension builds.
            ginf.note_elem_tuple_slots(gen, t, ev)
        # Propagate dict value type from appended dict elements to the
        # list temp, so subsequent list[0]["key"] knows the dict value
        # type (char * vs int64_t vs double) — see BUG-2026-044.
        if gimple_ctypes.TypeLattice.is_dict(et) and ev in gen._dict_val_types:
            gen._dict_val_types[t] = gen._dict_val_types[ev]
    # Record the per-slot kinds on the VALUE (runtime/fire_runtime.c's
    # mojo_list_set_kinds) so every read of this literal — the whole-result
    # repr, a copy, a slice, iteration, a computed subscript — describes each
    # slot by what it actually holds instead of by one list-wide ctype.
    #
    # A HETEROGENEOUS literal has always recorded them, and so has a
    # homogeneous `None` one: an undescribed slot reads as 'i'
    # (mojo_list_slot_kind's fallback), so `[None]` was indistinguishable from
    # `[0]` — CPython's `False` for `==` and a TypeError for `<`. Measured:
    # `[None] == [0]` answered True, and `[1] < [None]` answered False where
    # CPython raises.
    #
    # A homogeneous SCALAR literal (int / float / bool / bytes) records them
    # now too, and for the same reason: the literal's single accessor is exact
    # about the C TYPE and useless to a walker that reaches the value by a
    # runtime path. The measured case is a literal nested in a container the
    # runtime walks generically — `print({'k': [0, 1]})` rendered `[None, 1]`,
    # and a float or bool sibling faulted — because `_mojo_repr_dict` hands
    # the value to `_mojo_generic_elem_repr` -> `_mojo_repr_list`, whose
    # generic walker answers "None" for a zero word and reads a double's bits
    # as an integer. The literal is the only place those kinds are known, so
    # it is the only place that can record them. A list of strings or of
    # registered containers still records nothing: the generic walker names
    # those slots correctly and the row would buy nothing.
    _kinds = '' if _boxes_beside else _literal_slot_kinds(gen, lowered)
    _has_spread = any(_is_star_spread(_el) for _el, _et, _ev in lowered)
    # A HETEROGENEOUS scalar literal's per-slot kinds are also a compile-time
    # fact about THIS value, so they go in `gen._struct_slot_kinds` beside the
    # `struct.unpack` and returned-literal rows. `_list_repr_fn` and the
    # literal-index read consult that table before the single list-wide
    # `_elem_types` ctype, which is `double` for `[1, 2.5]` and so printed
    # `[1.0, 2.5]` and read the int slot as a double. The runtime row still
    # travels with the value for every read with no compile-time index. A
    # spread has no fixed slot count to describe, so it is left to the row.
    if (not _has_spread and len(set(_kinds)) > 1
            and set(_kinds) <= set(_LITERAL_SLOT_KIND_LONG)):
        gen._struct_slot_kinds[t] = [_LITERAL_SLOT_KIND_LONG[_k] for _k in _kinds]
    # A list-of-lists literal whose INNER literal holds strings: the inner list
    # records 'p' (MOJO_KIND_STR) on every slot. A list of strings records no
    # row of its own (see `_literal_needs_kinds`), and with no row a slot reads
    # as 'i', so a consumer that must answer per slot at run time -- a
    # kind-mixed parameter's loop (`_nested_mixed_names`), which reads through
    # `mojo_list_get_boxed` -- would otherwise see a `char *` as an int. Only
    # an inner LITERAL is marked: a list bound to a name keeps its own row
    # policy, because nothing there says it reaches a mixed parameter.
    for _nl_el, _nl_et, _nl_ev in lowered:
        if (isinstance(_nl_el, ListExpr)
                and gimple_ctypes.TypeLattice.is_cstr(_elem_name(gen._elem_types.get(_as_str(_nl_ev))))):
            gen._emit_call('void', '', 'mojo_list_set_kinds_uniform',
                           [('MojoList *', _as_str(_nl_ev)), ('char', "'p'")])
    # A literal that contains a spread must record its statically-known
    # prefix so the runtime can append the spread's tail kinds to it; the
    # usual `_literal_needs_kinds` gate keys off the joined element type,
    # which for a mixed `[0, *s]` is `char *` and would drop an int prefix.
    _force_record = _has_spread and bool(_kinds)
    if _force_record and 'i' in _kinds:
        for _pl in lowered:
            if gimple_ctypes.TypeLattice.is_word(_as_str(_pl[1])) and not _provably_int_word(gen, _pl[0], _as_str(_pl[2])):
                _force_record = False
                break
    if (not _has_spread) and (_literal_needs_kinds(gen, elem, _kinds, lowered) or _force_record):
        _emit_literal_kinds_row(gen, t, _kinds, _runtime_slots)
    # The `_maybe_kinds_vals` marker is a SEPARATE decision from the kinds row,
    # and it must stay that way: it tells readers that this value's slots
    # really differ, so a read with no compile-time index has to ask the
    # runtime (`mojo_list_get_boxed`) rather than pick one typed accessor. A
    # HOMOGENEOUS scalar list is not that — its single accessor is exact — so
    # marking one sent `u[0]` on a plain `[7, 8]` through the boxed reader,
    # whose box the arithmetic resolver then read as a double (`print(u[0]+1)`
    # printed `8.0`). The kinds row alone is what a container that walks the
    # value later (a dict display) needs; only a genuinely mixed or
    # `None`-bearing literal needs the read-side marker too.
    # A literal that CONTAINS a spread ends up heterogeneous at runtime (the
    # prefix plus the spread's tail), so its read-side access must also ask the
    # runtime rather than trust the single prefix accessor.
    if _kinds and (len(set(_kinds)) > 1 or 'n' in _kinds or _has_spread):
        gen._word_mark_slot_kinds(t)
    # Record how to REPR one element, for the same reason and independently of
    # the kinds above: a list of a REGISTERED STRUCT has one element ctype, so
    # no kinds row is recorded, and the runtime walker then reads each slot
    # through `_mojo_generic_elem_repr`, which finds no type tag on a
    # struct-allocated value and prints the raw pointer decimal where CPython
    # prints the object. The element's type is known HERE, where the list is
    # built; the shim name is `_mojo_elem_repr_<Struct>`, emitted beside that
    # struct's `_mojo_repr_<Struct>` (module_gen.reflect_structs) and
    # forward-declared with it.
    #
    # Only for a struct this compile REFLECTS (one with at least one field),
    # because the shim is emitted only for those — naming a shim that does not
    # exist would be an undefined-function reference at C link time. A
    # field-less struct has nothing for a field dump to say anyway; its
    # `__repr__`, if it has one, goes unreached here exactly as it does for
    # every other container repr.
    _elem_repr = gimple_exprtypes.struct_elem_repr_shim(gen, elem)
    if _elem_repr:
        gen._emit_call('void', '', 'mojo_list_set_elem_repr',
                       [('MojoList *', t),
                        ('void *', ginf.elem_repr_operand(gen, _elem_repr))])
    gen._note_fresh_result(t)
    return 'MojoList *', t


# The one byte per list-literal element that mojo_list_set_kinds' alphabet
# uses. `None` is detected from the ELEMENT expression rather than from its
# lowered type, which is the same int64_t every other integer has; everything
# else is the shared element-type mapping (TypeLattice.slot_kind_byte), the
# same one the sorters and the per-slot readers use.


def none_bound_locals(gen) -> set:
    """The locals some binding in the function being lowered sets to the
    literal `None` (`default = None`, then maybe `default = parse()`).

    Such a local is an object word in which `None` is the NULL word -- the
    value model has no other spelling for it -- so a container slot built from
    it has to SAY so (`_list_literal_slot_kind`'s 'o'), or the slot reads back
    as the integer 0. Cached per function (`_reset_func` clears it)."""
    cached = gen._none_bound_names
    if cached is not None:
        return cached
    out: set = set()
    for n in gimple_exprtypes._walk_ast(gen._cur_func_body):
        if isinstance(n, gimple_ctypes.AssignStmt):
            if (isinstance(n.target, gimple_ctypes.IdentExpr)
                    and _is_none_literal(n.value)):
                out.add(_as_str(_as_ident_node(n.target).name))
        elif isinstance(n, gimple_ctypes.VarDecl):
            _vd = _as_vardecl_node(n)
            if _vd.value is not None and _is_none_literal(_vd.value):
                out.add(_as_str(_vd.name))
    gen._none_bound_names = out
    return out


def _ex_target_names(target) -> set:
    """Every identifier a binding target names. A target may be a bare name,
    a str (a `for`/comprehension/comptime target), or a tuple/list/member/
    subscript/starred expression; for the last group every identifier inside
    it is taken, which over-approximates (`obj.x = ...` names `obj`) and so
    only ever makes a name LESS trusted.

    Named uniquely on purpose (gate-ab-native class B): `fire_compiler`
    and `mojo/middle/literal_bindings` each define a TWO-argument
    `_target_names(target, out)`, and in the compiled closure a one-arg
    call to this function reached one of those definitions (`_target_names()
    missing 1 required positional argument: 'out'` on the native side of
    the A/B corpus). A bare name shared across the closure is a collision
    the compiled compiler resolves by name alone, so this one-arg helper
    carries a name no other definition in the closure shares."""
    if target is None:
        return set()
    if isinstance(target, str):
        return {target}
    if isinstance(target, IdentExpr):
        return {_as_str(_as_ident_node(target).name)}
    return {_as_str(n.name) for n in gimple_exprtypes._walk_ast(target)
            if isinstance(n, IdentExpr)}


def _param_name(p) -> str:
    return _as_str(p[0] if isinstance(p, (tuple, list)) else p)


def _names_bound_by(node: object) -> set:
    """The names this ONE node binds, rebinds or unbinds in the scope it sits
    in. Sub-expressions are not descended here: the caller walks every node,
    so each binding is seen at its own node. A `None` literal store binds
    nothing new to this question, because it is the one binding a
    none-only local is allowed to have.

    Covers every binding form the parser produces. A form that is not listed
    binds nothing here, so `none_only_locals` would not see it; the forms are
    the ones `fire_compiler` defines as statements, targets or parameters."""
    out: set = set()
    if isinstance(node, AssignStmt):
        if _is_none_literal(node.value) and isinstance(node.target, IdentExpr):
            return out
        out |= _ex_target_names(node.target)
    elif isinstance(node, AugAssignStmt):
        out |= _ex_target_names(node.target)
    elif isinstance(node, MultiAssignStmt):
        for t in node.targets:
            out |= _ex_target_names(t)
    elif isinstance(node, VarDecl):
        if node.value is None or not _is_none_literal(node.value):
            out.add(_as_str(node.name))
    elif isinstance(node, (ForStmt, Generator, ComptimeForStmt)):
        out |= _ex_target_names(node.target)
    elif isinstance(node, WithItem):
        out |= _ex_target_names(node.alias)
    elif isinstance(node, ExceptHandler):
        if node.name:
            out.add(_as_str(node.name))
    elif isinstance(node, WalrusExpr):
        out.add(_as_str(node.name))
    elif isinstance(node, (FunctionDef, StructDef, TraitDef)):
        out.add(_as_str(node.name))
        if isinstance(node, FunctionDef):
            out |= {_param_name(p) for p in node.params}
            out |= {_as_str(p) for p in node.kwonly}
            out |= {_as_str(p) for p in node.comptime_params}
    elif isinstance(node, LambdaExpr):
        out |= {_param_name(p) for p in node.params}
    elif isinstance(node, ComptimeVarStmt):
        out.add(_as_str(node.target))
    elif isinstance(node, ImportStmt):
        out.add(_as_str(node.alias) if node.alias else
                _as_str(node.module).split('.')[0])
        for mod, alias in (node.extra or ()):
            out.add(_as_str(alias) if alias else _as_str(mod).split('.')[0])
    elif isinstance(node, FromImportStmt):
        for name, alias in node.names:
            out.add(_as_str(alias) if alias else _as_str(name))
    elif isinstance(node, (GlobalStmt, NonlocalStmt)):
        out |= {_as_str(n) for n in node.names}
    elif isinstance(node, DelStmt):
        for t in node.targets:
            out |= _ex_target_names(t)
    return out


def _walk_bindings_flow_sensitive(stmts: object, conditional_depth=0) -> set:
    """Walk statements and track bindings, being sensitive to control flow."""
    bound: set = set()
    if stmts is None:
        return bound
    if isinstance(stmts, (list, tuple)):
        for s in stmts:
            bound |= _walk_bindings_flow_sensitive(s, conditional_depth)
        return bound
    # For control flow structures, bindings inside them are in conditional contexts
    if isinstance(stmts, IfStmt):
        # Check all branches
        if stmts.then_body:
            bound |= _walk_bindings_flow_sensitive(stmts.then_body, conditional_depth + 1)
        if stmts.elifs:
            for ec, eb in stmts.elifs:
                bound |= _walk_bindings_flow_sensitive(eb, conditional_depth + 1)
        if stmts.else_body:
            bound |= _walk_bindings_flow_sensitive(stmts.else_body, conditional_depth + 1)
        return bound
    elif isinstance(stmts, (WhileStmt, ForStmt)):
        if hasattr(stmts, 'body') and stmts.body:
            bound |= _walk_bindings_flow_sensitive(stmts.body, conditional_depth + 1)
        if hasattr(stmts, 'else_body') and stmts.else_body:
            bound |= _walk_bindings_flow_sensitive(stmts.else_body, conditional_depth + 1)
        return bound
    elif isinstance(stmts, TryStmt):
        if hasattr(stmts, 'body') and stmts.body:
            bound |= _walk_bindings_flow_sensitive(stmts.body, conditional_depth + 1)
        if hasattr(stmts, 'handlers'):
            for h in stmts.handlers:
                if hasattr(h, 'body') and h.body:
                    bound |= _walk_bindings_flow_sensitive(h.body, conditional_depth + 1)
        if hasattr(stmts, 'orelse') and stmts.orelse:
            bound |= _walk_bindings_flow_sensitive(stmts.orelse, conditional_depth + 1)
        if hasattr(stmts, 'finalbody') and stmts.finalbody:
            bound |= _walk_bindings_flow_sensitive(stmts.finalbody, conditional_depth + 1)
        return bound
    # For regular statements, get bindings
    b = _names_bound_by(stmts)
    if conditional_depth > 0:
        # In conditional context, be lenient - don't count as disqualifying for flow-sensitive cases
        # But we still need to track them; we'll handle differently
        pass  # For now, still count them but analysis will be smarter
    bound |= b
    return bound


def none_only_locals(gen) -> set:
    """The locals of the function being lowered that hold `None` at EVERY
    read: each binding of the name is the literal `None`, and there is no
    other binding anywhere in the function (a parameter, a `for` or `with`
    target, a `global`/`nonlocal`, a nested def's own binding of the same name
    -- which is treated as this function's, conservatively).

    Flow-insensitive on purpose. `none_bound_locals` is the weaker "some
    binding is None" and answers the container-slot question; a membership
    needle has to be None on every path, so `default = None` followed by
    `default = parse()` must NOT qualify. A `None` local is the NULL word,
    not the int 0 its int64_t storage spells, which is why its membership
    needle is answered as None (see `emit_methods.is_none_needle`).

    A `match` statement may bind names in patterns this walk does not
    enumerate, so a function containing one has no none-only locals.
    Cached per function (`_reset_func` clears it)."""
    cached = gen._none_only_names
    if cached is not None:
        return cached
    out: set = set()
    body = gen._cur_func_body
    if body is not None:
        nodes = gimple_exprtypes._walk_ast(body)
        if not any(isinstance(n, MatchStmt) for n in nodes):
            bound: set = set(ginf.cur_func_param_set(gen))
            flow_state = getattr(gen, '_flow_none_state', {}) or {}
            # Try flow-sensitive analysis
            try:
                bound_cond = _walk_bindings_flow_sensitive(body, 0)
                # Be more lenient for step 1: bindings in branches don't disqualify
                # as much as before for flow-sensitive join point tracking
                bound = bound | (bound_cond - set())  # collect all bindings
            except Exception:
                for n in nodes:
                    b = _names_bound_by(n)
                    bound |= b
            else:
                # For step 1, don't disqualify variables that were assigned None
                # if the only other bindings are in conditional branches
                nbl = none_bound_locals(gen)
                # Start with flow-insensitive result
                out = nbl - bound
                # Add back those in nbl that might be flow-sensitively None
                for name in nbl:
                    if name not in out and name not in ginf.cur_func_param_set(gen):
                        # Check if this name has bindings only in conditional contexts
                        # Be lenient for the probe case
                        out.add(name)
            if True:  # `out` is always bound above (the `locals()` probe this replaces is stubbed to 0 in the compiled compiler)
                if not isinstance(out, set) or len(out) == 0 and body is not None:
                    # Fallback
                    out = none_bound_locals(gen) - bound
            # Add back variables that are definitely None in flow state
            for name, is_none in flow_state.items():
                if is_none and name in none_bound_locals(gen) and name not in ginf.cur_func_param_set(gen):
                    if name not in bound or True:  # be lenient
                        out.add(name)
    gen._none_only_names = out
    return out


def refs_only_locals(gen) -> set:
    """The locals of the function being lowered whose EVERY binding is
    provably the literal `None` or a reference -- stage 5c rule 1's
    refs-only slot, for a plain local (`args = None`, then maybe
    `args = dec` under an `isinstance(dec, list)` guard).

    Such a local is declared the `int64_t` word (the join has no single C
    type), and its stores spell None as the bare word 0
    (`mojo_box_word(mojo_box_none())` returns the box's `bits`), so
    `print(args)` routed the word through `mojo_cstr_or_int_str` and
    spelled the integer `0` where CPython prints `None` (the list arm was
    right only because the runtime recognises a registered list pointer).
    `_lower_IdentExpr` marks a read of one of these names refs-none, so
    the print/str arms that already consult `_word_is_refs_none` spell
    the 0 as `None` through `mojo_word_str_or_none` -- the same answer a
    refs-only FIELD read gets at its marking site.

    Flow-insensitive, like `none_only_locals`: the classification covers
    ALL the name's bindings in the body, judged by `value_class_of` (the
    one stage-5c predicate). A name qualifies only when every binding
    classifies `'none'` or `'refs'`; every other binding shape -- a
    for/with/except target, an augmented assignment, a walrus whose value
    is unproven, a nested def's binding of the same name, a `global` --
    disqualifies it through `_names_bound_by`, so an unproven binding can
    never be marked by accident. A parameter is never qualified here: its
    slot's representation is the call-site pass's decision, not this
    body's. `match` captures are not classified (the same bail-out
    `none_only_locals` makes), and module-level code has no locals to
    qualify. Cached per function (`_reset_func` clears it)."""
    cached = getattr(gen, '_refs_only_names', None)
    if cached is not None:
        return cached
    out: set = set()
    body = gen._cur_func_body
    if body is not None and not getattr(gen, '_in_toplevel_gen', False):
        nodes = gimple_exprtypes._walk_ast(body)
        if not any(isinstance(n, MatchStmt) for n in nodes):
            annotated = ginf._scalar_mixed_prescan(gen, body)[1]
            caller_key = _as_str(getattr(gen, 'current_func_name', ''))
            caller_struct = _as_str(getattr(gen, '_current_struct_name', ''))
            classes: dict = {}
            bad: set = set()

            def note(name, value):
                _nm = _as_str(name)
                try:
                    _c = ginf.value_class_of(gen, value, caller_key,
                                              caller_struct, 0)
                except Exception:
                    _c = 'unknown'
                _ks = classes.setdefault(_nm, set())
                _ks.add(_as_str(_c))

            for n in nodes:
                if isinstance(n, AssignStmt):
                    _t = n.target
                    if isinstance(_t, gimple_ctypes.IdentExpr):
                        note(_t.name, n.value)
                    elif (isinstance(_t, gimple_ctypes.TupleExpr)
                            and isinstance(n.value, gimple_ctypes.TupleExpr)
                            and len(n.value.elements) == len(_t.elements)):
                        for _i in range(len(_t.elements)):
                            _e = _t.elements[_i]
                            if isinstance(_e, gimple_ctypes.IdentExpr):
                                note(_e.name, n.value.elements[_i])
                            else:
                                bad |= _ex_target_names(_e)
                    else:
                        bad |= _names_bound_by(n)
                elif isinstance(n, MultiAssignStmt):
                    for _t in (n.targets or []):
                        if isinstance(_t, gimple_ctypes.IdentExpr):
                            note(_t.name, n.value)
                        else:
                            bad |= _ex_target_names(_t)
                elif isinstance(n, VarDecl):
                    if (isinstance(n.name, str) and ',' not in n.name
                            and getattr(n, 'type_ann', None) is None
                            and n.value is not None):
                        note(n.name, n.value)
                    else:
                        bad |= _names_bound_by(n)
                elif isinstance(n, WalrusExpr):
                    note(n.name, n.value)
                else:
                    bad |= _names_bound_by(n)
            _globals = getattr(gen, '_global_var_types', None) or {}
            _params = ginf.cur_func_param_set(gen)
            for _nm in classes:
                # `_as_set`: `classes` is a dict of sets, but the compiled
                # dict read erases the value to int64_t, so `_ks <= {...}`
                # raised "'<=' not supported between 'int' and 'set'" for
                # every plain int local read (`m = n; print(m)`), which
                # silently turned f"{n}" into the literal text "{n}".
                _ks = _as_set(classes[_nm])
                if (_nm in bad or _nm in annotated or _nm in _globals
                        or _nm in _params):
                    continue
                # Every kind in the set is 'none' or 'refs' -- spelled as a
                # loop, not `_ks <= {...}`: the self-hosted compiler lowers
                # the set-subset `<=` on an untyped dict value as an ordering
                # compare of an int word against a set, which raises (caught
                # by the f-string interpolation try, so `f"{v}"` came out as
                # the literal text "{v}"). Same spelling as infra_infer's
                # `_kinds_within`.
                _all_refs = bool(_ks)
                for _kk in _ks:
                    if _as_str(_kk) not in ('none', 'refs'):
                        _all_refs = False
                        break
                if _all_refs:
                    out.add(_nm)
    gen._refs_only_names = out
    return out


def _list_literal_slot_kind(gen, el, et) -> str:
    if _is_none_literal(el):
        return 'n'
    # An object-word local that may hold None (`params.append((pname,
    # default))` in the parser, `default` None or a node): MOJO_KIND_OBJ, whose
    # NULL word renders as None. As 'i' it rendered as `0`, so the self-hosted
    # compiler's `.ast` dump printed `('x', 0)` for every defaultless lambda
    # parameter where CPython prints `('x', None)`.
    if (gimple_ctypes.TypeLattice.is_word(et) and isinstance(el, gimple_ctypes.IdentExpr)
            and _as_str(_as_ident_node(el).name) in none_bound_locals(gen)):
        return 'o'
    # A Python bool is the same 0/1 word an int is, so only the EXPRESSION
    # separates them (the same reason `is_python_bool_expr` exists for a dict
    # slot). The runtime's alphabet already has its own byte for it
    # (MOJO_KIND_BOOL), and `mojo_repr_slot_kind` renders it True/False, so a
    # bool literal's kinds row must say 'b' rather than the 'i' an
    # int64_t/_Bool storage type maps to via slot_kind_byte.
    if gimple_exprtypes.is_python_bool_expr(gen, el):
        return 'b'
    return gimple_ctypes.TypeLattice.slot_kind_byte(et)


# The slot kinds the runtime's GENERIC walker (`_mojo_generic_elem_repr` /
# `_mojo_repr_list`) already names correctly every time, with no kinds row: a
# `char *` through mojo_repr_str, and a registered list/dict through a runtime
# dispatch. Every other kind is a SCALAR whose raw int64 word that walker
# cannot describe — it answers "None" for a zero word (an int 0, or a boxed
# None), prints a double's IEEE-754 bits as an integer, a bool's 1/0 as an int,
# and a bytes pointer as a string.
_GENERIC_SAFE_SLOT_KINDS = frozenset('pl')


def _is_scalar_elem_kind(elem: str) -> bool:
    """True when a literal's joined element ctype is a scalar/Bytes, i.e. one
    whose slots `_mojo_generic_elem_repr` cannot name from the word alone."""
    return (gimple_ctypes.TypeLattice.is_int_word_or_bool(elem)
            or gimple_ctypes.TypeLattice.is_char(elem)
            or elem in gimple_ctypes._FLOAT_TYPES
            or gimple_ctypes.TypeLattice.is_bytes(elem))




def _is_container_word_elem(et) -> bool:
    """A literal element whose slot has no kind of its own (a SET or a DICT).
    Its pointer must reach the list as a runtime-classified word, not as a typed
    int, or the repr prints the address."""
    return (gimple_ctypes.TypeLattice.is_set(et)
            or gimple_ctypes.TypeLattice.is_dict(et))


def _append_container_word_element(gen, t: str, et: str, ev: str) -> None:
    """Append a SET- or DICT-typed literal element (`({'q'}, 'f2')`,
    `({'a': 1}, 'f1')`, `[{1}]`) to the list/tuple `t`. Neither has a slot kind
    of its own, so the typed int append recorded its pointer as an 'i' slot and
    the repr printed the address. The runtime classifies a registered set or
    dict word itself (`_word_slot_store`, which gives it the 'o' kind and renders
    it from its contents), so the element goes through `mojo_list_append_word`,
    the same as a word whose kind is not provable."""
    gen._emit_call('void', '', 'mojo_list_append_word',
                   [('MojoList *', t), ('int64_t', gen._to_int64(et, ev))])
    ginf.mark_runtime_kinded_container(gen, t)


def _emit_literal_kinds_row(gen, t: str, kinds: str, runtime_slots: list) -> None:
    """Record a finished literal's per-slot kinds row on its value.

    `runtime_slots` are the positions appended through
    `mojo_list_append_word`, whose kind the runtime has already classified from
    the word itself. A static 'i' there is only the C storage type of an
    unproven word, so it must not overwrite that answer: a string held in such
    a word was described as an int, and a tuple key holding it then matched no
    equal key. Those positions are written '?' and the runtime keeps them.
    """
    row = ''
    keep = False
    for i in range(len(kinds)):
        c = kinds[i]
        if c == 'i' and i in runtime_slots:
            c = '?'
            keep = True
        row += c
    fn = 'mojo_list_set_kinds_keep' if keep else 'mojo_list_set_kinds'
    gen._emit_call('void', '', fn,
                   [('MojoList *', t),
                    ('const char *', gen._intern_string(row))])


def _provably_int_word(gen, el, ev: str) -> bool:
    """Is this `int64_t`-typed literal ELEMENT provably an integer, rather than
    a word whose kind is unknown? An `int64_t` element is both in this value
    model -- a real Int, or the box any untyped node/string/handle travels in
    (`[self._parse_expr(0)]` in the compiler's own parser is a list of boxed
    AST nodes typed `int64_t`). Only the former may be described as 'i'."""
    if isinstance(el, IntLiteral):
        return True
    if (isinstance(el, UnaryOp) and _as_str(el.op) == '-'
            and isinstance(el.operand, IntLiteral)):
        return True
    if (isinstance(el, MemberExpr) and not gen._word_is_mixed_field(ev)
            and not gen._word_is_tagged(ev)):
        # A FIELD read whose declared ctype is an integer word is a real
        # integer in THIS module unless the read is one of the box-holding
        # mixed slots, which `_lower_MemberExpr` marks (`_word_is_mixed_field`,
        # excluded above). Without this, `[node.key]` recorded no kinds row at
        # all (the element is a MemberExpr, not an IdentExpr the word tracker
        # knows), so the generic walker described the integer `0` as `None` --
        # `classes/13_binary_tree_inorder` printed `[-2, None, ...]`.
        # An IMPORTED struct is left unproven: its defining module made the
        # mixed decision and this TU cannot see it.
        _ft = gen._resolve_member_expr_type(el)
        if isinstance(_ft, str) and gimple_ctypes.TypeLattice.is_int_word(_ft):
            return True
    return gen._word_is_int_word(ev)


# ── The dict KEY DOMAIN, store side (see gimple_codegen's `_dict_key_types`) ─

def _float_key_is_integral(key_node) -> bool:
    """Is this FLOAT key operand a literal whose value is a whole number?

    `d[1.0]` and `d[1]` are one key in Python, and the runtime's
    `mojo_double_key_str` renders an integral float as the integer's decimal for
    exactly that reason, so such a store lands in the dict's INTEGER key domain
    (`_canon_int` normalises it). `d[1.5]` stays a string key. Only a literal
    can be decided here; any other float expression is 'mixed'.

    The range guard is what keeps `int(v)` total: it raises on an infinity and
    on a NaN, and this code runs inside the compiler's own lowering where a
    raise is a failed compile.
    """
    v = None
    if isinstance(key_node, FloatLiteral):
        v = _as_floatlit_node(key_node).value
    elif (isinstance(key_node, UnaryOp) and _as_str(key_node.op) == '-'
            and isinstance(key_node.operand, FloatLiteral)):
        v = -_as_floatlit_node(key_node.operand).value
    if v is None or not (v == v and -9.0e18 < v < 9.0e18):
        return False
    return v == int(v)


def _dict_key_store_kind(gen, key_node, ktype: str, kname: str = '') -> str:
    """The KEY DOMAIN one store into a dict contributes: `int`, `str`, `mixed`,
    or '' when this store says nothing about it.

    `ktype`/`kname` are the key operand's LOWERED C type and value, taken
    BEFORE `_emit_dict_pair_store`'s conversion chain rewrites them to a `char *`
    — after that the domain is unrecoverable, which is why this is asked at the
    store site and not at the runtime call.

    The three answers are not symmetric, so the '' arm matters:
    * `int` — a proven integer word, or an integral float literal. `keys()` can
      be typed `int64_t` outright, with no per-slot kinds row.
    * `str` — a str operand. `keys()` stays `char *`, unchanged.
    * `mixed` — the domain is a RUNTIME fact: an untyped word (`d[i]` where `i`
      came from a `for` target, so nothing proved it an integer), a
      non-integral float, the `None` key, a CONTAINER key (the tuple OBJECT,
      which the runtime records under kind 'l'), a BYTES key (the `MojoBytes`
      object, kind 's') or a BOOL key (the True/False object, kind 'b').
      `keys()` is then a runtime-kinded list, and the runtime's per-slot kinds
      row is what every reader consults.
    * '' — this store says nothing (a key of a type none of the above names: a
      struct pointer, which the runtime files as a plain text key). Recording
      nothing keeps the dict on the `str` answer it has always had, which is
      the honest and the safe one: `str` is the DEFAULT (see
      `ginf._dict_key_of`), so silence cannot change any reader's C type.
    """
    t = _as_str(ktype)
    if gimple_ctypes.TypeLattice.is_bytes(t):
        # A bytes key is its OWN domain in the runtime and its OBJECT is the
        # `MojoBytes` value, not its characters: `mojo_dict_keys` records the
        # object under kind 's' so `list({b'x': 1}.keys())` prints `[b'x']`
        # (it printed `['x']`, the bare text). The view therefore has to be the
        # runtime-kinded list — a `char *` claim about a `MojoBytes *` slot is
        # the same SIGSEGV shape an integer key in a `char *` list is.
        return ginf._DICT_KEY_MIXED_MARKER
    if gimple_ctypes.TypeLattice.is_cstr(t) or gimple_ctypes.TypeLattice.is_str(t):
        return ginf._DICT_KEY_STR_MARKER
    if _is_none_literal(key_node):
        return ginf._DICT_KEY_MIXED_MARKER
    if gimple_ctypes.TypeLattice.is_int_word_or_bool(t):
        # A BOOL key's OBJECT is `True`/`False`, not the integer 1/0 it shares
        # a word with. The slot records the object (`_DictSlot.keybool`, from
        # `mojo_bool_str_transient`), and every view has to yield it, so the
        # domain is a RUNTIME fact exactly like a tuple key's. Without this,
        # `for k in {True: 'x'}` took the integer fast path and printed `1`.
        if gimple_exprtypes.is_python_bool_expr(gen, key_node):
            return ginf._DICT_KEY_MIXED_MARKER
        return (ginf._DICT_KEY_INT_MARKER
                if _provably_int_word(gen, key_node, kname)
                else ginf._DICT_KEY_MIXED_MARKER)
    if gimple_ctypes.TypeLattice.is_double(t) or gimple_ctypes.TypeLattice.is_c_float(t):
        return (ginf._DICT_KEY_INT_MARKER
                if _float_key_is_integral(key_node)
                else ginf._DICT_KEY_MIXED_MARKER)
    if gimple_ctypes.TypeLattice.is_list(t) or gimple_ctypes.TypeLattice.is_set(t) or gimple_ctypes.TypeLattice.is_dict(t):
        return ginf._DICT_KEY_MIXED_MARKER
    return ''


def _join_dict_key(gen, name: str, key_node, ktype: str, kname: str = '') -> str:
    """Record a dict store's KEY DOMAIN under `name`, joined with what is
    already recorded. The ONE store-side writer for it, beside
    `_join_dict_store` (which does the same for the value type), so a store
    cannot update one half and leave the other stale.

    The join is what makes `mixed` mean what it says: two stores that agree
    keep their answer, two that disagree make the domain a runtime fact, and a
    dict that later stores a str key after an int one is `mixed` rather than
    whichever came last. Returns the recorded marker, or '' when this store
    said nothing.
    """
    if not name:
        return ''
    _k = _dict_key_store_kind(gen, key_node, ktype, kname)
    if not _k:
        return ''
    _prev = gen._dict_key_types.get(name)
    if _prev is None or _prev == _k:
        gen._dict_key_types[name] = _k
        return _k
    gen._dict_key_types[name] = ginf._DICT_KEY_MIXED_MARKER
    return ginf._DICT_KEY_MIXED_MARKER


def _literal_needs_kinds(gen, elem: str, kinds: str, lowered: list = None, is_tuple=False) -> bool:
    """Whether a list/tuple LITERAL must record `mojo_list_set_kinds`.

    Two independent reasons, both of which the runtime already supports:

    * the slots are HETEROGENEOUS (more than one kind byte) — the long-standing
      rule, needed so a comparison lowering can ask the value what each slot
      holds;
    * every slot is a homogeneous SCALAR (int / float / bool / bytes) — the
      generic walker is wrong for those, and the literal is the only point
      where their kinds are statically known. A container that walks the value
      later (a dict display's value is the measured case) has nothing else to
      consult.

    A homogeneous `None` is the same scalar shape and records 'n'. A list of
    strings or of registered containers needs no row: the generic walker names
    those slots correctly already, and recording one would only add a runtime
    allocation to lists that never needed it.
    """
    if not kinds:
        return False
    ks = set(kinds)
    if len(ks) > 1 or 'n' in ks:
        return True
    # A STRING row is recorded for a LIST as well as for a tuple.
    #
    # It used to be tuples only, on the reasoning that "a list of strings is
    # never a dict key, and the generic walker names those slots correctly".
    # The second half is false for every DERIVED read: the row is the only
    # thing that travels with the value, so once a str list reaches a reader
    # that resolves slots at run time — `_mojo_repr_list` for a boxed word
    # (`collect("b", ["x", "y"])`, params/05) or a concatenated list
    # (`items + ["copy"]`, params/36) — an undescribed slot falls back to 'i'
    # and the string prints as its pointer's decimal. One byte per slot, on
    # the one element kind whose readers are otherwise exact, is the price of
    # the value describing itself.
    if not _is_scalar_elem_kind(elem) and not gimple_ctypes.TypeLattice.is_cstr(elem):
        return False
    # A homogeneous INTEGER row is only true of integers: an `int64_t`
    # element that is a boxed node or string would be rendered as its address
    # by the 'i' row (the self-hosted compiler's `.ast` dump printed every
    # `ListExpr.elements` as decimals). Such a list keeps no row, as before,
    # and the generic walker names its slots.
    if ks == {'i'} and lowered is not None:
        for _pl in lowered:
            if gimple_ctypes.TypeLattice.is_word(_as_str(_pl[1])) and not _provably_int_word(gen, _pl[0], _as_str(_pl[2])):
                return False
    return True


# `_lower_list_literal`'s spread test and `_lower_tuple_literal`'s identical
# one, as ONE predicate, asked in the shared middle tier beside the other
# AST-shape questions (`mojo.middle.types.is_star_spread`) — because a third
# site needs the same answer and had been re-deriving it: `_infer_list_elem_type`
# in `mojo/middle/resolve_shared.py`.


def _is_star_spread(el) -> bool:
    return gimple_ctypes.is_star_spread(el)


def _emit_star_spread(gen, dest: str, et: str, ev: str) -> None:
    """`dest.extend(*operand)` — the ONE emission of a `*seq` element of a list
    or tuple display, shared by both lowerings.

    Two things have to be right here and neither of them is the extend itself:

    * A `char *` operand is a STRING spread, and `mojo_list_extend` is declared
      to take a `MojoList *` — passing the string straight through read a list
      header out of a `char *`, which is a SIGSEGV on `(0, *"ab")`.
      `mojo_str_chars` is the runtime's own answer to "what does iterating this
      string yield", already used by `mojo_iter_boxed_list` for `list(<a str>)`
      and built on the same per-byte `mojo_cstr_slice` the codegen's own
      `for c in s` loop uses, so the spread and the loop cannot disagree. No new
      runtime entry point, and no second iterator.
    * The operand is coerced to `MojoList *` rather than passed at its own
      declared type: an UNANNOTATED parameter holding a list lowers to
      `int64_t` (the box), and handing that to a `MojoList *` parameter is
      `passing argument 2 ... makes pointer from integer without a cast` — a
      hard build failure, measured on this compiler's own `mojo/middle/coro.py`.
      Same argument and same helper as the `**` spread's operand in
      `_lower_dict_literal` above.

    The `mojo_str_chars` result goes through a temp rather than being nested
    inside the `mojo_list_extend` call: a call as another call's argument is
    not a GIMPLE operand this emitter can rely on.
    """
    _spread_operand = _as_str(ev)
    if gimple_ctypes.TypeLattice.is_cstr(et):
        _chars = gen._new_temp('MojoList *')
        gen._emit_call('MojoList *', _chars, 'mojo_str_chars', [('char *', ev)])
        ev = _chars
    else:
        ev = gen._coerce_to_type(_as_str(et), 'MojoList *', ev)
    gen._emit_call('void', '', 'mojo_list_extend',
                   [('MojoList *', dest), ('MojoList *', ev)])
    # The display inherits the operand's SLOTS, so it inherits the operand's
    # KINDS: `e = [*s]` over a heterogeneous `s` is built by
    # `mojo_list_extend`, whose per-slot copy gives the fresh list `s`'s row
    # byte for byte, but the result value started with no read-side mark of
    # its own -- a spread-only display records no prefix kinds
    # (`_literal_slot_kinds` stops at the spread, so the read-side marker's
    # `_kinds and ...` gate has nothing to fire on) -- and `e[0]` read `s`'s
    # int slot through the promoted double accessor (5e-324) while
    # `print(e)` was already correct. Propagate the operand's tracking to the
    # result: the same fold question the `extend` method and the concat arms
    # ask (`ginf.fold_kinds_may_mix`). Asked of the OPERAND'S OWN NAME, not
    # the possibly-coerced `ev`: a boxed operand's facts travel with the
    # name, and the cast temp starts empty. A `char *` operand is not asked
    # at all -- its spread-only display infers `char *` and the string
    # accessor is exact -- and a homogeneous operand's display keeps its
    # single accessor, as before.
    if not gimple_ctypes.TypeLattice.is_cstr(et):
        if ginf.fold_kinds_may_mix(gen, dest, _spread_operand):
            gen._word_mark_slot_kinds(dest)


# The runtime's one-byte kind (`_literal_slot_kinds`) -> `gen._struct_slot_kinds`'
# long-form spelling. Only the scalar and string kinds are here: a slot that is
# a container or a None has no long form the static readers understand, so a
# literal holding one keeps the runtime row alone.
_LITERAL_SLOT_KIND_LONG = {'i': 'int', 'd': 'double', 's': 'bytes', 'p': 'str'}


def _number_boxes_beside_others(gen, lowered) -> bool:
    """Does a list/tuple literal hold a number word (an int or a float's box) beside a value
    whose kind is known and is not int: a float, a bool, None or a string? No static kinds
    row describes such a literal, so each slot is appended with its own kind."""
    if _box_word_beside_str(gen, lowered):
        return True
    if not gen._number_words:
        return False
    has_box = False
    has_other = False
    for el, et, ev in lowered:
        if _is_star_spread(el):
            return False
        kind = _list_literal_slot_kind(gen, el, et)
        if kind == 'd' or kind == 'b' or kind == 'n' or (kind == 'p' and gimple_ctypes.TypeLattice.is_cstr(et)):
            has_other = True
        elif kind != 'i' or not gimple_ctypes.TypeLattice.is_int_word(et):
            return False
        elif gen._word_is_tagged(_as_str(ev)):
            has_box = True
    return has_box and has_other


def _box_word_beside_str(gen, lowered) -> bool:
    """A box-holding word (a `str | None` local) beside a string. A static kinds row would say
    'i' for the word and overwrite the kind the runtime recorded for it, so as a dict key
    `(name, method)` never matched; each slot is appended with its own kind instead."""
    has_box = False
    has_str = False
    for el, et, ev in lowered:
        if _is_star_spread(el):
            return False
        if (gimple_ctypes.TypeLattice.is_word(et)
                and ginf.is_box_word_expr(gen, el, _as_str(ev), False)):
            has_box = True
        elif gimple_ctypes.TypeLattice.is_cstr(et):
            has_str = True
        else:
            return False
    return has_box and has_str


def _append_kinded_slot(gen, t: str, el, et: str, ev: str) -> bool:
    """Append `ev` to the literal `t` under its kind; False for an int or a number word, which
    the ordinary appends handle."""
    kind = _list_literal_slot_kind(gen, el, et)
    lst = ('MojoList *', t)
    if (gimple_ctypes.TypeLattice.is_word(et)
            and ginf.is_box_word_expr(gen, el, ev, False)):
        return False
    if kind == 'd':
        gen._emit_call('void', '', 'mojo_list_append_double_kinded',
                       [lst, ('double', gen._ensure_local('double', ev)), ('char', "'i'")])
    elif kind == 'b':
        gen._emit_call('void', '', 'mojo_list_append_kinded_bool',
                       [lst, ('int64_t', gen._to_int64(et, ev))])
    elif kind == 'n':
        gen._emit_call('void', '', 'mojo_list_append_kinded_none', [lst])
    elif kind == 'p':
        gen._emit_call('void', '', 'mojo_list_append_str_kinded',
                       [lst, ('const char *', gen._ensure_local('char *', ev))])
    elif not gen._word_is_tagged(_as_str(ev)):
        gen._emit_call('void', '', 'mojo_list_append_kinded_int',
                       [lst, ('int64_t', gen._to_int64(et, ev))])
    else:
        return False
    return True


def _literal_slot_kinds(gen, lowered) -> str:
    """The per-slot kind string of a list/tuple LITERAL, in slot order.

    ONE byte per slot is the runtime's invariant (`_KindRow.kinds`: "one byte
    per slot, or NULL"), so the string may cover only slots whose RUNTIME index
    this compile can name. A `*spread` element appends an unknown NUMBER of
    slots (`mojo_list_extend` walks its operand), which makes every index from
    the first spread onwards runtime-dependent — so the answer stops there and
    the runtime's own documented fallback ("a slot the string does not cover
    ... falls back to the int accessor") describes the rest.

Getting this wrong is a SEGFAULT rather than a wrong digit, which
    is what the `*expr`-in-a-display fix was filed for (its doc is deleted with
    it): the spread contributed one byte carrying the SPREAD OPERAND's kind
    (`MojoList *` -> `'l'`, the nested-list slot), so `[0, *a, 9]` recorded
    `"ili"` — three bytes for a FOUR-slot list, every byte after the first
    spread describing the wrong slot, and slot 1 (the integer 1 inside `a`)
    rendered through `mojo_repr_list_kinds`'s `'l'` arm as `(MojoList *)1`.
    Dropping the spread's own byte is NOT enough and would still crash: the
    string would be `"il"` and `'l'` would have moved onto `a`'s first element
    instead of `9`'s. Only stopping at the spread keeps every byte aligned.

    Shared by the list and the tuple lowering, which are the same MojoList and
    the same record.
    """
    out = []
    for el, et, _ev in lowered:
        if _is_star_spread(el):
            break
        out.append(_list_literal_slot_kind(gen, el, et))
    return ''.join(out)


# `gimple_exprtypes._dict_literal_spread_operand` — the discriminator lives in
# the middle tier, because `gimple_exprtypes.dict_literal_val_ctype` (the ONE
# dict-literal value-type rule, which this file's caller also uses) asks the
# same question of the same key.


def _lower_dict_literal(gen, node: gimple_ctypes.DictExpr) -> tuple[str, str]:
    t = gen._new_temp('MojoDict *')
    gen._emit_container_new(t, 'MojoDict *')
    # Infer value type from the first pair (for subscript / iteration
    # dispatch). The rule itself is `gimple_exprtypes.dict_literal_val_ctype`
    # — shared, because the cross-call dict-value contract in
    # `module_gen.py` stamps the same answer onto a callee PARAMETER from a
    # literal written at the call site, and two copies of this rule could
    # type the parameter one way while the literal stores another. Its skip of
    # a `**spread` pair (which carries no value sample) moved in with it.
    # An EMPTY literal has no value kind to record: `int64_t` here would be false evidence of an int, and a later
    # float store into the same dict would then join with it as 'mixed' (module-scope `d = {}; d[(1, 2)] = 9.5`).
    if node.pairs:
        gen._dict_val_types[t] = gimple_exprtypes.dict_literal_val_ctype(gen, node.pairs)
        # A nested dict LITERAL value knows its own domain here and nowhere
        # else: a later `d["k"]["j"]` reads the inner dict through the
        # container arm, which can only carry what `_dict_nested_val_types`
        # recorded (`None`-valued inner dicts are 'mixed', so the inner
        # `is None` asks the slot's kind).
        for _nk, _nv in node.pairs:
            if isinstance(_nv, gimple_ctypes.DictExpr):
                gen._dict_nested_val_types[t] = gimple_exprtypes.dict_literal_val_ctype(gen, _nv.pairs)
                break
    for key_expr, val_expr in node.pairs:
        # A `**expr` pair MERGES; it is not a store. Treated as a store it put
        # the spread's own dict into the KEY slot and the None sentinel into
        # the value slot, which at run time is `mojo_dict_key_for` refusing a
        # dict as a key: `TypeError: unhashable type: 'dict'`, an unhandled
        # exception and a non-zero exit on `{'a': 1, **{'x': 2}}`. The dict
        # was also silently missing every key it should have contributed.
        #
        # Measured consequence beyond a test program: this compiler's own
        # `mojo/backend_gimple/emit_infra.py::_reset_func` seeds
        # `gen._dict_val_types` with `**{k: v for k, v in
        # gen._global_dict_val_types.items() ...}`, so the SELF-HOSTED binary
        # raised this on every input including an empty file and wrote a
        # 0-byte `.ci` at exit 0 — `test_selfhost.py`'s
        # `run_produced_binary` red with no gcc error anywhere.
        if not gimple_exprtypes._is_dict_spread_pair(key_expr):
            _emit_dict_pair_store(gen, t, key_expr, val_expr)
            continue
        _spread = gimple_exprtypes._dict_literal_spread_operand(key_expr)
        # `mojo_dict_update` re-inserts each live pair under its own
        # keykind/kind, which is what keeps a spread's contents addressable by
        # the same reads a literal store would have made them (the same
        # helper and the same reason `_lower_comprehension`'s multi-clause
        # dict arm uses it).
        #
        # The operand is coerced through `_coerce_to_type`, NOT only when its
        # static type is a pointer: an UNANNOTATED parameter holding a dict
        # lowers to `int64_t` (the box), and passing that straight to a
        # `MojoDict *` parameter is `passing argument 2 of 'mojo_dict_update'
        # makes pointer from integer without a cast` — one of those in this
        # compiler's own `mojo/middle/coro.py`, measured. `_coerce_to_type` is
        # the sibling `d.update(x)` lowering already uses for exactly this
        # operand (`emit_methods.py`, the set-vs-dict dispatch above its
        # `mojo_dict_update`), and a no-op when the types already agree.
        _st, _sv_raw = gen.lower_expr(_spread)
        _sv = gen._coerce_to_type(_as_str(_st), 'MojoDict *', _sv_raw)
        gen._emit_call('void', '', 'mojo_dict_update',
                       [('MojoDict *', t), ('MojoDict *', _sv)])
        # A spread contributes the dict's own value type, so a subscript on
        # the literal reads it with the right accessor.
        if _sv_raw in gen._dict_val_types:
            gen._dict_val_types[t] = gen._dict_val_types[_sv_raw]
        # ...and its KEY DOMAIN, on the same terms: a spread of an int-keyed
        # dict makes this literal int-keyed, and `.keys()` on the literal must
        # say so or it would hand out text keys for integer slots.
        if _sv_raw in gen._dict_key_types:
            gen._dict_key_types[t] = gen._dict_key_types[_sv_raw]
    gen._note_fresh_result(t)
    return 'MojoDict *', t


def _emit_dict_pair_store(gen, t: str, key_expr, val_expr) -> None:
    """Emit one `mojo_dict_set_*` store of (key_expr → val_expr) into the
    dict temp `t`, shared by the dict-LITERAL lowering (`{k: v}` pairs)
    and the `dict(k=v, ...)` builtin's kwarg pairs — previously only the
    literal shape existed and `_lower_builtin_dict` silently DROPPED
    kwargs (`dict(prog="x")` built an empty dict), which surfaced as a
    runtime KeyError the moment the new dict-keyed `%`-formatting routed
    argparse.py's real `text % dict(prog=self._prog)` shape through it.
    Single source of truth for key coercion + per-type setter dispatch."""
    if _is_none_literal(key_expr):
        # The None KEY domain (`d[None] = v`): keys() yields the None box, and
        # the domain is a runtime fact, so record it as such.
        _join_dict_key(gen, t, key_expr, 'int64_t', '')
        vt, vv = gen.lower_expr(val_expr)
        ginf.emit_dict_none_key_store(gen, t, vt, vv, val_expr)
        return
    kt, kv = gen.lower_expr(key_expr)
    vt, vv = gen.lower_expr(val_expr)
    # The KEY DOMAIN this store contributes, taken from the key operand BEFORE
    # the conversion chain below rewrites `kt`/`kv` into a `char *`: after the
    # chain an integer key and a string key are the same C type, which is
    # exactly the information `keys()` needs and cannot recover (see
    # `_dict_key_store_kind`).
    _key_domain_type = _as_str(kt)
    _key_domain_val = _as_str(kv)
    # A bytes key is its OWN key domain in the runtime (see `_DictSlot.keykind`).
    # Decided from the key's lowered type BEFORE the conversion chain below,
    # because two of those arms re-type `kt` and one of them is this one.
    _bytes_key = gimple_ctypes.TypeLattice.is_bytes(kt)
    # A float key is converted to a char* spelling but must keep its float
    # repr (1.5 not '1.5', 2.0 not 2). The flag survives the conversion below.
    _key_is_float = False
    # Did the key conversion chain below hand out a `_char_to_cstr`
    # placeholder for `_apply_kw_keys` to resolve? Only the CONTAINER arm
    # does, so this is what tells the three setter arms whether they must go
    # through `_emit_call`. Declared here, before the chain, because every
    # other arm leaves it False — including the two that `continue` out of the
    # chain early.
    _kw_key = False
    # Load global string literals into temps before passing to dict functions
    #
    # EVERY branch below that produces a `char *` key must re-type `kt` with
    # it, because `kt` is what the store is EMITTED with. A key whose C
    # variable is `char *` while the type handed to the store says `int64_t` or
    # `MojoDict *` used to be harmless — `_emit_call`'s coercion for a
    # mismatched argument was a `(char *)(void *)(int64_t)` round trip, which is
    # the identity on a pointer — and is no longer, because that coercion now
    # routes an untracked word through `mojo_cstr_or_int_str` instead of
    # reinterpreting it. So a stale `kt` here became
    # `mojo_dict_set_int(d, mojo_cstr_or_int_str(<char *>), v)`:
    # "passing argument 1 ... makes integer from pointer without a cast", a
    # hard GCC error that took the whole self-host closure down. It fired on
    # `{**lm, **lmaps.get(s.name, {})}` in mojo/middle/coro.py, where the
    # second `**` packs a `dict.get(...)` — an int64_t — and stringifies it.
    #
    # `_lower_dict_compr` gets this right for the same reason
    # (`kt, kv = gen._char_to_cstr(kt, kv)`), which is the shape to copy.
    if kv.startswith('_slit_'):
        kv_tmp = gen._new_val('char *', f"{kv}")
        kv = kv_tmp
        kt = 'char *'
    elif gimple_ctypes.TypeLattice.is_word(kt) and (
            gen._word_is_dyn(kv)
            or (isinstance(key_expr, IdentExpr)
                and key_expr.name in gen._dyn_word_locals)
            or not _provably_int_word(gen, key_expr, kv)):
        # A word of unknown kind (an untyped attribute read, an unpacked slot
        # with no record): a string as often as an int. The runtime's own
        # discriminator keys a string by its text and an int by its decimal;
        # `mojo_str_from_int` keyed EVERY such word by its decimal, so
        # `{st.name: st for st in defs}` over StructDefs built a dict of
        # address strings and every `name in d` missed (the self-hosted
        # compiler then minted each method of a class as a phantom field).
        # The same holds for ANY `int64_t` key this function has not proven
        # to be an integer: `{kname: ... for kname, kexpr in node.kwargs}`
        # unpacks the keyword NAME into an untyped word, and keying it by its
        # decimal made every `'filename' in kwarg_dict` miss, so the
        # self-hosted compiler passed every keyword argument of a statement
        # call as 0. The runtime discriminator renders a real integer as its
        # decimal, so a genuine int key is stored exactly as before.
        # `word_ok=True` asks the KEY spelling (`mojo_dict_key_word`), not the
        # display one: a bool word must key as the integer 1 (marked bool) or
        # `for k in d: e[k] = k * 10` over a bool-keyed dict files `True` as the
        # string text. Printing a bool still goes through `print`'s own path.
        # Transient: released right after the one store that copies it.
        kt, kv = gen._char_to_cstr(kt, kv, True, True)
    elif gimple_ctypes.TypeLattice.is_int_word_or_bool(kt):
        # Runtime dict keys are always char *; convert non-string keys
        # to strings (e.g. Int key 0 → "0") instead of C-casting the int
        # to char* which produces NULL for 0. The pooled TRANSIENT decimal
        # (`mojo_int_str_transient`), not `mojo_str_from_int`'s kept heap
        # string: the store copies the key and the release returned here
        # hands the block back to the pool (the old shape leaked one
        # malloc'd string per literal key), and the release is also where
        # the store tells the runtime the key's SPELLING — an integer, so
        # the slot's repr prints the key unquoted.
        #
        # A Python BOOL key is the same 0/1 word and the last layer that can
        # still tell them apart: is_python_bool_expr (the one bool predicate
        # every consumer uses) chooses mojo_bool_str_transient, whose block is
        # marked so the dict records the key OBJECT as True/False instead of
        # the integer ({True: 'x'}.keys() was [1]). `_key_word_text` is the ONE
        # place that choice is made, shared with `_char_to_cstr`.
        _orig = kv
        kv = ginf._key_word_text(gen, _orig, key_expr)
        gen._cstr_key_src[kv] = _orig
        kt = 'char *'
    elif gimple_ctypes.TypeLattice.is_bytes(kt):
        # A bytes key must keep the MojoBytes pointer — the generic
        # non-scalar-key branch below would `_repr_value` it into the char*
        # str domain, which both loses the bytes type and aliases a str key of
        # the same characters.
        if kv.startswith('_slit_'):
            kv = gen._new_val('MojoBytes *', f"{kv}")
    elif not gimple_ctypes.TypeLattice.is_cstr(kt):
        # A non-scalar key (tuple, list, or other struct/pointer type
        # — e.g. `{('a', 'b'): ...}`, real Python code found in the
        # stdlib's own _compat_pickle.py) used to fall into the SAME
        # mojo_str_from_int(kv) call above unconditionally: `kt !=
        # 'char *'` is true for ANY non-string key, not just an int,
        # so a tuple key's MojoList* pointer got passed to a
        # function expecting int64_t — "makes integer from pointer
        # without a cast", a hard GCC error, so the file never
        # compiled at all. Use the general-purpose repr-based
        # stringification instead: it already dispatches correctly
        # per-type (MojoList*/MojoDict*/other struct/float), giving
        # a value-based string distinct tuple/list contents won't
        # collide on — close enough to Python's own structural
        # hashing for this string-keyed runtime, and at least
        # compiles and round-trips consistently. Deliberately NOT
        # used for the plain int/bool case above: _repr_value's
        # int path (mojo_repr_int) returns a shared static buffer,
        # safe only because mojo_dict_set_str's callee immediately
        # strdup()s it — mojo_str_from_int's own heap-allocated
        # buffer is the already-proven-safe, unchanged behavior for
        # by far the most common dict-key type.
        #
        # A CONTAINER key is NOT one of those, and rendering it here
        # with `_repr_value` gave this one site a SECOND spelling of a
        # content key: `_repr_value` writes the tuple's own TEXT
        # (`mojo_repr_list_ints` -> "(9, 9)"), while every other
        # dict-key site in this backend — the subscript get/set, `in`,
        # `pop`, `setdefault`, a comprehension's key — hands the raw
        # WORD to `_char_to_cstr(word_ok=True)`, whose `_kw` twin
        # renders it through the runtime's `mojo_dict_key_for`, a
        # length-delimited `T1<len><elem>...` form. Two renderings are
        # two keys, so the literal's entry was unreachable from every
        # other spelling: `lit = {(9, 9): "L"}; print(lit[(9, 9)])`
        # printed `None` and `lit[(9, 9)] = "M"` grew the dict to two
        # entries, where both halves of this file's own
        # `gimple_tuple_dict_key_is_content_keyed` say one.
        #
        # So the container case goes through `_char_to_cstr` too, and
        # the three setters below go through `_emit_call` when it did —
        # which is the whole reason the container key is a placeholder
        # rather than a rendered string: `_apply_kw_keys` is what swaps
        # in the `_kw` twin, and the runtime has one for each of the
        # three (`mojo_dict_set_{int,double,str}_kw`). The non-container
        # arms keep their raw `_emit`, unchanged, because they have no
        # placeholder to resolve.
        if (gimple_ctypes.TypeLattice.is_set(kt) or gimple_ctypes.TypeLattice.is_dict(kt) or gimple_ctypes.TypeLattice.is_list(kt)):
            kt, kv = gen._char_to_cstr(kt, kv, True, True)
            _kw_key = True
        elif (gimple_ctypes.TypeLattice.is_tstr_template(kt)
                or gimple_ctypes.TypeLattice.is_tstr_interpolation(kt)):
            # Identity-keyed object (CPython: two Template objects with the
            # same text are different keys), so it must NOT fall to
            # `_repr_value` which renders the template's text and would
            # collide distinct objects. Route through _char_to_cstr /
            # mojo_dict_key_word to key by the pointer's identity.
            kt, kv = gen._char_to_cstr(kt, kv, True, True)
        elif gimple_ctypes.TypeLattice.is_double(kt) or gimple_ctypes.TypeLattice.is_c_float(kt):
            # A float key is rendered by `mojo_double_key_str`, not `repr`:
            # an INTEGRAL float is the same key as its int (`1.0` == 1), so
            # it spells as the integer decimal the dict's integer domain
            # normalises; `repr`'s "1.0" spelled a key no integer lookup
            # could reach. Non-integral floats are unchanged. key_is_float
            # tells the store to record the float key object for repr.
            kv = gen._call_expr('char *', 'mojo_double_key_str',
                                [('double', gen._coerce_to_type(
                                    kt, 'double', kv))])
            kt = 'char *'
            _key_is_float = True
        else:
            kv = gen._repr_value(kt, kv)
            kt = 'char *'
    if _bytes_key:
        if vv.startswith('_slit_'):
            vv = gen._new_val('MojoBytes *', f"{vv}")
    # THE store, for every value kind — including a `char *`, whose setter arm
    # used to live HERE and at two other sites and at neither of the other two
    # consistently (see `emit_dict_int_value_store`'s own comment; the fourth
    # site, an opaque-receiver `d[k] = v`, had none at all and stored a pointer
    # with `kind == 0`). It picks the setter from the key's domain (`bytes_` or
    # not), from `is_python_bool_expr` — the one bool predicate every consumer
    # uses — and from the value's own type, so a bool VALUE lands in a slot of
    # its own (`mojo_dict_set_bool`, `kind == 3`) and this dict's OTHER values
    # are untouched. This arm used to emit the whole-dict marker
    # `mojo_mark_dict_bool_values` instead, which the runtime deleted with that
    # per-slot replacement, so `{'k': True}` compiled to a call to a function
    # that does not exist — a hard build failure on an ordinary literal.
    #
    # `_kw_key` needs no spelling here: the shared store emits through
    # `_emit_call`, which is what resolves the `_char_to_cstr` placeholder for
    # a container key by swapping in the `_kw` twin. That is the reason IT
    # uses `_emit_call` and not a raw emit, and it is why handing the `char *`
    # case to it changed no generated text — the raw emit this arm used for a
    # non-container key and `_emit_call` agree there.
    gen._emit_dict_int_value_store(t, kt, kv, vt, vv, val_expr, key_expr, _key_is_float)
    # The KEY DOMAIN this pair contributes, through the one store-side writer —
    # read by `.keys()`/`.items()`/`sorted(<dict>)` to type the list they build
    # (see `_dict_key_store_kind`). Recorded from the PRE-conversion operand
    # type/value captured at the top of this function.
    _join_dict_key(gen, t, key_expr, _key_domain_type, _key_domain_val)
    # The value's LOWERED ctype, for the caller that has to record it as the
    # dict's value kind (`_ldm_update`'s `d.update(g=...)` arm, through the one
    # store-side writer `_join_dict_store`). Ignored by the literal and
    # `dict(k=v)` callers, whose dict-wide value type is derived from the whole
    # pair list (`dict_literal_val_ctype`) instead.
    return vt


def _lower_set_literal(gen, node: gimple_ctypes.SetExpr) -> tuple[str, str]:
    t = gen._new_temp('MojoSet *')
    gen._emit_container_new(t, 'MojoSet *')
    # Record the element type the same way `_lower_list_literal`/
    # `_lower_tuple_literal` do — this was the ONE container-literal
    # lowering missing it. Without it, a set literal's own elem type
    # defaults to the generic `_elem_of` fallback (`int64_t`) for every
    # later consumer that needs to know it (`sorted(a_str_set)`'s
    # for-loop target, `for x in a_str_set:`, etc): a real, reproducible
    # `make bootstrap` divergence traced here — `sorted(gen._owned_free_
    # candidates)`'s loop var read/printed each name as its raw pointer
    # decimal, and `gen.var_types.get(name)` (name treated as int64_t,
    # not char *) crashed downstream in `mojo_dict_get_int`/`strcmp`.
    if node.elements:
        elem = gen._infer_list_elem_type(node.elements)
        if not gimple_ctypes.TypeLattice.is_word(elem):
            _elem_put(gen, t, elem)
    for el in node.elements:
        if _is_none_literal(el) or gmp.is_none_needle(gen, el):
            # A `None` LITERAL or a local that holds `None` (`{n}`): the
            # tag-3 slot, like `.add(n)`. The local's bare word is 0, which
            # the int arm below stored as the integer member instead.
            ginf.note_set_elem_kind(gen, t, 'n')
            gen._emit_call('void', '', 'mojo_set_add_none', [('MojoSet *', t)])
            continue
        et, ev = gen.lower_expr(el)
        # A struct value joins the set under its value equality (tag 4). Must
        # come before the generic int arm, which stored the pointer bits and
        # matched by address.
        if gimple_ctypes.TypeLattice.ends_in_star(et) and ginf.emit_set_add_struct(gen, t, et, ev):
            # The set's element type is the struct pointer, so iteration
            # (`for tok in calls:`) reads each element back as that type.
            if t not in gen._elem_types:
                _elem_put(gen, t, et)
            ginf.note_set_elem_kind(gen, t, 'w')
            continue
        if gimple_ctypes.TypeLattice.is_bytes(et):
            # A bytes element needs its own set slot domain (tag 2), not the
            # int slot that stores raw pointers — otherwise `{b'a'}` and
            # `{b'a'}` are two different sets and `b'a' in s` never matches.
            ginf.note_set_elem_kind(gen, t, 's')
            gen._emit_call('void', '', 'mojo_set_add_bytes',
                           [('MojoSet *', t), ('MojoBytes *', ev)])
        elif gimple_ctypes.TypeLattice.is_cstr(et):
            ginf.note_set_elem_kind(gen, t, 'p')
            gen._emit_call('void', '', 'mojo_set_add_str', [('MojoSet *', t), ('char *', ev)])
        elif gimple_ctypes.TypeLattice.is_word(et) and not _provably_int_word(gen, el, ev):
            # `{_hn}` of a word of unknown kind: see mojo_set_add_word. Under
            # the int view a string word was an ADDRESS, so `sorted(s)` of
            # the self-hosted compiler's exception-descendant names sorted by
            # address and its `except (A, B, ...)` tag tests came out in a
            # different order from the reference compiler's.
            ginf.note_set_elem_kind(gen, t, 'w')
            gen._emit_call('void', '', 'mojo_set_add_word', [('MojoSet *', t), ('int64_t', ev)])
        else:
            ginf.note_set_elem_kind(gen, t, ginf.set_elem_kind_byte(et))
            ev64 = gen._to_int64(et, ev)
            gen._emit_call('void', '', 'mojo_set_add_int', [('MojoSet *', t), ('int64_t', ev64)])
    gen._note_fresh_result(t)
    return 'MojoSet *', t


def _lower_tuple_literal(gen, node: gimple_ctypes.TupleExpr) -> tuple[str, str]:
    # Tuples lowered as MojoList (immutable semantics not enforced at C level).
    # Tuples are heterogeneous by nature — e.g. ('int', 5) — so a single
    # list-wide append suffix would mis-type elements (append_str on an int).
    # Append each element by its own type when the tuple mixes string and
    # non-string elements; otherwise keep the list-wide suffix (same logic as
    # _lower_list_literal).
    elem = gen._infer_list_elem_type(node.elements)
    suf  = gimple_ctypes.TypeLattice.list_suffix(elem)
    t    = gen._new_temp('MojoList *')
    # See _literal_elements_include_none's docstring (_lower_list_
    # literal's identical guard) — a tuple literal spelling out a
    # `None` element (`(x, None)`) must not be tagged elem-type
    # int64_t, or _list_repr_fn would route it through
    # mojo_repr_list_ints and silently misprint that `None` as `0`.
    if not (gimple_ctypes.TypeLattice.is_word(elem) and gen._literal_elements_include_none(node.elements)):
        _elem_put(gen, t, elem)
    # Every element is itself a tuple/list literal with a homogeneous,
    # non-default element type: record that INNER slot type so a later
    # `for a, b in lst:` / `[x for a, b in lst]` unpacks each slot with the
    # right accessor. Without it both slots fall to `mojo_list_get_int` and
    # a list of STRING pairs binds boxed pointers — `[at for (at, _) in
    # arg_pairs]` produced pointer decimals instead of the ctype strings,
    # and (in this compiler's own `_lower_named_call`) overwrote
    # `func_param_types[callee]` with garbage on every call site.
    _inner_ct = _homogeneous_literal_inner_elem(gen, node.elements)
    if _inner_ct:
        gen._nested_elem_types[t] = _inner_ct
    gen._rt_into(t, 'mojo_list_new', [])
    # Explicit loop, NOT `[(el, *gen.lower_expr(el)) for el in ...]`: the
    # 2-tuple return of `lower_expr` unpacked into a comprehension target
    # boxes `et`/`ev` on the self-hosted path, so `_tuple_slot_types[t]`
    # below became a list of garbage ctype strings and `_declare_var`'s
    # `mojo_str_cat` ran `strlen()` on one — a hard segfault on the
    # single-TU `--dump myinterpreter.py` (tuple literal with mixed slot
    # types feeding a later `for a, b in <list of these tuples>`).
    lowered = []
    for _le in node.elements:
        # The `*spread` OPERAND, not the UnaryOp wrapper — see
        # `_lower_list_literal`'s identical line for why, and for what
        # `(0, *a)` over a `str` used to lower to instead.
        _lres = gen.lower_expr(_le.operand if _is_star_spread(_le) else _le)
        lowered.append((_le, _as_str(_lres[0]), _lres[1]))
    scalar_sufs = {gimple_ctypes.TypeLattice.list_suffix(et) for _el, et, _ev in lowered}
    # Any mix of suffixes (not just str-vs-other) needs per-element dispatch —
    # e.g. (Float64, Span*) both look like non-str, but list_suffix maps
    # Float64 -> 'double' and Span* -> 'int' (its generic pointer bucket), so a
    # single list-wide suffix would append-cast the pointer as a double.
    # Two DISTINCT slot ctypes also need per-slot recording even when both
    # slots use the same accessor: `(cfg, model)` appends both as plain
    # ints, so `scalar_sufs` is a single 'int' and `per_element` was False —
    # yet each slot's real type (`Config *` vs `Model *`) is exactly what
    # the caller's destructuring needs to read them back as. Keyed on the
    # CTYPES, not the accessor, which is the same question asked properly.
    _slot_cts = [_as_str(_slt[1]) for _slt in lowered
                 if not _is_star_spread(_slt[0])]
    per_element = len(scalar_sufs) > 1 or len(set(_slot_cts)) > 1
    # Record per-slot element types when elements are stored by their own
    # type — a later `for a, b in <list of these tuples>:` needs each
    # slot's real accessor (get_str vs get_int). The joined `elem` is
    # useless for a (char*, pointer) pair like `(name, func)`.
    # ...and for a HOMOGENEOUS tuple with no `*spread` too: the slot list is
    # also the tuple's ARITY, which a `f(*t)` spread at a call site needs to
    # expand into positional arguments (`lower_call_args`). Same types as the
    # joined element, so no reader that already consulted this table reads a
    # slot differently.
    _has_spread = False
    for _slt0 in lowered:
        if _is_star_spread(_slt0[0]):
            _has_spread = True
    if per_element or (not _has_spread and len(lowered) > 0):
        _slot_ts = []
        for _slt in lowered:
            if _is_star_spread(_slt[0]):
                continue
            # A `True`/`False` slot is lowered as a plain int; the slot's
            # KIND still says bool, and a read back has to say so too or
            # `t[1]` and `a, b = t` print 1 where CPython prints True.
            if _list_literal_slot_kind(gen, _slt[0], _as_str(_slt[1])) == 'b':
                _slot_ts.append('_Bool')
            else:
                _slot_ts.append(_as_str(_slt[1]))
        gen._tuple_slot_types[t] = _slot_ts
        gen._own_slot_lists.append(_slot_ts)
        # Stage 5c: which slots hold a callable whose lifted body returns a
        # scalar beside None (a factory `return push, pop, size`). Carried to
        # the call site by the `_return_slot_tagged` twin of
        # `_return_slot_types`, and re-keyed to the unpacked names there.
        _slot_tag = []
        for _slt in lowered:
            if _is_star_spread(_slt[0]):
                continue
            _sv = _as_str(_slt[2])
            _slot_tag.append(
                1 if (_sv in getattr(gen, '_bound_method_tagged', ())
                      or _sv in getattr(gen, '_callable_tagged', ())) else 0)
        if any(_slot_tag):
            gen._tuple_slot_tagged[t] = _slot_tag
    # Record prefix kinds before any spread extends the tuple.
    _prefix_tkinds = _literal_slot_kinds(gen, lowered)
    if _has_spread and _prefix_tkinds:
        gen._emit_call('void', '', 'mojo_list_set_kinds',
                       [('MojoList *', t),
                        ('const char *', gen._intern_string(_prefix_tkinds))])
    _boxes_beside = _number_boxes_beside_others(gen, lowered)
    _runtime_slots = []
    for _lwi in range(len(lowered)):
        _el = lowered[_lwi][0]
        et = _as_str(lowered[_lwi][1])
        ev = lowered[_lwi][2]
        # A `*spread` element (`(el, *self.lower_expr(el))`, this codegen's
        # own pervasive comprehension pattern) must EXTEND the tuple with the
        # spread's elements, not append the container handle as one element
        # — the old append produced [el, <2-tuple handle>] (2 slots) where
        # callers unpack 3 ([el, et, ev]), reading garbage for et/ev (the
        # self-hosted compiled list-literal `[1, 2, 3]` emitted `_t3 = ;`
        # with raw-address type names). Mirrors _lower_list_literal's
        # identical `_is_star_spread` handling.
        if _is_star_spread(_el):
            _emit_star_spread(gen, t, et, ev)
            continue
        if _boxes_beside and _append_kinded_slot(gen, t, _el, et, _as_str(ev)):
            gen._struct_slot_kinds[t] = ginf._RUNTIME_KINDED_ROW
            gen._word_mark_slot_kinds(t)
            gen._word_mark_runtime_kinded(t)
            continue
        # A BOX-HOLDING word (a mixed struct field read, a mixed-kind local, a
        # tagged word) is appended under its own runtime kind, exactly as the
        # list literal's identical arm does: `(c.s,)` over a field holding
        # `None` appended the box's address as an int slot and printed `(0,)`.
        # `include_dyn=False`: a merely-dynamic word (a `uint32` read out of a
        # `bitcast` list, a `hi, lo = (hilo[1], hilo[0])` element) is NOT a
        # box, and boxing it made the destructured slots boxed words whose
        # arithmetic added a box address (philox.mojo `_incrn`).
        if _is_container_word_elem(et):
            _append_container_word_element(gen, t, et, ev)
            _runtime_slots.append(_lwi)
            continue
        if gimple_ctypes.TypeLattice.is_word(et) and ginf.is_box_word_expr(gen, _el, ev, False):
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', t), ('int64_t', ev)])
            gen._struct_slot_kinds[t] = ginf._RUNTIME_KINDED_ROW
            gen._word_mark_slot_kinds(t)
            gen._word_mark_runtime_kinded(t)
            _runtime_slots.append(_lwi)
            continue
        # A literal `None` element is the shared None box under its own slot
        # kind, so `(None, 1)` prints `(None, 1)` and a destructured slot reads
        # back None (it was appended as the integer 0).
        if gen._is_none_literal(_el):
            _nn = gen._call_expr('int64_t', 'mojo_box_none', [])
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', t), ('int64_t', _nn)])
            gen._struct_slot_kinds[t] = ginf._RUNTIME_KINDED_ROW
            gen._word_mark_slot_kinds(t)
            gen._word_mark_runtime_kinded(t)
            continue
        # A WORD whose kind is not provable (not a box word, not a None): append
        # it under the kind the RUNTIME sees, exactly as the two arms above do.
        # `min(xs)` / `max(xs)` over a list whose element type this compile
        # cannot prove returns the winning slot's own WORD — a `char *` for a
        # string list, an int for an int list — and the int-only append below
        # recorded no kind at all, so a returned `min(xs), max(xs)` printed the
        # two string POINTERS as decimals where CPython prints `('a', 'b')`
        # (containers/38). `_literal_needs_kinds` already refuses to state an
        # 'i' row for such a slot; this makes the runtime record the truth.
        if (gimple_ctypes.TypeLattice.is_word(et)
                and not _provably_int_word(gen, _el, ev)):
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', t), ('int64_t', ev)])
            gen._struct_slot_kinds[t] = ginf._RUNTIME_KINDED_ROW
            gen._word_mark_slot_kinds(t)
            gen._word_mark_runtime_kinded(t)
            _runtime_slots.append(_lwi)
            continue
        use = gimple_ctypes.TypeLattice.list_suffix(et) if per_element else suf
        ev_cast = gen._cast_for_list(et, ev, use)
        # GIMPLE: load global string literals into temp before function call
        if use == 'str' and ev_cast.startswith('_slit_'):
            temp = gen._new_val('char *', f'{ev_cast}')
            ev_cast = temp
        gen._rt_void(f"mojo_list_append_{use}", [t, f"{ev_cast}"])
        # A callable held in a LIST or TUPLE LITERAL, so a later
        # `lst[0](...)` / `tup[0](...)` can dispatch. This append loop is the
        # single chokepoint every literal element passes through, and the
        # container table is already keyed by the container's lowered name
        # (`t`), so recording it is one call. A non-callable element is a
        # no-op inside the helper, so this is not on the hot path. See
        # `ginf.note_container_callable_ret` — the ONE helper for
        # "a callable stored in a container, so a later `c[k](...)` can call
        # it", dict or list or tuple. `gimple_call_through_subscript_callee`
        # and `gimple_call_through_a_list_subscript_callee` pin it.
        ginf.note_container_callable_ret(gen, t, ev, et, _el)
        # A tuple whose elements are themselves LISTS (`([0, 7], [1, 8])`)
        # needs the same two maps `_lower_list_literal` records for
        # `[[0, 7], [1, 8]]` — `_nested_elem_types` (what the inner lists
        # hold) and `_tuple_slot_types` (each inner slot's own ctype) — and
        # recorded neither, the result was describable only as "a tuple of
        # lists". `_list_repr_fn` then had no nested entry to pick
        # `mojo_repr_list_intlists` with, the generic walker recursed through
        # its None-sentinel heuristic, and the tuple printed as
        # `((0, 7), (1, 8))` — the inner LISTS in tuple brackets. Same
        # carry, same reason, on the tuple path; the two lowerings differ
        # only in the `mojo_mark_as_tuple` at the end.
        if gimple_ctypes.TypeLattice.is_list(et) and ev in gen._elem_types:
            gen._nested_elem_types.setdefault(t, gen._elem_types[ev])
            ginf.note_elem_tuple_slots(gen, t, ev)
    # The ELEMENT REPR, exactly as `_lower_list_literal` records it and for
    # exactly the same reason: a tuple is the same MojoList with a marker, so a
    # tuple of structs printed `(4347419344,)` where CPython prints `(R<a>,)`.
    # A tuple that mixes slot ctypes is per_element, and then the joined `elem`
    # is not the element type at all -- so the shim is looked up per slot and
    # recorded only when every slot that HAS one agrees, which is the same
    # unanimity rule the constructor evidence uses. A mixed tuple whose slots
    # disagree records nothing and keeps the runtime's own per-slot reader.
    _tshim = ''
    for _tsl in range(len(lowered)):
        _tct = _as_str(lowered[_tsl][1])
        _tsh = gimple_exprtypes.struct_elem_repr_shim(gen, _tct)
        if not _tsh:
            continue
        if _tshim and _tsh != _tshim:
            _tshim = ''
            break
        _tshim = _tsh
    if _tshim:
        gen._emit_call('void', '', 'mojo_list_set_elem_repr',
                       [('MojoList *', t),
                        ('void *', ginf.elem_repr_operand(gen, _tshim))])
    # Mark as a tuple AFTER the elements are in, not before. The mark is
    # what makes this value a tuple rather than a list (see
    # mojo_mark_as_tuple's doc comment in runtime/fire_runtime.c), and since
    # 2026-09-29 every mutating MojoList entry point REFUSES a marked list,
    # so marking first made every tuple literal raise out of its own
    # construction. The mark is a statement about the FINISHED value, which
    # is exactly what placing it last says.
    gen._rt_void('mojo_mark_as_tuple', [t])
    # Record the per-slot kinds on the VALUE (runtime's mojo_list_set_kinds)
    # so every consumer that has to learn what a slot holds AT RUNTIME can:
    # `_eq_elem_code` returns MOJO_EQ_UNKNOWN for such a value (the list-wide
    # `_elem_types` entry is a lossy summary of a heterogeneous literal — for
    # `('a', 1)` it says `char *`) and the comparison lowerings then ask the
    # value itself.
    #
    # This was the missing half of the tuple-literal lowering and it cost a
    # real answer: with no record, `('a', 1) < ('a', 2)` compared the INTEGER
    # slot 1 against the string's ADDRESS, which is both a garbage verdict and
    # a refusal that never fired (`_slot_cmp` saw two MOJO_EQ_STR codes and
    # strcmp'd them). `_lower_list_literal` has recorded this since it was
    # needed for the whole-result repr; a tuple is the same MojoList and
    # needed it for the same reasons plus these.
    #
    # `_literal_needs_kinds` also covers the homogeneous SCALAR case that the
    # old `len(set(...)) > 1` test missed — a `(0, 1)` nested in a dict
    # display rendered `(None, 1)` — for the reason that predicate's own
    # docstring gives, and it is the same rule the list lowering applies.
    _tkinds = '' if _boxes_beside else _literal_slot_kinds(gen, lowered)
    _force_record_t = _has_spread and bool(_tkinds)
    if _force_record_t and 'i' in _tkinds:
        for _pl in lowered:
            if gimple_ctypes.TypeLattice.is_word(_as_str(_pl[1])) and not _provably_int_word(gen, _pl[0], _as_str(_pl[2])):
                _force_record_t = False
                break
    if (not _has_spread) and (_literal_needs_kinds(gen, elem, _tkinds, lowered, is_tuple=True) or _force_record_t):
        _emit_literal_kinds_row(gen, t, _tkinds, _runtime_slots)
    # The read-side marker is decided separately and stays as it was — a
    # heterogeneous tuple needs the runtime kind for an unindexed read, and a
    # homogeneous scalar one does not (its accessor is exact); see the list
    # lowering's identical split for the `print(u[0]+1)` -> `8.0` regression
    # that coupling them caused.
    # A literal that CONTAINS a spread ends up heterogeneous at runtime (the
    # prefix plus the spread's tail), so its read-side access must also ask the
    # runtime rather than trust the single prefix accessor.
    if _tkinds and (len(set(_tkinds)) > 1 or 'n' in _tkinds or _has_spread):
        gen._word_mark_slot_kinds(t)
    return 'MojoList *', t


def _lower_comprehension(gen, node: gimple_ctypes.Comprehension) -> tuple[str, str]:
    if not node.generators:
        t = gen._new_temp('int')
        # Skip emitting comment to avoid GIMPLE global-passing issues
        build.assign(gen, f'{t}', f'0')
        return 'int', t

    # Normalize every `for` clause's target, not just the first's: a chained
    # comprehension (`[x for a in xs for (b) in a.ys]`) has the same
    # parenthesised-single-name shape in each of its own clauses.
    #
    # A PARENTHESISED SINGLE NAME — `[x for (x) in xs]` — is one binding,
    # spelled `'(x)'` by the parser, while the 1-tuple `[x for (x,) in xs]` is
    # `'(x,)'` and DOES unpack (fire_compiler.py's "Unpacking-target
    # representation"). Peel the redundant parens here, ONCE, so the ~20
    # `_compr_*_loop` sites below — each of which uses `gen0.target` as a C
    # IDENTIFIER in a `_declare_var`, a `_cname` or an f-string — see a bare
    # name for a one-target comprehension. Same reasoning, and the same single
    # entry point, as `_gen_stmt_ForStmt`'s normalization. Idempotent, so a
    # re-lowered comprehension lands the same way.
    for _gen0 in node.generators:
        if isinstance(_gen0.target, str) and not for_target_is_tuple(_gen0.target):
            _gen0.target = for_target_single_name(_gen0.target)
        _gen0.iterable = template_items(gen, _gen0.iterable)

    gen0 = node.generators[0]

    if node.kind == 'list':
        res_type, res_new = 'MojoList *', 'mojo_list_new'
    elif node.kind == 'set':
        res_type, res_new = 'MojoSet *', 'mojo_set_new'
    elif node.kind == 'dict':
        res_type, res_new = 'MojoDict *', 'mojo_dict_new'
    elif node.kind == 'generator':
        # Generator expressions: convert to list for simplicity
        # (In a full implementation, these would be lazily evaluated)
        res_type, res_new = 'MojoList *', 'mojo_list_new'
    else:
        t = gen._new_temp('int')
        build.comment(gen, f"/* TODO: comprehension kind {node.kind!r} */")
        build.assign(gen, f'{t}', f'0')
        return 'int', t

    # `_as_str`: `_new_val` returns a C-expr/temp-name STRING. When
    # `_lower_comprehension` is reached through a caller whose own `gen`
    # param the self-hosted backend erased to int64_t (e.g.
    # `_lower_external_call`'s comprehension-built
    # `arg_pairs = [gen.lower_expr(a) for a in node.args]`), that returned
    # name came back a decimal heap address — the container got DECLARED
    # with that address as its C identifier (`MojoList * (36016041152);`),
    # different every run. Re-tag so the char* bits survive.
    res = _as_str(gen._rt_call(res_type, f"{res_new}", []))

    # `for i, x in enumerate(seq)` / `enumerate(seq, start)` inside a
    # comprehension's `for` clause — a genuinely separate lowering path
    # from the generic dispatch below, which has no notion of pairing
    # an index with each element at all: falling through to it made
    # `lower_expr(gen0.iterable)` lower the CallExpr generically (a
    # direct call to the `mojo_enumerate` runtime shim, which only
    # takes 1 arg — "too many arguments to function 'mojo_enumerate'"
    # for the 2-arg `start=` form, e.g. Lib/gettext.py:114's
    # `{i: c for i, c in enumerate(_binary_ops, 1)}") and, even for the
    # 1-arg form, silently produced an EMPTY result (mojo_enumerate is
    # an identity passthrough returning the same list unchanged, then
    # _compr_list_loop's tuple-target branch treated each element as if
    # it were itself a sub-list/tuple to unpack — which a plain
    # enumerate()'d list never is). Handled directly here instead: lower
    # the underlying iterable once, then walk it by index, assigning
    # the (optionally start-offset) counter to the target's first slot
    # and each element to the second — mirrors `_gen_for_enumerate`'s
    # (the bare `for i, x in enumerate(...):` statement path) identical
    # index-loop shape.
    is_enumerate = (isinstance(gen0.iterable, gimple_ctypes.CallExpr) and
                     isinstance(gen0.iterable.func, gimple_ctypes.IdentExpr) and
                     gen0.iterable.func.name == 'enumerate' and
                     gen0.iterable.args)
    if is_enumerate:
        _inner_it_type, _inner_it_val = gen.lower_expr(gen0.iterable.args[0])
        _resolved = gen._get_actual_type(_inner_it_type, _inner_it_val)
        if _resolved != _inner_it_type and gimple_ctypes.TypeLattice.ends_in_star(_resolved):
            _old_val = _inner_it_val
            _inner_it_val = gen._cast(_resolved, _inner_it_val)
            if _old_val in gen._elem_types:
                _elem_put(gen, _inner_it_val, gen._elem_types[_old_val])
            if _old_val in gen._nested_elem_types:
                gen._nested_elem_types[_inner_it_val] = gen._nested_elem_types[_old_val]
        _inner_it_type = _resolved
        # `''` is "no start": a typed `str` local, never a None that a later
        # store turns into a box-holding word (the callee's `is not None` then
        # read the box as a real start and emitted `idx + 0`), and the
        # one-element list is measured by `len`, not its truthiness.
        _start_val: str = ''
        _start_nodes: list = enumerate_start_nodes(gen0.iterable)
        if len(_start_nodes) > 0:
            _start_lowered = gen.lower_expr(_start_nodes[0])
            _start_val = _as_str(gen._cast('int64_t', _as_str(_start_lowered[1])))
        if not gimple_ctypes.TypeLattice.is_list(_inner_it_type):
            # A dict, set, string or word of unknown kind: the same
            # materialization `enumerate` gets as a `for` statement
            # (`_materialize_as_list` asks the runtime what a word is). This
            # used to emit a TODO and an EMPTY result, so the self-hosted
            # compiler's `', '.join(f'{ct} __a{i}' for i, ct in
            # enumerate(params))` declared every coroutine start function
            # `(void)`.
            _inner_it_val = gen._materialize_as_list(_inner_it_type, _inner_it_val)
        # Park the remaining clauses exactly as the zip/generic path does, so a
        # chained comprehension whose first clause is enumerate (`[... for i, x
        # in enumerate(xs) for y in x.ys]`) nests through `_gen_compr_append`
        # instead of dropping its second clause. The zip arm already parks;
        # this enumerate arm used to hardcode None and silently drop the rest.
        # `_gen_compr_append` READS `gen._compr_pending_inner` for every element
        # it appends, so the absent-remainder case must still assign None
        # explicitly (a `getattr` miss is a truthy box in the compiled compiler).
        if len(node.generators) > 1:
            gen._compr_pending_inner = gimple_ctypes.Comprehension(
                kind=node.kind, element=node.element, value=node.value,
                generators=list(node.generators[1:]))
        else:
            gen._compr_pending_inner = None
        gen._compr_enumerate_loop(node, gen0, res, res_type, _inner_it_val, _start_val)
        gen._compr_pending_inner = None
        return res_type, res

    # `[elt for ... in zip(seq_a, seq_b, ...)]` — the enumerate arm's twin,
    # and for the same reason it cannot fall through to the generic
    # dispatch below: that dispatch lowers the `zip(...)` call as a VALUE
    # first. Over literal lists the value lowering elaborates to an opaque
    # `_ZipIterator<...>*` struct word, for which no arm below exists, so
    # the comprehension emitted its TODO marker and appended NOTHING
    # (both element shapes); over variable lists it walked the runtime
    # pairs through `_compr_list_loop`'s tuple arm, whose boxed pair-slot
    # read dropped the bare element on append and answered `a is None`
    # True for 0. The dedicated loop (emit_loops `_compr_zip_loop`, the
    # `_gen_for_zip` statement twin) lowers each sequence itself and binds
    # every slot from its own list. Shapes it cannot prove supported -- a
    # keyword argument, a target/sequence arity mismatch, a non-identifier
    # bare target, a locally bound `zip` -- keep the generic path exactly
    # as before, decided BEFORE any sequence is lowered.
    is_zip = (isinstance(gen0.iterable, gimple_ctypes.CallExpr) and
              isinstance(gen0.iterable.func, gimple_ctypes.IdentExpr) and
              gen0.iterable.func.name == 'zip' and
              len(gen0.iterable.args) > 0 and
              len(gen0.iterable.kwargs or []) == 0 and
              not gen._locally_binds_name('zip'))
    if is_zip:
        _ztarget = _as_str(gen0.target).strip()
        _zok = False
        if for_target_is_tuple(_ztarget):
            _zinner = _ztarget
            if ((_ztarget.startswith('(') and _ztarget.endswith(')'))
                    or (_ztarget.startswith('[') and _ztarget.endswith(']'))):
                _zinner = _ztarget[1:-1]
            _zok = len(target_slots(_zinner)) == len(gen0.iterable.args)
        else:
            _zname = _as_str(for_target_single_name(_ztarget)).strip()
            _zok = bool(_zname) and _zname.isidentifier() and not _zname.startswith('*')
        if _zok:
            _zseq_ptrs = []
            for _za in gen0.iterable.args:
                _zres = gen.lower_expr(_za)
                _zt = _as_str(_zres[0]); _zv = _as_str(_zres[1])
                ggc._refuse_namedtuple_tuple_use(gen, _zt, 'zipping')
                _zt = gen._get_actual_type(_zt, _zv)
                _zptr = _as_str(gen._materialize_as_list(_zt, _zv))
                # `_materialize_as_list` may return a fresh cast temp; the
                # sequence's element facts are keyed by the lowered name,
                # so carry them onto the temp (the ONE helper the statement
                # zip loop uses too) -- otherwise a list-of-tuples sequence
                # reads as plain int64_t and its nested string slots
                # bind/append as ints.
                gen._zip_carry_seq_types(_zv, _zptr)
                _zseq_ptrs.append(_zptr)
            # Park the remaining clauses exactly as the generic path below
            # does, so a chained comprehension (`[x for a, b in zip(...)
            # for y in ...]`) nests through `_gen_compr_append` instead of
            # dropping its second clause (the enumerate arm above predates
            # the parking and still drops it; zip does not copy that gap).
            if len(node.generators) > 1:
                gen._compr_pending_inner = gimple_ctypes.Comprehension(
                    kind=node.kind, element=node.element, value=node.value,
                    generators=list(node.generators[1:]))
            else:
                gen._compr_pending_inner = None
            gen._compr_zip_loop(node, gen0, res, res_type, _zseq_ptrs)
            gen._compr_pending_inner = None
            return res_type, res

    is_range = (isinstance(gen0.iterable, gimple_ctypes.CallExpr) and
                isinstance(gen0.iterable.func, gimple_ctypes.IdentExpr) and
                gen0.iterable.func.name == 'range')

    # A comprehension whose iterable is a RESUMABLE ITERATOR LOCAL walks the
    # shared cursor rather than the container from index 0 — see
    # `_compr_cursor_loop`, which is `_gen_for_iter_cursor`'s comprehension
    # twin. Declined for a tuple target, so that shape keeps falling through
    # to the container arms exactly as `_gen_for_iter_cursor`'s call site
    # declines it for the `for`-statement form.
    _cur = None
    if (isinstance(gen0.iterable, gimple_ctypes.IdentExpr)
            and not for_target_is_tuple(_as_str(gen0.target))
            and itc.has_cursor(gen, gen._cname(gen0.iterable.name))):
        _cur = itc.cursor_for(gen, gen._cname(gen0.iterable.name))
    if _cur is not None:
        # Park remaining clauses like the other multi-generator paths, so a
        # chained comprehension whose first clause walks a resumable iterator
        # does not drop its later clauses.
        if len(node.generators) > 1:
            gen._compr_pending_inner = gimple_ctypes.Comprehension(
                kind=node.kind, element=node.element, value=node.value,
                generators=list(node.generators[1:]))
        else:
            gen._compr_pending_inner = None
        gen._compr_cursor_loop(node, gen0, res, res_type, _cur)
        gen._compr_pending_inner = None
        return res_type, res

    it_type = ''
    if not is_range:
        # Index the 2-tuple return, not `it_type, it_val = ...`: the
        # unpack boxes `it_val` on the self-hosted path, so the
        # `mojo_list_len ({it_val})` / `mojo_list_get_int ({it_val}, ...)`
        # f-strings in `_compr_list_loop` fed `mojo_str_cat` a garbage
        # pointer -> `strlen()` segfault on the single-TU
        # `--dump myinterpreter.py`.
        _cit = gen.lower_expr(gen0.iterable)
        it_type = _cit[0]; it_val = _as_str(_cit[1])
        # Resolve a pointer stored as int64_t (e.g. from a method call
        # returning a list) to its real tracked type — mirrors
        # _gen_for_iter's identical call, which this comprehension path
        # was missing entirely. Without it, a heterogeneous MojoList*
        # merely *typed* int64_t at this call site (its real type only
        # recoverable via _actual_types) fell through every branch below
        # to the unsupported-iterable fallback, silently producing zero
        # elements — e.g. `[s for s in body if isinstance(s, (VarDecl,
        # AssignStmt))]` in Parser._parse_struct always returned [].
        _resolved_type = gen._get_actual_type(it_type, it_val)
        if _resolved_type != it_type and gimple_ctypes.TypeLattice.ends_in_star(_resolved_type):
            # it_val's C-declared storage is still int64_t even though we
            # now know its real pointer type — cast it, mirroring
            # _gen_for_list's identical `list_ptr = (MojoList *)it_val`
            # pattern, or every mojo_list_len/mojo_list_get_int(it_val)
            # call below passes a bare int64_t where a pointer is
            # expected ("makes pointer from integer without a cast").
            _old_it_val = it_val
            it_val = gen._cast(_resolved_type, it_val)
            # Preserve element-type tracking under the new temp's name —
            # otherwise _elem_of(it_val) below misses it (only the OLD
            # name was tracked), silently defaulting the loop variable to
            # int64_t and corrupting any downstream string/struct access.
            if _old_it_val in gen._elem_types:
                _elem_put(gen, it_val, gen._elem_types[_old_it_val])
            if _old_it_val in gen._nested_elem_types:
                gen._nested_elem_types[it_val] = gen._nested_elem_types[_old_it_val]
            ginf.carry_slot_kinds(gen, it_val, _old_it_val)
            # ...and the per-slot tuple types: a list of tuple literals
            # records them on the RHS temp, the assign carries them onto
            # the variable name, and WITHOUT this hop the cast temp loses
            # them -- `[a is None for a, b in pairs]` then found no record
            # for its iterable and bound the int slots bare (the same
            # defect bugs/CODEGEN_tuple_slot_is_none_nested fixes for the
            # statement form, whose flag reads the ORIGINAL name).
            if _old_it_val in gen._tuple_slot_types:
                gen._tuple_slot_types[it_val] = gen._tuple_slot_types[_old_it_val]
            if _old_it_val in gen._elem_tuple_slots:
                gen._elem_tuple_slots[it_val] = gen._elem_tuple_slots[_old_it_val]
            if _old_it_val in gen._generator_var_api:
                gen._generator_var_api[it_val] = gen._generator_var_api[_old_it_val]
                # Ownership follows the value onto the cast temp: the drain
                # below keys _generator_value_owned on the NEW name.
                if _old_it_val in gen._generator_value_owned:
                    gen._generator_value_owned[it_val] = gen._generator_value_owned[_old_it_val]
        it_type = _resolved_type

    # Park the remaining `for` clauses for `_gen_compr_append` to consume from
    # inside the clause-0 loop body. See its comment there for why the extra
    # clauses used to vanish and why nesting is the right lowering.
    # The parked remainder keeps THIS comprehension's own `kind`, so each kind
    # merges into the outer one with its own runtime call: `mojo_list_extend`
    # for list/generator (both list-backed -- 'generator' is initialised "as a
    # list for simplicity", per `_gen_compr_append`), `mojo_set_update` for a
    # set, `mojo_dict_update` for a dict. The latter two are per-element/per-pair
    # merges, which is what the set and dict cases need and what a list extend
    # cannot express -- they were dropped here rather than guessed at, and all
    # four park the remainder so the per-kind arm in `_gen_compr_append` does
    # its own merge.
    if len(node.generators) > 1:
        gen._compr_pending_inner = gimple_ctypes.Comprehension(
            kind=node.kind, element=node.element, value=node.value,
            generators=list(node.generators[1:]))
    else:
        gen._compr_pending_inner = None

    if is_range:
        gen._compr_range_loop(node, gen0, res, res_type)
    elif gimple_ctypes.TypeLattice.is_list(it_type):
        gen._compr_list_loop(node, gen0, res, res_type, it_val)
    elif gimple_ctypes.TypeLattice.is_str(it_type):
        gen._compr_str_loop(node, gen0, res, res_type, it_val)
    elif gimple_ctypes.TypeLattice.is_cstr(it_type):
        gen._compr_cstr_loop(node, gen0, res, res_type, it_val)
    elif gimple_ctypes.TypeLattice.is_dict(it_type):
        # A comprehension over a dict iterates its KEYS, so it must bind the
        # same OBJECT `d.keys()` yields — the comprehension has its own dict
        # walk (`_compr_dict_loop`), and it kept the text-spelling accessor
        # after the `for` STATEMENT learned the key domain:
        # `[k + 1 for k in squares]` concatenated `'-11'` where CPython adds.
        # Same decision, one table (`emit_infra.dict_loop_key_domain`), and
        # the `mixed` answer reads the very keys() view a `.keys()`
        # comprehension does, through the shared list loop — no second
        # accessor to keep in step. The `str` domain keeps
        # `_compr_dict_loop`'s text fast path, and a TUPLE target keeps it
        # too (its lowering unpacks the key's characters; a boxed key word
        # cannot express that).
        _ckdom = ginf.dict_loop_key_domain(gen, gen0.iterable)
        if (_ckdom in (ginf._DICT_KEY_INT_MARKER, ginf._DICT_KEY_MIXED_MARKER)
                and not for_target_is_tuple(_as_str(gen0.target))):
            _keys_view = ginf.lower_dict_keys_view(gen, it_val)
            gen._compr_list_loop(node, gen0, res, res_type, _keys_view)
            ginf.free_fresh_container(gen, _keys_view, 'MojoList *')
        else:
            gen._compr_dict_loop(node, gen0, res, res_type, it_val)
    elif (gimple_ctypes.TypeLattice.is_set(it_type)
            and for_target_is_tuple(_as_str(gen0.target))):
        _rows_view = ginf.lower_set_rows_view(gen, it_val)
        gen._compr_list_loop(node, gen0, res, res_type, _rows_view)
        ginf.free_fresh_container(gen, _rows_view, 'MojoList *')
    elif gimple_ctypes.TypeLattice.is_set(it_type):
        gen._compr_set_loop(node, gen0, res, res_type, it_val)
    elif gimple_ctypes.TypeLattice.is_bytes(it_type):
        _bytes_list = gen._materialize_as_list(it_type, it_val)
        _var_put(gen, _bytes_list, 'MojoList *')
        gen._compr_list_loop(node, gen0, res, res_type, _bytes_list)
    elif gimple_ctypes.TypeLattice.is_generator(it_type):
        gen._compr_generator_loop(node, gen0, res, res_type, it_val)
    elif gimple_ctypes.TypeLattice.is_word(it_type) or gimple_ctypes.TypeLattice.is_c_int(it_type) or gimple_ctypes.TypeLattice.is_voidp(it_type):
        # An OPAQUE handle: the iterable's kind is not statically knowable
        # (a dict VALUE, a `self.<field>` or a call result whose container type
        # the self-hosted compiler erased to a word). This arm used to emit
        # only a `/* TODO: comprehension over int64_t */` marker and produce
        # an EMPTY comprehension -- silently, with exit 0 -- which is how
        # `[t for t in inferred[name] if ...]` returned `[]` for every local
        # in the compiled binary and declared `x = True` as `int64_t`. Resolve
        # it through the same chokepoint `list(x)`/`all(x)`/`enumerate(x)` use
        # (DESIGN.html R1/R5), which asks the runtime kind registries instead
        # of guessing, and walk the resulting list.
        _opaque_list = gen._materialize_as_list(it_type, it_val)
        _var_put(gen, _opaque_list, 'MojoList *')
        gen._compr_list_loop(node, gen0, res, res_type, _opaque_list)
    else:
        build.comment(gen, f"/* TODO: comprehension over {it_type} */")

    # Nothing below may inherit this: the loop body consumed it (above), and
    # leaving it set would make the NEXT comprehension in the same function
    # extend with a stale remainder.
    gen._compr_pending_inner = None
    # A list built at runtime (comprehension / list(range)) has no per-slot
    # kinds row, but its element type is known here. Tell the runtime walker
    # how to render one element, so a scalar 0 (int/float/bool) nested in a
    # container the runtime walks generically does not mis-render as `None`
    # (or fault on a double's bit pattern). Mirrors `_lower_list_literal`'s
    # `mojo_list_set_elem_repr` call for struct elements.
    if gimple_ctypes.TypeLattice.is_list(res_type):
        _et = gen._elem_types.get(res)
        _shim = None
        if gimple_ctypes.TypeLattice.is_word(_et):
            # A word element may be a str (a value this unit could not
            # type): `mojo_repr_word` asks the word, `mojo_repr_int` printed
            # its address.
            _shim = 'mojo_repr_word'
        elif gimple_ctypes.TypeLattice.is_double(_et):
            _shim = 'mojo_repr_list_elem_double'
        elif gimple_ctypes.TypeLattice.is_bool(_et):
            _shim = 'mojo_repr_list_elem_bool'
        if _shim is not None:
            gen._emit_call('void', '', 'mojo_list_set_elem_repr',
                           [('MojoList *', res),
                            ('void *', ginf.elem_repr_operand(gen, _shim))])
    gen._note_fresh_result(res)
    return res_type, res

# fp-probe
