# Moved from gimple_gen_loops.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""For-loop family lowering for the GIMPLE backend.

Function-extraction architecture: former GimpleGen methods as module-level
functions taking `gen` first; delegates remain on the class; cross-module
references are qualified (single-emission closure rule).
"""
from __future__ import annotations

import os
import re

from fire_compiler import (
    IntLiteral, FloatLiteral, StringLiteral, TstringLiteral, BoolLiteral,
    EllipsisLiteral, NoneLiteral,
    IdentExpr, BinaryOp, CompareChain, UnaryOp, CallExpr, MemberExpr,
    SubscriptExpr, SliceExpr, TernaryExpr, WalrusExpr, LambdaExpr,
    ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension,
    VarDecl, AssignStmt, AugAssignStmt, MultiAssignStmt,
    ReturnStmt, RaiseStmt,
    BreakStmt, ContinueStmt, PassStmt, AssertStmt, ExprStmt,
    ImportStmt, FromImportStmt,
    IfStmt, WhileStmt, ForStmt,
    FunctionDef, TryStmt, WithStmt,
    ComptimeIfStmt, ComptimeForStmt, ComptimeVarStmt,
    GlobalStmt, NonlocalStmt, DelStmt, MatchStmt,
    StructDef, TraitDef,
    YieldExpr, YieldFromExpr, AwaitExpr,
    _as_str, _as_dict, _pair_key, _sms_key, _ann_absent,
)
import regex_compile
import mlir
# Direct imports of fire_compiler's target helpers (not `gimple_ctypes.X`): the
# re-export is invisible to the self-hosted call lowering while this module is
# inside the compiler's own import cycle, and the call became a weak
# "unavailable in compiled mode" stub returning 0.
from fire_compiler import for_target_is_tuple, for_target_names, target_slots, for_target_single_name
import mojo.middle.iter_factory as iter_factory
import mojo.middle.coro as coro_mod
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _elem_name, _var_spelling
from mojo.middle.types import _var_put
from mojo.middle.types import _elem_put
import mojo.ir.build as build
import mojo.middle.solvers as gimple_solvers
import mojo.middle.exprtypes as gimple_exprtypes
import mojo.middle.itcursor as itc
import gimple_codegen
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_infra as ginf
import mojo.backend_gimple.emit_calls as ggc

# Re-export shared helpers from mojo.middle.loops_shared via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.loops_shared import *  # noqa: F401,F403
from mojo.middle.loops_shared import (
    _as_str, _gfl_declare_target_name, _pair_key, _single_loop_target_name,
    _try_const_fold_int, _tuple_elem_value, _tuple_slot_types_plain_int,
    _tuple_unpack_slot_elems, _emit_boxed_slot_bind,
    _emit_starred_slot_from_cstr, _emit_starred_slot_from_value,
    _emit_starred_slot_list, starred_slot_index, starred_slot_name,
    loop_elem_needs_kinded_read, enumerate_start_nodes,
    _register_bare_tuple_target, _emit_enumerate_pair,
    ZipLongestFillRefusal,
)


def _target_leaf_names(target) -> list[str]:
    """LEAF names of a for-target TEXT, flattened: `'(a, (b, c))'` ->
    `['a', 'b', 'c']`, `'(a)'` -> `['a']`, `'a'` -> `['a']`, a starred leaf
    keeps its star. The string arm of `fire_compiler.for_target_names`,
    restated with no `isinstance` and no `None` sentinel: compiled, that
    function's `isinstance(target, str)` is asked of an untyped word (a
    `node.target` field read is boxed) and answers False, so it returned
    `[]` and the generic-dispatch loop minted no canonical post-loop word
    (funcs_04 and ~11 more).

    `target` is deliberately UNANNOTATED: the canon-block call passes `var`
    (a boxed `node.target` read), and an `str` annotation made the compiled
    parameter a bare `char *`, so `_as_str(target)` was a no-op on the box
    pointer and the leaf text read back empty (T1 trace `canon.leaf leaf=`)."""
    t = _as_str(target).strip()
    if len(t) >= 2:
        if (t[0] == '(' and t[-1] == ')') or (t[0] == '[' and t[-1] == ']'):
            t = t[1:-1].strip()
    slots = target_slots(t)
    # `list[str]`, not a bare `list`: an untyped list boxes every appended str, and a read
    # back through `_as_str` (an identity view, no unbox) is the box's tag byte -- the canon
    # trace printed `leaf=\x01` (sh20/sh23 `T1 canon.leaf`).
    names: list[str] = []
    if len(slots) > 1 or t.endswith(','):
        for part in slots:
            for leaf in _target_leaf_names(part):
                names.append(leaf)
        return names
    if len(t) > 0:
        names.append(t)
    return names


def _gll_sms_key(struct_name, method) -> str:
    """Same-module `str`-returning wrapper around the imported `_sms_key` —
    the identical self-hosting reason emit_methods' `_gmm_sms_key` documents:
    a module-level call to the imported `fire_compiler._sms_key` has its
    `-> str` return type go unresolved under self-hosting, so the
    `_struct_method_signatures` key-coercion rewrites the key through
    `mojo_str_from_int(<pointer>)` and every lookup misses."""
    return _sms_key(struct_name, method)
def _gen_for_range(gen, node: gimple_ctypes.ForStmt):
    args = node.iterable.args
    var  = node.target

    if isinstance(var, str) and var.startswith('('):
        gen._gen_for_iter(node)
        return

    dynamic_step = False
    if len(args) == 1:
        start_expr, stop_expr, step_expr = gimple_ctypes.IntLiteral(0), args[0], gimple_ctypes.IntLiteral(1)
        cond_op = '<'
    elif len(args) == 2:
        start_expr, stop_expr, step_expr = args[0], args[1], gimple_ctypes.IntLiteral(1)
        cond_op = '<'
    elif len(args) == 3:
        start_expr, stop_expr, step_expr = args[0], args[1], args[2]
        if isinstance(step_expr, gimple_ctypes.IntLiteral) and step_expr.value < 0:
            cond_op = '>'
        elif (isinstance(step_expr, gimple_ctypes.UnaryOp) and step_expr.op == '-' and
              isinstance(step_expr.operand, gimple_ctypes.IntLiteral)):
            cond_op = '>'
        elif isinstance(step_expr, gimple_ctypes.IntLiteral):
            cond_op = '<'
        else:
            cond_op = '<'; dynamic_step = True
    else:
        # Skip emitting comment to avoid GIMPLE global-passing issues
        return

    gen._declare_var(var, 'int64_t')
    start_t, start_v = gen.lower_expr(start_expr)
    stop_t, stop_v  = gen.lower_expr(stop_expr)
    step_t, step_v  = gen.lower_expr(step_expr)
    # PROVEN-PLAIN gate (G9 loop shape, docs/gcc-limitations.md
    # GCC-LIMIT-1 remainder): the bignum dispatch below is decided at
    # RUNTIME by `mojo_range_is_big`, so every range loop carries two
    # backedges and in-loop calls (`mojo_range_big_more`/
    # `mojo_range_big_next`) whichever arm runs -- gcc's vectorizer
    # refuses that clone ("latch block not empty"; only its loop-
    # unswitching rescue of the plain clone ever vectorizes, and only
    # when the body is otherwise call-free). When every bound is
    # PROVEN to be a native fixed-width word at compile time -- a
    # fitting constant, an fw-annotated/census parameter or local, an
    # fw temp (`_fw_evidenced_operand`'s sources, negative dyn/tagged/
    # may-be-box evidence included) lowered as a native integer type
    # -- that runtime answer is `False` by the fixed-width contract
    # the bound itself was proven under (an fw value is a native
    # int64 word by construction, never an 'I' box), so the loop is
    # emitted plain-only: one test block, one increment block, one
    # backedge, no calls. Every unproven bound keeps the existing
    # runtime dispatch exactly. Bounds are lowered above unconditionally
    # and in the same order, so side-effecting bound expressions
    # evaluate identically either way.
    from mojo.backend_gimple import emit_exprs as _fw_gex
    _plain_only = True
    for _bn, _bt, _bv in ((start_expr, start_t, start_v), (stop_expr, stop_t, stop_v), (step_expr, step_t, step_v)):
        if _as_str(_bt) not in ('int64_t', 'int', 'uint64_t', 'uint32_t', 'int32_t'):
            _plain_only = False
        elif not _fw_gex._fw_evidenced_operand(gen, _bn, _as_str(_bt), _as_str(_bv)):
            _plain_only = False
    # A DEDICATED internal counter, never the user-visible loop variable
    # `var` itself, drives this loop's own condition/increment — real
    # Mojo/Python's own idiom `for _ in range(...): for _ in range(...):
    # ...` (test_locks.mojo's exact shape, and the far more common
    # "don't care" convention generally) reuses the SAME name `_` at
    # every nesting depth, and `self._declare_var`/`self.var_types` are
    # NAME-keyed -- using `var` itself as BOTH the loop's control state
    # AND the user-visible per-iteration value meant an inner loop
    # sharing the outer loop's variable name silently clobbered the
    # OUTER loop's OWN iteration state (a real, hand-verified bug: `for
    # _ in range(0, 100): for _ in range(0, 100): calls += 1` printed
    # `100`, not `10000` -- the inner loop's `_ = 0` reset, then final
    # `_ = 100`, corrupted the outer loop's condition check on its next
    # test, terminating it after one outer iteration). A fresh internal
    # temp (never reused across nesting depths, `_new_temp` always
    # allocates a new name) decouples loop CONTROL from the user
    # variable entirely -- `var` is simply assigned the counter's
    # current value once per iteration, at the top of the body, for
    # the body's own reads to see, exactly matching real Python/Mojo
    # semantics (reassigning the loop variable inside the body never
    # affects the loop's own iteration count).
    ctr = gen._new_temp('int64_t')
    # Coerce start/stop/step to int64_t — GIMPLE requires same types in binary ops
    # A boxed bound (a kind-'i' box from an int field read) is unboxed by
    # kind first (`_to_int64` passes an 'I' bignum box through for the
    # big dispatch below): compared raw it walks box addresses forever
    # (the comprehension twin of this fix is in `_compr_range_loop`).
    if gimple_ctypes.TypeLattice.is_word(start_t) and gen._word_may_be_box(start_v):
        start_v = gen._to_int64(start_t, start_v)
    if gimple_ctypes.TypeLattice.is_word(stop_t) and gen._word_may_be_box(stop_v):
        stop_v = gen._to_int64(stop_t, stop_v)
    if gimple_ctypes.TypeLattice.is_word(step_t) and gen._word_may_be_box(step_v):
        step_v = gen._to_int64(step_t, step_v)
    gen._safe_coerce_emit(start_t, 'int64_t', start_v, ctr)
    if not gimple_ctypes.TypeLattice.is_word(stop_t):
        stop_tmp = gen._new_temp('int64_t')
        gen._safe_coerce_emit(stop_t, 'int64_t', stop_v, stop_tmp)
        stop_v = stop_tmp
    if not gimple_ctypes.TypeLattice.is_word(step_t):
        step_tmp = gen._new_temp('int64_t')
        gen._safe_coerce_emit(step_t, 'int64_t', step_v, step_tmp)
        step_v = step_tmp

    # Bignum mode, decided ONCE at loop entry (runtime fire_runtime.c's
    # mojo_range_is_big): if any bound is an unbounded int, its word is a box
    # address, and the plain int64 compare/add below would walk pointers. In
    # that mode each condition and step goes through the exact word helpers
    # instead. A plain loop takes the int64 blocks, unchanged.
    if _plain_only:
        big_t = ''
    else:
        _big_w = gen._rt_call('int', 'mojo_range_is_big', [ctr, stop_v, step_v])
        big_t = gen._binop('_Bool', _big_w, '!=', '0')

    bb_cond       = gen._new_bb()
    bb_cond_plain = gen._new_bb()
    bb_cond_big   = gen._new_bb()
    bb_test       = gen._new_bb()
    bb_body       = gen._new_bb()
    bb_post       = gen._new_bb()
    bb_post_plain = gen._new_bb()
    bb_post_big   = gen._new_bb()
    bb_after      = gen._new_bb()
    cond_t = gen._new_temp('_Bool')
    gen._goto(bb_cond)

    if _plain_only:
        # The bb_cond_plain computation below, emitted directly in the
        # cond block (no big dispatch, no second backedge): the single
        # plain shape measured to vectorize in plain C and in the
        # emitted `_loop_head`/`_loop_tail` shape alike.
        gen._emit_label(bb_cond)
        if dynamic_step:
            t_lt   = gen._new_temp('_Bool')
            t_gt   = gen._new_temp('_Bool')
            t_spos = gen._new_temp('_Bool')
            plain_t = gen._new_temp('_Bool')
            gen._binop_into(t_lt, f"{ctr}", '<', f"{stop_v}")
            gen._binop_into(t_gt, f"{ctr}", '>', f"{stop_v}")
            t_zero = gen._new_val('int64_t', "(int64_t)0")
            gen._binop_into(t_spos, f"{step_v}", '>', t_zero)
            build.assign(gen, f'{plain_t}', f'{t_spos} ? {t_lt} : {t_gt}')
        else:
            plain_t = gen._binop('_Bool', ctr, cond_op, f"{stop_v}")
        gen._copy(cond_t, plain_t)
        gen._goto(bb_test)
    else:
        gen._emit_label(bb_cond)
        gen._cond_goto(big_t, bb_cond_big, bb_cond_plain)

        gen._emit_label(bb_cond_plain)
        if dynamic_step:
            t_lt   = gen._new_temp('_Bool')
            t_gt   = gen._new_temp('_Bool')
            t_spos = gen._new_temp('_Bool')
            plain_t = gen._new_temp('_Bool')
            gen._binop_into(t_lt, f"{ctr}", '<', f"{stop_v}")
            gen._binop_into(t_gt, f"{ctr}", '>', f"{stop_v}")
            t_zero = gen._new_val('int64_t', "(int64_t)0")
            gen._binop_into(t_spos, f"{step_v}", '>', t_zero)
            build.assign(gen, f'{plain_t}', f'{t_spos} ? {t_lt} : {t_gt}')
        else:
            plain_t = gen._binop('_Bool', ctr, cond_op, f"{stop_v}")
        gen._copy(cond_t, plain_t)
        gen._goto(bb_test)

        gen._emit_label(bb_cond_big)
        _more_w = gen._rt_call('int', 'mojo_range_big_more', [ctr, stop_v, step_v])
        gen._copy(cond_t, gen._binop('_Bool', _more_w, '!=', '0'))
        gen._goto(bb_test)

    gen._emit_label(bb_test)
    gen._cond_goto(cond_t, bb_body, bb_after)

    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    # If `var` is a heap-boxed mutable capture (a nested closure captures
    # it by reference AND reassigns it), `_write_dest` returns the
    # dereferenced box (`*var`); a direct `var = ctr` would otherwise
    # overwrite the box pointer itself and leave the closure reading a
    # different variable — real bug found via test_locks.mojo's
    # `for _ in range(...)` where `inc()` does `_ = counter.fetch_add(1)`
    # (a nested async closure mutating a same-named outer loop variable).
    if var in gen._boxed_mut_locals:
        _loop_var_ctype = gen._boxed_mut_locals[var]
    else:
        _loop_var_ctype = _var_spelling(gen, var, 'int64_t')
    if '*' in _loop_var_ctype:
        # The loop variable is already declared with a POINTER type by an
        # unrelated earlier statement — the `_ = run(...)` / `for _ in
        # range(...)` name-reuse pattern (`_` is the conventional
        # throwaway). The int64_t counter simply cannot be stored there,
        # and under GCC 15's C23 default `-Wint-conversion` is a hard
        # ERROR, so a raw store ("assignment to 'char *' from 'int64_t'")
        # aborts the compile (test_file.mojo's test_file_open_fifo). The
        # value is a genuine discard in this reuse case — skip the store
        # rather than emit a garbage pointer cast.
        pass
    else:
        gen._safe_coerce_emit('int64_t', _loop_var_ctype, ctr, gen._write_dest(var))
    # Loop-variable fw evidence (plain mode only, same gate as above):
    # at body entry `var` holds the counter the store above just wrote
    # -- a native int64_t word by construction in a proven-plain loop
    # -- so reads of it before any body store are fixed-width reads,
    # and the body's own stores re-decide the mark through the central
    # `_write_dest` discard (a bignum store demotes it, an fw-evidenced
    # store re-asserts it) exactly as for any other local. The mark is
    # dropped when the loop closes: after the loop the variable may
    # hold a demotion from the final iteration, or its pre-loop value
    # on a zero-trip loop, so no dynamic evidence survives the loop
    # (the whole-function census, where it qualifies the name, is
    # unaffected and remains the authority there). Gated OFF when the
    # declared slot is not a plain int64_t (boxed-mutable capture,
    # pointer-reuse discard above, module global), when the name
    # already carries dyn/tagged/may-be-box facts, or when the body
    # rebinds the name through a path the central discard cannot see
    # (a nested for/comprehension target binding the element directly,
    # a with/del/match binding, a nested def/lambda): those keep
    # today's word-dispatch body.
    _fw_var = False
    _int_var = False
    _big_var = False
    _vcn = None
    if (isinstance(var, str)
            and _as_str(_loop_var_ctype) == 'int64_t'
            and var not in gen._boxed_mut_locals
            and var not in gen._global_var_types):
        _vcn = gen._cname(var)
        if not (gen._word_is_dyn(_vcn) or gen._word_is_tagged(_vcn)
                or gen._word_may_be_box(_vcn)):
            _clean = True
            for _wn in gimple_exprtypes._walk_ast(node.body):
                if isinstance(_wn, gimple_ctypes.ForStmt):
                    if var in for_target_names(_wn.target):
                        _clean = False
                elif isinstance(_wn, gimple_ctypes.Comprehension):
                    for _gr in (_wn.generators or []):
                        if var in for_target_names(_gr.target):
                            _clean = False
                elif isinstance(_wn, gimple_ctypes.TryStmt):
                    for _h in (_wn.handlers or []):
                        if _as_str(getattr(_h, 'name', '')) == var:
                            _clean = False
                elif isinstance(_wn, gimple_ctypes.WithStmt):
                    _clean = False
                elif isinstance(_wn, gimple_ctypes.DelStmt):
                    _clean = False
                elif isinstance(_wn, gimple_ctypes.MatchStmt):
                    _clean = False
                elif isinstance(_wn, gimple_ctypes.LambdaExpr):
                    _clean = False
                elif isinstance(_wn, gimple_ctypes.FunctionDef):
                    _clean = False
                if not _clean:
                    break
            _fw_var = _plain_only and _clean
            # The proven-integer mark for `var is None` folds: unlike the
            # fw mark it is not gated on `_plain_only`, because the answer
            # (a range target is an integer, never None) holds in the big
            # dispatch too -- the slot is a plain int64_t word in both arms
            # and a bignum bound's counter never reaches the body as a
            # None-shaped value. Scoped to the body exactly like `_fw_var`:
            # withdrawn at loop end, and the assignment carry discards it
            # on a non-integer store inside the body.
            _int_var = _clean and not gen._word_is_int_word(_vcn)
            # Bignum mode (`not _plain_only`): the counter is a box word
            # whenever a bound is a bignum (`mojo_box_int` / `mojo_range_big_
            # next` hand back the 'I' box), so `var` holds a BOX address in
            # the body, not an integer. Its name joins the shared unknown-
            # kind set for the body, so `print(var)` / `str(var)` / f-strings
            # render it by the runtime kind (`mojo_repr_word`) instead of as
            # the decimal of the box's pointer. Scoped to the body and
            # withdrawn at loop end, exactly like `_fw_var`.
            _big_var = (not _plain_only) and _clean
    _big_added = False
    if _big_var and _as_str(var) not in gen._dyn_word_locals:
        gen._dyn_word_locals.add(_as_str(var))
        _big_added = True
    if _fw_var:
        gen._fw_locals.add(_as_str(var))
    if _int_var:
        gen._word_mark_int_word(_vcn)
    gen.loop_stack.append((bb_post, bb_after))
    gen._gen_loop_body(node.body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    if _big_added:
        gen._dyn_word_locals.discard(_as_str(var))
    if _fw_var:
        gen._fw_locals.discard(_as_str(var))
    if _int_var:
        gen._word_unmark_int_word(_vcn)
    gen._goto(bb_post)

    gen._emit_label(bb_post)
    if _plain_only:
        step_t = gen._binop('int64_t', ctr, '+', f"{step_v}")
        gen._copy(ctr, step_t)
        gen._goto(bb_cond)
    else:
        gen._cond_goto(big_t, bb_post_big, bb_post_plain)

        gen._emit_label(bb_post_plain)
        step_t = gen._binop('int64_t', ctr, '+', f"{step_v}")
        gen._copy(ctr, step_t)
        gen._goto(bb_cond)

        gen._emit_label(bb_post_big)
        _next_w = gen._rt_call('int64_t', 'mojo_range_big_next', [ctr, step_v])
        gen._copy(ctr, _next_w)
        gen._goto(bb_cond)

    gen._emit_label(bb_after)


def _get_actual_type(gen, ctype: str, val: str) -> str:
    """Get actual type, checking _actual_types for int64_t-stored pointers."""
    if _as_str(val) in getattr(gen, '_gen_handle_word_locals', ()):
        return ctype   # also bound to a generator handle: no single container kind
    # The table's values can be `Type` objects (stage 4 writers put the interned `Type`), and the table is
    # declared `dict[str, str]`, so a plain read hands the compiled compiler an object pointer where text is
    # meant ("Z\x03(" for `r.xs[1].amount`: `.` instead of `->`). Read through an untyped view and spell it.
    _at: dict = _as_dict(gen._actual_types)
    if gimple_ctypes.TypeLattice.is_word(ctype) and val in _at:
        return _elem_name(_at[val])
    if val in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, val)) and val in _at:
        return _elem_name(_at[val])
    return ctype




def _emit_unsupported_iter(gen, it_type: str, node=None) -> None:
    """Abort at runtime instead of silently running a for-loop body zero
    times — see mojo_unsupported_iter in runtime/fire_runtime.c.

    Includes the source file:line of the offending `for` loop (when the
    caller has it) — the runtime warning alone gives no way to tell
    which of the (possibly many) unsupported loops in a build actually
    fired without attaching a debugger, which isn't reliably possible
    in every environment this runs in."""
    loc = ''
    if node is not None and getattr(node, 'line', 0):
        fname = gen._current_filename or '<unknown>'
        loc = f'{fname}:{node.line}: '
    name_lit = gen._intern_string((loc + it_type).replace('"', '\\"'))
    # GIMPLE: a call argument must be a local register value, not a raw
    # global/static string-literal reference — load it into a temp first
    # (same requirement _call_expr/_ensure_local handle elsewhere).
    name_local = gen._new_val('char *', f'{name_lit}')
    gen._rt_void('mojo_unsupported_iter', [name_local])




def _try_const_fold_str(gen, expr) -> str | None:
    """Evaluate a compile-time-constant string expression (literal,
    concatenation, or repetition of foldable pieces, or a reference to
    an already-folded local — see _const_str_locals, populated as a
    side effect of ordinary AssignStmt/VarDecl lowering in program
    order) without running the program. Needed for re.sub(pattern,
    callback, src) call sites whose pattern isn't a bare string literal
    but is still fully known ahead of time, e.g. fire_compiler.py's own
    `_dq = '"' * 3; pattern = r'...' + _dq + r'...' + _dq` in
    replace_multiline_strings — that pattern needs this codegen's real
    regex engine (see _gen_for_regex_iter/regex_compile.py), not
    mojo_re_sub_fn's POSIX regcomp/regexec backend, which can't express
    \\s/\\S or non-greedy *? at all and silently no-ops on failure."""
    if isinstance(expr, gimple_ctypes.StringLiteral):
        return expr.value
    if isinstance(expr, gimple_ctypes.IdentExpr):
        return gen._const_str_locals.get(_pair_key(gen.current_func_name, expr.name))
    if isinstance(expr, gimple_ctypes.BinaryOp) and expr.op == '+':
        lv = gen._try_const_fold_str(expr.left)
        rv = gen._try_const_fold_str(expr.right)
        if lv is not None and rv is not None:
            return lv + rv
        return None
    if isinstance(expr, gimple_ctypes.BinaryOp) and expr.op == '*':
        sv = gen._try_const_fold_str(expr.left)
        iv = gen._try_const_fold_int(expr.right)
        if sv is None or iv is None:
            sv2 = gen._try_const_fold_str(expr.right)
            iv2 = gen._try_const_fold_int(expr.left)
            if sv2 is not None and iv2 is not None:
                return sv2 * iv2
            return None
        return sv * iv
    return None


def _re_sub_repl_is_callback(gen, cb_arg) -> bool:
    """True if re.sub()'s second argument is a real callable reference
    (a closure, or a bare top-level function name used as a callback);
    False if it's a plain replacement-STRING expression — the far more
    common `re.sub(pattern, repl_str, src)` form (e.g.
    `re.sub(r'[^A-Za-z0-9_]', '_', s)`, `re.sub(pat, str(concrete), src)`).
    Both real Python re.sub call shapes were previously treated as the
    callback form unconditionally: a plain replacement string got cast
    straight to a function pointer and then *called*, a SIGILL calling
    the string's own bytes as machine code (found via monomorphize.py's
    own `safe_suffix`/`monomorphize_source`). In this restricted codegen
    the only way to reference "a function" is by its bare, undeclared
    name — a closure (tracked in `_closure_envs`) or a plain top-level
    `def` name — so a bare identifier that's already a known local/
    global *variable* can't be one; that's the tell used below.

    Every LambdaExpr is a callable, capturing or not: a non-capturing one
    lifts to a bare top-level C function, a capturing one to a
    MojoBoundMethod whose (fn, env) _lower_re_sub_callback unpacks. Neither
    is a replacement string, so neither may fall to the else branch."""
    if isinstance(cb_arg, gimple_ctypes.LambdaExpr):
        return True
    if not isinstance(cb_arg, gimple_ctypes.IdentExpr):
        return False
    if cb_arg.name in gen._closure_envs:
        return True
    if cb_arg.name in gen.var_types or cb_arg.name in gen._global_var_types:
        return False
    return True


def _lower_re_sub_callback(gen, cb_arg) -> tuple[str, str]:
    """Resolve a re.sub(pattern, CALLBACK, src) callback argument to a
    (fn_ptr_temp, env_temp) pair of void* values, shared by both the
    POSIX-backed mojo_re_sub_fn path and the regex-engine-backed
    mojo_regex_sub_fn path (identical callback ABI: char *(*)(void *, char *)).

    For LambdaExpr:
    - If the lambda captures enclosing locals (detected by lower_expr adding it to
      gen._closure_vals), its value is a MojoBoundMethod whose fn takes the env as
      its leading argument (the mojo_bound_method_call_N convention). That is the
      regex callback ABI exactly, so the callback gets (bm->fn, bm->self).
    - If the lambda is non-capturing, lower_expr returns a bare function pointer,
      which the callback path uses with env=0.
    """
    if isinstance(cb_arg, gimple_ctypes.IdentExpr) and cb_arg.name in gen._closure_envs:
        # _closure_envs maps inner_name → env_var (NOT lifted_name)
        # Get the actual lifted function name from _all_closures
        _outer_cls = getattr(gen, '_all_closures', {}).get(gen.current_func_name, {})
        _ci_cb = _outer_cls.get(cb_arg.name)
        lifted_name = _ci_cb.lifted_name if _ci_cb else cb_arg.name
        env_var = gen._closure_envs.get(cb_arg.name, '') or '0'
        # GIMPLE: &func_name is not allowed; the callback param is void*,
        # so we store the env and use a static C non-GIMPLE pointer to
        # the function (valid from file scope) instead.
        fn_ptr_t = gen._new_temp('void *')
        static_name = f"_mojo_cb_{lifted_name}"
        gen._cb_statics[static_name] = lifted_name
        gen._copy(f"{fn_ptr_t}", static_name)
        env_t = gen._new_temp('void *')
        if env_var != '0':
            gen._cast_into(env_t, 'void *', f"{env_var}")
        else:
            build.assign(gen, f'{env_t}', f'(void *)0')
        return fn_ptr_t, env_t
    # Fallback: treat callback as a simple function pointer.
    #
    # Route the conversion through `_coerce_to_type`, never a hand-written
    # `(void *){cb_val}`: a bare top-level `def` lowers to the file-scope
    # `static void * _funcptr_<fn>` (see calls_shared._callable_value_symbol),
    # and a C-style cast whose operand is that GLOBAL DECL is not a legal
    # raw-GIMPLE operand — gcc reports "invalid operand in unary operation"
    # for `_t6 = (void *)_funcptr_repl_9f63a2;` inside a `__GIMPLE` body (the
    # `.ci` parse `fire.py build` uses), while the bare assignment
    # `_t6 = _funcptr_repl_9f63a2;` is accepted. `_coerce_to_type` already
    # owns this rule (same `void *` is a plain copy, any other type is
    # materialised into a register temp before the cast), so the fix is to
    # use it rather than to spell a second answer here.
    if isinstance(cb_arg, gimple_ctypes.LambdaExpr):
        # Lower the lambda; after lowering, we can check whether it produced
        # a bound method (capturing) or a bare function pointer (non-capturing)
        # by looking in gen._closure_vals: the capturing path adds its result
        # to _closure_vals, the non-capturing path does not.
        cb_type, cb_val = gen.lower_expr(cb_arg)
        if cb_val in gen._closure_vals:
            fn_ptr_t = gen._call_expr('void *', 'mojo_bound_method_fn',
                                      [('void *', cb_val)])
            env_t = gen._call_expr('void *', 'mojo_bound_method_self',
                                   [('void *', cb_val)])
            return fn_ptr_t, env_t
        fn_ptr_t = gen._cast('void *', cb_val)
        env_t = gen._new_val('void *', '(void *)0')
        return fn_ptr_t, env_t
    # Fallback: treat callback as a simple function pointer.
    cb_type, cb_val = gen.lower_expr(cb_arg)
    fn_ptr_t = gen._new_val('void *', gen._coerce_to_type(cb_type, 'void *', cb_val))
    env_t = gen._new_val('void *', '(void *)0')
    return fn_ptr_t, env_t



def _gen_for_regex_iter(gen, node: gimple_ctypes.ForStmt, pattern: str) -> None:
    """`for m in <pattern>.finditer(text): ... m.lastgroup/.group()/.start() ...`
    — lowered to a real scan loop over the small regex engine in
    runtime/fire_runtime.c, instead of _gen_for_iter's generic
    unsupported-iterable fallback. See regex_compile.py and
    BACKLOG-CODEGEN.md §4f. Only .lastgroup/.group()/.start() on the
    loop variable are supported (that's everything py_tokenize's own
    `for m in _TOKEN_RE.finditer(...)` uses); .group(n) with an
    argument, .span(), etc. are not implemented — a not-yet-covered
    accessor on the match var simply won't be recognized by
    _lower_MemberExpr/_lower_method_call's regex-match-var checks and
    falls through to their normal (unrelated) handling, which is safe
    but likely wrong; this lowering does not try to detect that ahead
    of time.
    """
    var = node.target
    # NOTE: `node.target` is ALWAYS a plain Python str (see
    # _parse_unpack_target in fire_compiler.py) — the old
    # `if isinstance(node.target, str) else node.target.name` split
    # existed only because the field is typed `object`/boxed int64_t in
    # struct_field_types, so in the COMPILED binary the isinstance fell
    # to the always-false mojo_isinstance stub and `node.target.name`
    # wrongly dispatched on the raw string bytes (a hard segfault).
    # The parser contract guarantees the string form, so use it directly.
    text_type, text_val = gen.lower_expr(node.iterable.args[0])
    if not gimple_ctypes.TypeLattice.is_cstr(text_type):
        text_val = gen._cast('char *', gen._ensure_local(text_type, text_val))

    if pattern not in gen._regex_progs:
        prog_id = f"re{len(gen._regex_progs)}"
        gen._regex_progs[pattern] = gimple_ctypes.regex_compile.compile_pattern(pattern, prog_id)
    info = gen._regex_progs[pattern]
    ngroups = info['ngroups']

    prog_local = gen._new_val('const ReNode *', gimple_ctypes.regex_compile.table_ref(info['prog_var']))
    ranges_local = gen._new_val('const ReRange *', gimple_ctypes.regex_compile.table_ref(info['ranges_var']))
    classinfo_local = gen._new_val('const ReClassInfo *', gimple_ctypes.regex_compile.table_ref(info['classinfo_var']))
    names_local = gen._new_val('const char * *', gimple_ctypes.regex_compile.table_ref(info['names_var']))

    text_len = gen._call_expr('int64_t', 'mojo_strlen', [('char *', text_val)])
    pos_var = gen._new_temp('int64_t')
    gen._cast_into(pos_var, 'int64_t', '0')
    # Byte size of one int64_t group-offset array. A literal, not `sizeof`:
    # `sizeof` is not a GIMPLE operand, so a `__GIMPLE` body (a method or a
    # lifted closure) that spelled it was refused by gcc -x c. int64_t is
    # exactly 64 bits (C99 7.18.1.1), so 8 is the width, not a guess.
    gsize = gen._new_val('int64_t', str(8 * (ngroups + 1)))
    gstart_vp = gen._rt_call('void *', 'malloc', [gsize])
    gstart_var = gen._cast('int64_t *', gstart_vp)
    gend_vp = gen._rt_call('void *', 'malloc', [gsize])
    gend_var = gen._cast('int64_t *', gend_vp)
    mstart_var = gen._new_temp('int64_t')
    mend_var = gen._new_temp('int64_t')
    ok_var = gen._new_temp('int')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    gen._rt_into(ok_var, 'mojo_regex_search',
                 [f"{prog_local}", f"{ranges_local}", f"{classinfo_local}",
                  f'{info["root"]}', f"{ngroups}", f"{text_val}", f"{text_len}",
                  f"{pos_var}", f'&{mstart_var}', f'&{mend_var}',
                  f"{gstart_var}", f"{gend_var}"])
    gen._cond_goto(ok_var, bb_body, bb_after)
    gen._emit_label(bb_body, f'count(guessed_local({10 ** (gen._loop_depth + 1)}))')

    gen._declare_var(var, 'int64_t')  # `m` itself is never read directly, only via .lastgroup/.group()/.start()
    gen._regex_match_vars[var] = {
        'names_var': names_local, 'ngroups': ngroups, 'text_val': text_val,
        'mstart_var': mstart_var, 'mend_var': mend_var, 'gstart_var': gstart_var,
    }
    gen._loop_depth += 1
    # `continue`'s target must be bb_post (which does the pos advance),
    # NOT bb_cond directly — mirroring _gen_for_list's own bb_cond/bb_post
    # split. Pointing continue straight at bb_cond (my first attempt)
    # skipped the advance entirely: mojo_regex_search got called again
    # with the exact same pos, matching the exact same token forever —
    # a real infinite loop, hit immediately by py_tokenize's own
    # `if kind in ("WS", "UNK", "XFER"): continue`.
    gen.loop_stack.append((bb_post, bb_after))
    try:
        gen._gen_loop_body(node.body)
    finally:
        gen.loop_stack.pop()
        gen._loop_depth -= 1
        del gen._regex_match_vars[var]

    if not gen._last_was_terminal:
        gen._goto(bb_post)
    gen._emit_label(bb_post)
    # pos = (mend > pos) ? mend : pos + 1 — advance past the match, or by
    # one char on a zero-width match, exactly like Python's finditer.
    pos_plus1 = gen._inc_val(pos_var)
    # `mend_var` is address-taken (`&mend_var` is the out-param of
    # mojo_regex_search), and raw GIMPLE rejects an addressable local as a
    # comparison or `?:` operand ("invalid operands in binary operation").
    # Read it once into a plain temp and use that for both the compare and
    # the select.
    mend_val = gen._new_val('int64_t', mend_var)
    cmp_t = gen._cmp(mend_val, '>', pos_var)
    next_pos = gen._new_val('int64_t', f'{cmp_t} ? {mend_val} : {pos_plus1}')
    gen._copy(pos_var, next_pos)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)


def _regex_prog_for(gen, pattern: str) -> dict:
    """Compile `pattern` into the emitted regex-program tables, reusing the
    one already built for that exact pattern text. Shared by the finditer
    and findall lowerings so `for m in P.finditer(s)` and
    `for w in P.findall(s)` over the same pattern cost one program.

    A delegate to `gimple_ctypes.regex_prog_for`, which is the one
    implementation — it lives in `mojo/middle/types.py` because this module
    imports `emit_methods` and every `P.<method>(...)` arm in emit_methods
    needs the same helper, so the reverse module-level import would be a
    cycle."""
    return gimple_ctypes.regex_prog_for(gen, pattern)


def _emit_regex_scan(gen, pattern: str, text_val: str) -> tuple:
    """Emit the shared `mojo_regex_search` scan loop and yield the pieces a
    consumer needs to act on each match.

    Returns the 10-tuple
    `(info, bb_cond, bb_body, bb_post, bb_after, pos, mstart, mend, gstart,
    gend)`. The loop is left OPEN at `bb_body`: the caller emits whatever it
    does per match, then calls `_close_regex_scan`, which emits the cursor
    advance (`pos = max(mend, pos + 1)`, mirroring real Python's
    finditer/findall zero-width handling) and closes the loop.

    `pos`, `mstart` and `mend` are the three scalar C temps a consumer needs
    by name; `gstart`/`gend` are the `int64_t *` group-offset arrays, and
    `gstart[0]`/`gend[0]` are the WHOLE match — capturing group k (1-based,
    as `re` numbers them) is at index k.

    `continue` inside a consumer body is therefore correct for free — its
    target is `bb_post`, which is where the advance lives."""
    info = _regex_prog_for(gen, pattern)
    ngroups = info['ngroups']
    prog_local = gen._new_val('const ReNode *', gimple_ctypes.regex_compile.table_ref(info['prog_var']))
    ranges_local = gen._new_val('const ReRange *', gimple_ctypes.regex_compile.table_ref(info['ranges_var']))
    classinfo_local = gen._new_val('const ReClassInfo *', gimple_ctypes.regex_compile.table_ref(info['classinfo_var']))

    text_len = gen._call_expr('int64_t', 'mojo_strlen', [('char *', text_val)])
    pos_var = gen._new_temp('int64_t')
    gen._cast_into(pos_var, 'int64_t', '0')
    # Group-offset array byte size: why this is a literal is noted in _gen_for_regex_iter.
    gsize = gen._new_val('int64_t', str(8 * (ngroups + 1)))
    gstart_vp = gen._rt_call('void *', 'malloc', [gsize])
    gstart_var = gen._cast('int64_t *', gstart_vp)
    gend_vp = gen._rt_call('void *', 'malloc', [gsize])
    gend_var = gen._cast('int64_t *', gend_vp)
    mstart_var = gen._new_temp('int64_t')
    mend_var = gen._new_temp('int64_t')
    ok_var = gen._new_temp('int')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    gen._rt_into(ok_var, 'mojo_regex_search',
                 [f"{prog_local}", f"{ranges_local}", f"{classinfo_local}",
                  f'{info["root"]}', f"{ngroups}", f"{text_val}", f"{text_len}",
                  f"{pos_var}", f'&{mstart_var}', f'&{mend_var}',
                  f"{gstart_var}", f"{gend_var}"])
    gen._cond_goto(ok_var, bb_body, bb_after)
    gen._emit_label(bb_body, f'count(guessed_local({10 ** (gen._loop_depth + 1)}))')
    gen.loop_stack.append((bb_post, bb_after))
    return (info, bb_cond, bb_body, bb_post, bb_after, pos_var,
            mstart_var, mend_var, gstart_var, gend_var)


def _close_regex_scan(gen, pieces) -> None:
    """Close a scan loop opened by `_emit_regex_scan` (see its docstring)."""
    (_info, bb_cond, _bb_body, bb_post, bb_after,
     pos, _mstart, mend, _gstart, _gend) = pieces
    gen.loop_stack.pop()
    if not gen._last_was_terminal:
        gen._goto(f"{bb_post}")
    gen._emit_label(bb_post)
    # pos = (mend > pos) ? mend : pos + 1 — advance past the match, or by
    # one char on a zero-width match, exactly like Python's finditer/findall.
    pos_plus1 = gen._inc_val(pos)
    cmp_t = gen._cmp(f"{mend}", '>', f"{pos}")
    next_pos = gen._new_val('int64_t', f'{cmp_t} ? {mend} : {pos_plus1}')
    gen._copy(f"{pos}", next_pos)
    gen._goto(f"{bb_cond}")
    gen._emit_label(bb_after)


def _gen_for_findall_loop(gen, node: gimple_ctypes.ForStmt) -> None:
    """`for x in <findall>(text): ...` — lower the CALL to a real
    `MojoList *` and iterate that, instead of refusing the loop.

    `findall` had NO lowering of any kind before this, which made it one of
    the named offenders in FORMAL.md §11.2: the call fell through to
    `BUILTIN_VALUE_MAP`'s `void *` identity stub, `_gen_for_iter` received
    an untyped handle, and the loop body ran ZERO times with nothing beyond
    a `mojo_unsupported_iter` naming `void *`. Two of this compiler's own
    loops have that shape (module_loader.py's re-export scan), and the
    dedup pass in emit_infra.py had to be written to avoid the form
    altogether — its own docstring records that `finditer`/`findall` "has no
    lowering for either shape of for-loop ... so a loop here over either
    would silently run zero times once this file compiles itself".

    What is emitted is exactly what `re.findall` computes: a scan over the
    subject with the same engine `finditer` already uses, appending one
    element per match.

      * no capture groups  -> each element is the whole matched text, a
        fresh `char *` from `mojo_regex_substr` (which copies, so the list
        owns its strings and no two elements alias the subject).
      * exactly one group -> each element is that group's text, matching
        real Python, which does NOT wrap a single group in a tuple.
      * two or more       -> each element is a TUPLE of the groups, which
        in this backend is a `MojoList *` marked by `mojo_mark_as_tuple`
        (the representation `_lower_tuple_literal` produces), so a
        consuming `for a, b in ...` unpacks it through the ordinary
        two-slot path.

    The pattern must be known at compile time, because the scan is driven
    by the emitted regex-program tables rather than by a runtime `re`
    object — the same constraint `finditer` already has, and the same one
    that makes an unlowerable pattern a refusal rather than a guess.
    `_try_const_fold_str` supplies it from a literal, a concatenation, a
    repetition, or a reference to an already-folded local.

    FLAGS are refused rather than ignored. `_re_py.MULTILINE` and friends
    change what `^`/`$`/`.` mean, and this backend's engine has no flag
    input; silently dropping one would be precisely the silent wrong answer
    this whole class is about. So both a `flags=` keyword and a third
    POSITIONAL argument are refused — the latter because that is exactly
    how the flags are spelled at the two real call sites
    (module_loader.py passes `_re_py.MULTILINE` third).

    Any shape not provably supported raises, and the caller rolls back and
    leaves the loud refusal in place."""
    it = node.iterable
    if not isinstance(it, gimple_ctypes.CallExpr):
        raise ValueError('findall() call expected')
    if len(it.kwargs or []) > 0:
        raise ValueError('findall() keyword arguments (incl. flags=) are not lowered')
    # The METHOD spelling on a module-level compiled pattern --
    # `_TOK = re.compile(r'...')` ... `for w in _TOK.findall(s):` -- is the
    # same scan as `re.findall(PATTERN, s)`, with the pattern string recorded
    # at the `re.compile` assignment (`gen._regex_patterns`, the table
    # `.finditer()` is lowered from). It used to emit `mojo_unsupported_iter`
    # and run zero times: the compiled compiler's own
    # `infra_infer._bound_names_in` loops this way, so its int-keyed-dict scan
    # saw no bound names at all once that scan started running there.
    _recv = it.func.obj if isinstance(it.func, gimple_ctypes.MemberExpr) else None
    if (len(it.args) == 1 and isinstance(_recv, gimple_ctypes.IdentExpr)
            and _recv.name in gen._regex_patterns):
        pattern = gen._regex_patterns[_recv.name]
        text_node = it.args[0]
    else:
        if len(it.args) != 2:
            raise ValueError(
                f'findall() with {len(it.args)} positional arguments is not lowered '
                f'(a third argument is a flags argument)')
        pattern = gen._try_const_fold_str(it.args[0])
        if pattern is None:
            raise ValueError('findall() pattern is not a compile-time-known string')
        text_node = it.args[1]

    text_type, text_val = gen.lower_expr(text_node)
    if not gimple_ctypes.TypeLattice.is_cstr(text_type):
        text_val = gen._cast('char *', gen._ensure_local(text_type, text_val))

    ngroups = _regex_prog_for(gen, pattern)['ngroups']
    res = gen._call_expr('MojoList *', 'mojo_list_new', [])
    pieces = _emit_regex_scan(gen, pattern, text_val)
    (_info, _bb_cond, _bb_body, _bb_post, _bb_after,
     _pos, mstart, mend, gstart, gend) = pieces
    if ngroups == 0:
        _whole = gen._call_expr(
            'char *', 'mojo_regex_substr',
            [('char *', text_val), ('int64_t', mstart), ('int64_t', mend)])
        gen._void_call('mojo_list_append_str', [('MojoList *', res), ('char *', _whole)])
        _elem_put(gen, res, 'char *')
    else:
        # `gstart`/`gend` are `int64_t[ngroups + 1]` as filled by
        # `mojo_regex_search`, and index 0 is the WHOLE match — capturing
        # group k (1-based, as `re` numbers them) is at index k. So group
        # `_gi` (0-based here) is at `_gi + 1`. Read each through
        # `_mojo_at_int64_t` — the shared `p + n` helper every other
        # pointer-arithmetic READ in this backend uses — rather than
        # writing `*p + n` inline, which GIMPLE rejects (and which
        # silently read 0 where it did not, producing empty group strings
        # rather than a compile error).
        gen._ptr_helpers_needed.add('int64_t')
        # TWO OR MORE GROUPS: ONE tuple per match, holding every group as a
        # slot. (Building the tuple inside the per-group loop instead
        # appends N one-slot tuples per match, which a consuming
        # `for a, b in ...` then unpacks as N pairs of (group, null) —
        # twice the iterations and a null second slot.)
        _tup = gen._call_expr('MojoList *', 'mojo_list_new', []) if ngroups >= 2 else None
        for _gi in range(ngroups):
            _gi64 = gen._cast('int64_t', f"{_gi + 1}")
            _gsp = gen._rt_call('int64_t *', '_mojo_at_int64_t', [f"{gstart}", f"{_gi64}"])
            _gep = gen._rt_call('int64_t *', '_mojo_at_int64_t', [f"{gend}", f"{_gi64}"])
            _gsv = gen._new_temp('int64_t')
            _gev = gen._new_temp('int64_t')
            build.assign(gen, f'{_gsv}', f'*{_gsp}')
            build.assign(gen, f'{_gev}', f'*{_gep}')
            # A group that did not participate in this match has gstart
            # -1 (the engine initialises every slot to -1 before
            # matching); real `re.findall` yields an empty string for an
            # unmatched optional group, and `mojo_regex_substr` already
            # clamps a negative length to 0 — but it would read from
            # `text - 1` first, so clamp the offsets here.
            _zero = gen._new_val('int64_t', '(int64_t)0')
            _gsz = gen._new_val('int64_t', f'{_gsv} < {_zero} ? {_zero} : {_gsv}')
            _gez = gen._new_val('int64_t', f'{_gev} < {_zero} ? {_zero} : {_gev}')
            _s = gen._call_expr(
                'char *', 'mojo_regex_substr',
                [('char *', text_val), ('int64_t', _gsz), ('int64_t', _gez)])
            if _tup is None:
                gen._void_call('mojo_list_append_str', [('MojoList *', res), ('char *', _s)])
                _elem_put(gen, res, 'char *')
            else:
                gen._void_call('mojo_list_append_str', [('MojoList *', _tup), ('char *', _s)])
        if _tup is not None:
            # A nested list is appended as its boxed handle — the runtime
            # has no `mojo_list_append(MojoList *, MojoList *)` and every
            # other nested-list append in this backend boxes the pointer
            # the same way.
            _boxed = gen._new_val('int64_t', f'(int64_t)(intptr_t){_tup}')
            gen._void_call('mojo_list_append_int', [('MojoList *', res), ('int64_t', _boxed)])
            # Marked AFTER the group slots are appended, not before: a
            # marked list is refused by every mutating MojoList entry
            # point (mojo_require_mutable_list's own comment), so marking
            # first made `re.findall` with 2+ groups raise out of its own
            # construction. Same ordering rule as _lower_tuple_literal.
            gen._void_call('mojo_mark_as_tuple', [('MojoList *', _tup)])
    _close_regex_scan(gen, pieces)
    if ngroups >= 2:
        _elem_put(gen, res, 'MojoList *')
        gen._elem_tuple_slots[res] = ['char *'] * ngroups

    # `re.findall` returns a real list, and the consuming `for` loop must
    # iterate THAT list. Give the result a declared name (with its element
    # metadata carried across) and hand it to `_gen_for_list`, which is
    # the ordinary list-loop path — rather than duplicating the loop
    # emission here.
    _tmp = gen._new_temp('MojoList *')
    gen._safe_coerce_emit('MojoList *', 'MojoList *', res, _tmp)
    if ngroups == 0 or ngroups == 1:
        _elem_put(gen, _tmp, 'char *')
    else:
        _elem_put(gen, _tmp, 'MojoList *')
        gen._elem_tuple_slots[_tmp] = ['char *'] * ngroups
    gen._gen_for_list(node.target, _tmp, node.body, proven_real=True)


def _int_dict_loop_source(gen, it) -> tuple:
    """`(mode, receiver)` for a `for` iterable that walks a provably
    Dict[Int, V] name (gen._int_keyed_dicts): mode 'keys' for `d` / `d.keys()`
    and 'items' for `d.items()`, receiver being the bare name `d`. `('', None)`
    for everything else, which keeps the string keys the runtime has always
    produced. Decided from the loop statement alone (never from a side table
    keyed by value names) so no other consumer of a dict's keys can be handed
    an integer where it expects a string."""
    if isinstance(it, gimple_ctypes.IdentExpr):
        return ('keys', it) if it.name in gen._int_keyed_dicts else ('', None)
    if (isinstance(it, gimple_ctypes.CallExpr) and not it.args
            and isinstance(it.func, gimple_ctypes.MemberExpr)
            and it.func.member in ('keys', 'items')
            and isinstance(it.func.obj, gimple_ctypes.IdentExpr)
            and it.func.obj.name in gen._int_keyed_dicts):
        return it.func.member, it.func.obj
    return '', None


def _lower_dict_iter_key_view(gen, dv: str) -> tuple:
    """`('MojoList *', <keys view>)` for a `for k in d` over a dict whose key
    domain is only a RUNTIME fact (`mixed`).

    The view is `emit_infra.lower_dict_keys_view` — `mojo_dict_keys(d)`, the
    exact list `for k in d.keys()` builds — so the two spellings cannot
    disagree about whether a key is the integer/tuple/None OBJECT or its text
    spelling. `_gen_for_list`'s kinds-aware read then binds the boxed word
    every consumer already dispatches on (that is what a `.keys()` loop has
    always done).

    The list is fresh and nothing else names it, so the loop statement owns
    it (`claim_fresh_temp`). It is a SNAPSHOT of the keys — CPython's dict
    iterator raises `RuntimeError` when the dict changes size during
    iteration, so a program that mutates a dict it is iterating is already
    outside the contract this runtime implements, and a snapshot at least
    cannot walk freed slots."""
    keys = ginf.lower_dict_keys_view(gen, dv)
    ginf.claim_fresh_temp(gen, keys, 'MojoList *')
    return 'MojoList *', keys


def _lower_int_dict_items(gen, recv) -> tuple:
    """`d.items()` of an Int-keyed dict `d`: the (key, value) pair list with
    an INTEGER key slot (mojo_dict_items_int), remembered in
    gen._dict_items_int_keys so the pair readers use get_int for slot 0."""
    dt, dv = gen.lower_expr(recv)
    dt = gen._get_actual_type(dt, dv)
    if dv in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, dv)):
        dv = gen._coerce_to_type('int64_t', 'MojoDict *', dv)
    t = gen._rt_call('MojoList *', 'mojo_dict_items_int', [dv])
    gen._dict_items_val_elems[t] = gen._dict_val_of(_as_str(recv.name))
    gen._dict_items_int_keys.add(t)
    # The pair's value slot carries its RUNTIME kind in the pair's kinds row
    # (mojo_dict_items sets it from the dict slot's setter): a loop that
    # unpacks the pair must read the value slot through the kind-aware
    # accessor, or a bool/None/double value prints as its raw int word.
    # Pairs are container slots, so the pair ITSELF still reads raw (a
    # container is never boxed by mojo_list_get_boxed).
    gen._word_mark_slot_kinds(t)
    return 'MojoList *', t


def _boxed_list_ptr(gen, lst_type: str, lst_val: str) -> str | None:
    """The `MojoList *` to iterate for a BOXED (int64_t) handle whose element
    type is POSITIVELY known, or None when there is no such evidence.

    This is the one definition of that rule, shared by every lowering that
    otherwise has to emit the runtime dict-or-list dispatch: `_gen_for_iter`
    (a bare `for <t> in <param>:`) and `_gen_for_enumerate`
    (`enumerate(<param>)`). Both need it, they need it for the same reason,
    and two copies of a rule about when a dispatch arm is provably dead is
    how they drift.

    The rule: `gen._elem_types` is only ever recorded for a LIST value — a
    literal, a cross-call parameter contract, a struct field — and a dict's
    keys are always strings, so an entry that is present and is not the
    `int64_t` "nothing known" default is positive evidence that the handle
    is a list AND the element type to read it with. The dict (and set) arm
    is then provably dead, and skipping it is not an optimization: both arms
    bind the SAME loop variable, `_declare_var` is first-decl-wins, so
    emitting the dead arm declares one variable with two incompatible types
    and `gcc -fgimple` rejects the whole function ("assignment to
    'FunctionDef *' from incompatible pointer type 'char *'", or, for a
    `double` element against a `char *` dict key, "pointer value used where a
    floating-point was expected").

    A list of INTS needs a second, separate source of evidence: an `int64_t`
    in `_elem_types` is the "nothing known" default, so a list whose element
    type is int is not distinguishable there. A coroutine body's list param
    whose unanimous call-site contract is int (`_coro_int_list_params`, the
    same per-body table `_coro_str_params` is) is that evidence, and it
    takes the same skip with `int64_t` as the element type. Without it the
    dict arm declared the loop variable `char *` and `t += x` printed a
    pointer's bits (`async def total(*xs)`, `gen_add([4, 5])`).

    Returns None for the untyped case, and the caller falls back to emitting
    the dispatch exactly as before.
    """
    if not gimple_ctypes.TypeLattice.is_int_word_or_voidp(lst_type):
        return None
    # A local that is ALSO bound to a generator handle somewhere (`dirs = _iglob(..)` /
    # `dirs = [d]`): the list evidence of one binding says nothing about the other.
    if _as_str(lst_val) in getattr(gen, '_gen_handle_word_locals', ()):
        return None
    _int_lists = getattr(gen, '_coro_int_list_params', {}).get(
        getattr(gen, 'current_func_name', None), ())
    if _as_str(lst_val) in _int_lists:
        elem = 'int64_t'
    else:
        elem = gen._elem_of(lst_val)
        if not elem or gimple_ctypes.TypeLattice.is_word(elem):
            return None
    lp = gen._coerce_to_type('int64_t', 'MojoList *', gen._to_int64(lst_type, lst_val))
    _elem_put(gen, lp, elem)
    # The nested half rides along: the loop reads the iterable's nested
    # element ctype from the pointer it is HANDED (`_carry_nested_elem`), which
    # is this fresh temp, not the parameter name the contract was recorded
    # under -- so a list of lists lost its inner type here and `for cell in
    # row:` read the inner elements as int64_t.
    _lp_nested = gen._nested_elem_types.get(_as_str(lst_val))
    if _lp_nested is not None:
        gen._nested_elem_types[lp] = _lp_nested
    return lp


# Written out: `dir(str)` is empty in the self-built compiler, which then took every
# `line.strip()` loop for a loop over records and dropped its open-file arm.
_STR_METHOD_NAMES = frozenset((
    'capitalize', 'casefold', 'center', 'count', 'encode', 'endswith', 'expandtabs', 'find',
    'format', 'format_map', 'index', 'isalnum', 'isalpha', 'isascii', 'isdecimal', 'isdigit',
    'isidentifier', 'islower', 'isnumeric', 'isprintable', 'isspace', 'istitle', 'isupper',
    'join', 'ljust', 'lower', 'lstrip', 'maketrans', 'partition', 'removeprefix', 'removesuffix',
    'replace', 'rfind', 'rindex', 'rjust', 'rpartition', 'rsplit', 'rstrip', 'split',
    'splitlines', 'startswith', 'strip', 'swapcase', 'title', 'translate', 'upper', 'zfill'))


def _loop_var_used_as_object(body, var) -> bool:
    """True when the loop body reads an attribute of the loop variable that is
    not a `str` method (`item.key`, `item.value`): the elements are then
    records, so the `char *` element evidence is wrong and an OPEN-FILE arm
    (whose lines are strings) has nothing to do with this loop. Lowering such a
    body twice -- once per arm -- gave GCC an internal compiler error on
    `Counter.subtract`'s `self._data.setdefault(item.key.copy(), 0) -= item.value`
    (std/collections/counter.mojo)."""
    if not isinstance(var, str):
        return False
    for n in gimple_exprtypes._walk_ast(body):
        if (isinstance(n, gimple_ctypes.MemberExpr)
                and isinstance(n.obj, gimple_ctypes.IdentExpr)
                and _as_str(n.obj.name) == var
                and _as_str(n.member) not in _STR_METHOD_NAMES):
            return True
    return False


def _emit_word_copy(gen, dst64: str, src: str, src_type: str) -> None:
    """`dst64 = <src as an int64_t word>;` -- store a value of ANY C type into
    an int64_t word in the representation the word's consumers read: an int
    word / pointer bits verbatim, a double as its kind-'d' box
    (`mojo_box_from_double`, the same box a container slot carries, so a
    dyn/boxed consumer renders it as the float it is instead of its bits or
    a truncation)."""
    # Rebind the parameter to its spelling text (the `dst = _as_str(dst)` idiom
    # below, which is what keeps `dst`/`src` call args plain `char *`): a
    # `*_type` parameter that is only ever READ is compiled as a kind-neutral
    # word at its call sites, which boxed the caller's `char *` with
    # `mojo_box_from_str` and passed the BOX as the `char *` -- so the
    # callee's own `_elem_name(...)` boxed the box again and read the tag byte
    # (\x01) as the type text (an empty cast `()v` and a type-less temp, in
    # the generic-dispatch loop's retype init: funcs_04 and ~11 more).
    src_type = _elem_name(src_type)
    st = src_type
    # Explicit emptiness test, not `x or 'int64_t'`.
    if st == '':
        st = 'int64_t'
    src = _as_str(src)
    if gimple_ctypes.TypeLattice.is_double(st):
        box_t = gen._call_expr('int64_t', 'mojo_box_from_double',
                               [('double', src)])
        gen._copy(dst64, box_t)
        return
    if gimple_ctypes.TypeLattice.is_float(st):
        dbl_t = gen._cast('double', src)
        box_t = gen._call_expr('int64_t', 'mojo_box_from_double',
                               [('double', dbl_t)])
        gen._copy(dst64, box_t)
        return
    if gimple_ctypes.TypeLattice.is_word(st):
        gen._copy(dst64, src)
        return
    cast_t = gen._cast('int64_t', src)
    gen._copy(dst64, cast_t)


def _fl_retype_if_moved(gen, name: str, dst_type: str, pre_cn: dict, pre_ct: dict) -> None:
    """If the loop declarations moved `name` onto a fresh C spelling, initialize it
    from the pre-loop one (`_emit_retype_init`). The old and new spellings are read
    into typed `str` locals from two parallel dicts, so the `!=` is a text compare
    in the compiled compiler too."""
    _old: str = _as_str(pre_cn[name])
    _oldt: str = _as_str(pre_ct[name])
    _new: str = _as_str(gen._cname(name))
    if _new != _old:
        _emit_retype_init(gen, _new, dst_type, _old, _oldt)


def _emit_retype_init(gen, dst: str, dst_type: str, src: str, src_type: str) -> None:
    """`dst = <src converted>` for a loop target whose declaration retyped it
    (force-minting a fresh `_shadowN_<name>` C variable): initialize the new
    variable from the OLD variable's current value, so an empty loop --
    which never stores through the new spelling -- leaves the pre-loop
    binding readable under the new one instead of uninitialized contents.
    Conversions the C types cannot spell (an integer word into a pointer
    slot and the like) are skipped: that shape's defined value does not
    exist in the slot's type, and skipping keeps the previous behavior
    (read the never-initialized shadow) rather than minting a deterministic
    wild pointer -- measured `rest = 5; for a, *rest in <empty list of
    tuples>: ...; print(rest)`: casting the 5 into the MojoList* slot
    crashed in mojo_list_len where the uninitialized shadow had printed
    `[]`. An int64_t word is NOT a pointer source here: this compiler also
    stores plain integers in int64_t, and the two are indistinguishable by
    type alone."""
    # Rebind both `*_type` parameters (see `_emit_word_copy`).
    dst_type = _elem_name(dst_type)
    src_type = _elem_name(src_type)
    dt = dst_type
    if dt == '':
        dt = 'int64_t'
    st = src_type
    if st == '':
        st = 'int64_t'
    dst = _as_str(dst)
    src = _as_str(src)
    if dt == st:
        gen._copy(dst, src)
        return
    if gimple_ctypes.TypeLattice.is_word(dt):
        _emit_word_copy(gen, dst, src, st)
        return
    if (gimple_ctypes.TypeLattice.is_double(dt)
            or gimple_ctypes.TypeLattice.is_float(dt)):
        if (gimple_ctypes.TypeLattice.is_double(st)
                or gimple_ctypes.TypeLattice.is_float(st)
                or gimple_ctypes.TypeLattice.is_word(st)
                or gimple_ctypes.TypeLattice.is_int(st)):
            gen._safe_coerce_emit(st, dt, src, dst)
        return
    if (gimple_ctypes.TypeLattice.ends_in_star(st)
            or gimple_ctypes.TypeLattice.is_cstr(st)):
        cast_t = gen._cast(dt, src)
        gen._copy(dst, cast_t)


def _emit_canon_copies(gen, canon_names: list[str], canon_temps: list[str], ran_len) -> None:
    """Copy every finished dispatch arm's loop-target leaves into their
    canonical post-loop words (`canon_names[i]` -> `canon_temps[i]`), but only
    when that arm's loop ran at least once (`ran_len` is its cached iteration
    count): an empty arm binds nothing, so each canonical word keeps the
    value it was initialized with -- the pre-loop binding when the leaf had
    one, the defined 0 word when it did not (see the canonical-word block
    in `_gen_for_iter`).

    Two parallel lists, indexed, and not a `{leaf: temp}` dict walked with
    `for var, canon in canons.items()`: compiled, that tuple-unpack target
    boxes both slots, so `gen._cname(var)` looked up a box and every arm's
    copy was dropped (the post-loop `if len != 0 { canon = v }` block of the
    generic-dispatch loop was missing from the self-hosted output)."""
    if len(canon_names) == 0 or ran_len is None:
        return
    for _ci in range(len(canon_names)):
        var = _as_str(canon_names[_ci])
        canon = _as_str(canon_temps[_ci])
        arm_cname = _as_str(gen._cname(var))
        if arm_cname == canon:
            continue
        arm_type = _var_spelling(gen, var, 'int64_t')
        bb_copy = gen._new_bb()
        bb_skip = gen._new_bb()
        bb_done = gen._new_bb()
        zero_t = gen._new_val('int64_t', '0')
        nz_t = gen._cmp(_as_str(ran_len), '!=', zero_t)
        gen._cond_goto(nz_t, bb_copy, bb_skip)
        gen._emit_label(bb_copy)
        _emit_word_copy(gen, canon, arm_cname, arm_type)
        gen._goto(bb_done)
        gen._emit_label(bb_skip)
        gen._goto(bb_done)
        gen._emit_label(bb_done)


def _gen_for_iter(gen, node: gimple_ctypes.ForStmt):
    # `for m in <compile-time-known-pattern>.finditer(text):` — see
    # regex_compile.py / BACKLOG-CODEGEN.md §4f. Checked structurally,
    # BEFORE the generic lower_expr(node.iterable) below (which has no
    # case for .finditer() and would otherwise route to the
    # unsupported-iterable fallback). Wrapped in try/except: this is new,
    # narrowly-tested machinery — any failure to compile the pattern or
    # emit the loop falls back to the pre-existing safe behavior rather
    # than breaking a build that doesn't even care about this loop's
    # correctness (e.g. compiling this file as an IMPORTED module for an
    # unrelated program).
    it = node.iterable
    if (isinstance(it, gimple_ctypes.CallExpr) and isinstance(it.func, gimple_ctypes.MemberExpr)
            and it.func.member == 'finditer' and isinstance(it.func.obj, gimple_ctypes.IdentExpr)
            and it.func.obj.name in gen._regex_patterns and len(it.args) == 1):
        # Transactional: roll back any partially-emitted lines/decls if
        # the attempt fails partway, so the fallback path below starts
        # from clean state instead of leaving stray/inconsistent C.
        body_mark, decls_mark = len(gen.body_lines), len(gen.decls)
        try:
            gen._gen_for_regex_iter(node, gen._regex_patterns[it.func.obj.name])
            return
        except Exception as e:
            del gen.body_lines[body_mark:]
            del gen.decls[decls_mark:]
            gimple_ctypes._debug_note('regex finditer lowering failed, falling back', e)

    # `for x in <known-pattern>.findall(text):` — see
    # _gen_for_findall_loop below. Same transactional shape as the finditer
    # case above: a lowering that cannot prove a shape supported rolls back
    # completely and leaves the pre-existing refusal in place, which is
    # loud, rather than half-emitting a loop that computes something else.
    if (isinstance(it, gimple_ctypes.CallExpr) and isinstance(it.func, gimple_ctypes.MemberExpr)
            and it.func.member == 'findall'):
        body_mark, decls_mark = len(gen.body_lines), len(gen.decls)
        try:
            _gen_for_findall_loop(gen, node)
            return
        except Exception as e:
            del gen.body_lines[body_mark:]
            del gen.decls[decls_mark:]
            gimple_ctypes._debug_note('regex findall lowering failed, falling back', e)

    # `for a, b in materialize[LIST_CONST]():` — `materialize[T,//,value:T]
    # (out result: T)` (std.builtin.value) just hands back its bracket
    # VALUE param unchanged; LIST_CONST here is a `comptime NAME = [T(...),
    # ...]` whose elements are ordinary constructor-call literals (a
    # Tuple(...) call isn't scalar-foldable, so it never reaches
    # self._comptime_vals — see _gen_stmt_ComptimeVarStmt). Rather than try
    # to give `materialize` a real runtime elaboration (it has no concrete
    # struct/function body to instantiate — its ENTIRE job is being a
    # comptime-to-runtime identity), UNROLL the loop over the literal
    # elements directly: each iteration's loop var(s) are assigned straight
    # from that element's own literal sub-expressions, so `number`/
    # `number_as_str` end up correctly typed (Float64/char*) instead of
    # falling through to the boxed dict/list runtime-dispatch fallback,
    # which can only ever produce one ambiguous type for both. Real, in
    # stdlib's own test_atof.mojo (`for number, number_as_str in
    # materialize[numbers_to_test]():`).
    if (isinstance(it, gimple_ctypes.CallExpr) and not it.args
            and isinstance(it.func, gimple_ctypes.SubscriptExpr)
            and isinstance(it.func.obj, gimple_ctypes.IdentExpr) and it.func.obj.name == 'materialize'
            and isinstance(it.func.index, gimple_ctypes.IdentExpr)
            and it.func.index.name in gen._comptime_list_asts):
        list_ast = gen._comptime_list_asts[it.func.index.name]
        var0 = node.target
        if for_target_is_tuple(var0):
            tgt_names = target_slots(var0[1:-1].strip())
        else:
            tgt_names = for_target_names(var0)
        for el in list_ast.elements:
            el_args = el.args if isinstance(el, gimple_ctypes.CallExpr) else [el]
            if len(el_args) < len(tgt_names):
                continue
            for i, vn in enumerate(tgt_names):
                at, av = gen.lower_expr(el_args[i])
                gen._declare_var(vn, at)
                cvn = gen._cname(vn)
                if _var_spelling(gen, vn, at) == at:
                    gen._copy(f"{cvn}", av)
                else:
                    gen._safe_coerce_emit(at, _elem_name(gen.var_types[vn]), av, cvn)
            _bscope = ginf._open_block_scope(gen)
            for s in node.body:
                gen.gen_stmt(s)
            ginf._close_block_scope(gen, _bscope)
        return

    var = node.target
    # NOTE: `node.target` is ALWAYS a plain Python str (see
    # _parse_unpack_target in fire_compiler.py and _gen_for_regex_iter's
    # identical fix) — the old `if isinstance(node.target, str) else
    # node.target.name` split existed only because the field is typed
    # `object`/boxed int64_t in struct_field_types, so in the COMPILED
    # binary the isinstance fell to the always-false mojo_isinstance stub
    # and `node.target.name` wrongly dispatched on the raw string bytes
    # (a hard segfault). The parser contract guarantees the string form.
    # `for f in dataclasses.fields(x): ... f.name ...` — _lower_method_call
    # (see there) already turns dataclasses.fields(x) into a real
    # MojoList* of field-name strings, so this flows through the normal
    # MojoList* loop below with no special lowering of its own. The only
    # thing that needs tracking here is that `f` in the loop body IS the
    # name itself (a plain char*), not a real dataclasses.Field object —
    # `_lower_MemberExpr`'s `.name` special-case (see there) checks this
    # set to make `f.name` resolve to `f`.
    is_dataclass_fields_loop = (
        isinstance(it, gimple_ctypes.CallExpr) and isinstance(it.func, gimple_ctypes.MemberExpr)
        and gimple_ctypes._is_dataclasses_module_ref(it.func.obj)
        and it.func.member == 'fields')
    if is_dataclass_fields_loop:
        gen._dataclass_fields_vars.add(var)

    # `for x in it:` where `it` is a resumable list-iterator local (bound by
    # `it = iter(<list>)`, tracked in `_list_iter_cursor`) — continue from the
    # shared cursor (which `next(it)` may already have advanced) and leave it
    # exhausted afterward, real Python single-pass iterator semantics. Must
    # run BEFORE the generic lower_expr(node.iterable) below, which would
    # treat `it` as a plain MojoList* and restart the scan from element 0.
    if (isinstance(it, gimple_ctypes.IdentExpr)
            and itc.has_cursor(gen, gen._cname(it.name))
            and isinstance(var, str) and not for_target_is_tuple(var)
            and not getattr(node, 'else_body', None)):
        _gen_for_iter_cursor(gen, node, var)
        return

    # A loop over a provably Dict[Int, V] name (`for k in d`, `d.keys()`,
    # `d.items()`) gets its keys back as integers; see _int_dict_loop_source.
    _int_mode, _int_recv = _int_dict_loop_source(gen, it)
    try:
        if _int_mode == 'items':
            it_type, it_val = _lower_int_dict_items(gen, _int_recv)
        elif _int_mode:
            it_type, it_val = gen.lower_expr(_int_recv)
        elif (isinstance(it, gimple_ctypes.CallExpr) and isinstance(it.func, gimple_ctypes.IdentExpr)
                and it.func.name in gen.var_types and it.func.name not in gen.func_return_types
                and (gimple_ctypes.TypeLattice.is_word_or_cstr(gimple_ctypes._var_of(gen, it.func.name)) or gimple_ctypes.TypeLattice.is_voidp(gimple_ctypes._var_of(gen, it.func.name)))):
            # `for x in f(args):` where `f` is a callable VARIABLE or PARAMETER (`for check in
            # checks: for d, e in check(a):`). The callee may be a compiled GENERATOR, whose
            # call yields a live handle only when dispatched by `mojo_dyn_call` (a plain
            # fnptr call returns it un-noted); the runtime's view of the result
            # (`mojo_iter_word`: a list, or a noted handle drained to one) is what is iterated.
            # This shape reached `mojo_unsupported_iter`: a diagnostic, and a body that ran
            # zero times.
            _cf_t, _cf_v = gen.lower_expr(it.func)
            _cr_t, _cr_v = ggc._lower_fnptr_spread_call(gen, _cf_t, _cf_v, it)
            it_val = gen._call_expr('MojoList *', 'mojo_iter_word',
                                    [('int64_t', gen._to_int64(_cr_t, _cr_v))])
            it_type = 'MojoList *'
            # What the callee yielded carries its own per-slot kinds (a string, a None, a
            # float beside an int), which only a boxed read recovers.
            gen._word_mark_slot_kinds(it_val)
        else:
            it_type, it_val = gen.lower_expr(node.iterable)
    except Exception:
        if is_dataclass_fields_loop:
            gen._dataclass_fields_vars.discard(var)
        raise
    ggc._refuse_namedtuple_tuple_use(gen, it_type, 'iterating over')

    # `for x in <fresh container>:` (a display, a comprehension, a slice, a
    # `.split()`/`.keys()` result): nothing else can reference the iterable, so
    # it is freed when the loop statement ends. Claimed HERE, before any code
    # below emits a call on it.
    gen._claim_loop_iterable_temp(_int_recv if _int_mode == 'keys' else node.iterable, it_val, it_type, var)

    # Check if this is an int64_t-stored pointer (from method call returning pointer)
    it_type = gen._get_actual_type(it_type, it_val)

    # `for x in it:` where `it = iter(<list>)` was bound to a runtime list-iterator
    # WORD because it is handed to another function (see itcursor): the loop takes
    # whatever the callee left, and the iterator is exhausted afterwards.
    if (isinstance(it, gimple_ctypes.IdentExpr) and gimple_ctypes.TypeLattice.is_word(it_type)
            and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, it.name))
            and itc.name_is_escaping_iter(gen._cur_func_body, it.name)):
        it_val = gen._call_expr('MojoList *', 'mojo_iter_word', [('int64_t', it_val)])
        it_type = 'MojoList *'

    # `for it in <str param>:` inside a generator body: the parameter crosses
    # the stack-switch ABI as an untyped int64_t slot, but `_static_env` proved
    # it is a string. Treat the boxed value as a `char *` and iterate it as a
    # C string rather than falling through to the runtime container dispatch
    # (which has no string arm and would run zero times).
    _str_params = getattr(gen, '_coro_str_params', {}).get(
        getattr(gen, 'current_func_name', None), ())
    if (isinstance(it, gimple_ctypes.IdentExpr)
            and it.name in _str_params
            and gimple_ctypes.TypeLattice.is_int_word_or_voidp(it_type)):
        _it64 = gen._to_int64(it_type, it_val)
        _strp = gen._coerce_to_type('int64_t', 'char *', _it64)
        gen._gen_for_cstr(var, _strp, node.body)
        return

    # `for c in <bytes-subclass instance>:` iterates its backing MojoBytes
    # payload (each `c` an int 0-255). See COMPILE_FAIL_zipfile___init__.md.
    if gen._bytes_subclass_of(it_type):
        it_val = gen._new_val('MojoBytes *', f"{it_val}->_data")
        it_type = 'MojoBytes *'

    # Self-shadowing loop target: `for tail in tail:` — the loop's OWN
    # target variable has the same name as the list/dict/etc it iterates.
    # Only possible when the iterable is a bare IdentExpr whose lowered
    # value IS the raw variable name with no copy (`_lower_IdentExpr`'s
    # plain-read case: `cname = self._c_names.get(name, name)` — a
    # computed/literal iterable expression can't collide this way).
    # Without special-casing this, two things break together:
    #   1. `_gen_for_list`/etc reuse the SAME C identifier for both the
    #      iterable's own list-pointer value and the loop's per-iteration
    #      element — every `mojo_list_len`/`mojo_list_get_int` call after
    #      the 1st iteration reads back an already-overwritten value.
    #   2. `_declare_var`'s deliberate first-decl-wins guard (protects
    #      the common "same loop-var name reused across separate sibling
    #      loops" case) leaves the loop target's C variable declared
    #      under the ITERABLE's stale type for the rest of the loop body.
    # Fix: snapshot the iterable's value into a fresh, stable temp BEFORE
    # the loop starts (decouples the list-pointer reads from whatever the
    # loop target's C variable gets overwritten with), and force a fresh,
    # non-colliding C declaration for the loop target (see
    # `_declare_var(force=True)`).
    target_names = for_target_names(var)
    shadow_name = None
    if (isinstance(it, gimple_ctypes.IdentExpr) and it.name in target_names
            and it_val == gen._c_names.get(it.name, it.name)):
        shadow_name = it.name
        orig_name = it.name
        # Snapshot using the C name's ACTUAL declared type (which may be
        # 'int64_t' if the container is boxed-pointer-stored — e.g. it
        # came out of a method call earlier), not the semantic `it_type`
        # ('MojoList *' etc). Every `_gen_for_*` below already knows how
        # to cast an int64_t-boxed pointer back to the real container
        # type at the point of use (`if it_val in self.var_types and
        # self.var_types[it_val] == 'int64_t': ... cast ...`); assigning
        # straight into a same-typed temp here keeps that existing
        # boxed-pointer path working unchanged, and avoids emitting an
        # invalid pointer-from-integer assignment with no cast.
        snapshot_ctype = _var_spelling(gen, orig_name, it_type)
        it_val = gen._new_val(snapshot_ctype, it_val)
        # Carry over container metadata (element type, boxed-pointer
        # actual type, dict value type, nested-list element type) from
        # the original name to the fresh snapshot temp, so downstream
        # `_elem_of`/`_get_actual_type`/etc lookups (keyed by C
        # value/name) still resolve correctly for the snapshot.
        for _meta in (gen._elem_types, gen._actual_types,
                      gen._dict_val_types, gen._nested_elem_types):
            if orig_name in _meta:
                _meta[it_val] = _meta[orig_name]

    try:
        if gimple_ctypes.TypeLattice.is_list(it_type):
            gen._gen_for_list(var, it_val, node.body, shadow_name=shadow_name)
        elif gimple_ctypes.TypeLattice.is_str(it_type):
            gen._gen_for_str(var, it_val, node.body, shadow_name=shadow_name)
        elif gimple_ctypes.TypeLattice.is_cstr(it_type):
            gen._gen_for_cstr(var, it_val, node.body)
        elif gimple_ctypes.TypeLattice.is_bytes(it_type):
            gen._gen_for_bytes(var, it_val, node.body)
        elif gimple_ctypes.TypeLattice.is_memoryview(it_type):
            gen._gen_for_memoryview(var, it_val, node.body)
        elif gimple_ctypes.TypeLattice.is_dict(it_type):
            # A bare `for k in d` binds whatever the dict's keys ARE, decided
            # by the same KEY-DOMAIN table `d.keys()` uses (`_dict_loop_key_domain`):
            #   int    the provable integer domain — the existing integer
            #          iterator, no key list;
            #   str    the text iterator, exactly as it has always been;
            #   mixed  only the runtime knows, so iterate the keys() view
            #          (`_lower_dict_iter_key_view`) — the only shape that
            #          used to disagree with `d.keys()`.
            # A TUPLE target over a mixed dict keeps the text ITERATOR (the
            # keys()-view arm below binds whole key objects, which cannot
            # unpack), but `_gen_for_dict`'s starless arm then asks each
            # slot's key OBJECT at runtime (`mixed_keys`): a tuple key
            # unpacks its elements, a str key its characters, and an int
            # key is CPython's TypeError. '' (a dict no tracked name
            # describes — a literal, a call result, a field read) is the
            # same runtime question, so it takes the same arm; a provably
            # str or int domain keeps its existing lowering untouched.
            _kdom = ginf.dict_loop_key_domain(gen, it)
            # `''` (a dict no tracked name describes) is a runtime domain too:
            # only the keys view keeps each key's own kind for a non-tuple
            # target. The text iterator would bind an int key as its decimal
            # string, so `k // 2` / `k * 2` on it were silently wrong.
            _runtime_domain = _kdom in (ginf._DICT_KEY_MIXED_MARKER, '')
            if _runtime_domain and not for_target_is_tuple(var):
                it_type, it_val = _lower_dict_iter_key_view(gen, it_val)
                gen._gen_for_list(var, it_val, node.body, shadow_name=shadow_name,
                                  proven_real=True)
            else:
                gen._gen_for_dict(var, it_val, node.body, shadow_name=shadow_name,
                                  int_keys=(bool(_int_mode)
                                            or _kdom == ginf._DICT_KEY_INT_MARKER),
                                  mixed_keys=(_kdom == ginf._DICT_KEY_MIXED_MARKER
                                              or _kdom == ''))
        elif gimple_ctypes.TypeLattice.is_set(it_type):
            if for_target_is_tuple(var):
                _rows = ginf.lower_set_rows_view(gen, it_val)
                ginf.claim_fresh_temp(gen, _rows, 'MojoList *')
                gen._gen_for_list(var, _rows, node.body, shadow_name=shadow_name,
                                  proven_real=True)
            else:
                gen._gen_for_set(var, it_val, node.body, shadow_name=shadow_name)
        elif gimple_ctypes.TypeLattice.is_generator(it_type):
            # Milestone B: `for x in <supported generator call>():` —
            # checked before the generic user-struct __iter__ protocol
            # branch below (which would otherwise treat MojoGenerator*
            # like any other pointer-shaped struct type and look for a
            # nonexistent MojoGenerator___has_next__/__next__).
            api = gen._generator_var_api.get(it_val)
            if api is not None:
                # `async for x in gen():` in an ORDINARY (never-suspended)
                # function -- the one place an async generator can be
                # consumed by a consumer with no yield channel of its own,
                # so it is also the one place `_gen_for_generator_iter`'s
                # resume/value pair below is not automatically right: this
                # coroutine's channel carries a wait-descriptor (is_wd=1)
                # for every parking `await` and a real value (is_wd=0) for
                # every `yield`, and an ordinary C function has no `__c` to
                # forward a descriptor on. Binding it as the loop variable
                # is real silent garbage, not merely a wrong answer to the
                # loop count -- measured, a generator awaiting
                # `asyncio.sleep(0)` printed a heap ADDRESS instead of its
                # yield value. So drive it only when the coroutine is
                # proven never to produce a descriptor, and refuse it
                # otherwise. The analysis is coro.py's
                # `_compute_no_wd_forward` fixpoint, carried on the api as
                # `no_wd_forward`; `_cpp_async_for_stmt` refuses the same
                # consumer shape for the C++ backend on unrelated grounds
                # (`async for` is only legal inside an async body), so
                # this is the stackswitch path's matching honest refusal,
                # not a new restriction.
                #
                # Deliberately NOT gated on `node.is_async`: a plain
                # `for x in gen()` over an async generator is a TypeError in
                # CPython, so there is no correct behaviour to preserve
                # here -- only the silent-garbage one to remove. A clean
                # async generator keeps its existing lowering on that
                # spelling.
                if api.get('is_async_gen') and not api.get('no_wd_forward'):
                    raise RuntimeError(
                        "cannot compile module: `async for` over async "
                        f"generator {api.get('base') or it_val!r} in an "
                        "ordinary function — that generator's body can "
                        "suspend (it has an `await` that may park), so its "
                        "yield channel carries a wait-descriptor the "
                        "enclosing function has no channel of its own to "
                        "forward; drive it from an `async def` body "
                        "(`await asyncio.run(...)`) instead")
                # Only auto-destroy the coroutine when this `for` loop's
                # iterable expression IS the generator construction call
                # itself (`for x in counter(3):`) — that value has no
                # other reference anywhere, so destroying it right after
                # the loop is the only chance to ever free it, exactly
                # matching Milestone B's original (pre-first-class-value)
                # behavior. When the iterable is instead a plain variable
                # reference (`g = counter(3); for x in g:` — the first-
                # class-value case this step adds), the SAME variable may
                # be read again later (another `for`/`next()`, or simply
                # falling out of scope naturally) — auto-destroying here
                # made a second consumption attempt a real use-after-free
                # (confirmed via a real compiled repro: a second `for x in
                # g:` after the first fully drained it crashed with SIGBUS,
                # not merely "0 iterations" like real Python's exhausted-
                # iterator semantics). Skipping the destroy for this shape
                # trades a coroutine-frame leak (no destructor call ever
                # runs for a named generator variable) for correctness —
                # strictly better than a crash, and a known, documented
                # follow-up (proper lifetime/ownership tracking for a
                # first-class MojoGenerator* is future work, not solved
                # here). See bugs/CODEGEN_compiled_generator_not_first_
                # class_value.md.
                destroy_after = isinstance(node.iterable, gimple_ctypes.CallExpr)
                gen._gen_for_generator_iter(var, it_val, api, node.body,
                                              destroy_after=destroy_after,
                                              shadow_name=shadow_name)
            else:
                # The API is unknown static-side (the handle escaped another
                # function through a plain call): drive the handle at run
                # time. See _gen_for_unknown_generator.
                gimple_ctypes._debug_note(
                    'for loop over MojoGenerator* with no known API: driving '
                    'the handle at run time', it_val)
                _gen_for_unknown_generator(gen, var, it_val, node.body,
                                           node=node, shadow_name=shadow_name)
        elif ((gimple_ctypes.TypeLattice.ends_in_star(it_type) and not gimple_ctypes.TypeLattice.is_voidp(it_type))
              or gimple_ctypes.TypeLattice.ends_with_star(it_type)):
            # User-defined struct: try __iter__ / __has_next__ / __next__ protocol
            #
            # `void *` is EXCLUDED, and that exclusion is load-bearing.
            # `'void *'.endswith(' *')` is true, so before it the arm took
            # every untyped pointer-shaped value — including the plain
            # `void *` that `_lower_builtin_reversed`'s unrecognized-type
            # fallthrough (and a comprehension result, and several builtin
            # stubs) produce — and looked for a `void___has_next__` that
            # cannot exist, then REFUSED. That made the boxed runtime
            # dispatch below, whose own `is_int_word_or_voidp(it_type)` test
            # names `void *` explicitly, unreachable for
            # `void *` — the two arms contradicted each other and the
            # narrower one won. `for x in reversed(seq)` therefore ran zero
            # times with a `mojo_unsupported_iter` naming `void *`, which is
            # the exact silent-no-op this site exists to prevent.
            #
            # A user-defined struct is never spelled `void *` in this
            # codegen (every emitted struct has its own `Foo *` typedef), so
            # excluding it costs the struct-protocol branch nothing.
            base = gimple_exprtypes._struct_name_of(it_type)
            has_next = f"{base}___has_next__"
            nxt      = f"{base}___next__"
            # A container whose iterator is a SEPARATE struct (LinkedList:
            # `_LinkedListIter`/`_LinkedListIterOwned`, reached only through
            # overloaded `__iter__`s) has neither method on the container
            # itself, so the two name checks below miss it and the loop was
            # dropped with `mojo_unsupported_iter` although every piece --
            # both `__iter__` bodies, the iterator's `__next__`, its raise
            # protocol -- was compiled into the TU. The signature table is
            # the record that an `__iter__` exists at all (bare or
            # overloaded); `_gen_for_struct_iter` resolves it and still
            # refuses loudly when the resolved iterator has no
            # `__next__`/`__has_next__`, so routing on it here invents no
            # loop the driver cannot drive.
            _has_iter_sms = _gll_sms_key(base, '__iter__') in (
                getattr(gen, '_struct_method_signatures', {}) or {})
            # A builtin-`dict` subclass instance with no iterator-protocol
            # override: `for k in d` iterates the hidden `_data` backing
            # store's keys, exactly like a plain dict. A subclass defining
            # its own `__iter__`/`__next__` keeps the protocol path above.
            if (gen._dict_subclass_of(it_type)
                    and has_next not in gen.func_return_types
                    and nxt not in gen.func_return_types
                    and f"{base}___iter__" not in gen.func_return_types):
                _dsub_dp = gen._new_val('MojoDict *', f"{it_val}->_data")
                # Same KEY-DOMAIN logic as the plain-dict branch above: a
                # mixed/unknown domain (which includes bool keys) must iterate
                # the keys() view so each key keeps its runtime kind, not the
                # text path that loses boolness. The domain is recorded under
                # the instance name (it.name) by the subclass store arm.
                _kdom = ginf.dict_loop_key_domain(gen, it)
                _runtime_domain = _kdom in (ginf._DICT_KEY_MIXED_MARKER, '')
                if _runtime_domain and not for_target_is_tuple(var):
                    it_type, it_val = _lower_dict_iter_key_view(gen, _dsub_dp)
                    gen._gen_for_list(var, it_val, node.body, shadow_name=shadow_name,
                                      proven_real=True)
                else:
                    gen._gen_for_dict(var, _dsub_dp, node.body, shadow_name=shadow_name,
                                      int_keys=(bool(_int_mode)
                                                or _kdom == ginf._DICT_KEY_INT_MARKER),
                                      mixed_keys=(_kdom == ginf._DICT_KEY_MIXED_MARKER
                                                  or _kdom == ''))
            elif (gen._list_subclass_of(it_type)
                    and has_next not in gen.func_return_types
                    and nxt not in gen.func_return_types
                    and f"{base}___iter__" not in gen.func_return_types):
                # A builtin-`list` subclass instance with no iterator-protocol
                # override: `for x in b` iterates the backing `_data`
                # MojoList's elements, exactly like a plain list. The element
                # kind is a runtime fact (the `_data` temp is unrecorded, so
                # `_gen_for_list` reads each slot boxed). A subclass defining
                # its own `__iter__`/`__next__` keeps the protocol path below.
                _lsub_lp = gen._new_val('MojoList *', f"{it_val}->_data")
                gen._gen_for_list(var, _lsub_lp, node.body, shadow_name=shadow_name)
            elif (has_next in gen.func_return_types
                    or nxt in gen.func_return_types or _has_iter_sms):
                gen._gen_for_struct_iter(var, it_type, it_val, node.body,
                                         shadow_name=shadow_name, node=node)
            else:
                gimple_ctypes._debug_note(
                    'for loop dropped (no iterator protocol)',
                    f"{it_type} fn={getattr(gen, 'current_func_name', '?')}")
                gen._emit_unsupported_iter(it_type, node)
        else:
            # A boxed int64_t iterable whose real container type wasn't
            # statically tracked — e.g. `for fname in pat.fields:` in
            # ast_rewriter.py, where `pat` is a boxed pattern Node and
            # `.fields` is a MojoDict* read via the A5 boxed-member
            # dispatch into an int64_t. The old behavior dropped the loop
            # entirely (mojo_unsupported_iter, body runs zero times), so
            # the compiled binary's ast_rewriter silently produced no
            # discriminators and NO file could compile. The runtime
            # registries distinguish a real dict/list, so branch to the
            # right iterator instead.
            #
            # NOTE (known residual): this compiles loop bodies that were
            # previously dropped, exposing the `item.key`/`item.value`
            # pair-accessor gap (counter/interval/_unicode/string_slice
            # stdlib modules regress) — see A5-BUG.md. Keep this patch in
            # the tree as the starting point for resolving the frontier.
            # POSITIVE EVIDENCE the boxed handle is a LIST, and the element
            # type to read it with: skip the runtime dict-or-list dispatch
            # entirely. `_boxed_list_ptr` owns that rule and its rationale;
            # this is one of its two callers.
            #
            # This is what closes the GENERATOR's version of the shape: a
            # generator's params cross as untyped `int64_t` slots, so
            # `def rows(data): for r in data: yield r` called
            # `rows([1.5, 2.5])` had no element type here at all, the dict arm
            # won the shared `r`, and the `double` yield slot could not be fed
            # from a `char *` (a hard `gcc -fgimple` "pointer value used where a
            # floating-point was expected"). The element ctype reaches
            # `_elem_types` via `_mojo_coro_param_elem_kinds` ->
            # `_param_elem_types` -> `gen_func`. See
            # CODEGEN_coro_yield_kind_unresolved_callsite.
            _lp_known = _boxed_list_ptr(gen, it_type, it_val)
            if (isinstance(node.iterable, gimple_ctypes.IdentExpr)
                    and _as_str(node.iterable.name) in getattr(gen, '_gen_handle_word_locals', ())):
                # also bound to a generator handle: the list evidence is one binding's
                _lp_known = None
            if (_lp_known is not None
                    and gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._elem_type_of(gen, _lp_known))
                    and gimple_ctypes.TypeLattice.is_int_word_or_voidp(it_type)
                    and not _loop_var_used_as_object(node.body, var)):
                # A word with STRING-LIST evidence can still be an OPEN FILE
                # HANDLE at run time. `c_common/strutil.py`'s
                # `_iter_significant_lines(lines)` is the real shape: one
                # caller passes `infile.read().splitlines()` (a list of
                # strings, which is where the element evidence comes from) and
                # another passes the open file object itself. Reading the
                # FILE* as a MojoList gave a garbage length, so the body ran
                # zero times and `read_table` raised `bad header ''`.
                #
                # File lines are strings, so both arms share one `char *`
                # loop variable and one body lowering. `mojo_file_lines`
                # answers NULL for anything that is not a file this runtime
                # opened, which is the list arm.
                _flp = gen._call_expr('MojoList *', 'mojo_file_lines',
                                      [('int64_t', gen._to_int64(it_type, it_val))])
                _flp64 = gen._to_int64('MojoList *', _flp)
                _flpz = gen._new_val('int64_t', '0')
                _flp_null = gen._cmp(_flp64, '==', _flpz)
                # Push/free unconditionally (NULL is a no-op for both) so the
                # scope-exit cancel count is static, as every other loop temp's
                # is: a push emitted only in one arm would unbalance it.
                gen._rt_void('mojo_cleanup_push_list_strs', [_flp])
                ginf._scope_register(gen, _flp, 'mojo_list_free_owned_strs')
                _bb_file = gen._new_bb()
                _bb_list = gen._new_bb()
                _bb_done = gen._new_bb()
                gen._cond_goto(_flp_null, _bb_list, _bb_file)
                gen._emit_label(_bb_file)
                _elem_put(gen, _flp, 'char *')
                gen._gen_for_list(var, _flp, node.body,
                                  share_var_with_sibling_arm=True, proven_real=True)
                gen._goto(_bb_done)
                gen._emit_label(_bb_list)
                gen._gen_for_list(var, _lp_known, node.body,
                                  share_var_with_sibling_arm=True)
                gen._emit_label(_bb_done)
            elif _lp_known is not None:
                gen._gen_for_list(var, _lp_known, node.body)
            elif gimple_ctypes.TypeLattice.is_int_word_or_voidp(it_type):
                bb_dict = gen._new_bb(); bb_list = gen._new_bb()
                bb_not_dict = gen._new_bb(); bb_not_list = gen._new_bb()
                bb_set = gen._new_bb(); bb_not_set = gen._new_bb()
                bb_after = gen._new_bb()
                it64 = gen._to_int64(it_type, it_val)
                # ONE canonical post-loop word per target LEAF. Every arm
                # below lowers the body against ITS OWN loop-variable
                # spelling -- the shared arms keep the first declaration,
                # the generator-handle sub-arms are deliberately NOT shared
                # and each force-retypes the target to its element type,
                # minting a fresh `_shadowN_<target>` C identifier and
                # re-pointing `_c_names` at it (`_declare_var(force=True)`);
                # a tuple target's slots are declared (and retyped) per arm
                # the same way. Only one arm runs at run time, but EVERY arm
                # is lowered, so after the last arm `_c_names[target]`
                # names the LAST arm's variable and a post-loop consumer
                # reads a variable the arm that actually ran never assigned
                # (measured: `x = d["f"]; for x in v: pass; print(x)` over a
                # registered list printed the never-assigned `_shadow2_x`
                # -- garbage -- where CPython prints the last element; over
                # `[]` it must keep the pre-loop `False`; and `a = 99;
                # b = "pre"; for a, b in <empty>: ...; print(a, b)` printed
                # two garbage words from the never-run arms' slot shadows).
                # So: initialize ONE canonical int64_t word per leaf HERE,
                # before any arm is lowered, with the pre-loop binding (the
                # defined 0 word when the leaf had none -- an empty loop
                # leaves it, which is the compiled model's defined answer
                # where CPython raises UnboundLocalError on the read), copy
                # each arm's final leaves into them at that arm's exit
                # (guarded by the arm's cached length, `_emit_canon_copies`),
                # and re-point `_c_names` at them after `bb_after`. A
                # non-identifier leaf (a subscript/attribute target) binds
                # no plain variable a consumer could read by name, so it
                # gets no canonical word.
                # Two parallel lists (leaf name, canonical temp), not a dict
                # walked by `.items()` (see `_emit_canon_copies`). The leaves
                # come from `for_target_names(var)` with NO `isinstance(var,
                # str)` guard, as at the other `for_target_names(var)` sites
                # in this function: `var` is an untyped word compiled, where
                # that guard asked the runtime about a bare `char *` and got
                # False, so NO canonical word was ever minted and every
                # generic-dispatch loop lost its post-loop copy.
                _canon_names: list[str] = []
                _canon_temps: list[str] = []
                for _leaf in _target_leaf_names(var):
                    _ln = starred_slot_name(_as_str(_leaf))
                    if not _ln.isidentifier():
                        continue
                    _canon_dup = False
                    for _cn0 in _canon_names:
                        if _as_str(_cn0) == _ln:
                            _canon_dup = True
                    if _canon_dup:
                        continue
                    _canon = gen._new_temp('int64_t')
                    if _ln in gen.var_types:
                        _emit_word_copy(gen, _canon, gen._cname(_ln),
                                        _var_spelling(gen, _ln, 'int64_t'))
                    else:
                        gen._cast_into(_canon, 'int64_t', '0')
                    _canon_names.append(_ln)
                    _canon_temps.append(_canon)
                # A FILE OBJECT is a fourth iterable kind a word can be: a
                # `for line in <file>` in a generator body (the ABI passes
                # every param as an untyped word, and the scalar body model
                # keeps `with open(...) as f`'s alias a word too). Its lines
                # are strings, so the file arm shares the dict arm's `char *`
                # loop-variable declaration. `mojo_file_lines` returns NULL
                # for every non-file word, which falls through to the
                # dict/list/set registries below unchanged. See the
                # string-list-evidence arm above for the full rationale and
                # the `_iter_significant_lines` repro.
                if not _loop_var_used_as_object(node.body, var):
                    _flw = gen._call_expr('MojoList *', 'mojo_file_lines',
                                          [('int64_t', it64)])
                    _flw64 = gen._to_int64('MojoList *', _flw)
                    _flwz = gen._new_val('int64_t', '0')
                    _flw_null = gen._cmp(_flw64, '==', _flwz)
                    gen._rt_void('mojo_cleanup_push_list_strs', [_flw])
                    ginf._scope_register(gen, _flw, 'mojo_list_free_owned_strs')
                    bb_file = gen._new_bb(); bb_not_file = gen._new_bb()
                    gen._cond_goto(_flw_null, bb_not_file, bb_file)
                    gen._emit_label(bb_file)
                    _elem_put(gen, _flw, 'char *')
                    _fl_len = gen._gen_for_list(var, _flw, node.body,
                                      share_var_with_sibling_arm=True, proven_real=True)
                    _emit_canon_copies(gen, _canon_names, _canon_temps, _fl_len)
                    gen._goto(bb_after)
                    gen._emit_label(bb_not_file)
                isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', it64)])
                gen._cond_goto(isd, bb_dict, bb_not_dict)
                gen._emit_label(bb_not_dict)
                isl = gen._call_expr('int', 'mojo_is_registered_list', [('int64_t', it64)])
                gen._cond_goto(isl, bb_list, bb_not_list)
                gen._emit_label(bb_not_list)
                # A SET is the third container a word can be. Without this arm
                # `for m in getattr(ci, 'mut_names', None) or []:` over a
                # frozenset ran zero times in the compiled compiler, so a
                # closure call group never shared its `nonlocal` cells.
                iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', it64)])
                gen._cond_goto(iss, bb_set, bb_not_set)
                gen._emit_label(bb_not_set)
                # A non-zero scalar word below the pointer range is a
                # number, never a container: real Mojo raises `TypeError:
                # ... is not iterable` here (measured 2026-10-21 part 4,
                # further, test_python_object's `with assert_raises(): for
                # _ in not_iterable:` on `var not_iterable: PythonObject =
                # 3` — the old no-op let the block complete without
                # raising). 0 keeps the old no-op: a None/stub box
                # iterating zero times is the legitimate shape the A5
                # boxed-member flows rely on (an absent `pat.fields`),
                # and pointer-range boxes are the unregistered values the
                # registry checks above already answered "no" for.
                bb_raise = gen._new_bb(); bb_nonnum = gen._new_bb()
                bb_rngchk = gen._new_bb()
                # gcc -fgimple's raw-GIMPLE parser (see `_bool_and`'s
                # docstring): in a `__GIMPLE` function the comparison
                # target must be a `_Bool` temp, the operands same-TYPE
                # temps, and a cast is NOT a valid comparison operand
                # ("expected expression before '('"); the pointer-range
                # constant is a precomputed unparenthesized shift (a
                # parenthesized RHS is rejected too). Measured
                # 2026-10-21 part 4 integration: this pair broke 11
                # population files (e.g. test_builtin/test_tuple's
                # consume-elements loop) under the sweep's -fgimple gate.
                _it64v = gen._new_val('int64_t', it64)
                _z0 = gen._new_val('int64_t', '0')
                _zero_c = gen._cmp(_it64v, '==', _z0)
                _z32 = gen._binop('int64_t', '1LL', '<<', '32')
                _low_c = gen._cmp(_it64v, '<', _z32)
                gen._cond_goto(_zero_c, bb_nonnum, bb_rngchk)
                gen._emit_label(bb_rngchk)
                # A CLASS used directly as an iterable (`for k in SomeEnum:`):
                # a desugared plain-Enum class registers its member list as the
                # `__members__` class attribute (ast_rewriter._desugar_one_enum),
                # and an IMPORTED enum class reaches this loop as its type-tag
                # word — which is a SCALAR below the pointer range, so the raise
                # below would fire for every enum class. Route a registered class
                # tag to the ordinary value arm (`bb_nonnum`), whose
                # `mojo_iter_boxed_list` call now answers the member list; every
                # other small scalar still raises.
                bb_nocls = gen._new_bb()
                _cm = gen._call_expr('MojoList *', 'mojo_class_members',
                                     [('int64_t', it64)])
                _cm64 = gen._to_int64('MojoList *', _cm)
                _cmz = gen._new_val('int64_t', '0')
                _cm_null = gen._cmp(_cm64, '==', _cmz)
                gen._cond_goto(_low_c, bb_nocls, bb_nonnum)
                gen._emit_label(bb_nocls)
                gen._cond_goto(_cm_null, bb_raise, bb_nonnum)
                gen._emit_label(bb_raise)
                gen._emit_call(
                    'void', '', 'mojo_raise_type_error',
                    [('char *', gen._intern_string(
                        gimple_ctypes._c_escape("object is not iterable")))])
                gen._goto(bb_nonnum)
                gen._emit_label(bb_nonnum)
                # A pointer-range word no registry claims may still be a
                # GENERATOR HANDLE returned by a call through a function value
                # (`for v in make(3)(4)`, `mojo_dyn_call` records the handle):
                # drain it into the list its signature reads. Anything else
                # answers NULL and reaches `bb_nogen`: a zero word is a silent
                # no-op there, and a live word is a string/bytes object the
                # runtime dispatches (see the `bb_nogen` arm below).
                bb_gen = gen._new_bb(); bb_nogen = gen._new_bb()
                _gl = gen._call_expr('MojoList *', 'mojo_iter_gen_handle',
                                     [('int64_t', it64)])
                _gl64 = gen._to_int64('MojoList *', _gl)
                _gz = gen._new_val('int64_t', '0')
                _gnull = gen._cmp(_gl64, '==', _gz)
                gen._cond_goto(_gnull, bb_nogen, bb_gen)
                gen._emit_label(bb_nogen)
                # A ZERO word (an absent/stub box — the A5 boxed-member shape,
                # an absent `pat.fields`) iterates zero times and must stay a
                # SILENT no-op: it never reaches the dispatch below, whose
                # str check would raise on a NULL.
                _bb_nonzero = gen._new_bb()
                gen._cond_goto(_zero_c, bb_after, _bb_nonzero)
                gen._emit_label(_bb_nonzero)
                # A pointer-range word no registry above claims is a STRING or
                # a registered BYTES object — the runtime half of this very
                # dispatch (`mojo_iter_boxed_list`, the fail-closed sibling of
                # the `mojo_iter_word` arm in `_materialize_as_list`): a
                # string iterates its one-character strings, a registered bytes
                # its ints 0-255, and anything else that reaches here is
                # genuinely not iterable, so the runtime answers CPython's
                # `TypeError: ... is not iterable` (it longjmps out, so the
                # loop it would feed is unreachable — the branch still needs a
                # value, which the call supplies). Before this arm the word
                # fell into `_emit_unsupported_iter` — a stderr warning and a
                # body that ran zero times — so `for c in p:` over a word that
                # WAS a string silently skipped its body: the runtime half of
                # the per-file definer's unannotated-iterated-parameter shape
                # (the definer types such a parameter the kind-neutral word,
                # see infra_infer's last-resort arm, and the caller — the only
                # one who knows the kind — boxes whatever it passes).
                _il = gen._rt_call('MojoList *', 'mojo_iter_boxed_list',
                                   [it64])
                # The element kind is a RUNTIME fact (one-char strings for a
                # str, ints for a bytes), so the target is read boxed — and
                # the kinds mark is what makes `_gen_for_list`'s shared-arm
                # branch force the int64_t retyping (a fresh `_shadowN` C
                # variable when the sibling arms declared `var` `char *`):
                # without it the boxed read assigned a word into the
                # first-declared `char *` (a hard "makes pointer from
                # integer" under -fgimple).
                gen._word_mark_slot_kinds(_as_str(_il))
                _il_len = gen._gen_for_list(var, _il, node.body,
                                  share_var_with_sibling_arm=True, proven_real=True)
                _emit_canon_copies(gen, _canon_names, _canon_temps, _il_len)
                gen._goto(bb_after)
                # `for item in <x>.items():` — even when `x`'s type is
                # unknown (a boxed int64_t, e.g. Counter.items() returning
                # an un-elaborated generic _DictEntryIter), the SYNTAX
                # says this yields key/value PAIRS, not bare keys. Iterate
                # the dict's items list rather than _gen_for_dict's keys,
                # so a single loop var binds the whole pair and
                # `item.key`/`item.value` resolve (see
                # _dict_item_pair_vars). Without this the dict branch bound
                # `item` to a char* key and `-item.value` hit a GIMPLE
                # "wrong type argument to unary minus" / a build2 ICE —
                # A5-BUG.md §1's residual, which regressed counter/
                # interval/_unicode/string_slice.
                _it_is_items = (
                    isinstance(node.iterable, gimple_ctypes.CallExpr)
                    and isinstance(node.iterable.func, gimple_ctypes.MemberExpr)
                    and node.iterable.func.member == 'items'
                    and not node.iterable.args
                    and not for_target_is_tuple(var))
                # Both arms share ONE C variable, declared by the dict arm
                # (lowered first) as the `char *` its keys need -- so in the
                # list arm an ELEMENT is read through a `char *`, and every
                # `isinstance(st, <Struct>)` there folded to a static False
                # (the self-hosted compiler's re-export resolver,
                # `_find_symbol_home_module`, never saw an import). The name is
                # recorded as an unknown-kind word, which `_isinstance_one_type`
                # answers at run time whatever its C type. (Declaring the
                # shared variable `int64_t` instead was tried and corrupted
                # loops whose bodies rely on the `char *` key.) For a TUPLE
                # target the same first-decl-wins runs per slot: the dict arm
                # must declare the non-key slots the way the body's list stores
                # need them (int64_t), hence `split_key=False` below.
                if not for_target_is_tuple(var) and not _it_is_items:
                    gen._dyn_word_locals.add(_as_str(var))
                gen._emit_label(bb_dict)
                dp = gen._coerce_to_type('int64_t', 'MojoDict *', it64)
                if _it_is_items:
                    _pairs = gen._rt_call('MojoList *', 'mojo_dict_items', [dp])
                    # Value type is genuinely unknown here (the receiver
                    # never typed) — int64_t matches how mojo_dict_items
                    # boxes the value slot.
                    gen._dict_items_val_elems[_pairs] = 'int64_t'
                    # Same kinds-row rule as the typed `.items()` sites: the
                    # unpacked VALUE slot is read through the kind-aware
                    # accessor (a container pair reads raw either way).
                    gen._word_mark_slot_kinds(_as_str(_pairs))
                    _arm_len = gen._gen_for_list(var, _pairs, node.body, share_var_with_sibling_arm=True,
                                      proven_real=True)
                else:
                    # The arm's iteration count, read before the loop (the
                    # canonical-copy guard): the dict itself at the copy
                    # point may have been mutated by the body.
                    _arm_len = gen._rt_call('int64_t', 'mojo_dict_len', [dp])
                    gen._gen_for_dict(var, dp, node.body, split_key=False)
                _emit_canon_copies(gen, _canon_names, _canon_temps, _arm_len)
                gen._goto(bb_after)
                gen._emit_label(bb_list)
                lp = gen._coerce_to_type('int64_t', 'MojoList *', it64)
                if _it_is_items:
                    # An already-materialized items list: its elements are
                    # the same [key, value] pairs, with the same kinds-row
                    # rule on the value slot (the kind-aware accessor below
                    # reads a container pair raw).
                    gen._dict_items_val_elems[lp] = 'int64_t'
                    gen._word_mark_slot_kinds(_as_str(lp))
                elif not for_target_is_tuple(var):
                    # A SINGLE-name target over a word of unknown type: nothing
                    # says what the elements are, and `mojo_list_get_int`
                    # returns a double's raw bits, so read through the
                    # kind-aware accessor (the target is then tagged, see
                    # `_gen_for_list`, so int slots keep int arithmetic). A
                    # tuple target keeps its per-slot reads: marking it boxed
                    # retyped slots of `for a, b, c in self._table` loops.
                    gen._word_mark_slot_kinds(_as_str(lp))
                _lp_len = gen._gen_for_list(var, lp, node.body, share_var_with_sibling_arm=True,
                                  proven_real=True)
                _emit_canon_copies(gen, _canon_names, _canon_temps, _lp_len)
                gen._goto(bb_after)
                gen._emit_label(bb_set)
                _for_set_ptr = gen._coerce_to_type('int64_t', 'MojoSet *', it64)
                _set_lp = gen._call_expr('MojoList *', 'mojo_set_to_list',
                                         [('MojoSet *', _for_set_ptr)])
                _set_len = gen._gen_for_list(var, _set_lp, node.body, share_var_with_sibling_arm=True,
                                  proven_real=True)
                _emit_canon_copies(gen, _canon_names, _canon_temps, _set_len)
                gen._goto(bb_after)
                # The generator-handle arm is lowered LAST: the dict arm's
                # `char *` declaration of the shared loop variable must stay
                # the first one (first-decl-wins, see above), and a handle's
                # list is read by the same slot accessor as the other arms.
                gen._emit_label(bb_gen)
                # What a drained handle yields is uniform (the signature's one
                # value kind, recorded on the list), so ONE runtime kind probe
                # picks the arm whose loop variable has the right C type: a
                # string slot is a `char *`, anything else the int word. The body is lowered once per arm, which is the
                # price of keeping each element a plain typed value.
                _k0 = gen._call_expr('char', 'mojo_list_slot_kind',
                                     [('MojoList *', _gl), ('int64_t', gen._new_val('int64_t', '0'))])
                _kp = gen._new_val('char', "(char)'p'")
                _isp = gen._cmp(_k0, '==', _kp)
                bb_gp = gen._new_bb(); bb_gi = gen._new_bb()
                _arms = [(bb_gp, 'char *'), (bb_gi, 'int64_t')]
                if gen._has_double_generator:
                    # A signature whose value kind is `double` drains a list of
                    # doubles; reading it through the int arm printed the bit
                    # pattern (`for v in f(3, **kw): print(v)` gave
                    # 4612811918334230528). Only where the module has such a
                    # generator (see `_has_double_generator`).
                    _kd = gen._new_val('char', "(char)'d'")
                    _isd = gen._cmp(_k0, '==', _kd)
                    bb_gd = gen._new_bb(); bb_gnp = gen._new_bb()
                    gen._cond_goto(_isp, bb_gp, bb_gnp)
                    gen._emit_label(bb_gnp)
                    gen._cond_goto(_isd, bb_gd, bb_gi)
                    _arms.insert(1, (bb_gd, 'double'))
                else:
                    gen._cond_goto(_isp, bb_gp, bb_gi)
                for _bb, _et in _arms:
                    gen._emit_label(_bb)
                    _al = gen._new_val('MojoList *', _gl)
                    _elem_put(gen, _al, _et)
                    # NOT a sibling-sharing arm: each sub-arm lowers the body
                    # afresh and rebinds the loop variable to its own element
                    # type (a retype mints a fresh C variable), which is the
                    # only way a string and an int body can both be right.
                    # The retype is why the canonical copy exists: this
                    # sub-arm's store lands in its own `_shadowN_<target>`,
                    # so without the copy the post-loop consumer (re-pointed
                    # at `_canon_names` below) would never see a generator element.
                    _al_len = gen._gen_for_list(var, _al, node.body, proven_real=True)
                    _emit_canon_copies(gen, _canon_names, _canon_temps, _al_len)
                    gen._goto(bb_after)
                gen._emit_label(bb_after)
                for _cxi in range(len(_canon_names)):
                    _ln = _as_str(_canon_names[_cxi])
                    _canon = _as_str(_canon_temps[_cxi])
                    # ONE identifier per leaf for the post-loop target (see
                    # `_canon_names` above): every arm's final binding (or the
                    # pre-loop binding / defined 0 word on an empty loop) is
                    # in this word, marked unknown-kind exactly as the
                    # shared arms' variables were
                    # (`_gen_for_unknown_generator` precedent), so
                    # print/truthy/arithmetic ask the runtime for its kind.
                    gen._c_names[_ln] = _canon
                    _var_put(gen, _ln, 'int64_t')
                    gen._elem_types.pop(_ln, None)
                    gen._actual_types.pop(_ln, None)
                    gen._dyn_word_locals.add(_ln)
                    gen._dyn_word_locals.add(_canon)
                    gen._word_mark_boxed(_canon)
                    gen._word_mark_tagged(_canon)
            else:
                gimple_ctypes._debug_note('for loop dropped (unsupported iterable)', it_type)
                gen._emit_unsupported_iter(it_type, node)
    finally:
        if is_dataclass_fields_loop:
            gen._dataclass_fields_vars.discard(var)


#: The ABSENT fill each slot type selects, keyed by `TypeLattice.list_suffix`.
#: Only a slot the fill can never be SELECTED into reads a `double` entry (see
#: `_zip_longest_reaches` and `_gen_for_zip_longest`): its select arm still has
#: to compile, and `(double)0` types the `double` arm. A `double` slot that CAN
#: be padded is a refusal instead, because no double means `absent`. (This entry
#: used to be `None`, "patched to `(double)0` below"; the patch was lost in a
#: merge and the literal word `None` was emitted into the C.) The integer-ish
#: arms share the `(int64_t)0` the select is typed in, and a string slot's 0 is
#: the NULL that `mojo_print` already renders as `None`. It is ONE table rather
#: than three literals in three arms because two copies of "what absent means
#: here" is how the two would come to disagree.
_ZIP_LONGEST_ABSENT = {'double': '(double)0', 'str': '(int64_t)0',
                       'int': '(int64_t)0'}


def _zip_longest_fill_refusal(fill_ctype: str, slot_domain: str):
    """The one message for a `fillvalue` whose type the slot cannot hold.

    One builder for three call sites, because the three are the same fact: the
    fill's C type and the slot's own C type are different, and this model gives
    each slot its own type rather than a box. CPython hands every slot the value
    as given, so there is no conversion to appeal to — the alternative answer is
    a value of the wrong type read back through the right one.
    """
    return ZipLongestFillRefusal(
        f"zip_longest: `fillvalue` is {fill_ctype} and cannot fill "
        f"{slot_domain} — CPython hands every slot the value as given, and "
        f"this model gives each slot its own C type, so storing one in "
        f"another is a wrong answer rather than a conversion (measured: a "
        f"string fill in an `int64_t` slot prints the pointer's own decimal). "
        f"Pass a `fillvalue` of that type.")


def _zip_longest_reaches(args: list, slot: int) -> bool:
    """Can `zip_longest`'s padded fill ever be SELECTED into `args[slot]`?

    `zip_longest` iterates `max(len_a, len_b)` times and slot `i` is padded
    exactly when that count is past `len(args[i])`, so the answer is a
    comparison of two lengths — and both are compile-time facts when both
    sequences are list LITERALS. When either is not (a name, a call, a
    comprehension) the lengths are `mojo_list_len` calls read at run time and
    the honest answer is that any slot may be padded.

    A `*seq` element makes a literal's length unknown TOO, and in the direction
    that matters: `len([1, *xs])` is `1 + len(xs)` and this can only count the
    one, so a literal carrying a spread answers "cannot be padded" for a slot
    that can be. Under-counting a length here would decide a refusal NOT to
    fire, which is the silent direction, so a spread makes the answer `True`.

    The distinction is what keeps a refusal from costing correct code: with it,
    `zip_longest([1, 2], ["p"], fillvalue="-")` keeps its integer slot's
    unreachable `(int64_t)` coercion (the iteration count is 2 and that
    sequence has 2 elements, so the fill is never selected) while the same
    `fillvalue` into a slot that CAN be padded is a refusal, because
    `(int64_t)(char *)"-"` in an integer slot prints `4364407504`.
    """
    lens = []
    for a in args:
        if not isinstance(a, gimple_ctypes.ListExpr):
            lens.append(None)
        elif any(gimple_ctypes.is_star_spread(el) for el in a.elements):
            lens.append(None)
        else:
            lens.append(len(a.elements))
    if any(n is None for n in lens):
        return True
    return max(lens) > lens[slot]


def _gen_for_zip_longest(gen, node):
    """Handle: for (a, b) in itertools.zip_longest(seq_a, seq_b
    [, fillvalue=v]): ...

    Real zip_longest semantics as a plain index loop: iterate
    max(len_a, len_b) times; each tuple-target slot is assigned from its
    OWN sequence's element i (read with that sequence's own tracked
    element-type accessor), or the fill value once the index runs past
    that sequence's length.

    **What a PADDED slot can hold is the whole constraint here**, because
    CPython hands every slot the fill as given and each slot below is a C
    local of its sequence's own element type — there is no box to put a value
    of the wrong type into. So:

      * `str` and `int` slots keep the model's long-standing 0/NULL sentinel
        for an ABSENT fill, and a `char *` NULL is what `mojo_print` already
        renders as `None`, so a padded string slot reads `None` as CPython
        does. An `int64_t` has no such word, so a padded integer slot reads
        `0` — a real, measured divergence from CPython's `None`, kept because
        it is this model's documented representation and changing it is the
        value-model work below, not this function's;
      * a `double` slot has NO absent value at all — every double is a value
        here, so `None` and `0.0` are one word — and a padded one is therefore
        REFUSED (`ZipLongestFillRefusal`) rather than answered `0.0`;
      * an EXPLICIT `fillvalue` is admitted only into a slot whose own read
        type it matches, for the same reason.

    Representing absence for a `double` — so the first refusal above becomes
    an answer — is the value-model change this doc's bug names: the per-slot
    kind byte (`mojo_list_set_kinds`' `MOJO_KIND_NONE`, which
    `TypeLattice.slot_kind_byte` already names) is the precedent, and a loop
    target would have to carry that kind alongside its value.

    A padded slot the model cannot FILL faithfully is REFUSED rather than
    handed a value, and it is refused AT BUILD TIME: a float slot has no
    absent value (0.0 is a number, and CPython answers None), and a
    `fillvalue` outside the slot's own domain is a value the slot cannot
    carry. Both are decided in the per-slot loop below, against
    `_zip_longest_reaches`, so a slot the fill can never be selected into is
    not asked the question — which is what keeps a program that does not pad
    that slot building (`zip_longest([1.5, 2.5], [9.0, 8.0])`). **The refusal
    is a build refusal and not a raise emitted into the loop body**, because a
    program that builds and then exits 1 on the padded row is the shape this
    path calls a wrong answer wearing a runtime error's clothes;
    `ZipLongestFillRefusal` is re-raised by `_gen_stmt_ForStmt` for exactly
    that reason. `test_gimple_runner.py` pins both directions: the three
    refusals by message, and the unpadded float slot as a program that still
    matches CPython.

    Before this, `itertools.zip_longest(...)` hit _gen_for_iter's generic
    boxed-iterable fallback, where `itertools` is an opaque module global:
    the call itself stubbed to a bare int64_t and the loop targets fell to
    untyped int64_t slots — so `for input, output in
    itertools.zip_longest(inputs, outputs): input.peek = output.peek =
    True` (Tools/cases_generator/analyzer.py's analyze_stack) emitted raw
    struct member writes into a non-struct (hard g++ "request for member
    'peek' in something not a structure" errors), AND first-decl-wins
    locked those names to int64_t for every LATER loop over them too.
    Element types propagate per-slot from each sequence's own
    gen._elem_types entry, so struct-typed sequences (analyzer.py's
    list[StackItem] inputs/outputs) give genuinely struct-typed loop
    variables.

    Any shape this narrow handler can't prove supported (non-2-arity call,
    non-tuple target, non-list sequence, non-literal fillvalue) raises;
    the caller (_gen_stmt_ForStmt) rolls back partial output transactionally
    and falls through to the pre-existing generic path unchanged — EXCEPT for
    `ZipLongestFillRefusal`, which is re-raised, because the generic path drops
    the loop and answers nothing.
    """
    it = node.iterable
    args = list(it.args)
    fill_node = None
    for kwn, kwv in (it.kwargs or []):
        if kwn == 'fillvalue' and fill_node is None:
            fill_node = kwv
        else:
            raise ValueError(f"unsupported zip_longest argument {kwn}=...")
    if gen._is_none_literal(fill_node):
        # `fillvalue=None` IS the default, spelled out — CPython's own
        # signature says so — so it asks for the same absent value rather
        # than for a fill, and not for one in the domain of `None`'s own
        # lowered type (an int64_t 0), which a string slot used to refuse.
        # `gen._is_none_literal` is the predicate the rest of the backend
        # asks (`None` parses as a bare `IdentExpr`, not a literal node).
        fill_node = None
    if len(args) != 2:
        raise ValueError("only the 2-sequence zip_longest shape is supported")
    target = node.target
    if not for_target_is_tuple(target):
        raise ValueError("zip_longest lowering needs a tuple loop target")
    tgt_names = [t.strip() for t in gen._split_top_level_comma(target[1:-1])]
    if len(tgt_names) != 2:
        raise ValueError("zip_longest lowering needs a 2-slot loop target")
    seqs = []
    for arg in args:
        st, sv = gen.lower_expr(arg)
        st = gen._get_actual_type(st, sv)
        if not gimple_ctypes.TypeLattice.is_list(st):
            raise ValueError(f"zip_longest over {st} is unsupported here")
        ptr = sv
        if ptr in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, ptr)):
            ptr = gen._coerce_to_type('int64_t', 'MojoList *', sv)
        seqs.append((ptr, gen._elem_of(sv)))

    # The fillvalue, LOWERED ONCE.  It used to be lowered inside the per-slot
    # loop below, so `zip_longest(a, b, fillvalue=f())` called `f()` once per
    # slot — CPython evaluates the default exactly once, and a fillvalue with a
    # side effect is the shape that notices.  It is lowered here, before the
    # loop is emitted, which is also where its value has to be computed: it is
    # loop-invariant.
    fill_ctype = None
    fill_value = None
    if fill_node is not None:
        fill_ctype, fill_value = gen.lower_expr(fill_node)

    # Per-slot read + fill expressions, all selected through ONE int64_t
    # (or double) select so the fill/element type mismatch never reaches
    # GIMPLE as differing ternary operand types. The final assignment to
    # the declared target coerces back to its real declared ctype (the
    # same box/unbox dance _gen_for_list's tuple branch uses).
    #
    # The fill is admitted into a slot ONLY when the slot's own read type can
    # hold it, and the reason is CPython's: `zip_longest` hands every slot the
    # value as given, so a `fillvalue` of one type landing in a slot of another
    # is not a conversion but a wrong answer. It used to be coerced per slot,
    # which produced three of them and each was measured:
    #
    #   fillvalue="-" into an int slot  → `(int64_t)(char *)"-"`, and
    #     `zip_longest([1], ["p", "q"], fillvalue="-")` printed `4364407504 q`
    #     where CPython prints `- q` (the pointer, as a decimal)
    #   fillvalue=0.0 into an int slot  → `(int64_t)0.0`, and
    #     `zip_longest([1, 2.5], [7], fillvalue=0.0)` printed `2.5 0` where
    #     CPython prints `2.5 0.0`
    #   fillvalue="-" into a float slot → already a refusal here, and it stays
    #     one (it was the only direction the old per-slot check covered)
    #
    # A fill that cannot REACH its slot is not this question: see
    # `_zip_longest_reaches`, which is what keeps the doc's own first program
    # (`zip_longest([1, 2], ["p"], fillvalue="-")`) building.
    fills = []
    slot_reads = []  # (raw_ctype, expr_with_{i} placeholder fn)
    for si, (ptr, elem) in enumerate(seqs):
        suf = gimple_ctypes.TypeLattice.list_suffix(elem)
        reaches = _zip_longest_reaches(args, si)
        if gimple_ctypes.TypeLattice.is_double(suf):
            slot_reads.append(('double', lambda p=ptr: f"mojo_list_get_double ({p}, {gen._ziptmp})"))
        elif suf == 'str':
            slot_reads.append(('str', lambda p=ptr: f"mojo_list_get_str ({p}, {gen._ziptmp})"))
        else:
            slot_reads.append(('int', lambda p=ptr: f"mojo_list_get_int_fast_lenient ({p}, {gen._ziptmp})"))
        # The expression this slot's select takes when the index is past its
        # own sequence's end. `None` means "the arm's `(double)0`", patched
        # below, and it is the DEFAULT the absent fill has always been.
        #
        # A slot the fill can never reach gets that default rather than the
        # fillvalue, and the reason is not tidiness: an unreachable slot's
        # expression still has to COMPILE. `(int64_t)(char *)(9.0)` for a
        # string slot in `zip_longest([1.5], ["q", "r"], fillvalue=9.0)` is not
        # dead code to gcc, it is "cannot convert to a pointer type" — the
        # second sequence has two elements and the loop runs twice, so slot `b`
        # is never padded, and the program still did not build until the
        # unreachable slot stopped naming the fillvalue at all.
        if not reaches:
            fills.append(_ZIP_LONGEST_ABSENT[suf])
            continue
        if fill_node is None:
            if gimple_ctypes.TypeLattice.is_double(suf):
                # The default fill is `absent`, and this is the one slot type
                # that cannot carry it: the loop target is a C `double` and
                # every double is a value here, so `None` and `0.0` are the
                # same word and `zip_longest([1.5], ["q", "r"])` printed
                # `0.0 r` where CPython prints `None r`. The `int` and `str`
                # arms keep their 0/NULL sentinel because a C `int64_t` and a
                # C `char *` each have one word that is not a value of their
                # own domain. Representing absence for a `double` is a
                # value-model change — the per-slot kind byte
                # (`mojo_list_set_kinds`' `MOJO_KIND_NONE`, which
                # `TypeLattice.slot_kind_byte` names) is the precedent, and a
                # loop target would have to carry that kind with it — and not
                # a tweak to this lowering.
                raise ZipLongestFillRefusal(
                    "zip_longest: a padded `double` slot has no value that "
                    "means `absent` on this model — the loop target is a C "
                    "`double`, every double is a value here, so `None` and "
                    "`0.0` are the same word and the padded row reads `0.0`. "
                    "Pass an explicit float `fillvalue`, or zip two float "
                    "sequences of the same length.")
            fills.append(_ZIP_LONGEST_ABSENT[suf])
        elif gimple_ctypes.TypeLattice.is_double(suf):
            if not gimple_ctypes.TypeLattice.is_float(fill_ctype):
                raise _zip_longest_fill_refusal(fill_ctype, "a float sequence")
            fills.append(fill_value)
        elif suf == 'str':
            if (not gimple_ctypes.TypeLattice.is_cstr(fill_ctype)
                    and not isinstance(fill_node, gimple_ctypes.StringLiteral)):
                raise _zip_longest_fill_refusal(fill_ctype, "a string sequence")
            fills.append(f"(int64_t)(char *)({fill_value})")
        else:
            if not gimple_ctypes.TypeLattice.is_int(fill_ctype):
                raise _zip_longest_fill_refusal(fill_ctype, "an integer sequence")
            fills.append(f"(int64_t)({fill_value})")

    # Declare each target by its own slot's element type BEFORE the loop
    # (mirrors _gen_for_enumerate's declare-then-assign order; first-decl-
    # wins semantics preserved — later loops over the same names reuse
    # these real types instead of inheriting an int64_t lock-in).
    # A padded struct-pointer (or any pointer-typed) slot can hold the
    # model's NULL `None`, so the loop variable is nullable: a member read
    # on it must take the None-aware dynamic path instead of a raw `->`
    # dereference.  Recorded per local for `_lower_MemberExpr`.
    gen._nullable_ptrs = getattr(gen, "_nullable_ptrs", set())
    for vn, (_ptr, elem) in zip(tgt_names, seqs):
        force = gimple_ctypes._declared_as_other(gen, vn, elem)
        gen._declare_var(vn, elem, force=force)
        if "*" in str(elem):
            gen._nullable_ptrs.add(vn)

    len_ts = []
    for ptr, _elem in seqs:
        lt = gen._new_temp('int64_t')
        gen._rt_into(lt, 'mojo_list_len', [f"{ptr}"])
        len_ts.append(lt)
    gt_t = gen._cmp(f"{len_ts[0]}", '>', f"{len_ts[1]}")
    n_t = gen._new_val('int64_t', f"{gt_t} ? {len_ts[0]} : {len_ts[1]}")
    idx_t = gen._new_temp('int64_t')
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, n_t, bb_cond, bb_body, bb_post, bb_after, True)
    gen._ziptmp = idx_t
    try:
        for si, vn in enumerate(tgt_names):
            raw_ct, read_fn = slot_reads[si]
            elem = seqs[si][1]
            cvn = gen._cname(vn)
            in_t = gen._cmp(idx_t, '<', f"{len_ts[si]}")
            raw = gen._new_val(
                'double' if gimple_ctypes.TypeLattice.is_double(raw_ct) else ('char *' if raw_ct == 'str' else 'int64_t'),
                read_fn())
            if gimple_ctypes.TypeLattice.is_double(raw_ct):
                sel = gen._new_val('double', f"{in_t} ? {raw} : {fills[si]}")
            elif raw_ct == 'str':
                sel = gen._new_val('int64_t', f"{in_t} ? (int64_t){raw} : {fills[si]}")
            else:
                sel = gen._new_val('int64_t', f"{in_t} ? {raw} : {fills[si]}")
            vt = _var_spelling(gen, vn, elem)
            if gimple_ctypes.TypeLattice.is_double(vt) and gimple_ctypes.TypeLattice.is_double(raw_ct):
                gen._copy(f"{cvn}", sel)
            elif gimple_ctypes.TypeLattice.is_cstr(vt):
                cs = gen._cast('char *', sel)
                gen._copy(f"{cvn}", f"{cs}")
            elif gimple_ctypes.TypeLattice.is_word(vt):
                gen._copy(f"{cvn}", sel)
            else:
                # struct pointer / other declared ctype: unbox via a cast
                # initializer temp, then plain same-type assignment.
                cp = gen._cast(vt, sel)
                gen._copy(f"{cvn}", f"{cp}")
    finally:
        del gen._ziptmp

    gen._gen_loop_body(node.body)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _carry_nested_elem_type(gen, target, it_val, elem) -> None:
    """One level IN: a loop target over a container OF containers must record
    on ITSELF what those inner containers hold, so a loop over the target
    inside the body types its own target from the same table instead of
    falling to the `int64_t` default.

    Without it the second loop reads its elements through
    `mojo_list_get_int` whatever they are, so `for row in rows: for cell in
    row: print(cell)` over `[["a", "b"]]` printed the strings' heap ADDRESSES
    -- exit 0, no diagnostic, and the integer spelling of the same program
    (`[[1, 2], [3, 4]]`) was correct, because `int64_t` happens to be what
    the default already is. `note_list_literal` /
    `_lower_list_literal` already do this carrying for a list LITERAL bound
    to a local (`_nested_elem_types[t] = _inner_ct`); what was missing is the
    same step for a name the ITERATION bound.

    Only `MojoList *` is carried: `_nested_elem_types` records what a list
    holds, and a struct pointer's fields are already reachable through
    `_actual_types`, which the callers set for themselves.

    One implementation, called from both loop paths that need it -- the
    `zip()` slot binding and the ordinary `for x in <list>` -- because they
    are the same step and a partial copy is exactly how the ordinary loop
    came to disagree with `zip()` about the same nested shape."""
    if not gimple_ctypes.TypeLattice.is_list(_as_str(elem)):
        return
    _inner = gen._nested_elem_types.get(_as_str(it_val))
    if _inner is not None:
        _elem_put(gen, target, _inner)


def _zip_target_slots(gen, inner: str) -> list:
    """The slot spellings of a zip loop target's inside, trailing-comma
    empties dropped (`'(a,)'` -> `['a']`, `'(a, b,)'` -> `['a', 'b']`).

    `gen._split_top_level_comma('(a,)')`'s inner text is `'a,'`, whose split
    keeps the empty slot the comma implies; handing that empty string on as
    a target name declared/emitted a variable literally named `''` (hard C
    syntax errors) and made the arity count 2 for a 1-tuple. Dropping empty
    slots here is that one reader, shared by the nested-tuple recursion in
    `_zip_bind_slot`/`_declare_zip_slot` below and by both zip loop
    lowerings."""
    _slots = []
    for _s in gen._split_top_level_comma(inner):
        _s = _as_str(_s).strip()
        if _s:
            _slots.append(_s)
    return _slots


def _zip_carry_seq_types(gen, src: str, dst: str) -> None:
    """Copy a zip sequence's recorded element facts from its lowered name
    `src` onto the materialized pointer `dst` when they differ.

    `_materialize_as_list` may hand back a fresh cast temp for a word-typed
    operand (`pairs` a module global: `(MojoList *)_t25`), and every table
    lookup below (`_elem_of`, `_nested_elem_types`, `_tuple_slot_types`
    via `_tuple_unpack_slot_elems`) is keyed by NAME -- on the temp they
    all miss, the sequence read as a plain int64_t list, and a nested
    string slot bound through an int64_t declare (the statement form
    survived only via `_actual_types` recovery at print; a comprehension
    appending the slot stored the char* as an int). The generic
    comprehension arm preserves the same tables across its own cast
    (emit_exprs `_lower_comprehension`); zip's two lowerings now do the
    same, `_tuple_slot_types` included."""
    _src = _as_str(src); _dst = _as_str(dst)
    if _src == _dst:
        return
    if _src in gen._elem_types:
        _elem_put(gen, _dst, gen._elem_types[_src])
    if _src in gen._nested_elem_types:
        gen._nested_elem_types[_dst] = gen._nested_elem_types[_src]
    if _src in gen._tuple_slot_types:
        gen._tuple_slot_types[_dst] = gen._tuple_slot_types[_src]
    if _src in gen._elem_tuple_slots:
        gen._elem_tuple_slots[_dst] = gen._elem_tuple_slots[_src]


def _zip_slot_proven_int(gen, list_ptr: str, raw_elem) -> bool:
    """True when one zip sequence's elements are PROVEN plain integers: an
    `int64_t` element type RECORDED for the sequence (not the `int64_t`
    fallback `_elem_of` answers for an unrecorded one) and no runtime kinds
    row / unrecorded element (`loop_elem_needs_kinded_read`), under which a
    slot may hold the shared None box instead.

    This is the evidence `_lbt_boxed_none_compare`'s proven-integer fold
    needs (`_word_is_int_word`): without the mark, `a is None` on the
    integer 0 compared the word with the bare-0 None word and answered
    True. A param sequence
    (`for a, b in zip(xs, ys)` inside a function, elements unrecorded) and
    a mixed literal (`[0, None]`, kinds row) both correctly answer False
    here -- their slots are read through their own accessors and keep
    today's compare."""
    if not raw_elem or _elem_name(raw_elem) != 'int64_t':
        return False
    return not loop_elem_needs_kinded_read(gen, list_ptr, list_ptr)


def _zip_synthesize_tuple(gen, vn: str, seq_ptrs: list, seq_elems: list,
                          seq_kinded: list, idx_t: str) -> None:
    """Bind a BARE zip target `vn` to the tuple this iteration yields:
    a fresh `MojoList *` pair holding slot `idx_t` of every sequence,
    marked as a tuple exactly as the runtime's `mojo_zip`/`mojo_zip1_kinds`
    mark theirs (runtime/fire_runtime.c).

    Slots ride under their recorded kind (`mojo_list_append_kinded` with
    `slot_kind_byte(elem)`, the `mojo_zip2_kinds` spelling) so the pair's
    own kinds row renders a str/double/container slot rightly; a sequence
    carrying its own runtime kinds row reads BOXED and appends by word
    (`mojo_list_append_word`, the `mojo_zip` spelling), every slot under
    the kind it actually holds. Before this helper a bare target fell
    through to the generic path, which bound the raw pair pointer of the
    kind-less 2-input runtime zip (garbage decimals for 1-arg zip) or
    declined the loop entirely."""
    cvn = gen._cname(vn)
    pair = gen._new_temp('MojoList *')
    gen._rt_into(pair, 'mojo_list_new', [])
    for _i in range(len(seq_ptrs)):
        _ptr = _as_str(seq_ptrs[_i])
        _elem = seq_elems[_i] if _i < len(seq_elems) else 'int64_t'
        if _i < len(seq_kinded) and seq_kinded[_i]:
            _w = gen._rt_call('int64_t', 'mojo_list_get_boxed', [_ptr, idx_t])
            gen._emit_call('void', '', 'mojo_list_append_word',
                           [('MojoList *', pair), ('int64_t', _w)])
        else:
            _w = gen._rt_call('int64_t', 'mojo_list_get_int', [_ptr, idx_t])
            _k = gimple_ctypes.TypeLattice.slot_kind_byte(_elem if _elem else 'int64_t')
            gen._emit_call('void', '', 'mojo_list_append_kinded',
                           [('MojoList *', pair), ('int64_t', _w),
                            ('char', "'" + _k + "'"), ('char', "'" + _k + "'")])
    gen._rt_void('mojo_mark_as_tuple', [f"{pair}"])
    gen._copy(f"{cvn}", f"{pair}")


def _zip_bind_slot(gen, vn: str, list_ptr: str, elem: str, idx_t: str,
                   kinded_row: bool = False, boxed_slots: bool = False,
                   boxed_context: bool = False) -> None:
    """Bind one `zip()` loop target `vn` to `list_ptr[idx_t]`, reading with
    the accessor matching THAT sequence's own element type and coercing to
    the target's declared C type.

    Mirrors `_gen_for_list`'s per-slot `_emit_target_assign` (same accessor
    choice, same box/unbox and `_actual_types` recovery conventions) — the
    only difference is that a zip slot reads element `idx_t` of its OWN
    per-slot LIST, where a tuple-unpack slot reads element `i` of one
    shared tuple.

    `vn` may itself be a nested tuple target (`(_p_name, _p_raw_type)`)
    when this slot's own sequence is a list of tuples — the element at
    `idx_t` is then an opaque boxed tuple handle (int64_t on the wire,
    same as any tuple-literal-list element), unpacked the same way
    `_gen_for_list`'s `_emit_target_assign` unpacks a nested slot, just
    reading a fixed sub-index instead of a shared loop index."""
    if vn.startswith('(') and vn.endswith(')'):
        raw = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [list_ptr, idx_t])
        nested_ptr = gen._coerce_to_type('int64_t', 'MojoList *', raw)
        # Per-slot nested types from the ONE shared rule
        # (`_tuple_unpack_slot_elems`): `_nested_elem_types` alone is not
        # carried onto a variable holding the list (`pairs = [(...), ...]`),
        # so the single joined type defaulted to int64_t there and a
        # comprehension appending the nested slot stored its char* as an
        # int (the statement form survived only through `_actual_types`
        # recovery at print). The slot-types table IS carried by the
        # assignment carry, and the shared rule falls back to the nested
        # element type when it is absent.
        _nested_names = _zip_target_slots(gen, vn[1:-1].strip())
        _nested_elems = _tuple_unpack_slot_elems(gen, list_ptr, len(_nested_names))
        # A comprehension appending a nested slot needs the slot's KIND
        # preserved, and a list of tuples records none of it compile-time
        # for the shapes this arm was built for: a mixed-kind tuple's row
        # drops the record at the literal's append (`_ev_mixed`), and a
        # parameter / call result carries neither
        # `_tuple_slot_types[list_ptr]` nor `_nested_elem_types[list_ptr]`
        # (the inner tuples carry their own runtime kinds rows, which no
        # table here keys by the outer name), so `_nested_elems` is the
        # int64_t fallback even for `('p', 'q')` slots. `_compr_list_loop`
        # answers exactly this absence with its `_compr_boxed_slots` arm --
        # read the slot BOXED and mark the target boxed, so the append
        # stores it by word (`mojo_list_append_word` classifies the str
        # pointer under 'p' at runtime) instead of `append_int` printing
        # the pointer as a decimal. The statement loop used to pass
        # `boxed_slots=False` and keep its typed reads (its prints recover
        # a str slot through `_actual_types` / the cstr-or-int helper) --
        # but a typed read of an int slot is the bare word, and `is None`
        # on it compared the integer 0 with the None word (the same defect
        # as the comprehension's, bugs/CODEGEN_tuple_slot_is_none_nested),
        # so the statement zip now passes `boxed_context` too: a str slot
        # still takes the `suf == 'str'` arm above (dispatch comes first),
        # and a TOP-level slot never reaches this arm at all.
        # `boxed_context`, not `boxed_slots`, gates this: a TOP-level
        # comprehension slot with a recorded int64_t element must keep its
        # plain read so the proven-integer mark can fold `a is None`
        # (shape 1) -- only a slot reached THROUGH a nested tuple target,
        # whose apparent int64_t is the no-evidence fallback, is boxed.
        # The all-int record shape (`_tuple_slot_types_plain_int`) is the
        # third case the boxed read answers: the static 'int' slot type is
        # the literal's storage, int 0 is the one ambiguous word, and the
        # tagged read boxes it as the shared 'v' VALUE box.
        _nested_boxed = bool(boxed_context) and (
            gen._word_has_slot_kinds(list_ptr)
            or (_as_str(list_ptr) not in gen._elem_tuple_slots
                and _as_str(list_ptr) not in gen._tuple_slot_types
                and _as_str(list_ptr) not in gen._nested_elem_types)
            or _tuple_slot_types_plain_int(gen, list_ptr))
        for j, nn in enumerate(_nested_names):
            # `j` is a Python int, and `idx_t` reaches `_rt_call` as a C
            # EXPRESSION. `_as_str` is deliberately identity (see its
            # docstring), so `_rt_args`' `', '.join(...)` would raise
            # "sequence item 1: expected str instance, int found" -- which
            # `_gen_stmt_ForStmt` catches and turns into the generic
            # zero-iteration `mojo_unsupported_iter` fallback, silently
            # dropping the whole loop. The pre-`_rt_call` spelling was an
            # f-string, which stringified `j` and hid this.
            _zip_bind_slot(gen, nn, nested_ptr, _nested_elems[j] if j < len(_nested_elems) else 'int64_t', str(j),
                           boxed_slots=_nested_boxed, boxed_context=boxed_context)
        return
    if starred_slot_index([vn]) >= 0:
        # The starred slot: read this sequence's element with the same
        # accessor rule as any other slot, then box it as the one-element
        # list `*b` means in `for a, *b in zip(...)`.
        _se = elem if elem else 'int64_t'
        _ssuf = gimple_ctypes.TypeLattice.list_suffix(_se)
        if _ssuf == 'str':
            _star_val = gen._rt_call('char *', 'mojo_list_get_str', [list_ptr, idx_t])
        elif gimple_ctypes.TypeLattice.is_double(_ssuf):
            _star_val = gen._rt_call('double', 'mojo_list_get_double', [list_ptr, idx_t])
        else:
            _star_val = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [list_ptr, idx_t])
        _emit_starred_slot_from_value(gen, starred_slot_name(vn), _se,
                                      _star_val, _se)
        return
    cvn = gen._cname(vn)
    vt = _var_spelling(gen, vn, elem)
    if kinded_row:
        # This sequence carries its OWN per-slot kinds row (a mixed literal
        # such as `[0, None]`): its promoted element type lies about some
        # slots, so the slot is read as the KINDED word `mojo_list_get_boxed`
        # answers (the bare int for an 'i' slot, the shared box for a None
        # slot) and the target is marked boxed + may-be-None, exactly as
        # `_gen_for_list`'s boxed tuple arm / `_compr_list_loop`'s kinds arm
        # bind theirs. Without it the plain int accessor read the None slot
        # as the word 0 and `a is None` answered True for the integer 0
        # beside it. The target is declared `int64_t` by the callers'
        # declaration passes for exactly this arm.
        _raw = gen._rt_call('int64_t', 'mojo_list_get_boxed', [list_ptr, idx_t])
        gen._word_mark_boxed(cvn)
        gen._word_mark_maybe_none(cvn)
        gen._word_mark_boxed_container(cvn)
        gen._copy(f"{cvn}", _raw)
        return
    suf = gimple_ctypes.TypeLattice.list_suffix(elem)
    if gimple_ctypes.TypeLattice.is_double(suf):
        raw = gen._rt_call('double', 'mojo_list_get_double', [list_ptr, idx_t])
        if gimple_ctypes.TypeLattice.is_double(vt):
            gen._copy(f"{cvn}", raw)
        else:
            gen._safe_coerce_emit('double', vt, raw, cvn)
        return
    if suf == 'str':
        raw = gen._rt_call('char *', 'mojo_list_get_str', [list_ptr, idx_t])
        if gimple_ctypes.TypeLattice.is_cstr(vt):
            gen._copy(f"{cvn}", raw)
        else:
            ip = gen._cast('int64_t', raw)
            gen._copy(f"{cvn}", f"{ip}")
            # Recover the real string type for later reads (print(),
            # f-strings, call args) — see _gen_for_list's identical note.
            gen._actual_types[vn] = 'char *'
        return
    if boxed_slots and gimple_ctypes.TypeLattice.is_word(vt):
        # The nested-tuple apparent int64_t above is a fallback, not
        # evidence: the ONE shared unknown-kind slot bind
        # (`loops_shared._emit_boxed_slot_bind`, see its docstring) -- the
        # tagged read (`mojo_list_get_boxed_tagged` answers an 'i' slot with
        # its identical bare word, zero excepted as the shared 'v' VALUE box,
        # and a str/container slot with its box/pointer) and the
        # boxed/boxed_container/maybe-none marks, exactly as
        # `_compr_list_loop`'s `_emit_slot_assign` boxed arm binds its slots.
        # The maybe-none mark is what makes `a is None` on a nested tuple
        # slot ask the box instead of comparing the word with 0 -- the
        # integer 0 answered True there. Only a slot reached through a
        # nested tuple target gets `boxed_slots` (see `boxed_context`
        # above); a recorded str/double element kept its typed read in the
        # arms above regardless.
        _emit_boxed_slot_bind(gen, cvn, list_ptr, idx_t)
        return
    raw = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [list_ptr, idx_t])
    if gimple_ctypes.TypeLattice.is_word(vt):
        gen._copy(f"{cvn}", raw)
    else:
        gen._safe_coerce_emit('int64_t', vt, raw, cvn)
    # A pointer element (struct pointer or nested container) keeps its real
    # type so `.member` / subscript reads inside the body resolve statically
    # instead of falling to the boxed dynamic-dispatch path.
    if elem and gimple_ctypes.TypeLattice.ends_in_star(elem):
        gen._actual_types[vn] = elem
    _carry_nested_elem_type(gen, vn, list_ptr, elem)


def _gen_for_zip(gen, node):
    """`for (a, b[, c, ...]) in zip(seq_a, seq_b[, ...]):` — real zip
    semantics as a plain index loop over `min(len(seq_i))` iterations, each
    tuple-target slot read from its OWN sequence with that sequence's own
    tracked element-type accessor (so a `list[str]` slot binds a real
    `char *`, a `list[Struct *]` slot a real struct pointer, etc).

    Before this, `zip()` had NO for-loop lowering at all. The call fell
    through to `BUILTIN_VALUE_MAP`'s `mojo_zip`, so `_gen_for_iter` saw an
    opaque handle and emitted `mojo_unsupported_iter` — the loop body ran
    ZERO times, silently, with no diagnostic beyond that one note. That
    made SEVEN separate `for m, oid in zip(struct.methods, overload_ids):`
    passes in this compiler's own `gen_module_impl` dead code the moment it
    was self-hosted: Pass 2b-bis's `_struct_method_signatures` (so no
    overload ever resolved), the per-overload `_mangled_signature_ctypes`
    registrations, the comptime bracket-param scan, and `_scan_for_closures`
    over struct methods. Compiled mojoc therefore emitted no method
    signatures, no per-overload forward declarations, and auto-stubbed
    every struct-method call it lowered (`#define _MOJO_STUB_Counter_inc` /
    `int64_t Counter_inc (...);` in place of the real symbol).

    Any shape this handler can't prove supported (keyword arguments, no
    sequences, a non-identifier bare loop target, a target/sequence arity
    mismatch) raises; the caller (`_gen_stmt_ForStmt`) rolls back partial
    output transactionally and falls through to the pre-existing generic
    path unchanged. A nested tuple slot (one sequence a list of tuples) IS
    supported — see `_zip_bind_slot` — and so is a non-statically-typed
    sequence argument (dict/set/opaque boxed value), via
    `_materialize_as_list`.

    A BARE target (`for p in zip(xs)` / `for p in zip(xs, ys)`) binds the
    whole yielded tuple, synthesized per iteration by
    `_zip_synthesize_tuple`; a 1-tuple target (`for (a,) in zip(xs)`) binds
    its one slot directly. Both shapes used to decline here (fewer than
    two sequences / a non-tuple target), and the generic fallback then
    bound the raw pair pointer of the kind-less runtime zip — garbage
    pointer decimals for the 1-arg form. A slot whose sequence proves
    plain-int elements (`_zip_slot_proven_int`) carries the
    proven-integer mark across the body so `a is None` folds instead of
    comparing integer 0 with the bare-0 None word, scoped exactly like
    `_mark_loop_idx_int`'s enumerate-index mark."""
    it = node.iterable
    # `len(...) > 0`, NOT a bare `if it.kwargs:` — an EMPTY kwargs list is a
    # non-null MojoList* and therefore TRUTHY under the self-hosted backend's
    # pointer-nullity `if`, so this rejected EVERY `zip(a, b)` with no
    # keywords, fell back to the generic `mojo_unsupported_iter` path, and
    # ran the loop ZERO times. Real, reproducible: fire_compiler.py's own
    # `for op, operand in zip(node.ops, node.operands[1:]):` silently
    # dropped the rest of `emit`'s strings from the native output.
    if len(it.kwargs or []) > 0:
        raise ValueError("zip() takes no keyword arguments")
    args = list(it.args)
    if len(args) < 1:
        raise ValueError("zip() with no sequences is not lowered here")
    # `_as_str(node.target)`, NOT `isinstance(target, str) and target.startswith(...)`:
    # a tuple loop target (`for op, operand in ...`) is a `char *`-typed
    # ForStmt field on the self-hosted path, and `isinstance(<char *>, str)`
    # is the constant-FALSE static guard, so the condition was always true
    # and `_gen_for_zip` rejected EVERY tuple-target zip — falling back to
    # `mojo_unsupported_iter` and running the loop ZERO times (real:
    # fire_compiler.py's own `for op, operand in zip(node.ops,
    # node.operands[1:]):`, silently dropping the rest of `emit`).
    target = _as_str(node.target)
    # A bare target binds the whole yielded tuple (synthesized below); a
    # tuple target unpacks its slots. `_gen_stmt_ForStmt` has already peeled
    # a parenthesised single name (`for (a) in ...` -> `a`), so a bare
    # target here is the plain spelling -- anything that is not a plain
    # identifier (a subscript/attribute target) keeps the generic path,
    # which knows how to assign through it.
    bare_target = None
    tgt_names = []
    if for_target_is_tuple(target):
        _tinner = target.strip()
        if ((_tinner.startswith('(') and _tinner.endswith(')'))
                or (_tinner.startswith('[') and _tinner.endswith(']'))):
            _tinner = _tinner[1:-1]
        tgt_names = _zip_target_slots(gen, _tinner)
        if len(tgt_names) != len(args):
            raise ValueError("zip() target arity does not match its sequence count")
    else:
        bare_target = _as_str(for_target_single_name(target)).strip()
        if not bare_target or not bare_target.isidentifier() or bare_target.startswith('*'):
            raise ValueError("zip() lowering needs a tuple or plain-name loop target")
    seq_ptrs = []
    seq_elems = []
    seq_kinded = []
    seq_proven = []
    for _ai in range(len(args)):
        st, sv = gen.lower_expr(args[_ai])
        ggc._refuse_namedtuple_tuple_use(gen, st, 'zipping')
        st = gen._get_actual_type(st, sv)
        # A zip() argument need not be a statically-known MojoList* — a
        # dict-subscript/`.get()` result (e.g. `zip(d.get('parameters') or
        # [], d['c_parameters'])`, the exact shape self-hosting this
        # compiler hit in gimple_module_gen.py) types as an opaque boxed
        # value. `_materialize_as_list` is the shared DESIGN.html R1/R5
        # chokepoint for "give me a MojoList* view of any iterable" used
        # by all()/any()/enumerate()/*.join()/the generic for-loop path —
        # use it here too instead of rejecting anything not already a
        # bare MojoList*.
        ptr = gen._materialize_as_list(st, sv)
        _zip_carry_seq_types(gen, sv, ptr)
        seq_ptrs.append(ptr)
        _e = gen._elem_of(ptr)
        seq_elems.append(_e if _e else 'int64_t')
        seq_kinded.append(gen._word_has_slot_kinds(ptr))
        seq_proven.append(_zip_slot_proven_int(gen, ptr, _e))

    # A fresh sequence operand (`zip(s.split(","), ...)`) is consumed by this
    # loop alone, so the loop statement owns it: claimed exactly as the plain
    # `for x in <fresh>:` claims its iterable (`_gen_for_iter`), and freed when
    # the statement ends on every exit path. A named operand is not fresh, so
    # `claim_loop_iterable_temp` leaves its owner alone. Claimed only after
    # the operand and target checks above. A raise later in the loop lowering
    # is rolled back together with its scope registration by the
    # transactional zip attempt in `_gen_stmt_ForStmt`.
    for _ci in range(len(args)):
        ginf.claim_loop_iterable_temp(gen, args[_ci], seq_ptrs[_ci], 'MojoList *', node.target)

    # Declare each target by its OWN slot's element type BEFORE the loop
    # (mirrors _gen_for_zip_longest / _gen_for_enumerate ordering).
    # `_declare_var` is first-decl-wins, so a later loop reusing the same
    # name inherits these real types instead of an int64_t lock-in.
    #
    # A slot's target can itself be a nested tuple (e.g. self-hosting this
    # very compiler hit `for (_p_name, _p_raw_type), _c_param in zip(...)`
    # in gimple_module_gen.py — a real, legal shape: one sequence is a
    # list of tuples). Declare the nested names with that sequence's OWN
    # nested element type (same `_nested_elem_types` lookup `_gen_for_list`
    # uses for its `pair_elem`), recursing for arbitrarily deep nesting.
    def _declare_zip_slot(vn: str, seq_ptr: str, elem: str, kinded_row: bool = False) -> None:
        if vn.startswith('(') and vn.endswith(')'):
            _nn_names = _zip_target_slots(gen, vn[1:-1].strip())
            _nn_elems = _tuple_unpack_slot_elems(gen, seq_ptr, len(_nn_names))
            for _nni in range(len(_nn_names)):
                _declare_zip_slot(_nn_names[_nni], seq_ptr,
                                  _nn_elems[_nni] if _nni < len(_nn_elems) else 'int64_t')
            return
        if starred_slot_index([vn]) >= 0:
            # `for a, *b in zip(xs, ys)` binds `b` to a ONE-ELEMENT LIST
            # holding this slot's own element — zip yields one tuple per
            # iteration, so the remainder after `a` is exactly this slot.
            # Declared as the list it is; `_zip_bind_slot` below fills it.
            star_name = starred_slot_name(vn)
            force = (_elem_name(gen.var_types.get(star_name)) is not None
                     and not gimple_ctypes.TypeLattice.is_list(gimple_ctypes._var_of(gen, star_name)))
            gen._declare_var(star_name, 'MojoList *', force=force)
            return
        # A kinds-row sequence binds its slot as the boxed word (see
        # `_zip_bind_slot`'s kinded arm), which is an `int64_t` whatever the
        # promoted element type says -- declare that word, as
        # `_gen_for_list` redeclares its kinded target.
        _decl_elem = 'int64_t' if kinded_row else elem
        force = gimple_ctypes._declared_as_other(gen, vn, _decl_elem)
        gen._declare_var(vn, _decl_elem, force=force)

    if bare_target is not None:
        # The bare target holds the synthesized tuple itself.
        _bare_force = gimple_ctypes._declared_as_other(gen, bare_target, 'MojoList *')
        gen._declare_var(bare_target, 'MojoList *', force=_bare_force)
        _register_bare_tuple_target(gen, bare_target, seq_elems)
    else:
        for _di in range(len(tgt_names)):
            _declare_zip_slot(tgt_names[_di], seq_ptrs[_di], seq_elems[_di], seq_kinded[_di])

    # Trip count is min(len(seq_i)) — real zip stops at the SHORTEST
    # sequence (that is the whole semantic difference from zip_longest,
    # which pads to the longest with a fill value).
    len_ts = []
    for _li in range(len(seq_ptrs)):
        _lt = gen._new_temp('int64_t')
        gen._rt_into(_lt, 'mojo_list_len', [f"{seq_ptrs[_li]}"])
        len_ts.append(_lt)
    n_t = len_ts[0]
    for _mi in range(1, len(len_ts)):
        _shorter = gen._cmp(f"{len_ts[_mi]}", '<', f"{n_t}")
        n_t = gen._new_val('int64_t', f"{_shorter} ? {len_ts[_mi]} : {n_t}")

    idx_t = gen._new_temp('int64_t')
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, f"{n_t}", bb_cond, bb_body, bb_post, bb_after, True)
    if bare_target is not None:
        _zip_synthesize_tuple(gen, bare_target, seq_ptrs, seq_elems, seq_kinded, idx_t)
    else:
        for _bi in range(len(tgt_names)):
            # `boxed_context=True`, as `_compr_zip_loop` passes: a slot
            # reached THROUGH a nested tuple target whose kind nothing
            # recorded is a runtime fact, and the typed read made `is None`
            # on it compare the integer 0 with the None word (the statement
            # twin of the comprehension defect,
            # bugs/CODEGEN_tuple_slot_is_none_nested). A TOP-level slot
            # never consults `boxed_context` (see `_zip_bind_slot`'s nested
            # arm), so the proven-int marks below still fold shape 1.
            _zip_bind_slot(gen, tgt_names[_bi], seq_ptrs[_bi], seq_elems[_bi], idx_t,
                           seq_kinded[_bi], boxed_context=True)
    # A proven-int slot is a plain integer by construction at the top of
    # every iteration (its sequence's recorded element type, no kinds row):
    # carry the proven-integer mark across the body so `a is None` folds
    # (shape 1), scoped exactly like `_mark_loop_idx_int`'s marks -- the
    # helper itself refuses a slot the body rebinds through a path the
    # assignment carry cannot see, and a kinded/box/dyn slot outright.
    _zip_marked = []
    if bare_target is None:
        for _mi2 in range(len(tgt_names)):
            _vn2 = tgt_names[_mi2]
            if (seq_proven[_mi2] and not _vn2.startswith('(')
                    and starred_slot_index([_vn2]) < 0):
                if _mark_loop_idx_int(gen, _vn2, gen._cname(_vn2), node.body):
                    _zip_marked.append(gen._cname(_vn2))
    gen._gen_loop_body(node.body)
    for _uc in _zip_marked:
        gen._word_unmark_int_word(_uc)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _mark_loop_idx_int(gen, idx_var, cidx_var, body) -> bool:
    """Mark an enumerate index slot proven-integer for one loop body.

    The slot is assigned this loop's int64 counter (plus `start`) at the
    top of every iteration -- a plain integer by construction, never None
    and never a pointer -- so `i is None` in the body folds to False
    instead of comparing the integer 0 with the bare-0 None word (the
    same defect `_compr_range_loop`'s target mark answers for a range
    comprehension). The mark is the `_fw_var` guard's twin minus its
    proven-plain-bounds requirement (an enumerate index has no bignum
    dispatch to be plain about): refused when the slot already carries
    dyn/tagged/box facts (the kind read answers those), and when the
    body rebinds the name through a path the assignment carry cannot
    see (a nested for/comprehension target, a with/del/match/except
    binding, a nested def/lambda) -- those keep today's reading.
    Returns True when the caller must unmark at loop end."""
    if not isinstance(idx_var, str) or gen._word_is_int_word(cidx_var):
        return False
    if (gen._word_is_dyn(cidx_var) or gen._word_is_tagged(cidx_var)
            or gen._word_may_be_box(cidx_var)):
        return False
    for _wn in gimple_exprtypes._walk_ast(body):
        if isinstance(_wn, gimple_ctypes.ForStmt):
            if idx_var in for_target_names(_wn.target):
                return False
        elif isinstance(_wn, gimple_ctypes.Comprehension):
            for _gr in (_wn.generators or []):
                if idx_var in for_target_names(_gr.target):
                    return False
        elif isinstance(_wn, gimple_ctypes.TryStmt):
            for _h in (_wn.handlers or []):
                if _as_str(getattr(_h, 'name', '')) == idx_var:
                    return False
        elif isinstance(_wn, (gimple_ctypes.WithStmt, gimple_ctypes.DelStmt,
                                gimple_ctypes.MatchStmt,
                                gimple_ctypes.LambdaExpr,
                                gimple_ctypes.FunctionDef)):
            return False
    gen._word_mark_int_word(cidx_var)
    return gen._word_is_int_word(cidx_var)


def _compr_zip_loop(gen, node, gen0, res: str, res_type: str, seq_ptrs: list):
    """`[... for (a, b) in zip(seq_a, seq_b)]` / `[p for p in zip(seq)]` —
    the comprehension twin of `_gen_for_zip`, driven by `_lower_comprehension`'s
    zip arm (which lowers and materializes each sequence argument itself,
    exactly as its enumerate arm lowers the one underlying iterable).

    Walking the sequences by index and binding each slot from its OWN list
    (`_zip_bind_slot`, the statement loop's per-slot reader) replaces the
    two shapes the generic dispatch produced before this arm existed:
    over LITERAL lists the iterable lowered through the generic-struct
    elaboration to an opaque `_ZipIterator<...>*` word the comprehension
    dispatch had no arm for, so the result was the TODO-marked empty list
    (shape 3, both element shapes); over VARIABLE lists it walked the
    runtime `mojo_zip` pairs through `_compr_list_loop`'s tuple arm, whose
    boxed pair-slot read marked the targets BOX (no recorded pair slots),
    dropping the bare element on append's int arm and answering
    `a is None` True for the integer 0 (shapes 1 and 3). Read slot-wise
    from a proven-int sequence the target is a plain int64_t and carries
    the proven-integer mark across the append (`_zip_slot_proven_int` +
    `_mark_loop_idx_int`), scoped to the append exactly like
    `_compr_enumerate_loop`'s index mark.

    Every binding is the comprehension's own (`_compr_bind_target` +
    `_restore_binding`, as in `_compr_list_loop`/`_compr_enumerate_loop`):
    neither target name may take over the enclosing function's variable
    for the rest of the function. A remainder clause (a second `for`)
    arrives parked in `gen._compr_pending_inner` by the caller and is
    consumed by `_gen_compr_append` inside this loop, as in every other
    `_compr_*_loop`."""
    target_str = _as_str(gen0.target).strip()
    bare_target = None
    tgt_names = []
    if for_target_is_tuple(target_str):
        _tinner = target_str
        if ((_tinner.startswith('(') and _tinner.endswith(')'))
                or (_tinner.startswith('[') and _tinner.endswith(']'))):
            _tinner = _tinner[1:-1]
        tgt_names = _zip_target_slots(gen, _tinner)
    else:
        bare_target = _as_str(for_target_single_name(target_str)).strip()

    seq_ptrs = [_as_str(_p) for _p in seq_ptrs]
    seq_elems = []
    seq_kinded = []
    seq_proven = []
    for _sp in seq_ptrs:
        _raw_e = gen._elem_of(_sp)
        seq_elems.append(_raw_e if _raw_e else 'int64_t')
        seq_kinded.append(gen._word_has_slot_kinds(_sp))
        seq_proven.append(_zip_slot_proven_int(gen, _sp, _raw_e))

    saved_slots = []

    def _bind_zip_leaf(vn: str, ctype: str) -> None:
        saved_slots.append((vn, ginf._compr_bind_target(gen, vn, ctype)))

    def _declare_compr_zip_slot(vn: str, seq_ptr: str, elem: str, kinded_row: bool) -> None:
        if vn.startswith('(') and vn.endswith(')'):
            _nn_names = _zip_target_slots(gen, vn[1:-1].strip())
            _nn_elems = _tuple_unpack_slot_elems(gen, seq_ptr, len(_nn_names))
            for _nni in range(len(_nn_names)):
                _declare_compr_zip_slot(_nn_names[_nni], seq_ptr,
                                        _nn_elems[_nni] if _nni < len(_nn_elems) else 'int64_t',
                                        False)
            return
        if starred_slot_index([vn]) >= 0:
            star_name = starred_slot_name(vn)
            _bind_zip_leaf(star_name, 'MojoList *')
            if elem and not gimple_ctypes.TypeLattice.is_word(elem):
                _elem_put(gen, star_name, elem)
            return
        _bind_zip_leaf(vn, 'int64_t' if kinded_row else (elem if elem else 'int64_t'))

    # The bare name's `_tuple_slot_types` entry is this loop's own fact
    # (recorded by `_register_bare_tuple_target` for the append's propagation);
    # snapshot it so the enclosing binding of the same name keeps its own.
    _bare_had_tst = bare_target in gen._tuple_slot_types if bare_target else False
    _bare_old_tst = gen._tuple_slot_types.get(bare_target) if bare_target else None
    if bare_target is not None:
        _bind_zip_leaf(bare_target, 'MojoList *')
        _register_bare_tuple_target(gen, bare_target, seq_elems)
    else:
        for _di in range(len(tgt_names)):
            _declare_compr_zip_slot(tgt_names[_di], seq_ptrs[_di], seq_elems[_di],
                                    seq_kinded[_di])

    len_ts = []
    for _li in range(len(seq_ptrs)):
        _lt = gen._rt_call('int64_t', 'mojo_list_len', [seq_ptrs[_li]])
        len_ts.append(_lt)
    n_t = len_ts[0]
    for _mi in range(1, len(len_ts)):
        _shorter = gen._cmp(f"{len_ts[_mi]}", '<', f"{n_t}")
        n_t = gen._new_val('int64_t', f"{_shorter} ? {len_ts[_mi]} : {n_t}")

    idx64 = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx64, n_t, bb_cond, bb_body, bb_post, bb_after, False)
    if bare_target is not None:
        _zip_synthesize_tuple(gen, bare_target, seq_ptrs, seq_elems, seq_kinded, idx64)
    else:
        for _bi in range(len(tgt_names)):
            _zip_bind_slot(gen, tgt_names[_bi], seq_ptrs[_bi], seq_elems[_bi], idx64,
                           seq_kinded[_bi], boxed_context=True)
    # The proven-integer marks, scoped to the append: the helper refuses a
    # slot the appended expressions rebind through a nested
    # for/comprehension target (or a lambda/with/del/match).
    _append_nodes = []
    for _cnd in (gen0.conditions or []):
        _append_nodes.append(_cnd)
    _append_nodes.append(node.element)
    if node.kind == 'dict' and getattr(node, 'value', None) is not None:
        _append_nodes.append(node.value)
    _zip_marked = []
    if bare_target is None:
        for _mi2 in range(len(tgt_names)):
            _vn2 = tgt_names[_mi2]
            if (seq_proven[_mi2] and not _vn2.startswith('(')
                    and starred_slot_index([_vn2]) < 0):
                if _mark_loop_idx_int(gen, _vn2, gen._cname(_vn2), _append_nodes):
                    _zip_marked.append(gen._cname(_vn2))
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    for _uc in _zip_marked:
        gen._word_unmark_int_word(_uc)
    gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
    for _sn, _st in reversed(saved_slots):
        ginf._restore_binding(gen, _sn, _st)
    if bare_target is not None:
        if _bare_had_tst:
            gen._tuple_slot_types[bare_target] = _bare_old_tst
        elif bare_target in gen._tuple_slot_types:
            del gen._tuple_slot_types[bare_target]


def _gen_for_enumerate_str(gen, node, s_val: str, start_val: str | None) -> None:
    """`for i, c in enumerate(s)` where `s` is a plain `char *` string —
    iterate characters by codepoint, bounded by mojo_str_codepoint_len and read
    with mojo_char_at_str_cp (mirrors _gen_for_cstr), NOT the list accessors _gen_for_enumerate otherwise uses (which
    reinterpret the char* as a MojoList* and segfault). Value slot is `char`."""
    target = node.target
    # A SINGLE target (`for x in enumerate(s)`) binds the whole (index, char)
    # pair to x, as CPython does; only a tuple target names the pair's slots.
    # The lowering below reads the index and the character into internal
    # temps and builds the marked pair for `single_target` (see
    # `_emit_enumerate_pair`). Placing the bare name in the index slot was the
    # `for x in enumerate(...)` defect — x got the counter and the value was
    # dropped into an internal temp the user never saw.
    single_target = None
    if isinstance(target, str) and target.startswith('(') and target.endswith(')'):
        parts = [p.strip() for p in gen._split_top_level_comma(target[1:-1])]
    elif isinstance(target, str):
        if not for_target_is_tuple(target):
            single_target = _as_str(for_target_single_name(target)).strip()
            parts = ['_enum_i', '_enum_val']
        else:
            parts = [target, '_enum_val']
    else:
        build.comment(gen, "/* TODO: enumerate(str) non-string target */")
        return
    idx_var = parts[0] if len(parts) >= 1 else '_enum_i'
    val_var = parts[1] if len(parts) >= 2 else '_enum_val'

    gen._declare_var(idx_var, 'int64_t')
    if single_target is not None:
        _st_force = gimple_ctypes._declared_as_other(gen, single_target, 'MojoList *')
        gen._declare_var(single_target, 'MojoList *', force=_st_force)
        _register_bare_tuple_target(gen, single_target, ['int64_t', 'char *'])
    # Same rule as _gen_for_cstr (see its comment): iterating a str yields
    # 1-char STRINGS, so the value slot is `char *` too. It was `char`,
    # which made `for i, c in enumerate(s)` hand out character codes.
    if starred_slot_index([val_var]) >= 0 and single_target is None:
        # `for i, *rest in enumerate(s)`: the character's remainder is a
        # ONE-ELEMENT LIST (see `_gen_for_enumerate`'s identical arm).
        star_src = val_var
        gen._declare_var(starred_slot_name(val_var), 'MojoList *')
        val_var = gen._new_temp('char *')
    else:
        star_src = ''
        gen._declare_var(val_var, 'char *')
    cidx_var = gen._cname(idx_var)
    cval_var = gen._cname(val_var)

    len_t = gen._rt_call('int64_t', 'mojo_str_codepoint_len', [s_val])
    idx_t = gen._new_temp('int64_t')
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)
    if start_val is not None:
        disp_idx = gen._binop('int64_t', idx_t, '+', f"{start_val}")
        gen._copy(f"{cidx_var}", disp_idx)
    else:
        gen._copy(f"{cidx_var}", idx_t)
    # `mojo_char_at_str_cp(s, i)` rather than a `char`-taking helper: gimple
    # rejects a `char` argument outright, so `mojo_char_to_str(s[i])` is not
    # available — see _gen_for_cstr for the whole of it. Codepoint-indexed, to
    # match the codepoint bound above. The `_mojo_at_char` helper this used to
    # ask for is not requested any more: nothing here needs a pointer INTO the
    # string, and asking for it emitted a `static` definition no call site used.
    gen._rt_into(cval_var, 'mojo_char_at_str_cp', [s_val, idx_t])
    if single_target is not None:
        _pair = _emit_enumerate_pair(gen, cidx_var, cval_var, 'char *')
        gen._copy(f"{gen._cname(single_target)}", _pair)
    if star_src:
        # Iterating a `str` yields 1-char STRINGS, so the starred list's
        # element type is `char *` (see the declaration above). Mirrors
        # `_gen_for_cstr`'s identical arm.
        _emit_starred_slot_from_value(gen, starred_slot_name(star_src),
                                      'char *', cval_var, 'char *')
    _idx_marked = (False if single_target is not None else
                   _mark_loop_idx_int(gen, idx_var, cidx_var, node.body))
    gen._gen_loop_body(node.body)
    if _idx_marked:
        gen._word_unmark_int_word(cidx_var)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _gen_for_enumerate(gen, node):
    """Handle: for (idx, val) in enumerate(lst[, start]): ..."""
    lst_arg = node.iterable.args[0]
    lst_type, lst_val = gen.lower_expr(lst_arg)
    ggc._refuse_namedtuple_tuple_use(gen, lst_type, 'enumerating')
    lst_type = gen._get_actual_type(lst_type, lst_val)

    # `enumerate(lst, start)` — the optional 2nd arg was previously
    # silently dropped entirely (no arity check anywhere in this
    # function), so `for i, x in enumerate(items, 5):` compiled clean
    # but silently produced 0-based indices instead of 5-based ones —
    # a silent wrong-value bug, not a compile error (the compile-error
    # shape of this same gap showed up separately in the
    # comprehension-embedded `for` clause form; see
    # `_lower_comprehension`'s `is_enumerate` handling and
    # “CODEGEN_generator_function: Lib/gettext.py” root cause #2).
    # `idx_t` below stays the 0-based list-access index (used for
    # every `mojo_list_get_*` call); only the user-visible `cidx_var`
    # gets the start offset added.
    start_val = None
    _start_nodes = enumerate_start_nodes(node.iterable)
    if _start_nodes:
        _, start_raw = gen.lower_expr(_start_nodes[0])
        start_val = gen._cast('int64_t', start_raw)

    # PART 6 (2026-10-23, family S): `for i, byte in enumerate(s.bytes())` —
    # the argument is the hand-built bytes iterator, not a list local /
    # char* string / generator: every arm below would refuse or materialize
    # the struct pointer as a list (wrong). The elab seed filed the
    # siter_enum record for this outer call, so build the pair wrapper and
    # consume it through the in-TU struct-iter loop: its setjmp frame turns
    # the pair's StopIteration raise (which the inner bytes `___next__`
    # emits on exhaustion) into the loop exit, and its multi-target unpack
    # reads the pair's 2-slot (count, element) tuple from the same record.
    # The gate fires only for the registered `_SIterBytes *` type this pass
    # builds, so a non-siter argument behaves byte-identically to
    # pre-branch.
    if (gimple_ctypes.TypeLattice.is_siter_bytes(lst_type)
            and '_SIterBytes' in getattr(gen, '_intu_prereg_structs', ())
            and (for_target_is_tuple(node.target)
                 or (isinstance(node.target, str)
                     and _as_str(for_target_single_name(node.target)).strip().isidentifier()))):
        _start_v = start_val if start_val is not None else '0'
        _wp = gen._rt_call('_SIterEnumPair *', '_alloc__SIterEnumPair', [lst_val, f"{_start_v}"])
        _gen_for_struct_iter(gen, node.target, '_SIterEnumPair *', _wp,
                             node.body, node=node)
        return

    if gimple_ctypes.TypeLattice.is_generator(lst_type):
        api = gen._generator_var_api.get(lst_val)
        if api is not None:
            _gen_for_enumerate_generator(
                gen, node, lst_val, api, start_val,
                destroy_after=isinstance(lst_arg, gimple_ctypes.CallExpr))
            return
        gimple_ctypes._debug_note(
            'enumerate() over MojoGenerator* with no known api', lst_val)

    # `for i, x in enumerate(<fresh>)` consumes its operand only through this
    # loop, so the statement owns it, as `_gen_for_iter` makes the plain for
    # own its iterable. Placed after the generator arm, which frees its own
    # operand (`destroy_after`), and the bytes-iterator arm above, which
    # consumes a struct pointer no list free applies to.
    ginf.claim_loop_iterable_temp(gen, lst_arg, lst_val, lst_type, node.target)

    if gimple_ctypes.TypeLattice.is_cstr(lst_type):
        _gen_for_enumerate_str(gen, node, lst_val, start_val)
        return

    target = node.target
    # A SINGLE target (`for x in enumerate(lst)`) binds the whole (index,
    # element) PAIR to x, as CPython and this tree's interpreter do; putting
    # the user's name in the index slot and the value in an internal temp
    # was the `for x in enumerate(lst)` defect (x got the counter, the value
    # vanished). The lowering reads the pair's two halves into internal
    # temps and, at the end of each iteration, copies the marked pair built
    # by `_emit_enumerate_pair` into the user's target. Only a tuple target
    # names the pair's slots.
    single_target = None
    if isinstance(target, str) and target.startswith('(') and target.endswith(')'):
        # Use bracket-aware split to handle nested tuples like (i, (a, b, c))
        parts = gen._split_top_level_comma(target[1:-1])
    elif isinstance(target, str):
        if not for_target_is_tuple(target):
            single_target = _as_str(for_target_single_name(target)).strip()
            parts = ['_enum_i', '_enum_val']
        else:
            parts = [target, '_enum_val']
    else:
        build.comment(gen, "/* TODO: enumerate non-string target */")
        return

    idx_var = parts[0] if len(parts) >= 1 else '_enum_i'
    raw_val = parts[1] if len(parts) >= 2 else '_enum_val'

    # If the value part is itself a tuple like (a, b, c), use a temp for the element
    val_is_tuple = (isinstance(raw_val, str) and
                    raw_val.startswith('(') and raw_val.endswith(')'))
    # ...or a STARRED slot (`for i, *rest in enumerate(xs)`), which binds
    # the yielded pair's second half as a ONE-ELEMENT LIST. enumerate's pair
    # is synthesized slot by slot rather than sliced out of a row, so this is
    # the `_emit_starred_slot_from_value` shape, not `_emit_starred_slot_list`
    # — and without it the star reached the C declarator as
    # `int64_t *rest;` with a store through it, so `rest` read as 0.
    val_is_star = (isinstance(raw_val, str) and raw_val.strip().startswith('*')
                   and not val_is_tuple)
    if val_is_tuple:
        val_var = gen._new_temp('int64_t')
    elif val_is_star:
        # The temp that receives the value is minted BELOW, once the
        # sequence's element type is known — its C type has to match that
        # element, not be guessed here (`char *` for an int list is exactly
        # the "makes pointer from integer" this avoids).
        val_var = None
    else:
        val_var = raw_val

    # Ensure underlying list
    if gimple_ctypes.TypeLattice.is_list(lst_type):
        list_ptr = lst_val
        if lst_val in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, lst_val)):
            list_ptr = gen._coerce_to_type('int64_t', 'MojoList *', lst_val)
    else:
        # Same positive-list-evidence shortcut as `_gen_for_iter`, same
        # helper, same reason (`_boxed_list_ptr`): without it
        # `enumerate(<list param>)` materialized the param through the
        # dict/set/list dispatch into a FRESH temp that carries no element
        # type, so `for i, v in enumerate(xs)` read every value with
        # `mojo_list_get_int` and printed a list of floats as their raw
        # IEEE-754 bit patterns -- even though the identical program with a
        # bare `for v in xs:` was correct. See
        # CODEGEN_coro_yield_kind_unresolved_callsite.
        _lp_known = _boxed_list_ptr(gen, lst_type, lst_val)
        if _lp_known is not None:
            list_ptr = _lp_known
        else:
            # DESIGN.html R1/R5: dict/set materialization (`enumerate(d)`/
            # `enumerate(s)` — real Python semantics: a dict's KEYS, a set's
            # elements, not a reinterpret of the header) shares
            # _materialize_as_list with all()/any()/str.join()/bytes.join()/
            # shlex.join(); a genuinely-unknown boxed handle is now also
            # runtime-guarded (mojo_is_registered_dict/_set) there instead of
            # blindly assuming list.
            list_ptr = gen._materialize_as_list(lst_type, lst_val)

    elem = gen._elem_of(list_ptr)
    # The list's per-slot kinds, when the RUNTIME is the only one that knows
    # them (see `loop_elem_needs_kinded_read`): the value slot is then the
    # kinded word `mojo_list_get_boxed` answers and is declared `int64_t`,
    # never the promoted element type. `for i, v in enumerate(["", 0, None])`
    # read the int 0 as `""` and the None as `''` because the joined `char *`
    # element type is exact for slot 0 alone (containers/30).
    _kinded_elem = loop_elem_needs_kinded_read(gen, lst_val, list_ptr)
    gen._declare_var(idx_var, 'int64_t', force=not gimple_ctypes.TypeLattice.is_word_or_none(gimple_ctypes._var_of(gen, idx_var)))
    star_elem = None
    if val_is_star:
        # The starred slot is a LIST of what follows the index, not the
        # index's own slot type — declared by the emission below, which also
        # records its element type so `print(rest)` prints `[7]` and not a
        # pointer.
        gen._declare_var(starred_slot_name(raw_val), 'MojoList *')
        star_elem = elem if elem else 'int64_t'
        val_var = gen._new_temp({
            'str': 'char *', 'double': 'double'}.get(
                gimple_ctypes.TypeLattice.list_suffix(star_elem), 'int64_t'))
    elif not val_is_tuple:
        val_ctype = 'int64_t' if _kinded_elem else (elem if elem else 'int64_t')
        force = gimple_ctypes._declared_as_other(gen, val_var, val_ctype)
        gen._declare_var(val_var, val_ctype, force=force)
        # An element of a sequence whose element kind nothing recorded is a
        # word of unknown kind (see `_dyn_word_locals`): `f'{ct}'` over
        # `enumerate(params)` of an untyped `params` has to ask the runtime
        # whether `ct` is a string, or it renders the pointer's decimal.
        if (not elem or gimple_ctypes.TypeLattice.is_word(elem)) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, val_var)):
            gen._dyn_word_locals.add(_as_str(val_var))
    if single_target is not None:
        _st_force = gimple_ctypes._declared_as_other(gen, single_target, 'MojoList *')
        gen._declare_var(single_target, 'MojoList *', force=_st_force)
        _register_bare_tuple_target(gen, single_target, ['int64_t', val_ctype])
    # Writes go through _cname (a target named after a C keyword is
    # DECLARED renamed — see _gen_for_dict's identical note). `val_var` is
    # a fresh temp in the tuple case, so _cname is a no-op there.
    cidx_var = gen._cname(idx_var)
    cval_var = gen._cname(val_var)

    len64 = gen._new_temp('int64_t')
    len_t = gen._new_temp('int64_t')
    idx_t = gen._new_temp('int64_t')
    gen._rt_into(len64, 'mojo_list_len', [f"{list_ptr}"])
    gen._copy(len_t, len64)
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)

    if start_val is not None:
        disp_idx = gen._binop('int64_t', idx_t, '+', f"{start_val}")
        gen._copy(f"{cidx_var}", disp_idx)
    else:
        gen._copy(f"{cidx_var}", idx_t)

    suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, list_ptr))
    if val_is_tuple:
        # Get element as opaque int64_t for tuple unpacking below
        elem64 = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_ptr}", idx_t])
        gen._copy(f"{cval_var}", elem64)
        # Emit tuple unpacking: (a, b, c) = val_var — read each slot with
        # the accessor matching how the tuple was stored (get_str for
        # string tuples, get_int for boxed values), like _gen_for_list's
        # tuple branch; the old code read everything via get_int, so a
        # string tuple's char* slots became decimal pointers.
        inner = raw_val[1:-1].strip()
        tuple_vars = gen._split_top_level_comma(inner)
        tuple_ptr = gen._coerce_to_type('int64_t', 'MojoList *', val_var)
        # Per-slot inner types from the ONE shared rule: a `zip(...)` /
        # `enumerate(...)` result records a pair-spec LIST in
        # `_nested_elem_types`, and the single joined `pair_elem` this used
        # to read crashed `list_suffix` on it (`'list' object has no
        # attribute 'strip'`) -- and could not spell mixed inner slots
        # (`enumerate(zip(strs, ints))`) even where it did not crash.
        _slot_elems = _tuple_unpack_slot_elems(gen, list_ptr, len(tuple_vars))
        for vi, vname in enumerate(tuple_vars):
            if vname == '_':
                continue
            pair_elem = _slot_elems[vi] if vi < len(_slot_elems) else 'int64_t'
            suf_inner = gimple_ctypes.TypeLattice.list_suffix(pair_elem)
            force = gimple_ctypes._declared_as_other(gen, vname, pair_elem)
            gen._declare_var(vname, pair_elem, force=force)
            # AFTER the declaration, never before: `force` mints a fresh
            # `_shadowN_<name>` C identifier and re-points `_c_names` at it,
            # so a `_cname` captured first names the OLD variable. Real: a
            # loop target already typed `char *` by an earlier use, unpacked
            # from a runtime pair list (`for i, (a, b) in enumerate(pairs)`),
            # force-renamed `a` to an `int64_t` shadow while the store below
            # still wrote the ORIGINAL `char * a` — `a = mojo_list_get_int(...)`
            # uncast (-Wint-conversion), and the body read the never-assigned
            # shadow. See bug:CODEGEN_unpack_loop_var_unified_to_char_star_loses_slot_store_cast.
            cv = gen._cname(vname)
            if suf_inner == 'str':
                ts = gen._rt_call('char *', 'mojo_list_get_str', [tuple_ptr, f"{vi}"])
                if gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, vname, pair_elem)):
                    gen._copy(f"{cv}", ts)
                else:
                    ip = gen._cast('int64_t', ts)
                    gen._copy(f"{cv}", f"{ip}")
                    gen._actual_types[vname] = 'char *'
            elif gimple_ctypes.TypeLattice.is_double(suf_inner):
                ds = gen._rt_call('double', 'mojo_list_get_double',
                                  [tuple_ptr, f"{vi}"])
                vt_in = _var_spelling(gen, vname, pair_elem)
                if gimple_ctypes.TypeLattice.is_double(vt_in):
                    gen._copy(f"{cv}", ds)
                else:
                    gen._safe_coerce_emit('double', vt_in, ds, cv)
            else:
                if gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, vname, pair_elem)):
                    # The ONE shared unknown-kind slot bind
                    # (`loops_shared._emit_boxed_slot_bind`, see its
                    # docstring): the inner tuple's kinds row is the runtime
                    # truth and int 0 is the one ambiguous word, so the
                    # tagged read boxes the zero as the shared 'v' VALUE box
                    # and the marks make `is None` ask the box -- the bare
                    # word compared 0 with the None word and answered True
                    # for the integer 0 (the same defect
                    # bugs/CODEGEN_tuple_slot_is_none_nested fixes for the
                    # list/zip loops; this is the enumerate twin).
                    _emit_boxed_slot_bind(gen, cv, tuple_ptr, f"{vi}")
                else:
                    ti = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [tuple_ptr, f"{vi}"])
                    gen._safe_coerce_emit('int64_t', _var_spelling(gen, vname, pair_elem), ti, cv)
    elif val_is_star:
        # `rest = [<element>]` — the pair's second half, as a one-element
        # list. The element is read with the same per-element accessor rule
        # as every other slot here, then boxed by the shared helper (the
        # receiving temp's C type already matches `star_elem`, minted above).
        _se_suf = gimple_ctypes.TypeLattice.list_suffix(star_elem)
        if _se_suf == 'str':
            _sv = gen._rt_call('char *', 'mojo_list_get_str', [f"{list_ptr}", idx_t])
        elif gimple_ctypes.TypeLattice.is_double(_se_suf):
            _sv = gen._rt_call('double', 'mojo_list_get_double', [f"{list_ptr}", idx_t])
        else:
            _sv = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_ptr}", idx_t])
        gen._copy(f"{cval_var}", _sv)
        _emit_starred_slot_from_value(gen, starred_slot_name(raw_val),
                                      star_elem, cval_var, star_elem)
    elif _kinded_elem:
        # The slot's kind is a runtime fact: `mojo_list_get_boxed` answers a
        # bare int verbatim and every other kind as a box the body's print /
        # repr / arithmetic spell by kind. The target was declared `int64_t`
        # above for exactly this store.
        elem64 = gen._rt_call('int64_t', 'mojo_list_get_boxed', [f"{list_ptr}", idx_t])
        gen._word_mark_boxed(cval_var)
        gen._copy(f"{cval_var}", elem64)
    elif gimple_ctypes.TypeLattice.is_double(suf):
        gen._rt_into(cval_var, 'mojo_list_get_double', [f"{list_ptr}", idx_t])
    elif suf == 'str':
        temp_str = gen._rt_call('char *', 'mojo_list_get_str', [f"{list_ptr}", idx_t])
        if gimple_ctypes.TypeLattice.is_cstr(gen._type_of(val_var)):
            gen._copy(f"{cval_var}", temp_str)
        else:
            int_ptr = gen._cast('int64_t', temp_str)
            gen._copy(f"{cval_var}", f"{int_ptr}")
    else:
        elem64 = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_ptr}", idx_t])
        vt = gen._type_of(val_var)
        if vt and not gimple_ctypes.TypeLattice.is_word(vt):
            gen._safe_coerce_emit('int64_t', vt, elem64, cval_var)
        else:
            gen._copy(f"{cval_var}", elem64)

    if single_target is not None:
        _pair = _emit_enumerate_pair(gen, cidx_var, cval_var, val_ctype,
                                     kinded_value=_kinded_elem)
        gen._copy(f"{gen._cname(single_target)}", _pair)
    _idx_marked = (False if single_target is not None else
                   _mark_loop_idx_int(gen, idx_var, cidx_var, node.body))
    gen._gen_loop_body(node.body)
    if _idx_marked:
        gen._word_unmark_int_word(cidx_var)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)






def _gfd_flatten_target(gen, vn: str, acc: list) -> None:
    """Hoisted out of `_gen_for_dict` (recursive nested closure) — see
    `_gfl_declare_target_name`. `acc` (list) threaded and annotated."""
    if vn.startswith('(') and vn.endswith(')'):
        for _nv in gen._split_top_level_comma(vn[1:-1].strip()):
            _gfd_flatten_target(gen, _nv, acc)
    else:
        acc.append(vn)


def _list_slot_read_expr(ptr, i, slot_elem) -> tuple[str, str]:
    """`(ctype, C expression)` reading slot `i` of the list at `ptr` with the
    accessor `slot_elem` calls for. Module-level, not a closure nested in
    `_gen_for_list` beside its one caller: it captures nothing, and as a
    sibling of the closure that calls it the compiled compiler grouped the
    two into a shared env where the reference compiler did not."""
    suf_i = gimple_ctypes.TypeLattice.list_suffix(slot_elem)
    if suf_i == 'str':
        return 'char *', f"mojo_list_get_str ({_as_str(ptr)}, {i})"
    return 'int64_t', f"mojo_list_get_int_fast_lenient ({_as_str(ptr)}, {i})"


def _raw_list_elem_word(gen, list_ptr, idx_t):
    """The lenient loop-internal int read as a raw field load, for a list
    the caller has PROVEN real (see `_gen_for_list`'s `proven_real`).

    Identical element VALUES to `mojo_list_get_int_fast_lenient` for the
    only indexes `_gen_for_list` ever reads (cached-length loop indexes,
    always >= 0): a list emptied mid-loop (`clear`/`pop`/slice-delete
    set `len` to 0 and leave the slots stale -- `mojo_list_clear` zeroes
    nothing) reads 0, exactly the lenient twin's `len == 0` answer;
    otherwise `data[idx]` reads the stale slot past a shrunk list's end,
    exactly as the lenient twin does. A NULL list never reaches here
    (its cached length is 0, so the body is skipped) and a lazy range
    is excluded by the proof, not by a test in the loop.

    The `data` field is reloaded EVERY iteration (never hoisted into a
    pre-loop local): the body may append (realloc replaces `data`) or
    shrink the list, and reloading is both the semantics and -- measured
    in plain C against gcc-15's tree vectorizer (docs/gcc-limitations.md
    GCC-LIMIT-1, experiment C2/D) -- the shape the vectorizer accepts,
    where the lenient twin's conditional deferral call makes it refuse
    the loop outright ("statement clobbers memory"). The named-temp
    select is load-bearing: the same ternary written directly on
    `l->len`/`l->data[i]` is refused ("unsupported data-type") while
    this shape vectorizes.

    The slot load goes through the `_mojo_at_int64_t` helper + deref --
    the same idiom the regex group reads use -- because a textual
    `data[idx]` subscript is rejected by `-fgimple`'s strict parser in
    `__GIMPLE`-tagged bodies ("invalid operands in ternary operation";
    a bare subscript statement is "'indirect_ref' in gimple IL"), while
    the plain-C dump form accepts it. The helper is the TU's own
    emitted `p + n` function, which gcc inlines at optimisation levels
    where vectorisation is in play."""
    gen._ptr_helpers_needed.add('int64_t')
    data_t = gen._new_val('int64_t *', f"{list_ptr}->data")
    len_now = gen._new_val('int64_t', f"{list_ptr}->len")
    zero_t = gen._new_val('int64_t', '0')
    nonzero = gen._cmp(len_now, '!=', zero_t)
    slot_p = gen._rt_call('int64_t *', '_mojo_at_int64_t', [data_t, idx_t])
    load_t = gen._new_temp('int64_t')
    build.assign(gen, f'{load_t}', f'*{slot_p}')
    return gen._new_val('int64_t', f"{nonzero} ? {load_t} : {zero_t}")


def _gen_for_list(gen, var: str, it_val: str, body: list, shadow_name: str | None = None,
                   share_var_with_sibling_arm: bool = False,
                   proven_real: bool = False) -> int:
    # The `-> int` is load-bearing (770d216fc added `return len_t` for the
    # canonical-copy guards): unannotated, the whole-program link-mode
    # registration of the GimpleGen METHOD delegate resolved its return
    # `char *` (its body is a module-alias call whose type the whole-program
    # inference does not carry) while this definition returns the int64_t
    # `len_t` temp -- 13 `assignment to 'char *' from 'int64_t'` gcc errors
    # at the `gen._gen_for_list(...)` call sites in _gen_for_iter/
    # _gen_for_findall_loop (the emit_loops x13 self-host build wall,
    # measured a20n499 and again on ca1272479+). The single-module compile
    # inferred int64_t correctly, which is why only the whole-program
    # self-host build saw it. Every sibling `_gen_for_*` returns None and
    # needs no pin; this one is the only value-returning loop emitter.
    # `proven_real`: the caller has PROVEN `it_val` is a real MojoList --
    # never a lazy range (whose `data` slot holds MOJO_RANGE_MAGIC, so a
    # raw `data[idx]` read would dereference the magic as a pointer) and
    # never NULL-with-elements. Only then may the plain-int and tuple
    # element reads take `_raw_list_elem_word`'s raw field load instead
    # of the lenient twin (whose conditional slow-path call is what
    # makes gcc's tree vectorizer refuse the loop -- GCC-LIMIT-1). The
    # proof is per call site, audited against each producer:
    #   * fresh lists built by the runtime (`mojo_list_new` appends in
    #     the findall lowering, `mojo_dict_keys`/`mojo_dict_items`/
    #     `mojo_set_to_list`/`mojo_file_lines` results, a drained
    #     generator handle's list) -- real by construction, and the
    #     file/gen arms reach the loop only on their non-NULL branch;
    #   * the runtime-dispatched arms whose guard IS the proof
    #     (`mojo_is_registered_list` -- lazy ranges register only in
    #     the range registry, never the list one) and
    #     `mojo_iter_word`/`mojo_iter_boxed_list`, every arm of which
    #     returns a real list or raises.
    # Deliberately NOT proven: the direct `is_list(it_type)` site (a
    # range VARIABLE is typed `MojoList *` there and reaches this
    # function lazy) and `_boxed_list_ptr`'s element-evidence coercion
    # (compile-time element evidence is not a runtime kind proof -- the
    # file-handle arm beside it exists because the same evidence is
    # wrong for a file word). Those keep the lenient call exactly.
    # Handle tuple unpacking: for (a, b) in list_of_tuples — and the 1-tuple
    # `for (a,) in ...`, which unpacks too. `for_target_is_tuple` is what says
    # so: a parenthesised single NAME (`for (a) in ...`) binds the whole item
    # and must NOT be unpacked, and the two spellings differ by exactly one
    # comma that the parser now keeps (fire_compiler.py's "Unpacking-target
    # representation"). Reading the parens alone treated both as unpack, so
    # `for (a,) in [(1,)]` printed `1` where CPython prints `(1,)`.
    is_tuple = for_target_is_tuple(var)
    # Names bound BEFORE this loop's own declarations make the "fresh
    # target" test below: a fresh target gets a defined 0 word before the
    # loop, so reading it after an EMPTY loop answers that word instead of
    # the C variable's uninitialized contents (measured: `for x in v` over
    # `[]` with no prior `x` printed `[]` -- the empty list's own pointer
    # word leaking through the never-assigned local -- where the defined
    # answer is the 0/None word). A target bound before the loop is NOT
    # re-initialized: an empty loop leaves the previous binding intact,
    # CPython's rule.
    _fl_pre_vars = set(gen.var_types)
    # The pre-loop spelling/type of the target (and tuple leaves): if this
    # loop's declarations retype a bound target -- force-minting a fresh C
    # identifier -- the new variable is initialized from the old one below,
    # for the same empty-loop reason (a retyped shadow an empty loop never
    # stores through would otherwise read uninitialized).
    # Two str->str dicts keyed alike, NOT a dict of `(cname, ctype)` tuples: a tuple
    # value read back through `a, b = d[k]` boxes its slots in the compiled
    # compiler, so the cname compare below never saw the real spelling and the
    # retype init (`_shadow3_item = _shadow1_item;`, flow/33) was never emitted.
    _fl_pre_bind: dict = {}
    _fl_pre_cn: dict = {}
    _fl_pre_ct: dict = {}
    # `_as_str(var)` on the membership test too: `var in gen.var_types` on the
    # bare parameter missed in the compiled compiler, `_fl_pre_bind` stayed
    # empty and the retype init below was never emitted (flow/33: the missing
    # `_shadow3_item = _shadow1_item;`).
    if _as_str(var) in gen.var_types:
        _fl_pre_bind[_as_str(var)] = True
        _fl_pre_cn[_as_str(var)] = _as_str(gen._cname(var))
        _fl_pre_ct[_as_str(var)] = _as_str(_var_spelling(gen, var, 'int64_t'))
    if is_tuple:
        for _lv in for_target_names(var):
            # Keyed by BOTH spellings: a starred leaf is bound as `rest`
            # but named `*rest` in the target, and the starred-slot code
            # below looks the binding up stripped.
            for _lk in (_as_str(_lv), starred_slot_name(_as_str(_lv))):
                _lks = _as_str(_lk)
                if _lks in gen.var_types:
                    _fl_pre_bind[_lks] = True
                    _fl_pre_cn[_lks] = _as_str(gen._cname(_lks))
                    _fl_pre_ct[_lks] = _as_str(_var_spelling(gen, _lks, 'int64_t'))
    elem = None if is_tuple else gen._elem_of(it_val)
    # S6 (FIRE_TSOLVE_LOCALS=1, doc/TYPE_SOLVER.md): a plain list
    # loop whose element type nothing recorded declares its target `int64_t`
    # and reads it through the boxed accessor, even when the solver proves the
    # target a pointer (`for k in sorted(d.keys())` — the dict-key loops the
    # S6 shadow report measured REFINED). The solver's answer for the TARGET
    # is its element proof (every flow into it is the container's element), so
    # seeding it as the iterable's element type makes the declaration below
    # and the read accessor (`suf`) agree on it. Deliberately narrow: plain
    # (non-tuple) loops only; never a shared sibling dispatch arm (both arms
    # must declare the identical variable); never when a runtime kinds row
    # would take the boxed read anyway (its store casts through `int64_t`);
    # never a dict-items pair list (its element is the pair); never over a
    # callable-element list (the boxed read's fnptr arm); and only a pointer
    # answer (`_solver_loop_target_ctype` owns the flag/solver/key guards).
    # A local import, at the use site: funcs_shared is a middle module and
    # this backend module sits downstream of it in the import cycle the
    # `_gmi_slot_kind_long` note below describes.
    if not is_tuple and not share_var_with_sibling_arm:
        _elem_unknown = elem is None or _as_str(elem) == ''
        if not _elem_unknown and gimple_ctypes.TypeLattice.is_word(_as_str(elem)):
            _elem_unknown = True
        if _elem_unknown and it_val not in gen._dict_items_val_elems:
            if not gen._word_has_slot_kinds(it_val) and not gen._word_has_slot_kinds(_as_str(it_val)):
                if not gen._container_callable_ret.get(_as_str(it_val)):
                    import mojo.middle.funcs_shared as _funcs_shared
                    _solve_elem = _as_str(_funcs_shared._solver_loop_target_ctype(gen, _as_str(var)))
                    if _solve_elem and gimple_ctypes.TypeLattice.ends_in_star(_solve_elem):
                        elem = _solve_elem
                        _elem_put(gen, it_val, _solve_elem)
    if is_tuple:
        # Bracket-aware split (a naive `inner.split(',')` turned a nested
        # target like `(report_type, (old_mode, old_file))` into the bogus
        # name fragments `(old_mode` / `old_file)` — declared verbatim as
        # `int64_t (old_mode;` etc., hard C syntax errors; see
        # Lib/test/support/__init__.py's WindowsCleanup.__exit__).
        inner = var[1:-1].strip()
        var_names = gen._split_top_level_comma(inner)
        # A `*`-starred slot (`for first, *rest in ...`) binds the REMAINDER
        # as a LIST and shifts every slot after it, so it has to be found
        # BEFORE the declarations below decide what each slot is. See
        # `starred_slot_index` for why it is a position and not a name scan.
        star_idx = starred_slot_index(var_names)
        n_after = 0 if star_idx < 0 else len(var_names) - star_idx - 1
        # Declare each FLAT slot by its real per-slot element type, not a
        # blanket int64_t: _declare_var is deliberately first-decl-wins,
        # so pre-declaring int64_t here permanently locked every unpacked
        # target to int64_t before the per-slot analysis below (dict-
        # items key slot -> char*, etc.) ever ran — the body then saw
        # only a boxed pointer plus an _actual_types hint that not every
        # consumer consults (real: Apple/__main__.py's
        # `for slice_name, slice_parts in HOSTS[platform].items():`,
        # whose `CROSS_BUILD_DIR / slice_name` needs the key slot's real
        # char* at the `/` lowering). A nested parenthesized target is
        # not itself a variable — recurse so only its INNER names get
        # declared, as boxed int64_t (the body's nested-unpack recursion
        # assigns them from opaque boxed pairs, matching the pre-typed-
        # slots behavior for that shape).
        slot_elems = _tuple_unpack_slot_elems(gen, it_val, len(var_names))
        # No per-slot record of any kind for this iterable (not dict items,
        # no tuple slot types, no nested element type): an `int64_t` slot is
        # then a word whose kind only the runtime knows, and `str()`/f-strings
        # must ask it (`_dyn_word_locals`). `for n, r, p in
        # gimple_codegen._selfhost_syms(): f"{r} {n} ({p})"` emitted three
        # pointer decimals per forward declaration in the self-hosted compiler.
        # Membership, not `.get(it_val) is None`: a compiled `.get()` miss is the
        # truthy None box, so the record always looked present.
        _fl_no_slot_record = (it_val not in gen._dict_items_val_elems
                              and _as_str(it_val) not in gen._tuple_slot_types
                              and it_val not in gen._nested_elem_types)
        for _fli in range(len(var_names)):
            _fl_vn = _as_str(var_names[_fli])
            _fl_se = _as_str(slot_elems[_fli]) if _fli < len(slot_elems) else 'int64_t'
            if _fli == star_idx:
                # The starred slot holds a LIST OF the remaining elements,
                # so that is what it is declared as — and its element type
                # is recorded, because `print(rest)` must print `[2, 3]`
                # and not the pointer.
                _gfl_declare_target_name(gen, shadow_name,
                                         starred_slot_name(_fl_vn), 'MojoList *')
                if _fl_se and not gimple_ctypes.TypeLattice.is_word(_fl_se):
                    _elem_put(gen, starred_slot_name(_fl_vn), _fl_se)
                # Fresh starred slot: a defined empty list, not the
                # uninitialized MojoList* contents (see `_fl_pre_vars`).
                if starred_slot_name(_fl_vn) not in _fl_pre_vars:
                    gen._copy(gen._cname(starred_slot_name(_fl_vn)),
                              gen._call_expr('MojoList *', 'mojo_list_new', []))
                elif starred_slot_name(_fl_vn) in _fl_pre_bind:
                    _fl_retype_if_moved(gen, starred_slot_name(_fl_vn), 'MojoList *',
                                        _fl_pre_cn, _fl_pre_ct)
                continue
            _gfl_declare_target_name(gen, shadow_name, _fl_vn, _fl_se)
            if _fl_no_slot_record and gimple_ctypes.TypeLattice.is_word(_fl_se):
                gen._dyn_word_locals.add(_fl_vn)
            # Fresh slot: defined 0 word before the loop (see `_fl_pre_vars`).
            # Bound slot retyped by the declaration above: initialize the
            # new spelling from the old binding, same empty-loop reason.
            if _fl_vn.startswith('(') and _fl_vn.endswith(')'):
                for _nv in gen._split_top_level_comma(_fl_vn[1:-1].strip()):
                    if _as_str(_nv) not in _fl_pre_vars:
                        gen._cast_into(gen._cname(_nv), 'int64_t', '0')
                    elif _as_str(_nv) in _fl_pre_bind:
                        _fl_retype_if_moved(gen, _as_str(_nv),
                                            _as_str(_var_spelling(gen, _nv, 'int64_t')),
                                            _fl_pre_cn, _fl_pre_ct)
            elif _fl_vn not in _fl_pre_vars:
                gen._cast_into(gen._cname(_fl_vn),
                               _var_spelling(gen, _fl_vn, _fl_se or 'int64_t'), '0')
            elif _as_str(_fl_vn) in _fl_pre_bind:
                # `_as_str` on the key AND the compared spelling: `_fl_vn` is an untyped
                # loop word in the compiled compiler, where `in` / `!=` on it compared
                # addresses and the retype init (`_shadowN_x = _shadowM_x`) was never
                # emitted (flow/33_mixed_type_variable).
                _fl_retype_if_moved(gen, _as_str(_fl_vn),
                                    _as_str(_var_spelling(gen, _fl_vn, _fl_se or 'int64_t')),
                                    _fl_pre_cn, _fl_pre_ct)
    else:
        var_names = None
        _fl_ctype = _as_str(elem) if elem is not None else elem
        # A name the pre-pass marked conflicting (for/str reuse, etc.) has no
        # single C type; do not let a wrong element-type guess override the
        # boxed word the pre-pass chose.
        _fn = _as_str(getattr(gen, 'current_func_name', '') or '')
        _conf = (getattr(gen, '_multi_kind_locals', None) or {}).get(_fn)
        if (not share_var_with_sibling_arm and _conf
                and _as_str(var) in _conf):
            _fl_ctype = 'int64_t'
            elem = 'int64_t'
        # Same rebind hazard `_gen_for_set` documents and fixes: a loop
        # TARGET is not a read of an existing name, so `_declare_var`'s
        # first-decl-wins default is wrong here -- `for x in [1, 2]:`
        # followed by `for x in ['p', 'q']:` REBINDS x, and int/str element
        # domains coerce to genuinely different C types. Where the set path
        # hits a `gcc -fgimple` type-mismatch error (loud), a list of ints
        # then a list of strs shares the SAME int64_t-shaped C declaration
        # (a `char *` slot just gets stored through as if it were an
        # int64_t, since a str list element is read via a different
        # accessor than an int one) and compiles clean but prints pointer
        # decimals for the second loop -- a SILENT wrong value, exit 0.
        #
        # EXCEPT when `share_var_with_sibling_arm` is set: the caller is one
        # runtime-dispatched ARM of a SINGLE source-level `for` loop over a
        # statically-unknown dict-or-list value (`_gen_for_iter`'s
        # mojo_is_registered_dict/_list dual dispatch, only one arm ever
        # actually runs) -- not two separate loops rebinding the same name.
        # That call site's own comment is explicit that BOTH arms MUST
        # declare the identical variable so the dead arm's declaration is
        # accepted rather than rejected as a conflicting type; retyping
        # here would rename the list arm's `x` to a fresh shadow variable
        # while the REST of the (already-lowered-once) loop body keeps
        # referencing the original bare name, silently reading garbage
        # (measured: `add(x, 10)` inside such a loop body kept reading the
        # pre-rename `x`, never the shadow copy -- a hard `gcc -fgimple`
        # "makes integer from pointer without a cast" once the arms'
        # element types actually differed, str key vs int64 element).
        if share_var_with_sibling_arm and _fl_ctype is None:
            # In shared dispatch, ensure compatibility with dict arm
            if var not in gen.var_types:
                gen._declare_var(var, 'int64_t')
            _fl_ctype = _elem_name(gen.var_types.get(var)) or 'int64_t'
        _fl_retype = (not share_var_with_sibling_arm
                      and gimple_ctypes._declared_as_other(gen, var, _fl_ctype))
        gen._declare_var(var, _fl_ctype, force=(var == shadow_name) or _fl_retype)
        # ...unless the iterated list records its OWN per-slot kinds, in which
        # case the target is the BOXED word `mojo_list_get_boxed` produces and
        # must be declared int64_t. A heterogeneous list's tracked element
        # type is its PROMOTED one — 'double' for `[1, 2.5]` — so declaring
        # that here is exactly what made `for y in [1, 2.5]` store a box (or
        # a small int) into a `double` variable and print 4311182544.0. The
        # variable is only *stored* as an int64_t here; the body's use of it
        # resolves the box (gen._boxed_vals).
        if (not share_var_with_sibling_arm
                and (gen._word_has_slot_kinds(it_val)
                     or gen._word_has_slot_kinds(_as_str(it_val)))
                and (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var)))):
            gen._declare_var(var, 'int64_t', force=True)
        elif share_var_with_sibling_arm and (gen._word_has_slot_kinds(it_val)
                     or gen._word_has_slot_kinds(_as_str(it_val))):
            if (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var))):
                gen._declare_var(var, 'int64_t', force=True)
        # A list whose element kind nothing recorded yields words of unknown
        # kind (see `_dyn_word_locals`): `for pname in d[k]:` over a dict
        # value built from unpacked names has to stringify `pname` by asking
        # the runtime, or `key + '::' + pname` renders its address.
        # Not for a str-keyed `.items()` pair: its element is a MojoList * the
        # pair branch records (see `_pair_str_keyed`), so asking the runtime what
        # the word is would print the pair's address.
        _pair_target = (not is_tuple and it_val in gen._dict_items_val_elems
                        and it_val not in gen._dict_items_int_keys
                        and it_val not in gen._dict_items_mixed_keys)
        if ((not elem or gimple_ctypes.TypeLattice.is_word(elem))
                and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var)) and not _pair_target):
            gen._dyn_word_locals.add(_as_str(var))
            if shadow_name:
                gen._dyn_word_locals.add(_as_str(shadow_name))
        # AFTER every declaration above (each of which can re-type `var`) and
        # BEFORE the body is generated below, so a loop over `var` INSIDE the
        # body sees the inner element type. The doc's placement note.
        _carry_nested_elem_type(gen, var, it_val, _fl_ctype)
        # A loop over a kind-MIXED list of lists (`_nested_mixed_names`, seeded
        # from the call sites that disagree): each inner list may hold a
        # string or an int, so the target is a kinds-varying value. Marking it
        # makes the loop over the target read through `mojo_list_get_boxed`
        # (the `_maybe_kinds_vals` arm above and below), which answers each
        # slot by the kind the inner list recorded -- where the join used to
        # answer the int64_t default for all of them.
        if (not share_var_with_sibling_arm
                and _as_str(it_val) in gen._nested_mixed_names):
            gen._word_mark_slot_kinds(_as_str(var))
        # Fresh target (not bound before this loop): defined 0 word before
        # the loop, so an empty loop's post-loop read answers it instead of
        # uninitialized C contents (see `_fl_pre_vars`). Emitted after every
        # declaration/retype above, into the variable THEY settled on.
        # Bound target whose declaration above retyped it (a fresh
        # `_shadowN_` spelling): initialize that spelling from the old
        # binding, so an empty loop leaves the pre-loop value readable
        # under the new name (`x = "pre"; for x in []: pass; print(x)`
        # printed garbage -- the never-assigned shadow -- instead of "pre").
        if _as_str(var) not in _fl_pre_vars:
            gen._cast_into(gen._cname(var),
                           _var_spelling(gen, var, 'int64_t'), '0')
        elif _as_str(var) in _fl_pre_bind:
            _fl_retype_if_moved(gen, _as_str(var),
                                _as_str(_var_spelling(gen, var, 'int64_t')),
                                _fl_pre_cn, _fl_pre_ct)
    len64 = gen._new_temp('int64_t')
    len_t = gen._new_temp('int64_t')
    idx_t = gen._new_temp('int64_t')
    # Cast it_val back to MojoList* if it's stored as int64_t (from method call)
    list_ptr = it_val
    if it_val in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, it_val)):
        list_ptr = gen._coerce_to_type('int64_t', 'MojoList *', it_val)
    gen._rt_into(len64, 'mojo_list_len', [f"{list_ptr}"])
    gen._copy(len_t, len64)
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)
    if is_tuple:
        if proven_real:
            elem64 = _raw_list_elem_word(gen, list_ptr, idx_t)
        else:
            elem64 = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_ptr}", idx_t])
        # A BYTES element unpacks into its byte ints, as CPython does
        # (`for a, b in [b"xy"]` gives 120, 121): the target reads the list
        # the element unpacks to. Any other element is its own word, unchanged,
        # so this is the identity for every shape that is not a bytes value.
        unpack64 = gen._rt_call('int64_t', 'mojo_unpack_target_word', [elem64])
        tuple_ptr = gen._coerce_to_type('int64_t', 'MojoList *', unpack64)
        # Pick the accessor PER ELEMENT. The old branch read every slot
        # via mojo_list_get_str, which is right only for all-string pairs
        # — a dict.items() pair is [char* key, BOXED value] (the runtime
        # stores the value via append_int), so the boxed value slot read
        # as a string printed the char* pointer as a decimal address (the
        # self-hosted string pool emitted `static char * 35681302256`),
        # and the char* key was lost to a plain int64_t (print() used
        # %ld). dict-items keys are always strings; the value slot's type
        # comes from the dict's value type. Homogeneous tuple-literal
        # lists store every slot by the tuple's own element type
        # (_nested_elem_types). pair_elem is kept for the nested-target
        # recursion below; FLAT slot types come from slot_elems, resolved
        # once at the top of this function (same dict-items /
        # _tuple_slot_types / _nested_elem_types inputs — one computation
        # shared with the declarations there).
        pair_elem = gen._nested_elem_types.get(it_val, 'int64_t')
        # A registered `.items()` list carries it in ANY case: mojo_dict_items
        # (and _int) set the pair's per-slot kinds row from the dict slot's
        # setter, so the VALUE slot's word is only a true int when the slot
        # says kind 0 — a bool/None/double value read through the plain
        # accessor prints as its raw word (1/0 instead of True/None, a
        # double's IEEE bits instead of its decimal). `mojo_list_get_boxed`
        # answers 'i' slots with the identical raw word, so registering every
        # dict-items list here costs nothing for the int/struct/str cases.
        # (The `_maybe_kinds_vals` half covers the non-items mixed-kind
        # lists; checking BOTH keeps each site's registration meaningful for
        # the consumers that read only that set.)
        _tuple_boxed_slots = (gen._word_has_slot_kinds(it_val)
                              or gen._word_has_slot_kinds(_as_str(it_val))
                              or it_val in gen._dict_items_val_elems
                              or _as_str(it_val) in gen._dict_items_val_elems
                              # NOTHING has recorded this iterable's item
                              # slots (it arrived as a parameter or a call
                              # result), so the item may be a tuple that
                              # records its slots' kinds at RUNTIME -- a
                              # tuple literal of mixed kinds does, and its
                              # kinds row travels with the value through
                              # calls. The boxed reader answers an int slot
                              # with the identical word and every other slot
                              # by its kind, so it is right either way;
                              # without this `for k, v in pairs` over
                              # [("a", 1), ("b", None), ("c", "")] read the
                              # None as 0 and the "" as its address
                              # (`containers/20_dict_of_lists`).
                              or _fl_no_slot_record
                              # The iterable IS a list of tuple literals, and
                              # the record it carries is the all-int shape
                              # (`_tuple_slot_types_plain_int`): the static
                              # 'int' slot type is the literal's storage, not
                              # proof the word is never a box -- int 0 is the
                              # one ambiguous word, and the bare-word bind
                              # answered `a is None` True for it. The boxed
                              # reader boxes the zero as the shared 'v' VALUE
                              # box and the marks make every consumer ask the
                              # kind (bugs/CODEGEN_tuple_slot_is_none_nested).
                              or _tuple_slot_types_plain_int(gen, it_val))

        # An element whose shape nothing recorded may be a STRING, not the
        # pair the reads below assume: `for a, b in {"xy": 1}.keys()` read
        # the key's `char *` through `mojo_list_get_boxed` as if it were a
        # `MojoList *` (IndexError), and an int key crashed the same way.
        # Ask the element's KIND before unpacking it — but only where the
        # shape is genuinely unknown (the `_tuple_boxed_slots` inputs, minus
        # dict-items whose elements are pairs by construction, and minus a
        # shared sibling arm whose slots the dict arm already declared).
        # The runtime kinds row is the other half of the gate: a list with
        # NO row (a call's row-less list of tuples) falls through to the
        # reads below untouched, and a container (or an unclassified kind)
        # does the same. A str element unpacks its CHARACTERS (the
        # `_gen_for_dict` starless shape); an int/bool/float/None element
        # is CPython's TypeError, named per kind.
        _kind_dispatch_kd = (_tuple_boxed_slots
                             and not share_var_with_sibling_arm
                             and it_val not in gen._dict_items_val_elems
                             and _as_str(it_val) not in gen._dict_items_val_elems)
        _bb_list_kd = None
        _bb_done_kd = None
        if _kind_dispatch_kd:
            def _kd_raise_for_kind(ek, ch, tnm, bb_list):
                _kc_kd = gen._new_val('char', f"(char)'{ch}'")
                _isk_kd = gen._cmp(ek, '==', _kc_kd)
                _bb_r_kd = gen._new_bb()
                _bb_nx_kd = gen._new_bb()
                gen._cond_goto(_isk_kd, _bb_r_kd, _bb_nx_kd)
                gen._emit_label(_bb_r_kd)
                gen._emit_call('void', '', 'mojo_raise_type_error',
                               [('char *', gen._intern_string(
                                   f'cannot unpack non-iterable {tnm} object'))])
                gen._goto(bb_list)
                gen._emit_label(_bb_nx_kd)

            def _kd_exact_arity(cstr, expected):
                _cs_kd = gen._new_val('char *', f"(char *) {cstr}")
                _ln_kd = gen._rt_call('int64_t', 'mojo_strlen', [_cs_kd])
                _exp_kd = gen._new_val('int64_t', f"{expected}LL")
                _m0_kd = gen._new_val('int64_t', '0')
                _eq_kd = gen._cmp(_ln_kd, '==', _exp_kd)
                _bbok_kd = gen._new_bb()
                _bbbad_kd = gen._new_bb()
                gen._cond_goto(_eq_kd, _bbok_kd, _bbbad_kd)
                gen._emit_label(_bbbad_kd)
                gen._rt_void('mojo_raise_unpack_error',
                             [f'{_exp_kd}', f'{_ln_kd}', f'{_m0_kd}'])
                gen._goto(_bbok_kd)
                gen._emit_label(_bbok_kd)

            def _kd_bind_str_char(cstr, vn, pos, slot_elem):
                _cs_kd = gen._new_val('char *', f"(char *) {cstr}")
                _plus_kd = gen._binop('int64_t', _as_str(pos), '+', '1LL')
                if vn.startswith('(') and vn.endswith(')'):
                    _sub_kd = gen._rt_call('char *', 'mojo_cstr_slice',
                                           [_cs_kd, _as_str(pos), _plus_kd])
                    _subs_kd = gen._split_top_level_comma(vn[1:-1].strip())
                    _kd_exact_arity(_sub_kd, len(_subs_kd))
                    for _j_kd, _nn_kd in enumerate(_subs_kd):
                        _jp_kd = gen._new_val('int64_t', f"{_j_kd}LL")
                        _kd_bind_str_char(_sub_kd, _nn_kd, _jp_kd, 'int64_t')
                    return
                gen._declare_var(vn, slot_elem)
                cvn_kd = gen._cname(vn)
                vt_kd = _var_spelling(gen, vn, slot_elem)
                _chr_kd = gen._rt_call('char *', 'mojo_cstr_slice',
                                       [_cs_kd, _as_str(pos), _plus_kd])
                if gimple_ctypes.TypeLattice.is_cstr(vt_kd):
                    gen._copy(f"{cvn_kd}", _chr_kd)
                elif gimple_ctypes.TypeLattice.is_word(vt_kd):
                    _ip_kd = gen._cast('int64_t', _chr_kd)
                    gen._word_mark_boxed(cvn_kd)
                    gen._word_mark_boxed_container(cvn_kd)
                    gen._copy(f"{cvn_kd}", f"{_ip_kd}")
                else:
                    gen._safe_coerce_emit('char *', vt_kd, _chr_kd, cvn_kd)

            _bb_list_kd = gen._new_bb()
            _bb_str_kd = gen._new_bb()
            _bb_done_kd = gen._new_bb()
            _bb_kind_kd = gen._new_bb()
            # Registered-list first: a tuple element is a registered
            # `MojoList *` whether or not ANY kinds row survives on the
            # outer list (an all-'i' row is DROPPED by `mojo_list_set_kinds`
            # as it says nothing — `slot_kind`'s 'i' default is a guess for
            # a row-less list of tuples, and trusting it crashed
            # `list_tuples_call` shapes). Then the row's str kind, then the
            # word itself: a row-less str element is still a boxed `char *`
            # `mojo_boxed_is_str` recognizes. Only a row-carrying list's
            # remaining kinds may be named in a refusal; a row-less,
            # non-list, non-str element is an int word until proven
            # otherwise (the same default the boxed readers use), which is
            # CPython's TypeError for the int case this dispatch exists for
            # and a refusal instead of a garbage read for the rest.
            _kd_islist = gen._call_expr('int', 'mojo_is_registered_list',
                                        [('int64_t', elem64)])
            _bb_next1_kd = gen._new_bb()
            gen._cond_goto(_kd_islist, _bb_list_kd, _bb_next1_kd)
            gen._emit_label(_bb_next1_kd)
            _ek_kd = gen._call_expr('char', 'mojo_list_slot_kind',
                                    [('MojoList *', f"{list_ptr}"),
                                     ('int64_t', idx_t)])
            _kp_kd = gen._new_val('char', "(char)'p'")
            _isp_kd = gen._cmp(_ek_kd, '==', _kp_kd)
            _bb_next2_kd = gen._new_bb()
            gen._cond_goto(_isp_kd, _bb_str_kd, _bb_next2_kd)
            gen._emit_label(_bb_next2_kd)
            _kd_isstr = gen._call_expr('int', 'mojo_boxed_is_str',
                                       [('int64_t', elem64)])
            _bb_next3_kd = gen._new_bb()
            gen._cond_goto(_kd_isstr, _bb_str_kd, _bb_next3_kd)
            gen._emit_label(_bb_next3_kd)
            _kd_kinds = gen._rt_call('const char *', 'mojo_list_get_kinds',
                                     [f"{list_ptr}"])
            _kd_k64 = gen._to_int64('const char *', _kd_kinds)
            _kd_has = gen._cmp(_kd_k64, '!=', '0LL')
            _bb_row_kd = gen._new_bb()
            gen._cond_goto(_kd_has, _bb_row_kd, _bb_kind_kd)
            gen._emit_label(_bb_row_kd)
            _kd_raise_for_kind(_ek_kd, 'i', 'int', _bb_list_kd)
            _kd_raise_for_kind(_ek_kd, 'b', 'bool', _bb_list_kd)
            _kd_raise_for_kind(_ek_kd, 'd', 'float', _bb_list_kd)
            _kd_raise_for_kind(_ek_kd, 'n', 'NoneType', _bb_list_kd)
            gen._goto(_bb_list_kd)
            gen._emit_label(_bb_kind_kd)
            _kd_raise_for_kind(_ek_kd, 'i', 'int', _bb_list_kd)
            gen._goto(_bb_list_kd)
            gen._emit_label(_bb_str_kd)
            _estr_kd = gen._new_val('char *', f"(char *) {tuple_ptr}")
            if star_idx < 0:
                _kd_exact_arity(_estr_kd, len(var_names))
                for _i_kd, _vn_kd in enumerate(var_names):
                    _pos_kd = gen._new_val('int64_t', f"{_i_kd}LL")
                    _kd_bind_str_char(_estr_kd, _vn_kd, _pos_kd, slot_elems[_i_kd])
            else:
                _klen_kd = gen._rt_call('int64_t', 'mojo_strlen', [_estr_kd])
                _na_kd = gen._new_val('int64_t', f"{n_after}LL")
                if n_after:
                    _req_kd = gen._new_val('int64_t', f"{star_idx + n_after}LL")
                    _m2_kd = gen._new_val('int64_t', '2')
                    _short_kd = gen._cmp(_as_str(_klen_kd), '<', _req_kd)
                    _bbok2_kd = gen._new_bb()
                    _bbbad2_kd = gen._new_bb()
                    gen._cond_goto(_short_kd, _bbok2_kd, _bbbad2_kd)
                    gen._emit_label(_bbbad2_kd)
                    gen._rt_void('mojo_raise_unpack_error',
                                 [f'{_req_kd}', f'{_as_str(_klen_kd)}', f'{_m2_kd}'])
                    gen._goto(_bbok2_kd)
                    gen._emit_label(_bbok2_kd)
                for _i_kd, _vn_kd in enumerate(var_names):
                    if _i_kd == star_idx:
                        _stop_kd = _klen_kd
                        if n_after:
                            _stop_kd = gen._binop('int64_t', _as_str(_klen_kd),
                                                  '-', _na_kd)
                        _from_kd = gen._new_val('int64_t', f"{_i_kd}LL")
                        _emit_starred_slot_from_cstr(
                            gen, starred_slot_name(_as_str(_vn_kd)), _estr_kd,
                            _from_kd, _stop_kd)
                        continue
                    if _i_kd < star_idx:
                        _pos_kd = gen._new_val('int64_t', f"{_i_kd}LL")
                    else:
                        _off_kd = gen._new_val('int64_t',
                                               f"{_i_kd - star_idx - 1}LL")
                        _fe_kd = gen._binop('int64_t', _as_str(_na_kd), '-', _off_kd)
                        _pos_kd = gen._binop('int64_t', _as_str(_klen_kd), '-', _fe_kd)
                    _kd_bind_str_char(_estr_kd, _vn_kd, _pos_kd, slot_elems[_i_kd])
            gen._goto(_bb_done_kd)
            gen._emit_label(_bb_list_kd)

        def _emit_target_assign(ptr, vn, i, slot_elem, boxed_slots):
            """Assign slot `i` of the tuple at `ptr` to target name `vn` —
            which may itself be a parenthesized nested tuple target
            (`(old_mode, old_file)`), in which case the slot is read as an
            opaque boxed pair and recursively unpacked (one extra level is
            the realistic real-world shape; deeper nesting recurses
            identically)."""
            if vn.startswith('(') and vn.endswith(')'):
                rt, rv = _list_slot_read_expr(ptr, i, 'int64_t')
                nested_raw = gen._new_val(rt, rv)
                nested_ptr = gen._coerce_to_type(rt, 'MojoList *', nested_raw)
                nested_names = gen._split_top_level_comma(vn[1:-1].strip())
                for j, nn in enumerate(nested_names):
                    # The INNER tuple's per-slot kinds row is a runtime fact
                    # (the outer list's record can be absent/dropped or its
                    # static storage): box its non-str slots unconditionally,
                    # exactly as the zip/enumerate nested arms do. Passing the
                    # outer flag here left a depth-2 slot on the plain
                    # `mojo_list_get_int_fast_lenient` arm, where `a is None`
                    # compared the integer 0 with the None word.
                    _emit_target_assign(nested_ptr, nn, j, pair_elem, True)
                return
            gen._declare_var(vn, slot_elem)
            cvn = gen._cname(vn)
            suf = gimple_ctypes.TypeLattice.list_suffix(slot_elem)
            vt = _var_spelling(gen, vn, slot_elem)
            if suf == 'str':
                # `ptr` (this function's own PARAMETER), NOT the enclosing
                # `tuple_ptr` local: `_emit_target_assign` is a nested
                # closure, and the self-hosted backend's capture of
                # `tuple_ptr` came back NULL, so the slot read emitted
                # `mojo_list_get_str (0, 0)` instead of the real tuple
                # pointer — a real stage1-vs-stage2 `make bootstrap`
                # divergence (`bootstrap-validate.mojo`'s
                # `for path, base in sources:`).
                ts = gen._rt_call('char *', 'mojo_list_get_str', [_as_str(ptr), f"{i}"])
                if gimple_ctypes.TypeLattice.is_cstr(vt):
                    gen._copy(f"{cvn}", ts)
                else:
                    ip = gen._cast('int64_t', ts)
                    gen._copy(f"{cvn}", f"{ip}")
                    # Recover the real string type on later reads (print(),
                    # f-strings, method args) — otherwise the char* boxed
                    # into the int64_t loop var reads as %ld (decimal addr).
                    gen._actual_types[vn] = 'char *'
            elif gimple_ctypes.TypeLattice.is_double(suf):
                # A slot the record says is a raw double (`("a", 2.5)`):
                # read it with the double accessor, not the int one, whose
                # `_safe_coerce_emit('int64_t', 'double', ...)` turned the
                # uint64 slot bits into a numeric double (4.6e18 for 2.5).
                # `_tuple_elem_value` already did this for tuple unpacking;
                # the loop-target twin reads `slot_elems` from the same
                # `_elem_tuple_slots` record and must apply the same rule.
                ds = gen._rt_call('double', 'mojo_list_get_double', [_as_str(ptr), f"{i}"])
                if gimple_ctypes.TypeLattice.is_double(vt):
                    gen._copy(f"{cvn}", ds)
                else:
                    gen._safe_coerce_emit('double', vt, ds, cvn)
            elif boxed_slots and gimple_ctypes.TypeLattice.is_word(vt):
                # The tuples of this list record their own per-slot kinds (what a call through
                # a function value yielded: a None, a string, a float beside an int): the ONE
                # shared unknown-kind slot bind (`loops_shared._emit_boxed_slot_bind`, see its
                # docstring for the read and the three marks) -- the tagged read answers an 'i'
                # slot with its identical bare word (zero excepted, as the shared 'v' VALUE
                # box), a str/container slot with its box/pointer, and the maybe-none mark is
                # what makes `a is None` on this target ask the box instead of comparing the
                # word with 0 (the integer 0 answered True there). The boxed_container mark is
                # the container-kind dispatch renderer that knows a dict from an int -- a
                # nested container slot comes back as its bare POINTER, and
                # `mojo_cstr_or_int_str`'s only container arm is a LIST, so without it a dict
                # value in `sorted(kwargs.items())` printed as its address
                # (`funcs/26_kwargs_sorted_items`).
                _emit_boxed_slot_bind(gen, cvn, ptr, f"{i}")
            else:
                raw = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_as_str(ptr), f"{i}"])
                if gimple_ctypes.TypeLattice.is_word(vt):
                    gen._copy(f"{cvn}", raw)
                else:
                    gen._safe_coerce_emit('int64_t', vt, raw, cvn)

        # A starred slot's own bounds, and the slots after it, depend on the
        # item's RUNTIME length (`a, *mid, z` over a 4-item row gives
        # `mid == [2, 3]`), so with a star in the target the length is read
        # once and the trailing slots are counted from its end. No star: the
        # indices stay the literal slot numbers they always were.
        # A STARLESS target has an exact arity: CPython raises ValueError
        # ("too many" / "not enough values to unpack") when the element's
        # length differs, and the slot reads below would silently bind a
        # prefix (`for a, b in [(1, 2, 3)]` printed `1 2`) or read past the
        # end of a short element. The starred arm's bounds are its own
        # (`n_after`) and are not checked here.
        if star_idx < 0:
            _alen = gen._rt_call('int64_t', 'mojo_list_len', [_as_str(tuple_ptr)])
            _areq = gen._new_val('int64_t', f"{len(var_names)}LL")
            _am0 = gen._new_val('int64_t', '0')
            _aeq = gen._cmp(_as_str(_alen), '==', _as_str(_areq))
            _abok = gen._new_bb(); _abbad = gen._new_bb()
            gen._cond_goto(_aeq, _abok, _abbad)
            gen._emit_label(_abbad)
            gen._rt_void('mojo_raise_unpack_error',
                         [_as_str(_areq), _as_str(_alen), _as_str(_am0)])
            gen._goto(_abok)
            gen._emit_label(_abok)
        item_len = None
        if star_idx >= 0:
            item_len = gen._rt_call('int64_t', 'mojo_list_len', [_as_str(tuple_ptr)])

        for i, vn in enumerate(var_names):
            if i == star_idx:
                # `rest` gets everything from the star's position up to the
                # slot before the first slot after it — `mojo_list_len` minus
                # the number of trailing slots.
                stop = item_len
                if n_after:
                    _n = gen._new_val('int64_t', f"{n_after}LL")
                    stop = gen._binop('int64_t', f"{item_len}", '-', _n)
                _emit_starred_slot_list(gen, tuple_ptr,
                                        starred_slot_name(_as_str(vn)),
                                        f"{i}LL", stop, slot_elems[i])
                continue
            slot_i = i
            if star_idx >= 0 and i > star_idx:
                _base = gen._binop('int64_t', f"{item_len}", '-', f"{n_after}LL")
                _off = gen._new_val('int64_t', f"{i - star_idx - 1}LL")
                slot_i = gen._binop('int64_t', _base, '+', _off)
            if vn.startswith('(') and vn.endswith(')'):
                _emit_target_assign(tuple_ptr, vn, slot_i, 'int64_t', False)
                continue
            _emit_target_assign(tuple_ptr, vn, slot_i, slot_elems[i], _tuple_boxed_slots)
        if _kind_dispatch_kd:
            gen._emit_label(_bb_done_kd)
    else:
        cvar = gen._cname(var)
        suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, it_val))
        # A list that records its OWN per-slot kinds (a `struct.unpack` of a
        # format that mixes int and float, a heterogeneous list literal) is
        # read through the runtime, which boxes a float slot so the loop
        # variable can BE a float instead of its raw IEEE-754 bits —
        # `for x in struct.unpack('<if', buf): print(x)` printed
        # 4607182418800017408 for 1.0, and `for y in [1, 2.5]` printed 1.0
        # for the int. Checked BEFORE the uniform-suffix branches on purpose:
        # a heterogeneous list's tracked element type is the promoted one
        # ('double' for `[1, 2.5]`), which is exactly the answer that is
        # wrong for its other slots. A list with no kinds of its own takes
        # the identical accessor it always did and yields the identical
        # word, so this costs only a set membership test at compile time.
        # A list whose element type the codegen does not know (it came back from a call, so no `_elem_types` entry
        # follows it) may hold doubles. The plain int read returns their raw IEEE bits (`for i in o.read(): print(i)`
        # printed 4609434218613702656 for 1.5). The boxed read answers each slot by the kind the list recorded, and a
        # list with no kinds row yields the same word as the plain read, so the boxed read is the safe one here.
        _unknown_elem = (not is_tuple and _as_str(it_val) not in gen._elem_types
                         and _as_str(list_ptr) not in gen._elem_types)
        _mkv = (gen._word_has_slot_kinds(it_val)
                or gen._word_has_slot_kinds(list_ptr)
                or _unknown_elem)
        # A STR-KEYED `.items()` list is a list of (key, value) PAIRS, each a
        # MojoList *: its element is known to be a pair, so the single-name
        # target is that pointer and not a box of unknown kind. The pair branch
        # below records it as a MojoList * (see `_pair_str_keyed`); a boxed
        # target here made `print(v)` print the pair's address as an integer.
        if (not is_tuple and it_val in gen._dict_items_val_elems
                and it_val not in gen._dict_items_int_keys
                and it_val not in gen._dict_items_mixed_keys):
            _mkv = False
        if _mkv:
            # The TAGGED read: an int slot comes back as an integer VALUE box
            # ('v'), so a target that is passed on to an untyped consumer
            # (`describe(item)`, an `isinstance(item, int)` in the callee) can
            # answer what it is. The plain read leaves the int bare, where 0 is
            # also the NULL/None word (containers/05). Every consumer of a loop
            # target already dispatches by this mark.
            #
            # EXCEPT a list this compile recorded as holding CALLABLES: an
            # int slot there holds a FUNCTION POINTER (a lambda lowers to
            # one), and boxing it as an integer VALUE handed the caller the
            # box's address as the callee -- SIGBUS in `mojo_fnptr_call_N`
            # (`apply_all(ops, 0, 0)` over a list of lambdas,
            # funcs/07_lambda_in_list). The plain read leaves that word.
            if (gen._container_callable_ret.get(_as_str(it_val))
                    or gen._container_callable_ret.get(_as_str(list_ptr))):
                elem64 = gen._rt_call('int64_t', 'mojo_list_get_boxed',
                                      [f"{list_ptr}", idx_t])
            else:
                elem64 = gen._rt_call('int64_t', 'mojo_list_get_boxed_tagged',
                                      [f"{list_ptr}", idx_t])
            # The loop TARGET is a new name, not a read of an existing one,
            # so it is the cname that the print/str resolution is keyed on
            # (gen._boxed_vals).
            gen._word_mark_boxed(cvar)
            gen._actual_types.pop(_as_str(cvar), None)
            gen._actual_types.pop(_as_str(var), None)
            if share_var_with_sibling_arm:
                # The dispatch arm of a loop over a word of unknown type: a
                # slot may be a float box or a bare int, and arithmetic on the
                # target must pick the int or the double answer by the box's
                # kind at run time (`_tagged_arith_select`). Without the tag a
                # boxed target is read as a double, so `x + 1` over `[10, 20]`
                # printed 11.0.
                gen._word_mark_tagged(cvar)
            build.assign(gen, f'{cvar}', f'(int64_t) {elem64}')
        elif gimple_ctypes.TypeLattice.is_double(suf):
            gen._rt_into(cvar, 'mojo_list_get_double', [f"{list_ptr}", idx_t])
        elif suf == 'str':
            # mojo_list_get_str returns char*, but var might be int64_t
            # Use a temp to handle the conversion
            temp_str = gen._rt_call('char *', 'mojo_list_get_str', [f"{list_ptr}", idx_t])
            # If var is int64_t, cast the char* to it; otherwise assign directly
            if gimple_ctypes.TypeLattice.is_cstr(gen._type_of(var)):
                gen._copy(f"{cvar}", temp_str)
            else:
                # Cast char* to int64_t (opaque pointer storage)
                int_ptr = gen._cast('int64_t', temp_str)
                gen._copy(f"{cvar}", f"{int_ptr}")
        else:
            if proven_real:
                elem64 = _raw_list_elem_word(gen, list_ptr, idx_t)
            else:
                elem64 = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{list_ptr}", idx_t])
            var_type = gen._type_of(var)
            if not gimple_ctypes.TypeLattice.is_word(var_type):
                gen._safe_coerce_emit('int64_t', var_type, elem64, cvar)
            else:
                # The loop var is (or was first declared as) a plain int64_t
                # box even when the list's tracked element type is a struct
                # pointer (e.g. `s` first used as an int64_t elsewhere, then
                # `for s in self._imported_typedef_structs` — _declare_var is
                # first-decl-wins). Casting to `(elem)` here — a struct
                # pointer — into an int64_t-typed var is a hard "makes
                # integer from pointer" error. Keep it boxed: the member
                # access on it goes through the runtime tag dispatch.
                build.assign(gen, f'{cvar}', f'(int64_t) {elem64}')
    # `for item in <d.items()>:` binds ONE var to the whole [key, value]
    # pair — record it (with the dict's value type) so `item.key` /
    # `item.value` in the body read the right slot with the right
    # accessor instead of falling to the generic dynamic getattr. Scoped
    # to this loop body only, and restored after, so a same-named var in
    # an enclosing/sibling scope is unaffected.
    # No try/finally: a raise abandons the whole compile and this
    # GimpleGen instance (see gen_func's identical reasoning), and
    # try/except in a self-hosted method has broken this codegen's own
    # return-type inference before.
    _is_pair_var = (not is_tuple) and (it_val in gen._dict_items_val_elems)
    _had_pair = _is_pair_var and var in gen._dict_item_pair_vars
    _saved_pair = gen._dict_item_pair_vars.get(var, '')
    # The pair IS a 2-element `MojoList` — slot 0 the key (always a string;
    # `mojo_dict_items` appends it with append_str) and slot 1 the dict's own
    # value type — and the variable carried no evidence of that, so
    # `print(v)` / `str(v)` / an f-string reached the scalar `mojo_str_from_int`
    # path with a `MojoList *` in hand and printed the pair's HEAP ADDRESS: a
    # different decimal every run, which is also exactly what breaks
    # bootstrap's stage2-vs-stage3 byte-identity check. Recording the two slot
    # ctypes is the same evidence a tuple literal records, and it is what
    # routes the value to the kinds-aware `mojo_repr_list_kinds`. See
    # CODEGEN_dict_items_pair_valued_loop_var_prints_as_pointer.
    _pcv = gen._cname(var) if _is_pair_var else ''
    _saved_pc = ((gen._elem_types.get(_pcv),
                  gen._struct_slot_kinds.get(_pcv),
                  gen._actual_types.get(_pcv))
                 if _is_pair_var else None)
    # The pair IS a 2-element `MojoList` — slot 0 the key, slot 1 the dict's
    # own value type — and the variable carried no evidence of that, so
    # `print(v)` / `str(v)` / an f-string reached the scalar `mojo_str_from_int`
    # path with a `MojoList *` in hand and printed the pair's HEAP ADDRESS: a
    # different decimal every run, which is also exactly what breaks
    # bootstrap's stage2-vs-stage3 byte-identity check. Recording the two slot
    # ctypes is the same evidence a tuple literal records, and it is what
    # routes the value to the kinds-aware `mojo_repr_list_kinds`. See
    # CODEGEN_dict_items_pair_valued_loop_var_prints_as_pointer.
    #
    # STR-KEYED dicts only. An Int-keyed dict's pair slot 0 is an integer word,
    # so both slots come out `'int'` and `_struct_slot_kind_bytes` declines a
    # UNIFORM kind row by design (a uniform `struct.unpack` format is already
    # exact under its uniform helper; a pair is not, and that uniform case is
    # a separate piece of missing evidence — the same one `v.value` on a
    # container-valued dict needs). A runtime-kinded key domain is the same
    # shape: slot 0 is an int64_t word, so it takes the int-pair route below.
    _pair_str_keyed = (_is_pair_var and it_val not in gen._dict_items_int_keys
                       and it_val not in gen._dict_items_mixed_keys)
    if _is_pair_var:
        gen._dict_item_pair_vars[var] = gen._dict_items_val_elems[it_val]
    if _pair_str_keyed:
        _elem_put(gen, _pcv, 'MojoList *')
        # `_gmi_slot_kind_long` is imported HERE, at its one use site, rather
        # than at the top of this file, and that is the layering rule rather
        # than a style choice: a top-level `from mojo.backend_gimple.emit_infra
        # import ...` here begins the import chain in the wrong direction.
        # `emit_infra` imports `gimple_codegen` at its own top level (it has
        # to — it is the module the shims hang off), and `gimple_codegen`
        # imports THIS module, so a first-import of `emit_infra` would re-enter
        # it half-built and die on the name:
        #
        #   ImportError: cannot import name '_gmi_slot_kind_long' from
        #   partially initialized module 'mojo.backend_gimple.emit_infra'
        #
        # which makes `mojo.backend_gimple.emit_infra` unable to be a process's
        # first `mojo.*` import — and that module is explicitly NOT exempt from
        # `test_suite.py`'s load-order check, because the backend sits
        # downstream of `gimple_codegen` so every one of them is reachable
        # first. The re-entrancy the OTHER direction causes is already here and
        # already works; what has to stay away is the edge that starts the
        # chain. Same rule and same precedent as
        # `emit_funcs._struct_method_qualifier` and the eight middle modules
        # that exemption list names.
        from mojo.backend_gimple.emit_infra import _gmi_slot_kind_long
        gen._struct_slot_kinds[_pcv] = ['str', _gmi_slot_kind_long(
            gen._dict_items_val_elems[it_val])]
        # The loop variable is declared `int64_t` and holds the pair's handle,
        # so `print`'s boxed-int64 arm has to be told what the box holds —
        # `_get_actual_type` reads this table and it is what turns that arm
        # into the list-repr route.
        gen._actual_types[_pcv] = 'MojoList *'
    # `item.key` reads slot 0 as an integer when the pairs came from an
    # Int-keyed dict; scoped to the body like the pair var itself.
    _int_pair = _is_pair_var and (it_val in gen._dict_items_int_keys
                                  or it_val in gen._dict_items_mixed_keys)
    _had_int_pair = var in gen._dict_item_int_key_vars
    if _int_pair:
        gen._dict_item_int_key_vars.add(var)
    else:
        gen._dict_item_int_key_vars.discard(var)
    gen._gen_loop_body(body)
    if _is_pair_var:
        if _had_pair:
            gen._dict_item_pair_vars[var] = _saved_pair
        else:
            gen._dict_item_pair_vars.pop(var, None)
    if _pair_str_keyed:
        # Same scoping discipline as the pair-var registration above: these
        # three describe THIS loop's target, and a same-named variable in an
        # enclosing or sibling scope is a different value.
        for _tbl, _k, _v in ((gen._elem_types, _pcv, _saved_pc[0]),
                             (gen._struct_slot_kinds, _pcv, _saved_pc[1]),
                             (gen._actual_types, _pcv, _saved_pc[2])):
            if _v is None:
                _tbl.pop(_k, None)
            else:
                _tbl[_k] = _v
    if _had_int_pair:
        gen._dict_item_int_key_vars.add(var)
    else:
        gen._dict_item_int_key_vars.discard(var)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)
    # The cached iteration count, for a caller that lowers several arms of
    # one source loop and must tell "this arm bound the target" (count > 0)
    # from "empty arm, target untouched" -- the generic dispatch's
    # canonical post-loop words (`_emit_canon_copies`). Every other caller
    # ignores it.
    return len_t


def _gen_for_str(gen, var: str, it_val: str, body: list, shadow_name: str | None = None):
    gen._declare_var(var, 'char *', force=(var == shadow_name)
                     or (not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, var, 'char *'))))
    len64 = gen._new_temp('int64_t')
    len_t = gen._new_temp('int64_t')
    idx_t = gen._new_temp('int64_t')
    gen._rt_into(len64, 'mojo_str_codepoint_len', [f"mojo_str_data({it_val})"])
    gen._copy(len_t, len64)
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)
    gen._rt_into(gen._cname(var), 'mojo_char_at_str_cp', [f"mojo_str_data({it_val})", idx_t])
    gen._gen_loop_body(body)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _gen_for_bytes(gen, var: str, it_val: str, body: list):
    """`for x in b:` where `b` is a `MojoBytes *` — x is an int 0-255.
    Mirrors _gen_for_cstr's index-loop shape over mojo_bytes_len/_get."""
    gen._declare_var(var, 'int64_t', force=(not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var, 'int64_t'))))
    len_t = gen._rt_call('int64_t', 'mojo_bytes_len', [it_val])
    idx_t = gen._new_temp('int64_t')
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)
    byte_t = gen._rt_call('int64_t', 'mojo_bytes_get', [it_val, idx_t])
    gen._copy(f"{gen._cname(var)}", byte_t)
    gen._gen_loop_body(body)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _gen_for_memoryview(gen, var: str, it_val: str, body: list):
    """`for x in mv:` — x is an int (1-D byte view). Same index-loop shape
    as _gen_for_bytes over mojo_memoryview_len/_get."""
    gen._declare_var(var, 'int64_t', force=(not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var, 'int64_t'))))
    len_t = gen._rt_call('int64_t', 'mojo_memoryview_len', [it_val])
    idx_t = gen._new_temp('int64_t')
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)
    byte_t = gen._rt_call('int64_t', 'mojo_memoryview_get', [it_val, idx_t])
    gen._copy(f"{gen._cname(var)}", byte_t)
    gen._gen_loop_body(body)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _gen_for_cstr(gen, var: str, it_val: str, body: list):
    """`for c in s:` where `s` is a plain `char *` (this codegen's usual
    representation for an ordinary Python str local — MojoStr* is a
    separate, less common wrapped-string type _gen_for_str already
    handles). Was COMPLETELY UNSUPPORTED: no `it_type == 'char *'`
    branch existed anywhere in _gen_for_iter's dispatch, so any such
    loop silently fell through to the generic "unsupported iterable"
    fallback (mojo_unsupported_iter — the body runs ZERO times, no
    error). A striking real consequence: fire_compiler.py's own
    `_process_nested_tstrings` computes `needs_brace_aware_scan =
    any(c in ('t','T','f','F') for c in prefix)` — a generator
    expression over exactly this shape — which therefore ALWAYS
    evaluated empty/False once self-hosted, so every self-hosted-
    compiled f/t-string permanently took the "ordinary string" plain-
    scan fallback instead of the intended brace-aware placeholder
    path. That fallback still extracts the right CONTENT (found while
    chasing make bootstrap's verify byte-identity failures: the
    f-string prefix-doubling bug turned out to be `del`'s own
    unimplemented-DelStmt gap, unrelated to this one) but skips the
    placeholder substitution entirely, so every token's `col` after an
    f/t-string in a self-hosted-compiled dump was computed against the
    literal's real (longer) length instead of the short placeholder's,
    permanently diverging from the interpreted stage1 dump's columns.
    Mirrors _gen_for_str's identical index-loop shape: codepoint bound
    (mojo_str_codepoint_len) and codepoint element (mojo_char_at_str_cp).
    """
    # The target is a ONE-CHARACTER STRING, not a character code. Python
    # iterates a str into strs, so `for c in s` binds `c` to `'a'`, and
    # every real use of it treats it as one: `c in "aeiou"`, `c == " "`,
    # `d[c] = i`, `"".join(...)`, `c.upper()`. Declaring the target `char`
    # and assigning the raw code made all of those compare/print a NUMBER
    # — `set("hello world")` came back as [32, 100, 101, ...] and a
    # `sorted(set(text))` vocab keyed by integer codes stopped matching the
    # strings a later `text` iteration produced, so `c not in stoi` raised
    # KeyError for characters that were demonstrably in the vocab.
    # `mojo_char_to_str` is the existing 1-char-C-string helper; using it
    # also fixes the f-string-prefix case this loop was added for
    # (`any(c in ('t','T','f','F') for c in prefix)`), which compares the
    # target against 1-char STRING literals and so could never match a
    # code.
    gen._declare_var(var, 'char *', force=(not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, var, 'char *'))))
    # The bound is the CODEPOINT count, the same unit `mojo_char_at_str_cp`
    # indexes in. `mojo_strlen` is a byte count: on any multi-byte character
    # (`é`, or the NUL's C0 80 pair) it ran the loop past the last character
    # and bound `''` as a phantom element (GIR self-host worklist part 5 part 2).
    len_t = gen._rt_call('int64_t', 'mojo_str_codepoint_len', [it_val])
    idx_t = gen._new_temp('int64_t')
    gen._cast_into(idx_t, 'int64_t', '0')

    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx_t, len_t, bb_cond, bb_body, bb_post, bb_after, True)
    gen._rt_into(gen._cname(var), 'mojo_char_at_str_cp', [it_val, idx_t])
    gen._gen_loop_body(body)
    gen._loop_tail(idx_t, bb_cond, bb_post, bb_after, True)


def _gen_for_dict(gen, var: str, it_val: str, body: list, shadow_name: str | None = None,
                  int_keys: bool = False, split_key: bool = True,
                  mixed_keys: bool = False):
    """for k in dict — iterates over keys as char *.

    `split_key=False` is the boxed runtime-dispatch call site only: there the
    iterable's type is unknown, BOTH a dict arm and a list arm are emitted,
    and the ONE shared body was written for the list arm. A tuple target's
    non-key slots must then keep the pre-split shape (slot 0 the key, the
    rest int64_t) and the pre-split binding, or the body's own list stores
    (`dirnames[:] = ...` in build_stdlib_dylib's os.walk loop) see their
    shared variable first-declared `char *` and are refused as
    slice-assignment to a string. That refusal cascaded: the import fell
    back to source, the closure re-compiled, and a global whose inferred
    type differed between passes (`RUNTIME = os.path.join(...)`) registered
    a second, conflicting struct field ("duplicate member 'RUNTIME'"). A
    loop that KNOWN-Y iterates a dict (the direct `MojoDict *` arms) splits
    the key into characters, the CPython shape.

    `mixed_keys` is the caller saying the key domain is a RUNTIME fact (the
    `mixed` marker, or a dict no tracked name describes): a tuple target —
    starless or starred — then asks each slot's key OBJECT first
    (`mojo_dict_iter_unpack_list`) and unpacks the tuple when the key is a
    container, because iterating a dict yields its keys and a tuple key is
    itself iterable — the key TEXT is a `T1...` content spelling whose length
    says nothing about the tuple. A starred target's middle is a list of
    boxed words (`_emit_starred_slot_list(boxed=True)`), and its text
    fallback's characters are dispatched words too. Slots are word-typed and runtime-dispatched in that mode, the
    same binding `_gen_for_list`'s no-slot-record arm uses, because a
    tuple's elements are not characters. A provably-str domain keeps the
    `char *` text path byte-for-byte."""
    # Handle tuple target like '(name, alias)' — declare each name
    # separately. `for_target_is_tuple`, so the 1-tuple `for (k,) in d.items()`
    # unpacks and the parenthesised single name `for (k) in d` does not; see
    # _gen_for_list's note.
    is_tuple = for_target_is_tuple(var)
    # Names bound before this loop's declarations: a fresh target/slot gets
    # a defined 0 word below, so an EMPTY dict's post-loop read answers it
    # instead of uninitialized C contents (the `_gen_for_list` rule).
    _gfd_pre_vars = set(gen.var_types)
    _gfd_pre_bind = {}
    if is_tuple:
        for _lv in for_target_names(var):
            # Both spellings, as in `_gen_for_list`: `*rest` binds `rest`.
            for _lk in (_as_str(_lv), starred_slot_name(_as_str(_lv))):
                _lks = _as_str(_lk)
                if _lks in gen.var_types:
                    _gfd_pre_bind[_lks] = (_as_str(gen._cname(_lks)),
                                           _var_spelling(gen, _lks, 'int64_t'))
    elif _as_str(var) in gen.var_types:
        _gfd_pre_bind[_as_str(var)] = (_as_str(gen._cname(var)),
                                       _var_spelling(gen, var, 'int64_t'))
    if is_tuple:
        inner = var[1:-1].strip()
        var_names = gen._split_top_level_comma(inner)
        # `for k, *rest in <dict>` unpacks the KEY STRING — Python says
        # `for a, *b in {"xy": 1}` gives `a == 'x'`, `b == ['y']`, because
        # iterating a dict yields its keys and a key is a `str` — so the slots
        # of this loop are CHARACTERS of one C string, not slots of a shared
        # row (slot 0 is the key; every later slot is the literal 0, the
        # starless lowering's stand-in for a pair's value). What the star adds
        # is the before/after arithmetic `starred_slot_index` describes: every
        # slot before the star is measured from the front of the string, every
        # slot after it from its END, and the star takes what is left between
        # them (`a, *mid, z` over "abcd" gives `mid == ['b', 'c']`).
        #
        # This USED TO REFUSE, through `_emit_unsupported_iter`, because the
        # interpreter bound the whole key (`for k, *vs in d` printed `abc []`
        # where CPython prints `a ['b', 'c']`) and only one of the two engines
        # could be moved inside a merge. Both are fixed now — the interpreter
        # splits a `str` item in `_unpack_source`, this is the lowering — and a
        # refusal here is what kept the comparison that checks them from
        # existing at all.
        #
        # An INT-keyed dict is not unpackable: CPython's answer is a
        # `TypeError` ("cannot unpack non-iterable int object"), because an int
        # has no characters to take one at a time. That is raised AT RUNTIME,
        # per key, by the `int_keys` arm below — starred or not — so the
        # error reaches a `try` and a loop over an empty dict raises nothing,
        # exactly as CPython does. (This used to refuse at compile time with
        # `mojo_unsupported_iter`, which prints a warning and skips the body:
        # a silent wrong answer where CPython raises.)
        # Flatten any nested tuple target the same way _gen_for_list does
        # (a naive split turned `(k, (a, b))` into the bogus fragments
        # `(a` / `b)`, declared verbatim — hard C syntax errors). BEFORE the
        # star is located, because the star's POSITION is what every index
        # below is measured from and a flatten that ran after it would leave
        # `_n_after` counting slots that are no longer there.
        _flat = []
        for vn in var_names:
            _gfd_flatten_target(gen, vn, _flat)
        var_names = _flat
        star_idx = starred_slot_index(var_names)
        _n_after = 0 if star_idx < 0 else len(var_names) - star_idx - 1
        # First var is the KEY (char*); the rest are value slots, always
        # 0/NULL in this runtime's dict-key iteration. Declare the value
        # slots int64_t (not char*) so a sibling list-iteration branch over
        # the same variable (e.g. the runtime-dispatch `for name, func in
        # self.funcs:` where funcs is really a list of (name, fnptr)
        # tuples) isn't first-decl-wins'd into char* — that made a
        # function-pointer slot read as a string and `func(...)` compile to
        # a bogus direct call.
        # Record the C type each slot ACTUALLY ended up declared as.
        # `_declare_var` is first-decl-wins, so a slot may keep a type an
        # earlier declaration chose rather than the one requested here —
        # and the assignment code below used to re-derive the type with
        # `gen.var_types.get(vn, 'char *')`, whose *default* contradicts
        # the `int64_t` requested for every non-key slot. When the name was
        # missing from `var_types` that default won and emitted
        # `vtype = (char *)0;` into an `int64_t vtype;` declaration — a
        # hard -Wint-conversion error (real: gimple_gen_funcs.py's
        # `for vname, vtype in ci.captures:`).
        #
        # `_slot_cnames` records each slot's C identifier AT ITS OWN
        # declaration moment, before a LATER slot can re-point the shared
        # name: a DUPLICATE target name (`for _, _ in ...`) makes slot 1's
        # declaration force=True (its requested ctype differs from the
        # first-decl-wins one), which mints a fresh `_shadowN_n` and
        # overwrites `gen._c_names[name]` — so an assignment resolved through
        # `gen._cname(name)` at emission time would route EVERY slot's store
        # into the LAST slot's variable. The dict arm's boxed binding then
        # wrote slot 0's `char *` key into the slot-1 `int64_t` variable
        # (`assignment to 'int64_t' from 'char *'` — real: test_grapheme's
        # `for _, _ in StringSlice("").grapheme_indices():`, the only
        # duplicate-named target this sweep reaches, and a hard gcc error
        # while every other stdlib file passed).
        _slot_ctypes = []
        _slot_cnames = []
        for i, vn in enumerate(var_names):
            if i == star_idx:
                # A starred slot holds a LIST of the remaining CHARACTERS of the
                # key, so that is what it is declared as — and its element type
                # is recorded, because `print(rest)` must print `['b', 'c']`
                # and not the list's pointer. `_emit_starred_slot_from_cstr`
                # declares it too, but this site's pre-pass is where the C
                # declaration is emitted (before the loop opens) and
                # `_declare_var` is first-decl-wins, so the call below only
                # fills in the entry when nothing has declared it yet.
                _gfl_declare_target_name(gen, shadow_name,
                                         starred_slot_name(vn), 'MojoList *')
                # MIXED domain: the starred list is a tuple's boxed middle
                # (a container key) or a list of characters (a str key), and
                # both branches fill this one name, so its element type is
                # NOT recorded as `char *` — every reader asks the runtime,
                # which records each element's kind as it is appended.
                if not (mixed_keys and split_key):
                    _elem_put(gen, starred_slot_name(vn), 'char *')
                _slot_ctypes.append('MojoList *')
                _slot_cnames.append(gen._cname(starred_slot_name(vn)))
                continue
            # With a star, every slot is a CHARACTER of the key, so `char *` —
            # including the ones after the star, which the starless lowering
            # declares `int64_t` and stores a literal 0 into.
            if int_keys:
                _want = 'int64_t'
            elif mixed_keys and split_key:
                # A runtime-domain key unpacks as its OBJECT (a tuple) or
                # its characters depending on the slot, so the slot is the
                # runtime-dispatched word `_gen_for_list` binds for a value
                # with no slot record — never a plain `char *` a tuple's
                # integer element would be stored through as a pointer.
                # A starred target's non-star slots are the same: the star
                # does not change what a front or end slot can hold.
                _want = 'int64_t'
            elif star_idx < 0 and not split_key:
                # The boxed runtime-dispatch arm: the starless slots keep the
                # pre-split shape (slot 0 the key, the rest int64_t) because
                # the shared body was written for the sibling list arm — see
                # the `split_key` note on this function.
                _want = 'char *' if i == 0 else 'int64_t'
            else:
                _want = 'char *'
            _retype = (int_keys and i == 0 and _var_spelling(gen, vn, _want) != _want) \
                or (not int_keys and i == 0 and vn in gen._int_key_loop_vars) \
                or (_var_spelling(gen, vn, _want) != _want)
            gen._declare_var(vn, _want, force=(vn == shadow_name) or _retype)
            if i == 0:
                if int_keys:
                    gen._int_key_loop_vars.add(vn)
                else:
                    gen._int_key_loop_vars.discard(vn)
            _slot_ctypes.append(_var_spelling(gen, vn, _want))
            _slot_cnames.append(gen._cname(vn))
            if mixed_keys and split_key:
                # The mixed binding below stores a tuple element or a
                # 1-character string per slot depending on the KEY, so every
                # consumer must dispatch on the word's runtime kind — the
                # `_dyn_word_locals` mark `_gen_for_list` gives a slot with
                # no per-slot record.
                gen._dyn_word_locals.add(vn)
    elif int_keys:
        # The key is an integer: retype a name an earlier loop declared as a
        # string rather than let first-decl-wins keep the pointer type.
        gen._declare_var(var, 'int64_t', force=(var == shadow_name)
                         or (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var, 'int64_t'))))
        gen._int_key_loop_vars.add(var)
    else:
        # ...and the reverse: a name an Int-keyed loop declared int64_t must
        # become a string again, not box the string pointer into an integer.
        # In the boxed runtime-dispatch sibling case (split_key=False), the
        # variable is shared with list/set arms and must be compatible with
        # both dict keys and list elements; declare as int64_t and let
        # _dyn_word_locals/runtime dispatch handle the kind.
        if not split_key and not int_keys:
            gen._declare_var(var, 'int64_t', force=(var == shadow_name)
                             or var in gen._int_key_loop_vars
                             or (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var, 'int64_t'))))
        else:
            gen._declare_var(var, 'char *', force=(var == shadow_name)
                             or var in gen._int_key_loop_vars
                             or (not gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, var, 'char *'))))
        gen._int_key_loop_vars.discard(var)
    # Fresh target/slots: defined 0 word before the loop (see `_gfd_pre_vars`).
    # The starred slot holds a list, so its defined value is an empty list.
    # A bound target/slot retyped by the declarations above (fresh
    # `_shadowN_` spelling): initialize it from the old binding, so an
    # empty dict leaves the pre-loop value readable (`_gen_for_list` rule).
    if is_tuple:
        for _vn, _cn, _ct in zip(var_names, _slot_cnames, _slot_ctypes):
            # One `char *` spelling on every path: `starred_slot_name` returns
            # an unstarred name unchanged, and an `if`/`else` mixing it with the
            # untyped zip element made the self-hosted set test miss.
            _vn0 = _as_str(starred_slot_name(_as_str(_vn)))
            if _vn0 not in _gfd_pre_vars:
                if _ct == 'MojoList *':
                    gen._copy(_cn, gen._rt_call('MojoList *', 'mojo_list_new', []))
                else:
                    gen._cast_into(_cn, _ct, '0')
            elif _vn0 in _gfd_pre_bind:
                _pre_cn, _pre_ct = _gfd_pre_bind[_vn0]
                if _as_str(_cn) != _pre_cn:
                    _emit_retype_init(gen, _cn, _ct, _pre_cn, _pre_ct)
    elif _as_str(var) not in _gfd_pre_vars:
        gen._cast_into(gen._cname(var),
                       _var_spelling(gen, var, 'int64_t'), '0')
    elif _as_str(var) in _gfd_pre_bind:
        _pre_cn, _pre_ct = _gfd_pre_bind[_as_str(var)]
        if _as_str(gen._cname(var)) != _pre_cn:
            _emit_retype_init(gen, gen._cname(var),
                              _var_spelling(gen, var, 'int64_t'),
                              _pre_cn, _pre_ct)
    # If it_val is int64_t (boxed pointer), cast to MojoDict *
    if it_val in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, it_val)):
        it_val = gen._coerce_to_type('int64_t', 'MojoDict *', it_val)
    iter_t = gen._new_temp('MojoDictIter *')
    more_t = gen._new_temp('int')
    gen._rt_into(iter_t, 'mojo_dict_iter_new', [it_val])

    bb_cond  = gen._new_bb(); bb_body  = gen._new_bb()
    bb_post  = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    gen._rt_into(more_t, 'mojo_dict_iter_next', [iter_t])
    cond_t = gen._cmp(more_t, '!=', '0')
    gen._cond_goto(cond_t, bb_body, bb_after)

    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    if int_keys:
        ikey_tmp = gen._rt_call('int64_t', 'mojo_dict_iter_key_int', [iter_t])
        if is_tuple:
            # A dict with int keys is not unpackable: an int has no
            # characters, so CPython raises
            # `TypeError: cannot unpack non-iterable int object`. Raise
            # the same rather than binding the int to slot 0 and 0 to the
            # rest (the old, wrong shape).
            gen._emit_call('void', '', 'mojo_raise_type_error',
                           [('char *', gen._intern_string(
                               'cannot unpack non-iterable int object'))])
            gen._goto(bb_after)
        else:
            gen._copy(f"{gen._cname(var)}", ikey_tmp)
        key_tmp = None
    else:
        key_tmp = gen._rt_call('const char *', 'mojo_dict_iter_key', [iter_t])
    # Every write goes through _cname: a loop variable whose Mojo name is a
    # C keyword (`for char in s.codepoints():` — real, in stdlib's
    # _unicode.mojo) is DECLARED as the renamed `_char` by _declare_var,
    # and every read already resolves through _cname, but these writes used
    # the raw name and emitted `char = (char *) _t10;` — a hard "expected
    # expression before 'char'" parse error. Latent until the boxed
    # dict/list runtime dispatch (A5-BUG.md §1) started generating this
    # branch for real; _gen_for_list has always done this correctly.
    if int_keys:
        pass    # the integer key was stored above
    elif is_tuple:
        if star_idx >= 0:
            # MIXED domain (`mixed_keys`): ask the slot for its key OBJECT
            # first, exactly as the starless arm below does. A container key
            # is the tuple the target unpacks: the front slots are its leading
            # elements, the end slots its trailing ones, and the starred slot
            # its middle as a fresh list of boxed words. The arity is CPython's
            # "at least" arm (a shorter tuple is ValueError). No object falls
            # through to the character split below, with the int-key TypeError
            # refusal FIRST. A provably-str domain emits none of this.
            _bb_done_sd = None
            if mixed_keys and split_key:
                _bb_cont_sd = gen._new_bb()
                _bb_text_sd = gen._new_bb()
                _bb_done_sd = gen._new_bb()
                _obj_sd = gen._rt_call('MojoList *', 'mojo_dict_iter_unpack_list', [iter_t])
                _obj64_sd = gen._to_int64('MojoList *', _obj_sd)
                _iscont_sd = gen._cmp(_obj64_sd, '!=', '0LL')
                gen._cond_goto(_iscont_sd, _bb_cont_sd, _bb_text_sd)
                gen._emit_label(_bb_cont_sd)
                _tlen_sd = gen._rt_call('int64_t', 'mojo_list_len', [_obj_sd])
                if _n_after:
                    _req_sd = gen._new_val('int64_t', f"{star_idx + _n_after}LL")
                    _short_sd = gen._cmp(_as_str(_tlen_sd), '<', _as_str(_req_sd))
                    _bb_bad_sd = gen._new_bb(); _bb_ok_sd = gen._new_bb()
                    gen._cond_goto(_short_sd, _bb_bad_sd, _bb_ok_sd)
                    gen._emit_label(_bb_bad_sd)
                    _m2_sd = gen._new_val('int64_t', '2')
                    gen._rt_void('mojo_raise_unpack_error',
                                 [_as_str(_req_sd), _as_str(_tlen_sd), _as_str(_m2_sd)])
                    gen._goto(_bb_ok_sd)
                    gen._emit_label(_bb_ok_sd)
                _base_sd = None
                if _n_after:
                    _na_sd = gen._new_val('int64_t', f"{_n_after}LL")
                    _base_sd = gen._binop('int64_t', _as_str(_tlen_sd), '-', _as_str(_na_sd))
                for _si_sd, _svn_sd in enumerate(var_names):
                    if _si_sd == star_idx:
                        _stop_sd = _tlen_sd
                        if _base_sd is not None:
                            _stop_sd = _base_sd
                        _emit_starred_slot_list(
                            gen, _as_str(_obj_sd),
                            starred_slot_name(_as_str(_svn_sd)),
                            f"{_si_sd}LL", _as_str(_stop_sd), None, boxed=True)
                        continue
                    if _si_sd < star_idx:
                        _pos_sd = gen._new_val('int64_t', f"{_si_sd}LL")
                    else:
                        _off_sd = gen._new_val('int64_t', f"{_si_sd - star_idx - 1}LL")
                        _pos_sd = gen._binop('int64_t', _as_str(_base_sd), '+', _as_str(_off_sd))
                    _raw_sd = gen._rt_call('int64_t', 'mojo_list_get_boxed',
                                           [_as_str(_obj_sd), _as_str(_pos_sd)])
                    _cvn_sd = _slot_cnames[_si_sd]
                    gen._word_mark_boxed(_cvn_sd)
                    gen._word_mark_boxed_container(_cvn_sd)
                    gen._copy(f"{_cvn_sd}", _raw_sd)
                gen._goto(_bb_done_sd)
                gen._emit_label(_bb_text_sd)
                _kk0_sd = gen._rt_call('int64_t', 'mojo_dict_iter_key_kind', [iter_t])
                _notstr_sd = gen._cmp(_kk0_sd, '!=', '0LL')
                _kb_sd = gen._new_bb()
                _ko_sd = gen._new_bb()
                gen._cond_goto(_notstr_sd, _kb_sd, _ko_sd)
                gen._emit_label(_kb_sd)
                gen._emit_call('void', '', 'mojo_raise_type_error',
                               [('char *', gen._intern_string(
                                   'cannot unpack non-iterable int object'))])
                gen._goto(_ko_sd)
                gen._emit_label(_ko_sd)
            # The star's half: every slot of this target is a CHARACTER of the
            # key, at a position that depends on the key's RUNTIME length, so
            # the length is read once and the slots after the star are counted
            # from its END (`a, *mid, z` over "abcd" -> `mid == ['b', 'c']`).
            # `starred_slot_index` is the model for the arithmetic.
            # GIMPLE strict calls take SIMPLE operands: an inline cast in a call
            # argument (`mojo_strlen ((char *) k)`) is a hard error
            # ("expected expression before '(' token" / "invalid argument to
            # gimple call") in `__GIMPLE`-tagged functions — the ones WITHOUT
            # setjmp (see emit_funcs/emit_loops `_sig_kw`) — while the same line
            # parses fine in setjmp-tagged ones. The starless-dict loops this
            # check guards landed in three such functions in the selfhost
            # closure (solvers/coro/myinterpreter) and the whole build failed to
            # compile. Hoist the cast to its own CONVERSION statement; behavior
            # is unchanged in both tag classes.
            _key_cstr = gen._new_val('char *', f"(char *) {key_tmp}")
            _klen = gen._rt_call('int64_t', 'mojo_strlen', [_key_cstr])
            _n = gen._new_val('int64_t', f"{_n_after}LL")
            # CPython raises ValueError when a starred target's non-starred
            # slots outnumber the item's elements ("not enough values to unpack
            # (expected at least 2, got 1)"), and the positions below are then
            # NEGATIVE — `mojo_cstr_slice` resolves a negative index against the
            # length, so without this the loop would quietly bind a slot to ""
            # and keep going, which is a program that builds, runs and answers
            # wrongly. The interpreter raises the same class
            # (`_bind_comprehension_target`); this is the compiled half of that
            # rule. Emitted only when there IS a slot after the star, because
            # that is the only way an index can go negative — `for k, *rest in d`
            # over any key is well-defined.
            if _n_after:
                _req = gen._new_val('int64_t', f"{star_idx + _n_after}LL")
                _short = gen._cmp(_as_str(_klen), '<', _req)
                _bb = gen._new_bb(); _bo = gen._new_bb()
                gen._cond_goto(_short, _bb, _bo)
                gen._emit_label(_bb)
                gen._emit_call('void', '', 'mojo_raise_value_error',
                               [('char *', gen._intern_string(
                                   'not enough values to unpack (expected at '
                                   f'least {star_idx + _n_after}, got a shorter '
                                   'string)'))])
                gen._goto(_bo)
                gen._emit_label(_bo)
            for _si, _svn in enumerate(var_names):
                if _si == star_idx:
                    _stop = _klen
                    if _n_after:
                        _stop = gen._binop('int64_t', _as_str(_klen), '-', _n)
                    _from = gen._new_val('int64_t', f"{_si}LL")
                    _emit_starred_slot_from_cstr(
                        gen, starred_slot_name(_as_str(_svn)), key_tmp,
                        _from, _stop, dynamic=bool(mixed_keys and split_key))
                    continue
                # Front of the key for a slot before the star, END for one after:
                # slot `_si` sits `_si - star_idx - 1` places from the end.
                if _si < star_idx:
                    _pos = gen._new_val('int64_t', f"{_si}LL")
                else:
                    _off = gen._new_val('int64_t', f"{_si - star_idx - 1}LL")
                    _from_end = gen._binop('int64_t', _as_str(_n), '-', _off)
                    _pos = gen._binop('int64_t', _as_str(_klen), '-', _from_end)
                _plus = gen._binop('int64_t', _as_str(_pos), '+', '1LL')
                _chr = gen._rt_call('char *', 'mojo_cstr_slice', [f"(char *) {key_tmp}", _as_str(_pos), _as_str(_plus)])
                if mixed_keys and split_key:
                    # The mixed slot is the dispatched word (see the
                    # declaration pre-pass): the character's bits ride in it,
                    # exactly as the starless mixed text split stores them.
                    _ip_sd = gen._cast('int64_t', _chr)
                    gen._word_mark_boxed(_slot_cnames[_si])
                    gen._word_mark_boxed_container(_slot_cnames[_si])
                    gen._copy(f"{_slot_cnames[_si]}", f"{_ip_sd}")
                else:
                    gen._copy(f"{_slot_cnames[_si]}", _chr)
            if _bb_done_sd is not None:
                gen._emit_label(_bb_done_sd)
        else:
            # A starless tuple target over a DICT unpacks the KEY, and a
            # key is a string, so this loop's arity is the key's LENGTH and
            # not the pair the target spells. CPython refuses any key that
            # is not exactly `len(var_names)` characters — `for k, v in
            # {"abc": 1}` is `ValueError: too many values to unpack
            # (expected 2)`, `for k, v in {"a": 1}` the "not enough" arm —
            # and the interpreter already raises both
            # (`myinterpreter._check_exact_arity`, item-is-a-str wording).
            # The compiled path was the one engine that never checked: it
            # bound the whole key to the first name and the literal 0 to
            # every other, so a three-character key printed `abc 0` and
            # exited 0. Printing a wrong answer with no diagnostic is the
            # worse shape by this project's ordering; a raise is what the
            # other two engines already do, so this is the compiled half of
            # that rule.
            #
            # TWO comparisons, one per direction, so each carries CPython's
            # own wording for that direction — and together they are the
            # `!=` the check must be. A `<`-only guard (the shape the STAR
            # branch above needs, whose danger is a NEGATIVE index) would
            # still let the long key through silently, which is the case
            # this was found on. Same emission idiom as that branch:
            # `_emit_call('void', '', 'mojo_raise_value_error', ...)`.
            #
            # A key of exactly the right length now splits into one character
            # per slot (see the binding below), matching CPython and the
            # interpreter. The refusal above still guards the wrong lengths.            #
            # The dict arm of the runtime-dispatch sibling (the boxed
            # `for name, func in self.funcs:` where funcs is really a LIST)
            # never executes this — `mojo_is_registered_list` routes it to
            # the list arm — so real code that iterates a list of pairs is
            # not newly refused by a check written here.
            # GIMPLE strict calls take SIMPLE operands: an inline cast in a call
            # argument (`mojo_strlen ((char *) k)`) is a hard error
            # ("expected expression before '(' token" / "invalid argument to
            # gimple call") in `__GIMPLE`-tagged functions — the ones WITHOUT
            # setjmp (see emit_funcs/emit_loops `_sig_kw`) — while the same line
            # parses fine in setjmp-tagged ones. The starless-dict loops this
            # check guards landed in three such functions in the selfhost
            # closure (solvers/coro/myinterpreter) and the whole build failed to
            # compile. Hoist the cast to its own CONVERSION statement; behavior
            # is unchanged in both tag classes.
            # MIXED domain (`mixed_keys`): the key's kind is a runtime fact, so
            # ask the slot for its key OBJECT first. A container key's object
            # is the tuple the target unpacks (iterating a dict yields its
            # keys); the key TEXT below is only that tuple's `T1...` content
            # spelling, whose length is not the tuple's arity. No object:
            # fall through to the text path, with the kind refusal FIRST —
            # an int key's decimal text length would otherwise answer this
            # check with a ValueError where CPython raises TypeError. The
            # provably-str domain emits none of this and keeps the text path
            # exactly as it was. A BYTES key is answered by the same accessor
            # with the list of its byte ints (`mojo_dict_iter_unpack_list`),
            # so it takes this container arm too; it never reaches the text
            # path, and its `MojoBytes` is never read as a `MojoList`.
            _bb_done_dc = None
            if mixed_keys and split_key:
                _bb_cont_dc = gen._new_bb()
                _bb_text_dc = gen._new_bb()
                _bb_done_dc = gen._new_bb()
                _obj_dc = gen._rt_call('MojoList *', 'mojo_dict_iter_unpack_list', [iter_t])
                _obj64_dc = gen._to_int64('MojoList *', _obj_dc)
                _iscont_dc = gen._cmp(_obj64_dc, '!=', '0LL')
                gen._cond_goto(_iscont_dc, _bb_cont_dc, _bb_text_dc)
                gen._emit_label(_bb_cont_dc)
                _tlen_dc = gen._rt_call('int64_t', 'mojo_list_len', [_obj_dc])
                _n64_dc = gen._new_val('int64_t', f"{len(var_names)}LL")
                _m0_dc = gen._new_val('int64_t', '0')
                _eq_dc = gen._cmp(_tlen_dc, '==', _n64_dc)
                _bb_ok_dc = gen._new_bb()
                _bb_bad_dc = gen._new_bb()
                gen._cond_goto(_eq_dc, _bb_ok_dc, _bb_bad_dc)
                gen._emit_label(_bb_bad_dc)
                gen._rt_void('mojo_raise_unpack_error',
                             [f'{_n64_dc}', f'{_tlen_dc}', f'{_m0_dc}'])
                gen._goto(_bb_ok_dc)
                gen._emit_label(_bb_ok_dc)
                for _si_dc in range(len(var_names)):
                    _cvn_dc = _slot_cnames[_si_dc]
                    _raw_dc = gen._rt_call('int64_t', 'mojo_list_get_boxed',
                                           [_obj_dc, f"{_si_dc}"])
                    gen._word_mark_boxed(_cvn_dc)
                    gen._word_mark_boxed_container(_cvn_dc)
                    gen._copy(f"{_cvn_dc}", _raw_dc)
                gen._goto(_bb_done_dc)
                gen._emit_label(_bb_text_dc)
                _kk0_dc = gen._rt_call('int64_t', 'mojo_dict_iter_key_kind', [iter_t])
                _notstr_dc = gen._cmp(_kk0_dc, '!=', '0LL')
                _kb_dc = gen._new_bb()
                _ko_dc = gen._new_bb()
                gen._cond_goto(_notstr_dc, _kb_dc, _ko_dc)
                gen._emit_label(_kb_dc)
                gen._emit_call('void', '', 'mojo_raise_type_error',
                               [('char *', gen._intern_string(
                                   'cannot unpack non-iterable int object'))])
                gen._goto(_ko_dc)
                gen._emit_label(_ko_dc)
            _key_cstr = gen._new_val('char *', f"(char *) {key_tmp}")
            _klen = gen._rt_call('int64_t', 'mojo_strlen', [_key_cstr])
            _nslots = gen._new_val('int64_t', f"{len(var_names)}LL")
            _long = gen._cmp(_as_str(_klen), '>', _as_str(_nslots))
            _bb = gen._new_bb(); _bo = gen._new_bb()
            gen._cond_goto(_long, _bb, _bo)
            gen._emit_label(_bb)
            gen._emit_call('void', '', 'mojo_raise_value_error',
                           [('char *', gen._intern_string(
                               f'too many values to unpack '
                               f'(expected {len(var_names)})'))])
            gen._goto(_bo)
            gen._emit_label(_bo)
            _short = gen._cmp(_as_str(_klen), '<', _as_str(_nslots))
            _sb = gen._new_bb(); _so = gen._new_bb()
            gen._cond_goto(_short, _sb, _so)
            gen._emit_label(_sb)
            gen._emit_call('void', '', 'mojo_raise_value_error',
                           [('char *', gen._intern_string(
                               f'not enough values to unpack '
                               f'(expected {len(var_names)}, got a shorter '
                               'string)'))])
            gen._goto(_so)
            gen._emit_label(_so)
            # A non-str key is not unpackable: CPython raises
            # `TypeError: cannot unpack non-iterable <type> object`. Refuse
            # at runtime via the slot's keykind rather than stringify/slice.
            _kk = gen._rt_call('int64_t', 'mojo_dict_iter_key_kind', [iter_t])
            # `0LL`, not `0`: `mojo_dict_iter_key_kind` returns int64_t, and a
            # bare int `0` makes this `int64_t != int` — a "mismatching
            # comparison operand types" refusal under the self-host's
            # `gcc -fgimple` (the int64_t key-kind temp vs the int literal).
            _notstr = gen._cmp(_kk, '!=', '0LL')
            _kb = gen._new_bb(); _ko = gen._new_bb()
            gen._cond_goto(_notstr, _kb, _ko)
            gen._emit_label(_kb)
            gen._emit_call('void', '', 'mojo_raise_type_error',
                           [('char *', gen._intern_string(
                               'cannot unpack non-iterable int object'))])
            gen._goto(_ko)
            gen._emit_label(_ko)
            if split_key:
                # Split the key into one character per slot, the way CPython
                # unpacks a str — `for a, b in {"ab": 1}` binds a='a', b='b'.
                # The arity check above already guarantees len(key) == nslots.
                for _si, _svn in enumerate(var_names):
                    _cvn = _slot_cnames[_si]
                    _from = gen._new_val('int64_t', f"{_si}LL")
                    _to = gen._new_val('int64_t', f"{_si + 1}LL")
                    _chr = gen._rt_call('char *', 'mojo_cstr_slice', [f"(char *) {key_tmp}", _from, _to])
                    if mixed_keys:
                        # The mixed slot is the dispatched word (see the
                        # declaration above): the character's `char *` bits
                        # ride in it and every consumer asks the runtime
                        # what the word is, exactly like `_gen_for_list`'s
                        # boxed str slot.
                        _ip_dc = gen._cast('int64_t', _chr)
                        gen._word_mark_boxed(_cvn)
                        gen._word_mark_boxed_container(_cvn)
                        gen._copy(f"{_cvn}", f"{_ip_dc}")
                    else:
                        gen._copy(f"{_cvn}", _chr)
            else:
                # The boxed runtime-dispatch arm: the pre-split binding —
                # slot 0 the whole key, the rest zero. The char-split stores
                # would write `char *` into the int64_t non-key slots (a
                # pointer-into-integer C error) and re-type the shared
                # variable as a string, which is what refused the body.
                # `_slot_cnames`, not a fresh `_cname` lookup: a duplicate
                # target name (`for _, _ in ...`) makes a LATER slot's
                # force-declaration re-point `_c_names[name]`, so resolving
                # here would route slot 0's `char *` key store into the
                # slot-1 `int64_t` variable (measured: test_grapheme's
                # `assignment to 'int64_t' from 'char *'` gcc error).
                vn0 = var_names[0]
                cvn0 = _slot_cnames[0]
                vt0 = _slot_ctypes[0]
                if (gimple_ctypes.TypeLattice.is_word(vt0) or gimple_ctypes.TypeLattice.is_c_int(vt0) or gimple_ctypes.TypeLattice.is_i32(vt0)):
                    vp = gen._cast('void *', f"{key_tmp}")
                    box = gen._cast('int64_t', vp)
                    gen._copy(f"{cvn0}", f"{box}")
                else:
                    build.assign(gen, f'{cvn0}', f'(char *) {key_tmp}')
                for _vi in range(1, len(var_names)):
                    vn = var_names[_vi]
                    cvn = _slot_cnames[_vi]
                    vt = _slot_ctypes[_vi]
                    if (gimple_ctypes.TypeLattice.is_word(vt) or gimple_ctypes.TypeLattice.is_c_int(vt) or gimple_ctypes.TypeLattice.is_i32(vt)):
                        gen._cast_into(cvn, 'int64_t', '0')
                    elif gimple_ctypes.TypeLattice.ends_in_star(vt):
                        build.assign(gen, f'{cvn}', f'({vt})0')
                    else:
                        build.assign(gen, f'{cvn}', f'(char *)0')
            if mixed_keys and split_key:
                gen._emit_label(_bb_done_dc)
    else:
        cvar = gen._cname(var)
        vt = _var_spelling(gen, var, 'char *')
        if (gimple_ctypes.TypeLattice.is_word(vt) or gimple_ctypes.TypeLattice.is_c_int(vt) or gimple_ctypes.TypeLattice.is_i32(vt)):
            vp = gen._cast('void *', f"{key_tmp}")
            box = gen._cast('int64_t', vp)
            gen._copy(f"{cvar}", f"{box}")
        else:
            build.assign(gen, f'{cvar}', f'(char *) {key_tmp}')
    gen.loop_stack.append((bb_post, bb_after))
    gen._gen_loop_body(body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    gen._rt_void('mojo_dict_iter_free', [iter_t])


def _gen_for_set(gen, var: str, it_val: str, body: list, shadow_name: str | None = None):
    """for x in set — iterates over the set's ELEMENT values.

    The element C type comes from the set's recorded element type, because
    the three domains really are stored differently: int slots hold a bare
    int64_t, str slots a `char *` (tag 1), and bytes slots a
    NUL-terminated content copy (tag 2) that only `mojo_set_val_bytes`
    turns back into a real MojoBytes value. Reading every domain through
    `mojo_set_iter_val_int` gives pointer bits for the two pointer
    domains, which is what a set of strings/bytes used to iterate as.

    A set that may hold `None` is a fourth domain the element type cannot
    spell (a pure `{None}` records no element type at all): its tag-3 slot
    read through the int accessor is the int 0, so the loop target is the
    BOXED word `mojo_set_iter_val_boxed` hands back -- the shared None box
    for a tag-3 slot, the bare word for every other tag -- marked boxed and
    maybe-none exactly as `_compr_list_loop` marks its kinded-list read, so
    `print(x)` / `x is None` / `x == None` dispatch on the box's kind. The
    boxed read subsumes the str/bytes arms for a None-bearing set, whose
    other slots it answers with the words those arms read."""
    _se = gen._elem_of(it_val) or 'int64_t'
    _struct_elem = ''
    _may_none = ginf.set_may_contain_none(gen, _as_str(it_val))
    if _may_none:
        _loop_ctype, _read = 'int64_t', 'mojo_set_iter_val_boxed'
    elif gimple_ctypes.TypeLattice.is_bytes(_se):
        _loop_ctype, _read = 'MojoBytes *', 'mojo_set_val_bytes'
    elif gimple_ctypes.TypeLattice.is_cstr(_se):
        _loop_ctype, _read = 'char *', 'mojo_set_iter_val_str'
    elif (gimple_ctypes.TypeLattice.ends_in_star(_se)
          and gmp.struct_set_eq_shim(gen, _se)):
        # A set of struct VALUES (tag 4): the iterator answers the struct's
        # pointer as a word, and the loop target is that typed pointer.
        _loop_ctype, _read = _se, 'mojo_set_iter_val_int'
        _struct_elem = _se
    else:
        _loop_ctype, _read = 'int64_t', 'mojo_set_iter_val_int'
    # `_declare_var` is first-decl-wins (load-bearing for every OTHER
    # caller: later reads of a name must keep coercing to the type it was
    # first given), but a loop target is not a read of an existing name —
    # `for x in <A>` followed by `for x in <B>` REBINDS x, and if A and B
    # have different element domains the second loop wrote a char* into
    # the first loop's MojoBytes * target: gcc -fgimple rejects that as
    # `assignment to 'MojoBytes *' from incompatible pointer type 'char *'`
    # and the whole program fails to compile. It is not a bytes/set
    # peculiarity — `for x in {1,2}` then `for x in {'p','q'}` fails the
    # same way — it is the loop TARGET's type being pinned per function.
    # force=True mints a fresh C name and repoints `_c_names[var]` at it,
    # which is also the correct Python reading: after the second loop, x
    # holds the second loop's last element.
    _retype = gimple_ctypes._declared_as_other(gen, var, _loop_ctype)
    gen._declare_var(var, _loop_ctype, force=(var == shadow_name) or _retype)
    # If it_val is int64_t (boxed pointer), cast to MojoSet * (matches dict path)
    if it_val in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, it_val)):
        it_val = gen._coerce_to_type('int64_t', 'MojoSet *', it_val)
    iter_t = gen._new_temp('MojoSetIter *')
    more_t = gen._new_temp('int')
    gen._rt_into(iter_t, 'mojo_set_iter_new', [it_val])

    bb_cond  = gen._new_bb(); bb_body  = gen._new_bb()
    bb_post  = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    gen._rt_into(more_t, 'mojo_set_iter_next', [iter_t])
    cond_t = gen._cmp(more_t, '!=', '0')
    gen._cond_goto(cond_t, bb_body, bb_after)

    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    if _read == 'mojo_set_val_bytes':
        _slot = gen._new_temp('int64_t')
        gen._rt_into(_slot, 'mojo_set_iter_pos', [iter_t])
        gen._rt_into(gen._cname(var), 'mojo_set_val_bytes', [it_val, _slot])
    elif _struct_elem:
        _slot = gen._new_temp('int64_t')
        gen._rt_into(_slot, f"{_read}", [iter_t])
        gen._cast_into(gen._cname(var), _struct_elem, _slot)
    else:
        gen._rt_into(gen._cname(var), f"{_read}", [iter_t])
        if _read == 'mojo_set_iter_val_boxed':
            # The target IS the boxed word: mark it before the body lowers,
            # as `_gen_for_list` marks its kinded-list target -- boxed for
            # print/str, maybe-none for `is None` / `== None`.
            gen._word_mark_boxed(gen._cname(var))
            gen._word_mark_maybe_none(gen._cname(var))
    gen.loop_stack.append((bb_post, bb_after))
    gen._gen_loop_body(body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    gen._rt_void('mojo_set_iter_free', [iter_t])


def _gen_lifted_closure(gen, ci, outer_name: str = None) -> str:
    # `ci` deliberately UNANNOTATED: a `gimple_solvers.ClosureInfo`
    # qualified annotation doesn't resolve for the self-hosted backend
    # (it stayed `int64_t`, so every `ci.env_struct` / `ci.captures` /
    # `ci.inner_def` read went through boxed dynamic getattr and the
    # capture env was silently dropped). Left bare, usage-based inference
    # types it `ClosureInfo *` exactly as it already does for
    # `_lower_outer_closure_call` / `_emit_closure_recursive`.
    """Generate a top-level C function for a nested (closure) function."""
    # The per-FUNCTION ownership state (emit_infra's Phase-3 candidates and
    # the block-scope tables) belongs to whatever function was being lowered
    # when this closure is lifted: the PARENT for a lambda (lifted in the
    # middle of it, `_lower_LambdaExpr`), or the previously lowered, unrelated
    # function for a nested `def` (lifted ahead of its owner). Neither is
    # this body's. Saved here, replaced with a clean slate for the closure,
    # and restored on the way out, so:
    #   * a `return` in the closure frees nothing of another function's
    #     (`_emit_owned_local_frees` would otherwise emit `free (_env_x)` for
    #     a parent's nested-def env, a name the closure does not even have);
    #   * the closure's OWN registrations -- the env of a `def` nested inside
    #     it (`register_nested_env_free`) -- are freed at its fallthrough exit
    #     too, not only at an explicit `return`. Before, a void closure that
    #     fell off its end pushed a cleanup thunk per call and never cancelled
    #     it: the self-hosted compiler's own `scan_nodes` (infra_infer) filled
    #     the 8192-entry cleanup stack while compiling itself and then leaked
    #     every env after it (bootstrap-stage2-transitive);
    #   * the parent's state survives the lift intact.
    _sv_cands = gen._owned_free_candidates
    _sv_pushed = gen._owned_free_pushed
    _sv_stack = gen._owned_stack_allocated
    _sv_intkeyed = gen._int_keyed_dicts
    _sv_lit = gen._literal_storage
    _sv_lit_ct = gen._literal_storage_ctype
    _sv_scoped = gen._scoped_free_candidates
    _sv_stracc = gen._str_accumulators
    _sv_excfree = gen._exc_free_names
    _sv_excfree_bare = gen._exc_free_bare
    _sv_armed = gen._scope_armed
    _sv_live = gen._scope_live
    _sv_live_depth = gen._scope_live_depth
    _sv_live_fn = gen._scope_live_fn
    _sv_strelem_names = gen._owned_str_elem_names
    _sv_strelem_vals = gen._owned_str_elem_vals
    _sv_closure_names = gen._owned_closure_names
    _sv_env_names = gen._owned_env_names
    _sv_box_names = gen._owned_box_names
    # The enclosing function's "a top-level `return` already ended me" flag: the lifted
    # body's own `_reset_func` clears it and its own `return` sets it, so without this
    # the OUTER function's statement loop saw `True` as soon as a lambda/closure was
    # lowered inside it and dropped every statement after that point.
    _sv_ended = getattr(gen, '_function_ended', False)
    gen._reset_no_candidates()
    _code = _gen_lifted_closure_body(gen, ci, outer_name)
    gen._function_ended = _sv_ended
    gen._owned_free_candidates = _sv_cands
    gen._owned_free_pushed = _sv_pushed
    gen._owned_stack_allocated = _sv_stack
    gen._int_keyed_dicts = _sv_intkeyed
    gen._literal_storage = _sv_lit
    gen._literal_storage_ctype = _sv_lit_ct
    gen._scoped_free_candidates = _sv_scoped
    gen._str_accumulators = _sv_stracc
    gen._exc_free_names = _sv_excfree
    gen._exc_free_bare = _sv_excfree_bare
    gen._scope_armed = _sv_armed
    gen._scope_live = _sv_live
    gen._scope_live_depth = _sv_live_depth
    gen._scope_live_fn = _sv_live_fn
    gen._owned_str_elem_names = _sv_strelem_names
    gen._owned_str_elem_vals = _sv_strelem_vals
    gen._owned_closure_names = _sv_closure_names
    gen._owned_env_names = _sv_env_names
    gen._owned_box_names = _sv_box_names
    return _code


def _gen_lifted_closure_body(gen, ci, outer_name: str) -> str:
    """`_gen_lifted_closure` without the ownership-state save/restore around
    it (see there). `ci` unannotated for the same reason as there."""
    # The evidence key is the LIFTED name, the closure's own key everywhere
    # else in the pipeline (`func_param_types`, `func_return_types`,
    # `_closure_call_site_types`, and the call-site boxed set
    # `_box_lifted_closure_call_args`): a BARE key would read a module-level
    # function's same-named rows (its `_callsite_tagged_params` evidence, its
    # `func_param_types` signature in `_plain_word_slot`) as this closure's.
    gen._reset_func(ci.inner_def.body, ci.inner_def.params,
                    param_defaults=getattr(ci.inner_def, 'param_defaults', None),
                    default_none_params=ginf.param_default_none_names(
                        gen, ci.inner_def, _as_str(ci.lifted_name)),
                    none_default_params=ginf.param_none_default_word_names(
                        gen, ci.inner_def, _as_str(ci.lifted_name)))
    # Set module context for global field access -- same fix, same reason
    # as _gen_struct_method's identical line just above: a lifted closure
    # is emitted BEFORE its owning gen_func/_gen_struct_method call sets
    # this (see the `_emit_closure_recursive(...)` loops in gen_module,
    # which always run ahead of the owning function's own gen_func/
    # _gen_struct_method call), so a closure that is the very FIRST thing
    # processed for a fresh per-module GimpleGen instance would otherwise
    # see the "" __init__ default (read as "root" downstream) instead of
    # this module's real name.
    gen._current_module_ctx = gen.module_name if len(gen.module_name) > 0 else "root"
    # Per-lexical-scope import tracking: a lifted closure body is its own
    # lexical scope (its own local `from X import ...` statements shadow
    # the enclosing function's / module's same-named bindings). Seed it
    # with the ENCLOSING container's bindings first, so a free function
    # imported by an enclosing function body (rather than at module scope)
    # is still visible here — closures are emitted before that function's
    # body compiles, so its frame is gone/never on the stack, and its
    # imports are recorded by the whole-module pre-scan in
    # `_func_import_frames`. The body's own pre-scan below overwrites the
    # seeded names, which is exactly the shadowing Mojo/Python apply.
    _closure_scope = gen._push_import_scope()
    _outer_frames = getattr(gen, '_func_import_frames', None)
    if _outer_frames and outer_name:
        _outer_frame = _as_dict(_as_dict(_outer_frames).get(outer_name))
        if _outer_frame:
            for _of_nm in _outer_frame:
                _closure_scope[_of_nm] = _as_str(_outer_frame[_of_nm])
    gen._collect_body_import_bindings(ci.inner_def.body, _closure_scope)
    gen.current_func_name = ci.lifted_name
    gen._captures  = gimple_ctypes.captures_dict(ci.captures)
    gen._env_param = '_env' if ci.env_struct else ''
    gen._gimple_mut_ptr = {}  # mut-captured name -> preloaded local pointer temp (set below)
    gen._inner_func_name = ci.inner_def.name  # original name for recursive call detection

    # Expose sibling closures (other nested `def`s in the same enclosing
    # scope) so a call from THIS closure's body to one of them resolves to
    # the real lifted C name instead of falling through to a bare,
    # never-declared call. `_lower_call`'s existing `_lambda_outer_closures`
    # lookup (previously populated only for lifted lambdas calling an outer
    # function's other nested defs) already handles exactly this shape —
    # reused here rather than adding a parallel mechanism. Real bug found
    # via gimple_codegen.py's own `_register_imported_structs`, whose nested
    # `_collect` calls its sibling `_base`: the call site emitted a bare
    # `_base (...)` with no declaration anywhere, an undefined symbol at
    # link time (this method's own body only gets compiled at all once the
    # 552-line-stub / local-global-collision bug above was fixed, since
    # only then does the self-hosted closure reach this far).
    if outer_name:
        gen._lambda_outer_closures = dict(gen._all_closures.get(outer_name, {}))

    node = ci.inner_def
    # Infer parameter types from usage before seeding var_types
    inferred_params = gen._infer_param_types(node)
    # A lifted closure is emitted more than once when a retry pass re-discovers it (a FRESH
    # ClosureInfo each time, so nothing on `ci` survives), and a usage inference that comes back
    # thinner on a later pass (its callee's row lost the slot, reached with the type solver's
    # local switch) declared `int64_t` against the first emission's `MojoList *`
    # (`find_re_sub_callbacks`: `conflicting types`). The FIRST non-empty answer per lifted name
    # is kept on the gen and wins; with a single emission this is a no-op.
    _lp_key: str = _as_str(ci.lifted_name)
    _lp_memo: dict = gen._lifted_param_memo
    if _lp_key in _lp_memo:
        _lp_prev: dict = _as_dict(_lp_memo[_lp_key])
        for _pp_name in _lp_prev:
            if _lp_prev[_pp_name]:
                inferred_params[_pp_name] = _lp_prev[_pp_name]
    else:
        _lp_memo[_lp_key] = dict(inferred_params)
    # A lambda's own default-value params (`lambda e, self=self: ...`,
    # the standard tkinter-callback idiom for binding an outer-scope
    # value without relying on closures) are lifted as ordinary formal
    # params of a *synthetic* FunctionDef with no type annotations
    # (_lower_LambdaExpr strips defaults before calling here) — so for
    # a lambda specifically (env_struct=='': _lower_LambdaExpr never
    # sets one) `ci.captures` holds the REAL ctype _lower_LambdaExpr
    # already resolved for each such param from the ENCLOSING
    # function's live var_types (e.g. `self` -> `TkTestRunner *`),
    # which is far more reliable than usage-based inference on the
    # synthetic, out-of-context body below. Prefer it over
    # `inferred_params`/`_resolve_type(None)` so the forward
    # declaration _lower_LambdaExpr emits (built from that SAME
    # ci.captures-sourced param_ctypes list) matches this function's
    # real definition -- previously it didn't (ci.captures was
    # unconditionally passed as `[]`, discarding the correctly-typed
    # list _lower_LambdaExpr had just computed), a forward-decl-vs-
    # definition ctype mismatch ("conflicting types") once two such
    # lambdas existed in the same translation unit (real repro: Tools/
    # unittestgui/unittestgui.py's `errorListbox.bind("<Double-1>",
    # lambda e, self=self: self.showSelectedError())`). Scoped to
    # `not ci.env_struct` so a real (env-struct-based) nested closure's
    # OWN declared params, which can legitimately share a name with an
    # outer captured variable via shadowing, are unaffected -- those
    # still resolve their param type the normal way below.
    _lambda_capture_types = gimple_ctypes.captures_dict(ci.captures) if not ci.env_struct else {}
    # The call site's own answer for this function's parameters (a lambda
    # handed to `map`/`filter`/`sorted(key=)`, whose element type the call
    # site resolved and bound to the lambda's param names). A FALLBACK, not
    # an override: the body's usage evidence above is the primary answer and
    # this only fills in for a parameter it says nothing about, which is the
    # case that used to default to `int64_t` and turn a real string argument
    # into a decimal address (`sorted(names, key=lambda s: k3(s))` — see
    # `ci.call_site_param_types`'s own comment).
    _call_site_types = dict(ci.call_site_param_types)
    for pname, ptype in node.params:
        if pname in _lambda_capture_types:
            _var_put(gen, pname, _lambda_capture_types[pname])
        elif _ann_absent(ptype) and pname in inferred_params:
            _var_put(gen, pname, inferred_params[pname])
        elif _ann_absent(ptype) and pname in _call_site_types:
            _var_put(gen, pname, _call_site_types[pname])
        else:
            _var_put(gen, pname, gen._resolve_type(ptype))

    # Seed captured variables into var_types so that calls to captured
    # function-pointer parameters (e.g. cmp_fn captured from outer scope)
    # are recognised by the indirect-call guard in _lower_call.  The
    # actual value is read via _env->name in _lower_IdentExpr, but the
    # type must be visible here so the call-site path is taken.
    for cap_name, cap_type in ci.captures:
        if cap_name not in gen.var_types:
            _var_put(gen, cap_name, cap_type)

    # re.sub callbacks: force match param to char * and return type to char *
    if ci.is_re_sub_callback and node.params:
        match_param = node.params[0][0]
        _var_put(gen, match_param, 'char *')

    if node.return_type:
        ret_type = gen._resolve_type(node.return_type)
        # The SAME body-sensitive decision `gen_func` makes for a top-level
        # definition (see there): a `-> Tuple[...]` return whose body builds
        # the tuple as a RUNTIME (list-backed) tuple literal returns
        # `MojoList *`, not the synthesized by-value struct. Without this, a
        # lifted nested comptime fn like test/atomic's `comptime_fn ->
        # Tuple[Bool, Int32, Int32]` (body `return (success, expected,
        # atom.load())`) declares a struct return while its body emits a
        # `MojoList *` runtime tuple, and the return lowering casts the list
        # pointer to the struct — invalid C (`non-register as LHS of unary
        # operation` under -fgimple; measured 2026-10-22 part 4 integration,
        # the in-TU mono comptime-fn return of the 8-sweep-regression class).
        if (isinstance(ret_type, str)
                and ret_type.startswith('MojoTuple_')
                and not gimple_ctypes._body_builds_struct_tuple(
                        getattr(node, 'body', None))):
            ret_type = 'MojoList *'
    else:
        ret_type = gen._infer_return_type(node.body, node)
    if ci.is_re_sub_callback:
        ret_type = 'char *'
    gen.func_ret_type = ret_type
    gen.current_func_ret_ann = (
        node.return_type if isinstance(node.return_type, str) else '')

    # Build parameter list (env pointer first, then actual params)
    param_strs = []
    if ci.env_struct:
        param_strs.append(f"{ci.env_struct} * _env")
    ci.inferred_params = {}
    seen_varargs = False
    for i, (pname, ptype) in enumerate(node.params):
        # Strip Mojo parameter modifiers (inout, borrowed, etc.)
        bare = gimple_ctypes._strip_mojo_param_modifiers(pname.lstrip('*'))
        if pname.startswith('**'):
            # **kwargs -> a real MojoDict* param (forwarding pattern)
            ctype = 'MojoDict *'
            _var_put(gen, bare, ctype)
            ci.inferred_params[pname] = ctype
            param_strs.append(f"{ctype} {bare}")
            continue
        if pname.startswith('*'):
            # *args -> one MojoList* param; callers pack the loose args into it
            if seen_varargs:
                continue
            seen_varargs = True
            ctype = 'MojoList *'
            _var_put(gen, bare, ctype)
            ci.inferred_params[pname] = ctype
            param_strs.append(f"{ctype} {bare}")
            continue
        if ci.is_re_sub_callback and i == 0:
            # First (match) param is always char * for re.sub callbacks
            ctype = 'char *'
        elif pname in _lambda_capture_types:
            # Same ci.captures-sourced type used to seed var_types
            # above (and to build the forward declaration in
            # _lower_LambdaExpr) — this second, independent ctype
            # computation for the REAL definition's param_strs must
            # agree with it too, or the forward decl and definition
            # mismatch exactly like the bug this whole capture-priority
            # mechanism exists to fix (see the comment above the
            # `_lambda_capture_types` assignment).
            ctype = _lambda_capture_types[pname]
        elif _ann_absent(ptype) and pname in inferred_params:
            ctype = inferred_params[pname]
        elif _ann_absent(ptype) and pname in _call_site_types:
            # Same fallback as the var_types seeding above, and it must be
            # the same answer: this loop is what DECLARES the parameter, so
            # a disagreement with the body would be a definition whose own
            # `var_types` seed contradicts its signature.
            ctype = _call_site_types[pname]
        else:
            ctype = gen._param_ctype(pname, ptype, node)
        _var_put(gen, pname, ctype)
        ci.inferred_params[pname] = ctype   # cache for forward decl in Phase 2b
        # Rename C keywords / struct-typedef-colliding names used as
        # parameter names (e.g. 'default', 'asm', or a struct-name shadow
        # like `A` — see `_param_safe_name`'s own docstring).
        safe_bare = gen._param_safe_name(bare)
        if safe_bare != bare:
            gen._c_names[bare] = safe_bare
            _var_put(gen, bare, ctype)
        param_strs.append(f"{ctype} {safe_bare}")
    ci.inferred_ret = ret_type               # cache for forward decl in Phase 2b
    # Update func_return_types so callers generated after this closure see the right type
    gen.func_return_types[ci.lifted_name] = ret_type
    # Register param types so _emit_call can coerce/pack arguments at closure call
    # sites. Keep the usage-inferred type for normal params; for *args use the '...'
    # packing sentinel (or a concrete MojoList* when **kwargs is also present), and
    # **kwargs -> MojoDict*, matching the emitted params above.
    closure_param_ctypes = []
    if ci.env_struct:
        closure_param_ctypes.append(f"{ci.env_struct} *")
    _has_kw = any(pn.startswith('**') for pn, _ in node.params)
    for pname, _ in node.params:
        if pname.startswith('**'):
            closure_param_ctypes.append('MojoDict *')
        elif pname.startswith('*'):
            closure_param_ctypes.append('MojoList *' if _has_kw else '...')
            if not _has_kw:
                break
        else:
            closure_param_ctypes.append(ci.inferred_params.get(pname, 'int64_t'))
    gen.func_param_types[ci.lifted_name] = closure_param_ctypes
    params_str = ', '.join(param_strs) if param_strs else 'void'

    # The float/word boundary mark, the lifted twin of `gen_func`'s: this
    # closure's C return type is a raw `double` while its parameters are
    # int64_t words, so a call through its VALUE (the word ABI —
    # `mojo_fnptr_call_N` / the `_mojo_word_` entry, the float-function-
    # called-through-a-value bug) hands each word a double
    # BOX, and the body's float arithmetic must read it with
    # `mojo_box_double` instead of casting the word (a bare `(double)` of
    # the word reads the box's ADDRESS: `f = lambda x: x / 2; f(3.0)`
    # printed 2175101184.0 for 1.5). A plain integer word still promotes
    # (`mojo_box_double` answers a non-box as its own value).
    if gimple_ctypes.TypeLattice.is_double(_as_str(ret_type)):
        for pname, ptype in node.params:
            if pname.startswith('*'):
                continue
            bare = gimple_ctypes._strip_mojo_param_modifiers(pname.lstrip('*'))
            if not gimple_ctypes.TypeLattice.is_word(
                    _as_str(ci.inferred_params.get(pname, ''))):
                continue
            gen._word_mark_boxed(bare)
            _sb = gen._param_safe_name(bare)
            if _sb != bare:
                gen._word_mark_boxed(_sb)

    # A doubly-nested closure's by-reference captures live in ITS OWN parent —
    # this lifted function — so the boxing setup `gen_func` does for a
    # top-level function has to be done here too, keyed by `ci.lifted_name`
    # (which is exactly how `discover_closures` keys this function's own
    # nested defs). Without it a `{mut x}` capture two levels down declared
    # `x` as an ordinary scalar, and the env-fill then assigned that scalar to
    # an `int64_t *` field: "non-trivial conversion in 'var_decl'"
    # (benchmarks/memory/bench_heap_parallel's `call_fn` -> `task_body`
    # -> `{mut checksum}`). Same three calls, same order, as `gen_func`:
    # seed the boxed-pointer declarations, seed the address-taken locals, then
    # allocate each box once in the prologue.
    gen._seed_mut_captured_local_types(ci.lifted_name)
    gen._seed_addressed_locals(node.body)
    gen._emit_mut_local_box_allocs(node)

    # A lifted closure is an ordinary function and owes the same per-function
    # local-type pre-pass a top-level `def` gets (`gen_module`'s Pass 1.3b,
    # which populates `_inferred_var_types`). Without it, a nested `def`'s
    # locals were typed by the FIRST assignment alone: `info = None` declares
    # the slot `int` (`_lower_IdentExpr`'s None case), and a later
    # `info = table[key]` (a boxed `MojoDict *`) is then emitted as
    # `info = (int)_tN;` — the pointer truncated to 32 bits on arm64.
    # `_gen_stmt_AssignStmt` already consults
    # `_inferred_var_types[current_func_name]` to widen such a slot before the
    # first `_declare_var`; this just makes that table exist for a closure.
    gen._inferred_var_types[ci.lifted_name] = gen._infer_local_var_types(node)

    gen._emit_label("bb_2")
    # `{mut}`-capture-spec names (ClosureInfo.mut_names): the env
    # struct field is a POINTER (see the struct-typedef emission's own
    # `field_ctype` widening). GIMPLE forbids dereferencing a compound
    # expression like `_env->name` directly (the same "component_ref
    # can't be used directly" restriction the by-value path already
    # works around by loading into a temp first) -- load the pointer
    # into a plain local ONCE here, then every read/write in the body
    # (`_lower_IdentExpr`/`_write_dest`) dereferences that simple local
    # instead, which GIMPLE does allow (mirrors the existing `*{temp}`
    # pattern used throughout this file, e.g. UnsafePointer derefs).
    for _mn in sorted(ci.mut_names):
        if _mn in gen._captures:
            _ptr_ctype = f"{gen._captures[_mn]} *"
            _ptr_var = f"_mutptr_{_mn}"
            gen._declare_var(_ptr_var, _ptr_ctype)
            build.assign(gen, f'{_ptr_var}', f'{gen._env_param}->{gimple_ctypes._c_field_name(_mn)}')
            gen._gimple_mut_ptr[_mn] = _ptr_var
    for stmt in node.body:
        gen.gen_stmt(stmt)
        if getattr(gen, '_function_ended', False):
            break
    # The fallthrough half of the ownership wiring every other function body
    # gets (gen_func / _gen_struct_method): see `_gen_lifted_closure`.
    gen._emit_fallthrough_frees(node)

    # See _reset_func's own comment on `_func_used_setjmp` /
    # _gen_struct_method's identical handling just above -- a lifted
    # closure whose OWN body emitted a real setjmp must not be tagged
    # `__GIMPLE` either, for the same reason.
    # Tag in declaration-specifier position (before the return type), for
    # the same reason as emit_funcs' method header: after a pointer return
    # the tag is ignored by gcc -fgimple.
    _sig_kw = '' if gen._func_used_setjmp else '__GIMPLE '
    lines = [
        f"{_sig_kw}{ret_type} {ci.lifted_name} ({params_str})",
        "{",
        *gen.decls,
        *ginf.body_text(gen),
        "}",
    ]
    gen._captures  = {}
    gen._env_param = ''
    gen._gimple_mut_ptr = {}
    gen._lambda_outer_closures = {}
    gen._pop_import_scope()
    return '\n'.join(lines)


def _retype_slot_local(gen, vn: str, ctype: str) -> str:
    """Declare the tuple-unpack target `vn` at `ctype`, minting a fresh C
    variable when an earlier loop already gave the name an incompatible
    declaration; return the name to store the slot's value into.

    `slot_types` comes from the GENERATOR's own unified per-slot type list
    (`_generator_tuple_yield_slot_ctypes`), so it — not the destination
    name's existing declaration — is what decides how a slot is read and
    what the destination must hold. `_declare_var` is first-decl-wins by
    design (an ordinary rebinding keeps coercing to the first C type), but a
    loop target reused across two sibling loops of different value kinds is
    exactly the case where the first declaration is stale: the slot's value
    cannot be held in it, and reading the name through it is a silent
    miscompile (a boxed word printed as the bytes of its pointer, a double
    truncated through a `char *`, a string or int stored into a
    `MojoList *` and printed as a pointer or SIGSEGV).

    `force=True` mints the fresh variable and repoints every later read of
    `vn`; the stale per-name metadata goes with it, so this is the ONE place
    a slot rebind resets a target."""
    gen._declare_var(vn, ctype, force=True)
    gen._actual_types.pop(vn, None)
    _elem_put(gen, vn, None)
    return gen._cname(vn)


def _bind_list_slot_pointer(gen, vn: str, list_ptr: str, i: int,
                            tagged: bool = False) -> None:
    """Bind target `vn` to the `MojoList *` held in slot `i` of the boxed tuple
    at `list_ptr` (the nested-tuple and list-valued slot arms of
    `_emit_generator_tuple_unpack`).

    The list arms route their retype through `_retype_slot_local` — a sibling
    loop that already bound this name (`for row in ['a']:` then
    `for row, f in gen():`) fixed its C type, and the pointer store would be
    an incompatible assignment into it (`char *`, or a boxed word that then
    prints the raw pointer). A name already holding a list keeps its
    declaration.

    `tagged` is the nested-tuple slot: the slot's word is a private
    `[tag, word, ...]` pair list (see runtime/fire_coro_gen.c's
    `tuple_box_tagged`), so the name is bound to its Python VALUE view — the
    ordinary tuple-marked `MojoList *` from `mojo_tagged_tuple_unbox` — and
    marked as carrying per-slot kinds. Converted ONCE here, at the unpack
    site, so print/repr, destructuring, iteration, `len` and indexing all use
    the ordinary tuple consumers; exposing the flat tag list as the slot's
    value is what made `print(row)` spell `[0, 1, 0, 2]`."""
    _cur = gimple_ctypes._var_of(gen, vn)
    if _cur is not None and not gimple_ctypes.TypeLattice.is_list(_cur):
        cvn = _retype_slot_local(gen, vn, 'MojoList *')
    else:
        gen._declare_var(vn, 'MojoList *')
        cvn = gen._cname(vn)
    raw = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [list_ptr, f"{i}"])
    if tagged:
        # The box conversion is its own call (a runtime call's arguments are
        # VALUES, never a nested call expression — see `_rt_call`).
        raw = gen._rt_call('int64_t', 'mojo_tagged_tuple_unbox', [raw])
    pv = gen._coerce_to_type('int64_t', 'MojoList *', raw)
    gen._copy(f"{cvn}", pv)
    if tagged:
        # Per-slot kinds are the tuple's own record of each element's kind, so
        # a destructuring read (`a, b = <vn>`) takes the boxed element read
        # (a str/float/None slot stays itself) instead of `mojo_list_get_int`.
        gen._word_mark_slot_kinds(cvn)


def _emit_generator_tuple_unpack(gen, var_names: list, slot_types: list, list_ptr: str,
                                 nested_flags: list | None = None,
                                 slot_elems: list | None = None) -> None:
    """Unpacks a boxed-tuple `MojoList *` (produced by a tuple-yielding
    compiled generator's `_cpp_yield_tuple` boxing — see that method's
    docstring for the producer side) into `var_names`, one runtime
    accessor call per slot, using the generator's own statically-
    unified per-slot type list (`slot_types`, from
    `_generator_api[...]['tuple_slot_ctypes']` —
    see `_generator_tuple_yield_slot_ctypes`). Shared by every
    compiled-generator tuple-target `for` consumer
    (`_gen_for_generator_iter`/`_compr_generator_loop`) so the two
    can't silently diverge on how a boxed tuple is read back apart.

    Mirrors `_gen_for_list`'s existing `for (a, b) in <list-of-
    tuples>:` per-slot accessor dispatch (int/double/str, chosen via
    TypeLattice.list_suffix) — kept as its OWN narrow helper rather
    than merged into that method's inline tuple-unpack block, since
    `_gen_for_list`'s is_tuple branch carries additional
    dict.items()-specific "slot 0 is always the string key" logic
    that has no equivalent here: a compiled generator's tuple yield
    has no such convention, every slot's type comes straight from
    `slot_types`.

    `slot_types` is the AUTHORITY for both how a slot is read and what its
    destination must hold; a name whose existing declaration disagrees (a
    sibling loop that already bound it) is retyped by `_retype_slot_local`
    rather than read through the stale type. That is what keeps
    `for row in ['a']:` followed by `for row, f in gen():` from printing a
    boxed word as a C string, or a string/int slot through a `MojoList *`."""
    for i, vn in enumerate(var_names):
        slot_elem = slot_types[i] if i < len(slot_types) else 'int64_t'
        # A slot that is a nested tuple: read the boxed slot word, which is
        # the private tagged pair list (`[tag, word, ...]`), and bind the name
        # to its Python VALUE view — an ordinary tuple-marked `MojoList *`
        # with per-slot kinds (see `_bind_list_slot_pointer`'s `tagged` arm).
        # Converting here, once, is what keeps every consumer of the value a
        # plain tuple read: `print(row)` used to print the raw tag list.
        if nested_flags and i < len(nested_flags) and nested_flags[i]:
            _bind_list_slot_pointer(gen, vn, list_ptr, i, tagged=True)
            continue
        if gimple_ctypes.TypeLattice.is_list(slot_elem):
            # A list-valued slot (`coro._tuple_slot_kind`'s 'list:<elem>'):
            # read the pointer bits back as the list, and record its element
            # type so `for x in <vn>` reads the elements with the right
            # accessor (`_elem_of`), not as int64_t words.
            _bind_list_slot_pointer(gen, vn, list_ptr, i)
            if slot_elems and i < len(slot_elems) and slot_elems[i]:
                _elem_put(gen, vn, slot_elems[i])
            continue
        gen._declare_var(vn, slot_elem)
        cvn = gen._cname(vn)
        suf = gimple_ctypes.TypeLattice.list_suffix(slot_elem)
        vt = _var_spelling(gen, vn, slot_elem)
        if suf == 'str':
            ts = gen._rt_call('char *', 'mojo_list_get_str', [list_ptr, f"{i}"])
            if gimple_ctypes.TypeLattice.is_cstr(vt):
                gen._copy(f"{cvn}", ts)
                gen._actual_types[vn] = 'char *'
            elif gimple_ctypes.TypeLattice.is_word(vt):
                ip = gen._cast('int64_t', ts)
                gen._copy(f"{cvn}", f"{ip}")
                # Recover the real string type on later reads (print(),
                # f-strings, method args) — mirrors _gen_for_list's
                # identical fixup for the same "boxed into an int64_t
                # var" situation.
                gen._actual_types[vn] = 'char *'
            else:
                # A sibling loop typed this name as a pointer/container/double
                # and it cannot hold the slot's string: retype it, never cast
                # the string word into the stale declaration (a `MojoList *`
                # or `double` holding a `char *` prints a pointer, or
                # SIGSEGVs).
                cvn = _retype_slot_local(gen, vn, 'char *')
                gen._copy(f"{cvn}", ts)
                gen._actual_types[vn] = 'char *'
        elif gimple_ctypes.TypeLattice.is_double(suf):
            dv = gen._rt_call('double', 'mojo_list_get_double', [list_ptr, f"{i}"])
            if not gimple_ctypes.TypeLattice.is_double(vt):
                # The slot is a double, so a name an earlier loop declared as
                # an int word (or anything else) must be doubled, not coerced
                # down to its first C type: `print(row)` of 1.5 through an
                # `int64_t` printed 1.
                cvn = _retype_slot_local(gen, vn, 'double')
            gen._copy(f"{cvn}", dv)
        elif gimple_ctypes.TypeLattice.is_word(slot_elem):
            # A slot whose static type is only the int64_t default: the yielded tuple records the
            # slot's kind at run time (a string, a None, a float box -- the stack-switch yield
            # boxes through `mojo_list_append_word`), so read it BOXED. An integer slot comes back
            # as the same raw word it always did; a None / string slot is spelled by its kind
            # instead of printing as 0 / a pointer's decimal. The criterion is the SLOT's type,
            # not the destination's stale declaration: reading it through a `char *` an earlier
            # loop declared printed the box's bytes as a C string.
            if not gimple_ctypes.TypeLattice.is_word(vt):
                cvn = _retype_slot_local(gen, vn, 'int64_t')
            else:
                gen._actual_types.pop(vn, None)
            raw = gen._rt_call('int64_t', 'mojo_list_get_boxed', [list_ptr, f"{i}"])
            gen._word_mark_boxed(cvn)
            # The slot's kind is only known at run time, so the name is a TAGGED
            # word: arithmetic selects by the box's kind (`b + 1` stays an int),
            # and a None box compares `== None`. A bare int is not a box and the
            # select answers its integer, so an int slot is unchanged.
            gen._word_mark_tagged(cvn)
            gen._copy(f"{cvn}", raw)
        else:
            # The slot is a concrete non-scalar type (`MojoDict *`, a struct
            # pointer, ...) whose word is the raw pointer. The name must be
            # declared at that type, not at whatever an earlier loop left, or
            # the pointer prints as an integer/float.
            _want = _elem_name(slot_elem)
            if _elem_name(vt) != _want:
                cvn = _retype_slot_local(gen, vn, _want)
            else:
                gen._actual_types.pop(vn, None)
            raw = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [list_ptr, f"{i}"])
            gen._safe_coerce_emit('int64_t', _want, raw, cvn)


def _gen_for_unknown_generator(gen, var: str, gen_val: str, body: list,
                               node=None, shadow_name=None):
    """`for x in <a MojoGenerator* whose API is not known statically>:`.

    A `MojoGenerator *` normally carries its resume/value/destroy API in
    `_generator_var_api`, recorded where the generator value was CONSTRUCTED.
    That table is per-function (it must be emptied between functions — see
    `_reset_func` and `test_gimple_lint.py`'s `value tables`), so a value that
    ESCAPES one function and comes back through a plain call arrives with the
    handle intact and the API unknown. `_mojo_iter` (myinterpreter.py) is the
    shape: it returns `_mojo_struct_iter_steps(...)` on one path and
    `iter(value)` on the other, so its static return type is
    `MojoGenerator *` while the runtime word can also be an ordinary
    container/iterator (bug:CODEGEN_loop_over_plain_function_returning_
    generator; `for value in _mojo_iter(x):` used to be dropped with
    `mojo_unsupported_iter`).

    Two arms, decided at RUN time from the word itself — no static guess:

    * a live generator handle (`__mojo_async_iscoroutine` is the runtime's
      live-handle registry lookup, so nothing is read out of a non-handle) is
      driven LAZILY through the generic entry points the per-generator
      trampolines themselves funnel into: resume / value / destroy. Lazy is
      what keeps a `break` (and an unbounded generator) meaning what it means
      in Python.
    * anything else goes through `mojo_iter_word`, the runtime's documented
      dispatch for "a word of unknown kind" (list, list-iterator, dict keys,
      set, str/bytes, a handle registered by a call through a function value)
      and is iterated as the list it yields. That is the arm `make([7, 8])`
      needs: `iter(v)` lowers to the value itself, so the handle-typed word
      really is the argument list.

    Any other word (an int, a bogus pointer) raises the runtime's catchable
    `TypeError: object is not iterable` from `mojo_iter_word`, which is
    CPython's answer, instead of the old diagnostic-plus-zero-iterations.

    The target is bound as a word of UNKNOWN KIND (`_dyn_word_locals`,
    `_boxed_vals`/`_tagged_word_vals` when the handle's yields may be boxed):
    the generic handle protocol carries no value-kind in the WORD, so an int
    or a string pointer is just the yielded slot word and printing/str/==
    must ask the runtime (`mojo_cstr_or_int_str`, `mojo_repr_boxed`,
    `_tagged_arith_select` and friends) — the same representation `next(word)`
    produces. The KIND itself is not guessed: a handle registered by
    `mojo_gen_note_a3` at the `return` that let it escape is read through
    `mojo_gen_handle_value`, which boxes a declared `double`/`bool` yield so
    `print(x)` shows 0.5 / True instead of the slot's bits. A handle whose
    signature is still unregistered (a separately compiled module, a
    container round-trip) keeps the raw word: that is the honest answer for a
    kind nobody recorded.
    """
    word = gen._to_int64('MojoGenerator *', gen_val)
    # Declared BEFORE either arm: both arms must name the identical C
    # variable (only one ever runs), the same rule the dict/list dual
    # dispatch follows (`share_var_with_sibling_arm`).
    _one = _single_loop_target_name(var)
    if _one is not None:
        var = _one
    elif for_target_is_tuple(var):
        # A real MULTI-slot target over a generator whose yield arity is
        # unknown: unpacking needs to know the yielded word is the tuple's
        # list, which is exactly the fact this path does not have. Refuse by
        # name, the same refusal `_gen_for_generator_iter` raises for a
        # generator whose yields are not tuples — the loop is not lowered
        # with an unstatically-typable target.
        _callee = '<unknown>'
        _it = getattr(node, 'iterable', None)
        if (isinstance(_it, gimple_ctypes.CallExpr)
                and isinstance(getattr(_it, 'func', None),
                               gimple_ctypes.IdentExpr)):
            _callee = _as_str(_it.func.name)
        raise coro_mod.multi_slot_for_refusal(var, _callee)
    gen._declare_var(var, 'int64_t', force=(var == shadow_name))
    gen._dyn_word_locals.add(_as_str(var))
    if shadow_name:
        gen._dyn_word_locals.add(_as_str(shadow_name))

    bb_handle = gen._new_bb()
    bb_container = gen._new_bb()
    bb_after = gen._new_bb()
    is_handle = gen._rt_call('_Bool', '__mojo_async_iscoroutine', [word])
    gen._cond_goto(is_handle, bb_handle, bb_container)

    gen._emit_label(bb_container)
    lst = gen._rt_call('MojoList *', 'mojo_iter_word', [word])
    # Its slots may be kind-tagged (a drained generator records each
    # element's kind), so read them by kind rather than as raw int64_t.
    gen._word_mark_slot_kinds(_as_str(lst))
    gen._gen_for_list(var, lst, body, shadow_name=shadow_name,
                      share_var_with_sibling_arm=True, proven_real=True)
    gen._goto(bb_after)

    gen._emit_label(bb_handle)
    bb_cond = gen._new_bb()
    bb_body = gen._new_bb()
    bb_post = gen._new_bb()
    bb_handle_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    none_word = gen._rt_call('int64_t', 'mojo_box_none', [])
    more64 = gen._rt_call('int64_t', '__mojo_gen_resume', [word, none_word])
    # The generic entry point answers an int64_t (the per-generator
    # trampolines re-narrow it to _Bool); a raw-GIMPLE comparison must be
    # made at the value's own type, so materialize the zero and compare.
    zero64 = gen._new_val('int64_t', '0LL')
    more = gen._cmp(more64, '!=', zero64)
    gen._cond_goto(more, bb_body, bb_handle_after)
    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    # The value is read by the handle's REGISTERED yield kind where there is
    # one (`mojo_gen_handle_value` boxes a double/bool so the target can be
    # rendered as the value it is), and left as the raw slot word otherwise.
    # Either way the target is a word of unknown kind, so it is also marked as
    # a boxed/tagged word: the sibling container arm already does that for the
    # shared variable (share_var_with_sibling_arm), and this arm needs the same
    # treatment for its OWN body, which is emitted separately.
    gen._word_mark_boxed(gen._cname(var))
    gen._word_mark_tagged(gen._cname(var))
    val = gen._rt_call('int64_t', 'mojo_gen_handle_value', [word])
    gen._copy(f"{gen._cname(var)}", val)
    gen.loop_stack.append((bb_post, bb_handle_after))
    gen._gen_loop_body(body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    # `break` lands on bb_handle_after too, so the destroy below runs on
    # every way out of the loop, exactly like the known-API arm.
    gen._emit_label(bb_handle_after)
    # Ownership: only a generator this loop's own iterable expression
    # CREATED (`for x in f(...)`) is destroyed here. A handle held in a
    # variable may be re-read later, and destroying it here made a second
    # consumption a use-after-free — the same rule `_gen_for_iter` applies
    # to the known-API arm (`destroy_after`).
    if isinstance(getattr(node, 'iterable', None), gimple_ctypes.CallExpr):
        gen._rt_void('__mojo_gen_destroy', [word])
    gen._goto(bb_after)

    gen._emit_label(bb_after)


def _gen_for_generator_iter(gen, var: str, gen_val: str, api: dict, body: list,
                            destroy_after: bool = True, shadow_name=None):
    """for x in <supported generator call>(): ... — <base>_resume()/
    <base>_value() deliberately mirror _gen_for_struct_iter's existing
    __has_next__/__next__ convention immediately below (resume both
    advances the coroutine to its next co_yield/completion AND reports
    whether one was produced; value reads the most recently produced
    one without advancing) — the established "returns 2 things" scheme
    this codegen already uses for iteration, reused rather than
    invented fresh for generators.

    `destroy_after`: whether to call <base>_destroy() once the loop is
    fully drained — True for the original Milestone B shape (the
    iterable expression IS the generator construction call, so this
    loop is the value's only reference and its only chance to be
    freed), False when the caller (_gen_for_iter) determined the
    generator instead came from a plain variable that may still be
    read again afterward — destroying it unconditionally there is a
    real use-after-free the first time that variable is consumed a
    second time. See the call site in _gen_for_iter for the full
    rationale.

    `shadow_name`: the iterable's own name when it is the loop target too
    (`for g in g:`) -- see `_gen_for_iter`'s snapshot.

    The loop target is retyped when an earlier sibling loop already declared
    the same name with a different yield kind (`for v in gen_bool():` then
    `for v in gen_float():`). `_declare_var` is first-decl-wins, so without
    `force` the second loop stored a `double` into the first loop's `_Bool`.
    The list/dict/set loops make the same choice (`force=` on the
    `var_types` mismatch); this is that rule for generators."""
    base, vct = api['base'], api['value_ctype']
    # `for a, b in <tuple-yielding generator>():` — `var` arrives as
    # the literal string "(a, b)" (see _gen_for_list's identical
    # tuple-target string convention; ForStmt.target is always a plain
    # str). Only unpack per-slot when this generator's own
    # registration proved it's REALLY a tuple-yielder (`tuple_slot_
    # ctypes` non-None, from `_generator_tuple_yield_slot_ctypes`) —
    # a plain (non-tuple) generator that happens to be consumed with a
    # tuple-looking target is a pre-existing, unrelated mismatch this
    # fix doesn't attempt to handle (falls through to the ordinary
    # single-name declare below, unchanged prior behavior).
    tuple_slot_ctypes = api.get('tuple_slot_ctypes')
    tuple_slot_nested = api.get('tuple_slot_nested')
    tuple_slot_elems = api.get('tuple_slot_elems')
    is_tuple_target = (for_target_is_tuple(var)
                       and tuple_slot_ctypes is not None)
    if is_tuple_target:
        var_names = gen._split_top_level_comma(var[1:-1])
        # The per-slot names are declared by `_emit_generator_tuple_unpack`
        # below, from the generator's OWN per-slot types. Declaring `var` here
        # as well is what emitted `MojoList * (text, name, spec);` — not a C
        # declaration, and the reason EVERY tuple-target generator consumer
        # failed to compile (gcc: "expected ')' before ',' token"), both in
        # `Tools/c-analyzer/c_parser/preprocessor/__init__.py` and in
        # `test_gimple_generator_runner.py`'s four `gen_tuple_slot_*` cases.
    else:
        var_names = None
        # `for x, in gen():` binds ONE name and `var` is the literal string
        # `'(x,)'`. A real multi-slot target over a generator whose yield
        # arity was never recorded is a different mismatch, refused below.
        _one = _single_loop_target_name(var)
        if _one is not None:
            var = _one
        elif gimple_ctypes.for_target_is_tuple(var):
            # A real MULTI-slot target (`for a, b in g():`) over a generator
            # that yields ONE value per resume: `tuple_slot_ctypes` is None
            # because the generator's yields are not tuple literals. There is
            # no lowering — this scalar model has no iterator protocol, so
            # unpacking the value is not something it can do — and the old
            # fall-through declared the target STRING `(a, b)` as a variable
            # name, which is not C (`gcc: expected ')' before ',' token`).
            # Refuse by name rather than emit that, matching this project's
            # "fall back to interpreting the module from source" convention.
            # The message lives in mojo/middle/coro.py beside the pipeline
            # pre-pass that raises the same refusal earlier (before the
            # unknown-declaration pass can answer with a less-specific
            # diagnostic for the same program): one builder, one wording.
            raise coro_mod.multi_slot_for_refusal(var, api.get('base'))
        # Retype a name a sibling loop already declared with another kind
        # (see the docstring); `force` mints a fresh C name and rebinds every
        # later read of `var` in this body to it. Same rule as the list arm
        # of `_gen_for_list`.
        gen._declare_var(var, vct,
                         force=(var == shadow_name)
                         or gimple_ctypes._declared_as_other(gen, var, vct))

    bb_cond  = gen._new_bb(); bb_body  = gen._new_bb()
    bb_post  = gen._new_bb(); bb_after = gen._new_bb()
    bb_check_exc = gen._new_bb()
    gen._goto(bb_cond)

    gen._emit_label(bb_cond)
    cond_t = gen._rt_call('_Bool', f"{base}_resume", [gen_val])
    gen._cond_goto(cond_t, bb_body, bb_check_exc)

    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    val = gen._rt_call(vct, f"{base}_value", [gen_val])
    if api.get('boxed_container'):
        gen._word_mark_boxed_container(val)
    if is_tuple_target:
        gen._emit_generator_tuple_unpack(var_names, tuple_slot_ctypes, val, tuple_slot_nested,
                                         tuple_slot_elems)
        # A generator that iterates a kind-mixed list parameter yields BOXES in
        # its int64_t slots (see cpp_core's `_cpp_mixed_list_params` read), so
        # the unpacked names must resolve them at each use.
        # Each int64_t name is a TAGGED word, as the single-target arm below
        # marks it: a None yield must print None and compare `== None`, and an
        # arithmetic operand must read by kind (`b + 1` must stay an int). Marking
        # only `_boxed_vals` left the box to the untagged double arm, which read
        # `11` back as `11.0`.
        if api.get('mixed_slots'):
            for _mvn in var_names:
                if gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, _mvn)):
                    gen._word_mark_boxed(gen._cname(_mvn))
                    gen._word_mark_tagged(gen._cname(_mvn))
    else:
        gen._copy(f"{gen._cname(var)}", val)
        if api.get('mixed_slots') and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var)):
            # A tagged word, exactly as `next(g)` binds one (emit_calls):
            # rendered by kind, and the operator lowering reads its kind
            # (`_tagged_arith_select`). Without the tagged mark `x * 2` took
            # the plain box-as-double arm and printed `2.0` for an int yield.
            gen._word_mark_boxed(gen._cname(var))
            gen._word_mark_tagged(gen._cname(var))
        elif gimple_ctypes.TypeLattice.is_word(vct) and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, var)):
            # An int64_t value slot may carry a string pointer the kind analysis could
            # not prove (a word read out of a runtime-kinded list): the loop variable
            # is a word of unknown kind, so print / str / ==  ask the run time.
            gen._dyn_word_locals.add(_as_str(var))
    gen.loop_stack.append((bb_post, bb_after))
    gen._gen_loop_body(body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    # `_resume` reporting "no value" is ambiguous between genuine
    # exhaustion and an uncaught exception that unwound the whole
    # generator body (Milestone D — see fire_runtime.h's long comment
    # on _mojo_exc_pending). Disambiguate before treating this as an
    # ordinary end-of-loop.
    gen._emit_label(bb_check_exc)
    gen._emit_generator_pending_exc_check(gen_val, base, destroy_after, bb_after)
    gen._emit_label(bb_after)
    if destroy_after:
        gen._rt_void(f"{base}_destroy", [gen_val])


def _emit_generator_pending_exc_check(gen, gen_val: str, base: str,
                                       destroy_after: bool, bb_not_pending: str):
    """Shared by every ordinary (never-suspended) GIMPLE consumer of a
    compiled generator's `_resume` (this method, next()'s lowering, and
    indirectly _cpp_yield_from's own analogous C++-side check) —
    Milestone D. Called right after `_resume` reports false: if the
    false was actually a propagated exception (mojo_exc_pending_get()),
    clear the flag and call mojo_raise() for real — safe here because
    this call site is ordinary GIMPLE C code that was never itself
    suspended, so the longjmp only crosses live, ordinary C frames (see
    fire_runtime.h). Otherwise falls through to `bb_not_pending`
    (ordinary ends-of-iteration handling, unchanged)."""
    pending_t = gen._rt_call('int', 'mojo_exc_pending_get', [])
    bb_pending = gen._new_bb()
    gen._cond_goto(pending_t, bb_pending, bb_not_pending)
    gen._emit_label(bb_pending)
    gen._rt_void('mojo_exc_pending_set', ['0'])
    if destroy_after:
        gen._rt_void(f"{base}_destroy", [gen_val])
    gen._rt_void('mojo_raise', [])


def _gen_for_iter_cursor(gen, node, var: str) -> None:
    """`for x in it:` over a resumable iterator local — see
    `_gen_for_iter`'s call site. Resumes from the shared cursor and leaves
    it exhausted.

    The cursor advance belongs at the TOP of the body, immediately after
    the read, not in `bb_post` after it. That is the Python invariant:
    by the time the loop body runs, the iterator is already one past the
    element just yielded, so a `next(it)` inside the body reads the
    FOLLOWING one. With the advance in `bb_post`, `cur` still pointed AT
    the element the loop had just handed to `var` while the body ran, and
    `next(it)` read exactly that one again — so `walk([1,2,3,4])` below
    printed `[1, 1, 3, 3]` (two elements consumed, each reported twice,
    and half the iterations lost) where CPython prints `[1, 2, 3, 4]`.

    This is the same shape CPython's
    `Tools/cases_generator/analyzer.py::check_escaping_calls` uses:

        tkn_iter = iter(stmt.contents)
        for tkn in tkn_iter:
            ...
                next(tkn_iter)

    `bb_post` stays on `loop_stack` so `break`/`continue` still land
    somewhere correct; it is now just the jump back to `bb_cond`. A
    `continue` is still right, precisely because the advance has already
    happened by the time the body is reached.
    """
    rec = itc.cursor_for(gen, gen._cname(node.iterable.name))
    cur = rec['cursor']
    vct = itc.element_ctype(rec)
    # One value per step, so `for x, in it:` is ONE name — see
    # `_gen_for_generator_iter`'s identical handling for why the target's own
    # spelling cannot answer this.
    _one = _single_loop_target_name(var)
    if _one is not None:
        var = _one
    gen._declare_var(var, vct)
    n = gen._new_val('int64_t', rec['full'])
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    cond = gen._cmp(f"{cur}", '<', n)
    gen._cond_goto(cond, bb_body, bb_after)
    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    # The cursor invariant is Python's: `cur` is the index of the next
    # UNCONSUMED element, and the advance happens as the element is read —
    # not after the body. `next(it)` inside the body (the
    # `Tools/cases_generator/analyzer.py::check_escaping_calls` shape) reads
    # at `cur`, so a post-body advance would make it re-read the element the
    # loop had just yielded: two elements consumed, each reported twice.
    _evct, ev = itc.read_at(gen, rec, cur)
    gen._copy(f"{gen._cname(var)}", f"{ev}")
    nc = gen._inc_val(cur)
    gen._copy(f"{cur}", nc)
    gen.loop_stack.append((bb_post, bb_after))
    gen._gen_loop_body(node.body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    # `bb_post` stays in the loop_stack above so a `continue` still lands
    # somewhere correct; with the advance already done it is just the jump
    # back to the condition.
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)


def _gen_for_enumerate_generator(gen, node, gen_val: str, api: dict,
                                  start_val: str | None, destroy_after: bool) -> None:
    """`for i, v in enumerate(<generator>[, start]):` — drive the generator
    with the established `_resume`/`_value` "returns 2 things" convention
    (mirrors `_gen_for_generator_iter`), threading a plain int64_t counter
    for the index. Previously `_gen_for_enumerate` cast whatever the
    iterable lowered to straight to `MojoList *` and read `mojo_list_len`/
    `mojo_list_get_int` off a `MojoGenerator *` handle — uninitialized-
    memory reads as loop bounds/values (garbage output, or an infinite
    loop when the garbage looked like an always-true condition)."""
    base, vct = api['base'], api['value_ctype']
    target = node.target
    # A single target (`for x in enumerate(g())`) binds the whole (index,
    # value) pair, exactly as the list and str arms do; see
    # `_emit_enumerate_pair`.
    single_target = None
    if isinstance(target, str) and target.startswith('(') and target.endswith(')'):
        parts = gen._split_top_level_comma(target[1:-1])
    elif isinstance(target, str) and not for_target_is_tuple(target):
        single_target = _as_str(for_target_single_name(target)).strip()
        parts = ['_enum_i', '_enum_val']
    else:
        parts = [target, '_enum_val']
    idx_var = parts[0] if parts else '_enum_i'
    val_var = parts[1] if len(parts) >= 2 else '_enum_val'
    gen._declare_var(idx_var, 'int64_t')
    gen._declare_var(val_var, vct)
    if single_target is not None:
        _st_force = gimple_ctypes._declared_as_other(gen, single_target, 'MojoList *')
        gen._declare_var(single_target, 'MojoList *', force=_st_force)
        _register_bare_tuple_target(gen, single_target, ['int64_t', vct])
    cidx = gen._cname(idx_var); cval = gen._cname(val_var)
    ctr = gen._new_temp('int64_t')
    build.assign(gen, ctr,
                 f"{start_val}" if start_val is not None else '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb(); bb_check_exc = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    cond = gen._rt_call('_Bool', f"{base}_resume", [gen_val])
    gen._cond_goto(cond, bb_body, bb_check_exc)
    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    val = gen._rt_call(vct, f"{base}_value", [gen_val])
    if api.get('boxed_container'):
        gen._word_mark_boxed_container(val)
    if single_target is not None:
        _pair = _emit_enumerate_pair(gen, ctr, val, vct)
        gen._copy(f"{gen._cname(single_target)}", _pair)
    else:
        gen._copy(f"{cidx}", ctr)
        gen._copy(f"{cval}", val)
    gen.loop_stack.append((bb_post, bb_after))
    gen._gen_loop_body(node.body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    nc = gen._inc_val(ctr)
    gen._copy(ctr, nc)
    gen._goto(bb_cond)
    gen._emit_label(bb_check_exc)
    gen._emit_generator_pending_exc_check(gen_val, base, destroy_after, bb_after)
    gen._emit_label(bb_after)
    if destroy_after:
        gen._rt_void(f"{base}_destroy", [gen_val])


def _struct_iter_factory_record(gen, node, base: str):
    """The dependent-return factory record describing this struct-iter loop's
    wrapper: the iterable CALL node's own record when there is one, otherwise
    a record whose wrapper is the resolved struct type (a variable holding the
    wrapper has no call node to key), with the hand-built bytes-enumerate pair
    (`_SIterEnumPair`, whose record carries no spliced wrapper name) matched by
    its fixed struct name."""
    _recs = getattr(gen, '_intu_factory_records', {}) or {}
    _iter_node = getattr(node, 'iterable', None) if node is not None else None
    if (isinstance(_iter_node, gimple_ctypes.CallExpr)
            and isinstance(getattr(_iter_node, 'func', None),
                           gimple_ctypes.IdentExpr)):
        _frec = _recs.get(iter_factory.factory_call_key(
            _iter_node.func.name, _iter_node))
        if _frec is not None:
            return _frec
    if isinstance(base, str) and base:
        for _frec in _recs.values():
            if _frec.get('wrapper_mangled') == base:
                return _frec
        if base == '_SIterEnumPair':
            for _frec in _recs.values():
                if _frec.get('kind') == 'siter_enum':
                    return _frec
    return None


def _struct_iter_multi_slots(gen, frec, nslots: int):
    """`(slot_ctypes, ainfos)` for a multi-target struct-iter loop over the
    wrapper `frec`, or `(None, None)` when the record does not describe a
    tuple element with `nslots` slots.

    The `multi_args` records (product, the hand-built bytes-enumerate pair)
    carry one entry per slot.  `enumerate`'s SPLICED wrapper is
    single-container, so its record has only the element's `elem_ctype`; its
    `__next__` append order is the fixed (count, element) pair, whose slot
    ctypes are synthesized here — the same struct-slot pointer hoist the
    `multi_args` loop applies (a local struct element is held as its pointer
    word, so the target must be declared that pointer type for the body's
    static field reads)."""
    if frec is None or nslots < 2:
        return None, None
    _mas = frec.get('multi_args')
    _ainfs = []
    _slot_ctypes = []
    if _mas and len(_mas) == nslots:
        for _ainf in _mas:
            _ainfs.append(_ainf)
            _tc = _ainf.get('elem_ctype') or 'int64_t'
            _el = _ainf.get('elem')
            if (gimple_ctypes.TypeLattice.is_word(_tc) and isinstance(_el, str)
                    and _el in (gen.struct_field_types or {})):
                _tc = _el + ' *'
            _slot_ctypes.append(_tc)
        return _slot_ctypes, _ainfs
    if frec.get('name') == 'enumerate' and nslots == 2:
        _ec = frec.get('elem_ctype') or 'int64_t'
        _el = frec.get('elem')
        if (gimple_ctypes.TypeLattice.is_word(_ec) and isinstance(_el, str)
                and _el in (gen.struct_field_types or {})):
            _ec = _el + ' *'
        _ainfs = [{'elem_ctype': 'int64_t', 'elem': None},
                  {'elem_ctype': _ec, 'elem': _el}]
        return ['int64_t', _ec], _ainfs
    return None, None


def _gen_for_struct_iter(gen, var: str, struct_type: str,
                          obj_val: str, body: list, shadow_name: str | None = None,
                          node=None):
    """for x in obj — dispatches via StructName___iter__ / __has_next__ / __next__.

    A struct that implements PYTHON's `__next__` and not Mojo's `__has_next__`
    cannot drive this loop, and the refusal is now the same loud one every
    other unsupported iterable gets rather than a silently false loop
    condition — see the `else` below.

    MULTI-TARGET unpack (measured 2026-10-21, part 4: product —
    `for a, b, c, d in product(l1, l2, l3, l4):` over the wrapper pointer):
    each iteration's element is the `__next__`'s LIST-BACKED tuple return
    (a `MojoList *` of the slot VALUES, in the call's argument order), and
    target i is assigned slot i. The per-slot ctypes come from the FACTORY
    RECORD of the iterable call (`gen._intu_factory_records` keyed by
    `factory_call_key` — the multi record's per-argument `elem_ctype`, which
    IS the tuple's slot order), not from the return type (a list-backed
    tuple return is a bare `MojoList *` with no slot signal). A variable
    holding the wrapper has no call node, so `_struct_iter_factory_record`
    falls back to the record whose `wrapper_mangled` is the resolved struct
    type (or the fixed `_SIterEnumPair` record) and `_struct_iter_multi_slots`
    answers its (count, element) pair slots. A non-factory iterable with a
    multi target keeps the old single-var declaration: its element is the
    whole item, exactly the pre-extension behaviour."""
    base = gimple_exprtypes._struct_name_of(struct_type)
    # A module-global wrapper read back from its boxed `int64_t` globals field
    # arrives as a word temp whose real pointer type lives only in
    # `_actual_types` (the loop dispatch resolved it to `struct_type`). Coerce
    # the word to the struct pointer before any `__iter__`/`__next__` call
    # passes it to the wrapper's `Struct *` parameter — the same recovery
    # `_lc_next_struct_protocol` applies to a `next(<global>)` receiver.
    _obj_static_t = (_elem_name(gen.var_types.get(obj_val))
                     if isinstance(obj_val, str) else None)
    if (isinstance(_obj_static_t, str)
            and _obj_static_t != struct_type
            and gimple_ctypes.TypeLattice.is_word(_obj_static_t)
            and gimple_ctypes.TypeLattice.ends_in_star(struct_type)):
        obj_val = gen._coerce_to_type(_obj_static_t, struct_type, obj_val)

    _tnames = for_target_names(var)
    _slot_ctypes = None
    _ainfs = None
    if for_target_is_tuple(var) and len(_tnames) > 1:
        _frec = _struct_iter_factory_record(gen, node, base)
        _slot_ctypes, _ainfs = _struct_iter_multi_slots(gen, _frec,
                                                       len(_tnames))

    # Determine iterator type (may be the same struct or a separate iter type).
    # Every symbol here goes through `gen._struct_method_csym`, the tree's ONE
    # composer for a struct method's C name — NOT an f-string spelling
    # `{Struct}___{method}__` written out again. The hand-written form omits
    # the home-module qualifier, so a struct reached via `from mod import
    # Struct` emitted a call to the BARE name: gcc's implicit-declaration
    # fallback made it an `int` and the `for`/`next` lowering then read
    # `It___iter__(It *)` as `int`, so `iter_var` was a garbage pointer —
    # "implicit declaration of function 'It___iter__'; did you mean
    # 'itmod_It___iter__'?" plus "assignment to 'It *' from 'int' makes
    # pointer from integer without a cast", with no correct answer anywhere
    # in the output.
    iter_fn = gen._struct_method_csym(base, '__iter__', '')
    # `__iter__` is the ONE method here that may be dispatched through its bare
    # name, because the `else` branch below (keep the receiver's own type) is
    # its correct answer when it is absent. But a struct that OVERLOADS
    # `__iter__` defines neither `_0120be` nor `_0120be_2` under the bare name,
    # so taking this branch would emit a call to a symbol nothing defines —
    # measured, `test/itertools/test_repeat.mojo` linked with `Undefined
    # symbols: __RepeatIterator_11_ElementType_5_Int64___iter__`, called from
    # both of its `for` loops. Every iterator in `std/iter` overloads `__iter__`
    # on `var self` and on `ref self`, so this is the whole family, and the
    # `else` branch is right for all of them: `__iter__` returns
    # `Self.IteratorOwnedType`, and `comptime IteratorOwnedType: Iterator =
    # Self`.
    # The bare branch also requires the registered return to be a struct
    # POINTER spelling: an iterator struct's own `__iter__` (returning
    # `Self` by copy) registers `int64_t` here, and taking it poisoned
    # `iter_base` with 'int64_t' -- `for x in l.__iter__()` and `for x in
    # l.__reversed__()` then refused as unsupported although the iterator's
    # `__next__` is compiled (measured on both instances; the container
    # loop never took this branch because its bare `__iter__` is absent).
    # Declining it keeps the receiver, whose own `__next__` drives the
    # loop -- the std/iter family's correct answer for the same reason.
    if (iter_fn in gen.func_return_types
            and (base, '__iter__') not in gen._ambiguous_struct_methods
            and gimple_ctypes.TypeLattice.ends_in_star(
                _as_str(gen.func_return_types.get(iter_fn)))
            and not gimple_ctypes.TypeLattice.is_voidp(
                _as_str(gen.func_return_types.get(iter_fn)))):
        iter_type = gen.func_return_types[iter_fn]
        iter_base = gimple_exprtypes._struct_name_of(iter_type)
        # A SELF-iterator (`__iter__` returns the same struct, e.g.
        # `_LinkedListIter.__iter__` -> `Self.IteratorType` = Self, body
        # `return self.copy()`): driving the receiver directly yields
        # the same remaining elements the copy would, and avoids routing
        # through this codegen's `copy()`, which deep-copies pointer
        # fields with no NULL guard — measured crash in
        # `_LinkedListIter[...forward=False]___iter__` on
        # `for x in reversed(ll)`: the copy walks `curr._prev` past the
        # head node's NULL and dereferences it. Gated on the struct
        # being drivable itself (`__next__`/`__has_next__` compiled);
        # the known divergence from the copy spelling is that a second
        # loop over the same iterator variable continues exhausted
        # instead of restarting from the copy (Python iterator
        # semantics; fixing `copy()`'s pointer-field handling is the
        # general cure and is out of scope here).
        _drive_self = False
        if iter_base == base or iter_base not in gen.struct_field_types:
            # The second disjunct is the unresolved-return spelling:
            # `_LinkedListIter.__iter__`'s annotation
            # (`-> Self.IteratorType[origin_of(self)]`) never resolves
            # through the parametrized-alias helpers (its RHS is bare
            # `Self`), so its registered return type is the `int64_t`
            # box — `iter_base` names no struct at all. A `__iter__`
            # that positively resolves to a DIFFERENT registered
            # struct keeps the call below untouched.
            _self_next = gen._struct_method_csym(base, '__next__', '')
            _self_hasn = gen._struct_method_csym(base, '__has_next__', '')
            _drive_self = (_self_next in gen.func_return_types
                           or _self_hasn in gen.func_return_types)
        if _drive_self:
            iter_type = struct_type
            iter_var = obj_val
            iter_base = base
        else:
            iter_var  = gen._new_temp(iter_type)
            gen._rt_into(iter_var, f"{iter_fn}", [obj_val])
    else:
        iter_type = struct_type
        iter_var  = obj_val
        iter_base = base
        # An OVERLOADED `__iter__` whose iterator is a SEPARATE struct:
        # `LinkedList.__iter__` exists only as the var-self overload
        # (`_0120be` -> `_LinkedListIterOwned`) and the ref-self overload
        # (`_0120be_2` -> `_LinkedListIter`), the bare name is ambiguous
        # (above), and neither iterator is the container -- so the
        # keep-the-receiver default just taken can drive nothing (the
        # container has no `__next__`). Resolve through the signature
        # table, whose `self_owned` flag is the var/ref discriminator:
        # prefer the ref overload, which is the one Mojo's for-loop picks
        # for an lvalue container (iterating must not consume it); an
        # owned overload is taken only when no ref one is registered.
        # Confined to a DIFFERENT iterator struct: when the resolved
        # return type is the container itself (the std/iter family, whose
        # `IteratorOwnedType` is `Self`), the keep-the-receiver default
        # above stands untouched and no `__iter__` call is invented.
        _iter_cands = (getattr(gen, '_struct_method_signatures', {}) or {}).get(
            _gll_sms_key(base, '__iter__'))
        if _iter_cands:
            _chosen = None
            for _want_owned in (False, True):
                for _cand in _iter_cands:
                    if bool(_cand.get('self_owned')) == _want_owned:
                        _chosen = _cand
                        break
                if _chosen is not None:
                    break
            if _chosen is not None:
                _ifn = gen._struct_method_csym(
                    base, '__iter__', _chosen.get('overload_id') or '')
                # NOT gated on `func_return_types`: that table registers only
                # the BARE method name (here an alias of the ref overload's
                # return type), never the overloaded symbols -- measured:
                # `LinkedList___iter___0120be_2` is DEFINED in the TU but
                # absent from the table, which is exactly why the bare path
                # above needed its ambiguity guard. The signature's
                # `ret_type` is authoritative for the iterator type, and
                # drivability is the iterator's own `__next__`/`__has_next__`
                # being compiled (the bare names, which ARE registered) --
                # the same condition the raise-exhaustion gate below
                # re-checks before driving anything.
                _itype = _chosen.get('ret_type')
                _ibase = gimple_exprtypes._struct_name_of(_itype) if _itype else None
                if _ibase and _ibase != base:
                    _inxt = gen._struct_method_csym(_ibase, '__next__', '')
                    _ihn = gen._struct_method_csym(_ibase, '__has_next__', '')
                    if (_inxt in gen.func_return_types
                            or _ihn in gen.func_return_types):
                        iter_type = _itype
                        iter_var = gen._new_temp(iter_type)
                        gen._rt_into(iter_var, f"{_ifn}", [obj_val])
                        iter_base = _ibase

    # If __iter__ returned a generator object, iterate it as a generator
    if gimple_ctypes.TypeLattice.is_generator(iter_type) or iter_type.endswith('*MojoGenerator*') or iter_type == 'MojoGenerator':
        api = getattr(gen, '_generator_var_api', {}).get(iter_var)
        if api is not None:
            destroy_after = False
            gen._gen_for_generator_iter(var, iter_var, api, body,
                                          destroy_after=destroy_after,
                                          shadow_name=shadow_name)
            return
        # try to find by name
        api = getattr(gen, '_generator_var_api', {}).get(str(iter_var))
        if api is not None:
            gen._gen_for_generator_iter(var, iter_var, api, body,
                                          destroy_after=False,
                                          shadow_name=shadow_name)
            return

    has_next_fn = gen._struct_method_csym(iter_base, '__has_next__', '')
    next_fn     = gen._struct_method_csym(iter_base, '__next__', '')
    elem_type   = gen.func_return_types.get(next_fn, 'int64_t')
    # A BY-VALUE synthesized tuple element (zip's spliced `__next__` answers
    # `MojoTuple_...` struct, whose `_0`..`_N-1` fields are the tuple slots;
    # measured 2026-12-16 on `x = zip([1, 2], ['a', 'b']); for i, v in x:`).
    # The wrapper's record carries per-inner `args`, not `multi_args`, and no
    # list-backed tuple exists to unpack: each iteration's struct temp is the
    # source of the slots. A multi target unpacks the struct's registered
    # fields directly; a single target materializes the struct into the
    # marked pair list the direct `zip(...)` loop binds (so print/subscript
    # match CPython instead of formatting the struct as a word).
    _byval_fields = ginf._tuple_struct_field_items(gen, elem_type)
    _byval_multi = False
    _byval_single = False
    if _byval_fields is not None:
        if for_target_is_tuple(var):
            if len(_byval_fields) == len(_tnames):
                _byval_multi = True
                _slot_ctypes = [_ft for _, _ft in _byval_fields]
        else:
            _byval_single = True
            _single_var = var
            _one = _single_loop_target_name(var)
            if _one is not None:
                _single_var = _one
            var = _single_var
    # A loop variable this function ALREADY bound in a sibling loop with a
    # DIFFERENT element type (measured 2026-10-21 part 4: test_chain's
    # nested tests — `for elem in chain(cl, l1, l2):` over Int inners and,
    # in the same function, `for elem in chain(cs, s1, s2):` over String
    # inners): Mojo re-infers the loop variable per loop, so this loop
    # needs its OWN C variable. The default first-decl-wins no-op would
    # keep the first loop's declaration, and the element assignment below
    # would write a `char *` into an `int64_t` variable — gcc:
    # `assignment to 'int64_t' from 'char *' makes integer from pointer
    # without a cast`. force=True mints the fresh identifier and records
    # the rename in `_c_names`, so every read in THIS loop's body (and
    # after the loop — the last binding wins, as in Mojo) takes the new
    # variable; the first loop's already-emitted code keeps its own.
    _force = (var == shadow_name) or (
        var in gen.var_types and _elem_name(gen.var_types.get(var)) != elem_type)
    if _byval_multi:
        for _tn, _tf in zip(_tnames, _slot_ctypes):
            gen._declare_var(_tn, _tf, force=(_tn == shadow_name) or (
                _tn in gen.var_types and _elem_name(gen.var_types.get(_tn)) != _tf))
    elif _slot_ctypes is not None:
        for _tn, _tc in zip(_tnames, _slot_ctypes):
            gen._declare_var(_tn, _tc, force=(_tn == shadow_name) or (
                _tn in gen.var_types and _elem_name(gen.var_types.get(_tn)) != _tc))
    elif _byval_single:
        _force_pair = (var == shadow_name) or (
            var in gen.var_types
            and _elem_name(gen.var_types.get(var)) != 'MojoList *')
        gen._declare_var(var, 'MojoList *', force=_force_pair)
        _register_bare_tuple_target(
            gen, _as_str(var), [_ft for _, _ft in _byval_fields])
    else:
        gen._declare_var(var, elem_type, force=_force)
    if (base == '_SIterEnumPair' and _slot_ctypes is None
            and isinstance(var, str) and not for_target_is_tuple(var)):
        # The hand-built bytes enumerate wrapper's `__next__` yields the
        # same marked (count, element) pair list; a SINGLE loop target binds
        # that whole pair, so record its slot facts for repr/subscript reads
        # exactly as the list/str/generator enumerate arms do.
        _register_bare_tuple_target(gen, _as_str(var), ['int64_t', 'int64_t'])

    bb_cond  = gen._new_bb(); bb_body  = gen._new_bb()
    bb_post  = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)

    gen._emit_label(bb_cond)
    # A struct that drives the loop with Python's exhaustion-by-RAISE —
    # `__next__` that `raise StopIteration`s (lowers to
    # `mojo_exc_type_set (...)` + `mojo_raise ()`) and no `__has_next__` —
    # cannot test a loop condition at all: the condition IS the call, and
    # only a setjmp region can see the longjmp `mojo_raise` makes. So the
    # frame below is pushed ONCE at loop entry (the same idiom as
    # _gen_stmt_TryStmt / the assert_raises with-frame: bump
    # _mojo_exc_top, checkpoint the cleanup-thunk stack, setjmp) and stays
    # live across every iteration — `mojo_raise` longjmps to
    # _mojo_exc_stack[_mojo_exc_top] regardless of the call stack, so the
    # raise out of `__next__` lands in bb_exc and becomes the loop exit.
    # The frame is popped exactly once on every way OUT of the region:
    # bb_exc (exhaustion), a `break` (intercepted below — it jumps straight
    # to bb_after, past bb_exc), or a `return` (same intercept). Anything
    # that is NOT StopIteration is re-raised, not swallowed.
    use_raise_exhaustion = (
        has_next_fn not in gen.func_return_types
        and next_fn in gen.func_return_types
        and iter_base in getattr(gen, '_intu_prereg_structs', ()))
    bb_exc = None
    if use_raise_exhaustion:
        gen._func_used_setjmp = True
        bb_exc    = gen._new_bb()
        sj_ret    = gen._new_temp('int')
        cond_t    = gen._new_temp('_Bool')
        temp_top1 = gen._new_temp('int')
        temp_inc  = gen._new_temp('int')
        temp_top2 = gen._new_temp('int')
        build.assign(gen, f'{temp_top1}', f'_mojo_exc_top')
        gen._binop_into(temp_inc, temp_top1, '+', '1')
        build.assign(gen, f'_mojo_exc_top', f'{temp_inc}')
        build.assign(gen, f'{temp_top2}', f'_mojo_exc_top')
        gen._rt_void('mojo_cleanup_checkpoint_save', [])
        gen._rt_into(sj_ret, 'setjmp', [f"_mojo_exc_stack[{temp_top2}]"])
        gen._binop_into(cond_t, sj_ret, '!=', '0')
        gen._cond_goto(cond_t, f"{bb_exc}", bb_body)
    elif has_next_fn in gen.func_return_types:
        hn_t   = gen._new_temp('int')
        cond_t = gen._new_temp('_Bool')
        gen._rt_into(hn_t, f"{has_next_fn}", [f"{iter_var}"])
        gen._binop_into(cond_t, hn_t, '!=', '0')
        gen._cond_goto(cond_t, bb_body, bb_after)
    else:
        # No expressible loop CONDITION: either neither `__has_next__`
        # nor `__next__`, or a `__next__`-only struct the raise-exhaustion
        # frame above declined to trust — one that is NOT in-TU
        # materialized (a user-defined `class Counter` with a Python-style
        # `__next__`). The setjmp loop is enabled only for the codegen's
        # own `_intu_prereg_structs` wrappers, whose raise protocol is
        # spelled by this compiler's own `mojo_exc_type_set` +
        # `mojo_raise`; a user struct's exhaustion-by-raise stays a NAMED
        # refusal, the pinned behaviour of test_gimple.py's
        # next_on_a_user_struct_lowers_and_its_for_loop_says_why_not (its
        # docstring: "making the loop actually work is the type-inference
        # project the doc parks, and inventing a wrong loop here would be
        # worse than both"). It USED to emit `cond = 0` with a
        # `/* TODO */` marker — the same zero-iteration behaviour the
        # runtime diagnostic is built to describe, except SILENTLY. The
        # shared refusal is strictly that plus a greppable diagnostic
        # naming the type and the loop's file:line; it is the same call
        # `_gen_for_iter`'s dispatch makes for a type with NEITHER method.
        gimple_ctypes._debug_note('iterator loop has no __has_next__/__next__ (no expressible loop condition)', iter_base)
        gen._emit_unsupported_iter(f'{iter_base} (no __has_next__)', node)
        cond_t = gen._new_temp('_Bool')
        # The cast is load-bearing: a bare `0` is an `int` integer_cst, and
        # the GIMPLE verifier rejects `int -> _Bool` without a conversion
        # ("non-trivial conversion in 'integer_cst'") -- plain C would
        # accept it, GIMPLE does not. Latent until the dispatch gate widened
        # to the signature table (the LinkedList iteration fix): a loop
        # whose iterator resolution fails HERE (List[String]'s in-TU
        # `__eq__` over an unmaterialized `_ListIter`) now reaches this
        # fallback, and every such TU died at gcc with the four
        # `integer_cst` errors while the gate-level refusal (the same
        # diagnostic, no condition temp) compiled clean.
        build.assign(gen, f'{cond_t}', f'(_Bool)0')
        gen._cond_goto(cond_t, bb_body, bb_after)

    gen._loop_depth += 1
    gen._emit_label(bb_body, f'count(guessed_local({10 ** gen._loop_depth}))')
    if next_fn in gen.func_return_types:
        if _byval_multi or _byval_single:
            # Call `__next__` into the by-value tuple struct temp and read
            # its registered `_<i>` fields (the tuple slots).
            _tup = gen._rt_call(elem_type, f"{next_fn}", [f"{iter_var}"])
            if _byval_multi:
                for _i in range(len(_tnames)):
                    _fld, _ft = _byval_fields[_i]
                    gen._safe_coerce_emit(
                        _ft, _ft, f"{_tup}.{_fld}",
                        f"{gen._cname(_tnames[_i])}")
            else:
                _pair = ginf._tuple_struct_to_pair(gen, _tup, elem_type)
                gen._copy(f"{gen._cname(var)}", _pair)
        else:
            nxt = gen._rt_call(elem_type, f"{next_fn}", [f"{iter_var}"])
        if not (_byval_multi or _byval_single) and _slot_ctypes is not None:
            # per-slot read from the list-backed tuple return (slot i =
            # argument i's element, the factory record's slot order). The
            # `nxt` above is typed by the REGISTERED return type, which for
            # the spliced product `__next__` is int64_t — its `->
            # Self.Element` annotation is a comptime alias `_resolve_type`
            # cannot resolve — while the body builds a list-backed `MojoList
            # *`. The `elem[0]` subscript lowering bridges that identical
            # gap with an explicit cast (measured in the product2 ladder C:
            # `(MojoList *)` off the int64 word); mirror it so the slot
            # reads compile in both type states.
            if gimple_ctypes.TypeLattice.is_list(elem_type):
                _listptr = nxt
            else:
                _listptr = gen._cast('MojoList *', nxt)
            _slot_acc = {'char *': 'mojo_list_get_str',
                         'int64_t': 'mojo_list_get_int_fast_lenient',
                         '_Bool': 'mojo_list_get_bool',
                         'double': 'mojo_list_get_double'}
            # Index, don't unpack: `zip(_tnames, _slot_ctypes, _frec['multi_args'])`
            # emits a typed `mojo_list_get_*` per row element with NO cast to
            # the target's declared kind — the `_tc`/`_ainf` targets (char*,
            # hoisted from the loop above's dict-key use) then receive a raw
            # int64 word and gcc rejects "assignment to 'char *' makes pointer
            # from integer without a cast". Reading each of the three parallel
            # lists by SUBSCRIPT instead emits a word read + cast to the
            # target's declared kind (the proven shape `_slot_ctypes` already
            # relies on), and the values are identical (slot i of each list =
            # argument i of the factory record).
            for _i in range(len(_tnames)):
                _tn = _tnames[_i]
                _tc = _slot_ctypes[_i]
                _ainf = _ainfs[_i]
                _acc = _slot_acc.get(_tc)
                if _acc is None and isinstance(_tc, str) \
                        and gimple_ctypes.TypeLattice.ends_in_star(_tc):
                    # PART 6 (2026-10-23, family D piece 2): a struct-
                    # pointer slot (the element_copies unpack): the tuple
                    # slot stores the element's WORD as int64_t (the E1
                    # list-literal construction appends through
                    # mojo_list_append_int), so read the word and cast it
                    # to the struct pointer — the same two-step temp form
                    # the E1 construction uses for the reverse direction,
                    # which -fgimple strict mode accepts.
                    _w = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [f"{_listptr}", f"{_i}"])
                    # PART 6 (2026-10-23, family A): a slot whose element
                    # is a mangled in-TU STRUCT is unpacked THROUGH the
                    # element's copy constructor, not by raw pointer move.
                    # The element_copies ladder pins the per-iteration
                    # counts (a=2, b=2, c=1 — "the rightmost is copied
                    # once"): real Mojo's product `__next__` copies each
                    # CACHED A-element (`unsafe_value().copy()` — the
                    # family-A splice rewrite makes that a real copy ctor
                    # for a mangled element) and the for-loop unpack
                    # copies again; the rightmost element, never cached,
                    # gets the unpack copy alone. A raw move here leaves
                    # every slot's count one short. Gated on the same two
                    # tests emit_methods' `.copy()` branch (a) applies —
                    # the struct preregistered in-TU and a copy __init__
                    # resolvable on the `copy` kwarg — and any miss falls
                    # back to the raw pointer store (the pre-A behaviour),
                    # so a scalar slot and an unregistered element are
                    # byte-identical to before.
                    _cp = None
                    _el = _ainf.get('elem')
                    _csn = gimple_exprtypes._struct_name_of(_tc)
                    if (_csn and isinstance(_el, str)
                            and _csn in (gen.struct_field_types or {})
                            and _csn in getattr(gen, '_intu_prereg_structs', ())):
                        _ccands = gen._struct_method_signatures.get(
                            _gll_sms_key(_csn, '__init__'))
                        if _ccands:
                            _pv = gen._new_temp(_tc)
                            gen._cast_into(_pv, _tc, _w)
                            _recv_expr = gimple_ctypes.IdentExpr(name=_pv)
                            _cch = gen._resolve_overload(
                                _ccands, [], [('copy', _recv_expr)])
                            if _cch is not None:
                                gen._struct_allocs_needed.add(_csn)
                                _cp = gen._new_temp(f'{_csn} *')
                                gen._rt_into(_cp, f"_alloc_{_csn}", [])
                                _init_fname = gen._struct_method_csym(
                                    _csn, '__init__', _cch['overload_id'])
                                gen._rt_void(f"{_init_fname}", [f"{_cp}", _pv])
                    if _cp is None:
                        _sv = gen._cast(_tc, _w)
                        gen._copy(f"{gen._cname(_tn)}", f"{_sv}")
                    else:
                        gen._copy(f"{gen._cname(_tn)}", f"{_cp}")
                    continue
                if _acc is None:
                    gimple_ctypes._debug_note(
                        'multi-target loop slot ctype unlowered', _tc)
                    build.comment(gen, f"/* multi-target loop: unsupported "
                                       f"slot ctype {_tc} for target {_tn} */")
                    continue
                _sv = gen._rt_call(_tc, f"{_acc}", [f"{_listptr}", f"{_i}"])
                gen._copy(f"{gen._cname(_tn)}", f"{_sv}")
        elif not (_byval_multi or _byval_single):
            gen._copy(f"{gen._cname(var)}", nxt)
    else:
        gimple_ctypes._debug_note('iterator loop body has no __next__', iter_base)
        build.comment(gen, f"/* TODO: no __next__ on {iter_base} */")
    gen.loop_stack.append((bb_post, bb_after))
    if use_raise_exhaustion:
        # A `break` out of this loop lowers to `goto <bb_after>;`, which
        # leaves the setjmp region WITHOUT passing bb_exc — pop on the way
        # out. `continue` targets bb_post and stays inside (the frame must
        # remain live for the next `__next__`); a `return` also leaves and
        # is intercepted the same way the assert_raises frame intercepts
        # its exits. An inner loop's `break` names the INNER loop's
        # bb_after label, so it does not match and is correctly untouched.
        _sx_orig_emit = gen._emit

        def _sx_emit(line, rv=None, rt=None):
            stripped = line.strip() if isinstance(line, str) else ''
            if stripped == f'goto {bb_after};' or stripped.startswith('return'):
                _sx_orig_emit("  mojo_exc_pop ();")
            _sx_orig_emit(line)

        gen._emit = _sx_emit
        try:
            gen._gen_loop_body(body)
        finally:
            gen._emit = _sx_orig_emit
    else:
        gen._gen_loop_body(body)
    gen.loop_stack.pop()
    gen._loop_depth -= 1
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    if use_raise_exhaustion:
        # Loop back straight to `__next__`: the frame at bb_cond already
        # ran once and stays live (a second push here would leak a level
        # off _mojo_exc_top every iteration).
        ginf._goto_raw(gen, bb_body)
        gen._emit_label(bb_exc)
        ginf._emit_raw(gen, "  mojo_exc_pop ();")
        # StopIteration is the loop exit; any other exception raised inside
        # the body or by `__next__` is NOT consumed by this loop — the pop
        # above already restored _mojo_exc_top to the enclosing frame, so
        # re-raising propagates there (or exits uncaught at the top).
        exc_t   = gen._new_temp('int64_t')
        is_stop = gen._new_temp('_Bool')
        bb_reraise = gen._new_bb()
        gen._rt_into(exc_t, 'mojo_exc_type_get', [])
        # The StopIteration id goes through `_new_val` so it lands in an
        # `int64_t` temp with the explicit cast: a cast literal directly
        # in the comparison is not a valid raw-GIMPLE operand (measured
        # 2026-10-21 part 4 integration), and the single-branch if-goto
        # form is rejected outright ("expected else statement").
        _sid = gen._new_val('int64_t', str(gen._exc_type_id('StopIteration')))
        gen._binop_into(is_stop, exc_t, '==', _sid)
        gen._cond_goto(is_stop, bb_after, bb_reraise)
        gen._emit_label(bb_reraise)
        gen._rt_void('mojo_raise', [])
    else:
        gen._goto(bb_cond)
    gen._emit_label(bb_after)
